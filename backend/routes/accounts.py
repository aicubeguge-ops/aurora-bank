from __future__ import annotations

import csv
import io
import json
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from backend.config import now_utc
from backend.database import atomic_write_transaction, get_db
from backend.deps import check_account_access, get_current_user
from backend.ledger import (
    LedgerError,
    create_hold,
    format_minor,
    release_hold,
    write_audit_log,
)
from backend.models import (
    Account,
    AccountMember,
    Budget,
    Card,
    CreditStatement,
    DepositContract,
    FxRate,
    Hold,
    Holding,
    LedgerEntry,
    LedgerJournal,
    Loan,
    MarketAsset,
    Notification,
    Payee,
    SavingsGoal,
    User,
    UtilityBill,
    gen_id,
)
from backend.pdf_service import generate_account_statement_pdf
from backend.security import mask_account_no

router = APIRouter(prefix="/api/v1", tags=["Accounts & Dashboard"])


class OpenAccountReq(BaseModel):
    account_type: str = "CHECKING"  # CHECKING, SAVINGS, MULTI_CURRENCY, JOINT
    currency: str = "CNY"
    alias: str = Field(..., min_length=1, max_length=80)
    joint_member_username: Optional[str] = None
    joint_permission: str = "TRANSACT"  # TRANSACT, VIEW_ONLY


class RenameAccountReq(BaseModel):
    alias: str = Field(..., min_length=1, max_length=80)


class AccountFreezeReq(BaseModel):
    reason: str = Field(..., min_length=2, max_length=200)


class HoldCreateReq(BaseModel):
    amount_minor: int = Field(..., gt=0)
    reason: str = Field(..., min_length=2, max_length=200)


def _fx_to_cny_map(db: Session) -> tuple[dict[str, Decimal], str]:
    rates = db.execute(select(FxRate).where(FxRate.quote_currency == "CNY")).scalars().all()
    mp: dict[str, Decimal] = {"CNY": Decimal("1")}
    as_of = now_utc().isoformat()
    for r in rates:
        mp[r.base_currency] = Decimal(r.rate_str)
        if r.simulated_as_of:
            as_of = r.simulated_as_of.isoformat()
    return mp, as_of


def _to_cny_minor(amount_minor: int, currency: str, fx_map: dict[str, Decimal]) -> int:
    if currency == "CNY":
        return amount_minor
    rate = fx_map.get(currency, Decimal("1"))
    return int((Decimal(amount_minor) * rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _serialize_account(db: Session, acc: Account, fx_map: dict[str, Decimal] | None = None) -> dict:
    cny_equiv = _to_cny_minor(acc.ledger_balance_minor, acc.currency, fx_map) if fx_map else acc.ledger_balance_minor
    members = []
    if acc.account_type == "JOINT":
        mrows = db.execute(
            select(AccountMember, User)
            .join(User, User.id == AccountMember.user_id)
            .where(AccountMember.account_id == acc.id)
        ).all()
        members = [
            {"user_id": u.id, "username": u.username, "full_name": u.full_name, "permission": m.permission}
            for m, u in mrows
        ]
    return {
        "id": acc.id,
        "account_no": acc.account_no,
        "account_no_masked": mask_account_no(acc.account_no),
        "owner_user_id": acc.owner_user_id,
        "enterprise_id": acc.enterprise_id,
        "account_type": acc.account_type,
        "currency": acc.currency,
        "alias": acc.alias,
        "status": acc.status,
        "freeze_reason": acc.freeze_reason,
        "ledger_balance_minor": acc.ledger_balance_minor,
        "held_amount_minor": acc.held_amount_minor,
        "available_balance_minor": acc.available_balance_minor,
        "credit_limit_minor": acc.credit_limit_minor,
        "daily_transfer_limit_minor": acc.daily_transfer_limit_minor,
        "cny_equivalent_minor": cny_equiv,
        "members": members,
        "created_at": acc.created_at.isoformat() if acc.created_at else None,
    }


def _user_accessible_personal_accounts(db: Session, user: User) -> list[Account]:
    own = db.execute(
        select(Account).where(Account.owner_user_id == user.id, Account.is_system == False)
    ).scalars().all()
    joint_ids = [
        r[0]
        for r in db.execute(select(AccountMember.account_id).where(AccountMember.user_id == user.id)).all()
    ]
    seen = {a.id for a in own}
    if joint_ids:
        j_accs = db.execute(select(Account).where(Account.id.in_(joint_ids))).scalars().all()
        for ja in j_accs:
            if ja.id not in seen:
                own.append(ja)
                seen.add(ja.id)
    return own


@router.get("/dashboard/summary")
def personal_dashboard_summary(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    fx_map, fx_as_of = _fx_to_cny_map(db)
    accounts = [a for a in _user_accessible_personal_accounts(db, user) if a.status != "CLOSED"]
    acc_ids = [a.id for a in accounts]

    total_assets_cny = 0
    total_avail_cny = 0
    total_held_cny = 0
    cc_debt_cny = 0
    allocation_map: dict[str, int] = {"活期现金": 0, "储蓄与定存": 0, "外币资产": 0, "财富投资": 0}

    for a in accounts:
        if a.account_type == "CREDIT_CARD":
            cc_debt_cny += _to_cny_minor(max(0, a.ledger_balance_minor), a.currency, fx_map)
        else:
            cny_bal = _to_cny_minor(a.ledger_balance_minor, a.currency, fx_map)
            cny_avail = _to_cny_minor(a.available_balance_minor, a.currency, fx_map)
            cny_held = _to_cny_minor(a.held_amount_minor, a.currency, fx_map)
            total_assets_cny += cny_bal
            total_avail_cny += cny_avail
            total_held_cny += cny_held
            if a.currency != "CNY":
                allocation_map["外币资产"] += cny_bal
            elif a.account_type in ("SAVINGS", "FIXED_DEPOSIT"):
                allocation_map["储蓄与定存"] += cny_bal
            else:
                allocation_map["活期现金"] += cny_bal

    # Wealth holdings market value
    h_rows = db.execute(
        select(Holding, MarketAsset).join(MarketAsset, MarketAsset.id == Holding.asset_id).where(Holding.user_id == user.id, Holding.quantity_micros > 0)
    ).all()
    wealth_val = 0
    for h, ma in h_rows:
        mv = int((Decimal(h.quantity_micros) * Decimal(ma.price_minor) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        wealth_val += _to_cny_minor(mv, ma.currency, fx_map)
    allocation_map["财富投资"] = wealth_val
    total_assets_cny += wealth_val

    # Active Loans Liability
    loans = db.execute(
        select(Loan).where(Loan.user_id == user.id, Loan.status == "DISBURSED", Loan.remaining_principal_minor > 0)
    ).scalars().all()
    loan_debt_cny = sum(_to_cny_minor(l.remaining_principal_minor, l.currency, fx_map) for l in loans)
    total_liabilities_cny = cc_debt_cny + loan_debt_cny
    net_worth_cny = total_assets_cny - total_liabilities_cny

    # This month income & expense (strict analytics rules: exclude internal transfer & CC repayment!)
    now = now_utc()
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_income = 0
    month_expense = 0
    recent_txns = []
    trend_points = []

    if acc_ids:
        acc_type_by_id = {a.id: a.account_type for a in accounts}
        m_entries = db.execute(
            select(LedgerEntry).where(LedgerEntry.account_id.in_(acc_ids), LedgerEntry.posted_at >= month_start)
        ).scalars().all()
        for e in m_entries:
            if e.is_internal_transfer or e.is_cc_repayment:
                continue
            atype = acc_type_by_id.get(e.account_id, "CHECKING")
            amt_cny = _to_cny_minor(e.amount_minor, e.currency, fx_map)
            if atype == "CREDIT_CARD":
                if e.direction == "DEBIT":
                    month_expense += amt_cny
                elif e.is_refund:
                    month_expense -= amt_cny
            else:
                if e.direction == "CREDIT":
                    if e.is_refund:
                        month_expense -= amt_cny
                    else:
                        month_income += amt_cny
                else:
                    month_expense += amt_cny
        month_expense = max(0, month_expense)

        # 6-month trend points
        for back in range(5, -1, -1):
            m_dt = (now - timedelta(days=back * 30)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            m_end = m_dt + timedelta(days=31)
            label = m_dt.strftime("%Y-%m")
            ents = db.execute(
                select(LedgerEntry).where(
                    LedgerEntry.account_id.in_(acc_ids),
                    LedgerEntry.posted_at >= m_dt,
                    LedgerEntry.posted_at < m_end,
                    LedgerEntry.is_internal_transfer == False,
                    LedgerEntry.is_cc_repayment == False,
                )
            ).scalars().all()
            inc = 0
            exp = 0
            for e in ents:
                at = acc_type_by_id.get(e.account_id, "CHECKING")
                v = _to_cny_minor(e.amount_minor, e.currency, fx_map)
                if at == "CREDIT_CARD":
                    if e.direction == "DEBIT":
                        exp += v
                else:
                    if e.direction == "CREDIT":
                        inc += v
                    else:
                        exp += v
            trend_points.append({"month": label, "income_minor": inc, "expense_minor": exp, "net_minor": inc - exp})

        # Recent 12 transactions
        rec_rows = db.execute(
            select(LedgerEntry, LedgerJournal, Account)
            .join(LedgerJournal, LedgerJournal.id == LedgerEntry.journal_id)
            .join(Account, Account.id == LedgerEntry.account_id)
            .where(LedgerEntry.account_id.in_(acc_ids))
            .order_by(desc(LedgerEntry.posted_at))
            .limit(12)
        ).all()
        for e, j, a in rec_rows:
            recent_txns.append({
                "id": e.id,
                "biz_no": j.biz_no,
                "journal_type": j.journal_type,
                "account_id": a.id,
                "account_alias": a.alias,
                "account_type": a.account_type,
                "direction": e.direction,
                "amount_minor": e.amount_minor,
                "currency": e.currency,
                "balance_after_minor": e.balance_after_minor,
                "counterparty_name": e.counterparty_name,
                "category_code": e.category_code,
                "memo": e.memo,
                "posted_at": e.posted_at.isoformat() if e.posted_at else None,
            })

    # Cards, Favorite Payees, Bills, Goals, Budgets, Notifications
    cards = db.execute(select(Card).where(Card.user_id == user.id, Card.status != "REPLACED").order_by(Card.created_at)).scalars().all()
    payees = db.execute(
        select(Payee).where(Payee.owner_user_id == user.id, Payee.enterprise_id.is_(None)).order_by(desc(Payee.is_favorite), Payee.created_at).limit(6)
    ).scalars().all()
    unpaid_bills = db.execute(
        select(UtilityBill).where(UtilityBill.user_id == user.id, UtilityBill.status == "UNPAID").order_by(UtilityBill.due_date).limit(5)
    ).scalars().all()
    goals = db.execute(select(SavingsGoal).where(SavingsGoal.user_id == user.id, SavingsGoal.status == "ACTIVE")).scalars().all()
    budgets = db.execute(select(Budget).where(Budget.user_id == user.id, Budget.month == now.strftime("%Y-%m"))).scalars().all()
    notifs = db.execute(
        select(Notification).where(Notification.user_id == user.id).order_by(desc(Notification.created_at)).limit(8)
    ).scalars().all()
    cc_stmts = db.execute(
        select(CreditStatement).where(CreditStatement.user_id == user.id, CreditStatement.status != "PAID")
    ).scalars().all()

    todos = []
    for b in unpaid_bills[:3]:
        todos.append({"type": "UTILITY", "title": f"待缴{b.provider_name}账单", "amount_minor": b.amount_minor, "currency": b.currency, "due": b.due_date.strftime("%Y-%m-%d"), "action": "utilities"})
    for s in cc_stmts:
        rem = max(0, s.total_due_minor - s.paid_minor)
        if rem > 0:
            todos.append({"type": "CREDIT_BILL", "title": f"信用卡 {s.statement_month} 账单待还", "amount_minor": rem, "currency": "CNY", "due": s.due_date.strftime("%Y-%m-%d"), "action": "finance"})

    return {
        "fx_valuation": {
            "base": "CNY",
            "rates": {k: str(v) for k, v in fx_map.items()},
            "simulated_as_of": fx_as_of,
        },
        "kpis": {
            "total_assets_cny_minor": total_assets_cny,
            "available_balance_cny_minor": total_avail_cny,
            "held_amount_cny_minor": total_held_cny,
            "total_liabilities_cny_minor": total_liabilities_cny,
            "net_worth_cny_minor": net_worth_cny,
            "month_income_cny_minor": month_income,
            "month_expense_cny_minor": month_expense,
        },
        "trend": trend_points,
        "allocation": [{"name": k, "value_minor": v} for k, v in allocation_map.items() if v > 0],
        "accounts": [_serialize_account(db, a, fx_map) for a in accounts],
        "cards": [
            {
                "id": c.id, "account_id": c.account_id, "masked_no": c.masked_no,
                "holder_name": c.holder_name, "card_type": c.card_type, "skin": c.skin,
                "status": c.status, "expiry_mm_yy": c.expiry_mm_yy,
                "single_limit_minor": c.single_limit_minor, "daily_limit_minor": c.daily_limit_minor,
            }
            for c in cards
        ],
        "favorite_payees": [
            {"id": p.id, "name": p.name, "bank_name": p.bank_name, "account_no": p.account_no, "account_no_masked": mask_account_no(p.account_no), "currency": p.currency, "is_internal": p.is_internal}
            for p in payees
        ],
        "recent_transactions": recent_txns,
        "unpaid_bills": [
            {"id": b.id, "category": b.category, "provider_name": b.provider_name, "amount_minor": b.amount_minor, "due_date": b.due_date.strftime("%Y-%m-%d")}
            for b in unpaid_bills
        ],
        "savings_goals": [
            {"id": g.id, "name": g.name, "target_minor": g.target_minor, "current_minor": g.current_minor, "pct": min(100, int(g.current_minor * 100 // max(1, g.target_minor)))}
            for g in goals
        ],
        "budgets": [{"id": b.id, "category_code": b.category_code, "limit_minor": b.limit_minor} for b in budgets],
        "todos": todos,
        "notifications": [
            {"id": n.id, "title": n.title, "content": n.content, "category": n.category, "is_read": n.is_read, "created_at": n.created_at.isoformat()}
            for n in notifs
        ],
    }


@router.get("/accounts")
def list_accounts(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    fx_map, fx_as_of = _fx_to_cny_map(db)
    accs = _user_accessible_personal_accounts(db, user)
    return {
        "fx_as_of": fx_as_of,
        "items": [_serialize_account(db, a, fx_map) for a in accs],
    }


@router.post("/accounts")
def open_account(req: OpenAccountReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if req.account_type not in ("CHECKING", "SAVINGS", "FIXED_DEPOSIT", "MULTI_CURRENCY", "JOINT"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_ACCOUNT_TYPE", "message": "不支持的账户类型"})
    if req.currency not in ("CNY", "USD", "EUR", "HKD", "GBP", "JPY"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_CURRENCY", "message": "不支持的币种"})

    acc_no = f"622848{random.SystemRandom().randint(1000000000, 9999999999)}"
    acc = Account(
        id=gen_id("acc_"),
        account_no=acc_no,
        owner_user_id=user.id,
        account_type=req.account_type,
        normal_side="CREDIT",
        currency=req.currency,
        alias=req.alias.strip(),
        status="ACTIVE",
        ledger_balance_minor=0,
        held_amount_minor=0,
        created_at=now_utc(),
    )
    db.add(acc)
    db.flush()

    if req.account_type == "JOINT":
        db.add(AccountMember(id=gen_id("acm_"), account_id=acc.id, user_id=user.id, permission="OWNER"))
        if req.joint_member_username:
            other = db.execute(select(User).where(User.username == req.joint_member_username.strip())).scalar_one_or_none()
            if not other:
                raise HTTPException(status_code=404, detail={"code": "MEMBER_NOT_FOUND", "message": "未找到联名成员用户名"})
            if other.id != user.id:
                perm = req.joint_permission if req.joint_permission in ("TRANSACT", "VIEW_ONLY") else "VIEW_ONLY"
                db.add(AccountMember(id=gen_id("acm_"), account_id=acc.id, user_id=other.id, permission=perm))

    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="ACCOUNT_OPEN",
        target_type="ACCOUNT", target_id=acc.id, reason=f"自助开立 {req.account_type} ({req.currency})",
    )
    db.commit()
    fx_map, _ = _fx_to_cny_map(db)
    return {"account": _serialize_account(db, acc, fx_map)}


@router.get("/accounts/{account_id}")
def get_account_detail(account_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "账户不存在"})
    check_account_access(db, user, acc)
    fx_map, _ = _fx_to_cny_map(db)
    holds = db.execute(select(Hold).where(Hold.account_id == acc.id).order_by(desc(Hold.created_at)).limit(20)).scalars().all()
    return {
        "account": _serialize_account(db, acc, fx_map),
        "holds": [
            {
                "id": h.id, "biz_no": h.biz_no, "amount_minor": h.amount_minor, "currency": h.currency,
                "reason": h.reason, "status": h.status, "created_at": h.created_at.isoformat(),
                "released_at": h.released_at.isoformat() if h.released_at else None,
            }
            for h in holds
        ],
    }


@router.patch("/accounts/{account_id}/alias")
def rename_account(account_id: str, req: RenameAccountReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "账户不存在"})
    check_account_access(db, user, acc, require_transact=True)
    acc.alias = req.alias.strip()
    db.commit()
    fx_map, _ = _fx_to_cny_map(db)
    return {"account": _serialize_account(db, acc, fx_map)}


@router.post("/accounts/{account_id}/freeze")
def freeze_account(account_id: str, req: AccountFreezeReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "账户不存在"})
    check_account_access(db, user, acc, require_transact=True)
    if acc.status == "CLOSED":
        raise HTTPException(status_code=400, detail={"code": "ACCOUNT_CLOSED", "message": "已销户账户不可冻结"})
    acc.status = "FROZEN"
    acc.freeze_reason = req.reason.strip()
    acc.frozen_by = user.id
    acc.frozen_at = now_utc()
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="ACCOUNT_FREEZE",
        target_type="ACCOUNT", target_id=acc.id, reason=req.reason.strip(),
    )
    db.commit()
    return {"status": acc.status, "freeze_reason": acc.freeze_reason}


@router.post("/accounts/{account_id}/unfreeze")
def unfreeze_account(account_id: str, req: AccountFreezeReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "账户不存在"})
    check_account_access(db, user, acc, require_transact=True)
    acc.status = "ACTIVE"
    acc.freeze_reason = None
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="ACCOUNT_UNFREEZE",
        target_type="ACCOUNT", target_id=acc.id, reason=req.reason.strip(),
    )
    db.commit()
    return {"status": acc.status}


@router.post("/accounts/{account_id}/close")
def close_single_account(account_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "账户不存在"})
    check_account_access(db, user, acc, require_transact=True)
    if acc.ledger_balance_minor != 0 or acc.held_amount_minor != 0:
        raise HTTPException(
            status_code=400,
            detail={"code": "NONZERO_BALANCE", "message": f"请先结清余额（账面 {format_minor(acc.ledger_balance_minor)}，冻结 {format_minor(acc.held_amount_minor)}）后再销户"},
        )
    acc.status = "CLOSED"
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="ACCOUNT_CLOSE",
        target_type="ACCOUNT", target_id=acc.id, reason="余额清零后主动销户",
    )
    db.commit()
    return {"closed": True, "account_id": acc.id}


@router.post("/accounts/{account_id}/holds")
def api_create_hold(account_id: str, req: HoldCreateReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "账户不存在"})
    check_account_access(db, user, acc, require_transact=True)
    try:
        with atomic_write_transaction(db, [acc.id]):
            acc_locked = db.execute(select(Account).where(Account.id == acc.id)).scalar_one()
            h = create_hold(db, account=acc_locked, amount_minor=req.amount_minor, reason=req.reason.strip(), created_by=user.id)
            write_audit_log(
                db, actor_user_id=user.id, actor_role=user.role, action="HOLD_CREATE",
                target_type="HOLD", target_id=h.id, biz_no=h.biz_no, reason=req.reason.strip(),
                detail={"account_id": acc.id, "amount_minor": req.amount_minor},
            )
            res = {
                "hold_id": h.id, "biz_no": h.biz_no, "amount_minor": h.amount_minor,
                "status": h.status, "held_amount_minor": acc_locked.held_amount_minor,
                "available_balance_minor": acc_locked.available_balance_minor,
            }
        return res
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


@router.post("/holds/{hold_id}/release")
def api_release_hold(hold_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    hold = db.execute(select(Hold).where(Hold.id == hold_id)).scalar_one_or_none()
    if not hold:
        raise HTTPException(status_code=404, detail={"code": "HOLD_NOT_FOUND", "message": "冻结记录不存在"})
    acc = db.execute(select(Account).where(Account.id == hold.account_id)).scalar_one()
    check_account_access(db, user, acc, require_transact=True)
    try:
        with atomic_write_transaction(db, [acc.id]):
            h = release_hold(db, hold_id=hold_id, released_by=user.id)
            acc_locked = db.execute(select(Account).where(Account.id == acc.id)).scalar_one()
            write_audit_log(
                db, actor_user_id=user.id, actor_role=user.role, action="HOLD_RELEASE",
                target_type="HOLD", target_id=h.id, biz_no=h.biz_no, reason="解除资金冻结",
            )
            return {
                "hold_id": h.id, "status": h.status,
                "held_amount_minor": acc_locked.held_amount_minor,
                "available_balance_minor": acc_locked.available_balance_minor,
            }
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


def _query_account_entries(
    db: Session,
    account_id: str,
    q: Optional[str] = None,
    direction: Optional[str] = None,
    category: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    min_amount_minor: Optional[int] = None,
    max_amount_minor: Optional[int] = None,
    page: int = 1,
    page_size: int = 20,
):
    stmt = (
        select(LedgerEntry, LedgerJournal)
        .join(LedgerJournal, LedgerJournal.id == LedgerEntry.journal_id)
        .where(LedgerEntry.account_id == account_id)
    )
    if direction in ("DEBIT", "CREDIT"):
        stmt = stmt.where(LedgerEntry.direction == direction)
    if category:
        stmt = stmt.where(LedgerEntry.category_code == category)
    if date_from:
        dt_f = datetime.fromisoformat(date_from).replace(tzinfo=timezone.utc)
        stmt = stmt.where(LedgerEntry.posted_at >= dt_f)
    if date_to:
        dt_t = datetime.fromisoformat(date_to).replace(tzinfo=timezone.utc) + timedelta(days=1)
        stmt = stmt.where(LedgerEntry.posted_at < dt_t)
    if min_amount_minor is not None:
        stmt = stmt.where(LedgerEntry.amount_minor >= min_amount_minor)
    if max_amount_minor is not None:
        stmt = stmt.where(LedgerEntry.amount_minor <= max_amount_minor)
    if q:
        pat = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                LedgerEntry.counterparty_name.ilike(pat),
                LedgerEntry.memo.ilike(pat),
                LedgerJournal.biz_no.ilike(pat),
                LedgerJournal.description.ilike(pat),
            )
        )

    total = db.execute(select(func.count()).select_from(stmt.subquery())).scalar_one()
    rows = db.execute(
        stmt.order_by(desc(LedgerEntry.posted_at), desc(LedgerEntry.id))
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items = [
        {
            "id": e.id,
            "journal_id": j.id,
            "biz_no": j.biz_no,
            "journal_type": j.journal_type,
            "description": j.description,
            "direction": e.direction,
            "amount_minor": e.amount_minor,
            "currency": e.currency,
            "balance_after_minor": e.balance_after_minor,
            "counterparty_name": e.counterparty_name,
            "category_code": e.category_code,
            "is_internal_transfer": e.is_internal_transfer,
            "is_cc_repayment": e.is_cc_repayment,
            "is_refund": e.is_refund,
            "tags": json.loads(e.tags_json or "[]"),
            "memo": e.memo,
            "posted_at": e.posted_at.isoformat() if e.posted_at else None,
            "reversed": j.reversed_by_journal_id is not None,
        }
        for e, j in rows
    ]
    return int(total), items


@router.get("/accounts/{account_id}/transactions")
def list_account_transactions(
    account_id: str,
    q: Optional[str] = None,
    direction: Optional[str] = None,
    category: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    min_amount_minor: Optional[int] = None,
    max_amount_minor: Optional[int] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "账户不存在"})
    check_account_access(db, user, acc)
    total, items = _query_account_entries(
        db, account_id, q, direction, category, date_from, date_to, min_amount_minor, max_amount_minor, page, page_size
    )
    return {"total": total, "page": page, "page_size": page_size, "items": items}


@router.get("/accounts/{account_id}/statement")
def export_account_statement(
    account_id: str,
    fmt: str = Query("csv", pattern="^(csv|pdf)$"),
    locale: str = "zh-CN",
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "账户不存在"})
    check_account_access(db, user, acc)
    _total, items = _query_account_entries(db, account_id, date_from=date_from, date_to=date_to, page=1, page_size=500)

    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["# AURORA BANK 极光银行对账单（模拟环境 · 无真实资金效力）"])
        writer.writerow(["# 账户", acc.alias, mask_account_no(acc.account_no), acc.currency])
        writer.writerow(["时间", "业务编号", "类型", "方向", "金额", "币种", "交易后余额", "对手方", "分类", "备注"])
        for row in items:
            writer.writerow([
                row["posted_at"], row["biz_no"], row["journal_type"], row["direction"],
                format_minor(row["amount_minor"]), row["currency"],
                format_minor(row["balance_after_minor"]), row["counterparty_name"],
                row["category_code"], row["memo"],
            ])
        csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
        return Response(
            content=csv_bytes,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="aurora_statement_{acc.account_no[-4:]}.csv"'},
        )

    fx_map, _ = _fx_to_cny_map(db)
    pdf_bytes = generate_account_statement_pdf(_serialize_account(db, acc, fx_map), items, locale=locale)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="aurora_statement_{acc.account_no[-4:]}.pdf"'},
    )


@router.get("/notifications")
def list_notifications(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Notification).where(Notification.user_id == user.id).order_by(desc(Notification.created_at)).limit(30)
    ).scalars().all()
    return {
        "unread_count": sum(1 for r in rows if not r.is_read),
        "items": [
            {
                "id": r.id, "title": r.title, "content": r.content, "category": r.category,
                "ref_biz_no": r.ref_biz_no, "is_read": r.is_read, "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.post("/notifications/{notif_id}/read")
def read_notification(notif_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    n = db.execute(select(Notification).where(Notification.id == notif_id, Notification.user_id == user.id)).scalar_one_or_none()
    if n:
        n.is_read = True
        db.commit()
    return {"ok": True}


@router.get("/search")
def global_search(q: str = Query(..., min_length=1), user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ql = q.strip().lower()
    accs = _user_accessible_personal_accounts(db, user)
    acc_ids = [a.id for a in accs]
    matched_accs = [
        {"id": a.id, "alias": a.alias, "masked": mask_account_no(a.account_no), "currency": a.currency}
        for a in accs if ql in a.alias.lower() or ql in a.account_no
    ]
    matched_txns = []
    if acc_ids:
        pat = f"%{q.strip()}%"
        rows = db.execute(
            select(LedgerEntry, LedgerJournal)
            .join(LedgerJournal, LedgerJournal.id == LedgerEntry.journal_id)
            .where(
                LedgerEntry.account_id.in_(acc_ids),
                or_(LedgerEntry.counterparty_name.ilike(pat), LedgerEntry.memo.ilike(pat), LedgerJournal.biz_no.ilike(pat)),
            )
            .order_by(desc(LedgerEntry.posted_at))
            .limit(8)
        ).all()
        matched_txns = [
            {"id": e.id, "biz_no": j.biz_no, "counterparty": e.counterparty_name, "amount_minor": e.amount_minor, "currency": e.currency, "memo": e.memo}
            for e, j in rows
        ]
    return {"accounts": matched_accs[:6], "transactions": matched_txns}
