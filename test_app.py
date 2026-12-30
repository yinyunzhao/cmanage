import io
import json
import tempfile
import threading
import unittest
import zipfile
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote

import app


def make_xlsx(rows):
    shared = []
    shared_index = {}

    def sid(value):
        text = str(value)
        if text not in shared_index:
            shared_index[text] = len(shared)
            shared.append(text)
        return shared_index[text]

    sheet_rows = []
    for row_number, row in enumerate(rows, start=1):
        cells = []
        for col_number, value in enumerate(row, start=1):
            col = ""
            n = col_number
            while n:
                n, rem = divmod(n - 1, 26)
                col = chr(65 + rem) + col
            cells.append(
                f'<c r="{col}{row_number}" t="s"><v>{sid(value)}</v></c>'
            )
        sheet_rows.append(f'<row r="{row_number}">{"".join(cells)}</row>')

    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'count="{len(shared)}" uniqueCount="{len(shared)}">'
        + "".join(f"<si><t>{value}</t></si>" for value in shared)
        + "</sst>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows)}</sheetData></worksheet>'
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types></Types>")
        archive.writestr("xl/sharedStrings.xml", shared_xml)
        archive.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buffer.getvalue()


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
                "next_follow_up": "2026-12-30T09:30",
                "notes": "需要报价",
            },
        )
        self.assertEqual(status, 201)
        self.assertEqual(created["name"], "张三")
        self.assertEqual(created["next_follow_up"], "2026-12-30T09:30")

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

        status, exported = self.request("GET", "/api/export.csv?status=won")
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

    def test_excel_import_followups_contacts_and_logs(self):
        xlsx = make_xlsx(
            [
                ["姓名", "电话", "公司", "状态", "标签", "备注"],
                ["王五", "13700000000", "导入公司", "跟进中", "华北", "下周回访"],
            ]
        )
        status, imported = self.request(
            "POST",
            "/api/import?filename=customers.xlsx",
            xlsx,
            {"Content-Type": "application/octet-stream"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(imported["created"], 1)

        status, listing = self.request("GET", "/api/customers?tag=" + quote("华北"))
        self.assertEqual(status, 200)
        self.assertEqual(listing["customers"][0]["name"], "王五")
        customer_id = listing["customers"][0]["id"]

        status, follow = self.request(
            "POST",
            f"/api/customers/{customer_id}/follow-ups",
            {"content": "已电话沟通"},
        )
        self.assertEqual(status, 201)
        self.assertEqual(follow["content"], "已电话沟通")

        status, detail = self.request("GET", f"/api/customers/{customer_id}")
        self.assertEqual(status, 200)
        self.assertEqual(detail["follow_ups"][0]["content"], "已电话沟通")

        status, contacts = self.request("GET", "/api/contact-list?tag=" + quote("华北"))
        self.assertEqual(status, 200)
        self.assertEqual(contacts["items"][0]["name"], "王五")
        self.assertIn("下周回访", contacts["items"][0]["script"])

        status, exported = self.request("GET", "/api/export.csv?tag=" + quote("华北"))
        self.assertEqual(status, 200)
        self.assertIn("王五".encode("utf-8"), exported)
        self.assertNotIn("李四".encode("utf-8"), exported)

        status, copied = self.request("POST", "/api/copy-log", {"name": "王五"})
        self.assertEqual(status, 200)
        self.assertTrue(copied["ok"])

        status, logs = self.request("GET", "/api/logs")
        self.assertEqual(status, 200)
        actions = [item["action"] for item in logs["logs"]]
        self.assertIn("导入客户", actions)
        self.assertIn("新增跟进记录", actions)
        self.assertIn("生成联系清单", actions)
        self.assertIn("复制联系信息", actions)


if __name__ == "__main__":
    unittest.main()
