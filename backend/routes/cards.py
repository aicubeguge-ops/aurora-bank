from __future__ import annotations

import random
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
    format_minor,
    generate_biz_no,
    get_system_gl_account,
    post_journal,
    write_audit_log,
)
from backend.models import Account, ApprovalRequest, Card, LedgerEntry, LedgerJournal, PointsLedger, User, gen_id
from backend.security import mask_card_no

router = APIRouter(prefix="/api/v1/cards", tags=["Cards"])

VALID_SKINS = (
    "aurora_blue",
    "obsidian_black",
    "champagne_gold",
    "starlight_purple",
    "glacier_silver",
    "emerald_green",
)


class CardApplyReq(BaseModel):
    account_id: str
    card_type: str = "DEBIT"  # DEBIT, CREDIT
    skin: str = "aurora_blue"


class CardUpdateReq(BaseModel):
    skin: Optional[str] = None
    single_limit_minor: Optional[int] = Field(default=None, ge=100, le=100000000)
    daily_limit_minor: Optional[int] = Field(default=None, ge=100, le=500000000)
    online_enabled: Optional[bool] = None
    intl_enabled: Optional[bool] = None
    auto_debit_enabled: Optional[bool] = None


class CardSpendSimReq(BaseModel):
    merchant_name: str = Field(..., min_length=1, max_length=100)
    amount_minor: int = Field(..., gt=0)
    category_code: str = "SHOPPING"
    is_online: bool = False
    is_international: bool = False
    memo: str = ""


def _serialize_card(c: Card, acc: Account | None = None, reveal: bool = False) -> dict:
    return {
        "id": c.id,
        "account_id": c.account_id,
        "account_alias": acc.alias if acc else "",
        "account_currency": acc.currency if acc else "CNY",
        "account_available_minor": acc.available_balance_minor if acc else 0,
        "card_no": c.card_no if reveal else c.masked_no,
        "masked_no": c.masked_no,
        "holder_name": c.holder_name,
        "cvv_sim": c.cvv_sim if reveal else "***",
        "expiry_mm_yy": c.expiry_mm_yy,
        "card_type": c.card_type,
        "skin": c.skin,
        "status": c.status,
        "single_limit_minor": c.single_limit_minor,
        "daily_limit_minor": c.daily_limit_minor,
        "daily_spent_minor": c.daily_spent_minor,
        "online_enabled": c.online_enabled,
        "intl_enabled": c.intl_enabled,
        "auto_debit_enabled": c.auto_debit_enabled,
        "replaced_by_card_id": c.replaced_by_card_id,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@router.get("")
def list_cards(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Card, Account).join(Account, Account.id == Card.account_id).where(Card.user_id == user.id).order_by(desc(Card.created_at))
    ).all()
    return {"skins": VALID_SKINS, "items": [_serialize_card(c, a) for c, a in rows]}


@router.get("/{card_id}/reveal")
def reveal_card_details(card_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    c = db.execute(select(Card).where(Card.id == card_id, Card.user_id == user.id)).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=404, detail={"code": "CARD_NOT_FOUND", "message": "银行卡不存在"})
    acc = db.execute(select(Account).where(Account.id == c.account_id)).scalar_one()
    return {"card": _serialize_card(c, acc, reveal=True)}


@router.post("/apply")
def apply_card(req: CardApplyReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if req.skin not in VALID_SKINS:
        raise HTTPException(status_code=400, detail={"code": "INVALID_SKIN", "message": "无效卡面样式"})
    acc = db.execute(select(Account).where(Account.id == req.account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "关联账户不存在"})
    check_account_access(db, user, acc, require_transact=True)

    prefix = "453288" if req.card_type == "CREDIT" else "622848"
    cno = f"{prefix}{random.SystemRandom().randint(1000000000, 9999999999)}"
    status = "PENDING" if req.card_type == "CREDIT" else "INACTIVE"
    card = Card(
        id=gen_id("crd_"),
        account_id=acc.id,
        user_id=user.id,
        card_no=cno,
        masked_no=mask_card_no(cno),
        holder_name=user.username.upper(),
        cvv_sim=f"{random.SystemRandom().randint(100, 999)}",
        expiry_mm_yy="12/31",
        card_type=req.card_type,
        skin=req.skin,
        status=status,
        created_at=now_utc(),
    )
    db.add(card)
    db.flush()

    if status == "PENDING":
        db.add(ApprovalRequest(
            id=gen_id("apr_"),
            biz_no=generate_biz_no("CRD"),
            target_type="CARD_APPLY",
            target_id=card.id,
            requester_user_id=user.id,
            title=f"{user.full_name} 申请信用卡 ({req.skin})",
            amount_minor=acc.credit_limit_minor or 5000000,
            currency=acc.currency,
            required_levels=1,
            current_level=0,
            status="PENDING",
            reason="等待运营发卡审批",
            created_at=now_utc(),
        ))

    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="CARD_APPLY",
        target_type="CARD", target_id=card.id, reason=f"申请{req.card_type}卡({req.skin})",
    )
    db.commit()
    return {"card": _serialize_card(card, acc)}


@router.post("/{card_id}/activate")
def activate_card(card_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    c = db.execute(select(Card).where(Card.id == card_id, Card.user_id == user.id)).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=404, detail={"code": "CARD_NOT_FOUND", "message": "银行卡不存在"})
    if c.status == "PENDING":
        raise HTTPException(status_code=400, detail={"code": "PENDING_APPROVAL", "message": "卡片尚在审批队列，审核通过后方可激活"})
    if c.status in ("LOST", "REPLACED"):
        raise HTTPException(status_code=400, detail={"code": "CARD_INVALID", "message": "挂失或已补换卡片不可激活"})
    c.status = "ACTIVE"
    write_audit_log(db, actor_user_id=user.id, actor_role=user.role, action="CARD_ACTIVATE", target_type="CARD", target_id=c.id)
    db.commit()
    acc = db.execute(select(Account).where(Account.id == c.account_id)).scalar_one()
    return {"card": _serialize_card(c, acc)}


@router.patch("/{card_id}")
def update_card_controls(card_id: str, req: CardUpdateReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    c = db.execute(select(Card).where(Card.id == card_id, Card.user_id == user.id)).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=404, detail={"code": "CARD_NOT_FOUND", "message": "银行卡不存在"})
    if req.skin is not None:
        if req.skin not in VALID_SKINS:
            raise HTTPException(status_code=400, detail={"code": "INVALID_SKIN", "message": "无效卡面样式"})
        c.skin = req.skin
    if req.single_limit_minor is not None:
        c.single_limit_minor = req.single_limit_minor
    if req.daily_limit_minor is not None:
        c.daily_limit_minor = req.daily_limit_minor
    if req.online_enabled is not None:
        c.online_enabled = req.online_enabled
    if req.intl_enabled is not None:
        c.intl_enabled = req.intl_enabled
    if req.auto_debit_enabled is not None:
        c.auto_debit_enabled = req.auto_debit_enabled
    db.commit()
    acc = db.execute(select(Account).where(Account.id == c.account_id)).scalar_one()
    return {"card": _serialize_card(c, acc)}


@router.post("/{card_id}/lock")
def toggle_lock_card(card_id: str, lock: bool = True, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    c = db.execute(select(Card).where(Card.id == card_id, Card.user_id == user.id)).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=404, detail={"code": "CARD_NOT_FOUND", "message": "银行卡不存在"})
    if c.status in ("LOST", "REPLACED"):
        raise HTTPException(status_code=400, detail={"code": "CARD_PERMANENTLY_CLOSED", "message": "挂失或已补换卡片不可解锁"})
    c.status = "LOCKED" if lock else "ACTIVE"
    write_audit_log(db, actor_user_id=user.id, actor_role=user.role, action="CARD_LOCK" if lock else "CARD_UNLOCK", target_type="CARD", target_id=c.id)
    db.commit()
    acc = db.execute(select(Account).where(Account.id == c.account_id)).scalar_one()
    return {"card": _serialize_card(c, acc)}


@router.post("/{card_id}/report-lost")
def report_lost_and_replace(card_id: str, issue_replacement: bool = True, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    c = db.execute(select(Card).where(Card.id == card_id, Card.user_id == user.id)).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=404, detail={"code": "CARD_NOT_FOUND", "message": "银行卡不存在"})
    if c.status == "LOST":
        raise HTTPException(status_code=400, detail={"code": "ALREADY_LOST", "message": "该卡已挂失"})
    c.status = "LOST"
    new_card = None
    if issue_replacement:
        prefix = "453288" if c.card_type == "CREDIT" else "622848"
        cno = f"{prefix}{random.SystemRandom().randint(1000000000, 9999999999)}"
        new_card = Card(
            id=gen_id("crd_"),
            account_id=c.account_id,
            user_id=user.id,
            card_no=cno,
            masked_no=mask_card_no(cno),
            holder_name=c.holder_name,
            cvv_sim=f"{random.SystemRandom().randint(100, 999)}",
            expiry_mm_yy="12/31",
            card_type=c.card_type,
            skin=c.skin,
            status="INACTIVE",
            single_limit_minor=c.single_limit_minor,
            daily_limit_minor=c.daily_limit_minor,
            created_at=now_utc(),
        )
        db.add(new_card)
        db.flush()
        c.replaced_by_card_id = new_card.id

    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="CARD_LOST_REPLACE",
        target_type="CARD", target_id=c.id, reason="用户挂失并补发新卡" if issue_replacement else "用户挂失",
    )
    db.commit()
    acc = db.execute(select(Account).where(Account.id == c.account_id)).scalar_one()
    return {
        "old_card": _serialize_card(c, acc),
        "replacement_card": _serialize_card(new_card, acc) if new_card else None,
    }


@router.post("/{card_id}/simulate-spend")
def simulate_card_spend(card_id: str, req: CardSpendSimReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Execute real card status, channel toggle, single/daily limit, and double-entry ledger rules."""
    c = db.execute(select(Card).where(Card.id == card_id, Card.user_id == user.id)).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=404, detail={"code": "CARD_NOT_FOUND", "message": "银行卡不存在"})
    if c.status != "ACTIVE":
        raise HTTPException(
            status_code=400,
            detail={"code": f"CARD_{c.status}", "message": f"银行卡当前状态为 {c.status}，已拦截本次模拟消费"},
        )
    if req.is_online and not c.online_enabled:
        raise HTTPException(status_code=400, detail={"code": "ONLINE_PAY_DISABLED", "message": "已关闭网络支付开关，本次消费被拦截"})
    if req.is_international and not c.intl_enabled:
        raise HTTPException(status_code=400, detail={"code": "INTL_PAY_DISABLED", "message": "已关闭境外消费开关，本次消费被拦截"})
    if req.amount_minor > c.single_limit_minor:
        raise HTTPException(
            status_code=400,
            detail={"code": "SINGLE_LIMIT_EXCEEDED", "message": f"超过单笔消费限额 {format_minor(c.single_limit_minor)}"},
        )

    today_str = now_utc().strftime("%Y-%m-%d")
    spent_today = c.daily_spent_minor if c.daily_spent_date == today_str else 0
    if spent_today + req.amount_minor > c.daily_limit_minor:
        raise HTTPException(
            status_code=400,
            detail={"code": "DAILY_LIMIT_EXCEEDED", "message": f"超过单日累计消费限额 {format_minor(c.daily_limit_minor)}"},
        )

    acc = db.execute(select(Account).where(Account.id == c.account_id)).scalar_one()
    check_account_access(db, user, acc, require_transact=True)
    gl_card = get_system_gl_account(db, "SYS_CARD_SETTLEMENT", acc.currency)
    biz_no = generate_biz_no("POS")

    try:
        with atomic_write_transaction(db, [acc.id, gl_card.id]):
            c_lock = db.execute(select(Card).where(Card.id == c.id)).scalar_one()
            acc_lock = db.execute(select(Account).where(Account.id == acc.id)).scalar_one()
            journal, _entries = post_journal(
                db,
                biz_no=biz_no,
                journal_type="CARD_SPEND",
                description=f"{req.merchant_name} 刷卡消费",
                entries=[
                    EntrySpec(
                        account_id=acc_lock.id,
                        direction="DEBIT",
                        amount_minor=req.amount_minor,
                        currency=acc_lock.currency,
                        counterparty_account_id=gl_card.id,
                        counterparty_name=req.merchant_name.strip(),
                        category_code=req.category_code,
                        memo=req.memo or f"卡尾号{c_lock.card_no[-4:]}模拟消费",
                    ),
                    EntrySpec(
                        account_id=gl_card.id,
                        direction="CREDIT",
                        amount_minor=req.amount_minor,
                        currency=acc_lock.currency,
                        counterparty_account_id=acc_lock.id,
                        counterparty_name=user.full_name,
                        category_code=req.category_code,
                        memo="商户清算",
                    ),
                ],
                created_by=user.id,
                meta={"card_id": c_lock.id, "online": req.is_online, "international": req.is_international},
            )
            c_lock.daily_spent_date = today_str
            c_lock.daily_spent_minor = spent_today + req.amount_minor

            # Award simulated credit card points (1 point per 1 CNY)
            pts_earned = 0
            if c_lock.card_type == "CREDIT" and req.amount_minor >= 100:
                pts_earned = req.amount_minor // 100
                u_lock = db.execute(select(User).where(User.id == user.id)).scalar_one()
                u_lock.points_balance += pts_earned
                db.add(PointsLedger(
                    id=gen_id("pts_"), user_id=user.id, delta_points=pts_earned,
                    balance_after=u_lock.points_balance, reason=f"{req.merchant_name} 信用卡消费积分",
                    ref_biz_no=biz_no,
                ))

            return {
                "biz_no": biz_no,
                "journal_id": journal.id,
                "amount_minor": req.amount_minor,
                "currency": acc_lock.currency,
                "points_earned": pts_earned,
                "account_balance_minor": acc_lock.ledger_balance_minor,
                "account_available_minor": acc_lock.available_balance_minor,
            }
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


@router.get("/{card_id}/transactions")
def card_transactions(card_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    c = db.execute(select(Card).where(Card.id == card_id, Card.user_id == user.id)).scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=404, detail={"code": "CARD_NOT_FOUND", "message": "银行卡不存在"})
    rows = db.execute(
        select(LedgerEntry, LedgerJournal)
        .join(LedgerJournal, LedgerJournal.id == LedgerEntry.journal_id)
        .where(LedgerEntry.account_id == c.account_id, LedgerJournal.journal_type == "CARD_SPEND")
        .order_by(desc(LedgerEntry.posted_at))
        .limit(30)
    ).all()
    return {
        "items": [
            {
                "id": e.id, "biz_no": j.biz_no, "merchant": e.counterparty_name,
                "amount_minor": e.amount_minor, "currency": e.currency,
                "category_code": e.category_code, "memo": e.memo,
                "posted_at": e.posted_at.isoformat() if e.posted_at else None,
            }
            for e, j in rows
        ]
    }
