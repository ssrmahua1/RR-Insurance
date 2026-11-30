from __future__ import annotations
import json
import os
import tempfile
import zipfile
from datetime import datetime
from db import DB_PATH, DEFAULT_BACKUP_DIR, get_conn
from excel_sync import export_to_excel


def get_backup_dir() -> str:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key = 'backup_dir'").fetchone()
        bdir = row["value"] if row else DEFAULT_BACKUP_DIR
    os.makedirs(bdir, exist_ok=True)
    return bdir


def set_backup_dir(path: str) -> str:
    clean = os.path.expanduser(path.strip())
    if not clean:
        raise ValueError("Backup folder path cannot be empty.")
    os.makedirs(clean, exist_ok=True)
    with get_conn() as conn:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('backup_dir', ?)", (clean,))
    return clean


def create_combined_backup(target_dir: str | None = None) -> dict:
    bdir = set_backup_dir(target_dir) if target_dir else get_backup_dir()
    zip_name = "RR_Insurance_Backup.zip"
    zip_path = os.path.join(bdir, zip_name)
    tmp_zip_path = os.path.join(bdir, ".RR_Insurance_Backup.zip.tmp")

    with get_conn() as conn:
        customers = [dict(r) for r in conn.execute("SELECT * FROM customers").fetchall()]
        policies = [dict(r) for r in conn.execute("SELECT * FROM policies").fetchall()]
        settings = [dict(r) for r in conn.execute("SELECT * FROM settings").fetchall()]
        users = [dict(r) for r in conn.execute("SELECT * FROM users").fetchall()]

    payload = {
        "version": "1.0",
        "created_at": datetime.now().isoformat(),
        "customers": customers,
        "policies": policies,
        "settings": settings,
        "users": users,
    }
    manifest = {
        "app": "RR Enterprises Motor Insurance Suite",
        "version": "1.0",
        "created_at": payload["created_at"],
        "customers_count": len(customers),
        "policies_count": len(policies),
        "users_count": len(users),
    }

    try:
        with tempfile.TemporaryDirectory() as tmp:
            xlsx_path = os.path.join(tmp, "RR_Enterprises_Export.xlsx")
            export_to_excel(xlsx_path)

            with zipfile.ZipFile(tmp_zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("backup_data.json", json.dumps(payload, indent=2))
                zf.writestr("manifest.json", json.dumps(manifest, indent=2))
                if os.path.exists(DB_PATH):
                    zf.write(DB_PATH, arcname="rr_insurance.db")
                zf.write(xlsx_path, arcname="RR_Enterprises_Export.xlsx")
        os.replace(tmp_zip_path, zip_path)
    finally:
        if os.path.exists(tmp_zip_path):
            os.remove(tmp_zip_path)

    return {
        "file_name": zip_name,
        "file_path": zip_path,
        "backup_dir": bdir,
        "manifest": manifest,
    }


def list_backups(target_dir: str | None = None) -> list[dict]:
    bdir = target_dir or get_backup_dir()
    if not os.path.isdir(bdir):
        return []
    items = []
    for fname in sorted(os.listdir(bdir), reverse=True):
        if fname.endswith(".zip"):
            fpath = os.path.join(bdir, fname)
            st = os.stat(fpath)
            items.append({
                "file_name": fname,
                "file_path": fpath,
                "size_kb": round(st.st_size / 1024, 1),
                "modified_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            })
    return items


def restore_combined_backup(zip_path: str) -> dict:
    if not os.path.exists(zip_path):
        raise FileNotFoundError(f"Backup file not found: {zip_path}")

    with zipfile.ZipFile(zip_path, "r") as zf:
        if "backup_data.json" not in zf.namelist():
            raise ValueError("Invalid backup archive: backup_data.json missing.")
        payload = json.loads(zf.read("backup_data.json").decode("utf-8"))

    customers = payload.get("customers", [])
    policies = payload.get("policies", [])
    settings = payload.get("settings", [])
    users = payload.get("users", [])

    with get_conn() as conn:
        conn.execute("DELETE FROM policies")
        conn.execute("DELETE FROM customers")

        for c in customers:
            conn.execute(
                """
                INSERT INTO customers (customer_id, customer_name, mobile, alt_mobile, email, address, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    c["customer_id"], c["customer_name"], c["mobile"],
                    c.get("alt_mobile", ""), c.get("email", ""), c.get("address", ""),
                    c.get("created_at", datetime.now().isoformat()),
                    c.get("updated_at", datetime.now().isoformat()),
                ),
            )

        for p in policies:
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
                    p["record_id"], p["customer_id"], p["entry_date"], p["customer_name"], p["mobile"],
                    p.get("alt_mobile", ""), p.get("address", ""), p.get("email", ""),
                    p.get("agent", "Direct Walk-in"), p.get("pdf_link", ""), p.get("remarks", ""),
                    p["vehicle_category"], p["vehicle_reg_no"], p["vehicle_model"],
                    p["insurance_company"], p["policy_type"], p["policy_number"],
                    p.get("prev_expiry_date", ""), p["start_date"], p["expiry_date"],
                    p.get("idv", 0), p.get("premium", 0), p.get("amount_received", 0),
                    p.get("payment_status", "Paid"), p.get("commission_rate", 0.15),
                    p.get("renewal_status", "Not Contacted"),
                    p.get("created_at", datetime.now().isoformat()),
                    p.get("updated_at", datetime.now().isoformat()),
                ),
            )

        for s in settings:
            conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (s["key"], s["value"]))

        for u in users:
            conn.execute(
                """
                INSERT OR IGNORE INTO users (username, full_name, password_hash, role, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (u["username"], u["full_name"], u["password_hash"], u.get("role", "admin"), u.get("created_at", datetime.now().isoformat())),
            )

    return {
        "customers_restored": len(customers),
        "policies_restored": len(policies),
    }
