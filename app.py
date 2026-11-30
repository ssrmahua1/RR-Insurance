from __future__ import annotations

import base64
import json
import os
import tempfile
import webbrowser
from datetime import date, datetime
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from backup import (
    create_combined_backup,
    get_backup_dir,
    list_backups,
    restore_combined_backup,
    set_backup_dir,
)
from db import (
    create_session,
    delete_session,
    get_company_commissions,
    get_conn,
    get_dropdowns,
    get_session_user,
    get_settings,
    hash_password,
    init_db,
    next_receipt_no,
    recalc_policy_payments,
    save_company_commissions,
    save_dropdowns,
    save_settings,
    verify_password,
)
from excel_sync import export_to_excel, import_from_excel
from reports import (
    compute_commission_payment_report,
    compute_customer_directory,
    compute_daily_weekly_report,
    compute_dashboard,
    compute_expiry_alerts,
    compute_insurer_report,
    compute_ledger_summary,
    compute_monthly_report,
    compute_renewal_pipeline,
    compute_vehicle_report,
    compute_yearly_report,
    load_all_payments,
    load_all_policies,
)

APP_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(APP_DIR, "templates")


def build_full_state(conn, year: int | None = None, from_date: str = "", to_date: str = "", alert_filter: str = "All Urgent (<=30d & Expired)") -> dict:
    policies = load_all_policies(conn)
    if year is None:
        year = date.today().year
    dashboard = compute_dashboard(conn, policies)
    return {
        "settings": get_settings(conn),
        "dropdowns": get_dropdowns(conn),
        "company_commissions": get_company_commissions(conn),
        "dashboard": dashboard,
        "policies": policies,
        "customers": compute_customer_directory(conn, policies),
        "alerts": compute_expiry_alerts(policies, alert_filter),
        "pipeline": compute_renewal_pipeline(policies),
        "commission_report": compute_commission_payment_report(policies),
        "monthly_report": compute_monthly_report(policies, year, from_date, to_date),
        "yearly_report": compute_yearly_report(policies),
        "insurer_report": compute_insurer_report(policies),
        "payments": load_all_payments(conn),
        "ledger": compute_ledger_summary(conn, dashboard["total_commission"]),
        "daily_weekly_report": compute_daily_weekly_report(policies),
        "vehicle_report": compute_vehicle_report(policies),
    }


def _attach_auto_backup(state: dict) -> dict:
    """Create a combined backup after a committed write and attach it to the response state."""
    try:
        backup_res = create_combined_backup()
        state["auto_backup"] = backup_res
        state["backups"] = list_backups(backup_res["backup_dir"])
        state["message"] = f"{state.get('message', '')} (Auto-backup saved: {backup_res['file_name']})".strip()
    except Exception as exc:
        state["auto_backup_error"] = str(exc)
        state["message"] = f"{state.get('message', '')} (Auto-backup warning: {exc})".strip()
    return state


def fetch_policies(conn, query=""):
    q = query.strip().lower()
    policies = load_all_policies(conn)
    if not q:
        return policies
    out = []
    for item in policies:
        hay = " ".join([
            item["record_id"], item["customer_id"], item["customer_name"],
            item["mobile"], item["alt_mobile"], item["vehicle_reg_no"],
            item["policy_number"], item["insurance_company"],
        ]).lower()
        if q in hay:
            out.append(item)
    return out


def upsert_customer(conn, data):
    mob = str(data.get("mobile", "")).strip()
    name = str(data.get("customer_name", "")).strip()
    alt = str(data.get("alt_mobile", "")).strip()
    email = str(data.get("email", "")).strip()
    addr = str(data.get("address", "")).strip()
    now = datetime.now().isoformat()

    existing = conn.execute("SELECT customer_id FROM customers WHERE mobile = ?", (mob,)).fetchone()
    if existing:
        cid = existing["customer_id"]
        conn.execute(
            """
            UPDATE customers SET customer_name=?, alt_mobile=COALESCE(NULLIF(?,''), alt_mobile),
            email=COALESCE(NULLIF(?,''), email), address=COALESCE(NULLIF(?,''), address), updated_at=?
            WHERE customer_id=?
            """,
            (name, alt, email, addr, now, cid),
        )
        return cid

    settings = get_settings(conn)
    prefix = settings.get("customer_id_prefix") or "RRC-"
    rows = conn.execute("SELECT customer_id FROM customers").fetchall()
    max_num = 0
    for r in rows:
        cid = r["customer_id"]
        if cid.startswith(prefix):
            try:
                max_num = max(max_num, int(cid[len(prefix):]))
            except ValueError:
                pass
    new_cid = f"{prefix}{max_num + 1:04d}"
    conn.execute(
        """
        INSERT INTO customers (customer_id, customer_name, mobile, alt_mobile, email, address, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (new_cid, name, mob, alt, email, addr, now, now),
    )
    return new_cid


def next_record_id(conn):
    settings = get_settings(conn)
    prefix = settings.get("policy_record_prefix") or "RRP-"
    rows = conn.execute("SELECT record_id FROM policies").fetchall()
    max_num = 0
    for r in rows:
        rid = r["record_id"]
        if rid.startswith(prefix):
            try:
                max_num = max(max_num, int(rid[len(prefix):]))
            except ValueError:
                pass
    return f"{prefix}{max_num + 1:04d}"


def validate_policy(conn, data, ignore_record_id=None):
    required = [
        ("entry_date", "Entry Date"),
        ("customer_name", "Customer Name"),
        ("mobile", "Mobile Number"),
        ("vehicle_category", "Vehicle Category"),
        ("vehicle_reg_no", "Vehicle Registration No."),
        ("vehicle_model", "Vehicle Make & Model"),
        ("insurance_company", "Insurance Company"),
        ("policy_type", "Policy Type"),
        ("policy_number", "Policy Number"),
        ("start_date", "Policy Start Date"),
        ("expiry_date", "Policy Expiry Date"),
    ]
    for key, label in required:
        if not str(data.get(key, "")).strip():
            return f"{label} is required."

    if len(str(data.get("mobile", "")).strip()) < 10:
        return "Mobile Number must be at least 10 digits."

    try:
        prem = float(data.get("premium") or 0)
    except ValueError:
        return "Invalid Premium Amount."
    if prem <= 0:
        return "Premium Amount must be greater than 0."

    if str(data["expiry_date"])[:10] < str(data["start_date"])[:10]:
        return "Policy Expiry Date cannot be before Start Date."

    pol_no = str(data["policy_number"]).strip()
    dup = conn.execute(
        "SELECT record_id FROM policies WHERE LOWER(policy_number) = LOWER(?)",
        (pol_no,),
    ).fetchone()
    if dup and dup["record_id"] != ignore_record_id:
        return f"Duplicate Policy Number '{pol_no}' already exists ({dup['record_id']})."

    return None


class AppHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _get_session_token(self):
        raw = self.headers.get("Cookie", "")
        c = cookies.SimpleCookie()
        c.load(raw)
        m = c.get("rr_session")
        return m.value if m else None

    def _current_user(self):
        return get_session_user(self._get_session_token())

    def _send_html(self, filename, status=200):
        path = os.path.join(TEMPLATES_DIR, filename)
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8").strip()
        return json.loads(raw) if raw else {}

    def do_GET(self):
        parsed = urlparse(self.path)
        user = self._current_user()

        if parsed.path == "/icon.svg":
            svg = (
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128">'
                '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
                '<stop offset="0%" stop-color="#0f172a"/><stop offset="100%" stop-color="#1d4ed8"/>'
                '</linearGradient></defs>'
                '<rect width="128" height="128" rx="28" fill="url(#g)"/>'
                '<path d="M64 16L102 30V60C102 85 86 105 64 114C42 105 26 85 26 60V30L64 16Z" '
                'fill="none" stroke="#ffffff" stroke-width="6" stroke-linejoin="round"/>'
                '<text x="64" y="75" text-anchor="middle" fill="#ffffff" '
                'font-family="Arial,sans-serif" font-size="36" font-weight="800">RR</text>'
                '</svg>'
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml")
            self.send_header("Content-Length", str(len(svg)))
            self.end_headers()
            self.wfile.write(svg)
            return

        if parsed.path == "/manifest.json":
            self._send_json(200, {
                "name": "RR Enterprises — Motor Insurance Suite",
                "short_name": "RR Insurance",
                "start_url": "/",
                "display": "standalone",
                "background_color": "#0f172a",
                "theme_color": "#0f172a",
                "icons": [
                    {"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml"}
                ],
            })
            return

        if parsed.path == "/simulator":
            self._send_html("simulator.html")
            return

        if parsed.path == "/login":
            if user:
                self.send_response(302)
                self.send_header("Location", "/")
                self.end_headers()
                return
            self._send_html("login.html")
            return

        if parsed.path == "/":
            if not user:
                self.send_response(302)
                self.send_header("Location", "/login")
                self.end_headers()
                return
            self._send_html("app.html")
            return

        if not user:
            self._send_json(401, {"error": "Unauthorized. Please login."})
            return

        if parsed.path == "/api/init":
            with get_conn() as conn:
                state = build_full_state(conn)
                state["user"] = user
                state["backup_dir"] = get_backup_dir()
                state["backups"] = list_backups()
                self._send_json(200, state)
            return

        if parsed.path == "/api/search":
            q = parse_qs(parsed.query).get("q", [""])[0]
            with get_conn() as conn:
                self._send_json(200, {"policies": fetch_policies(conn, q)})
            return

        if parsed.path == "/api/monthly_report":
            qs = parse_qs(parsed.query)
            try:
                year = int(qs.get("year", [str(date.today().year)])[0])
            except ValueError:
                year = date.today().year
            from_d = qs.get("from", [""])[0]
            to_d = qs.get("to", [""])[0]
            with get_conn() as conn:
                policies = load_all_policies(conn)
                self._send_json(200, compute_monthly_report(policies, year, from_d, to_d))
            return

        if parsed.path == "/api/alerts":
            af = parse_qs(parsed.query).get("filter", ["All Urgent (<=30d & Expired)"])[0]
            with get_conn() as conn:
                policies = load_all_policies(conn)
                self._send_json(200, compute_expiry_alerts(policies, af))
            return

        if parsed.path == "/api/backup/info":
            bdir = get_backup_dir()
            self._send_json(200, {"backup_dir": bdir, "backups": list_backups(bdir)})
            return

        if parsed.path == "/api/export_excel":
            with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
                tmp_path = tmp.name
            try:
                export_to_excel(tmp_path)
                with open(tmp_path, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                self.send_header("Content-Disposition", 'attachment; filename="RR_Enterprises_Export.xlsx"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            finally:
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            return

        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            data = self._read_json()

            if parsed.path == "/api/login":
                uname = str(data.get("username", "")).strip()
                pw = str(data.get("password", ""))
                with get_conn() as conn:
                    u = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
                if not u or not verify_password(pw, u["password_hash"]):
                    self._send_json(401, {"error": "Invalid username or password."})
                    return
                token = create_session(uname)
                self._send_json(
                    200,
                    {"message": "Login successful"},
                    extra_headers={"Set-Cookie": f"rr_session={token}; Path=/; HttpOnly; SameSite=Lax"},
                )
                return

            if parsed.path == "/api/logout":
                delete_session(self._get_session_token())
                self._send_json(
                    200,
                    {"message": "Logged out"},
                    extra_headers={"Set-Cookie": "rr_session=; Path=/; Max-Age=0; HttpOnly"},
                )
                return

            user = self._current_user()
            if not user:
                self._send_json(401, {"error": "Unauthorized. Please login."})
                return

            if parsed.path == "/api/change_password":
                old_pw = str(data.get("old_password", ""))
                new_pw = str(data.get("new_password", ""))
                if len(new_pw) < 4:
                    self._send_json(400, {"error": "New password must be at least 4 characters."})
                    return
                with get_conn() as conn:
                    u = conn.execute("SELECT * FROM users WHERE username = ?", (user["username"],)).fetchone()
                    if not u or not verify_password(old_pw, u["password_hash"]):
                        self._send_json(400, {"error": "Current password is incorrect."})
                        return
                    conn.execute("UPDATE users SET password_hash = ? WHERE username = ?", (hash_password(new_pw), user["username"]))
                self._send_json(200, {"message": "Password updated successfully."})
                return

            if parsed.path == "/api/settings":
                with get_conn() as conn:
                    updated = save_settings(conn, data)
                    self._send_json(200, {"message": "Business settings saved!", "settings": updated})
                return

            if parsed.path == "/api/dropdowns":
                with get_conn() as conn:
                    updated = save_dropdowns(conn, data)
                    self._send_json(200, {"message": "Dropdown lists updated!", "dropdowns": updated})
                return

            if parsed.path == "/api/save":
                with get_conn() as conn:
                    err = validate_policy(conn, data)
                    if err:
                        self._send_json(400, {"error": err})
                        return
                    cid = upsert_customer(conn, data)
                    rid = next_record_id(conn)
                    now = datetime.now().isoformat()
                    conn.execute(
                        """
                        INSERT INTO policies (
                            record_id, customer_id, entry_date, customer_name, mobile, alt_mobile, address, email,
                            agent, pdf_link, remarks, vehicle_category, vehicle_reg_no, vehicle_model,
                            insurance_company, policy_type, policy_number, prev_expiry_date, start_date, expiry_date,
                            idv, premium, amount_received, payment_status, commission_rate, renewal_status,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            rid, cid, str(data["entry_date"])[:10], str(data["customer_name"]).strip(),
                            str(data["mobile"]).strip(), str(data.get("alt_mobile", "")).strip(),
                            str(data.get("address", "")).strip(), str(data.get("email", "")).strip(),
                            str(data.get("agent", "Direct Walk-in")).strip(), str(data.get("pdf_link", "")).strip(),
                            str(data.get("remarks", "")).strip(), str(data["vehicle_category"]).strip(),
                            str(data["vehicle_reg_no"]).strip().upper(), str(data["vehicle_model"]).strip(),
                            str(data["insurance_company"]).strip(), str(data["policy_type"]).strip(),
                            str(data["policy_number"]).strip(), str(data.get("prev_expiry_date", "")).strip(),
                            str(data["start_date"])[:10], str(data["expiry_date"])[:10],
                            float(data.get("idv") or 0), float(data.get("premium") or 0),
                            float(data.get("amount_received") or 0), str(data.get("payment_status", "Paid")).strip(),
                            float(data.get("commission_rate") or 0.15), str(data.get("renewal_status", "Not Contacted")).strip(),
                            now, now,
                        ),
                    )
                    init_amt = float(data.get("amount_received") or 0)
                    if init_amt > 0:
                        rno = next_receipt_no(conn)
                        conn.execute(
                            """
                            INSERT INTO payments (receipt_no, record_id, customer_id, payment_date, amount, payment_mode, reference_no, notes, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                rno, rid, cid, str(data["entry_date"])[:10], init_amt,
                                str(data.get("payment_mode", "Cash")).strip() or "Cash",
                                str(data.get("payment_ref", "")).strip(),
                                "Initial payment on policy entry", now,
                            ),
                        )
                    state = build_full_state(conn)
                    state["saved_record_id"] = rid
                    state["message"] = f"Saved {rid} ({cid}) successfully!"
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/update":
                rid = str(data.get("record_id", "")).strip()
                if not rid:
                    self._send_json(400, {"error": "No Record ID loaded to update."})
                    return
                with get_conn() as conn:
                    err = validate_policy(conn, data, ignore_record_id=rid)
                    if err:
                        self._send_json(400, {"error": err})
                        return
                    cid = upsert_customer(conn, data)
                    now = datetime.now().isoformat()
                    conn.execute(
                        """
                        UPDATE policies SET
                            customer_id=?, entry_date=?, customer_name=?, mobile=?, alt_mobile=?, address=?, email=?,
                            agent=?, pdf_link=?, remarks=?, vehicle_category=?, vehicle_reg_no=?, vehicle_model=?,
                            insurance_company=?, policy_type=?, policy_number=?, prev_expiry_date=?, start_date=?, expiry_date=?,
                            idv=?, premium=?, amount_received=?, payment_status=?, commission_rate=?, renewal_status=?, updated_at=?
                        WHERE record_id=?
                        """,
                        (
                            cid, str(data["entry_date"])[:10], str(data["customer_name"]).strip(),
                            str(data["mobile"]).strip(), str(data.get("alt_mobile", "")).strip(),
                            str(data.get("address", "")).strip(), str(data.get("email", "")).strip(),
                            str(data.get("agent", "Direct Walk-in")).strip(), str(data.get("pdf_link", "")).strip(),
                            str(data.get("remarks", "")).strip(), str(data["vehicle_category"]).strip(),
                            str(data["vehicle_reg_no"]).strip().upper(), str(data["vehicle_model"]).strip(),
                            str(data["insurance_company"]).strip(), str(data["policy_type"]).strip(),
                            str(data["policy_number"]).strip(), str(data.get("prev_expiry_date", "")).strip(),
                            str(data["start_date"])[:10], str(data["expiry_date"])[:10],
                            float(data.get("idv") or 0), float(data.get("premium") or 0),
                            float(data.get("amount_received") or 0), str(data.get("payment_status", "Paid")).strip(),
                            float(data.get("commission_rate") or 0.15), str(data.get("renewal_status", "Not Contacted")).strip(),
                            now, rid,
                        ),
                    )
                    state = build_full_state(conn)
                    state["message"] = f"Updated {rid} successfully!"
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/update_renewal_status":
                rid = str(data.get("record_id", "")).strip()
                rstat = str(data.get("renewal_status", "")).strip()
                if not rid or not rstat:
                    self._send_json(400, {"error": "Record ID and Renewal Status are required."})
                    return
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE policies SET renewal_status = ?, updated_at = ? WHERE record_id = ?",
                        (rstat, datetime.now().isoformat(), rid),
                    )
                    state = build_full_state(conn)
                    state["message"] = f"Updated {rid} renewal status to '{rstat}'."
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/delete":
                rid = str(data.get("record_id", "")).strip()
                with get_conn() as conn:
                    conn.execute("DELETE FROM policies WHERE record_id = ?", (rid,))
                    state = build_full_state(conn)
                    state["message"] = f"Deleted {rid} successfully!"
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/customer/update":
                cid = str(data.get("customer_id", "")).strip()
                cname = str(data.get("customer_name", "")).strip()
                mobile = str(data.get("mobile", "")).strip()
                if not cid or not cname or len(mobile) < 10:
                    self._send_json(400, {"error": "Customer ID, Name, and 10-digit Mobile are required."})
                    return
                alt_mobile = str(data.get("alt_mobile", "")).strip()
                address = str(data.get("address", "")).strip()
                email = str(data.get("email", "")).strip()
                now = datetime.now().isoformat()
                with get_conn() as conn:
                    dup = conn.execute(
                        "SELECT customer_id, customer_name FROM customers WHERE mobile = ? AND customer_id != ?",
                        (mobile, cid),
                    ).fetchone()
                    if dup:
                        self._send_json(400, {"error": f"Duplicate Mobile! Already assigned to {dup['customer_name']} ({dup['customer_id']})."})
                        return
                    conn.execute(
                        """
                        UPDATE customers
                        SET customer_name=?, mobile=?, alt_mobile=?, address=?, email=?, updated_at=?
                        WHERE customer_id=?
                        """,
                        (cname, mobile, alt_mobile, address, email, now, cid),
                    )
                    conn.execute(
                        """
                        UPDATE policies
                        SET customer_name=?, mobile=?, alt_mobile=?, address=?, email=?, updated_at=?
                        WHERE customer_id=?
                        """,
                        (cname, mobile, alt_mobile, address, email, now, cid),
                    )
                    state = build_full_state(conn)
                    state["message"] = f"Customer {cid} ({cname}) updated!"
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/customer/delete":
                cid = str(data.get("customer_id", "")).strip()
                if not cid:
                    self._send_json(400, {"error": "Customer ID is required."})
                    return
                with get_conn() as conn:
                    conn.execute("DELETE FROM policies WHERE customer_id = ?", (cid,))
                    conn.execute("DELETE FROM customers WHERE customer_id = ?", (cid,))
                    state = build_full_state(conn)
                    state["message"] = f"Deleted customer {cid} and linked policies."
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/payment/add":
                rid = str(data.get("record_id", "")).strip()
                pdate = str(data.get("payment_date", "")).strip()[:10] or date.today().isoformat()
                pmode = str(data.get("payment_mode", "Cash")).strip() or "Cash"
                ref = str(data.get("reference_no", "")).strip()
                notes = str(data.get("notes", "")).strip()
                try:
                    amt = float(data.get("amount") or 0)
                except (TypeError, ValueError):
                    amt = 0.0
                if not rid or amt <= 0:
                    self._send_json(400, {"error": "Record ID and positive payment amount are required."})
                    return
                with get_conn() as conn:
                    pol = conn.execute("SELECT customer_id FROM policies WHERE record_id = ?", (rid,)).fetchone()
                    if not pol:
                        self._send_json(404, {"error": f"Policy {rid} not found."})
                        return
                    rno = next_receipt_no(conn)
                    conn.execute(
                        """
                        INSERT INTO payments (receipt_no, record_id, customer_id, payment_date, amount, payment_mode, reference_no, notes, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (rno, rid, pol["customer_id"], pdate, amt, pmode, ref, notes, datetime.now().isoformat()),
                    )
                    recalc_policy_payments(conn, rid)
                    state = build_full_state(conn)
                    state["message"] = f"Payment {rno} (INR {amt:,.2f} via {pmode}) recorded for {rid}!"
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/payment/delete":
                try:
                    pid = int(data.get("id") or 0)
                except (TypeError, ValueError):
                    pid = 0
                if pid <= 0:
                    self._send_json(400, {"error": "Valid payment ID is required."})
                    return
                with get_conn() as conn:
                    row = conn.execute("SELECT record_id, receipt_no FROM payments WHERE id = ?", (pid,)).fetchone()
                    if not row:
                        self._send_json(404, {"error": "Payment record not found."})
                        return
                    rid = row["record_id"]
                    rno = row["receipt_no"]
                    conn.execute("DELETE FROM payments WHERE id = ?", (pid,))
                    recalc_policy_payments(conn, rid)
                    state = build_full_state(conn)
                    state["message"] = f"Deleted payment receipt {rno} for {rid}."
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/ledger/add":
                edate = str(data.get("entry_date", "")).strip()[:10] or date.today().isoformat()
                etype = str(data.get("entry_type", "Expense")).strip()
                if etype not in ("Extra Income", "Expense"):
                    self._send_json(400, {"error": "Entry type must be 'Extra Income' or 'Expense'."})
                    return
                cat = str(data.get("category", "")).strip() or "General"
                desc = str(data.get("description", "")).strip()
                pmode = str(data.get("payment_mode", "Cash")).strip() or "Cash"
                try:
                    amt = float(data.get("amount") or 0)
                except (TypeError, ValueError):
                    amt = 0.0
                if amt <= 0:
                    self._send_json(400, {"error": "Amount must be greater than 0."})
                    return
                with get_conn() as conn:
                    conn.execute(
                        """
                        INSERT INTO business_ledger (entry_date, entry_type, category, description, amount, payment_mode, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (edate, etype, cat, desc, amt, pmode, datetime.now().isoformat()),
                    )
                    state = build_full_state(conn)
                    state["message"] = f"{etype} of INR {amt:,.2f} ({cat}) saved!"
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/ledger/delete":
                try:
                    lid = int(data.get("id") or 0)
                except (TypeError, ValueError):
                    lid = 0
                if lid <= 0:
                    self._send_json(400, {"error": "Valid ledger ID is required."})
                    return
                with get_conn() as conn:
                    conn.execute("DELETE FROM business_ledger WHERE id = ?", (lid,))
                    state = build_full_state(conn)
                    state["message"] = "Ledger entry deleted!"
                _attach_auto_backup(state)
                self._send_json(200, state)
                return

            if parsed.path == "/api/company_commissions":
                with get_conn() as conn:
                    updated = save_company_commissions(conn, data.get("company_commissions", {}))
                    self._send_json(200, {"message": "Company-wise commission rates updated!", "company_commissions": updated})
                return

            if parsed.path == "/api/backup/set_dir":
                new_dir = set_backup_dir(data.get("backup_dir", ""))
                self._send_json(200, {
                    "message": f"Backup folder set to: {new_dir}",
                    "backup_dir": new_dir,
                    "backups": list_backups(new_dir),
                })
                return

            if parsed.path == "/api/backup/create":
                target = data.get("backup_dir") or None
                res = create_combined_backup(target)
                self._send_json(200, {
                    "message": f"Combined Backup saved: {res['file_path']}",
                    "backup": res,
                    "backup_dir": res["backup_dir"],
                    "backups": list_backups(res["backup_dir"]),
                })
                return

            if parsed.path == "/api/backup/restore_file":
                fpath = str(data.get("file_path", "")).strip()
                res = restore_combined_backup(fpath)
                with get_conn() as conn:
                    state = build_full_state(conn)
                    state["message"] = f"Restored {res['policies_restored']} policies & {res['customers_restored']} customers!"
                    state["backup_dir"] = get_backup_dir()
                    state["backups"] = list_backups()
                    self._send_json(200, state)
                return

            if parsed.path == "/api/backup/upload_restore":
                b64 = data.get("file_base64", "")
                raw = base64.b64decode(b64)
                with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
                    tmp.write(raw)
                    tmp_path = tmp.name
                try:
                    res = restore_combined_backup(tmp_path)
                    with get_conn() as conn:
                        state = build_full_state(conn)
                        state["message"] = f"Backup Imported! Restored {res['policies_restored']} policies & {res['customers_restored']} customers."
                        state["backup_dir"] = get_backup_dir()
                        state["backups"] = list_backups()
                        self._send_json(200, state)
                finally:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                return

            if parsed.path == "/api/import_excel":
                b64 = data.get("file_base64", "")
                raw = base64.b64decode(b64)
                with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
                    tmp.write(raw)
                    tmp_path = tmp.name
                try:
                    res = import_from_excel(tmp_path)
                    with get_conn() as conn:
                        state = build_full_state(conn)
                        state["message"] = f"Excel Imported! {res['policies_imported']} policies & {res['customers_imported']} customers loaded."
                        self._send_json(200, state)
                finally:
                    if os.path.exists(tmp_path):
                        os.remove(tmp_path)
                return

            self.send_error(404)
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})


def _get_lan_ip() -> str:
    import socket
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return ""


def main():
    init_db()
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8770"))
    url = f"http://127.0.0.1:{port}"
    print(f"RR Enterprises Motor Insurance Suite running at {url}")
    if host == "0.0.0.0":
        lan_ip = _get_lan_ip()
        if lan_ip:
            print(f"Phone / Network URL -> http://{lan_ip}:{port}")
    print("Default Login -> Username: admin | Password: admin123")
    if os.environ.get("OPEN_BROWSER", "0") == "1":
        webbrowser.open(url)
    ThreadingHTTPServer((host, port), AppHandler).serve_forever()


if __name__ == "__main__":
    main()
