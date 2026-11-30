from __future__ import annotations
from collections import defaultdict
from datetime import date, datetime, timedelta

MONTH_NAMES = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]

ALERT_BUCKETS_ORDER = [
    "Already Expired",
    "Expiring Today",
    "1 Day Left",
    "3 Days Left",
    "7 Days Left",
    "15 Days Left",
    "30 Days Left",
    "Active (>30 Days)",
]


def get_alert_bucket(days_left: int | None) -> str:
    if days_left is None:
        return "Unknown"
    if days_left < 0:
        return "Already Expired"
    if days_left == 0:
        return "Expiring Today"
    if days_left == 1:
        return "1 Day Left"
    if days_left <= 3:
        return "3 Days Left"
    if days_left <= 7:
        return "7 Days Left"
    if days_left <= 15:
        return "15 Days Left"
    if days_left <= 30:
        return "30 Days Left"
    return "Active (>30 Days)"


def serialize_policy(row, dup_counts: dict[str, int] | None = None) -> dict:
    d = dict(row)
    prem = float(d.get("premium") or 0)
    recv = float(d.get("amount_received") or 0)
    rate = float(d.get("commission_rate") or 0.15)
    d["idv"] = float(d.get("idv") or 0)
    d["premium"] = prem
    d["amount_received"] = recv
    d["commission_rate"] = rate
    d["pending_amount"] = round(max(0.0, prem - recv), 2)
    d["commission_amount"] = round(prem * rate, 2)

    try:
        exp_d = datetime.strptime(str(d["expiry_date"])[:10], "%Y-%m-%d").date()
        diff = (exp_d - date.today()).days
        d["days_to_expiry"] = diff
        d["policy_status"] = "Expired" if diff < 0 else "Active"
        d["alert_bucket"] = get_alert_bucket(diff)
    except Exception:
        d["days_to_expiry"] = None
        d["policy_status"] = "Unknown"
        d["alert_bucket"] = "Unknown"

    try:
        ent_d = datetime.strptime(str(d["entry_date"])[:10], "%Y-%m-%d").date()
        d["entry_year"] = ent_d.year
        d["entry_month_num"] = ent_d.month
        d["entry_month"] = MONTH_NAMES[ent_d.month - 1]
    except Exception:
        d["entry_year"] = None
        d["entry_month_num"] = None
        d["entry_month"] = ""

    pol_key = str(d.get("policy_number") or "").strip().lower()
    if dup_counts is not None and pol_key:
        d["duplicate_check"] = "Duplicate" if dup_counts.get(pol_key, 0) > 1 else "OK"
    else:
        d["duplicate_check"] = "OK"

    return d


def load_all_policies(conn) -> list[dict]:
    rows = conn.execute("SELECT * FROM policies ORDER BY record_id DESC").fetchall()
    dup_counts: dict[str, int] = defaultdict(int)
    for r in rows:
        k = str(r["policy_number"] or "").strip().lower()
        if k:
            dup_counts[k] += 1
    return [serialize_policy(r, dup_counts) for r in rows]


def compute_dashboard(conn, policies: list[dict] | None = None) -> dict:
    if policies is None:
        policies = load_all_policies(conn)
    customers_count = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    today_d = date.today()
    cur_year = today_d.year
    cur_month = today_d.month

    active = 0
    expired = 0
    expiring_today = 0
    expiring_30 = 0
    total_premium = 0.0
    total_commission = 0.0
    total_pending = 0.0
    monthly_business = 0.0
    yearly_business = 0.0

    cat_map = {
        "Bike": {"policies": 0, "premium": 0.0, "commission": 0.0},
        "Private Car": {"policies": 0, "premium": 0.0, "commission": 0.0},
        "Commercial Vehicle": {"policies": 0, "premium": 0.0, "commission": 0.0},
    }
    pay_map = {
        "Paid": {"policies": 0, "billed": 0.0, "pending": 0.0},
        "Partial": {"policies": 0, "billed": 0.0, "pending": 0.0},
        "Pending": {"policies": 0, "billed": 0.0, "pending": 0.0},
    }
    exp_map = {b: {"policies": 0, "premium": 0.0} for b in ALERT_BUCKETS_ORDER}
    ins_map: dict[str, dict] = defaultdict(lambda: {"policies": 0, "premium": 0.0})

    for p in policies:
        prem = p["premium"]
        comm = p["commission_amount"]
        pend = p["pending_amount"]
        diff = p["days_to_expiry"]

        total_premium += prem
        total_commission += comm
        total_pending += pend

        if p["entry_year"] == cur_year:
            yearly_business += prem
            if p["entry_month_num"] == cur_month:
                monthly_business += prem

        if diff is not None:
            if diff < 0:
                expired += 1
            else:
                active += 1
                if diff == 0:
                    expiring_today += 1
                if diff <= 30:
                    expiring_30 += 1

        cat = p["vehicle_category"]
        if cat not in cat_map:
            cat_map[cat] = {"policies": 0, "premium": 0.0, "commission": 0.0}
        cat_map[cat]["policies"] += 1
        cat_map[cat]["premium"] += prem
        cat_map[cat]["commission"] += comm

        pstat = p["payment_status"]
        if pstat not in pay_map:
            pay_map[pstat] = {"policies": 0, "billed": 0.0, "pending": 0.0}
        pay_map[pstat]["policies"] += 1
        pay_map[pstat]["billed"] += prem
        pay_map[pstat]["pending"] += pend

        bucket = p["alert_bucket"]
        if bucket in exp_map:
            exp_map[bucket]["policies"] += 1
            exp_map[bucket]["premium"] += prem

        ins = p["insurance_company"] or "Other"
        ins_map[ins]["policies"] += 1
        ins_map[ins]["premium"] += prem

    category_breakdown = [
        {
            "category": k,
            "policies": v["policies"],
            "premium": round(v["premium"], 2),
            "commission": round(v["commission"], 2),
        }
        for k, v in cat_map.items()
    ]
    payment_breakdown = [
        {
            "status": k,
            "policies": v["policies"],
            "billed": round(v["billed"], 2),
            "pending": round(v["pending"], 2),
        }
        for k, v in pay_map.items()
    ]
    expiry_breakdown = [
        {
            "window": b,
            "policies": exp_map[b]["policies"],
            "premium": round(exp_map[b]["premium"], 2),
        }
        for b in ALERT_BUCKETS_ORDER
    ]
    top_insurers = sorted(
        [
            {
                "insurance_company": k,
                "policies": v["policies"],
                "premium": round(v["premium"], 2),
            }
            for k, v in ins_map.items()
        ],
        key=lambda x: (-x["premium"], -x["policies"], x["insurance_company"]),
    )

    return {
        "total_customers": customers_count,
        "total_policies": len(policies),
        "active_policies": active,
        "expired_policies": expired,
        "expiring_today": expiring_today,
        "expiring_30_days": expiring_30,
        "total_premium": round(total_premium, 2),
        "total_commission": round(total_commission, 2),
        "pending_dues": round(total_pending, 2),
        "monthly_business": round(monthly_business, 2),
        "yearly_business": round(yearly_business, 2),
        "report_date": today_d.strftime("%Y-%m-%d"),
        "category_breakdown": category_breakdown,
        "payment_breakdown": payment_breakdown,
        "expiry_breakdown": expiry_breakdown,
        "top_insurers": top_insurers,
    }


def compute_customer_directory(conn, policies: list[dict] | None = None) -> list[dict]:
    if policies is None:
        policies = load_all_policies(conn)
    custs = conn.execute("SELECT * FROM customers ORDER BY customer_id").fetchall()
    by_cid: dict[str, list[dict]] = defaultdict(list)
    for p in policies:
        by_cid[p["customer_id"]].append(p)

    out = []
    for c in custs:
        plist = by_cid.get(c["customer_id"], [])
        active_cnt = sum(1 for p in plist if p["policy_status"] == "Active")
        tot_prem = round(sum(p["premium"] for p in plist), 2)
        pend = round(sum(p["pending_amount"] for p in plist), 2)
        expiries = [p["expiry_date"] for p in plist if p.get("expiry_date")]
        latest_exp = max(expiries) if expiries else ""
        out.append({
            "customer_id": c["customer_id"],
            "customer_name": c["customer_name"],
            "mobile": c["mobile"],
            "alt_mobile": c["alt_mobile"],
            "email": c["email"],
            "address": c["address"],
            "total_policies": len(plist),
            "active_policies": active_cnt,
            "total_premium": tot_prem,
            "pending_dues": pend,
            "latest_expiry": latest_exp,
        })
    return out


def compute_expiry_alerts(policies: list[dict], alert_filter: str = "All Urgent (<=30d & Expired)") -> dict:
    buckets = [
        "Already Expired", "Expiring Today", "1 Day Left",
        "3 Days Left", "7 Days Left", "15 Days Left", "30 Days Left",
    ]
    counts = {b: 0 for b in buckets}
    for p in policies:
        if p["alert_bucket"] in counts:
            counts[p["alert_bucket"]] += 1

    filtered = []
    for p in policies:
        b = p["alert_bucket"]
        if alert_filter == "All Urgent (<=30d & Expired)":
            if b in counts:
                filtered.append(p)
        elif b == alert_filter:
            filtered.append(p)

    filtered.sort(key=lambda x: (x["days_to_expiry"] if x["days_to_expiry"] is not None else 999999))
    return {"counts": counts, "rows": filtered}


def compute_renewal_pipeline(policies: list[dict]) -> dict:
    pipeline = [
        p for p in policies
        if p["days_to_expiry"] is not None and p["days_to_expiry"] <= 45
    ]
    pipeline.sort(key=lambda x: x["days_to_expiry"])

    contacted = sum(
        1 for p in pipeline
        if p["renewal_status"] in ("WhatsApp Sent", "Called - Follow Up", "Quote Shared", "Payment Awaited", "Renewed")
    )
    renewed = sum(1 for p in pipeline if p["renewal_status"] == "Renewed")
    at_stake = round(sum(p["premium"] for p in pipeline if p["renewal_status"] != "Renewed"), 2)
    conv_rate = round((renewed / len(pipeline)) * 100, 1) if pipeline else 0.0

    rows = []
    for p in pipeline:
        row = dict(p)
        row["renewal_quote_est"] = round(p["premium"] * 0.95, 2)
        rows.append(row)

    return {
        "kpis": {
            "policies_in_pipeline": len(pipeline),
            "contacted": contacted,
            "renewed": renewed,
            "premium_at_stake": at_stake,
            "conversion_rate": conv_rate,
        },
        "rows": rows,
    }


def compute_commission_payment_report(policies: list[dict]) -> dict:
    tot_prem = round(sum(p["premium"] for p in policies), 2)
    tot_comm = round(sum(p["commission_amount"] for p in policies), 2)
    tot_coll = round(sum(p["amount_received"] for p in policies), 2)
    tot_pend = round(sum(p["pending_amount"] for p in policies), 2)
    avg_comm_pct = round((tot_comm / tot_prem) * 100, 2) if tot_prem > 0 else 0.0

    agent_agg: dict[str, dict] = defaultdict(lambda: {"policies": 0, "premium": 0.0, "commission": 0.0})
    cat_agg: dict[str, dict] = defaultdict(lambda: {"policies": 0, "premium": 0.0, "commission": 0.0})

    for p in policies:
        ag = p["agent"] or "Direct Walk-in"
        agent_agg[ag]["policies"] += 1
        agent_agg[ag]["premium"] += p["premium"]
        agent_agg[ag]["commission"] += p["commission_amount"]

        cat = p["vehicle_category"] or "Other"
        cat_agg[cat]["policies"] += 1
        cat_agg[cat]["premium"] += p["premium"]
        cat_agg[cat]["commission"] += p["commission_amount"]

    agent_report = []
    for ag, v in sorted(agent_agg.items(), key=lambda x: -x[1]["commission"]):
        prem = round(v["premium"], 2)
        comm = round(v["commission"], 2)
        rate_pct = round((comm / prem) * 100, 2) if prem > 0 else 0.0
        agent_report.append({
            "agent": ag,
            "policies": v["policies"],
            "premium": prem,
            "commission": comm,
            "avg_rate_pct": rate_pct,
        })

    category_report = []
    for cat, v in sorted(cat_agg.items(), key=lambda x: -x[1]["commission"]):
        prem = round(v["premium"], 2)
        comm = round(v["commission"], 2)
        share_pct = round((comm / tot_comm) * 100, 1) if tot_comm > 0 else 0.0
        category_report.append({
            "category": cat,
            "policies": v["policies"],
            "premium": prem,
            "commission": comm,
            "share_pct": share_pct,
        })

    pending_rows = [
        p for p in policies
        if p["pending_amount"] > 0 or p["payment_status"] != "Paid"
    ]

    return {
        "kpis": {
            "total_premium": tot_prem,
            "total_commission": tot_comm,
            "avg_commission_pct": avg_comm_pct,
            "collected_premium": tot_coll,
            "pending_dues": tot_pend,
        },
        "agent_report": agent_report,
        "category_report": category_report,
        "pending_rows": pending_rows,
    }


def compute_monthly_report(policies: list[dict], year: int, from_date: str = "", to_date: str = "") -> dict:
    months = []
    for m_idx, m_name in enumerate(MONTH_NAMES, start=1):
        mp = [p for p in policies if p["entry_year"] == year and p["entry_month_num"] == m_idx]
        months.append({
            "month_num": m_idx,
            "month_name": m_name,
            "total_policies": len(mp),
            "bike": sum(1 for p in mp if p["vehicle_category"] == "Bike"),
            "private_car": sum(1 for p in mp if p["vehicle_category"] == "Private Car"),
            "commercial": sum(1 for p in mp if p["vehicle_category"] == "Commercial Vehicle"),
            "total_idv": round(sum(p["idv"] for p in mp), 2),
            "total_premium": round(sum(p["premium"] for p in mp), 2),
            "amount_collected": round(sum(p["amount_received"] for p in mp), 2),
            "pending_balance": round(sum(p["pending_amount"] for p in mp), 2),
            "commission": round(sum(p["commission_amount"] for p in mp), 2),
        })

    year_total = {
        "total_policies": sum(m["total_policies"] for m in months),
        "bike": sum(m["bike"] for m in months),
        "private_car": sum(m["private_car"] for m in months),
        "commercial": sum(m["commercial"] for m in months),
        "total_idv": round(sum(m["total_idv"] for m in months), 2),
        "total_premium": round(sum(m["total_premium"] for m in months), 2),
        "amount_collected": round(sum(m["amount_collected"] for m in months), 2),
        "pending_balance": round(sum(m["pending_balance"] for m in months), 2),
        "commission": round(sum(m["commission"] for m in months), 2),
    }

    today_d = date.today()
    if not from_date:
        from_date = today_d.replace(day=1).strftime("%Y-%m-%d")
    if not to_date:
        to_date = today_d.strftime("%Y-%m-%d")

    range_pols = [
        p for p in policies
        if from_date <= str(p["entry_date"])[:10] <= to_date
    ]
    daily_map: dict[str, dict] = defaultdict(lambda: {
        "policies_issued": 0, "total_premium": 0.0,
        "amount_received": 0.0, "pending_due": 0.0, "commission_earned": 0.0,
    })
    for p in range_pols:
        dstr = str(p["entry_date"])[:10]
        daily_map[dstr]["policies_issued"] += 1
        daily_map[dstr]["total_premium"] += p["premium"]
        daily_map[dstr]["amount_received"] += p["amount_received"]
        daily_map[dstr]["pending_due"] += p["pending_amount"]
        daily_map[dstr]["commission_earned"] += p["commission_amount"]

    daily_rows = [
        {
            "date": dstr,
            "policies_issued": v["policies_issued"],
            "total_premium": round(v["total_premium"], 2),
            "amount_received": round(v["amount_received"], 2),
            "pending_due": round(v["pending_due"], 2),
            "commission_earned": round(v["commission_earned"], 2),
        }
        for dstr, v in sorted(daily_map.items(), reverse=True)
    ]

    return {
        "year": year,
        "months": months,
        "year_total": year_total,
        "from_date": from_date,
        "to_date": to_date,
        "range_kpis": {
            "range_policies": len(range_pols),
            "range_received": round(sum(p["amount_received"] for p in range_pols), 2),
            "range_commission": round(sum(p["commission_amount"] for p in range_pols), 2),
            "range_premium": round(sum(p["premium"] for p in range_pols), 2),
            "range_pending": round(sum(p["pending_amount"] for p in range_pols), 2),
        },
        "daily_rows": daily_rows,
    }


def compute_yearly_report(policies: list[dict]) -> dict:
    by_year: dict[int, list[dict]] = defaultdict(list)
    for p in policies:
        if p["entry_year"]:
            by_year[p["entry_year"]].append(p)

    years_sorted = sorted(by_year.keys())
    rows = []
    prev_prem = None
    for y in years_sorted:
        yp = by_year[y]
        tot_prem = round(sum(p["premium"] for p in yp), 2)
        yoy = None
        if prev_prem is not None and prev_prem > 0:
            yoy = round(((tot_prem - prev_prem) / prev_prem) * 100, 1)
        prev_prem = tot_prem
        rows.append({
            "year": y,
            "total_policies": len(yp),
            "active": sum(1 for p in yp if p["policy_status"] == "Active"),
            "expired": sum(1 for p in yp if p["policy_status"] == "Expired"),
            "total_idv": round(sum(p["idv"] for p in yp), 2),
            "total_premium": tot_prem,
            "amount_collected": round(sum(p["amount_received"] for p in yp), 2),
            "pending_balance": round(sum(p["pending_amount"] for p in yp), 2),
            "total_commission": round(sum(p["commission_amount"] for p in yp), 2),
            "yoy_growth_pct": yoy,
        })

    all_years = {
        "total_policies": sum(r["total_policies"] for r in rows),
        "active": sum(r["active"] for r in rows),
        "expired": sum(r["expired"] for r in rows),
        "total_idv": round(sum(r["total_idv"] for r in rows), 2),
        "total_premium": round(sum(r["total_premium"] for r in rows), 2),
        "amount_collected": round(sum(r["amount_collected"] for r in rows), 2),
        "pending_balance": round(sum(r["pending_balance"] for r in rows), 2),
        "total_commission": round(sum(r["total_commission"] for r in rows), 2),
    }
    return {"rows": rows, "all_years": all_years}


def compute_insurer_report(policies: list[dict]) -> dict:
    by_ins: dict[str, list[dict]] = defaultdict(list)
    for p in policies:
        by_ins[p["insurance_company"] or "Other"].append(p)

    grand_prem = sum(p["premium"] for p in policies)
    rows = []
    for ins, ip in by_ins.items():
        tot_prem = round(sum(p["premium"] for p in ip), 2)
        share = round((tot_prem / grand_prem) * 100, 1) if grand_prem > 0 else 0.0
        rows.append({
            "insurance_company": ins,
            "total_policies": len(ip),
            "bike": sum(1 for p in ip if p["vehicle_category"] == "Bike"),
            "private_car": sum(1 for p in ip if p["vehicle_category"] == "Private Car"),
            "commercial": sum(1 for p in ip if p["vehicle_category"] == "Commercial Vehicle"),
            "total_idv": round(sum(p["idv"] for p in ip), 2),
            "total_premium": tot_prem,
            "amount_collected": round(sum(p["amount_received"] for p in ip), 2),
            "pending_dues": round(sum(p["pending_amount"] for p in ip), 2),
            "commission": round(sum(p["commission_amount"] for p in ip), 2),
            "business_share_pct": share,
        })

    rows.sort(key=lambda x: (-x["total_premium"], -x["total_policies"], x["insurance_company"]))
    total_portfolio = {
        "total_policies": sum(r["total_policies"] for r in rows),
        "bike": sum(r["bike"] for r in rows),
        "private_car": sum(r["private_car"] for r in rows),
        "commercial": sum(r["commercial"] for r in rows),
        "total_idv": round(sum(r["total_idv"] for r in rows), 2),
        "total_premium": round(sum(r["total_premium"] for r in rows), 2),
        "amount_collected": round(sum(r["amount_collected"] for r in rows), 2),
        "pending_dues": round(sum(r["pending_dues"] for r in rows), 2),
        "commission": round(sum(r["commission"] for r in rows), 2),
    }
    return {"rows": rows, "total_portfolio": total_portfolio}


def load_all_payments(conn) -> list[dict]:
    """Load all recorded payment receipts joined with customer & policy info."""
    rows = conn.execute(
        """
        SELECT pay.*, p.customer_name, p.mobile, p.vehicle_reg_no, p.insurance_company, p.policy_number, p.premium
        FROM payments pay
        LEFT JOIN policies p ON p.record_id = pay.record_id
        ORDER BY pay.payment_date DESC, pay.id DESC
        """
    ).fetchall()
    return [
        {
            "id": r["id"],
            "receipt_no": r["receipt_no"],
            "record_id": r["record_id"],
            "customer_id": r["customer_id"],
            "customer_name": r["customer_name"] or "",
            "mobile": r["mobile"] or "",
            "vehicle_reg_no": r["vehicle_reg_no"] or "",
            "insurance_company": r["insurance_company"] or "",
            "policy_number": r["policy_number"] or "",
            "payment_date": r["payment_date"],
            "amount": round(float(r["amount"] or 0), 2),
            "payment_mode": r["payment_mode"],
            "reference_no": r["reference_no"] or "",
            "notes": r["notes"] or "",
        }
        for r in rows
    ]


def compute_ledger_summary(conn, total_commission: float) -> dict:
    """Summarize extra income, business expenses, and net profit."""
    rows = conn.execute(
        "SELECT * FROM business_ledger ORDER BY entry_date DESC, id DESC"
    ).fetchall()
    entries = [
        {
            "id": r["id"],
            "entry_date": r["entry_date"],
            "entry_type": r["entry_type"],
            "category": r["category"],
            "description": r["description"] or "",
            "amount": round(float(r["amount"] or 0), 2),
            "payment_mode": r["payment_mode"] or "Cash",
        }
        for r in rows
    ]
    extra_income = round(sum(e["amount"] for e in entries if e["entry_type"] == "Extra Income"), 2)
    total_expenses = round(sum(e["amount"] for e in entries if e["entry_type"] == "Expense"), 2)
    net_profit = round(total_commission + extra_income - total_expenses, 2)
    return {
        "entries": entries,
        "extra_income": extra_income,
        "total_expenses": total_expenses,
        "total_commission": round(total_commission, 2),
        "net_profit": net_profit,
    }


def compute_daily_weekly_report(policies: list[dict]) -> dict:
    """Compute Today's (Daily) and Last 7 Days (Weekly) business summaries."""
    today = date.today()
    today_iso = today.isoformat()
    week_start_iso = (today - timedelta(days=6)).isoformat()

    def _agg(subset: list[dict]) -> dict:
        return {
            "policies": len(subset),
            "premium": round(sum(p["premium"] for p in subset), 2),
            "received": round(sum(p["amount_received"] for p in subset), 2),
            "pending": round(sum(p["pending_amount"] for p in subset), 2),
            "commission": round(sum(p["commission_amount"] for p in subset), 2),
        }

    daily_list = [p for p in policies if (p["entry_date"] or "")[:10] == today_iso]
    weekly_list = [p for p in policies if week_start_iso <= (p["entry_date"] or "")[:10] <= today_iso]
    return {
        "today_date": today_iso,
        "week_start": week_start_iso,
        "daily": _agg(daily_list),
        "weekly": _agg(weekly_list),
    }


def compute_vehicle_report(policies: list[dict]) -> list[dict]:
    """Aggregate policies by vehicle category for Vehicle-Wise Policy Report."""
    by_cat: dict[str, list[dict]] = defaultdict(list)
    for p in policies:
        by_cat[p["vehicle_category"] or "Other"].append(p)
    rows = []
    for cat, cp in by_cat.items():
        rows.append({
            "vehicle_category": cat,
            "total_policies": len(cp),
            "active": sum(1 for p in cp if p["policy_status"] == "Active"),
            "expired": sum(1 for p in cp if p["policy_status"] == "Expired"),
            "total_idv": round(sum(p["idv"] for p in cp), 2),
            "total_premium": round(sum(p["premium"] for p in cp), 2),
            "amount_collected": round(sum(p["amount_received"] for p in cp), 2),
            "pending_dues": round(sum(p["pending_amount"] for p in cp), 2),
            "commission": round(sum(p["commission_amount"] for p in cp), 2),
        })
    rows.sort(key=lambda x: (-x["total_premium"], -x["total_policies"], x["vehicle_category"]))
    return rows
