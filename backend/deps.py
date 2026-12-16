from __future__ import annotations

from typing import Optional

from fastapi import Cookie, Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import now_utc
from backend.database import get_db
from backend.models import Account, AccountMember, EnterpriseMember, User, UserSession
from backend.security import hash_token


def extract_bearer_token(
    authorization: Optional[str] = Header(default=None),
    aurora_session: Optional[str] = Cookie(default=None),
) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    if aurora_session:
        return aurora_session.strip()
    return None


def get_current_session_and_user(
    request: Request,
    token: Optional[str] = Depends(extract_bearer_token),
    db: Session = Depends(get_db),
) -> tuple[UserSession, User]:
    if not token:
        raise HTTPException(status_code=401, detail={"code": "UNAUTHORIZED", "message": "请先登录极光银行"})
    th = hash_token(token)
    sess = db.execute(select(UserSession).where(UserSession.token_hash == th)).scalar_one_or_none()
    if sess is None or sess.revoked_at is not None:
        raise HTTPException(status_code=401, detail={"code": "SESSION_REVOKED", "message": "会话已失效或被撤销，请重新登录"})
    now = now_utc()
    exp = sess.expires_at
    if exp.tzinfo is None:
        from datetime import timezone
        exp = exp.replace(tzinfo=timezone.utc)
    if exp <= now:
        raise HTTPException(status_code=401, detail={"code": "SESSION_EXPIRED", "message": "登录会话已过期，请重新登录"})
    user = db.execute(select(User).where(User.id == sess.user_id)).scalar_one_or_none()
    if user is None or user.status == "CLOSED":
        raise HTTPException(status_code=401, detail={"code": "USER_INVALID", "message": "用户不可用"})
    if user.status == "FROZEN":
        raise HTTPException(status_code=403, detail={"code": "USER_FROZEN", "message": "账户已被冻结，请联系运营客服"})
    sess.last_active_at = now
    db.commit()
    return sess, user


def get_current_user(ctx: tuple[UserSession, User] = Depends(get_current_session_and_user)) -> User:
    return ctx[1]


def get_optional_user(
    token: Optional[str] = Depends(extract_bearer_token),
    db: Session = Depends(get_db),
) -> Optional[User]:
    if not token:
        return None
    th = hash_token(token)
    sess = db.execute(select(UserSession).where(UserSession.token_hash == th)).scalar_one_or_none()
    if sess is None or sess.revoked_at is not None:
        return None
    now = now_utc()
    exp = sess.expires_at
    if exp.tzinfo is None:
        from datetime import timezone
        exp = exp.replace(tzinfo=timezone.utc)
    if exp <= now:
        return None
    user = db.execute(select(User).where(User.id == sess.user_id)).scalar_one_or_none()
    if user is None or user.status != "ACTIVE":
        return None
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "ADMIN":
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "仅运营管理员可执行该操作"})
    return user


def require_admin_or_auditor(user: User = Depends(get_current_user)) -> User:
    if user.role not in ("ADMIN", "AUDITOR"):
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "无权访问运营后台"})
    return user


def check_account_access(
    db: Session,
    user: User,
    account: Account,
    *,
    require_transact: bool = False,
) -> None:
    """Strictly enforce personal, joint, enterprise, and admin/auditor object ownership boundaries."""
    if user.role in ("ADMIN", "AUDITOR"):
        if require_transact and user.role == "AUDITOR":
            raise HTTPException(status_code=403, detail={"code": "AUDITOR_READONLY", "message": "只读审计员禁止发起动账操作"})
        return

    if account.is_system:
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "无权访问内部总账科目"})

    # Enterprise account
    if account.enterprise_id:
        mem = db.execute(
            select(EnterpriseMember).where(
                EnterpriseMember.enterprise_id == account.enterprise_id,
                EnterpriseMember.user_id == user.id,
                EnterpriseMember.status == "ACTIVE",
            )
        ).scalar_one_or_none()
        if mem is None:
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "无权访问非所属企业账户"})
        if require_transact and mem.corp_role == "VIEWER":
            raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "企业只读成员无动账权限"})
        return

    # Personal owner
    if account.owner_user_id == user.id:
        return

    # Joint account member
    if account.account_type == "JOINT":
        jm = db.execute(
            select(AccountMember).where(
                AccountMember.account_id == account.id,
                AccountMember.user_id == user.id,
            )
        ).scalar_one_or_none()
        if jm is not None:
            if require_transact and jm.permission == "VIEW_ONLY":
                raise HTTPException(status_code=403, detail={"code": "JOINT_VIEW_ONLY", "message": "联名账户仅查看权限不可动账"})
            return

    raise HTTPException(status_code=403, detail={"code": "FORBIDDEN", "message": "无权访问非本人账户及流水数据"})
