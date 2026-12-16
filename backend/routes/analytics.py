from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.config import now_utc
from backend.database import get_db
from backend.deps import get_current_user
from backend.ledger import format_minor
from backend.models import (
    Account,
    Budget,
    Category,
    Holding,
    LedgerEntry,
    LedgerJournal,
    Loan,
    MarketAsset,
    SavingsGoal,
    User,
    gen_id,
)
from backend.routes.accounts import _fx_to_cny_map, _to_cny_minor, _user_accessible_personal_accounts

router = APIRouter(prefix="/api/v1/analytics", tags=["Financial Analytics"])


class RecategorizeReq(BaseModel):
    category_code: str
    tags: list[str] = Field(default_factory=list)


class BudgetUpsertReq(BaseModel):
    category_code: str
    month: Optional[str] = None
    limit_minor: int = Field(..., gt=0)
    alert_threshold_pct: int = Field(80, ge=10, le=100)


class GoalCreateReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    target_minor: int = Field(..., gt=0)
    current_minor: int = Field(0, ge=0)
    target_date: Optional[str] = None


def _compute_unified_analytics_rows(
    db: Session,
    user: User,
    months: int = 12,
    category: Optional[str] = None,
) -> tuple[list[dict], dict[str, str], dict[str, Category]]:
    """
    Single Source of Truth for ALL analytics charts, drill-down tables, and CSV exports (T07):
    - Excludes internal self-transfers (`is_internal_transfer == True`).
    - Excludes credit card repayments (`is_cc_repayment == True`) so CC spending + repayment is NEVER double-counted!
    - Refunds (`is_refund == True`) reduce expense rather than inflating income.
    """
    fx_map, _ = _fx_to_cny_map(db)
    accounts = _user_accessible_personal_accounts(db, user)
    acc_ids = [a.id for a in accounts]
    acc_map = {a.id: a for a in accounts}
    cats = {c.code: c for c in db.execute(select(Category)).scalars().all()}

    if not acc_ids:
        return [], {k: str(v) for k, v in fx_map.items()}, cats

    cutoff = now_utc() - timedelta(days=months * 31)
    stmt = (
        select(LedgerEntry, LedgerJournal)
        .join(LedgerJournal, LedgerJournal.id == LedgerEntry.journal_id)
        .where(
            LedgerEntry.account_id.in_(acc_ids),
            LedgerEntry.posted_at >= cutoff,
            LedgerEntry.is_internal_transfer == False,
            LedgerEntry.is_cc_repayment == False,
        )
        .order_by(desc(LedgerEntry.posted_at))
    )
    if category:
        stmt = stmt.where(LedgerEntry.category_code == category)

    rows = db.execute(stmt).all()
    normalized: list[dict] = []
    for e, j in rows:
        acc = acc_map[e.account_id]
        amt_cny = _to_cny_minor(e.amount_minor, e.currency, fx_map)
        # Classify unified economic flow: EXPENSE, INCOME, or REFUND_OFFSET
        if acc.account_type == "CREDIT_CARD":
            if e.direction == "DEBIT":
                flow = "EXPENSE"
                signed_expense = amt_cny
                signed_income = 0
            elif e.is_refund:
                flow = "REFUND"
                signed_expense = -amt_cny
                signed_income = 0
            else:
                continue
        else:
            if e.direction == "DEBIT":
                flow = "EXPENSE"
                signed_expense = amt_cny
                signed_income = 0
            else:
                if e.is_refund:
                    flow = "REFUND"
                    signed_expense = -amt_cny
                    signed_income = 0
                else:
                    flow = "INCOME"
                    signed_expense = 0
                    signed_income = amt_cny

        dt = e.posted_at
        normalized.append({
            "entry_id": e.id,
            "biz_no": j.biz_no,
            "account_id": acc.id,
            "account_alias": acc.alias,
            "account_type": acc.account_type,
            "flow": flow,
            "amount_cny_minor": amt_cny,
            "signed_expense_minor": signed_expense,
            "signed_income_minor": signed_income,
            "currency": e.currency,
            "category_code": e.category_code,
            "category_name_zh": cats[e.category_code].name_zh if e.category_code in cats else e.category_code,
            "category_name_en": cats[e.category_code].name_en if e.category_code in cats else e.category_code,
            "category_color": cats[e.category_code].color if e.category_code in cats else "#2457F5",
            "counterparty_name": e.counterparty_name,
            "tags": json.loads(e.tags_json or "[]"),
            "memo": e.memo,
            "month": dt.strftime("%Y-%m"),
            "date": dt.strftime("%Y-%m-%d"),
            "posted_at": dt.isoformat(),
        })
    return normalized, {k: str(v) for k, v in fx_map.items()}, cats


@router.get("/overview")
def analytics_overview(
    months: int = Query(12, ge=1, le=24),
    category: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows, fx_rates, cats = _compute_unified_analytics_rows(db, user, months=months, category=category)
    now = now_utc()
    cur_month = now.strftime("%Y-%m")

    total_income = sum(r["signed_income_minor"] for r in rows)
    total_expense = max(0, sum(r["signed_expense_minor"] for r in rows))
    cur_month_income = sum(r["signed_income_minor"] for r in rows if r["month"] == cur_month)
    cur_month_expense = max(0, sum(r["signed_expense_minor"] for r in rows if r["month"] == cur_month))

    # 1. Income/Expense Line & 3. Monthly Spending Bar
    monthly_map: dict[str, dict[str, int]] = defaultdict(lambda: {"income_minor": 0, "expense_minor": 0})
    for r in rows:
        monthly_map[r["month"]]["income_minor"] += r["signed_income_minor"]
        monthly_map[r["month"]]["expense_minor"] += r["signed_expense_minor"]
    month_keys = sorted(monthly_map.keys())
    monthly_series = [
        {
            "month": m,
            "income_minor": monthly_map[m]["income_minor"],
            "expense_minor": max(0, monthly_map[m]["expense_minor"]),
            "net_minor": monthly_map[m]["income_minor"] - max(0, monthly_map[m]["expense_minor"]),
        }
        for m in month_keys
    ]

    # 2. Category Donut
    cat_exp: dict[str, int] = defaultdict(int)
    for r in rows:
        if r["signed_expense_minor"] != 0:
            cat_exp[r["category_code"]] += r["signed_expense_minor"]
    category_donut = sorted(
        [
            {
                "code": code,
                "name_zh": cats[code].name_zh if code in cats else code,
                "name_en": cats[code].name_en if code in cats else code,
                "color": cats[code].color if code in cats else "#2457F5",
                "amount_minor": val,
            }
            for code, val in cat_exp.items() if val > 0
        ],
        key=lambda x: x["amount_minor"],
        reverse=True,
    )

    # 4 & 5 & 9. Annual Asset Area, Allocation Treemap, Net Worth Curve
    fx_map, _ = _fx_to_cny_map(db)
    accounts = [a for a in _user_accessible_personal_accounts(db, user) if a.status != "CLOSED"]
    treemap = []
    cur_assets = 0
    cur_liab = 0
    for a in accounts:
        v = _to_cny_minor(a.ledger_balance_minor, a.currency, fx_map)
        if a.account_type == "CREDIT_CARD":
            cur_liab += max(0, v)
        elif v > 0:
            cur_assets += v
            treemap.append({"name": f"{a.alias} ({a.currency})", "value_minor": v, "type": a.account_type})
    holdings = db.execute(
        select(Holding, MarketAsset).join(MarketAsset, MarketAsset.id == Holding.asset_id).where(Holding.user_id == user.id, Holding.quantity_micros > 0)
    ).all()
    for h, ma in holdings:
        mv = int((Decimal(h.quantity_micros) * Decimal(ma.price_minor) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        cur_assets += mv
        treemap.append({"name": ma.name, "value_minor": mv, "type": "WEALTH"})
    loans = db.execute(select(Loan).where(Loan.user_id == user.id, Loan.status == "DISBURSED")).scalars().all()
    cur_liab += sum(_to_cny_minor(l.remaining_principal_minor, l.currency, fx_map) for l in loans)

    # Back-project net worth & annual assets from current snapshot using monthly net flows
    net_worth_curve = []
    running_assets = cur_assets
    running_nw = cur_assets - cur_liab
    for ms in reversed(monthly_series):
        net_worth_curve.append({
            "month": ms["month"],
            "assets_minor": max(0, running_assets),
            "liabilities_minor": cur_liab,
            "net_worth_minor": running_nw,
        })
        running_assets -= ms["net_minor"]
        running_nw -= ms["net_minor"]
    net_worth_curve.reverse()

    # 6. Daily Spending Heatmap (last 90 days)
    daily_exp: dict[str, int] = defaultdict(int)
    for r in rows:
        if r["signed_expense_minor"] > 0:
            daily_exp[r["date"]] += r["signed_expense_minor"]
    heatmap = [{"date": d, "amount_minor": amt} for d, amt in sorted(daily_exp.items())[-90:]]

    # 7. Cashflow Sankey (Income Sources -> Total Cashflow -> Expense Categories + Net Savings)
    inc_by_cat: dict[str, int] = defaultdict(int)
    for r in rows:
        if r["signed_income_minor"] > 0:
            inc_by_cat[r["category_name_zh"]] += r["signed_income_minor"]
    sankey_nodes_set: set[str] = {"可支配资金池"}
    sankey_links: list[dict] = []
    for k, v in sorted(inc_by_cat.items(), key=lambda x: x[1], reverse=True)[:5]:
        src_name = f"收入:{k}"
        sankey_nodes_set.add(src_name)
        sankey_links.append({"source": src_name, "target": "可支配资金池", "value": round(v / 100, 2)})
    for item in category_donut[:6]:
        dst_name = f"支出:{item['name_zh']}"
        sankey_nodes_set.add(dst_name)
        sankey_links.append({"source": "可支配资金池", "target": dst_name, "value": round(item["amount_minor"] / 100, 2)})
    if total_income > total_expense:
        sankey_nodes_set.add("净结余/储蓄")
        sankey_links.append({"source": "可支配资金池", "target": "净结余/储蓄", "value": round((total_income - total_expense) / 100, 2)})
    sankey = {"nodes": [{"name": n} for n in sankey_nodes_set], "links": sankey_links}

    # 8. Budgets Progress & Overspend Alerts
    cur_cat_exp: dict[str, int] = defaultdict(int)
    for r in rows:
        if r["month"] == cur_month and r["signed_expense_minor"] != 0:
            cur_cat_exp[r["category_code"]] += r["signed_expense_minor"]
    budgets = db.execute(select(Budget).where(Budget.user_id == user.id, Budget.month == cur_month)).scalars().all()
    budget_progress = []
    for b in budgets:
        spent = max(0, cur_cat_exp.get(b.category_code, 0))
        pct = int(spent * 100 // max(1, b.limit_minor))
        budget_progress.append({
            "id": b.id, "category_code": b.category_code,
            "category_name_zh": cats[b.category_code].name_zh if b.category_code in cats else b.category_code,
            "limit_minor": b.limit_minor, "spent_minor": spent, "pct": pct,
            "alert": pct >= b.alert_threshold_pct, "overspent": spent > b.limit_minor,
        })

    # Recurring / Subscription Detection (same counterparty appearing in >= 2 distinct months)
    cp_months: dict[str, set[str]] = defaultdict(set)
    cp_last_amt: dict[str, int] = {}
    for r in rows:
        if r["signed_expense_minor"] > 0 and r["counterparty_name"]:
            cp_months[r["counterparty_name"]].add(r["month"])
            cp_last_amt[r["counterparty_name"]] = r["signed_expense_minor"]
    subscriptions = [
        {"merchant": cp, "months_count": len(ms), "typical_amount_minor": cp_last_amt[cp]}
        for cp, ms in cp_months.items() if len(ms) >= 2
    ]
    subscriptions.sort(key=lambda x: (-x["months_count"], -x["typical_amount_minor"]))

    # Savings Goals
    goals = db.execute(select(SavingsGoal).where(SavingsGoal.user_id == user.id)).scalars().all()

    # Cashflow Forecast (requires >= 2 months of data; otherwise explicitly returns insufficient_data)
    if len(monthly_series) < 2:
        forecast = {
            "available": False,
            "reason": "历史有效收支月份不足 2 个月，暂不出具现金流预测（避免误导）。",
            "points": [],
        }
    else:
        recent_n = monthly_series[-min(6, len(monthly_series)):]
        avg_inc = sum(x["income_minor"] for x in recent_n) // len(recent_n)
        avg_exp = sum(x["expense_minor"] for x in recent_n) // len(recent_n)
        pts = []
        for f_m in range(1, 4):
            f_dt = now + timedelta(days=30 * f_m)
            pts.append({
                "month": f_dt.strftime("%Y-%m"),
                "projected_income_minor": avg_inc,
                "projected_expense_minor": avg_exp,
                "projected_net_minor": avg_inc - avg_exp,
            })
        forecast = {
            "available": True,
            "basis": f"基于近 {len(recent_n)} 个月剔除内部互转与信用卡还款后的月均净收支推算",
            "points": pts,
        }

    return {
        "accounting_rules": {
            "exclude_self_transfers": True,
            "dedup_credit_card_repayments": True,
            "refunds_offset_original_expense": True,
            "fx_rates_snapshot": fx_rates,
        },
        "summary": {
            "period_months": months,
            "total_income_minor": total_income,
            "total_expense_minor": total_expense,
            "net_savings_minor": total_income - total_expense,
            "savings_rate_pct": round((total_income - total_expense) * 100 / total_income, 1) if total_income > 0 else 0.0,
            "current_month": cur_month,
            "current_month_income_minor": cur_month_income,
            "current_month_expense_minor": cur_month_expense,
        },
        "charts": {
            "monthly_series": monthly_series,
            "category_donut": category_donut,
            "allocation_treemap": treemap,
            "net_worth_curve": net_worth_curve,
            "spending_heatmap": heatmap,
            "cashflow_sankey": sankey,
            "budget_progress": budget_progress,
        },
        "subscriptions": subscriptions[:10],
        "savings_goals": [
            {"id": g.id, "name": g.name, "target_minor": g.target_minor, "current_minor": g.current_minor, "pct": min(100, int(g.current_minor * 100 // max(1, g.target_minor)))}
            for g in goals
        ],
        "forecast": forecast,
        "categories": [{"code": c.code, "name_zh": c.name_zh, "name_en": c.name_en, "kind": c.kind, "color": c.color} for c in cats.values()],
        "drilldown_sample": rows[:50],
    }


@router.get("/drilldown")
def analytics_drilldown(
    months: int = Query(12, ge=1, le=24),
    category: Optional[str] = None,
    month: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows, _, _ = _compute_unified_analytics_rows(db, user, months=months, category=category)
    if month:
        rows = [r for r in rows if r["month"] == month]
    return {
        "count": len(rows),
        "total_expense_minor": max(0, sum(r["signed_expense_minor"] for r in rows)),
        "total_income_minor": sum(r["signed_income_minor"] for r in rows),
        "items": rows[:200],
    }


@router.get("/export")
def analytics_export_csv(
    months: int = Query(12, ge=1, le=24),
    category: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Export CSV using the EXACT same unified statistical rules as charts & drilldown (T07)."""
    rows, _, _ = _compute_unified_analytics_rows(db, user, months=months, category=category)
    total_exp = max(0, sum(r["signed_expense_minor"] for r in rows))
    total_inc = sum(r["signed_income_minor"] for r in rows)

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["# AURORA BANK 财务分析明细导出（模拟环境 · 无真实资金效力）"])
    w.writerow(["# 口径说明：已排除本人账户互转与信用卡还款，退款抵减原消费"])
    w.writerow(["# 汇总收入(CNY)", format_minor(total_inc), "汇总支出(CNY)", format_minor(total_exp)])
    w.writerow(["日期", "业务编号", "账户", "收支方向", "分类", "对手方", "折算CNY金额", "标签", "备注"])
    for r in rows:
        w.writerow([
            r["date"], r["biz_no"], r["account_alias"], r["flow"],
            r["category_name_zh"], r["counterparty_name"],
            format_minor(r["amount_cny_minor"]), ",".join(r["tags"]), r["memo"],
        ])
    return Response(
        content=("\ufeff" + buf.getvalue()).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="aurora_analytics_report.csv"'},
    )


@router.patch("/entries/{entry_id}")
def recategorize_entry(entry_id: str, req: RecategorizeReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    entry = db.execute(select(LedgerEntry).where(LedgerEntry.id == entry_id)).scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail={"code": "ENTRY_NOT_FOUND", "message": "交易分录不存在"})
    acc_ids = {a.id for a in _user_accessible_personal_accounts(db, user)}
    if entry.account_id not in acc_ids:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "无权修改他人交易分类"})
    entry.category_code = req.category_code
    entry.tags_json = json.dumps(req.tags[:8], ensure_ascii=False)
    db.commit()
    return {"updated": True, "entry_id": entry.id, "category_code": entry.category_code, "tags": req.tags[:8]}


@router.post("/budgets")
def upsert_budget(req: BudgetUpsertReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = req.month or now_utc().strftime("%Y-%m")
    b = db.execute(
        select(Budget).where(Budget.user_id == user.id, Budget.category_code == req.category_code, Budget.month == m)
    ).scalar_one_or_none()
    if b:
        b.limit_minor = req.limit_minor
        b.alert_threshold_pct = req.alert_threshold_pct
    else:
        b = Budget(
            id=gen_id("bdg_"), user_id=user.id, category_code=req.category_code,
            month=m, limit_minor=req.limit_minor, alert_threshold_pct=req.alert_threshold_pct,
        )
        db.add(b)
    db.commit()
    return {"id": b.id, "category_code": b.category_code, "limit_minor": b.limit_minor}


@router.post("/goals")
def create_goal(req: GoalCreateReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    tdt = datetime.fromisoformat(req.target_date).replace(tzinfo=timezone.utc) if req.target_date else None
    g = SavingsGoal(
        id=gen_id("gol_"), user_id=user.id, name=req.name.strip(),
        target_minor=req.target_minor, current_minor=req.current_minor, target_date=tdt,
    )
    db.add(g)
    db.commit()
    return {"id": g.id, "name": g.name}
