from __future__ import annotations

import csv
import hashlib
import io
import json
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.config import now_utc
from backend.database import get_db
from backend.deps import get_current_user
from backend.ledger import (
    format_minor,
    generate_biz_no,
    parse_amount_to_minor,
    write_audit_log,
)
from backend.models import (
    Account,
    ApprovalAction,
    ApprovalRequest,
    Enterprise,
    EnterpriseMember,
    LedgerEntry,
    LedgerJournal,
    Notification,
    PayrollBatch,
    PayrollItem,
    User,
    gen_id,
)
from backend.routes.transfers import TransferSubmitReq, _resolve_target_account, execute_transfer_core
from backend.security import canonical_payload_hash, mask_account_no

router = APIRouter(prefix="/api/v1/corp", tags=["Corporate Banking"])


class PayrollUploadReq(BaseModel):
    from_account_id: str
    title: str = "企业工资代发批次"
    filename: str = "payroll.csv"
    batch_type: str = "PAYROLL"  # PAYROLL, BATCH_TRANSFER
    csv_text: str = Field(..., min_length=5)
    allow_duplicate_file: bool = False


class PayrollItemUpdateReq(BaseModel):
    employee_name: str
    account_no: str
    raw_amount_str: str
    bank_name: str = "极光银行 Aurora Bank"
    memo: str = ""


class CorpPaymentReq(BaseModel):
    from_account_id: str
    to_account_no: str
    to_name: str
    to_bank_name: str = "极光银行 Aurora Bank"
    amount_minor: int = Field(..., gt=0)
    memo: str = ""


class ApprovalDecisionReq(BaseModel):
    decision: str  # APPROVE, REJECT, RETURN
    comment: str = ""


class MemberRoleUpdateReq(BaseModel):
    corp_role: str
    daily_limit_minor: Optional[int] = None


def _require_ent_member(db: Session, enterprise_id: str, user: User, allowed_roles: tuple[str, ...] | None = None) -> EnterpriseMember:
    mem = db.execute(
        select(EnterpriseMember).where(
            EnterpriseMember.enterprise_id == enterprise_id,
            EnterpriseMember.user_id == user.id,
            EnterpriseMember.status == "ACTIVE",
        )
    ).scalar_one_or_none()
    if mem is None:
        raise HTTPException(status_code=403, detail={"code": "CORP_FORBIDDEN", "message": "您不是该企业成员，无权访问企业数据"})
    if allowed_roles and mem.corp_role not in allowed_roles:
        raise HTTPException(status_code=403, detail={"code": "CORP_ROLE_FORBIDDEN", "message": f"当前企业角色 {mem.corp_role} 无权执行此操作"})
    return mem


def _validate_payroll_row(db: Session, emp_name: str, acc_no: str, raw_amt: str) -> tuple[int, Optional[str]]:
    errs = []
    if not emp_name or not emp_name.strip():
        errs.append("收款人姓名为空")
    clean_no = (acc_no or "").strip()
    if len(clean_no) < 8 or not clean_no.isdigit():
        errs.append(f"账号格式非法（需至少8位纯数字）: '{clean_no}'")
    amt_minor = 0
    try:
        amt_minor = parse_amount_to_minor(raw_amt.strip())
    except Exception:
        errs.append(f"金额无效（需大于0且最多两位小数）: '{raw_amt}'")
    return amt_minor, "；".join(errs) if errs else None


def _recompute_batch_stats(db: Session, batch: PayrollBatch) -> list[PayrollItem]:
    items = db.execute(select(PayrollItem).where(PayrollItem.batch_id == batch.id).order_by(PayrollItem.row_no)).scalars().all()
    valid_c = 0
    err_c = 0
    total_m = 0
    fingerprint_rows = []
    for it in items:
        if it.validation_error:
            err_c += 1
        else:
            valid_c += 1
            total_m += it.amount_minor
        fingerprint_rows.append({
            "row_no": it.row_no,
            "name": it.employee_name,
            "acc": it.account_no,
            "amt": it.amount_minor,
        })
    batch.total_rows = len(items)
    batch.valid_rows = valid_c
    batch.error_rows = err_c
    batch.total_amount_minor = total_m
    batch.payload_hash = canonical_payload_hash({"from_account_id": batch.from_account_id, "rows": fingerprint_rows})
    if batch.status in ("DRAFT", "PRECHECK_FAILED", "READY", "REJECTED"):
        batch.status = "PRECHECK_FAILED" if err_c > 0 or len(items) == 0 else "READY"
    return items


@router.get("/enterprises")
def list_my_enterprises(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Enterprise, EnterpriseMember)
        .join(EnterpriseMember, EnterpriseMember.enterprise_id == Enterprise.id)
        .where(EnterpriseMember.user_id == user.id, EnterpriseMember.status == "ACTIVE")
    ).all()
    return {
        "items": [
            {
                "id": e.id, "code": e.code, "name": e.name, "tax_id_masked": e.tax_id_masked,
                "industry": e.industry, "corp_role": m.corp_role,
                "daily_limit_minor": m.daily_limit_minor,
                "l2_approval_threshold_minor": e.l2_approval_threshold_minor,
            }
            for e, m in rows
        ]
    }


@router.get("/{enterprise_id}/workspace")
def corporate_workspace(enterprise_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    mem = _require_ent_member(db, enterprise_id, user)
    ent = db.execute(select(Enterprise).where(Enterprise.id == enterprise_id)).scalar_one()
    accounts = db.execute(select(Account).where(Account.enterprise_id == enterprise_id, Account.status != "CLOSED")).scalars().all()
    members = db.execute(
        select(EnterpriseMember, User)
        .join(User, User.id == EnterpriseMember.user_id)
        .where(EnterpriseMember.enterprise_id == enterprise_id)
    ).all()
    batches = db.execute(
        select(PayrollBatch).where(PayrollBatch.enterprise_id == enterprise_id).order_by(desc(PayrollBatch.created_at)).limit(20)
    ).scalars().all()
    approvals = db.execute(
        select(ApprovalRequest).where(ApprovalRequest.enterprise_id == enterprise_id).order_by(desc(ApprovalRequest.created_at)).limit(30)
    ).scalars().all()

    # Cashflow summary for enterprise accounts
    acc_ids = [a.id for a in accounts]
    cashflow_in = 0
    cashflow_out = 0
    recent_entries = []
    if acc_ids:
        rows = db.execute(
            select(LedgerEntry, LedgerJournal, Account)
            .join(LedgerJournal, LedgerJournal.id == LedgerEntry.journal_id)
            .join(Account, Account.id == LedgerEntry.account_id)
            .where(LedgerEntry.account_id.in_(acc_ids))
            .order_by(desc(LedgerEntry.posted_at))
            .limit(40)
        ).all()
        for e, j, a in rows:
            if e.direction == "CREDIT":
                cashflow_in += e.amount_minor
            else:
                cashflow_out += e.amount_minor
            recent_entries.append({
                "id": e.id, "biz_no": j.biz_no, "account_alias": a.alias,
                "direction": e.direction, "amount_minor": e.amount_minor, "currency": e.currency,
                "balance_after_minor": e.balance_after_minor, "counterparty_name": e.counterparty_name,
                "memo": e.memo, "posted_at": e.posted_at.isoformat(),
            })

    # Attach approval actions
    apr_list = []
    for ap in approvals:
        acts = db.execute(
            select(ApprovalAction, User).join(User, User.id == ApprovalAction.approver_user_id).where(ApprovalAction.request_id == ap.id).order_by(ApprovalAction.created_at)
        ).all()
        req_u = db.execute(select(User).where(User.id == ap.requester_user_id)).scalar_one_or_none()
        apr_list.append({
            "id": ap.id, "biz_no": ap.biz_no, "target_type": ap.target_type, "target_id": ap.target_id,
            "requester_user_id": ap.requester_user_id, "requester_name": req_u.full_name if req_u else ap.requester_user_id,
            "title": ap.title, "amount_minor": ap.amount_minor, "currency": ap.currency,
            "required_levels": ap.required_levels, "current_level": ap.current_level,
            "status": ap.status, "reason": ap.reason, "created_at": ap.created_at.isoformat(),
            "can_approve": (ap.status == "PENDING" and ap.requester_user_id != user.id and mem.corp_role in ("APPROVER_L1", "APPROVER_L2", "CORP_ADMIN")),
            "actions": [
                {"level": act.level, "approver_name": u.full_name, "decision": act.decision, "comment": act.comment, "created_at": act.created_at.isoformat()}
                for act, u in acts
            ],
        })

    return {
        "enterprise": {
            "id": ent.id, "code": ent.code, "name": ent.name, "tax_id_masked": ent.tax_id_masked,
            "industry": ent.industry, "l2_approval_threshold_minor": ent.l2_approval_threshold_minor,
        },
        "my_role": mem.corp_role,
        "accounts": [
            {
                "id": a.id, "account_no": a.account_no, "account_no_masked": mask_account_no(a.account_no),
                "alias": a.alias, "currency": a.currency, "status": a.status,
                "ledger_balance_minor": a.ledger_balance_minor, "held_amount_minor": a.held_amount_minor,
                "available_balance_minor": a.available_balance_minor,
            }
            for a in accounts
        ],
        "members": [
            {"id": m.id, "user_id": u.id, "username": u.username, "full_name": u.full_name, "corp_role": m.corp_role, "daily_limit_minor": m.daily_limit_minor}
            for m, u in members
        ],
        "batches": [
            {
                "id": b.id, "batch_no": b.batch_no, "title": b.title, "filename": b.filename,
                "from_account_id": b.from_account_id, "total_rows": b.total_rows,
                "valid_rows": b.valid_rows, "error_rows": b.error_rows,
                "total_amount_minor": b.total_amount_minor, "currency": b.currency,
                "status": b.status, "approval_request_id": b.approval_request_id,
                "created_at": b.created_at.isoformat(),
                "executed_at": b.executed_at.isoformat() if b.executed_at else None,
            }
            for b in batches
        ],
        "approvals": apr_list,
        "cashflow": {
            "recent_inflow_minor": cashflow_in,
            "recent_outflow_minor": cashflow_out,
            "recent_entries": recent_entries,
        },
    }


@router.get("/{enterprise_id}/payroll/template")
def download_payroll_csv_template(enterprise_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_ent_member(db, enterprise_id, user)
    sample = (
        "\ufeffemployee_name,account_no,bank_name,amount,memo\n"
        "林知行 (Alice),6228480010000001,极光银行 Aurora Bank,12500.00,2026年12月基本工资\n"
        "陈明远 (Bob),6228480020000001,极光银行 Aurora Bank,9800.50,2026年12月基本工资\n"
    )
    return Response(
        content=sample.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="aurora_payroll_template.csv"'},
    )


@router.post("/{enterprise_id}/payroll/upload")
def upload_payroll_csv(enterprise_id: str, req: PayrollUploadReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Upload payroll CSV -> row-by-row precheck + duplicate file check; NEVER debits funds! (T08)."""
    _require_ent_member(db, enterprise_id, user, ("MAKER", "CORP_ADMIN"))
    acc = db.execute(select(Account).where(Account.id == req.from_account_id, Account.enterprise_id == enterprise_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "CORP_ACCOUNT_NOT_FOUND", "message": "企业付款账户不存在"})

    clean_csv = req.csv_text.lstrip("\ufeff").strip()
    file_hash = hashlib.sha256(clean_csv.encode("utf-8")).hexdigest()
    dup = db.execute(
        select(PayrollBatch).where(
            PayrollBatch.enterprise_id == enterprise_id,
            PayrollBatch.file_hash == file_hash,
            PayrollBatch.status != "CANCELLED",
        )
    ).scalars().first()
    if dup and not req.allow_duplicate_file:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "DUPLICATE_PAYROLL_FILE",
                "message": f"检测到重复文件（与批次 {dup.batch_no} 内容完全一致），如确需重复上传请显式确认",
                "duplicate_batch_no": dup.batch_no,
            },
        )

    reader = csv.DictReader(io.StringIO(clean_csv))
    batch = PayrollBatch(
        id=gen_id("pbt_"),
        batch_no=generate_biz_no("PAY"),
        enterprise_id=enterprise_id,
        from_account_id=acc.id,
        batch_type=req.batch_type,
        title=req.title.strip(),
        filename=req.filename.strip(),
        file_hash=file_hash,
        currency=acc.currency,
        status="DRAFT",
        created_by=user.id,
        created_at=now_utc(),
    )
    db.add(batch)
    db.flush()

    row_no = 0
    for row in reader:
        row_no += 1
        emp = (row.get("employee_name") or row.get("姓名") or "").strip()
        ano = (row.get("account_no") or row.get("账号") or "").strip()
        bname = (row.get("bank_name") or row.get("银行") or "极光银行 Aurora Bank").strip()
        raw_amt = (row.get("amount") or row.get("金额") or "").strip()
        memo = (row.get("memo") or row.get("备注") or "").strip()
        amt_minor, verr = _validate_payroll_row(db, emp, ano, raw_amt)
        db.add(PayrollItem(
            id=gen_id("pit_"), batch_id=batch.id, row_no=row_no,
            employee_name=emp, account_no=ano, bank_name=bname,
            amount_minor=amt_minor, raw_amount_str=raw_amt, memo=memo,
            validation_error=verr, exec_status="PENDING",
        ))
    db.flush()
    items = _recompute_batch_stats(db, batch)
    db.commit()
    return _serialize_batch_detail(batch, items, acc)


def _serialize_batch_detail(batch: PayrollBatch, items: list[PayrollItem], acc: Account | None = None) -> dict:
    return {
        "batch": {
            "id": batch.id, "batch_no": batch.batch_no, "enterprise_id": batch.enterprise_id,
            "from_account_id": batch.from_account_id,
            "from_account_available_minor": acc.available_balance_minor if acc else 0,
            "title": batch.title, "filename": batch.filename, "currency": batch.currency,
            "total_rows": batch.total_rows, "valid_rows": batch.valid_rows, "error_rows": batch.error_rows,
            "total_amount_minor": batch.total_amount_minor, "status": batch.status,
            "approval_request_id": batch.approval_request_id,
            "all_succeeded": batch.status == "COMPLETED",
            "created_at": batch.created_at.isoformat(),
            "executed_at": batch.executed_at.isoformat() if batch.executed_at else None,
        },
        "items": [
            {
                "id": it.id, "row_no": it.row_no, "employee_name": it.employee_name,
                "account_no": it.account_no, "bank_name": it.bank_name,
                "amount_minor": it.amount_minor, "raw_amount_str": it.raw_amount_str,
                "memo": it.memo, "validation_error": it.validation_error,
                "exec_status": it.exec_status, "exec_biz_no": it.exec_biz_no, "exec_error": it.exec_error,
            }
            for it in items
        ],
    }


@router.get("/{enterprise_id}/payroll/{batch_id}")
def get_payroll_batch(enterprise_id: str, batch_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_ent_member(db, enterprise_id, user)
    batch = db.execute(select(PayrollBatch).where(PayrollBatch.id == batch_id, PayrollBatch.enterprise_id == enterprise_id)).scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "代发批次不存在"})
    items = db.execute(select(PayrollItem).where(PayrollItem.batch_id == batch.id).order_by(PayrollItem.row_no)).scalars().all()
    acc = db.execute(select(Account).where(Account.id == batch.from_account_id)).scalar_one_or_none()
    return _serialize_batch_detail(batch, items, acc)


@router.patch("/{enterprise_id}/payroll/{batch_id}/items/{item_id}")
def fix_payroll_item(
    enterprise_id: str,
    batch_id: str,
    item_id: str,
    req: PayrollItemUpdateReq,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Fix an erroneous row inline. If batch had active/past approval, editing invalidates prior approval!"""
    _require_ent_member(db, enterprise_id, user, ("MAKER", "CORP_ADMIN"))
    batch = db.execute(select(PayrollBatch).where(PayrollBatch.id == batch_id, PayrollBatch.enterprise_id == enterprise_id)).scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    if batch.status in ("COMPLETED", "PARTIAL_FAILED"):
        raise HTTPException(status_code=400, detail={"code": "BATCH_ALREADY_EXECUTED", "message": "已执行批次不可修改明细"})
    it = db.execute(select(PayrollItem).where(PayrollItem.id == item_id, PayrollItem.batch_id == batch.id)).scalar_one_or_none()
    if not it:
        raise HTTPException(status_code=404, detail={"code": "ITEM_NOT_FOUND", "message": "明细行不存在"})

    amt_minor, verr = _validate_payroll_row(db, req.employee_name, req.account_no, req.raw_amount_str)
    it.employee_name = req.employee_name.strip()
    it.account_no = req.account_no.strip()
    it.bank_name = req.bank_name.strip()
    it.raw_amount_str = req.raw_amount_str.strip()
    it.amount_minor = amt_minor
    it.memo = req.memo.strip()
    it.validation_error = verr

    # Invalidate existing approval if batch was already pending/approved!
    if batch.approval_request_id:
        old_apr = db.execute(select(ApprovalRequest).where(ApprovalRequest.id == batch.approval_request_id)).scalar_one_or_none()
        if old_apr and old_apr.status in ("PENDING", "APPROVED"):
            old_apr.status = "INVALIDATED"
            old_apr.reason = "批次金额或收款人被修改，原审批自动失效"
        batch.approval_request_id = None
        batch.status = "READY"

    items = _recompute_batch_stats(db, batch)
    db.commit()
    acc = db.execute(select(Account).where(Account.id == batch.from_account_id)).scalar_one_or_none()
    return _serialize_batch_detail(batch, items, acc)


@router.post("/{enterprise_id}/payroll/{batch_id}/submit")
def submit_payroll_for_approval(enterprise_id: str, batch_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_ent_member(db, enterprise_id, user, ("MAKER", "CORP_ADMIN"))
    batch = db.execute(select(PayrollBatch).where(PayrollBatch.id == batch_id, PayrollBatch.enterprise_id == enterprise_id)).scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    if batch.error_rows > 0 or batch.total_rows == 0:
        raise HTTPException(
            status_code=400,
            detail={"code": "PRECHECK_HAS_ERRORS", "message": f"存在 {batch.error_rows} 行预检错误，默认整批禁止提交执行，请先修正错误行"},
        )
    if batch.status not in ("READY", "REJECTED", "DRAFT"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_BATCH_STATUS", "message": f"批次状态 {batch.status} 不可提交审批"})

    ent = db.execute(select(Enterprise).where(Enterprise.id == enterprise_id)).scalar_one()
    req_levels = 2 if batch.total_amount_minor >= ent.l2_approval_threshold_minor else 1

    apr = ApprovalRequest(
        id=gen_id("apr_"),
        biz_no=batch.batch_no,
        target_type="CORP_PAYROLL",
        target_id=batch.id,
        enterprise_id=enterprise_id,
        requester_user_id=user.id,
        title=f"{batch.title}（{batch.valid_rows} 笔，共 {format_minor(batch.total_amount_minor)} {batch.currency}）",
        amount_minor=batch.total_amount_minor,
        currency=batch.currency,
        required_levels=req_levels,
        current_level=0,
        payload_hash=batch.payload_hash,
        status="PENDING",
        reason=f"待 {req_levels} 级审批复核",
        created_at=now_utc(),
    )
    db.add(apr)
    db.flush()
    batch.approval_request_id = apr.id
    batch.status = "PENDING_APPROVAL"
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="PAYROLL_SUBMIT",
        target_type="PAYROLL_BATCH", target_id=batch.id, biz_no=batch.batch_no,
        detail={"rows": batch.valid_rows, "total_amount_minor": batch.total_amount_minor, "required_levels": req_levels},
    )
    db.commit()
    return {"submitted": True, "batch_id": batch.id, "approval_request_id": apr.id, "required_levels": req_levels}


@router.post("/{enterprise_id}/payroll/{batch_id}/cancel")
def cancel_payroll_batch(enterprise_id: str, batch_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_ent_member(db, enterprise_id, user, ("MAKER", "CORP_ADMIN"))
    batch = db.execute(select(PayrollBatch).where(PayrollBatch.id == batch_id, PayrollBatch.enterprise_id == enterprise_id)).scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    if batch.status in ("COMPLETED", "PARTIAL_FAILED"):
        raise HTTPException(status_code=400, detail={"code": "ALREADY_EXECUTED", "message": "已执行批次不可撤销"})
    batch.status = "CANCELLED"
    if batch.approval_request_id:
        apr = db.execute(select(ApprovalRequest).where(ApprovalRequest.id == batch.approval_request_id)).scalar_one_or_none()
        if apr and apr.status == "PENDING":
            apr.status = "CANCELLED"
    db.commit()
    return {"cancelled": True}


@router.post("/{enterprise_id}/payments")
def submit_corp_single_payment(enterprise_id: str, req: CorpPaymentReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_ent_member(db, enterprise_id, user, ("MAKER", "CORP_ADMIN"))
    acc = db.execute(select(Account).where(Account.id == req.from_account_id, Account.enterprise_id == enterprise_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "CORP_ACCOUNT_NOT_FOUND", "message": "企业付款户不存在"})
    ent = db.execute(select(Enterprise).where(Enterprise.id == enterprise_id)).scalar_one()
    req_levels = 2 if req.amount_minor >= ent.l2_approval_threshold_minor else 1
    biz_no = generate_biz_no("CPY")
    meta = {
        "from_account_id": acc.id, "to_account_no": req.to_account_no.strip(),
        "to_name": req.to_name.strip(), "to_bank_name": req.to_bank_name.strip(),
        "amount_minor": req.amount_minor, "memo": req.memo.strip(),
    }
    apr = ApprovalRequest(
        id=gen_id("apr_"), biz_no=biz_no, target_type="CORP_PAYMENT", target_id=biz_no,
        enterprise_id=enterprise_id, requester_user_id=user.id,
        title=f"对公付款至 {req.to_name} ({format_minor(req.amount_minor)} {acc.currency})",
        amount_minor=req.amount_minor, currency=acc.currency, required_levels=req_levels,
        current_level=0, payload_hash=canonical_payload_hash(meta), status="PENDING",
        reason="待企业审批复核", meta_json=json.dumps(meta, ensure_ascii=False), created_at=now_utc(),
    )
    db.add(apr)
    db.commit()
    return {"approval_request_id": apr.id, "biz_no": biz_no, "required_levels": req_levels}


def _execute_approved_payroll_batch(db: Session, batch: PayrollBatch, approver: User, only_failed: bool = False) -> dict:
    """Re-verify balance/status and execute items with deterministic idempotency keys (never double-pays SUCCESS rows!)."""
    acc = db.execute(select(Account).where(Account.id == batch.from_account_id)).scalar_one()
    if acc.status != "ACTIVE":
        raise HTTPException(status_code=400, detail={"code": "ACCOUNT_NOT_ACTIVE", "message": f"企业付款户状态为 {acc.status}，中止执行"})

    items = db.execute(select(PayrollItem).where(PayrollItem.batch_id == batch.id).order_by(PayrollItem.row_no)).scalars().all()
    to_run = [it for it in items if (it.exec_status == "FAILED" if only_failed else it.exec_status == "PENDING")]
    needed = sum(it.amount_minor for it in to_run)
    if acc.available_balance_minor < needed:
        raise HTTPException(
            status_code=400,
            detail={"code": "INSUFFICIENT_CORP_BALANCE", "message": f"审批复核余额不足：可用 {format_minor(acc.available_balance_minor)}，需发 {format_minor(needed)}"},
        )

    maker = db.execute(select(User).where(User.id == batch.created_by)).scalar_one()
    batch_id = batch.id
    batch_no = batch.batch_no
    batch_title = batch.title
    from_acc_id = batch.from_account_id
    ent_id = batch.enterprise_id
    item_specs = [
        (it.id, it.row_no, it.employee_name, it.account_no, it.bank_name, it.amount_minor, it.memo)
        for it in to_run
        if it.exec_status != "SUCCESS"
    ]
    db.commit()

    succeeded = 0
    failed = 0
    for item_id, row_no, emp_name, acc_no, bname, amt_minor, memo in item_specs:
        target_acc = _resolve_target_account(db, None, acc_no)
        det_key = f"payroll:{batch_id}:item:{item_id}"
        det_biz = f"{batch_no}_R{row_no:03d}"
        try:
            _c, res = execute_transfer_core(
                db,
                user=maker,
                req=TransferSubmitReq(
                    from_account_id=from_acc_id,
                    to_account_id=target_acc.id if target_acc else None,
                    to_account_no=acc_no,
                    to_name=emp_name,
                    to_bank_name=bname,
                    transfer_type="INTERNAL" if target_acc else "INTERBANK",
                    amount_minor=amt_minor,
                    fee_minor=0,
                    memo=memo or f"企业代发 {batch_title}",
                    biz_no=det_biz,
                ),
                idempotency_key=det_key,
                enterprise_id=ent_id,
            )
            it_row = db.execute(select(PayrollItem).where(PayrollItem.id == item_id)).scalar_one()
            it_row.exec_status = "SUCCESS"
            it_row.exec_biz_no = res["order"]["biz_no"]
            it_row.exec_error = None
            db.commit()
            succeeded += 1
        except Exception as ex:
            db.rollback()
            it_row = db.execute(select(PayrollItem).where(PayrollItem.id == item_id)).scalar_one()
            it_row.exec_status = "FAILED"
            it_row.exec_error = str(ex)
            db.commit()
            failed += 1

    batch_ref = db.execute(select(PayrollBatch).where(PayrollBatch.id == batch_id)).scalar_one()
    all_items = db.execute(select(PayrollItem).where(PayrollItem.batch_id == batch_id)).scalars().all()
    any_failed = any(i.exec_status != "SUCCESS" for i in all_items)
    batch_ref.status = "PARTIAL_FAILED" if any_failed else "COMPLETED"
    batch_ref.executed_at = now_utc()
    db.commit()
    return {
        "batch_status": batch_ref.status,
        "all_succeeded": not any_failed,
        "executed_now_success": succeeded,
        "executed_now_failed": failed,
    }


@router.post("/{enterprise_id}/approvals/{request_id}/decide")
def decide_corp_approval(
    enterprise_id: str,
    request_id: str,
    req: ApprovalDecisionReq,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Multi-level corporate approval: strictly blocks self-approval, validates payload hash & re-checks balance (T08)."""
    mem = _require_ent_member(db, enterprise_id, user, ("APPROVER_L1", "APPROVER_L2", "CORP_ADMIN"))
    apr = db.execute(
        select(ApprovalRequest).where(ApprovalRequest.id == request_id, ApprovalRequest.enterprise_id == enterprise_id)
    ).scalar_one_or_none()
    if not apr:
        raise HTTPException(status_code=404, detail={"code": "APPROVAL_NOT_FOUND", "message": "审批单不存在"})
    if apr.status != "PENDING":
        raise HTTPException(status_code=400, detail={"code": "APPROVAL_NOT_PENDING", "message": f"审批单状态为 {apr.status}，无法重复审批"})

    # STRICT MAKER-CHECKER SEPARATION (T08!)
    if apr.requester_user_id == user.id:
        raise HTTPException(
            status_code=403,
            detail={"code": "SELF_APPROVAL_FORBIDDEN", "message": "风控拦截：经办人禁止审批本人提交的付款/代发申请"},
        )

    # Prevent same approver signing multiple levels on the same request
    prev_by_me = db.execute(
        select(ApprovalAction).where(ApprovalAction.request_id == apr.id, ApprovalAction.approver_user_id == user.id)
    ).scalar_one_or_none()
    if prev_by_me:
        raise HTTPException(status_code=403, detail={"code": "ALREADY_SIGNED", "message": "您已复核过该审批单，需其他级别审批人继续复核"})

    decision = req.decision.upper()
    if decision not in ("APPROVE", "REJECT", "RETURN"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_DECISION", "message": "审批动作须为 APPROVE / REJECT / RETURN"})

    # Check member daily limit on approval
    if decision == "APPROVE" and mem.daily_limit_minor > 0 and apr.amount_minor > mem.daily_limit_minor:
        raise HTTPException(status_code=403, detail={"code": "APPROVER_LIMIT_EXCEEDED", "message": "超出您当前审批权限单日限额"})

    next_level = apr.current_level + 1
    db.add(ApprovalAction(
        id=gen_id("apa_"), request_id=apr.id, approver_user_id=user.id,
        level=next_level, decision=decision, comment=req.comment.strip(), created_at=now_utc(),
    ))

    exec_result = None
    if decision in ("REJECT", "RETURN"):
        apr.status = "RETURNED" if decision == "RETURN" else "REJECTED"
        apr.reason = req.comment.strip() or ("已退回经办修改" if decision == "RETURN" else "审批拒绝")
        if apr.target_type == "CORP_PAYROLL":
            batch = db.execute(select(PayrollBatch).where(PayrollBatch.id == apr.target_id)).scalar_one_or_none()
            if batch:
                batch.status = "REJECTED"
        db.add(Notification(
            id=gen_id("ntf_"), user_id=apr.requester_user_id,
            title=f"企业审批已{apr.status}", content=f"您的申请「{apr.title}」被 {user.full_name} {apr.status}：{apr.reason}",
            category="APPROVAL", ref_biz_no=apr.biz_no, created_at=now_utc(),
        ))
        db.commit()
    else:
        # APPROVE
        apr.current_level = next_level
        if apr.current_level < apr.required_levels:
            apr.reason = f"一级审批已通过（{user.full_name}），等待二级审批复核"
            db.commit()
        else:
            # Final approval reached -> verify integrity & execute!
            if apr.target_type == "CORP_PAYROLL":
                batch = db.execute(select(PayrollBatch).where(PayrollBatch.id == apr.target_id)).scalar_one()
                if batch.payload_hash != apr.payload_hash:
                    apr.status = "INVALIDATED"
                    apr.reason = "批次内容在审批期间发生变化，原审批失效"
                    db.commit()
                    raise HTTPException(status_code=409, detail={"code": "PAYLOAD_CHANGED", "message": "批次明细已变更，原审批已失效"})
                apr.status = "APPROVED"
                apr.reason = f"最终审批通过（{user.full_name}）并触发代发执行"
                db.commit()
                exec_result = _execute_approved_payroll_batch(db, batch, user, only_failed=False)
            elif apr.target_type == "CORP_PAYMENT":
                meta = json.loads(apr.meta_json or "{}")
                maker = db.execute(select(User).where(User.id == apr.requester_user_id)).scalar_one()
                target_acc = _resolve_target_account(db, None, meta["to_account_no"])
                apr.status = "APPROVED"
                apr.reason = f"最终审批通过（{user.full_name}）"
                db.commit()
                _c, res = execute_transfer_core(
                    db,
                    user=maker,
                    req=TransferSubmitReq(
                        from_account_id=meta["from_account_id"],
                        to_account_id=target_acc.id if target_acc else None,
                        to_account_no=meta["to_account_no"],
                        to_name=meta["to_name"],
                        to_bank_name=meta["to_bank_name"],
                        transfer_type="INTERNAL" if target_acc else "INTERBANK",
                        amount_minor=meta["amount_minor"],
                        memo=meta.get("memo", ""),
                        biz_no=apr.biz_no,
                    ),
                    idempotency_key=f"corp_pay:{apr.id}",
                    enterprise_id=enterprise_id,
                )
                exec_result = res

            db.add(Notification(
                id=gen_id("ntf_"), user_id=apr.requester_user_id,
                title="企业审批已通过并执行",
                content=f"您的申请「{apr.title}」已由 {user.full_name} 终审通过并执行完成。",
                category="APPROVAL", ref_biz_no=apr.biz_no, created_at=now_utc(),
            ))
            write_audit_log(
                db, actor_user_id=user.id, actor_role=user.role, action="CORP_APPROVAL_DECIDE",
                target_type="APPROVAL", target_id=apr.id, biz_no=apr.biz_no,
                reason=f"{decision} (L{next_level}): {req.comment}",
            )
            db.commit()

    return {"approval_id": apr.id, "status": apr.status, "current_level": apr.current_level, "execution": exec_result}


@router.post("/{enterprise_id}/payroll/{batch_id}/retry-failed")
def retry_failed_payroll_items(enterprise_id: str, batch_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Retry ONLY failed rows; NEVER double-pays already-succeeded rows!"""
    _require_ent_member(db, enterprise_id, user, ("APPROVER_L1", "APPROVER_L2", "CORP_ADMIN"))
    batch = db.execute(select(PayrollBatch).where(PayrollBatch.id == batch_id, PayrollBatch.enterprise_id == enterprise_id)).scalar_one_or_none()
    if not batch:
        raise HTTPException(status_code=404, detail={"code": "BATCH_NOT_FOUND", "message": "批次不存在"})
    if batch.status != "PARTIAL_FAILED":
        raise HTTPException(status_code=400, detail={"code": "NO_FAILED_ROWS", "message": "当前批次无待重试失败行"})
    return _execute_approved_payroll_batch(db, batch, user, only_failed=True)


@router.patch("/{enterprise_id}/members/{member_id}")
def update_corp_member(enterprise_id: str, member_id: str, req: MemberRoleUpdateReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_ent_member(db, enterprise_id, user, ("CORP_ADMIN", "APPROVER_L2"))
    m = db.execute(select(EnterpriseMember).where(EnterpriseMember.id == member_id, EnterpriseMember.enterprise_id == enterprise_id)).scalar_one_or_none()
    if not m:
        raise HTTPException(status_code=404, detail={"code": "MEMBER_NOT_FOUND", "message": "成员不存在"})
    m.corp_role = req.corp_role
    if req.daily_limit_minor is not None:
        m.daily_limit_minor = req.daily_limit_minor
    db.commit()
    return {"updated": True}


@router.get("/{enterprise_id}/report/export")
def export_corp_report(enterprise_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _require_ent_member(db, enterprise_id, user)
    ent = db.execute(select(Enterprise).where(Enterprise.id == enterprise_id)).scalar_one()
    acc_ids = [a.id for a in db.execute(select(Account).where(Account.enterprise_id == enterprise_id)).scalars().all()]
    rows = db.execute(
        select(LedgerEntry, LedgerJournal, Account)
        .join(LedgerJournal, LedgerJournal.id == LedgerEntry.journal_id)
        .join(Account, Account.id == LedgerEntry.account_id)
        .where(LedgerEntry.account_id.in_(acc_ids or ["__none__"]))
        .order_by(desc(LedgerEntry.posted_at))
        .limit(500)
    ).all()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["# AURORA BANK 企业司库对账报表（模拟环境 · 无真实资金效力）"])
    w.writerow(["# 企业", ent.name, ent.code])
    w.writerow(["时间", "业务编号", "企业账户", "方向", "金额", "币种", "余额", "对手方", "备注"])
    for e, j, a in rows:
        w.writerow([e.posted_at.isoformat(), j.biz_no, a.alias, e.direction, format_minor(e.amount_minor), e.currency, format_minor(e.balance_after_minor), e.counterparty_name, e.memo])
    return Response(
        content=("\ufeff" + buf.getvalue()).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="aurora_corp_{ent.code}_report.csv"'},
    )
