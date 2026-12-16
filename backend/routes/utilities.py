from __future__ import annotations

from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.config import now_utc
from backend.database import atomic_write_transaction, get_db
from backend.deps import check_account_access, get_current_user
from backend.ledger import (
    EntrySpec,
    LedgerError,
    generate_biz_no,
    get_system_gl_account,
    post_journal,
    write_audit_log,
)
from backend.models import Account, User, UtilityAutoPay, UtilityBill, gen_id

router = APIRouter(prefix="/api/v1/utilities", tags=["Utilities"])

UTILITY_CATEGORIES = {
    "WATER": "城投水务集团",
    "ELECTRIC": "国家电网（上海模拟）",
    "GAS": "城市燃气模拟公司",
    "MOBILE": "极光移动通信",
    "BROADBAND": "极光千兆光纤宽带",
    "PROPERTY": "万象物业服务中心",
    "TRANSIT": "都市交通卡充值",
}


class BillLookupReq(BaseModel):
    category: str
    customer_no: str = Field(..., min_length=4, max_length=40)
    amount_minor: Optional[int] = Field(default=None, gt=0)


class PayBillReq(BaseModel):
    account_id: str


class AutoPayReq(BaseModel):
    account_id: str
    category: str
    provider_name: str
    customer_no: str
    max_amount_minor: int = Field(200000, gt=0)
    enabled: bool = True


@router.get("/bills")
def list_utility_bills(category: Optional[str] = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    stmt = select(UtilityBill).where(UtilityBill.user_id == user.id).order_by(UtilityBill.status.desc(), desc(UtilityBill.created_at))
    if category and category != "ALL":
        stmt = stmt.where(UtilityBill.category == category)
    rows = db.execute(stmt).scalars().all()
    autopays = db.execute(select(UtilityAutoPay).where(UtilityAutoPay.user_id == user.id)).scalars().all()
    return {
        "categories": UTILITY_CATEGORIES,
        "bills": [
            {
                "id": b.id, "category": b.category, "provider_name": b.provider_name,
                "customer_no": b.customer_no, "billing_period": b.billing_period,
                "amount_minor": b.amount_minor, "currency": b.currency,
                "due_date": b.due_date.strftime("%Y-%m-%d"), "status": b.status,
                "paid_biz_no": b.paid_biz_no, "paid_at": b.paid_at.isoformat() if b.paid_at else None,
            }
            for b in rows
        ],
        "autopays": [
            {
                "id": ap.id, "account_id": ap.account_id, "category": ap.category,
                "provider_name": ap.provider_name, "customer_no": ap.customer_no,
                "max_amount_minor": ap.max_amount_minor, "enabled": ap.enabled,
            }
            for ap in autopays
        ],
    }


@router.post("/bills/lookup")
def lookup_or_create_bill(req: BillLookupReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    cat = req.category.upper()
    if cat not in UTILITY_CATEGORIES:
        raise HTTPException(status_code=400, detail={"code": "INVALID_CATEGORY", "message": "不支持的缴费类别"})
    period = now_utc().strftime("%Y-%m")
    existing = db.execute(
        select(UtilityBill).where(
            UtilityBill.user_id == user.id,
            UtilityBill.category == cat,
            UtilityBill.customer_no == req.customer_no.strip(),
            UtilityBill.billing_period == period,
        )
    ).scalar_one_or_none()
    if existing:
        return {"bill": {
            "id": existing.id, "category": existing.category, "provider_name": existing.provider_name,
            "customer_no": existing.customer_no, "billing_period": existing.billing_period,
            "amount_minor": existing.amount_minor, "status": existing.status, "paid_biz_no": existing.paid_biz_no,
        }}
    # Deterministic simulated bill amount from customer_no
    det_amt = req.amount_minor or (5000 + (sum(ord(ch) for ch in req.customer_no) % 250) * 100)
    bill = UtilityBill(
        id=gen_id("utl_"), user_id=user.id, category=cat, provider_name=UTILITY_CATEGORIES[cat],
        customer_no=req.customer_no.strip(), billing_period=period, amount_minor=det_amt,
        currency="CNY", due_date=now_utc() + timedelta(days=10), status="UNPAID", created_at=now_utc(),
    )
    db.add(bill)
    db.commit()
    return {"bill": {
        "id": bill.id, "category": bill.category, "provider_name": bill.provider_name,
        "customer_no": bill.customer_no, "billing_period": bill.billing_period,
        "amount_minor": bill.amount_minor, "status": bill.status, "paid_biz_no": None,
    }}


@router.post("/bills/{bill_id}/pay")
def pay_utility_bill(bill_id: str, req: PayBillReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Pay simulated utility bill atomically; strictly prevents double payment of PAID bills (EXT-07)."""
    bill_pre = db.execute(select(UtilityBill).where(UtilityBill.id == bill_id, UtilityBill.user_id == user.id)).scalar_one_or_none()
    if not bill_pre:
        raise HTTPException(status_code=404, detail={"code": "BILL_NOT_FOUND", "message": "账单不存在"})
    acc_pre = db.execute(select(Account).where(Account.id == req.account_id)).scalar_one_or_none()
    if not acc_pre:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "付款账户不存在"})
    check_account_access(db, user, acc_pre, require_transact=True)
    gl_util = get_system_gl_account(db, "SYS_UTILITY_CLEARING", acc_pre.currency)

    try:
        with atomic_write_transaction(db, [acc_pre.id, gl_util.id]):
            bill = db.execute(select(UtilityBill).where(UtilityBill.id == bill_id)).scalar_one()
            if bill.status == "PAID":
                raise LedgerError("BILL_ALREADY_PAID", f"该账单已于 {bill.paid_at} 结清（凭证 {bill.paid_biz_no}），禁止重复扣款", status_code=409)
            biz_no = generate_biz_no("UTL")
            journal, _ = post_journal(
                db,
                biz_no=biz_no,
                journal_type="UTILITY",
                description=f"生活缴费：{bill.provider_name} ({bill.billing_period})",
                entries=[
                    EntrySpec(
                        account_id=acc_pre.id, direction="DEBIT", amount_minor=bill.amount_minor, currency=bill.currency,
                        counterparty_account_id=gl_util.id, counterparty_name=bill.provider_name,
                        category_code="UTILITIES", memo=f"{bill.category} 户号 {bill.customer_no} ({bill.billing_period})",
                    ),
                    EntrySpec(
                        account_id=gl_util.id, direction="CREDIT", amount_minor=bill.amount_minor, currency=bill.currency,
                        counterparty_account_id=acc_pre.id, counterparty_name=user.full_name,
                        category_code="UTILITIES", memo="生活缴费清算",
                    ),
                ],
                created_by=user.id,
            )
            bill.status = "PAID"
            bill.paid_biz_no = biz_no
            bill.paid_account_id = acc_pre.id
            bill.paid_at = now_utc()
            write_audit_log(
                db, actor_user_id=user.id, actor_role=user.role, action="UTILITY_PAY",
                target_type="UTILITY_BILL", target_id=bill.id, biz_no=biz_no,
                detail={"amount_minor": bill.amount_minor, "provider": bill.provider_name},
            )
            return {
                "paid": True,
                "biz_no": biz_no,
                "journal_id": journal.id,
                "bill_id": bill.id,
                "amount_minor": bill.amount_minor,
                "provider_name": bill.provider_name,
                "paid_at": bill.paid_at.isoformat(),
                "sandbox_notice": "模拟环境 · 无真实资金效力",
            }
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


@router.post("/autopay")
def upsert_autopay(req: AutoPayReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == req.account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "扣款账户不存在"})
    check_account_access(db, user, acc, require_transact=True)
    ap = UtilityAutoPay(
        id=gen_id("uap_"), user_id=user.id, account_id=acc.id, category=req.category.upper(),
        provider_name=req.provider_name, customer_no=req.customer_no,
        max_amount_minor=req.max_amount_minor, enabled=req.enabled, created_at=now_utc(),
    )
    db.add(ap)
    db.commit()
    return {"id": ap.id, "enabled": ap.enabled}


@router.patch("/autopay/{autopay_id}")
def toggle_autopay(autopay_id: str, enabled: bool, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ap = db.execute(select(UtilityAutoPay).where(UtilityAutoPay.id == autopay_id, UtilityAutoPay.user_id == user.id)).scalar_one_or_none()
    if not ap:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "自动缴费协议不存在"})
    ap.enabled = enabled
    db.commit()
    return {"id": ap.id, "enabled": ap.enabled}
