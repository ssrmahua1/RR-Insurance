from __future__ import annotations
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("RR_DATA_DIR") or os.path.join(APP_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "rr_insurance.db")
DEFAULT_BACKUP_DIR = os.environ.get("RR_BACKUP_DIR") or os.path.join(os.path.expanduser("~"), "Documents", "RR_Insurance_Backups")


def get_conn():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def hash_password(password: str, salt: str | None = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, hex_hash = stored.split("$", 1)
    except ValueError:
        return False
    expected = hash_password(password, salt)
    return hmac.compare_digest(expected, stored)


def init_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(DEFAULT_BACKUP_DIR, exist_ok=True)
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'admin',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                username TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS customers (
                customer_id TEXT PRIMARY KEY,
                customer_name TEXT NOT NULL,
                mobile TEXT UNIQUE NOT NULL,
                alt_mobile TEXT DEFAULT '',
                email TEXT DEFAULT '',
                address TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS policies (
                record_id TEXT PRIMARY KEY,
                customer_id TEXT NOT NULL,
                entry_date TEXT NOT NULL,
                customer_name TEXT NOT NULL,
                mobile TEXT NOT NULL,
                alt_mobile TEXT DEFAULT '',
                address TEXT DEFAULT '',
                email TEXT DEFAULT '',
                agent TEXT DEFAULT 'Direct Walk-in',
                pdf_link TEXT DEFAULT '',
                remarks TEXT DEFAULT '',
                vehicle_category TEXT NOT NULL,
                vehicle_reg_no TEXT NOT NULL,
                vehicle_model TEXT NOT NULL,
                insurance_company TEXT NOT NULL,
                policy_type TEXT NOT NULL,
                policy_number TEXT UNIQUE NOT NULL,
                prev_expiry_date TEXT DEFAULT '',
                start_date TEXT NOT NULL,
                expiry_date TEXT NOT NULL,
                idv REAL NOT NULL DEFAULT 0,
                premium REAL NOT NULL DEFAULT 0,
                amount_received REAL NOT NULL DEFAULT 0,
                payment_status TEXT NOT NULL DEFAULT 'Paid',
                commission_rate REAL NOT NULL DEFAULT 0.15,
                renewal_status TEXT NOT NULL DEFAULT 'Not Contacted',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                receipt_no TEXT UNIQUE NOT NULL,
                record_id TEXT NOT NULL,
                customer_id TEXT NOT NULL,
                payment_date TEXT NOT NULL,
                amount REAL NOT NULL,
                payment_mode TEXT NOT NULL DEFAULT 'Cash',
                reference_no TEXT DEFAULT '',
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (record_id) REFERENCES policies(record_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS business_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_date TEXT NOT NULL,
                entry_type TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT DEFAULT '',
                amount REAL NOT NULL,
                payment_mode TEXT NOT NULL DEFAULT 'Cash',
                created_at TEXT NOT NULL
            );
            """
        )

        # Backfill initial payment records for existing policies that have amount_received > 0 and no payment rows yet
        existing_paid = conn.execute(
            """
            SELECT p.record_id, p.customer_id, p.entry_date, p.amount_received, p.created_at
            FROM policies p
            WHERE p.amount_received > 0
              AND NOT EXISTS (SELECT 1 FROM payments pay WHERE pay.record_id = p.record_id)
            """
        ).fetchall()
        for row in existing_paid:
            rno = next_receipt_no(conn)
            conn.execute(
                """
                INSERT INTO payments (receipt_no, record_id, customer_id, payment_date, amount, payment_mode, reference_no, notes, created_at)
                VALUES (?, ?, ?, ?, ?, 'Cash', '', 'Initial recorded payment', ?)
                """,
                (rno, row["record_id"], row["customer_id"], row["entry_date"], float(row["amount_received"]), row["created_at"]),
            )

        # Default admin user if none exists
        cur = conn.execute("SELECT COUNT(*) FROM users")
        if cur.fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO users (username, full_name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
                ("admin", "RR Enterprises Admin", hash_password("admin123"), "admin", datetime.now().isoformat()),
            )

        defaults = {
            "business_name": "RR ENTERPRISES",
            "business_tagline": "Motor Vehicle Insurance & Renewal Desk",
            "business_phone": "+91 98765 43210",
            "support_email": "care@rrenterprises.in",
            "office_address": "Main Market Road, City Center",
            "customer_id_prefix": "RRC-",
            "policy_record_prefix": "RRP-",
            "default_alert_window": "30",
            "backup_dir": DEFAULT_BACKUP_DIR,
            "dropdowns_json": json.dumps(DEFAULT_DROPDOWNS),
            "company_commissions_json": json.dumps({}),
        }
        for k, v in defaults.items():
            conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))


DEFAULT_DROPDOWNS = {
    "vehicle_categories": ["Bike", "Private Car", "Commercial Vehicle", "Truck", "Bus", "Tractor", "Other"],
    "insurance_companies": [
        "ICICI Lombard", "HDFC ERGO", "Bajaj Allianz", "TATA AIG",
        "New India Assurance", "United India Insurance", "National Insurance",
        "Oriental Insurance", "Reliance General", "SBI General", "Go Digit",
        "ACKO General", "Cholamandalam MS", "Future Generali",
        "Royal Sundaram", "Kotak Mahindra General",
    ],
    "policy_types": [
        "Comprehensive (Package)", "Third Party (TP)",
        "Standalone Own Damage (OD)", "Zero Depreciation (Bumper-to-Bumper)",
        "Commercial Package", "Liability Only",
    ],
    "payment_statuses": ["Paid", "Pending", "Partial"],
    "agents": [
        "Direct Walk-in", "Owner / Self", "WhatsApp Inquiry", "Referral",
        "Sub-Agent 1", "Sub-Agent 2", "Dealer Tie-up", "Renewal Call",
    ],
    "renewal_statuses": [
        "Not Contacted", "WhatsApp Sent", "Called - Follow Up",
        "Quote Shared", "Payment Awaited", "Renewed", "Lost / Switched",
    ],
}


def get_settings(conn) -> dict:
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    out = {r["key"]: r["value"] for r in rows}
    out.pop("dropdowns_json", None)
    return out


def save_settings(conn, updates: dict) -> dict:
    allowed = {
        "business_name", "business_tagline", "business_phone",
        "support_email", "office_address", "customer_id_prefix",
        "policy_record_prefix", "default_alert_window",
    }
    for k, v in updates.items():
        if k in allowed:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, str(v).strip()))
    return get_settings(conn)


def get_dropdowns(conn) -> dict:
    row = conn.execute("SELECT value FROM settings WHERE key = 'dropdowns_json'").fetchone()
    if not row:
        return {k: list(v) for k, v in DEFAULT_DROPDOWNS.items()}
    try:
        parsed = json.loads(row["value"])
        for k, v in DEFAULT_DROPDOWNS.items():
            if k not in parsed or not isinstance(parsed[k], list):
                parsed[k] = list(v)
        return parsed
    except Exception:
        return {k: list(v) for k, v in DEFAULT_DROPDOWNS.items()}


def save_dropdowns(conn, dropdowns: dict) -> dict:
    cleaned = {}
    for k, default_list in DEFAULT_DROPDOWNS.items():
        items = dropdowns.get(k, default_list)
        if not isinstance(items, list):
            items = default_list
        seen = []
        for item in items:
            s = str(item).strip()
            if s and s not in seen:
                seen.append(s)
        cleaned[k] = seen or list(default_list)
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('dropdowns_json', ?)",
        (json.dumps(cleaned),),
    )
    return cleaned


def create_session(username: str) -> str:
    token = secrets.token_urlsafe(32)
    exp = (datetime.now() + timedelta(days=7)).isoformat()
    with get_conn() as conn:
        conn.execute("INSERT INTO sessions (token, username, expires_at) VALUES (?, ?, ?)", (token, username, exp))
    return token


def get_session_user(token: str | None):
    if not token:
        return None
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT u.username, u.full_name, u.role, s.expires_at
            FROM sessions s
            JOIN users u ON u.username = s.username
            WHERE s.token = ?
            """,
            (token,),
        ).fetchone()
        if not row:
            return None
        if datetime.fromisoformat(row["expires_at"]) < datetime.now():
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            return None
        return {"username": row["username"], "full_name": row["full_name"], "role": row["role"]}


def delete_session(token: str | None):
    if not token:
        return
    with get_conn() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))


def next_receipt_no(conn) -> str:
    """Generate the next sequential payment receipt number (e.g. RCP-0001)."""
    rows = conn.execute("SELECT receipt_no FROM payments").fetchall()
    max_num = 0
    for r in rows:
        val = str(r["receipt_no"] or "")
        if "-" in val:
            tail = val.split("-")[-1]
            if tail.isdigit():
                max_num = max(max_num, int(tail))
    return f"RCP-{max_num + 1:04d}"


def recalc_policy_payments(conn, record_id: str) -> None:
    """Recalculate a policy's amount_received and payment_status from its payment entries."""
    pol = conn.execute("SELECT premium FROM policies WHERE record_id = ?", (record_id,)).fetchone()
    if not pol:
        return
    total_paid = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM payments WHERE record_id = ?",
        (record_id,),
    ).fetchone()["total"]
    premium = float(pol["premium"] or 0)
    if total_paid <= 0:
        status = "Pending"
    elif total_paid + 0.01 >= premium and premium > 0:
        status = "Paid"
    elif total_paid > 0:
        status = "Partial" if premium > total_paid else "Paid"
    conn.execute(
        "UPDATE policies SET amount_received = ?, payment_status = ?, updated_at = ? WHERE record_id = ?",
        (round(float(total_paid), 2), status, datetime.now().isoformat(), record_id),
    )


def get_company_commissions(conn) -> dict[str, float]:
    """Return configured default commission rates keyed by insurance company name."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'company_commissions_json'").fetchone()
    if not row:
        return {}
    try:
        parsed = json.loads(row["value"])
        if isinstance(parsed, dict):
            return {str(k): float(v) for k, v in parsed.items() if str(k).strip()}
    except Exception:
        pass
    return {}


def save_company_commissions(conn, mapping: dict) -> dict[str, float]:
    """Persist company-wise default commission rates."""
    cleaned: dict[str, float] = {}
    for k, v in (mapping or {}).items():
        name = str(k).strip()
        if not name:
            continue
        try:
            rate = float(v)
        except (TypeError, ValueError):
            continue
        if rate > 1:
            rate = round(rate / 100.0, 4)
        cleaned[name] = max(0.0, min(1.0, round(rate, 4)))
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES ('company_commissions_json', ?)",
        (json.dumps(cleaned),),
    )
    return cleaned
