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
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "customers.db"
HOST = "127.0.0.1"
PORT = 8765

STATUSES = ("lead", "following", "won", "lost")
SOURCES = ("manual", "referral", "event", "website", "other")
STATUS_LABELS = {
    "lead": "潜在客户",
    "following": "跟进中",
    "won": "已成交",
    "lost": "已流失",
}
SOURCE_LABELS = {
    "manual": "手动录入",
    "referral": "转介绍",
    "event": "活动/展会",
    "website": "网站",
    "other": "其他",
}
STATUS_ALIASES = {label: key for key, label in STATUS_LABELS.items()}
SOURCE_ALIASES = {label: key for key, label in SOURCE_LABELS.items()}
HEADER_ALIASES = {
    "name": "name",
    "姓名": "name",
    "客户姓名": "name",
    "phone": "phone",
    "电话": "phone",
    "手机": "phone",
    "email": "email",
    "邮箱": "email",
    "company": "company",
    "公司": "company",
    "title": "title",
    "职位": "title",
    "wechat": "wechat",
    "微信": "wechat",
    "address": "address",
    "地址": "address",
    "tags": "tags",
    "标签": "tags",
    "status": "status",
    "状态": "status",
    "跟进状态": "status",
    "source": "source",
    "来源": "source",
    "next_follow_up": "next_follow_up",
    "下次跟进": "next_follow_up",
    "下次跟进时间": "next_follow_up",
    "notes": "notes",
    "备注": "notes",
}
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
MAX_BODY = 8 * 1024 * 1024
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
XLSX_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def local_now() -> datetime:
    return datetime.now().replace(second=0, microsecond=0)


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
            """
            CREATE TABLE IF NOT EXISTS follow_ups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY(customer_id) REFERENCES customers(id) ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_customers_status ON customers(status)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_customers_follow ON customers(next_follow_up)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_follow_ups_customer ON follow_ups(customer_id)"
        )


def row_to_dict(row: sqlite3.Row) -> dict:
    return {key: row[key] for key in row.keys()}


def clip(value: object, limit: int) -> str:
    text = "" if value is None else str(value).strip()
    return text[:limit]


def normalize_follow_up(value: str) -> str:
    text = value.strip().replace(" ", "T")
    if not text:
        return ""
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.strftime(fmt)
        except ValueError:
            continue
    raise ValueError("跟进时间格式应为 YYYY-MM-DD 或 YYYY-MM-DDTHH:MM")


def normalize_status(value: str) -> str:
    text = value.strip()
    return STATUS_ALIASES.get(text, text)


def normalize_source(value: str) -> str:
    text = value.strip()
    return SOURCE_ALIASES.get(text, text)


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

    if "status" in data:
        data["status"] = normalize_status(data["status"]) or "lead"
    if "source" in data:
        data["source"] = normalize_source(data["source"]) or "manual"
    if "name" in data and not data["name"]:
        raise ValueError("客户姓名不能为空")
    if not partial and not data.get("name"):
        raise ValueError("客户姓名不能为空")
    if "status" in data and data["status"] not in STATUSES:
        raise ValueError("客户状态无效")
    if "source" in data and data["source"] not in SOURCES:
        raise ValueError("客户来源无效")
    if "next_follow_up" in data:
        data["next_follow_up"] = normalize_follow_up(data["next_follow_up"])
    return data


def log_activity(action: str, detail: str = "") -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO activity_logs (action, detail, created_at) VALUES (?, ?, ?)",
            (action, clip(detail, 500), utc_now()),
        )


def list_logs(limit: int = 100) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 300)),),
        ).fetchall()
    return [row_to_dict(row) for row in rows]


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
        status = normalize_status(status)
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


def create_customer(payload: dict, log: bool = True) -> dict:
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
    if log:
        log_activity("新增客户", customer["name"])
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
    customer = get_customer(customer_id)
    if customer:
        log_activity("更新客户", customer["name"])
    return customer


def delete_customer(customer_id: int) -> bool:
    existing = get_customer(customer_id)
    if not existing:
        return False
    with db() as conn:
        conn.execute("DELETE FROM follow_ups WHERE customer_id = ?", (customer_id,))
        cursor = conn.execute("DELETE FROM customers WHERE id = ?", (customer_id,))
        deleted = cursor.rowcount > 0
    if deleted:
        log_activity("删除客户", existing["name"])
    return deleted


def list_follow_ups(customer_id: int) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            """
            SELECT * FROM follow_ups
            WHERE customer_id = ?
            ORDER BY id DESC
            """,
            (customer_id,),
        ).fetchall()
    return [row_to_dict(row) for row in rows]


def add_follow_up(customer_id: int, content: str) -> dict:
    customer = get_customer(customer_id)
    if not customer:
        raise ValueError("客户不存在")
    text = clip(content, 2000)
    if not text:
        raise ValueError("跟进记录不能为空")
    now = utc_now()
    with db() as conn:
        cursor = conn.execute(
            "INSERT INTO follow_ups (customer_id, content, created_at) VALUES (?, ?, ?)",
            (customer_id, text, now),
        )
        follow_id = cursor.lastrowid
        conn.execute(
            "UPDATE customers SET updated_at = ? WHERE id = ?",
            (now, customer_id),
        )
        row = conn.execute(
            "SELECT * FROM follow_ups WHERE id = ?", (follow_id,)
        ).fetchone()
    log_activity("新增跟进记录", f"{customer['name']}：{text[:40]}")
    return row_to_dict(row)


def follow_up_date(value: str) -> str:
    return value[:10] if value else ""


def is_due_today(value: str, today: str) -> bool:
    return follow_up_date(value) == today


def is_overdue(value: str, now: datetime) -> bool:
    if not value:
        return False
    if len(value) == 10:
        return value < now.strftime("%Y-%m-%d")
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M") < now
    except ValueError:
        return follow_up_date(value) < now.strftime("%Y-%m-%d")


def stats() -> dict:
    now = local_now()
    today = now.strftime("%Y-%m-%d")
    customers = list_customers()
    by_status = {key: 0 for key in STATUSES}
    due_today = 0
    overdue = 0
    for item in customers:
        by_status[item["status"]] = by_status.get(item["status"], 0) + 1
        if is_due_today(item["next_follow_up"], today):
            due_today += 1
        if item["status"] in ("lead", "following") and is_overdue(item["next_follow_up"], now):
            overdue += 1
    return {
        "total": len(customers),
        "lead": by_status.get("lead", 0),
        "following": by_status.get("following", 0),
        "won": by_status.get("won", 0),
        "lost": by_status.get("lost", 0),
        "due_today": due_today,
        "overdue": overdue,
        "today": today,
    }


def suggested_script(customer: dict) -> str:
    name = customer.get("name") or "您好"
    notes = (customer.get("notes") or "").strip()
    company = (customer.get("company") or "").strip()
    prefix = f"{name}您好"
    if company:
        prefix += f"，关于{company}的沟通"
    else:
        prefix += "，想跟您确认一下近况"
    if notes:
        return f"{prefix}。此前备注：{notes}。方便时请回复，谢谢。"
    return f"{prefix}。方便时请回复，谢谢。"


def contact_text(customer: dict, script: str | None = None) -> str:
    lines = [
        f"姓名：{customer.get('name') or ''}",
        f"电话：{customer.get('phone') or '未填写'}",
        f"微信：{customer.get('wechat') or '未填写'}",
        f"备注：{customer.get('notes') or '无'}",
        f"建议话术：{script or suggested_script(customer)}",
    ]
    return "\n".join(lines)


def contact_list(query: str = "", status: str = "", tag: str = "") -> list[dict]:
    items = []
    for customer in list_customers(query, status, tag):
        script = suggested_script(customer)
        items.append(
            {
                "id": customer["id"],
                "name": customer["name"],
                "notes": customer.get("notes") or "",
                "phone": customer.get("phone") or "",
                "wechat": customer.get("wechat") or "",
                "script": script,
                "copy_text": contact_text(customer, script),
            }
        )
    return items


def export_csv(query: str = "", status: str = "", tag: str = "") -> bytes:
    rows = list_customers(query, status, tag)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(CSV_FIELDS), extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({field: row.get(field, "") for field in CSV_FIELDS})
    log_activity("导出客户", f"{len(rows)} 条")
    return buffer.getvalue().encode("utf-8-sig")


def canonicalize_headers(headers: list[str]) -> list[str]:
    mapped = []
    for header in headers:
        key = HEADER_ALIASES.get((header or "").strip())
        mapped.append(key or (header or "").strip())
    return mapped


def import_rows(rows: list[dict], start_line: int = 2) -> dict:
    created = 0
    skipped = 0
    errors: list[str] = []
    for index, row in enumerate(rows, start=start_line):
        payload = {field: str(row.get(field) or "").strip() for field in CSV_FIELDS}
        if not payload["name"]:
            skipped += 1
            continue
        try:
            create_customer(payload, log=False)
            created += 1
        except ValueError as exc:
            errors.append(f"第 {index} 行：{exc}")
    log_activity("导入客户", f"成功 {created} 条，跳过 {skipped} 条，失败 {len(errors)} 条")
    return {"created": created, "skipped": skipped, "errors": errors}


def import_csv(raw: bytes) -> dict:
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV 必须包含表头")
    headers = canonicalize_headers([name.strip() for name in reader.fieldnames])
    if "name" not in headers:
        raise ValueError("CSV 必须包含 name 或 姓名 列")
    rows = []
    for raw_row in reader:
        mapped = {}
        for original, canonical in zip(reader.fieldnames, headers):
            mapped[canonical] = raw_row.get(original)
        rows.append(mapped)
    return import_rows(rows)


def excel_serial_to_text(value: str) -> str:
    try:
        serial = float(value)
    except ValueError:
        return value
    if serial < 20000 or serial > 80000:
        return value
    base = datetime(1899, 12, 30)
    converted = base + timedelta(days=serial)
    if converted.hour or converted.minute:
        return converted.strftime("%Y-%m-%dT%H:%M")
    return converted.strftime("%Y-%m-%d")


def cell_text(cell: ET.Element, shared: list[str]) -> str:
    cell_type = cell.attrib.get("t")
    if cell_type == "inlineStr":
        texts = [node.text or "" for node in cell.findall(".//m:t", XLSX_NS)]
        return "".join(texts).strip()
    value_node = cell.find("m:v", XLSX_NS)
    raw = "" if value_node is None or value_node.text is None else value_node.text
    if cell_type == "s":
        try:
            return shared[int(raw)].strip()
        except (ValueError, IndexError):
            return ""
    return raw.strip()


def column_index(cell_ref: str) -> int:
    index = 0
    for char in cell_ref:
        if not char.isalpha():
            break
        index = index * 26 + (ord(char.upper()) - 64)
    return index


def read_shared_strings(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    values = []
    for item in root.findall("m:si", XLSX_NS):
        texts = [node.text or "" for node in item.findall(".//m:t", XLSX_NS)]
        values.append("".join(texts))
    return values


def first_sheet_path(archive: zipfile.ZipFile) -> str:
    names = [name for name in archive.namelist() if name.startswith("xl/worksheets/sheet")]
    if not names:
        raise ValueError("Excel 文件中没有工作表")
    names.sort()
    return names[0]


def import_xlsx(raw: bytes) -> dict:
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValueError("Excel 文件无效，请使用 .xlsx 格式") from exc
    with archive:
        shared = read_shared_strings(archive)
        sheet = ET.fromstring(archive.read(first_sheet_path(archive)))
    rows_map: dict[int, dict[int, str]] = {}
    for cell in sheet.findall(".//m:c", XLSX_NS):
        ref = cell.attrib.get("r") or ""
        if not ref:
            continue
        row_number = int("".join(char for char in ref if char.isdigit()) or "0")
        rows_map.setdefault(row_number, {})[column_index(ref)] = cell_text(cell, shared)
    if not rows_map:
        raise ValueError("Excel 工作表是空的")
    header_row = rows_map[min(rows_map)]
    max_col = max(header_row) if header_row else 0
    headers = canonicalize_headers([header_row.get(index, "") for index in range(1, max_col + 1)])
    if "name" not in headers:
        raise ValueError("Excel 必须包含 name 或 姓名 列")
    records = []
    for row_number in sorted(rows_map):
        if row_number == min(rows_map):
            continue
        values = rows_map[row_number]
        record = {}
        for index, header in enumerate(headers, start=1):
            value = values.get(index, "")
            if header == "next_follow_up":
                value = excel_serial_to_text(value)
            record[header] = value
        records.append(record)
    return import_rows(records, start_line=min(rows_map) + 1)


def import_table(raw: bytes, filename: str = "") -> dict:
    lower = filename.lower()
    if lower.endswith(".xlsx"):
        return import_xlsx(raw)
    if lower.endswith(".xls"):
        raise ValueError("暂不支持旧版 .xls，请另存为 .xlsx 或 CSV")
    if lower.endswith(".csv") or not lower:
        return import_csv(raw)
    raise ValueError("仅支持 CSV 或 Excel（.xlsx）文件")


class CManageHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), format % args))

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def query_filters(self, parsed) -> tuple[str, str, str]:
        params = parse_qs(parsed.query)
        return (
            (params.get("q") or [""])[0].strip(),
            (params.get("status") or [""])[0].strip(),
            (params.get("tag") or [""])[0].strip(),
        )

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self.send_json({"ok": True})
            return
        if parsed.path == "/api/stats":
            self.send_json(stats())
            return
        if parsed.path == "/api/logs":
            self.send_json({"logs": list_logs()})
            return
        if parsed.path == "/api/customers":
            try:
                customers = list_customers(*self.query_filters(parsed))
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            self.send_json({"customers": customers})
            return
        if parsed.path == "/api/contact-list":
            try:
                items = contact_list(*self.query_filters(parsed))
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            log_activity("生成联系清单", f"{len(items)} 条")
            self.send_json({"items": items})
            return
        if parsed.path.startswith("/api/customers/") and parsed.path.endswith("/follow-ups"):
            customer_id = self.parse_id(parsed.path[: -len("/follow-ups")])
            if customer_id is None:
                self.send_json({"error": "客户编号无效"}, 400)
                return
            if not get_customer(customer_id):
                self.send_json({"error": "客户不存在"}, 404)
                return
            self.send_json({"follow_ups": list_follow_ups(customer_id)})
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
            customer["follow_ups"] = list_follow_ups(customer_id)
            self.send_json(customer)
            return
        if parsed.path == "/api/export.csv":
            try:
                payload = export_csv(*self.query_filters(parsed))
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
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
        if parsed.path in ("/api/import.csv", "/api/import"):
            params = parse_qs(parsed.query)
            filename = (params.get("filename") or [""])[0]
            try:
                result = import_table(self.read_body(), filename or "import.csv")
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            except UnicodeDecodeError:
                self.send_json({"error": "CSV 请使用 UTF-8 编码"}, 400)
                return
            self.send_json(result)
            return
        if parsed.path.startswith("/api/customers/") and parsed.path.endswith("/follow-ups"):
            customer_id = self.parse_id(parsed.path[: -len("/follow-ups")])
            if customer_id is None:
                self.send_json({"error": "客户编号无效"}, 400)
                return
            try:
                payload = self.read_json()
                follow_up = add_follow_up(customer_id, str(payload.get("content") or ""))
            except ValueError as exc:
                status = 404 if str(exc) == "客户不存在" else 400
                self.send_json({"error": str(exc)}, status)
                return
            self.send_json(follow_up, 201)
            return
        if parsed.path == "/api/copy-log":
            try:
                payload = self.read_json()
            except ValueError as exc:
                self.send_json({"error": str(exc)}, 400)
                return
            name = clip(payload.get("name"), 80) or "未命名客户"
            log_activity("复制联系信息", name)
            self.send_json({"ok": True})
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
        raw = path.rstrip("/").rsplit("/", 1)[-1]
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
