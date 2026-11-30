import datetime
import openpyxl
from openpyxl.styles import Font, PatternFill
from db import get_conn, get_settings
from reports import (
    compute_commission_payment_report,
    compute_customer_directory,
    compute_dashboard,
    compute_expiry_alerts,
    compute_insurer_report,
    compute_monthly_report,
    compute_renewal_pipeline,
    compute_yearly_report,
    load_all_policies,
)


def _fmt_date(val):
    if isinstance(val, (datetime.datetime, datetime.date)):
        return val.strftime("%Y-%m-%d")
    return "" if val is None else str(val).strip()[:10]


def _num(val, default=0.0):
    if val is None or str(val).strip() == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def _style_header(ws, row_idx=1):
    header_fill = PatternFill("solid", fgColor="0F172A")
    header_font = Font(bold=True, color="FFFFFF")
    for cell in ws[row_idx]:
        cell.fill = header_fill
        cell.font = header_font


def import_from_excel(xlsx_path: str) -> dict:
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    now = datetime.datetime.now().isoformat()
    cust_count = 0
    pol_count = 0

    with get_conn() as conn:
        if "Customer Database" in wb.sheetnames:
            ws_c = wb["Customer Database"]
            # Support both row 25+ (original workbook) and row 2+ (exported workbook)
            start_row = 2 if str(ws_c.cell(1, 1).value or "").strip() == "Customer ID" else 25
            for r in range(start_row, ws_c.max_row + 1):
                if start_row == 2:
                    cid = str(ws_c.cell(r, 1).value or "").strip()
                    name = str(ws_c.cell(r, 2).value or "").strip()
                    mob = str(ws_c.cell(r, 3).value or "").strip()
                    alt = str(ws_c.cell(r, 4).value or "").strip()
                    email = str(ws_c.cell(r, 5).value or "").strip()
                    addr = str(ws_c.cell(r, 6).value or "").strip()
                else:
                    cid = str(ws_c.cell(r, 2).value or "").strip()
                    name = str(ws_c.cell(r, 3).value or "").strip()
                    mob = str(ws_c.cell(r, 4).value or "").strip()
                    alt = str(ws_c.cell(r, 5).value or "").strip()
                    email = str(ws_c.cell(r, 6).value or "").strip()
                    addr = str(ws_c.cell(r, 7).value or "").strip()
                if not cid or not mob:
                    continue
                conn.execute(
                    """
                    INSERT INTO customers (customer_id, customer_name, mobile, alt_mobile, email, address, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(customer_id) DO UPDATE SET
                        customer_name=excluded.customer_name,
                        mobile=excluded.mobile,
                        alt_mobile=excluded.alt_mobile,
                        email=excluded.email,
                        address=excluded.address,
                        updated_at=excluded.updated_at
                    """,
                    (cid, name, mob, alt, email, addr, now, now),
                )
                cust_count += 1

        if "Policy Register" in wb.sheetnames:
            ws_p = wb["Policy Register"]
            is_export_fmt = str(ws_p.cell(1, 1).value or "").strip() == "Record ID"
            start_row = 2 if is_export_fmt else 6
            for r in range(start_row, ws_p.max_row + 1):
                if is_export_fmt:
                    rid = str(ws_p.cell(r, 1).value or "").strip()
                    cid = str(ws_p.cell(r, 2).value or "").strip()
                    entry_date = _fmt_date(ws_p.cell(r, 3).value) or datetime.date.today().strftime("%Y-%m-%d")
                    cname = str(ws_p.cell(r, 4).value or "").strip()
                    mob = str(ws_p.cell(r, 5).value or "").strip()
                    alt = str(ws_p.cell(r, 6).value or "").strip()
                    addr = str(ws_p.cell(r, 7).value or "").strip()
                    email = str(ws_p.cell(r, 8).value or "").strip()
                    vcat = str(ws_p.cell(r, 9).value or "").strip()
                    vreg = str(ws_p.cell(r, 10).value or "").strip().upper()
                    vmod = str(ws_p.cell(r, 11).value or "").strip()
                    ins = str(ws_p.cell(r, 12).value or "").strip()
                    ptype = str(ws_p.cell(r, 13).value or "").strip()
                    pol_no = str(ws_p.cell(r, 14).value or "").strip()
                    prev_exp = _fmt_date(ws_p.cell(r, 15).value)
                    start_d = _fmt_date(ws_p.cell(r, 16).value) or entry_date
                    exp_d = _fmt_date(ws_p.cell(r, 17).value) or entry_date
                    idv = _num(ws_p.cell(r, 18).value, 0)
                    prem = _num(ws_p.cell(r, 19).value, 0)
                    recv = _num(ws_p.cell(r, 20).value, 0)
                    pstat = str(ws_p.cell(r, 22).value or "Paid").strip()
                    crate = _num(ws_p.cell(r, 23).value, 0.15)
                    agent = str(ws_p.cell(r, 25).value or "Direct Walk-in").strip()
                    pdf = str(ws_p.cell(r, 26).value or "").strip()
                    remarks = str(ws_p.cell(r, 27).value or "").strip()
                    rstat = str(ws_p.cell(r, 28).value or "Not Contacted").strip()
                else:
                    rid = str(ws_p.cell(r, 1).value or "").strip()
                    pol_no = str(ws_p.cell(r, 13).value or "").strip()
                    cid = str(ws_p.cell(r, 2).value or "").strip()
                    entry_date = _fmt_date(ws_p.cell(r, 3).value) or datetime.date.today().strftime("%Y-%m-%d")
                    cname = str(ws_p.cell(r, 4).value or "").strip()
                    mob = str(ws_p.cell(r, 5).value or "").strip()
                    alt = str(ws_p.cell(r, 6).value or "").strip()
                    addr = str(ws_p.cell(r, 7).value or "").strip()
                    vcat = str(ws_p.cell(r, 8).value or "").strip()
                    vreg = str(ws_p.cell(r, 9).value or "").strip().upper()
                    vmod = str(ws_p.cell(r, 10).value or "").strip()
                    ins = str(ws_p.cell(r, 11).value or "").strip()
                    ptype = str(ws_p.cell(r, 12).value or "").strip()
                    prev_exp = _fmt_date(ws_p.cell(r, 14).value)
                    start_d = _fmt_date(ws_p.cell(r, 15).value) or entry_date
                    exp_d = _fmt_date(ws_p.cell(r, 16).value) or entry_date
                    idv = _num(ws_p.cell(r, 17).value, 0)
                    prem = _num(ws_p.cell(r, 18).value, 0)
                    recv = _num(ws_p.cell(r, 19).value, 0)
                    pstat = str(ws_p.cell(r, 21).value or "Paid").strip()
                    crate = _num(ws_p.cell(r, 22).value, 0.15)
                    agent = str(ws_p.cell(r, 24).value or "Direct Walk-in").strip()
                    email = str(ws_p.cell(r, 25).value or "").strip()
                    pdf = str(ws_p.cell(r, 26).value or "").strip()
                    remarks = str(ws_p.cell(r, 28).value or "").strip()
                    rstat = str(ws_p.cell(r, 33).value or "Not Contacted").strip()

                if not rid or not pol_no:
                    continue

                if cid and mob:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO customers (customer_id, customer_name, mobile, alt_mobile, email, address, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (cid, cname, mob, alt, email, addr, now, now),
                    )

                conn.execute(
                    """
                    INSERT INTO policies (
                        record_id, customer_id, entry_date, customer_name, mobile, alt_mobile, address, email,
                        agent, pdf_link, remarks, vehicle_category, vehicle_reg_no, vehicle_model,
                        insurance_company, policy_type, policy_number, prev_expiry_date, start_date, expiry_date,
                        idv, premium, amount_received, payment_status, commission_rate, renewal_status,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(record_id) DO UPDATE SET
                        customer_id=excluded.customer_id,
                        entry_date=excluded.entry_date,
                        customer_name=excluded.customer_name,
                        mobile=excluded.mobile,
                        alt_mobile=excluded.alt_mobile,
                        address=excluded.address,
                        email=excluded.email,
                        agent=excluded.agent,
                        pdf_link=excluded.pdf_link,
                        remarks=excluded.remarks,
                        vehicle_category=excluded.vehicle_category,
                        vehicle_reg_no=excluded.vehicle_reg_no,
                        vehicle_model=excluded.vehicle_model,
                        insurance_company=excluded.insurance_company,
                        policy_type=excluded.policy_type,
                        policy_number=excluded.policy_number,
                        prev_expiry_date=excluded.prev_expiry_date,
                        start_date=excluded.start_date,
                        expiry_date=excluded.expiry_date,
                        idv=excluded.idv,
                        premium=excluded.premium,
                        amount_received=excluded.amount_received,
                        payment_status=excluded.payment_status,
                        commission_rate=excluded.commission_rate,
                        renewal_status=excluded.renewal_status,
                        updated_at=excluded.updated_at
                    """,
                    (
                        rid, cid, entry_date, cname, mob, alt, addr, email,
                        agent, pdf, remarks, vcat, vreg, vmod,
                        ins, ptype, pol_no, prev_exp, start_d, exp_d,
                        idv, prem, recv, pstat, crate, rstat, now, now,
                    ),
                )
                pol_count += 1

    return {"customers_imported": cust_count, "policies_imported": pol_count}


def export_to_excel(out_path: str):
    wb = openpyxl.Workbook()
    with get_conn() as conn:
        policies = load_all_policies(conn)
        dash = compute_dashboard(conn, policies)
        custs = compute_customer_directory(conn, policies)
        alerts = compute_expiry_alerts(policies)
        pipeline = compute_renewal_pipeline(policies)
        comm_rep = compute_commission_payment_report(policies)
        monthly = compute_monthly_report(policies, datetime.date.today().year)
        yearly = compute_yearly_report(policies)
        insurer = compute_insurer_report(policies)
        settings = get_settings(conn)

    # 1. Executive Dashboard
    ws_d = wb.active
    ws_d.title = "Executive Dashboard"
    ws_d.append(["RR ENTERPRISES — EXECUTIVE DASHBOARD", "", "Report Date", dash["report_date"]])
    ws_d.append(["Metric", "Value", "Metric", "Value"])
    _style_header(ws_d, 2)
    ws_d.append(["Total Customers", dash["total_customers"], "Total Premium (INR)", dash["total_premium"]])
    ws_d.append(["Total Policies", dash["total_policies"], "Total Commission (INR)", dash["total_commission"]])
    ws_d.append(["Active Policies", dash["active_policies"], "Pending Payments (INR)", dash["pending_dues"]])
    ws_d.append(["Expired Policies", dash["expired_policies"], "Monthly Business (INR)", dash["monthly_business"]])
    ws_d.append(["Expiring Today", dash["expiring_today"], "Yearly Business (INR)", dash["yearly_business"]])
    ws_d.append(["Expiring in 30 Days", dash["expiring_30_days"], "", ""])

    # 2. Policy Register
    ws_p = wb.create_sheet("Policy Register")
    ws_p.append([
        "Record ID", "Customer ID", "Entry Date", "Customer Name", "Mobile",
        "Alt Mobile", "Address", "Email", "Vehicle Category", "Vehicle Reg No",
        "Vehicle Model", "Insurance Company", "Policy Type", "Policy Number",
        "Prev Expiry", "Start Date", "Expiry Date", "IDV", "Premium",
        "Amount Received", "Pending", "Payment Status", "Commission Rate",
        "Commission Amount", "Agent", "PDF Link", "Remarks", "Renewal Status",
        "Days to Expiry", "Alert Bucket", "Policy Status", "Duplicate Check",
    ])
    _style_header(ws_p, 1)
    for p in policies:
        ws_p.append([
            p["record_id"], p["customer_id"], p["entry_date"], p["customer_name"], p["mobile"],
            p["alt_mobile"], p["address"], p["email"], p["vehicle_category"], p["vehicle_reg_no"],
            p["vehicle_model"], p["insurance_company"], p["policy_type"], p["policy_number"],
            p["prev_expiry_date"], p["start_date"], p["expiry_date"], p["idv"], p["premium"],
            p["amount_received"], p["pending_amount"], p["payment_status"], p["commission_rate"],
            p["commission_amount"], p["agent"], p["pdf_link"], p["remarks"], p["renewal_status"],
            p["days_to_expiry"], p["alert_bucket"], p["policy_status"], p["duplicate_check"],
        ])

    # 3. Customer Database
    ws_c = wb.create_sheet("Customer Database")
    ws_c.append([
        "Customer ID", "Customer Name", "Mobile", "Alt Mobile", "Email", "Address",
        "Total Policies", "Active Policies", "Total Premium", "Pending Dues", "Latest Expiry",
    ])
    _style_header(ws_c, 1)
    for c in custs:
        ws_c.append([
            c["customer_id"], c["customer_name"], c["mobile"], c["alt_mobile"], c["email"], c["address"],
            c["total_policies"], c["active_policies"], c["total_premium"], c["pending_dues"], c["latest_expiry"],
        ])

    # 4. Expiry Alerts
    ws_a = wb.create_sheet("Expiry Alerts")
    ws_a.append([
        "Alert Level", "Days Left", "Expiry Date", "Customer ID", "Customer Name", "Mobile",
        "Vehicle Category", "Vehicle Reg No", "Insurance Company", "Policy Number",
        "Premium", "Pay Status", "Renewal Status",
    ])
    _style_header(ws_a, 1)
    for p in alerts["rows"]:
        ws_a.append([
            p["alert_bucket"], p["days_to_expiry"], p["expiry_date"], p["customer_id"], p["customer_name"],
            p["mobile"], p["vehicle_category"], p["vehicle_reg_no"], p["insurance_company"],
            p["policy_number"], p["premium"], p["payment_status"], p["renewal_status"],
        ])

    # 5. Renewal Pipeline
    ws_r = wb.create_sheet("Renewal Pipeline")
    ws_r.append([
        "Record ID", "Customer Name", "Mobile", "Vehicle Reg No", "Vehicle Category",
        "Insurance Company", "Policy Number", "Expiry Date", "Days Left",
        "Last Premium", "Renewal Quote Est", "Renewal Status", "Agent",
    ])
    _style_header(ws_r, 1)
    for p in pipeline["rows"]:
        ws_r.append([
            p["record_id"], p["customer_name"], p["mobile"], p["vehicle_reg_no"], p["vehicle_category"],
            p["insurance_company"], p["policy_number"], p["expiry_date"], p["days_to_expiry"],
            p["premium"], p["renewal_quote_est"], p["renewal_status"], p["agent"],
        ])

    # 6. Commission & Pending
    ws_cm = wb.create_sheet("Commission & Pending")
    ws_cm.append(["Agent / Source", "Policies", "Total Premium", "Commission (INR)", "Avg Rate %"])
    _style_header(ws_cm, 1)
    for r in comm_rep["agent_report"]:
        ws_cm.append([r["agent"], r["policies"], r["premium"], r["commission"], r["avg_rate_pct"]])

    # 7. Monthly Report
    ws_m = wb.create_sheet("Monthly Report")
    ws_m.append(["Month", "Total Policies", "Bike", "Private Car", "Commercial", "Total IDV", "Total Premium", "Amount Collected", "Pending Balance", "Commission"])
    _style_header(ws_m, 1)
    for m in monthly["months"]:
        ws_m.append([
            m["month_name"], m["total_policies"], m["bike"], m["private_car"], m["commercial"],
            m["total_idv"], m["total_premium"], m["amount_collected"], m["pending_balance"], m["commission"],
        ])

    # 8. Yearly Report
    ws_y = wb.create_sheet("Yearly Report")
    ws_y.append(["Year", "Total Policies", "Active", "Expired", "Total IDV", "Total Premium", "Amount Collected", "Pending Balance", "Total Commission", "YoY Growth %"])
    _style_header(ws_y, 1)
    for y in yearly["rows"]:
        ws_y.append([
            y["year"], y["total_policies"], y["active"], y["expired"], y["total_idv"],
            y["total_premium"], y["amount_collected"], y["pending_balance"], y["total_commission"],
            y["yoy_growth_pct"] if y["yoy_growth_pct"] is not None else "-",
        ])

    # 9. Insurer Report
    ws_i = wb.create_sheet("Insurer Report")
    ws_i.append(["Insurance Company", "Total Policies", "Bike", "Private Car", "Commercial", "Total IDV", "Total Premium", "Amount Collected", "Pending Dues", "Commission", "Share %"])
    _style_header(ws_i, 1)
    for i in insurer["rows"]:
        ws_i.append([
            i["insurance_company"], i["total_policies"], i["bike"], i["private_car"], i["commercial"],
            i["total_idv"], i["total_premium"], i["amount_collected"], i["pending_dues"],
            i["commission"], i["business_share_pct"],
        ])

    # 10. Settings
    ws_s = wb.create_sheet("Settings")
    ws_s.append(["Setting Key", "Value"])
    _style_header(ws_s, 1)
    for k, v in settings.items():
        ws_s.append([k, v])

    wb.save(out_path)
