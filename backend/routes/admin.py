from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from backend.config import (
    get_business_clock_override,
    now_utc,
    set_business_clock,
    settings,
)
from backend.database import atomic_write_transaction, get_db
from backend.deps import require_admin, require_admin_or_auditor
from backend.ledger import (
    EntrySpec,
    LedgerError,
    format_minor,
    generate_biz_no,
    get_system_gl_account,
    post_journal,
    run_reconciliation,
    write_audit_log,
)
from backend.models import (
    Account,
    ApprovalAction,
    ApprovalRequest,
    AuditLog,
    Card,
    Enterprise,
    FxRate,
    LedgerEntry,
    LedgerJournal,
    Loan,
    Notification,
    PortalContent,
    Product,
    ProductVersion,
    SupportTicket,
    SystemParam,
    TransferOrder,
    User,
    gen_id,
)
from backend.security import mask_account_no

router = APIRouter(prefix="/api/v1/admin", tags=["Operations Admin Backend"])


class AdminFreezeReq(BaseModel):
    reason: str = Field(..., min_length=2, max_length=240)


class LedgerAdjustmentReq(BaseModel):
    account_id: str
    direction: str  # CREDIT (add funds) or DEBIT (deduct funds)
    amount_minor: int = Field(..., gt=0)
    reason: str = Field(..., min_length=4, max_length=240)
    related_biz_no: Optional[str] = None


class AdminApproveReq(BaseModel):
    decision: str  # APPROVE, REJECT
    comment: str = ""


class ProductVersionReq(BaseModel):
    rate_bps: int = Field(..., ge=0, le=5000)
    fee_minor: int = Field(0, ge=0)
    notes: str = Field(..., min_length=2, max_length=200)


class FxRateUpdateReq(BaseModel):
    base_currency: str
    quote_currency: str
    rate_str: str


class PortalContentReq(BaseModel):
    content_type: str = "ANNOUNCEMENT"
    title_zh: str
    title_en: str
    body_zh: str
    body_en: str
    tag: str = "公告"
    published: bool = True


class TicketReplyReq(BaseModel):
    status: str = "RESOLVED"
    admin_reply: str = Field(..., min_length=2, max_length=2000)


class SystemParamReq(BaseModel):
    value: str
    description: Optional[str] = None


class BusinessClockReq(BaseModel):
    iso_datetime: Optional[str] = None  # null resets to real UTC time


class SandboxResetReq(BaseModel):
    confirm_token: str


@router.get("/overview")
def admin_overview(user: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    recon = run_reconciliation(db)
    return {
        "viewer_role": user.role,
        "readonly": user.role == "AUDITOR",
        "business_clock_override": get_business_clock_override().isoformat() if get_business_clock_override() else None,
        "current_business_time": now_utc().isoformat(),
        "stats": {
            "total_users": int(db.execute(select(func.count(User.id))).scalar_one()),
            "total_enterprises": int(db.execute(select(func.count(Enterprise.id))).scalar_one()),
            "total_accounts": int(db.execute(select(func.count(Account.id))).scalar_one()),
            "total_cards": int(db.execute(select(func.count(Card.id))).scalar_one()),
            "total_journals": int(db.execute(select(func.count(LedgerJournal.id))).scalar_one()),
            "total_loans": int(db.execute(select(func.count(Loan.id))).scalar_one()),
            "pending_approvals": int(db.execute(select(func.count(ApprovalRequest.id)).where(ApprovalRequest.status == "PENDING")).scalar_one()),
            "open_tickets": int(db.execute(select(func.count(SupportTicket.id)).where(SupportTicket.status == "OPEN")).scalar_one()),
        },
        "reconciliation": recon,
    }


@router.get("/users")
def admin_list_users(q: Optional[str] = None, limit: int = 50, _u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    stmt = select(User).order_by(User.created_at)
    rows = db.execute(stmt).scalars().all()
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in r.username.lower() or ql in r.full_name.lower() or ql in r.email.lower()]
    return {
        "total": len(rows),
        "items": [
            {
                "id": u.id, "username": u.username, "full_name": u.full_name, "email": u.email,
                "role": u.role, "status": u.status, "kyc_status": u.kyc_status,
                "two_factor_enabled": u.two_factor_enabled, "created_at": u.created_at.isoformat(),
            }
            for u in rows[:limit]
        ],
    }


@router.get("/accounts")
def admin_list_accounts(q: Optional[str] = None, include_system: bool = False, limit: int = 60, _u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    stmt = select(Account).order_by(Account.is_system.desc(), Account.created_at)
    if not include_system:
        stmt = stmt.where(Account.is_system == False)
    rows = db.execute(stmt).scalars().all()
    if q:
        ql = q.lower()
        rows = [a for a in rows if ql in a.account_no.lower() or ql in a.alias.lower() or (a.system_code and ql in a.system_code.lower())]
    return {
        "total": len(rows),
        "items": [
            {
                "id": a.id, "account_no": a.account_no, "account_no_masked": mask_account_no(a.account_no),
                "alias": a.alias, "account_type": a.account_type, "currency": a.currency,
                "status": a.status, "freeze_reason": a.freeze_reason, "frozen_by": a.frozen_by,
                "frozen_at": a.frozen_at.isoformat() if a.frozen_at else None,
                "is_system": a.is_system, "system_code": a.system_code,
                "ledger_balance_minor": a.ledger_balance_minor, "held_amount_minor": a.held_amount_minor,
                "available_balance_minor": a.available_balance_minor,
            }
            for a in rows[:limit]
        ],
    }


@router.post("/accounts/{account_id}/freeze")
def admin_freeze_account(account_id: str, req: AdminFreezeReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc or acc.is_system:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "客户账户不存在"})
    acc.status = "FROZEN"
    acc.freeze_reason = req.reason.strip()
    acc.frozen_by = admin.id
    acc.frozen_at = now_utc()
    write_audit_log(
        db, actor_user_id=admin.id, actor_role=admin.role, action="ADMIN_ACCOUNT_FREEZE",
        target_type="ACCOUNT", target_id=acc.id, reason=req.reason.strip(),
        detail={"account_no": acc.account_no},
    )
    db.commit()
    return {"account_id": acc.id, "status": acc.status, "freeze_reason": acc.freeze_reason, "frozen_by": admin.id, "frozen_at": acc.frozen_at.isoformat()}


@router.post("/accounts/{account_id}/unfreeze")
def admin_unfreeze_account(account_id: str, req: AdminFreezeReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == account_id)).scalar_one_or_none()
    if not acc or acc.is_system:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "客户账户不存在"})
    acc.status = "ACTIVE"
    acc.freeze_reason = None
    write_audit_log(
        db, actor_user_id=admin.id, actor_role=admin.role, action="ADMIN_ACCOUNT_UNFREEZE",
        target_type="ACCOUNT", target_id=acc.id, reason=req.reason.strip(),
    )
    db.commit()
    return {"account_id": acc.id, "status": acc.status}


@router.get("/trace/{biz_no}")
def trace_by_biz_no(biz_no: str, _u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    """End-to-end transaction & accounting lineage tracer for operations & auditors."""
    order = db.execute(select(TransferOrder).where(TransferOrder.biz_no == biz_no)).scalar_one_or_none()
    journals = db.execute(select(LedgerJournal).where(LedgerJournal.biz_no == biz_no)).scalars().all()
    if order and order.reversal_journal_id:
        rev_j = db.execute(select(LedgerJournal).where(LedgerJournal.id == order.reversal_journal_id)).scalar_one_or_none()
        if rev_j and rev_j.id not in {j.id for j in journals}:
            journals.append(rev_j)

    journal_details = []
    for j in journals:
        entries = db.execute(
            select(LedgerEntry, Account).join(Account, Account.id == LedgerEntry.account_id).where(LedgerEntry.journal_id == j.id)
        ).all()
        journal_details.append({
            "id": j.id, "biz_no": j.biz_no, "journal_type": j.journal_type, "description": j.description,
            "status": j.status, "reversal_of_journal_id": j.reversal_of_journal_id,
            "reversed_by_journal_id": j.reversed_by_journal_id, "created_by": j.created_by,
            "meta": json.loads(j.meta_json or "{}"), "posted_at": j.posted_at.isoformat(),
            "entries": [
                {
                    "id": e.id, "account_id": a.id, "account_no": a.account_no, "account_alias": a.alias,
                    "is_system": a.is_system, "system_code": a.system_code,
                    "direction": e.direction, "amount_minor": e.amount_minor, "currency": e.currency,
                    "balance_after_minor": e.balance_after_minor, "counterparty_name": e.counterparty_name,
                    "memo": e.memo,
                }
                for e, a in entries
            ],
        })

    approvals = db.execute(select(ApprovalRequest).where(ApprovalRequest.biz_no == biz_no)).scalars().all()
    approval_details = []
    for ap in approvals:
        acts = db.execute(select(ApprovalAction).where(ApprovalAction.request_id == ap.id)).scalars().all()
        approval_details.append({
            "id": ap.id, "target_type": ap.target_type, "title": ap.title, "status": ap.status,
            "requester_user_id": ap.requester_user_id, "reason": ap.reason,
            "actions": [{"approver": a.approver_user_id, "level": a.level, "decision": a.decision, "comment": a.comment, "created_at": a.created_at.isoformat()} for a in acts],
        })

    audits = db.execute(select(AuditLog).where(AuditLog.biz_no == biz_no).order_by(AuditLog.created_at)).scalars().all()
    notifs = db.execute(select(Notification).where(Notification.ref_biz_no == biz_no).order_by(Notification.created_at)).scalars().all()

    return {
        "biz_no": biz_no,
        "transfer_order": {
            "id": order.id, "transfer_type": order.transfer_type, "status": order.status,
            "source_amount_minor": order.source_amount_minor, "fee_minor": order.fee_minor,
            "target_amount_minor": order.target_amount_minor, "source_currency": order.source_currency,
            "target_currency": order.target_currency, "fx_rate_str": order.fx_rate_str,
            "failure_reason": order.failure_reason, "journal_id": order.journal_id,
            "reversal_journal_id": order.reversal_journal_id,
        } if order else None,
        "journals": journal_details,
        "approvals": approval_details,
        "notifications": [{"id": n.id, "user_id": n.user_id, "title": n.title, "content": n.content, "created_at": n.created_at.isoformat()} for n in notifs],
        "audit_logs": [
            {"id": al.id, "actor": al.actor_user_id, "role": al.actor_role, "action": al.action, "reason": al.reason, "detail": json.loads(al.detail_json or "{}"), "created_at": al.created_at.isoformat()}
            for al in audits
        ],
    }


@router.get("/transactions")
def admin_recent_transactions(q: Optional[str] = None, limit: int = 40, _u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    stmt = select(LedgerJournal).order_by(desc(LedgerJournal.posted_at))
    if q:
        pat = f"%{q.strip()}%"
        stmt = stmt.where((LedgerJournal.biz_no.ilike(pat)) | (LedgerJournal.description.ilike(pat)))
    rows = db.execute(stmt.limit(limit)).scalars().all()
    return {
        "items": [
            {
                "id": j.id, "biz_no": j.biz_no, "journal_type": j.journal_type,
                "description": j.description, "status": j.status, "created_by": j.created_by,
                "reversed": j.reversed_by_journal_id is not None,
                "posted_at": j.posted_at.isoformat(),
            }
            for j in rows
        ]
    }


@router.get("/approvals")
def admin_list_approvals(status: Optional[str] = None, _u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    stmt = select(ApprovalRequest).where(
        ApprovalRequest.target_type.in_(["LOAN_APPLY", "CARD_APPLY", "LEDGER_ADJUSTMENT", "KYC_REVIEW"])
    ).order_by(desc(ApprovalRequest.created_at))
    if status and status != "ALL":
        stmt = stmt.where(ApprovalRequest.status == status)
    rows = db.execute(stmt.limit(60)).scalars().all()
    return {
        "items": [
            {
                "id": a.id, "biz_no": a.biz_no, "target_type": a.target_type, "target_id": a.target_id,
                "requester_user_id": a.requester_user_id, "title": a.title,
                "amount_minor": a.amount_minor, "currency": a.currency,
                "status": a.status, "reason": a.reason,
                "meta": json.loads(a.meta_json or "{}"), "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]
    }


@router.post("/adjustments")
def request_ledger_adjustment(req: LedgerAdjustmentReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Admin NEVER mutates account.ledger_balance_minor directly. Must create an adjustment approval request!"""
    if req.direction not in ("CREDIT", "DEBIT"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_DIRECTION", "message": "调账方向须为 CREDIT 或 DEBIT"})
    acc = db.execute(select(Account).where(Account.id == req.account_id, Account.is_system == False)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "目标客户账户不存在"})

    biz_no = generate_biz_no("ADJ")
    meta = {
        "account_id": acc.id, "account_no": acc.account_no, "direction": req.direction,
        "amount_minor": req.amount_minor, "currency": acc.currency,
        "reason": req.reason.strip(), "related_biz_no": req.related_biz_no,
    }
    apr = ApprovalRequest(
        id=gen_id("apr_"), biz_no=biz_no, target_type="LEDGER_ADJUSTMENT", target_id=acc.id,
        requester_user_id=admin.id,
        title=f"账务调账申请 ({req.direction} {format_minor(req.amount_minor)} {acc.currency} -> {acc.alias})",
        amount_minor=req.amount_minor, currency=acc.currency, required_levels=1, current_level=0,
        status="PENDING", reason=req.reason.strip(), meta_json=json.dumps(meta, ensure_ascii=False),
        created_at=now_utc(),
    )
    db.add(apr)
    write_audit_log(
        db, actor_user_id=admin.id, actor_role=admin.role, action="LEDGER_ADJUSTMENT_REQUEST",
        target_type="APPROVAL", target_id=apr.id, biz_no=biz_no, reason=req.reason.strip(), detail=meta,
    )
    db.commit()
    return {"approval_request_id": apr.id, "biz_no": biz_no, "status": "PENDING"}


@router.post("/approvals/{request_id}/decide")
def admin_decide_approval(request_id: str, req: AdminApproveReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    apr = db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id)).scalar_one_or_none()
    if not apr:
        raise HTTPException(status_code=404, detail={"code": "APPROVAL_NOT_FOUND", "message": "审批单不存在"})
    if apr.status != "PENDING":
        raise HTTPException(status_code=400, detail={"code": "ALREADY_PROCESSED", "message": f"审批单状态为 {apr.status}"})

    decision = req.decision.upper()
    if decision not in ("APPROVE", "REJECT"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_DECISION", "message": "仅支持 APPROVE 或 REJECT"})

    db.add(ApprovalAction(
        id=gen_id("apa_"), request_id=apr.id, approver_user_id=admin.id,
        level=1, decision=decision, comment=req.comment.strip(), created_at=now_utc(),
    ))
    apr.status = "APPROVED" if decision == "APPROVE" else "REJECTED"
    apr.reason = req.comment.strip() or ("运营审批通过" if decision == "APPROVE" else "运营审批拒绝")
    apr.current_level = 1

    journal_id = None
    if apr.target_type == "LOAN_APPLY":
        loan = db.execute(select(Loan).where(Loan.id == apr.target_id)).scalar_one_or_none()
        if loan:
            if decision == "REJECT":
                loan.status = "REJECTED"
                loan.reject_reason = apr.reason
            else:
                gl_loan = get_system_gl_account(db, "SYS_LOAN_PRINCIPAL", loan.currency)
                db.commit()
                with atomic_write_transaction(db, [loan.disbursement_account_id, gl_loan.id]):
                    ln = db.execute(select(Loan).where(Loan.id == loan.id)).scalar_one()
                    j, _ = post_journal(
                        db, biz_no=ln.biz_no, journal_type="LOAN_DISBURSE",
                        description=f"运营审批放款 ({ln.loan_type})",
                        entries=[
                            EntrySpec(account_id=gl_loan.id, direction="DEBIT", amount_minor=ln.principal_minor, currency=ln.currency, counterparty_account_id=ln.disbursement_account_id, counterparty_name="贷款投放", category_code="TRANSFER", is_internal_transfer=True),
                            EntrySpec(account_id=ln.disbursement_account_id, direction="CREDIT", amount_minor=ln.principal_minor, currency=ln.currency, counterparty_account_id=gl_loan.id, counterparty_name="极光银行贷款放款", category_code="TRANSFER", is_internal_transfer=True, memo=f"贷款审批通过放款 ({ln.biz_no})"),
                        ],
                        created_by=admin.id,
                    )
                    ln.status = "DISBURSED"
                    ln.approved_by = admin.id
                    ln.disbursed_at = now_utc()
                    journal_id = j.id

    elif apr.target_type == "CARD_APPLY":
        card = db.execute(select(Card).where(Card.id == apr.target_id)).scalar_one_or_none()
        if card:
            card.status = "INACTIVE" if decision == "APPROVE" else "REPLACED"

    elif apr.target_type == "LEDGER_ADJUSTMENT" and decision == "APPROVE":
        meta = json.loads(apr.meta_json or "{}")
        acc_id = meta["account_id"]
        ccy = meta["currency"]
        amt = int(meta["amount_minor"])
        direction = meta["direction"]
        gl_adj = get_system_gl_account(db, "SYS_ADJUSTMENT_CLEARING", ccy)
        db.commit()
        try:
            with atomic_write_transaction(db, [acc_id, gl_adj.id]):
                opp_dir = "DEBIT" if direction == "CREDIT" else "CREDIT"
                j, _ = post_journal(
                    db, biz_no=apr.biz_no, journal_type="ADJUSTMENT",
                    description=f"运营审批调账：{meta.get('reason', '')}",
                    entries=[
                        EntrySpec(
                            account_id=acc_id, direction=direction, amount_minor=amt, currency=ccy,
                            counterparty_account_id=gl_adj.id, counterparty_name="极光银行运营调账",
                            category_code="OTHER", memo=f"调账原因：{meta.get('reason', '')}（原交易：{meta.get('related_biz_no') or '-'}）",
                        ),
                        EntrySpec(
                            account_id=gl_adj.id, direction=opp_dir, amount_minor=amt, currency=ccy,
                            counterparty_account_id=acc_id, counterparty_name="运营调账对冲",
                            category_code="OTHER", memo=f"审批人：{admin.full_name}",
                        ),
                    ],
                    created_by=admin.id,
                    meta={"approver": admin.id, "reason": meta.get("reason"), "related_biz_no": meta.get("related_biz_no")},
                    allow_frozen_accounts=True,
                )
                journal_id = j.id
        except LedgerError as e:
            raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})

    db.add(Notification(
        id=gen_id("ntf_"), user_id=apr.requester_user_id,
        title=f"申请审批结果：{apr.status}",
        content=f"您的「{apr.title}」审批结果：{apr.status}。说明：{apr.reason}",
        category="APPROVAL", ref_biz_no=apr.biz_no, created_at=now_utc(),
    ))
    write_audit_log(
        db, actor_user_id=admin.id, actor_role=admin.role, action="ADMIN_APPROVAL_DECIDE",
        target_type=apr.target_type, target_id=apr.target_id, biz_no=apr.biz_no,
        reason=f"{decision}: {apr.reason}", detail={"journal_id": journal_id},
    )
    db.commit()
    return {"approval_id": apr.id, "status": apr.status, "journal_id": journal_id}


@router.post("/products/{product_id}/version")
def update_product_rate_version(product_id: str, req: ProductVersionReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    p = db.execute(select(Product).where(Product.id == product_id)).scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail={"code": "PRODUCT_NOT_FOUND", "message": "产品不存在"})
    latest = db.execute(select(func.coalesce(func.max(ProductVersion.version_no), 0)).where(ProductVersion.product_id == p.id)).scalar_one()
    ver = ProductVersion(
        id=gen_id("pvr_"), product_id=p.id, version_no=int(latest) + 1,
        rate_bps=req.rate_bps, fee_minor=req.fee_minor, notes=req.notes.strip(),
        effective_from=now_utc(), created_by=admin.id, created_at=now_utc(),
    )
    p.current_rate_bps = req.rate_bps
    p.current_fee_minor = req.fee_minor
    db.add(ver)
    write_audit_log(
        db, actor_user_id=admin.id, actor_role=admin.role, action="PRODUCT_RATE_VERSION",
        target_type="PRODUCT", target_id=p.id, reason=req.notes.strip(),
        detail={"version_no": ver.version_no, "rate_bps": req.rate_bps, "fee_minor": req.fee_minor},
    )
    db.commit()
    return {"product_id": p.id, "version_no": ver.version_no, "effective_from": ver.effective_from.isoformat()}


@router.put("/fx-rates")
def update_fx_rate(req: FxRateUpdateReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """Update live simulated FX rate; historical TransferOrder & receipt snapshots remain immutable (T12)."""
    r = db.execute(
        select(FxRate).where(FxRate.base_currency == req.base_currency.upper(), FxRate.quote_currency == req.quote_currency.upper())
    ).scalar_one_or_none()
    if r:
        r.rate_str = req.rate_str.strip()
        r.simulated_as_of = now_utc()
        r.updated_by = admin.id
    else:
        r = FxRate(
            id=gen_id("fxr_"), base_currency=req.base_currency.upper(), quote_currency=req.quote_currency.upper(),
            rate_str=req.rate_str.strip(), simulated_as_of=now_utc(), updated_by=admin.id,
        )
        db.add(r)
    write_audit_log(
        db, actor_user_id=admin.id, actor_role=admin.role, action="FX_RATE_UPDATE",
        target_type="FX_RATE", target_id=f"{req.base_currency}/{req.quote_currency}",
        reason=f"更新牌价至 {req.rate_str}",
    )
    db.commit()
    return {"updated": True, "pair": f"{r.base_currency}/{r.quote_currency}", "rate_str": r.rate_str}


@router.get("/cms")
def admin_list_cms(_u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    rows = db.execute(select(PortalContent).order_by(desc(PortalContent.published_at))).scalars().all()
    return {
        "items": [
            {
                "id": c.id, "content_type": c.content_type, "title_zh": c.title_zh, "title_en": c.title_en,
                "body_zh": c.body_zh, "body_en": c.body_en, "tag": c.tag, "published": c.published,
                "published_at": c.published_at.isoformat(),
            }
            for c in rows
        ]
    }


@router.post("/cms")
def admin_create_cms(req: PortalContentReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    c = PortalContent(
        id=gen_id("cnt_"), content_type=req.content_type, title_zh=req.title_zh, title_en=req.title_en,
        body_zh=req.body_zh, body_en=req.body_en, tag=req.tag, published=req.published,
        published_at=now_utc(), updated_by=admin.id,
    )
    db.add(c)
    db.commit()
    return {"id": c.id}


@router.get("/tickets")
def admin_list_tickets(_u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    rows = db.execute(select(SupportTicket).order_by(desc(SupportTicket.created_at)).limit(50)).scalars().all()
    return {
        "items": [
            {
                "id": t.id, "ticket_no": t.ticket_no, "contact_email": t.contact_email,
                "category": t.category, "subject": t.subject, "description": t.description,
                "status": t.status, "admin_reply": t.admin_reply, "created_at": t.created_at.isoformat(),
            }
            for t in rows
        ]
    }


@router.post("/tickets/{ticket_id}/reply")
def admin_reply_ticket(ticket_id: str, req: TicketReplyReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    t = db.execute(select(SupportTicket).where(SupportTicket.id == ticket_id)).scalar_one_or_none()
    if not t:
        raise HTTPException(status_code=404, detail={"code": "TICKET_NOT_FOUND", "message": "工单不存在"})
    t.status = req.status
    t.admin_reply = req.admin_reply.strip()
    t.handled_by = admin.id
    db.commit()
    return {"updated": True}


@router.get("/params")
def admin_list_params(_u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    rows = db.execute(select(SystemParam).order_by(SystemParam.key)).scalars().all()
    return {"items": [{"key": p.key, "value": p.value, "description": p.description, "updated_by": p.updated_by} for p in rows]}


@router.put("/params/{key}")
def admin_update_param(key: str, req: SystemParamReq, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    p = db.execute(select(SystemParam).where(SystemParam.key == key)).scalar_one_or_none()
    if p:
        p.value = req.value
        if req.description is not None:
            p.description = req.description
        p.updated_by = admin.id
    else:
        db.add(SystemParam(key=key, value=req.value, description=req.description or "", updated_by=admin.id))
    write_audit_log(db, actor_user_id=admin.id, actor_role=admin.role, action="SYSTEM_PARAM_UPDATE", target_type="PARAM", target_id=key, reason=f"设为 {req.value}")
    db.commit()
    return {"updated": True}


@router.get("/audit-logs")
def admin_list_audit_logs(q: Optional[str] = None, limit: int = 80, _u: User = Depends(require_admin_or_auditor), db: Session = Depends(get_db)):
    stmt = select(AuditLog).order_by(desc(AuditLog.created_at))
    if q:
        pat = f"%{q.strip()}%"
        stmt = stmt.where((AuditLog.action.ilike(pat)) | (AuditLog.biz_no.ilike(pat)) | (AuditLog.reason.ilike(pat)))
    rows = db.execute(stmt.limit(limit)).scalars().all()
    return {
        "items": [
            {
                "id": a.id, "actor_user_id": a.actor_user_id, "actor_role": a.actor_role,
                "action": a.action, "target_type": a.target_type, "target_id": a.target_id,
                "biz_no": a.biz_no, "reason": a.reason, "ip_address": a.ip_address,
                "created_at": a.created_at.isoformat(),
            }
            for a in rows
        ]
    }


@router.post("/reconcile")
def admin_run_reconcile(
    currency: Optional[str] = None,
    account_id: Optional[str] = None,
    biz_no: Optional[str] = None,
    _u: User = Depends(require_admin_or_auditor),
    db: Session = Depends(get_db),
):
    return run_reconciliation(db, currency=currency, account_id=account_id, biz_no=biz_no)


@router.post("/dev/clock")
def admin_set_business_clock(req: BusinessClockReq, admin: User = Depends(require_admin)):
    if not settings.enable_business_clock:
        raise HTTPException(status_code=403, detail={"code": "CLOCK_DISABLED", "message": "当前环境已禁用可控业务时钟"})
    if req.iso_datetime is None:
        set_business_clock(None)
    else:
        dt = datetime.fromisoformat(req.iso_datetime)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        set_business_clock(dt)
    return {"current_business_time": now_utc().isoformat(), "override_active": get_business_clock_override() is not None}


@router.post("/dev/reset")
def admin_reset_sandbox(req: SandboxResetReq, admin: User = Depends(require_admin)):
    if not settings.enable_sandbox_reset:
        raise HTTPException(status_code=403, detail={"code": "RESET_DISABLED", "message": "公开预览与生产模式禁止全局重置"})
    if req.confirm_token != settings.sandbox_reset_token:
        raise HTTPException(status_code=400, detail={"code": "CONFIRM_REQUIRED", "message": "请提供显式沙盒重置确认口令"})
    from backend.seed import run_seed
    return run_seed(reset=True)
