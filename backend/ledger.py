from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.config import now_utc
from backend.models import (
    Account,
    AuditLog,
    Hold,
    IdempotencyRecord,
    LedgerEntry,
    LedgerJournal,
    gen_id,
)


SUPPORTED_CURRENCIES = ("CNY", "USD", "EUR", "HKD", "GBP", "JPY")

SYSTEM_GL_DEFS: dict[str, tuple[str, str]] = {
    "SYS_INITIAL_EQUITY": ("DEBIT", "系统初始资本科目"),
    "SYS_FEE_INCOME": ("CREDIT", "手续费收入科目"),
    "SYS_INTEREST_INCOME": ("CREDIT", "利息收入科目"),
    "SYS_INTEREST_EXPENSE": ("DEBIT", "利息支出科目"),
    "SYS_FX_CLEARING": ("DEBIT", "外汇清算科目"),
    "SYS_FX_ROUNDING": ("CREDIT", "汇兑舍入损益科目"),
    "SYS_INTERBANK_CLEARING": ("CREDIT", "模拟跨行清算科目"),
    "SYS_CARD_SETTLEMENT": ("CREDIT", "银行卡商户清算科目"),
    "SYS_UTILITY_CLEARING": ("CREDIT", "生活缴费清算科目"),
    "SYS_LOAN_PRINCIPAL": ("DEBIT", "贷款本金应收科目"),
    "SYS_WEALTH_CLEARING": ("CREDIT", "模拟财富托管清算科目"),
    "SYS_ADJUSTMENT_CLEARING": ("DEBIT", "运营调账过渡科目"),
}


class LedgerError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400, detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.detail = detail or {}


def parse_amount_to_minor(value: str | int | Decimal) -> int:
    """Convert decimal currency string/Decimal to exact minor units (cents). Rejects binary float."""
    if isinstance(value, float):
        raise LedgerError("FLOAT_PROHIBITED", "禁止使用二进制浮点数表示金额，请传入字符串或整数分")
    if isinstance(value, int):
        if value <= 0:
            raise LedgerError("INVALID_AMOUNT", "金额必须大于 0")
        return value
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise LedgerError("INVALID_AMOUNT", f"无效金额格式: {value}")
    if not dec.is_finite() or dec <= 0:
        raise LedgerError("INVALID_AMOUNT", "金额必须为大于 0 的有限数值")
    # Ensure at most 2 decimal places
    scaled = dec * Decimal("100")
    if scaled != scaled.to_integral_value():
        raise LedgerError("INVALID_PRECISION", "金额最多支持两位小数（分）")
    return int(scaled)


def format_minor(amount_minor: int, currency: str = "CNY") -> str:
    sign = "-" if amount_minor < 0 else ""
    abs_val = abs(amount_minor)
    major = abs_val // 100
    minor = abs_val % 100
    return f"{sign}{major:,}.{minor:02d}"


def decimal_minor_to_str(amount_minor: int) -> str:
    sign = "-" if amount_minor < 0 else ""
    abs_val = abs(amount_minor)
    return f"{sign}{abs_val // 100}.{abs_val % 100:02d}"


def generate_biz_no(prefix: str = "TX") -> str:
    ts = now_utc().strftime("%Y%m%d%H%M%S")
    rand = uuid.uuid4().hex[:8].upper()
    return f"{prefix}{ts}{rand}"


def ensure_system_gl_accounts(db: Session, currencies: tuple[str, ...] = SUPPORTED_CURRENCIES) -> dict[str, Account]:
    """Ensure all double-entry system GL accounts exist for supported currencies."""
    existing = {
        a.system_code: a
        for a in db.execute(select(Account).where(Account.is_system == True)).scalars().all()
        if a.system_code
    }
    created = False
    for ccy in currencies:
        for code, (normal_side, label) in SYSTEM_GL_DEFS.items():
            sys_code = f"{code}:{ccy}"
            if sys_code not in existing:
                acc = Account(
                    id=gen_id("gl_"),
                    account_no=f"GL-{code[4:10]}-{ccy}-{uuid.uuid4().hex[:6].upper()}",
                    owner_user_id=None,
                    enterprise_id=None,
                    is_system=True,
                    system_code=sys_code,
                    account_type="SYSTEM_GL",
                    normal_side=normal_side,
                    currency=ccy,
                    alias=f"{label} ({ccy})",
                    status="ACTIVE",
                    ledger_balance_minor=0,
                    held_amount_minor=0,
                    credit_limit_minor=0,
                    daily_transfer_limit_minor=0,
                )
                db.add(acc)
                existing[sys_code] = acc
                created = True
    if created:
        db.flush()
    return existing


def get_system_gl_account(db: Session, gl_name: str, currency: str) -> Account:
    sys_code = f"{gl_name}:{currency}"
    acc = db.execute(select(Account).where(Account.system_code == sys_code)).scalar_one_or_none()
    if acc is None:
        accs = ensure_system_gl_accounts(db, (currency,))
        acc = accs[sys_code]
    return acc


@dataclass
class EntrySpec:
    account_id: str
    direction: str  # "DEBIT" or "CREDIT"
    amount_minor: int
    currency: str
    counterparty_account_id: str | None = None
    counterparty_name: str = ""
    category_code: str = "OTHER"
    is_internal_transfer: bool = False
    is_cc_repayment: bool = False
    is_refund: bool = False
    related_entry_id: str | None = None
    tags: list[str] | None = None
    memo: str = ""


def post_journal(
    db: Session,
    *,
    biz_no: str,
    journal_type: str,
    description: str,
    entries: list[EntrySpec],
    created_by: str,
    enterprise_id: str | None = None,
    meta: dict[str, Any] | None = None,
    posted_at: datetime | None = None,
    reversal_of_journal_id: str | None = None,
    allow_frozen_accounts: bool = False,
    skip_balance_check: bool = False,
    fault_hook: Callable[[int], None] | None = None,
) -> tuple[LedgerJournal, list[LedgerEntry]]:
    """
    Post an immutable double-entry journal inside an active atomic transaction.
    Enforces:
      1. Positive integer minor units on every leg.
      2. Exact DEBIT == CREDIT balance per currency.
      3. Sufficient available balance on customer debits / credit card limits.
      4. Active account check (unless explicitly allowed for reversals/adjustments).
      5. Balance snapshot recorded on every entry.
    """
    if not entries:
        raise LedgerError("EMPTY_JOURNAL", "凭证分录不能为空")

    # 1. Verify positive integers and per-currency balance
    totals_by_ccy: dict[str, dict[str, int]] = {}
    for spec in entries:
        if not isinstance(spec.amount_minor, int) or spec.amount_minor <= 0:
            raise LedgerError("INVALID_ENTRY_AMOUNT", "每笔分录金额必须为正整数（最小货币单位）")
        if spec.direction not in ("DEBIT", "CREDIT"):
            raise LedgerError("INVALID_DIRECTION", f"非法借贷方向: {spec.direction}")
        bucket = totals_by_ccy.setdefault(spec.currency, {"DEBIT": 0, "CREDIT": 0})
        bucket[spec.direction] += spec.amount_minor

    for ccy, totals in totals_by_ccy.items():
        if totals["DEBIT"] != totals["CREDIT"]:
            raise LedgerError(
                "UNBALANCED_JOURNAL",
                f"复式记账不平 ({ccy}): 借方 {totals['DEBIT']} != 贷方 {totals['CREDIT']}",
                status_code=500,
            )

    # 2. Fetch and validate all referenced accounts
    account_ids = sorted({e.account_id for e in entries})
    accounts_map = {
        a.id: a
        for a in db.execute(select(Account).where(Account.id.in_(account_ids))).scalars().all()
    }
    if len(accounts_map) != len(account_ids):
        raise LedgerError("ACCOUNT_NOT_FOUND", "分录引用了不存在的账户", status_code=404)

    for spec in entries:
        acc = accounts_map[spec.account_id]
        if acc.currency != spec.currency:
            raise LedgerError("CURRENCY_MISMATCH", f"账户 {acc.account_no} 币种 {acc.currency} 与分录币种 {spec.currency} 不一致")
        if not acc.is_system and not allow_frozen_accounts:
            if acc.status == "CLOSED":
                raise LedgerError("ACCOUNT_CLOSED", f"账户 {acc.account_no} 已销户，无法记账")
            if acc.status == "FROZEN":
                raise LedgerError("ACCOUNT_FROZEN", f"账户 {acc.account_no} 已冻结，无法操作（原因：{acc.freeze_reason or '风控冻结'}）")

    # 3. Pre-check net balance impact per non-system account
    if not skip_balance_check:
        net_delta: dict[str, int] = {}
        for spec in entries:
            acc = accounts_map[spec.account_id]
            if acc.is_system:
                continue
            if acc.normal_side == "CREDIT":
                delta = spec.amount_minor if spec.direction == "CREDIT" else -spec.amount_minor
            else:
                delta = spec.amount_minor if spec.direction == "DEBIT" else -spec.amount_minor
            net_delta[acc.id] = net_delta.get(acc.id, 0) + delta

        for acc_id, delta in net_delta.items():
            acc = accounts_map[acc_id]
            if acc.account_type == "CREDIT_CARD":
                # DEBIT increases debt (delta > 0)
                if delta > 0 and acc.available_balance_minor < delta:
                    raise LedgerError(
                        "CREDIT_LIMIT_EXCEEDED",
                        f"信用卡可用额度不足：可用 {format_minor(acc.available_balance_minor)} {acc.currency}",
                    )
            else:
                # Deposit account: DEBIT decreases balance (delta < 0)
                if delta < 0 and acc.available_balance_minor < (-delta):
                    raise LedgerError(
                        "INSUFFICIENT_FUNDS",
                        f"可用余额不足：账户 {acc.alias} 可用 {format_minor(acc.available_balance_minor)} {acc.currency}，需支出 {format_minor(-delta)} {acc.currency}",
                    )

    ts = posted_at or now_utc()
    journal = LedgerJournal(
        id=gen_id("jrn_"),
        biz_no=biz_no,
        journal_type=journal_type,
        description=description,
        status="POSTED",
        reversal_of_journal_id=reversal_of_journal_id,
        created_by=created_by,
        enterprise_id=enterprise_id,
        meta_json=json.dumps(meta or {}, ensure_ascii=False),
        posted_at=ts,
    )
    db.add(journal)
    db.flush()

    created_entries: list[LedgerEntry] = []
    for idx, spec in enumerate(entries):
        if fault_hook is not None:
            fault_hook(idx)
        acc = accounts_map[spec.account_id]
        if acc.normal_side == "CREDIT":
            delta = spec.amount_minor if spec.direction == "CREDIT" else -spec.amount_minor
        else:
            delta = spec.amount_minor if spec.direction == "DEBIT" else -spec.amount_minor

        acc.ledger_balance_minor += delta
        acc.version += 1

        le = LedgerEntry(
            id=gen_id("ent_"),
            journal_id=journal.id,
            account_id=acc.id,
            direction=spec.direction,
            amount_minor=spec.amount_minor,
            currency=spec.currency,
            balance_after_minor=acc.ledger_balance_minor,
            counterparty_account_id=spec.counterparty_account_id,
            counterparty_name=spec.counterparty_name,
            category_code=spec.category_code,
            is_internal_transfer=spec.is_internal_transfer,
            is_cc_repayment=spec.is_cc_repayment,
            is_refund=spec.is_refund,
            related_entry_id=spec.related_entry_id,
            tags_json=json.dumps(spec.tags or [], ensure_ascii=False),
            memo=spec.memo,
            posted_at=ts,
        )
        db.add(le)
        created_entries.append(le)

    db.flush()
    return journal, created_entries


def reverse_journal(
    db: Session,
    *,
    original_journal_id: str,
    actor_user_id: str,
    reason: str,
    biz_no: str | None = None,
) -> tuple[LedgerJournal, list[LedgerEntry]]:
    """
    Create an immutable reversal journal mirroring all entries of original_journal_id.
    Prevents double reversal.
    """
    orig = db.execute(select(LedgerJournal).where(LedgerJournal.id == original_journal_id)).scalar_one_or_none()
    if orig is None:
        raise LedgerError("JOURNAL_NOT_FOUND", "原账务凭证不存在", status_code=404)
    if orig.reversed_by_journal_id is not None:
        raise LedgerError("ALREADY_REVERSED", "该交易已全额冲正，禁止重复冲正退款", status_code=409)
    if orig.reversal_of_journal_id is not None:
        raise LedgerError("CANNOT_REVERSE_REVERSAL", "冲正凭证不可再次冲正", status_code=400)

    orig_entries = db.execute(
        select(LedgerEntry).where(LedgerEntry.journal_id == orig.id).order_by(LedgerEntry.id)
    ).scalars().all()
    if not orig_entries:
        raise LedgerError("EMPTY_ORIGINAL", "原凭证无分录", status_code=500)

    mirror_specs: list[EntrySpec] = []
    for e in orig_entries:
        mirror_dir = "CREDIT" if e.direction == "DEBIT" else "DEBIT"
        mirror_specs.append(
            EntrySpec(
                account_id=e.account_id,
                direction=mirror_dir,
                amount_minor=e.amount_minor,
                currency=e.currency,
                counterparty_account_id=e.counterparty_account_id,
                counterparty_name=e.counterparty_name,
                category_code=e.category_code,
                is_internal_transfer=e.is_internal_transfer,
                is_cc_repayment=e.is_cc_repayment,
                is_refund=True,
                related_entry_id=e.id,
                memo=f"冲正原凭证 {orig.biz_no}：{reason}",
            )
        )

    rev_biz_no = biz_no or generate_biz_no("REV")
    rev_journal, rev_entries = post_journal(
        db,
        biz_no=rev_biz_no,
        journal_type="REVERSAL",
        description=f"全额冲正 {orig.biz_no} - {reason}",
        entries=mirror_specs,
        created_by=actor_user_id,
        enterprise_id=orig.enterprise_id,
        meta={"reversal_of_biz_no": orig.biz_no, "reason": reason},
        reversal_of_journal_id=orig.id,
        allow_frozen_accounts=True,
        skip_balance_check=False,
    )
    orig.reversed_by_journal_id = rev_journal.id
    db.flush()
    return rev_journal, rev_entries


def create_hold(
    db: Session,
    *,
    account: Account,
    amount_minor: int,
    reason: str,
    created_by: str,
    biz_no: str | None = None,
) -> Hold:
    if amount_minor <= 0:
        raise LedgerError("INVALID_HOLD_AMOUNT", "冻结金额必须大于 0")
    if account.available_balance_minor < amount_minor:
        raise LedgerError(
            "INSUFFICIENT_AVAILABLE_FOR_HOLD",
            f"可用余额不足以冻结：可用 {format_minor(account.available_balance_minor)} {account.currency}",
        )
    account.held_amount_minor += amount_minor
    account.version += 1
    h = Hold(
        id=gen_id("hld_"),
        account_id=account.id,
        biz_no=biz_no or generate_biz_no("HLD"),
        amount_minor=amount_minor,
        currency=account.currency,
        reason=reason,
        status="ACTIVE",
        created_by=created_by,
        created_at=now_utc(),
    )
    db.add(h)
    db.flush()
    return h


def release_hold(db: Session, *, hold_id: str, released_by: str) -> Hold:
    hold = db.execute(select(Hold).where(Hold.id == hold_id)).scalar_one_or_none()
    if hold is None:
        raise LedgerError("HOLD_NOT_FOUND", "冻结记录不存在", status_code=404)
    if hold.status != "ACTIVE":
        raise LedgerError("HOLD_NOT_ACTIVE", f"冻结记录当前状态为 {hold.status}，无法解冻")
    acc = db.execute(select(Account).where(Account.id == hold.account_id)).scalar_one()
    acc.held_amount_minor = max(0, acc.held_amount_minor - hold.amount_minor)
    acc.version += 1
    hold.status = "RELEASED"
    hold.released_by = released_by
    hold.released_at = now_utc()
    db.flush()
    return hold


def check_idempotency(
    db: Session,
    *,
    initiator_id: str,
    operation: str,
    idempotency_key: str | None,
    request_hash: str,
) -> tuple[bool, dict[str, Any] | None]:
    """
    Check idempotency record.
    Returns (is_replay, stored_response_dict).
    Raises LedgerError(409) if same key is reused with different payload hash.
    """
    if not idempotency_key:
        return False, None
    rec = db.execute(
        select(IdempotencyRecord).where(
            IdempotencyRecord.initiator_id == initiator_id,
            IdempotencyRecord.operation == operation,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    ).scalar_one_or_none()
    if rec is None:
        return False, None
    if rec.request_hash != request_hash:
        raise LedgerError(
            "IDEMPOTENCY_CONFLICT",
            "幂等键已被其他内容请求使用（参数不一致），已拒绝重复提交",
            status_code=409,
        )
    return True, json.loads(rec.response_json)


def save_idempotency(
    db: Session,
    *,
    initiator_id: str,
    operation: str,
    idempotency_key: str | None,
    request_hash: str,
    response_code: int,
    response_data: dict[str, Any],
    biz_no: str | None = None,
) -> None:
    if not idempotency_key:
        return
    rec = IdempotencyRecord(
        id=gen_id("idm_"),
        initiator_id=initiator_id,
        operation=operation,
        idempotency_key=idempotency_key,
        request_hash=request_hash,
        status="COMPLETED",
        response_code=response_code,
        response_json=json.dumps(response_data, ensure_ascii=False, default=str),
        biz_no=biz_no,
        created_at=now_utc(),
    )
    db.add(rec)
    db.flush()


def write_audit_log(
    db: Session,
    *,
    actor_user_id: str | None,
    actor_role: str,
    action: str,
    target_type: str,
    target_id: str,
    biz_no: str | None = None,
    reason: str = "",
    detail: dict[str, Any] | None = None,
    ip_address: str = "127.0.0.1",
) -> AuditLog:
    log = AuditLog(
        id=gen_id("aud_"),
        actor_user_id=actor_user_id,
        actor_role=actor_role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        biz_no=biz_no,
        reason=reason,
        detail_json=json.dumps(detail or {}, ensure_ascii=False, default=str),
        ip_address=ip_address,
        created_at=now_utc(),
    )
    db.add(log)
    return log


def compute_fx_conversion(
    source_amount_minor: int,
    rate_str: str,
    fee_minor: int = 0,
) -> tuple[int, str]:
    """
    Exact Decimal FX calculation with ROUND_HALF_UP to minor unit (cent).
    Returns (target_amount_minor, rounding_diff_str).
    """
    rate = Decimal(rate_str)
    src = Decimal(source_amount_minor)
    exact_target = src * rate
    rounded_target = int(exact_target.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    diff = exact_target - Decimal(rounded_target)
    return rounded_target, f"{diff:.6f}"


def run_reconciliation(
    db: Session,
    *,
    currency: str | None = None,
    account_id: str | None = None,
    biz_no: str | None = None,
) -> dict[str, Any]:
    """
    Full double-entry reconciliation check:
    1. Global debit == credit per currency.
    2. Every journal debit == credit per currency.
    3. Every account's stored ledger_balance_minor matches sum of its ledger_entries.
    4. Every account's stored held_amount_minor matches sum of its ACTIVE holds.
    5. No non-system deposit account has negative available balance.
    """
    errors: list[dict[str, Any]] = []

    # 1. Global balance by currency
    entry_q = select(
        LedgerEntry.currency,
        LedgerEntry.direction,
        func.coalesce(func.sum(LedgerEntry.amount_minor), 0),
    ).group_by(LedgerEntry.currency, LedgerEntry.direction)
    if currency:
        entry_q = entry_q.where(LedgerEntry.currency == currency)
    if biz_no:
        j_ids = [r[0] for r in db.execute(select(LedgerJournal.id).where(LedgerJournal.biz_no == biz_no)).all()]
        entry_q = entry_q.where(LedgerEntry.journal_id.in_(j_ids or ["__none__"]))

    by_currency: dict[str, dict[str, Any]] = {}
    for ccy, direction, total in db.execute(entry_q).all():
        b = by_currency.setdefault(ccy, {"debit_minor": 0, "credit_minor": 0, "diff_minor": 0, "balanced": True})
        if direction == "DEBIT":
            b["debit_minor"] = int(total)
        else:
            b["credit_minor"] = int(total)

    for ccy, b in by_currency.items():
        b["diff_minor"] = b["debit_minor"] - b["credit_minor"]
        b["balanced"] = b["diff_minor"] == 0
        if not b["balanced"]:
            errors.append({"type": "CURRENCY_UNBALANCED", "currency": ccy, **b})

    # 2. Per-journal per-currency balance check
    j_q = select(
        LedgerEntry.journal_id,
        LedgerEntry.currency,
        func.sum(func.iif(LedgerEntry.direction == "DEBIT", LedgerEntry.amount_minor, 0))
        if db.bind and db.bind.dialect.name == "sqlite"
        else func.sum(LedgerEntry.amount_minor).filter(LedgerEntry.direction == "DEBIT"),
    )
    # Portable SQL using CASE
    from sqlalchemy import case
    j_stmt = select(
        LedgerEntry.journal_id,
        LedgerEntry.currency,
        func.coalesce(func.sum(case((LedgerEntry.direction == "DEBIT", LedgerEntry.amount_minor), else_=0)), 0).label("dr"),
        func.coalesce(func.sum(case((LedgerEntry.direction == "CREDIT", LedgerEntry.amount_minor), else_=0)), 0).label("cr"),
    ).group_by(LedgerEntry.journal_id, LedgerEntry.currency)
    if currency:
        j_stmt = j_stmt.where(LedgerEntry.currency == currency)
    if biz_no:
        j_ids = [r[0] for r in db.execute(select(LedgerJournal.id).where(LedgerJournal.biz_no == biz_no)).all()]
        j_stmt = j_stmt.where(LedgerEntry.journal_id.in_(j_ids or ["__none__"]))

    unbalanced_journals = 0
    checked_journals = 0
    for jid, ccy, dr, cr in db.execute(j_stmt).all():
        checked_journals += 1
        if int(dr) != int(cr):
            unbalanced_journals += 1
            errors.append({"type": "JOURNAL_UNBALANCED", "journal_id": jid, "currency": ccy, "debit": int(dr), "credit": int(cr)})

    # 3. Account balance snapshot vs ledger_entries recomputation
    acc_stmt = select(Account)
    if currency:
        acc_stmt = acc_stmt.where(Account.currency == currency)
    if account_id:
        acc_stmt = acc_stmt.where(Account.id == account_id)
    accounts = db.execute(acc_stmt).scalars().all()

    entry_sums_stmt = select(
        LedgerEntry.account_id,
        func.coalesce(func.sum(case((LedgerEntry.direction == "DEBIT", LedgerEntry.amount_minor), else_=0)), 0).label("dr"),
        func.coalesce(func.sum(case((LedgerEntry.direction == "CREDIT", LedgerEntry.amount_minor), else_=0)), 0).label("cr"),
    ).group_by(LedgerEntry.account_id)
    if account_id:
        entry_sums_stmt = entry_sums_stmt.where(LedgerEntry.account_id == account_id)
    entry_sums = {aid: (int(dr), int(cr)) for aid, dr, cr in db.execute(entry_sums_stmt).all()}

    hold_sums_stmt = select(
        Hold.account_id,
        func.coalesce(func.sum(Hold.amount_minor), 0),
    ).where(Hold.status == "ACTIVE").group_by(Hold.account_id)
    if account_id:
        hold_sums_stmt = hold_sums_stmt.where(Hold.account_id == account_id)
    hold_sums = {aid: int(tot) for aid, tot in db.execute(hold_sums_stmt).all()}

    checked_accounts = 0
    for acc in accounts:
        checked_accounts += 1
        dr, cr = entry_sums.get(acc.id, (0, 0))
        expected = (cr - dr) if acc.normal_side == "CREDIT" else (dr - cr)
        if expected != acc.ledger_balance_minor:
            errors.append({
                "type": "ACCOUNT_BALANCE_MISMATCH",
                "account_id": acc.id,
                "account_no": acc.account_no,
                "stored": acc.ledger_balance_minor,
                "recomputed": expected,
            })
        expected_hold = hold_sums.get(acc.id, 0)
        if expected_hold != acc.held_amount_minor:
            errors.append({
                "type": "HOLD_MISMATCH",
                "account_id": acc.id,
                "stored_held": acc.held_amount_minor,
                "active_holds_sum": expected_hold,
            })
        if not acc.is_system and acc.account_type != "CREDIT_CARD" and acc.available_balance_minor < 0:
            errors.append({
                "type": "NEGATIVE_AVAILABLE_BALANCE",
                "account_id": acc.id,
                "account_no": acc.account_no,
                "available_minor": acc.available_balance_minor,
            })

    total_journals = db.execute(select(func.count(LedgerJournal.id))).scalar_one()
    total_entries = db.execute(select(func.count(LedgerEntry.id))).scalar_one()

    return {
        "balanced": len(errors) == 0,
        "checked_at": now_utc().isoformat(),
        "filters": {"currency": currency, "account_id": account_id, "biz_no": biz_no},
        "summary": {
            "total_journals": int(total_journals),
            "total_entries": int(total_entries),
            "checked_journal_currency_pairs": checked_journals,
            "unbalanced_journals": unbalanced_journals,
            "checked_accounts": checked_accounts,
            "error_count": len(errors),
        },
        "by_currency": by_currency,
        "errors": errors[:50],
    }
