import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote

import app


class CManageApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmpdir = tempfile.TemporaryDirectory()
        app.DATA_DIR = Path(cls.tmpdir.name)
        app.DB_PATH = app.DATA_DIR / "customers.db"
        app.init_db()
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.CManageHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmpdir.cleanup()

    def request(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = None
        req_headers = dict(headers or {})
        if body is not None and not isinstance(body, (bytes, bytearray)):
            payload = json.dumps(body).encode("utf-8")
            req_headers.setdefault("Content-Type", "application/json")
        elif isinstance(body, (bytes, bytearray)):
            payload = body
        conn.request(method, path, body=payload, headers=req_headers)
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        content_type = response.getheader("Content-Type") or ""
        data = json.loads(raw.decode("utf-8")) if "json" in content_type else raw
        return response.status, data

    def test_create_search_update_delete(self):
        status, created = self.request(
            "POST",
            "/api/customers",
            {
                "name": "张三",
                "phone": "13800000000",
                "company": "示例公司",
                "status": "following",
                "tags": "重点,华东",
                "next_follow_up": "2026-12-30",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["name"], "张三")

        status, listing = self.request("GET", "/api/customers?q=" + quote("示例"))
        self.assertEqual(status, 200)
        self.assertEqual(len(listing["customers"]), 1)

        status, updated = self.request(
            "PUT",
            f"/api/customers/{created['id']}",
            {"status": "won", "notes": "已签约"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(updated["status"], "won")
        self.assertEqual(updated["notes"], "已签约")

        status, stats = self.request("GET", "/api/stats")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(stats["won"], 1)

        status, exported = self.request("GET", "/api/export.csv")
        self.assertEqual(status, 200)
        self.assertIn("张三".encode("utf-8"), exported)

        csv_body = "name,phone,company,status\n李四,13900000000,另一家公司,lead\n".encode("utf-8")
        status, imported = self.request(
            "POST",
            "/api/import.csv",
            csv_body,
            {"Content-Type": "text/csv; charset=utf-8"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(imported["created"], 1)

        status, _ = self.request("DELETE", f"/api/customers/{created['id']}")
        self.assertEqual(status, 200)
        status, missing = self.request("GET", f"/api/customers/{created['id']}")
        self.assertEqual(status, 404)
        self.assertEqual(missing["error"], "客户不存在")

    def test_rejects_empty_name(self):
        status, payload = self.request("POST", "/api/customers", {"name": "  "})
        self.assertEqual(status, 400)
        self.assertIn("姓名", payload["error"])


if __name__ == "__main__":
    unittest.main()
