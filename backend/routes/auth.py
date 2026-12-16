from __future__ import annotations

import json
import random
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from backend.config import now_utc, settings
from backend.database import get_db
from backend.deps import get_current_session_and_user, get_current_user
from backend.ledger import write_audit_log
from backend.models import (
    Account,
    DepositContract,
    EnterpriseMember,
    Hold,
    Loan,
    LoginHistory,
    MockInboxMessage,
    User,
    UserSession,
    gen_id,
)
from backend.security import (
    generate_token,
    hash_password,
    hash_token,
    login_rate_limiter,
    mask_email,
    mask_id_no,
    mask_phone,
    verify_password,
)

router = APIRouter(prefix="/api/v1/auth", tags=["Auth & User Center"])


class RegisterReq(BaseModel):
    username: str = Field(..., min_length=3, max_length=40)
    email: str = Field(..., min_length=5, max_length=120)
    phone: str = Field(..., min_length=6, max_length=24)
    full_name: str = Field(..., min_length=1, max_length=80)
    password: str = Field(..., min_length=8, max_length=64)
    verify_code: Optional[str] = None


class LoginReq(BaseModel):
    identifier: str  # username or email
    password: str
    device_name: str = "Web Browser"
    two_factor_code: Optional[str] = None


class SendCodeReq(BaseModel):
    recipient: str
    channel: str = "SMS"  # SMS, EMAIL
    purpose: str = "REGISTER"  # REGISTER, PASSWORD_RESET, LOGIN_2FA


class ResetPasswordReq(BaseModel):
    identifier: str
    code: str
    new_password: str = Field(..., min_length=8, max_length=64)


class UpdateProfileReq(BaseModel):
    full_name: Optional[str] = None
    phone: Optional[str] = None
    avatar_color: Optional[str] = None
    preferred_locale: Optional[str] = None
    preferred_theme: Optional[str] = None
    risk_level: Optional[str] = None
    two_factor_enabled: Optional[bool] = None
    dashboard_prefs: Optional[dict] = None


class KycSubmitReq(BaseModel):
    sim_id_no: str = Field(..., min_length=8, max_length=24)
    full_name: str = Field(..., min_length=1, max_length=80)


def _serialize_user(db: Session, user: User) -> dict:
    ent_mems = db.execute(
        select(EnterpriseMember).where(EnterpriseMember.user_id == user.id, EnterpriseMember.status == "ACTIVE")
    ).scalars().all()
    try:
        prefs = json.loads(user.dashboard_prefs_json or "{}")
    except Exception:
        prefs = {}
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "email_masked": mask_email(user.email),
        "phone": user.phone,
        "phone_masked": mask_phone(user.phone),
        "full_name": user.full_name,
        "role": user.role,
        "status": user.status,
        "avatar_color": user.avatar_color,
        "avatar_initials": user.avatar_initials,
        "kyc_status": user.kyc_status,
        "kyc_id_masked": user.kyc_id_masked,
        "two_factor_enabled": user.two_factor_enabled,
        "preferred_locale": user.preferred_locale,
        "preferred_theme": user.preferred_theme,
        "risk_level": user.risk_level,
        "points_balance": user.points_balance,
        "dashboard_prefs": prefs,
        "enterprises": [
            {"enterprise_id": m.enterprise_id, "corp_role": m.corp_role, "daily_limit_minor": m.daily_limit_minor}
            for m in ent_mems
        ],
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


def _issue_session(db: Session, user: User, device_name: str, request: Request, response: Response) -> tuple[str, UserSession]:
    raw_token = generate_token(32)
    sess = UserSession(
        id=gen_id("ses_"),
        user_id=user.id,
        token_hash=hash_token(raw_token),
        device_name=device_name or "Web Browser",
        user_agent=(request.headers.get("user-agent") or "")[:240],
        ip_address=request.client.host if request.client else "127.0.0.1",
        expires_at=now_utc() + timedelta(days=7),
        last_active_at=now_utc(),
        created_at=now_utc(),
    )
    db.add(sess)
    db.flush()
    response.set_cookie(
        key="aurora_session",
        value=raw_token,
        httponly=True,
        samesite="lax",
        max_age=7 * 86400,
    )
    return raw_token, sess


@router.post("/send-code")
def send_verification_code(req: SendCodeReq, db: Session = Depends(get_db)):
    code = f"{random.SystemRandom().randint(100000, 999999)}"
    msg = MockInboxMessage(
        id=gen_id("msg_"),
        recipient=req.recipient.strip(),
        channel=req.channel.upper(),
        purpose=req.purpose.upper(),
        code=code,
        subject=f"【极光银行模拟验证码】{req.purpose}",
        body=f"您的极光银行（模拟环境）验证码为 {code}，10 分钟内有效。请勿泄露给他人。",
        expires_at=now_utc() + timedelta(minutes=10),
        created_at=now_utc(),
    )
    db.add(msg)
    db.commit()
    return {
        "sent": True,
        "message": "模拟验证码已发送至开发模拟收件箱",
        "mock_inbox_available": settings.enable_mock_inbox,
        "dev_code_hint": code if settings.enable_mock_inbox else None,
    }


@router.post("/register")
def register(req: RegisterReq, request: Request, response: Response, db: Session = Depends(get_db)):
    if db.execute(select(User).where((User.username == req.username) | (User.email == req.email))).scalar_one_or_none():
        raise HTTPException(status_code=409, detail={"code": "USER_EXISTS", "message": "用户名或邮箱已被注册"})

    if req.verify_code:
        msg = db.execute(
            select(MockInboxMessage)
            .where(
                MockInboxMessage.purpose == "REGISTER",
                MockInboxMessage.code == req.verify_code,
                MockInboxMessage.consumed_at.is_(None),
            )
            .order_by(desc(MockInboxMessage.created_at))
        ).scalars().first()
        if not msg:
            raise HTTPException(status_code=400, detail={"code": "INVALID_CODE", "message": "验证码无效或已使用"})
        msg.consumed_at = now_utc()

    initials = req.full_name[:2].upper() if req.full_name.isascii() else req.full_name[:1]
    user = User(
        id=gen_id("usr_"),
        username=req.username.strip(),
        email=req.email.strip().lower(),
        phone=req.phone.strip(),
        full_name=req.full_name.strip(),
        password_hash=hash_password(req.password),
        role="PERSONAL",
        status="ACTIVE",
        avatar_initials=initials,
        kyc_status="UNVERIFIED",
        created_at=now_utc(),
    )
    db.add(user)
    db.flush()

    # Open an initial zero-balance CNY checking account for the new user
    acc_no = f"62284899{random.SystemRandom().randint(10000000, 99999999)}"
    acc = Account(
        id=gen_id("acc_"),
        account_no=acc_no,
        owner_user_id=user.id,
        account_type="CHECKING",
        normal_side="CREDIT",
        currency="CNY",
        alias="极光活期默认户",
        status="ACTIVE",
        ledger_balance_minor=0,
        held_amount_minor=0,
        created_at=now_utc(),
    )
    db.add(acc)
    token, sess = _issue_session(db, user, "Registration Web", request, response)
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="USER_REGISTER",
        target_type="USER", target_id=user.id, reason="新用户自助注册",
        ip_address=request.client.host if request.client else "127.0.0.1",
    )
    db.commit()
    return {
        "token": token,
        "session_id": sess.id,
        "user": _serialize_user(db, user),
        "default_account_id": acc.id,
    }


@router.post("/login")
def login(req: LoginReq, request: Request, response: Response, db: Session = Depends(get_db)):
    ip = request.client.host if request.client else "127.0.0.1"
    ok, retry_after = login_rate_limiter.check_and_record(f"{ip}:{req.identifier.lower()}")
    if not ok:
        raise HTTPException(
            status_code=429,
            detail={"code": "RATE_LIMITED", "message": f"登录尝试过于频繁，请在 {retry_after} 秒后重试"},
        )

    ident = req.identifier.strip()
    user = db.execute(select(User).where((User.username == ident) | (User.email == ident.lower()))).scalar_one_or_none()
    if user is None or not verify_password(req.password, user.password_hash):
        db.add(LoginHistory(
            user_id=user.id if user else None, identifier=ident, success=False,
            ip_address=ip, device_name=req.device_name, failure_reason="用户名或密码错误",
            created_at=now_utc(),
        ))
        db.commit()
        raise HTTPException(status_code=401, detail={"code": "INVALID_CREDENTIALS", "message": "账号或密码错误"})

    if user.status != "ACTIVE":
        raise HTTPException(status_code=403, detail={"code": "ACCOUNT_INACTIVE", "message": f"账户当前状态：{user.status}"})

    if user.two_factor_enabled:
        if not req.two_factor_code:
            # Generate simulated 2FA code to mock inbox
            code = f"{random.SystemRandom().randint(100000, 999999)}"
            db.add(MockInboxMessage(
                id=gen_id("msg_"), user_id=user.id, recipient=user.email, channel="EMAIL",
                purpose="LOGIN_2FA", code=code, subject="【极光银行】双因素登录验证码",
                body=f"您正在登录极光银行，模拟双因素验证码为：{code}（5分钟内有效）。",
                expires_at=now_utc() + timedelta(minutes=5), created_at=now_utc(),
            ))
            db.commit()
            return {
                "requires_2fa": True,
                "message": "已发送双因素验证码至模拟收件箱，请输入验证码完成登录",
                "dev_code_hint": code if settings.enable_mock_inbox else None,
            }
        # Accept either generated code or demo TOTP 888888 in non-preview dev mode
        valid_msg = db.execute(
            select(MockInboxMessage)
            .where(
                MockInboxMessage.user_id == user.id,
                MockInboxMessage.purpose == "LOGIN_2FA",
                MockInboxMessage.code == req.two_factor_code,
                MockInboxMessage.consumed_at.is_(None),
            )
            .order_by(desc(MockInboxMessage.created_at))
        ).scalars().first()
        if valid_msg:
            valid_msg.consumed_at = now_utc()
        elif not (settings.enable_mock_inbox and req.two_factor_code == "888888"):
            raise HTTPException(status_code=401, detail={"code": "INVALID_2FA", "message": "双因素验证码错误或已过期"})

    login_rate_limiter.reset(f"{ip}:{req.identifier.lower()}")
    token, sess = _issue_session(db, user, req.device_name, request, response)
    db.add(LoginHistory(
        user_id=user.id, identifier=ident, success=True, ip_address=ip,
        device_name=req.device_name, created_at=now_utc(),
    ))
    db.commit()
    return {
        "requires_2fa": False,
        "token": token,
        "session_id": sess.id,
        "user": _serialize_user(db, user),
    }


@router.get("/demo-roles")
def list_demo_roles():
    """Return local sandbox role accounts (disabled for admin in public preview)."""
    if settings.is_public_preview:
        return {"preview_mode": True, "roles": []}
    return {
        "preview_mode": False,
        "default_password_hint": "Aurora@2026（仅本地开发沙盒）",
        "roles": [
            {"key": "alice", "username": "alice", "label_zh": "个人付款人 · 林知行", "label_en": "Personal Payer (Alice)", "role": "PERSONAL", "scene": "活期/多币种/信用卡/投资/理财完整体验"},
            {"key": "bob", "username": "bob", "label_zh": "个人收款人 · 陈明远", "label_en": "Personal Payee (Bob)", "role": "PERSONAL", "scene": "收款核验、联名户成员、防越权测试"},
            {"key": "corp_maker", "username": "corp_maker", "label_zh": "企业经办人 · 周经办", "label_en": "Corporate Maker", "role": "CORP_USER", "scene": "星河智算工资单 CSV 导入与错误行修正"},
            {"key": "corp_l1", "username": "corp_l1", "label_zh": "企业一级审批 · 吴复核", "label_en": "Corp Approver L1", "role": "CORP_USER", "scene": "逐笔复核工资批次与审批退回/通过"},
            {"key": "corp_l2", "username": "corp_l2", "label_zh": "企业二级审批 · 郑总监", "label_en": "Corp Approver L2", "role": "CORP_USER", "scene": "超5万元大额付款复核与司库报表"},
            {"key": "admin", "username": "admin", "label_zh": "运营管理员 · 苏运营", "label_en": "Operations Admin", "role": "ADMIN", "scene": "异常交易全链路追溯、调账审批与CMS"},
            {"key": "auditor", "username": "auditor", "label_zh": "只读审计员 · 何审计", "label_en": "Read-Only Auditor", "role": "AUDITOR", "scene": "复式对账核验与不可篡改审计日志查阅"},
        ],
    }


@router.post("/reset-password")
def reset_password(req: ResetPasswordReq, db: Session = Depends(get_db)):
    ident = req.identifier.strip()
    user = db.execute(select(User).where((User.username == ident) | (User.email == ident.lower()) | (User.phone == ident))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail={"code": "USER_NOT_FOUND", "message": "未找到对应账号"})
    msg = db.execute(
        select(MockInboxMessage)
        .where(
            MockInboxMessage.purpose == "PASSWORD_RESET",
            MockInboxMessage.code == req.code,
            MockInboxMessage.consumed_at.is_(None),
        )
        .order_by(desc(MockInboxMessage.created_at))
    ).scalars().first()
    if not msg:
        raise HTTPException(status_code=400, detail={"code": "INVALID_CODE", "message": "重置验证码无效或已过期"})
    msg.consumed_at = now_utc()
    user.password_hash = hash_password(req.new_password)
    # Revoke all existing sessions on password reset for security
    now = now_utc()
    for s in db.execute(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))).scalars().all():
        s.revoked_at = now
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="PASSWORD_RESET",
        target_type="USER", target_id=user.id, reason="用户通过模拟验证码重置密码",
    )
    db.commit()
    return {"reset": True, "message": "密码已重置，所有旧会话已撤销，请重新登录"}


@router.post("/logout")
def logout(
    response: Response,
    ctx: tuple[UserSession, User] = Depends(get_current_session_and_user),
    db: Session = Depends(get_db),
):
    sess, _user = ctx
    sess.revoked_at = now_utc()
    db.commit()
    response.delete_cookie("aurora_session")
    return {"logged_out": True}


@router.get("/me")
def get_me(ctx: tuple[UserSession, User] = Depends(get_current_session_and_user), db: Session = Depends(get_db)):
    sess, user = ctx
    return {"session_id": sess.id, "user": _serialize_user(db, user)}


@router.patch("/me")
def update_profile(req: UpdateProfileReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if req.full_name is not None:
        user.full_name = req.full_name.strip()
    if req.phone is not None:
        user.phone = req.phone.strip()
    if req.avatar_color is not None:
        user.avatar_color = req.avatar_color.strip()
    if req.preferred_locale in ("zh-CN", "en-US"):
        user.preferred_locale = req.preferred_locale
    if req.preferred_theme in ("system", "light", "dark"):
        user.preferred_theme = req.preferred_theme
    if req.risk_level in ("CONSERVATIVE", "BALANCED", "GROWTH"):
        user.risk_level = req.risk_level
    if req.two_factor_enabled is not None:
        user.two_factor_enabled = req.two_factor_enabled
    if req.dashboard_prefs is not None:
        user.dashboard_prefs_json = json.dumps(req.dashboard_prefs, ensure_ascii=False)
    db.commit()
    return {"user": _serialize_user(db, user)}


@router.post("/kyc")
def submit_kyc(req: KycSubmitReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user.full_name = req.full_name.strip()
    user.kyc_id_masked = mask_id_no(req.sim_id_no.strip())
    user.kyc_status = "VERIFIED"
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="SIM_KYC_VERIFIED",
        target_type="USER", target_id=user.id, reason="模拟身份认证通过（非真实证件）",
    )
    db.commit()
    return {"kyc_status": user.kyc_status, "kyc_id_masked": user.kyc_id_masked}


@router.get("/sessions")
def list_sessions(ctx: tuple[UserSession, User] = Depends(get_current_session_and_user), db: Session = Depends(get_db)):
    cur_sess, user = ctx
    rows = db.execute(
        select(UserSession).where(UserSession.user_id == user.id).order_by(desc(UserSession.created_at)).limit(30)
    ).scalars().all()
    return {
        "current_session_id": cur_sess.id,
        "sessions": [
            {
                "id": s.id,
                "device_name": s.device_name,
                "ip_address": s.ip_address,
                "is_current": s.id == cur_sess.id,
                "active": s.revoked_at is None and (s.expires_at.replace(tzinfo=now_utc().tzinfo) if s.expires_at.tzinfo is None else s.expires_at) > now_utc(),
                "revoked_at": s.revoked_at.isoformat() if s.revoked_at else None,
                "last_active_at": s.last_active_at.isoformat() if s.last_active_at else None,
                "created_at": s.created_at.isoformat() if s.created_at else None,
            }
            for s in rows
        ],
    }


@router.post("/sessions/{session_id}/revoke")
def revoke_session(session_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    s = db.execute(select(UserSession).where(UserSession.id == session_id, UserSession.user_id == user.id)).scalar_one_or_none()
    if not s:
        raise HTTPException(status_code=404, detail={"code": "SESSION_NOT_FOUND", "message": "会话不存在"})
    s.revoked_at = now_utc()
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="SESSION_REVOKE",
        target_type="SESSION", target_id=s.id, reason="用户主动撤销设备会话",
    )
    db.commit()
    return {"revoked": True, "session_id": s.id}


@router.get("/login-history")
def list_login_history(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(LoginHistory).where(LoginHistory.user_id == user.id).order_by(desc(LoginHistory.created_at)).limit(30)
    ).scalars().all()
    return {
        "items": [
            {
                "id": r.id,
                "identifier": r.identifier,
                "success": r.success,
                "ip_address": r.ip_address,
                "device_name": r.device_name,
                "failure_reason": r.failure_reason,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }


@router.get("/closure-check")
def check_user_closure(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Pre-check balance, liabilities, holds, active deposits, and active loans before closing profile."""
    accs = db.execute(select(Account).where(Account.owner_user_id == user.id, Account.status != "CLOSED")).scalars().all()
    blockers: list[dict] = []
    for a in accs:
        if a.account_type == "CREDIT_CARD" and a.ledger_balance_minor > 0:
            blockers.append({"type": "CREDIT_DEBT", "account_id": a.id, "message": f"信用卡「{a.alias}」尚有未还欠款 {a.ledger_balance_minor / 100:.2f} {a.currency}，请先结清还款。"})
        elif a.account_type != "CREDIT_CARD" and a.ledger_balance_minor > 0:
            blockers.append({"type": "NONZERO_BALANCE", "account_id": a.id, "message": f"账户「{a.alias}」尚有余额 {a.ledger_balance_minor / 100:.2f} {a.currency}，请先全部转出。"})
        if a.held_amount_minor > 0:
            blockers.append({"type": "ACTIVE_HOLD", "account_id": a.id, "message": f"账户「{a.alias}」存在冻结资金 {a.held_amount_minor / 100:.2f} {a.currency}，请等待或联系解冻。"})

    active_loans = db.execute(
        select(Loan).where(Loan.user_id == user.id, Loan.status.in_(["PENDING", "APPROVED", "DISBURSED"]), Loan.remaining_principal_minor > 0)
    ).scalars().all()
    for ln in active_loans:
        blockers.append({"type": "ACTIVE_LOAN", "loan_id": ln.id, "message": f"存在未结清贷款（剩余本金 {ln.remaining_principal_minor / 100:.2f} {ln.currency}），请先完成提前还款。"})

    active_deps = db.execute(
        select(DepositContract).where(DepositContract.user_id == user.id, DepositContract.status == "ACTIVE")
    ).scalars().all()
    for dep in active_deps:
        blockers.append({"type": "ACTIVE_DEPOSIT", "deposit_id": dep.id, "message": f"存在未到期定存/存单（本金 {dep.principal_minor / 100:.2f} {dep.currency}），请先提前支取或等待到期。"})

    return {"can_close": len(blockers) == 0, "blockers": blockers}


@router.post("/close-account")
def close_user_account(
    response: Response,
    ctx: tuple[UserSession, User] = Depends(get_current_session_and_user),
    db: Session = Depends(get_db),
):
    sess, user = ctx
    chk = check_user_closure(user, db)
    if not chk["can_close"]:
        raise HTTPException(
            status_code=400,
            detail={"code": "CLOSURE_BLOCKED", "message": "存在未结清余额、负债或业务，暂不可销户", "blockers": chk["blockers"]},
        )
    for a in db.execute(select(Account).where(Account.owner_user_id == user.id)).scalars().all():
        a.status = "CLOSED"
    user.status = "CLOSED"
    now = now_utc()
    for s in db.execute(select(UserSession).where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))).scalars().all():
        s.revoked_at = now
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="USER_CLOSE_ACCOUNT",
        target_type="USER", target_id=user.id, reason="用户通过前置核验后完成销户",
    )
    db.commit()
    response.delete_cookie("aurora_session")
    return {"closed": True}


@router.get("/mock-inbox")
def get_mock_inbox(recipient: Optional[str] = None, db: Session = Depends(get_db)):
    """Dev-only simulated SMS/Email inbox for testing OTP, 2FA, and transfer verifications."""
    if not settings.enable_mock_inbox:
        raise HTTPException(status_code=403, detail={"code": "MOCK_INBOX_DISABLED", "message": "当前环境已禁用模拟收件箱"})
    q = select(MockInboxMessage).order_by(desc(MockInboxMessage.created_at)).limit(30)
    if recipient:
        q = q.where(MockInboxMessage.recipient.ilike(f"%{recipient}%"))
    rows = db.execute(q).scalars().all()
    return {
        "items": [
            {
                "id": m.id,
                "recipient": m.recipient,
                "channel": m.channel,
                "purpose": m.purpose,
                "code": m.code,
                "subject": m.subject,
                "body": m.body,
                "consumed": m.consumed_at is not None,
                "expires_at": m.expires_at.isoformat() if m.expires_at else None,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in rows
        ]
    }
