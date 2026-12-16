from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.config import now_utc, settings
from backend.database import atomic_write_transaction, get_db
from backend.deps import check_account_access, get_current_user
from backend.ledger import (
    EntrySpec,
    LedgerError,
    check_idempotency,
    compute_fx_conversion,
    format_minor,
    generate_biz_no,
    get_system_gl_account,
    post_journal,
    reverse_journal,
    save_idempotency,
    write_audit_log,
)
from backend.models import (
    Account,
    FxQuote,
    FxRate,
    LedgerJournal,
    MockInboxMessage,
    Notification,
    Payee,
    ScheduledExecution,
    ScheduledTransfer,
    TransferOrder,
    User,
    gen_id,
)
from backend.pdf_service import generate_transfer_receipt_pdf
from backend.security import canonical_payload_hash, mask_account_no

router = APIRouter(prefix="/api/v1", tags=["Transfers & Receipts"])


class PayeeReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    bank_name: str = "极光银行 Aurora Bank"
    account_no: str = Field(..., min_length=6, max_length=32)
    currency: str = "CNY"
    is_internal: bool = True
    is_favorite: bool = False


class TransferQuoteReq(BaseModel):
    from_account_id: str
    to_account_id: Optional[str] = None
    to_account_no: Optional[str] = None
    to_name: Optional[str] = None
    to_bank_name: str = "极光银行 Aurora Bank"
    transfer_type: str = "INTERNAL"  # SELF, INTERNAL, INTERBANK, FX
    amount_minor: int = Field(..., gt=0)
    target_currency: Optional[str] = None
    fee_minor_override: Optional[int] = Field(default=None, ge=0)
    memo: str = ""


class TransferVerifyReq(BaseModel):
    from_account_id: str
    to_account_no: str
    amount_minor: int = Field(..., gt=0)
    target_currency: str = "CNY"


class TransferSubmitReq(BaseModel):
    from_account_id: str
    to_account_id: Optional[str] = None
    to_account_no: Optional[str] = None
    to_name: Optional[str] = None
    to_bank_name: str = "极光银行 Aurora Bank"
    transfer_type: str = "INTERNAL"  # SELF, INTERNAL, INTERBANK, FX
    amount_minor: int = Field(..., gt=0)
    fee_minor: Optional[int] = Field(default=None, ge=0)
    fx_quote_id: Optional[str] = None
    memo: str = ""
    biz_no: Optional[str] = None
    interbank_sim_mode: str = "NORMAL"  # NORMAL, DELAY, RETURN, FAIL
    verify_code: Optional[str] = None
    # Dev/Test simulation flags (disabled in public preview)
    simulate_mid_write_failure: bool = False
    simulate_response_timeout: bool = False


class ScheduledCreateReq(BaseModel):
    from_account_id: str
    to_account_id: Optional[str] = None
    to_external_account: Optional[str] = None
    to_external_name: str = ""
    amount_minor: int = Field(..., gt=0)
    frequency: str = "ONCE"  # ONCE, WEEKLY, MONTHLY
    next_run_at: str  # ISO timestamp
    total_periods: int = Field(1, ge=1, le=60)
    memo: str = ""


class ReversalReq(BaseModel):
    reason: str = Field(..., min_length=2, max_length=200)


class BatchTransferItemReq(BaseModel):
    to_account_no: str
    to_name: str
    amount_minor: int = Field(..., gt=0)
    memo: str = ""


class BatchTransferReq(BaseModel):
    from_account_id: str
    items: list[BatchTransferItemReq] = Field(..., min_length=1, max_length=50)


def _lookup_fx_rate(db: Session, base_ccy: str, quote_ccy: str) -> str:
    if base_ccy == quote_ccy:
        return "1.000000"
    r = db.execute(
        select(FxRate).where(FxRate.base_currency == base_ccy, FxRate.quote_currency == quote_ccy)
    ).scalar_one_or_none()
    if r:
        return r.rate_str
    inv = db.execute(
        select(FxRate).where(FxRate.base_currency == quote_ccy, FxRate.quote_currency == base_ccy)
    ).scalar_one_or_none()
    if inv and Decimal(inv.rate_str) > 0:
        return f"{(Decimal(1) / Decimal(inv.rate_str)):.6f}"
    raise HTTPException(status_code=400, detail={"code": "FX_PAIR_UNSUPPORTED", "message": f"暂不支持 {base_ccy}/{quote_ccy} 汇率牌价"})


def _resolve_target_account(db: Session, to_account_id: Optional[str], to_account_no: Optional[str]) -> Optional[Account]:
    if to_account_id:
        return db.execute(select(Account).where(Account.id == to_account_id)).scalar_one_or_none()
    if to_account_no:
        return db.execute(select(Account).where(Account.account_no == to_account_no.strip())).scalar_one_or_none()
    return None


def _default_fee(transfer_type: str, amount_minor: int) -> int:
    if transfer_type == "INTERBANK":
        return 100  # 1.00 CNY default interbank fee
    return 0


def _build_receipt(db: Session, order: TransferOrder) -> dict:
    from_acc = db.execute(select(Account).where(Account.id == order.from_account_id)).scalar_one_or_none()
    to_acc = db.execute(select(Account).where(Account.id == order.to_account_id)).scalar_one_or_none() if order.to_account_id else None
    to_no = to_acc.account_no if to_acc else (order.to_external_account or "")
    to_name = order.to_external_name or (to_acc.alias if to_acc else "收款账户")
    return {
        "id": order.id,
        "biz_no": order.biz_no,
        "transfer_type": order.transfer_type,
        "status": order.status,
        "failure_reason": order.failure_reason,
        "from_account_id": order.from_account_id,
        "from_account_alias": from_acc.alias if from_acc else "",
        "from_account_masked": mask_account_no(from_acc.account_no if from_acc else ""),
        "to_account_id": order.to_account_id,
        "to_name": to_name,
        "to_account_masked": mask_account_no(to_no),
        "to_bank_name": order.to_bank_name,
        "source_currency": order.source_currency,
        "target_currency": order.target_currency,
        "source_amount_minor": order.source_amount_minor,
        "fee_minor": order.fee_minor,
        "total_debit_minor": order.source_amount_minor + order.fee_minor,
        "target_amount_minor": order.target_amount_minor,
        "fx_rate_str": order.fx_rate_str,
        "rounding_diff_str": order.rounding_diff_str,
        "eta_text": order.eta_text,
        "memo": order.memo,
        "journal_id": order.journal_id,
        "reversal_journal_id": order.reversal_journal_id,
        "executed_at": order.executed_at.isoformat() if order.executed_at else None,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "sandbox_notice": "模拟环境 · 无真实资金效力",
    }


# ----------------------------------------------------------------------------
# Payees CRUD
# ----------------------------------------------------------------------------

@router.get("/payees")
def list_payees(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Payee)
        .where(Payee.owner_user_id == user.id, Payee.enterprise_id.is_(None))
        .order_by(desc(Payee.is_favorite), desc(Payee.created_at))
    ).scalars().all()
    return {
        "items": [
            {
                "id": p.id, "name": p.name, "bank_name": p.bank_name,
                "account_no": p.account_no, "account_no_masked": mask_account_no(p.account_no),
                "currency": p.currency, "is_internal": p.is_internal, "is_favorite": p.is_favorite,
            }
            for p in rows
        ]
    }


@router.post("/payees")
def create_payee(req: PayeeReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = Payee(
        id=gen_id("pay_"),
        owner_user_id=user.id,
        name=req.name.strip(),
        bank_name=req.bank_name.strip(),
        account_no=req.account_no.strip(),
        currency=req.currency,
        is_internal=req.is_internal,
        is_favorite=req.is_favorite,
        created_at=now_utc(),
    )
    db.add(p)
    db.commit()
    return {"payee": {"id": p.id, "name": p.name, "account_no": p.account_no, "bank_name": p.bank_name, "is_favorite": p.is_favorite}}


@router.patch("/payees/{payee_id}")
def update_payee(payee_id: str, req: PayeeReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.execute(select(Payee).where(Payee.id == payee_id, Payee.owner_user_id == user.id)).scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail={"code": "PAYEE_NOT_FOUND", "message": "收款人不存在"})
    p.name = req.name.strip()
    p.bank_name = req.bank_name.strip()
    p.account_no = req.account_no.strip()
    p.currency = req.currency
    p.is_internal = req.is_internal
    p.is_favorite = req.is_favorite
    db.commit()
    return {"updated": True}


@router.delete("/payees/{payee_id}")
def delete_payee(payee_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    p = db.execute(select(Payee).where(Payee.id == payee_id, Payee.owner_user_id == user.id)).scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail={"code": "PAYEE_NOT_FOUND", "message": "收款人不存在"})
    db.delete(p)
    db.commit()
    return {"deleted": True}


# ----------------------------------------------------------------------------
# Transfer Quote, Verification & Execution
# ----------------------------------------------------------------------------

@router.post("/transfers/quote")
def get_transfer_quote(req: TransferQuoteReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from_acc = db.execute(select(Account).where(Account.id == req.from_account_id)).scalar_one_or_none()
    if not from_acc:
        raise HTTPException(status_code=404, detail={"code": "FROM_ACCOUNT_NOT_FOUND", "message": "付款账户不存在"})
    check_account_access(db, user, from_acc, require_transact=True)

    to_acc = _resolve_target_account(db, req.to_account_id, req.to_account_no)
    target_ccy = req.target_currency or (to_acc.currency if to_acc else from_acc.currency)
    fee_minor = req.fee_minor_override if req.fee_minor_override is not None else _default_fee(req.transfer_type, req.amount_minor)

    rate_str = _lookup_fx_rate(db, from_acc.currency, target_ccy)
    target_minor, rounding_diff = compute_fx_conversion(req.amount_minor, rate_str)

    fx_quote_id = None
    expires_at = now_utc() + timedelta(minutes=5)
    if from_acc.currency != target_ccy:
        q = FxQuote(
            id=gen_id("fxq_"),
            user_id=user.id,
            base_currency=from_acc.currency,
            quote_currency=target_ccy,
            source_amount_minor=req.amount_minor,
            target_amount_minor=target_minor,
            fee_minor=fee_minor,
            rate_str=rate_str,
            rounding_diff_str=rounding_diff,
            expires_at=expires_at,
            created_at=now_utc(),
        )
        db.add(q)
        db.commit()
        fx_quote_id = q.id

    eta = "实时到账（模拟）" if req.transfer_type != "INTERBANK" else "预计 5 分钟内（模拟跨行清算）"
    return {
        "fx_quote_id": fx_quote_id,
        "from_account_masked": mask_account_no(from_acc.account_no),
        "from_account_alias": from_acc.alias,
        "from_available_minor": from_acc.available_balance_minor,
        "to_account_masked": mask_account_no(to_acc.account_no if to_acc else (req.to_account_no or "")),
        "to_name": req.to_name or (to_acc.alias if to_acc else "外部收款人"),
        "source_currency": from_acc.currency,
        "target_currency": target_ccy,
        "source_amount_minor": req.amount_minor,
        "fee_minor": fee_minor,
        "total_debit_minor": req.amount_minor + fee_minor,
        "target_amount_minor": target_minor,
        "fx_rate_str": rate_str,
        "rounding_diff_str": rounding_diff,
        "eta_text": eta,
        "effective_time": now_utc().isoformat(),
        "expires_at": expires_at.isoformat(),
        "sufficient_funds": from_acc.available_balance_minor >= (req.amount_minor + fee_minor),
    }


@router.post("/transfers/send-verify")
def send_transfer_verify_code(req: TransferVerifyReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Bind OTP verification code strictly to transaction content hash (payer, payee, amount, currency)."""
    phash = canonical_payload_hash({
        "from_account_id": req.from_account_id,
        "to_account_no": req.to_account_no.strip(),
        "amount_minor": req.amount_minor,
        "target_currency": req.target_currency,
    })
    code = f"{random.SystemRandom().randint(100000, 999999)}"
    msg = MockInboxMessage(
        id=gen_id("msg_"),
        user_id=user.id,
        recipient=user.phone or user.email,
        channel="SMS",
        purpose="TRANSFER_VERIFY",
        code=code,
        subject="【极光银行】转账付款动态验证码",
        body=f"您正在向尾号 {req.to_account_no[-4:]} 转账 {format_minor(req.amount_minor)} {req.target_currency}，验证码：{code}（5分钟内有效，变更要素需重新获取）。",
        payload_hash=phash,
        expires_at=now_utc() + timedelta(minutes=5),
        created_at=now_utc(),
    )
    db.add(msg)
    db.commit()
    return {
        "sent": True,
        "expires_in_seconds": 300,
        "dev_code_hint": code if settings.enable_mock_inbox else None,
    }


def execute_transfer_core(
    db: Session,
    *,
    user: User,
    req: TransferSubmitReq,
    idempotency_key: Optional[str] = None,
    enterprise_id: Optional[str] = None,
) -> tuple[int, dict]:
    """Core atomic double-entry transfer executor shared by personal, scheduled, batch, and corporate transfers."""
    # Canonical request fingerprint for idempotency conflict detection (T02)
    req_fingerprint = canonical_payload_hash({
        "from_account_id": req.from_account_id,
        "to_account_id": req.to_account_id,
        "to_account_no": (req.to_account_no or "").strip(),
        "transfer_type": req.transfer_type,
        "amount_minor": req.amount_minor,
        "fee_minor": req.fee_minor,
        "fx_quote_id": req.fx_quote_id,
        "memo": req.memo,
        "interbank_sim_mode": req.interbank_sim_mode,
    })

    # Fast-path read before locking
    from_acc_pre = db.execute(select(Account).where(Account.id == req.from_account_id)).scalar_one_or_none()
    if not from_acc_pre:
        raise HTTPException(status_code=404, detail={"code": "FROM_ACCOUNT_NOT_FOUND", "message": "付款账户不存在"})
    check_account_access(db, user, from_acc_pre, require_transact=True)

    to_acc_pre = _resolve_target_account(db, req.to_account_id, req.to_account_no)
    if req.transfer_type in ("SELF", "INTERNAL", "FX") and to_acc_pre is None:
        raise HTTPException(status_code=404, detail={"code": "TO_ACCOUNT_NOT_FOUND", "message": "行内收款账户不存在"})
    if to_acc_pre and to_acc_pre.id == from_acc_pre.id:
        raise HTTPException(status_code=400, detail={"code": "SAME_ACCOUNT", "message": "付款账户与收款账户不能相同"})

    # Verify OTP if provided (validate binding to transaction payload!)
    if req.verify_code:
        target_no_for_hash = (to_acc_pre.account_no if to_acc_pre else (req.to_account_no or "")).strip()
        target_ccy_for_hash = to_acc_pre.currency if to_acc_pre else from_acc_pre.currency
        expected_phash = canonical_payload_hash({
            "from_account_id": req.from_account_id,
            "to_account_no": target_no_for_hash,
            "amount_minor": req.amount_minor,
            "target_currency": target_ccy_for_hash,
        })
        vmsg = db.execute(
            select(MockInboxMessage)
            .where(
                MockInboxMessage.user_id == user.id,
                MockInboxMessage.purpose == "TRANSFER_VERIFY",
                MockInboxMessage.code == req.verify_code,
                MockInboxMessage.consumed_at.is_(None),
            )
            .order_by(desc(MockInboxMessage.created_at))
        ).scalars().first()
        if not vmsg:
            raise HTTPException(status_code=400, detail={"code": "INVALID_VERIFY_CODE", "message": "交易验证码无效或已过期"})
        if vmsg.payload_hash and vmsg.payload_hash != expected_phash:
            raise HTTPException(status_code=400, detail={"code": "VERIFY_PAYLOAD_CHANGED", "message": "付款要素已变更，请重新获取并核对验证码"})
        vmsg.consumed_at = now_utc()

    target_ccy = to_acc_pre.currency if to_acc_pre else from_acc_pre.currency
    fee_minor = req.fee_minor if req.fee_minor is not None else _default_fee(req.transfer_type, req.amount_minor)

    # Determine lock list in deterministic order
    gl_fee = get_system_gl_account(db, "SYS_FEE_INCOME", from_acc_pre.currency)
    lock_ids = [from_acc_pre.id, gl_fee.id]
    if to_acc_pre:
        lock_ids.append(to_acc_pre.id)
    if req.transfer_type == "INTERBANK":
        gl_ib = get_system_gl_account(db, "SYS_INTERBANK_CLEARING", from_acc_pre.currency)
        lock_ids.append(gl_ib.id)
    else:
        gl_ib = None
    if from_acc_pre.currency != target_ccy:
        gl_fx_src = get_system_gl_account(db, "SYS_FX_CLEARING", from_acc_pre.currency)
        gl_fx_dst = get_system_gl_account(db, "SYS_FX_CLEARING", target_ccy)
        lock_ids.extend([gl_fx_src.id, gl_fx_dst.id])
    else:
        gl_fx_src = gl_fx_dst = None

    try:
        with atomic_write_transaction(db, lock_ids):
            # 1. Idempotency check INSIDE atomic lock! (guarantees T02 under 10 concurrent threads)
            is_replay, stored = check_idempotency(
                db,
                initiator_id=user.id,
                operation="TRANSFER_SUBMIT",
                idempotency_key=idempotency_key,
                request_hash=req_fingerprint,
            )
            if is_replay and stored is not None:
                return 200, stored

            from_acc = db.execute(select(Account).where(Account.id == from_acc_pre.id)).scalar_one()
            to_acc = db.execute(select(Account).where(Account.id == to_acc_pre.id)).scalar_one() if to_acc_pre else None

            # Re-validate daily limit on server
            if from_acc.daily_transfer_limit_minor > 0 and req.amount_minor > from_acc.daily_transfer_limit_minor:
                raise LedgerError("LIMIT_EXCEEDED", f"超出账户单笔/单日转账限额 {format_minor(from_acc.daily_transfer_limit_minor)} {from_acc.currency}")

            biz_no = req.biz_no or generate_biz_no("TRF")

            # FX calculation (locked quote or current rate snapshot)
            rounding_diff = "0"
            if from_acc.currency != target_ccy:
                if req.fx_quote_id:
                    quote = db.execute(select(FxQuote).where(FxQuote.id == req.fx_quote_id, FxQuote.user_id == user.id)).scalar_one_or_none()
                    if not quote:
                        raise LedgerError("QUOTE_NOT_FOUND", "外汇报价不存在")
                    rate_str = quote.rate_str
                    target_amount_minor = quote.target_amount_minor
                    rounding_diff = quote.rounding_diff_str
                    quote.used_at = now_utc()
                else:
                    rate_str = _lookup_fx_rate(db, from_acc.currency, target_ccy)
                    target_amount_minor, rounding_diff = compute_fx_conversion(req.amount_minor, rate_str)
            else:
                rate_str = "1.000000"
                target_amount_minor = req.amount_minor

            # Interbank simulated immediate failure
            if req.transfer_type == "INTERBANK" and req.interbank_sim_mode == "FAIL":
                order = TransferOrder(
                    id=gen_id("trf_"), biz_no=biz_no, initiator_user_id=user.id, enterprise_id=enterprise_id,
                    transfer_type=req.transfer_type, from_account_id=from_acc.id, to_account_id=None,
                    to_external_account=req.to_account_no, to_external_name=req.to_name or "外部收款人",
                    to_bank_name=req.to_bank_name, source_currency=from_acc.currency, target_currency=target_ccy,
                    source_amount_minor=req.amount_minor, fee_minor=fee_minor, target_amount_minor=target_amount_minor,
                    fx_rate_str=rate_str, status="FAILED", failure_reason="模拟跨行清算拒绝：收款行户名与账号不符（未扣款）",
                    interbank_sim_mode="FAIL", memo=req.memo, created_at=now_utc(),
                )
                db.add(order)
                db.flush()
                resp = {"order": _build_receipt(db, order), "replayed": False}
                save_idempotency(
                    db, initiator_id=user.id, operation="TRANSFER_SUBMIT", idempotency_key=idempotency_key,
                    request_hash=req_fingerprint, response_code=200, response_data=resp, biz_no=biz_no,
                )
                return 200, resp

            # Build Double-Entry Ledger Legs!
            is_self = (
                req.transfer_type == "SELF"
                or (to_acc is not None and to_acc.owner_user_id == from_acc.owner_user_id and from_acc.owner_user_id is not None)
            )
            is_cc_repay = (to_acc is not None and to_acc.account_type == "CREDIT_CARD")
            total_debit = req.amount_minor + fee_minor
            legs: list[EntrySpec] = []

            to_display = req.to_name or (to_acc.alias if to_acc else (req.to_external_name if hasattr(req, "to_external_name") else "外部收款人"))
            cat_code = "CC_REPAY" if is_cc_repay else "TRANSFER"

            if from_acc.currency == target_ccy:
                # Same-currency transfer
                legs.append(EntrySpec(
                    account_id=from_acc.id, direction="DEBIT", amount_minor=total_debit, currency=from_acc.currency,
                    counterparty_account_id=to_acc.id if to_acc else (gl_ib.id if gl_ib else None),
                    counterparty_name=to_display, category_code=cat_code,
                    is_internal_transfer=is_self or is_cc_repay, is_cc_repayment=is_cc_repay,
                    memo=req.memo or f"转账至 {to_display}",
                ))
                if to_acc:
                    legs.append(EntrySpec(
                        account_id=to_acc.id, direction="CREDIT", amount_minor=target_amount_minor, currency=target_ccy,
                        counterparty_account_id=from_acc.id, counterparty_name=from_acc.alias,
                        category_code=cat_code, is_internal_transfer=is_self or is_cc_repay,
                        is_cc_repayment=is_cc_repay, memo=req.memo or f"来自 {from_acc.alias} 转账",
                    ))
                else:
                    assert gl_ib is not None
                    legs.append(EntrySpec(
                        account_id=gl_ib.id, direction="CREDIT", amount_minor=target_amount_minor, currency=target_ccy,
                        counterparty_account_id=from_acc.id, counterparty_name=to_display,
                        category_code="TRANSFER", memo=f"模拟跨行清算 {req.to_bank_name} {req.to_account_no}",
                    ))
                if fee_minor > 0:
                    legs.append(EntrySpec(
                        account_id=gl_fee.id, direction="CREDIT", amount_minor=fee_minor, currency=from_acc.currency,
                        counterparty_account_id=from_acc.id, counterparty_name=from_acc.alias,
                        category_code="OTHER", memo=f"转账手续费 ({biz_no})",
                    ))
            else:
                # Cross-currency FX transfer: each currency balances independently!
                assert gl_fx_src is not None and gl_fx_dst is not None and to_acc is not None
                # Source currency leg: DEBIT customer (principal+fee), CREDIT FX_CLEARING(src) principal, CREDIT FEE_INCOME fee
                legs.append(EntrySpec(
                    account_id=from_acc.id, direction="DEBIT", amount_minor=total_debit, currency=from_acc.currency,
                    counterparty_account_id=to_acc.id, counterparty_name=f"{to_acc.alias} (FX@{rate_str})",
                    category_code="TRANSFER", is_internal_transfer=is_self,
                    memo=req.memo or f"结售汇 {from_acc.currency}->{target_ccy} @{rate_str}",
                ))
                legs.append(EntrySpec(
                    account_id=gl_fx_src.id, direction="CREDIT", amount_minor=req.amount_minor, currency=from_acc.currency,
                    counterparty_account_id=from_acc.id, counterparty_name=from_acc.alias,
                    category_code="TRANSFER", is_internal_transfer=True, memo=f"外汇清算转入 ({biz_no})",
                ))
                if fee_minor > 0:
                    legs.append(EntrySpec(
                        account_id=gl_fee.id, direction="CREDIT", amount_minor=fee_minor, currency=from_acc.currency,
                        counterparty_account_id=from_acc.id, counterparty_name=from_acc.alias,
                        category_code="OTHER", memo=f"外汇手续费 ({biz_no})",
                    ))
                # Target currency leg: DEBIT FX_CLEARING(dst) target_amt, CREDIT customer target_amt
                legs.append(EntrySpec(
                    account_id=gl_fx_dst.id, direction="DEBIT", amount_minor=target_amount_minor, currency=target_ccy,
                    counterparty_account_id=to_acc.id, counterparty_name=to_acc.alias,
                    category_code="TRANSFER", is_internal_transfer=True, memo=f"外汇清算转出 ({biz_no})",
                ))
                legs.append(EntrySpec(
                    account_id=to_acc.id, direction="CREDIT", amount_minor=target_amount_minor, currency=target_ccy,
                    counterparty_account_id=from_acc.id, counterparty_name=f"{from_acc.alias} (FX@{rate_str})",
                    category_code="TRANSFER", is_internal_transfer=is_self,
                    memo=req.memo or f"汇兑入账 @{rate_str}",
                ))

            # Optional fault injection mid-write for T05 rollback proof!
            fault_fn = None
            if req.simulate_mid_write_failure and not settings.is_public_preview:
                def _boom(idx: int):
                    if idx == 1:
                        raise RuntimeError("SIMULATED_MID_LEDGER_WRITE_FAILURE")
                fault_fn = _boom

            jtype = "FX_EXCHANGE" if from_acc.currency != target_ccy else ("CC_REPAY" if is_cc_repay else "TRANSFER")
            journal, _entries = post_journal(
                db,
                biz_no=biz_no,
                journal_type=jtype,
                description=f"{req.transfer_type} 转账 {format_minor(req.amount_minor)} {from_acc.currency}",
                entries=legs,
                created_by=user.id,
                enterprise_id=enterprise_id,
                meta={"fx_rate_str": rate_str, "fee_minor": fee_minor, "transfer_type": req.transfer_type},
                fault_hook=fault_fn,
            )

            order_status = "SUCCESS"
            rev_journal_id = None
            fail_reason = None
            eta_text = "实时到账"

            # Simulated interbank delay or bounce-return
            if req.transfer_type == "INTERBANK":
                if req.interbank_sim_mode == "DELAY":
                    order_status = "DELAYED"
                    eta_text = "模拟跨行延迟清算中（已入账清算户）"
                elif req.interbank_sim_mode == "RETURN":
                    rev_j, _ = reverse_journal(
                        db, original_journal_id=journal.id, actor_user_id="system",
                        reason="模拟跨行他行退票自动退回本金及手续费",
                    )
                    order_status = "RETURNED"
                    rev_journal_id = rev_j.id
                    fail_reason = "模拟跨行退票：收款行退回，资金及手续费已原路退回"

            order = TransferOrder(
                id=gen_id("trf_"),
                biz_no=biz_no,
                initiator_user_id=user.id,
                enterprise_id=enterprise_id,
                transfer_type=req.transfer_type,
                from_account_id=from_acc.id,
                to_account_id=to_acc.id if to_acc else None,
                to_external_account=None if to_acc else req.to_account_no,
                to_external_name=to_display,
                to_bank_name=req.to_bank_name,
                source_currency=from_acc.currency,
                target_currency=target_ccy,
                source_amount_minor=req.amount_minor,
                fee_minor=fee_minor,
                target_amount_minor=target_amount_minor,
                fx_rate_str=rate_str,
                fx_quote_id=req.fx_quote_id,
                rounding_diff_str=rounding_diff,
                eta_text=eta_text,
                status=order_status,
                failure_reason=fail_reason,
                interbank_sim_mode=req.interbank_sim_mode,
                memo=req.memo,
                journal_id=journal.id,
                reversal_journal_id=rev_journal_id,
                rate_snapshot_json=json.dumps({
                    "fx_rate_str": rate_str, "fee_minor": fee_minor,
                    "source_currency": from_acc.currency, "target_currency": target_ccy,
                    "captured_at": now_utc().isoformat(),
                }),
                executed_at=now_utc(),
                created_at=now_utc(),
            )
            db.add(order)
            db.flush()

            # Non-critical notification (never fails transaction)
            try:
                db.add(Notification(
                    id=gen_id("ntf_"), user_id=user.id,
                    title=f"转账{order_status}通知",
                    content=f"您向 {to_display} 发起的 {format_minor(req.amount_minor)} {from_acc.currency} 转账状态：{order_status}（编号 {biz_no}）。",
                    category="TRANSACTION", ref_biz_no=biz_no, created_at=now_utc(),
                ))
            except Exception:
                pass

            write_audit_log(
                db, actor_user_id=user.id, actor_role=user.role, action="TRANSFER_POSTED",
                target_type="TRANSFER", target_id=order.id, biz_no=biz_no,
                detail={"amount_minor": req.amount_minor, "fee_minor": fee_minor, "status": order_status},
            )

            receipt = _build_receipt(db, order)
            resp = {
                "order": receipt,
                "from_account_balance_minor": from_acc.ledger_balance_minor,
                "from_account_available_minor": from_acc.available_balance_minor,
                "replayed": False,
            }
            save_idempotency(
                db, initiator_id=user.id, operation="TRANSFER_SUBMIT", idempotency_key=idempotency_key,
                request_hash=req_fingerprint, response_code=200, response_data=resp, biz_no=biz_no,
            )

        # After transaction committed: optional timeout simulation for T05 response-lost recovery test!
        if req.simulate_response_timeout and not settings.is_public_preview:
            raise HTTPException(
                status_code=504,
                detail={
                    "code": "RESPONSE_TIMEOUT_CONFIRMING",
                    "message": "结果确认中：请求响应超时，请按原业务编号查询最终账务结果，切勿重复提交",
                    "biz_no": biz_no,
                },
            )

        return 200, resp

    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})
    except IntegrityError:
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_CONFLICT", "message": "业务编号或幂等键冲突"})


@router.post("/transfers")
def submit_transfer(
    req: TransferSubmitReq,
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _code, data = execute_transfer_core(db, user=user, req=req, idempotency_key=idempotency_key)
    return data


@router.post("/transfers/batch")
def submit_personal_batch_transfer(
    req: BatchTransferReq,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    results = []
    for idx, item in enumerate(req.items, 1):
        try:
            _c, res = execute_transfer_core(
                db,
                user=user,
                req=TransferSubmitReq(
                    from_account_id=req.from_account_id,
                    to_account_no=item.to_account_no,
                    to_name=item.to_name,
                    transfer_type="INTERNAL" if _resolve_target_account(db, None, item.to_account_no) else "INTERBANK",
                    amount_minor=item.amount_minor,
                    memo=item.memo or f"批量转账第{idx}笔",
                ),
            )
            results.append({"row": idx, "status": "SUCCESS", "biz_no": res["order"]["biz_no"]})
        except HTTPException as he:
            results.append({"row": idx, "status": "FAILED", "error": he.detail})
    return {
        "total": len(results),
        "succeeded": sum(1 for r in results if r["status"] == "SUCCESS"),
        "failed": sum(1 for r in results if r["status"] != "SUCCESS"),
        "results": results,
    }


@router.get("/transfers")
def list_my_transfers(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(TransferOrder).where(TransferOrder.initiator_user_id == user.id).order_by(desc(TransferOrder.created_at)).limit(50)
    ).scalars().all()
    return {"items": [_build_receipt(db, o) for o in rows]}


@router.get("/transfers/by-biz/{biz_no}")
def get_transfer_by_biz_no(biz_no: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    order = db.execute(select(TransferOrder).where(TransferOrder.biz_no == biz_no)).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail={"code": "TRANSFER_NOT_FOUND", "message": "未查到该业务编号对应的交易记录"})
    if user.role not in ("ADMIN", "AUDITOR") and order.initiator_user_id != user.id:
        # Also allow recipient account owner to inspect
        to_acc = db.execute(select(Account).where(Account.id == order.to_account_id)).scalar_one_or_none() if order.to_account_id else None
        if not to_acc or to_acc.owner_user_id != user.id:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "无权查看他人交易回单"})
    return {"order": _build_receipt(db, order)}


@router.get("/receipts/{biz_no}/pdf")
def download_receipt_pdf(
    biz_no: str,
    locale: str = "zh-CN",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    order = db.execute(select(TransferOrder).where(TransferOrder.biz_no == biz_no)).scalar_one_or_none()
    if not order:
        raise HTTPException(status_code=404, detail={"code": "RECEIPT_NOT_FOUND", "message": "未找到该交易回单"})
    if order.status not in ("SUCCESS", "REVERSED", "RETURNED", "DELAYED") or not order.journal_id:
        raise HTTPException(status_code=400, detail={"code": "RECEIPT_UNAVAILABLE", "message": "仅账务提交成功的交易可生成电子回单"})
    if user.role not in ("ADMIN", "AUDITOR") and order.initiator_user_id != user.id:
        to_acc = db.execute(select(Account).where(Account.id == order.to_account_id)).scalar_one_or_none() if order.to_account_id else None
        if not to_acc or to_acc.owner_user_id != user.id:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "无权下载他人回单"})

    receipt = _build_receipt(db, order)
    pdf_bytes = generate_transfer_receipt_pdf(receipt, locale=locale)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="aurora_receipt_{biz_no}.pdf"'},
    )


@router.post("/transfers/{biz_no}/reverse")
def reverse_transfer_order(
    biz_no: str,
    req: ReversalReq,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Full reversal of a posted transfer (restores payer, payee, and fee GL atomically; prevents double refund)."""
    if user.role not in ("ADMIN",):
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "仅运营管理员可执行交易全额冲正"})
    order = db.execute(select(TransferOrder).where(TransferOrder.biz_no == biz_no)).scalar_one_or_none()
    if not order or not order.journal_id:
        raise HTTPException(status_code=404, detail={"code": "TRANSFER_NOT_FOUND", "message": "未找到可冲正的已过账交易"})
    if order.status == "REVERSED" or order.reversal_journal_id is not None:
        raise HTTPException(status_code=409, detail={"code": "ALREADY_REVERSED", "message": "该笔交易已冲正，禁止重复退款"})

    # Gather accounts involved in original journal for ordered lock
    from backend.models import LedgerEntry
    lock_ids = [
        r[0]
        for r in db.execute(select(LedgerEntry.account_id).where(LedgerEntry.journal_id == order.journal_id)).all()
    ]
    try:
        with atomic_write_transaction(db, lock_ids):
            ord_lock = db.execute(select(TransferOrder).where(TransferOrder.id == order.id)).scalar_one()
            if ord_lock.reversal_journal_id is not None:
                raise LedgerError("ALREADY_REVERSED", "该笔交易已冲正，禁止重复退款", status_code=409)
            rev_j, _ = reverse_journal(
                db,
                original_journal_id=ord_lock.journal_id,
                actor_user_id=user.id,
                reason=req.reason.strip(),
            )
            ord_lock.status = "REVERSED"
            ord_lock.reversal_journal_id = rev_j.id
            write_audit_log(
                db, actor_user_id=user.id, actor_role=user.role, action="TRANSFER_REVERSAL",
                target_type="TRANSFER", target_id=ord_lock.id, biz_no=ord_lock.biz_no,
                reason=req.reason.strip(), detail={"reversal_journal_id": rev_j.id},
            )
            return {
                "reversed": True,
                "biz_no": ord_lock.biz_no,
                "original_journal_id": ord_lock.journal_id,
                "reversal_journal_id": rev_j.id,
                "reversal_biz_no": rev_j.biz_no,
            }
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


# ----------------------------------------------------------------------------
# Scheduled & Recurring Transfers (T10: Deduplicated by (schedule_id, period_index))
# ----------------------------------------------------------------------------

@router.get("/scheduled-transfers")
def list_scheduled_transfers(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(ScheduledTransfer).where(ScheduledTransfer.owner_user_id == user.id).order_by(desc(ScheduledTransfer.created_at))
    ).scalars().all()
    return {
        "items": [
            {
                "id": s.id, "from_account_id": s.from_account_id, "to_account_id": s.to_account_id,
                "to_external_account": s.to_external_account, "to_external_name": s.to_external_name,
                "amount_minor": s.amount_minor, "currency": s.currency, "frequency": s.frequency,
                "next_run_at": s.next_run_at.isoformat(), "total_periods": s.total_periods,
                "executed_periods": s.executed_periods, "status": s.status, "memo": s.memo,
            }
            for s in rows
        ]
    }


@router.post("/scheduled-transfers")
def create_scheduled_transfer(req: ScheduledCreateReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    from_acc = db.execute(select(Account).where(Account.id == req.from_account_id)).scalar_one_or_none()
    if not from_acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "付款账户不存在"})
    check_account_access(db, user, from_acc, require_transact=True)
    run_dt = datetime.fromisoformat(req.next_run_at)
    if run_dt.tzinfo is None:
        run_dt = run_dt.replace(tzinfo=timezone.utc)
    sch = ScheduledTransfer(
        id=gen_id("sch_"),
        owner_user_id=user.id,
        from_account_id=from_acc.id,
        to_account_id=req.to_account_id,
        to_external_account=req.to_external_account,
        to_external_name=req.to_external_name,
        amount_minor=req.amount_minor,
        currency=from_acc.currency,
        frequency=req.frequency,
        next_run_at=run_dt,
        total_periods=req.total_periods,
        executed_periods=0,
        status="ACTIVE",
        memo=req.memo,
        created_at=now_utc(),
    )
    db.add(sch)
    db.commit()
    return {"scheduled_transfer": {"id": sch.id, "status": sch.status, "next_run_at": sch.next_run_at.isoformat()}}


@router.post("/scheduled-transfers/{schedule_id}/cancel")
def cancel_scheduled_transfer(schedule_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    sch = db.execute(select(ScheduledTransfer).where(ScheduledTransfer.id == schedule_id, ScheduledTransfer.owner_user_id == user.id)).scalar_one_or_none()
    if not sch:
        raise HTTPException(status_code=404, detail={"code": "SCHEDULE_NOT_FOUND", "message": "预约计划不存在"})
    if sch.status != "ACTIVE":
        raise HTTPException(status_code=400, detail={"code": "CANNOT_CANCEL", "message": f"当前状态 {sch.status} 不可取消"})
    sch.status = "CANCELLED"
    db.commit()
    return {"cancelled": True, "id": sch.id}


def run_due_scheduled_transfers(db: Session, schedule_id_filter: Optional[str] = None) -> dict:
    """
    Idempotent scheduler runner (T10):
    Deduplicates strictly by (schedule_id, period_index) unique constraint + deterministic Idempotency-Key.
    Repeated triggers or process restarts NEVER double-debit the same period!
    """
    now = now_utc()
    stmt = select(ScheduledTransfer).where(ScheduledTransfer.status == "ACTIVE")
    if schedule_id_filter:
        stmt = stmt.where(ScheduledTransfer.id == schedule_id_filter)
    schedules = db.execute(stmt).scalars().all()

    executed = []
    skipped = []
    for sch in schedules:
        nrun = sch.next_run_at
        if nrun.tzinfo is None:
            nrun = nrun.replace(tzinfo=timezone.utc)
        if nrun > now:
            skipped.append({"schedule_id": sch.id, "reason": "NOT_DUE"})
            continue

        next_period = sch.executed_periods + 1
        if next_period > sch.total_periods:
            sch.status = "COMPLETED"
            db.commit()
            continue

        # Check execution deduplication table BEFORE running
        existing_exec = db.execute(
            select(ScheduledExecution).where(
                ScheduledExecution.schedule_id == sch.id,
                ScheduledExecution.period_index == next_period,
            )
        ).scalar_one_or_none()
        if existing_exec:
            skipped.append({"schedule_id": sch.id, "period": next_period, "reason": "ALREADY_EXECUTED"})
            continue

        owner = db.execute(select(User).where(User.id == sch.owner_user_id)).scalar_one()
        det_biz = f"SCH_{sch.id[-8:].upper()}_P{next_period:02d}"
        det_key = f"sched:{sch.id}:p{next_period}"
        try:
            _code, res = execute_transfer_core(
                db,
                user=owner,
                req=TransferSubmitReq(
                    from_account_id=sch.from_account_id,
                    to_account_id=sch.to_account_id,
                    to_account_no=sch.to_external_account,
                    to_name=sch.to_external_name or "预约收款人",
                    transfer_type="INTERNAL" if sch.to_account_id else "INTERBANK",
                    amount_minor=sch.amount_minor,
                    fee_minor=0,
                    memo=f"[预约第{next_period}/{sch.total_periods}期] {sch.memo}",
                    biz_no=det_biz,
                ),
                idempotency_key=det_key,
            )
            db.add(ScheduledExecution(
                id=gen_id("sxe_"), schedule_id=sch.id, period_index=next_period,
                biz_no=det_biz, status="SUCCESS", executed_at=now,
            ))
            sch.executed_periods = next_period
            if next_period >= sch.total_periods or sch.frequency == "ONCE":
                sch.status = "COMPLETED"
            elif sch.frequency == "WEEKLY":
                sch.next_run_at = nrun + timedelta(days=7)
            else:
                sch.next_run_at = nrun + timedelta(days=30)
            db.commit()
            executed.append({"schedule_id": sch.id, "period": next_period, "biz_no": det_biz, "status": "SUCCESS"})
        except IntegrityError:
            db.rollback()
            skipped.append({"schedule_id": sch.id, "period": next_period, "reason": "DEDUP_CONSTRAINT"})
        except Exception as ex:
            db.rollback()
            executed.append({"schedule_id": sch.id, "period": next_period, "status": "FAILED", "error": str(ex)})

    return {"as_of": now.isoformat(), "executed": executed, "skipped": skipped}


@router.post("/scheduled-transfers/trigger")
def trigger_due_schedules(
    schedule_id: Optional[str] = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return run_due_scheduled_transfers(db, schedule_id_filter=schedule_id)
