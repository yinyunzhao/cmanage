#!/usr/bin/env python3
"""CManage: local customer records manager for Windows."""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
import sys
import threading
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "customers.db"
HOST = "127.0.0.1"
PORT = 8765

STATUSES = ("lead", "following", "won", "lost")
SOURCES = ("manual", "referral", "event", "website", "other")
CSV_FIELDS = (
    "name",
    "phone",
    "email",
    "company",
    "title",
    "wechat",
    "address",
    "tags",
    "status",
    "source",
    "next_follow_up",
    "notes",
)
MAX_BODY = 2 * 1024 * 1024
FIELD_LIMITS = {
    "name": 80,
    "phone": 40,
    "email": 120,
    "company": 120,
    "title": 80,
    "wechat": 80,
    "address": 200,
    "tags": 200,
    "status": 20,
    "source": 20,
    "next_follow_up": 20,
    "notes": 4000,
}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def db():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS customers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT NOT NULL DEFAULT '',
                email TEXT NOT NULL DEFAULT '',
                company TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                wechat TEXT NOT NULL DEFAULT '',
                address TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'lead',
                source TEXT NOT NULL DEFAULT 'manual',
                next_follow_up TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_customers_status ON customers(status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_customers_follow ON customers(next_follow_up)"
        )


def row_to_dict(row: sqlite3.Row) -> dict:
    return {key: row[key] for key in row.keys()}


def clip(value: object, limit: int) -> str:
    text = "" if value is None else str(value).strip()
    return text[:limit]


def normalize_payload(payload: dict, partial: bool = False) -> dict:
    data = {}
    for field, limit in FIELD_LIMITS.items():
        if field not in payload:
            if partial:
                continue
            data[field] = "" if field != "status" and field != "source" else (
                "lead" if field == "status" else "manual"
            )
            continue
        data[field] = clip(payload.get(field), limit)

    if "status" in data and not data["status"]:
        data["status"] = "lead"
    if "source" in data and not data["source"]:
        data["source"] = "manual"
    if "name" in data and not data["name"]:
        raise ValueError("客户姓名不能为空")
    if not partial and not data.get("name"):
        raise ValueError("客户姓名不能为空")
    if "status" in data and data["status"] not in STATUSES:
        raise ValueError("客户状态无效")
    if "source" in data and data["source"] not in SOURCES:
        raise ValueError("客户来源无效")
    if "next_follow_up" in data and data["next_follow_up"]:
        try:
            datetime.strptime(data["next_follow_up"], "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("跟进日期格式应为 YYYY-MM-DD") from exc
    return data


def list_customers(query: str = "", status: str = "", tag: str = "") -> list[dict]:
    sql = "SELECT * FROM customers WHERE 1=1"
    params: list[object] = []
    if query:
        like = f"%{query}%"
        sql += (
            " AND (name LIKE ? OR phone LIKE ? OR email LIKE ? OR company LIKE ?"
            " OR wechat LIKE ? OR tags LIKE ? OR notes LIKE ?)"
        )
        params.extend([like] * 7)
    if status:
        if status not in STATUSES:
            raise ValueError("客户状态无效")
        sql += " AND status = ?"
        params.append(status)
    if tag:
        sql += " AND (',' || replace(tags, ' ', '') || ',') LIKE ?"
        params.append(f"%,{tag.replace(' ', '')},%")
    sql += " ORDER BY updated_at DESC, id DESC"
    with db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [row_to_dict(row) for row in rows]


def get_customer(customer_id: int) -> dict | None:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM customers WHERE id = ?", (customer_id,)
        ).fetchone()
    return row_to_dict(row) if row else None


def create_customer(payload: dict) -> dict:
    data = normalize_payload(payload)
    now = utc_now()
    columns = list(CSV_FIELDS) + ["created_at", "updated_at"]
    values = [data[field] for field in CSV_FIELDS] + [now, now]
    placeholders = ", ".join("?" for _ in columns)
    with db() as conn:
        cursor = conn.execute(
            f"INSERT INTO customers ({', '.join(columns)}) VALUES ({placeholders})",
            values,
        )
        customer_id = cursor.lastrowid
    customer = get_customer(int(customer_id))
    assert customer is not None
    return customer


def update_customer(customer_id: int, payload: dict) -> dict | None:
    existing = get_customer(customer_id)
    if not existing:
        return None
    data = normalize_payload(payload, partial=True)
    if not data:
        return existing
    data["updated_at"] = utc_now()
    assignments = ", ".join(f"{field} = ?" for field in data)
    values = list(data.values()) + [customer_id]
    with db() as conn:
        conn.execute(
            f"UPDATE customers SET {assignments} WHERE id = ?",
            values,
        )
    return get_customer(customer_id)


def delete_customer(customer_id: int) -> bool:
    with db() as conn:
        cursor = conn.execute("DELETE FROM customers WHERE id = ?", (customer_id,))
        return cursor.rowcount > 0


def stats() -> dict:
    today = datetime.now().strftime("%Y-%m-%d")
    with db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
        by_status = {
            row["status"]: row["count"]
            for row in conn.execute(
                "SELECT status, COUNT(*) AS count FROM customers GROUP BY status"
            )
        }
        due_today = conn.execute(
            "SELECT COUNT(*) FROM customers WHERE next_follow_up = ?",
            (today,),
        ).fetchone()[0]
        overdue = conn.execute(
            """
            SELECT COUNT(*) FROM customers
            WHERE next_follow_up != '' AND next_follow_up < ?
              AND status IN ('lead', 'following')
            """,
            (today,),
        ).fetchone()[0]
    return {
        "total": total,
        "lead": by_status.get("lead", 0),
        "following": by_status.get("following", 0),
        "won": by_status.get("won", 0),
        "lost": by_status.get("lost", 0),
        "due_today": due_today,
        "overdue": overdue,
        "today": today,
    }


def export_csv() -> bytes:
    rows = list_customers()
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(CSV_FIELDS), extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: row.get(field, "") for field in CSV_FIELDS})
    return buffer.getvalue().encode("utf-8-sig")


def import_csv(raw: bytes) -> dict:
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "name" not in [name.strip() for name in reader.fieldnames]:
        raise ValueError("CSV 必须包含 name 列")
    created = 0
    skipped = 0
    errors: list[str] = []
    for index, row in enumerate(reader, start=2):
        payload = {field: (row.get(field) or "").strip() for field in CSV_FIELDS}
        if not payload["name"]:
            skipped += 1
            continue
        try:
            create_customer(payload)
            created += 1
        except ValueError as exc:
            errors.append(f"第 {index} 行：{exc}")
    return {"created": created, "skipped": skipped, "errors": errors}


class CManageHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self.send_json({"ok": True})
            return
        if parsed.path == "/api/stats":
            self.send_json(stats())
            return
        if parsed.path == "/api/customers":
            params = parse_qs(parsed.query)
            try:
                customers = list_customers(
                    query=(params.get("q") or [""])[0].strip(),
                    status=(params.get("status") or [""])[0].strip(),
                    tag=(params.get("tag") or [""])[0].strip(),
                )
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            self.send_json({"customers": customers})
            return
        if parsed.path.startswith("/api/customers/"):
            customer_id = self.parse_id(parsed.path)
            if customer_id is None:
                self.send_json({"error": "客户编号无效"}, 400)
                return
            customer = get_customer(customer_id)
            if not customer:
                self.send_json({"error": "客户不存在"}, 404)
                return
            self.send_json(customer)
            return
        if parsed.path == "/api/export.csv":
            payload = export_csv()
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header(
                "Content-Disposition", 'attachment; filename="customers.csv"'
            )
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if parsed.path == "/":
            self.path = "/index.html"
        super().do_GET()

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/customers":
            try:
                customer = create_customer(self.read_json())
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            self.send_json(customer, 201)
            return
        if parsed.path == "/api/import.csv":
            try:
                result = import_csv(self.read_body())
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            except UnicodeDecodeError:
                self.send_json({"error": "CSV 请使用 UTF-8 编码"}, 400)
                return
            self.send_json(result)
            return
        self.send_json({"error": "接口不存在"}, 404)

    def do_PUT(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/customers/"):
            customer_id = self.parse_id(parsed.path)
            if customer_id is None:
                self.send_json({"error": "客户编号无效"}, 400)
                return
            try:
                customer = update_customer(customer_id, self.read_json())
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            if not customer:
                self.send_json({"error": "客户不存在"}, 404)
                return
            self.send_json(customer)
            return
        self.send_json({"error": "接口不存在"}, 404)

    def do_DELETE(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path.startswith("/api/customers/"):
            customer_id = self.parse_id(parsed.path)
            if customer_id is None:
                self.send_json({"error": "客户编号无效"}, 400)
                return
            if not delete_customer(customer_id):
                self.send_json({"error": "客户不存在"}, 404)
                return
            self.send_json({"ok": True})
            return
        self.send_json({"error": "接口不存在"}, 404)

    def parse_id(self, path: str) -> int | None:
        raw = path.rsplit("/", 1)[-1]
        if not raw.isdigit():
            return None
        return int(raw)

    def read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length < 0 or length > MAX_BODY:
            raise ValueError("请求内容过大")
        return self.rfile.read(length) if length else b""

    def read_json(self) -> dict:
        raw = self.read_body()
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("JSON 格式无效") from exc
        if not isinstance(payload, dict):
            raise ValueError("JSON 必须是对象")
        return payload

    def send_json(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), CManageHandler)
    url = f"http://{HOST}:{PORT}"
    print(f"CManage 已启动：{url}")
    print("数据文件：", DB_PATH)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
    finally:
        server.server_close()


if __name__ == "__main__":
    os.chdir(ROOT)
    main()
