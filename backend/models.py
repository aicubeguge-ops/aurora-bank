from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.database import Base


def gen_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:16]
    return f"{prefix}{raw}" if prefix else raw


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ============================================================================
# 1. Users, Auth, Sessions, Security, Mock Inbox
# ============================================================================

class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("usr_"))
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    email: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    phone: Mapped[str] = mapped_column(String(32), index=True)
    full_name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(32), default="PERSONAL", index=True)  # PERSONAL, CORP_USER, ADMIN, AUDITOR
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)  # ACTIVE, FROZEN, CLOSED
    avatar_color: Mapped[str] = mapped_column(String(24), default="#2457F5")
    avatar_initials: Mapped[str] = mapped_column(String(8), default="AU")
    kyc_status: Mapped[str] = mapped_column(String(24), default="VERIFIED")  # UNVERIFIED, PENDING, VERIFIED, REJECTED
    kyc_id_masked: Mapped[str | None] = mapped_column(String(32), nullable=True)
    two_factor_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    two_factor_secret: Mapped[str | None] = mapped_column(String(64), nullable=True)
    preferred_locale: Mapped[str] = mapped_column(String(16), default="zh-CN")
    preferred_theme: Mapped[str] = mapped_column(String(16), default="system")
    dashboard_prefs_json: Mapped[str] = mapped_column(Text, default="{}")
    risk_level: Mapped[str] = mapped_column(String(24), default="BALANCED")  # CONSERVATIVE, BALANCED, GROWTH
    points_balance: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class UserSession(Base):
    __tablename__ = "user_sessions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("ses_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    device_name: Mapped[str] = mapped_column(String(120), default="Web Browser")
    user_agent: Mapped[str] = mapped_column(String(255), default="")
    ip_address: Mapped[str] = mapped_column(String(64), default="127.0.0.1")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_active_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LoginHistory(Base):
    __tablename__ = "login_histories"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("lgh_"))
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    identifier: Mapped[str] = mapped_column(String(120))
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    ip_address: Mapped[str] = mapped_column(String(64), default="127.0.0.1")
    device_name: Mapped[str] = mapped_column(String(120), default="Web Browser")
    failure_reason: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class MockInboxMessage(Base):
    __tablename__ = "mock_inbox"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("msg_"))
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    recipient: Mapped[str] = mapped_column(String(120), index=True)
    channel: Mapped[str] = mapped_column(String(16))  # SMS, EMAIL
    purpose: Mapped[str] = mapped_column(String(32), index=True)  # REGISTER, LOGIN_2FA, PASSWORD_RESET, TRANSFER_VERIFY, NOTIFICATION
    code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    subject: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# ============================================================================
# 2. Enterprises & Corporate Members
# ============================================================================

class Enterprise(Base):
    __tablename__ = "enterprises"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("ent_"))
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    tax_id_masked: Mapped[str] = mapped_column(String(40))
    industry: Mapped[str] = mapped_column(String(64), default="Technology")
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE")
    l2_approval_threshold_minor: Mapped[int] = mapped_column(BigInteger, default=5000000)  # 50,000.00 CNY
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class EnterpriseMember(Base):
    __tablename__ = "enterprise_members"
    __table_args__ = (UniqueConstraint("enterprise_id", "user_id", name="uq_ent_member"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("emb_"))
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    corp_role: Mapped[str] = mapped_column(String(24))  # MAKER, APPROVER_L1, APPROVER_L2, CORP_ADMIN, VIEWER
    daily_limit_minor: Mapped[int] = mapped_column(BigInteger, default=50000000)  # 500,000 CNY
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ============================================================================
# 3. Accounts, Joint Members, Cards, Holds
# ============================================================================

class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        Index("ix_accounts_owner_status", "owner_user_id", "status"),
        Index("ix_accounts_ent_status", "enterprise_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("acc_"))
    account_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    enterprise_id: Mapped[str | None] = mapped_column(ForeignKey("enterprises.id"), nullable=True, index=True)
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    system_code: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    account_type: Mapped[str] = mapped_column(String(32), index=True)  # CHECKING, SAVINGS, FIXED_DEPOSIT, MULTI_CURRENCY, JOINT, CREDIT_CARD, CORPORATE, SYSTEM_GL
    normal_side: Mapped[str] = mapped_column(String(8), default="CREDIT")  # CREDIT (deposits/income), DEBIT (credit_card receivable/assets/expenses)
    currency: Mapped[str] = mapped_column(String(8), default="CNY", index=True)
    alias: Mapped[str] = mapped_column(String(100), default="极光活期账户")
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)  # ACTIVE, FROZEN, CLOSED
    freeze_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    frozen_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ledger_balance_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    held_amount_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    credit_limit_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    daily_transfer_limit_minor: Mapped[int] = mapped_column(BigInteger, default=20000000)  # 200,000.00
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    @property
    def available_balance_minor(self) -> int:
        if self.account_type == "CREDIT_CARD":
            return max(0, self.credit_limit_minor - self.ledger_balance_minor - self.held_amount_minor)
        return self.ledger_balance_minor - self.held_amount_minor


class AccountMember(Base):
    __tablename__ = "account_members"
    __table_args__ = (UniqueConstraint("account_id", "user_id", name="uq_account_member"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("acm_"))
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    permission: Mapped[str] = mapped_column(String(24), default="TRANSACT")  # OWNER, TRANSACT, VIEW_ONLY
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Card(Base):
    __tablename__ = "cards"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("crd_"))
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    card_no: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    masked_no: Mapped[str] = mapped_column(String(32))
    holder_name: Mapped[str] = mapped_column(String(100))
    cvv_sim: Mapped[str] = mapped_column(String(8), default="812")
    expiry_mm_yy: Mapped[str] = mapped_column(String(8), default="12/30")
    card_type: Mapped[str] = mapped_column(String(16), default="DEBIT")  # DEBIT, CREDIT
    skin: Mapped[str] = mapped_column(String(32), default="aurora_blue")  # aurora_blue, obsidian_black, champagne_gold, starlight_purple, glacier_silver, emerald_green
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)  # PENDING, INACTIVE, ACTIVE, LOCKED, LOST, REPLACED
    single_limit_minor: Mapped[int] = mapped_column(BigInteger, default=5000000)  # 50,000
    daily_limit_minor: Mapped[int] = mapped_column(BigInteger, default=10000000)  # 100,000
    daily_spent_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    daily_spent_date: Mapped[str] = mapped_column(String(16), default="")
    online_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    intl_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auto_debit_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    replaced_by_card_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Hold(Base):
    __tablename__ = "holds"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("hld_"))
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    biz_no: Mapped[str] = mapped_column(String(64), index=True)
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    reason: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)  # ACTIVE, RELEASED, CAPTURED
    created_by: Mapped[str] = mapped_column(String(40))
    released_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ============================================================================
# 4. Double-Entry Ledger Journals, Entries & Idempotency
# ============================================================================

class LedgerJournal(Base):
    __tablename__ = "ledger_journals"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("jrn_"))
    biz_no: Mapped[str] = mapped_column(String(64), index=True)
    journal_type: Mapped[str] = mapped_column(String(32), index=True)  # TRANSFER, FX_EXCHANGE, CARD_SPEND, CC_REPAY, UTILITY, DEPOSIT, LOAN_DISBURSE, LOAN_REPAY, WEALTH_BUY, WEALTH_SELL, PAYROLL, REVERSAL, ADJUSTMENT, OPENING
    description: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="POSTED")  # Immutable POSTED
    reversal_of_journal_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_journals.id"), nullable=True, index=True)
    reversed_by_journal_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_by: Mapped[str] = mapped_column(String(40), index=True)
    enterprise_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    meta_json: Mapped[str] = mapped_column(Text, default="{}")
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    __table_args__ = (
        Index("ix_entries_account_posted", "account_id", "posted_at"),
        Index("ix_entries_journal_currency", "journal_id", "currency"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("ent_"))
    journal_id: Mapped[str] = mapped_column(ForeignKey("ledger_journals.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    direction: Mapped[str] = mapped_column(String(8))  # DEBIT, CREDIT
    amount_minor: Mapped[int] = mapped_column(BigInteger)  # Always > 0
    currency: Mapped[str] = mapped_column(String(8), index=True)
    balance_after_minor: Mapped[int] = mapped_column(BigInteger)
    counterparty_account_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    counterparty_name: Mapped[str] = mapped_column(String(120), default="")
    category_code: Mapped[str] = mapped_column(String(32), default="OTHER", index=True)
    is_internal_transfer: Mapped[bool] = mapped_column(Boolean, default=False)
    is_cc_repayment: Mapped[bool] = mapped_column(Boolean, default=False)
    is_refund: Mapped[bool] = mapped_column(Boolean, default=False)
    related_entry_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    tags_json: Mapped[str] = mapped_column(Text, default="[]")
    memo: Mapped[str] = mapped_column(String(255), default="")
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("initiator_id", "operation", "idempotency_key", name="uq_idempotency"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("idm_"))
    initiator_id: Mapped[str] = mapped_column(String(40), index=True)
    operation: Mapped[str] = mapped_column(String(48))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(24), default="COMPLETED")
    response_code: Mapped[int] = mapped_column(Integer, default=200)
    response_json: Mapped[str] = mapped_column(Text, default="{}")
    biz_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ============================================================================
# 5. Transfers, Payees, Scheduled Transfers, FX Quotes, Utilities
# ============================================================================

class Payee(Base):
    __tablename__ = "payees"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("pay_"))
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    enterprise_id: Mapped[str | None] = mapped_column(ForeignKey("enterprises.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    bank_name: Mapped[str] = mapped_column(String(100), default="极光银行 Aurora Bank")
    account_no: Mapped[str] = mapped_column(String(32))
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    is_internal: Mapped[bool] = mapped_column(Boolean, default=True)
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False)
    category: Mapped[str] = mapped_column(String(32), default="TRANSFER")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FxRate(Base):
    __tablename__ = "fx_rates"
    __table_args__ = (UniqueConstraint("base_currency", "quote_currency", name="uq_fx_pair"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("fxr_"))
    base_currency: Mapped[str] = mapped_column(String(8))
    quote_currency: Mapped[str] = mapped_column(String(8))
    rate_str: Mapped[str] = mapped_column(String(32))  # Exact Decimal string, e.g. "7.200000"
    spread_bps: Mapped[int] = mapped_column(Integer, default=0)
    simulated_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(40), default="system")


class FxQuote(Base):
    __tablename__ = "fx_quotes"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("fxq_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    base_currency: Mapped[str] = mapped_column(String(8))
    quote_currency: Mapped[str] = mapped_column(String(8))
    source_amount_minor: Mapped[int] = mapped_column(BigInteger)
    target_amount_minor: Mapped[int] = mapped_column(BigInteger)
    fee_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    rate_str: Mapped[str] = mapped_column(String(32))
    rounding_diff_str: Mapped[str] = mapped_column(String(32), default="0")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class TransferOrder(Base):
    __tablename__ = "transfer_orders"
    __table_args__ = (
        Index("ix_transfers_initiator_created", "initiator_user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("trf_"))
    biz_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    initiator_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    enterprise_id: Mapped[str | None] = mapped_column(ForeignKey("enterprises.id"), nullable=True, index=True)
    transfer_type: Mapped[str] = mapped_column(String(24), index=True)  # SELF, INTERNAL, INTERBANK, FX, SCHEDULED, BATCH, PAYROLL
    from_account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    to_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), nullable=True, index=True)
    to_external_account: Mapped[str | None] = mapped_column(String(40), nullable=True)
    to_external_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    to_bank_name: Mapped[str] = mapped_column(String(100), default="极光银行 Aurora Bank")
    source_currency: Mapped[str] = mapped_column(String(8), default="CNY")
    target_currency: Mapped[str] = mapped_column(String(8), default="CNY")
    source_amount_minor: Mapped[int] = mapped_column(BigInteger)
    fee_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    target_amount_minor: Mapped[int] = mapped_column(BigInteger)
    fx_rate_str: Mapped[str] = mapped_column(String(32), default="1.000000")
    fx_quote_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rounding_diff_str: Mapped[str] = mapped_column(String(32), default="0")
    eta_text: Mapped[str] = mapped_column(String(64), default="实时到账")
    status: Mapped[str] = mapped_column(String(24), default="SUCCESS", index=True)  # PENDING, CONFIRMING, SUCCESS, DELAYED, RETURNED, FAILED, REVERSED, CANCELLED
    failure_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    interbank_sim_mode: Mapped[str] = mapped_column(String(16), default="NORMAL")  # NORMAL, DELAY, RETURN, FAIL
    memo: Mapped[str] = mapped_column(String(255), default="")
    journal_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_journals.id"), nullable=True)
    reversal_journal_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    rate_snapshot_json: Mapped[str] = mapped_column(Text, default="{}")
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ScheduledTransfer(Base):
    __tablename__ = "scheduled_transfers"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("sch_"))
    owner_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    enterprise_id: Mapped[str | None] = mapped_column(ForeignKey("enterprises.id"), nullable=True)
    from_account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    to_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    to_external_account: Mapped[str | None] = mapped_column(String(40), nullable=True)
    to_external_name: Mapped[str] = mapped_column(String(120), default="")
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    frequency: Mapped[str] = mapped_column(String(16), default="ONCE")  # ONCE, WEEKLY, MONTHLY
    next_run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    total_periods: Mapped[int] = mapped_column(Integer, default=1)
    executed_periods: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)  # ACTIVE, PAUSED, CANCELLED, COMPLETED
    memo: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ScheduledExecution(Base):
    __tablename__ = "scheduled_executions"
    __table_args__ = (
        UniqueConstraint("schedule_id", "period_index", name="uq_schedule_period"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("sxe_"))
    schedule_id: Mapped[str] = mapped_column(ForeignKey("scheduled_transfers.id"), index=True)
    period_index: Mapped[int] = mapped_column(Integer)
    biz_no: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(24))
    error_message: Mapped[str | None] = mapped_column(String(255), nullable=True)
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UtilityBill(Base):
    __tablename__ = "utility_bills"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("utl_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    category: Mapped[str] = mapped_column(String(24), index=True)  # WATER, ELECTRIC, GAS, MOBILE, BROADBAND, PROPERTY, TRANSIT
    provider_name: Mapped[str] = mapped_column(String(120))
    customer_no: Mapped[str] = mapped_column(String(64))
    billing_period: Mapped[str] = mapped_column(String(32))
    amount_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16), default="UNPAID", index=True)  # UNPAID, PAID
    paid_biz_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    paid_account_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class UtilityAutoPay(Base):
    __tablename__ = "utility_autopays"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("uap_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    category: Mapped[str] = mapped_column(String(24))
    provider_name: Mapped[str] = mapped_column(String(120))
    customer_no: Mapped[str] = mapped_column(String(64))
    max_amount_minor: Mapped[int] = mapped_column(BigInteger, default=200000)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ============================================================================
# 6. Credit Cards, Deposits, Loans, Wealth & Market
# ============================================================================

class CreditStatement(Base):
    __tablename__ = "credit_statements"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("cst_"))
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    statement_month: Mapped[str] = mapped_column(String(16))  # e.g. 2026-11
    billing_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    total_due_minor: Mapped[int] = mapped_column(BigInteger)
    min_due_minor: Mapped[int] = mapped_column(BigInteger)
    paid_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(16), default="OPEN")  # OPEN, PARTIAL, PAID, OVERDUE
    auto_repay_account_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    auto_repay_mode: Mapped[str] = mapped_column(String(16), default="NONE")  # NONE, MIN, FULL
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InstallmentPlan(Base):
    __tablename__ = "installment_plans"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("ins_"))
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    source_ref: Mapped[str] = mapped_column(String(64), default="BILL")
    principal_minor: Mapped[int] = mapped_column(BigInteger)
    periods: Mapped[int] = mapped_column(Integer)
    paid_periods: Mapped[int] = mapped_column(Integer, default=0)
    fee_rate_bps: Mapped[int] = mapped_column(Integer, default=60)  # 0.60% per period
    monthly_principal_minor: Mapped[int] = mapped_column(BigInteger)
    monthly_fee_minor: Mapped[int] = mapped_column(BigInteger)
    remaining_principal_minor: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PointsLedger(Base):
    __tablename__ = "points_ledger"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("pts_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    delta_points: Mapped[int] = mapped_column(Integer)
    balance_after: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(160))
    ref_biz_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class DepositContract(Base):
    __tablename__ = "deposit_contracts"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("dep_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    funding_account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    deposit_account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    product_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    deposit_type: Mapped[str] = mapped_column(String(16), default="FIXED")  # FIXED, CD
    principal_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    term_months: Mapped[int] = mapped_column(Integer)
    apr_bps: Mapped[int] = mapped_column(Integer)  # e.g. 215 = 2.15%
    early_rate_bps: Mapped[int] = mapped_column(Integer, default=30)  # 0.30% demand rate on early withdrawal
    day_count_basis: Mapped[str] = mapped_column(String(16), default="ACT/365")
    rounding_rule: Mapped[str] = mapped_column(String(32), default="HALF_UP_CENT")
    auto_renew: Mapped[bool] = mapped_column(Boolean, default=False)
    start_date: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    maturity_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), default="ACTIVE", index=True)  # ACTIVE, MATURED, EARLY_WITHDRAWN
    interest_paid_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    biz_no: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Loan(Base):
    __tablename__ = "loans"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("lon_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    disbursement_account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    product_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    loan_type: Mapped[str] = mapped_column(String(24), default="CONSUMER")  # CONSUMER, MORTGAGE, AUTO
    principal_minor: Mapped[int] = mapped_column(BigInteger)
    remaining_principal_minor: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    term_months: Mapped[int] = mapped_column(Integer)
    apr_bps: Mapped[int] = mapped_column(Integer)  # 0 allowed!
    repayment_method: Mapped[str] = mapped_column(String(24), default="EQUAL_INSTALLMENT")  # EQUAL_INSTALLMENT, EQUAL_PRINCIPAL
    status: Mapped[str] = mapped_column(String(24), default="PENDING", index=True)  # PENDING, APPROVED, REJECTED, DISBURSED, PAID_OFF
    approved_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    biz_no: Mapped[str] = mapped_column(String(64), unique=True)
    disbursed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class LoanSchedule(Base):
    __tablename__ = "loan_schedules"
    __table_args__ = (UniqueConstraint("loan_id", "period_no", name="uq_loan_period"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("lsc_"))
    loan_id: Mapped[str] = mapped_column(ForeignKey("loans.id"), index=True)
    period_no: Mapped[int] = mapped_column(Integer)
    due_date: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    principal_minor: Mapped[int] = mapped_column(BigInteger)
    interest_minor: Mapped[int] = mapped_column(BigInteger)
    total_minor: Mapped[int] = mapped_column(BigInteger)
    remaining_after_minor: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(16), default="PENDING")  # PENDING, PAID
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_biz_no: Mapped[str | None] = mapped_column(String(64), nullable=True)


class MarketAsset(Base):
    __tablename__ = "market_assets"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("ast_"))
    symbol: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(120))
    name_en: Mapped[str] = mapped_column(String(120))
    asset_class: Mapped[str] = mapped_column(String(24), index=True)  # FUND, STOCK, BOND, GOLD, FX
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    price_minor: Mapped[int] = mapped_column(BigInteger)  # unit price in minor units
    prev_close_minor: Mapped[int] = mapped_column(BigInteger)
    risk_level: Mapped[str] = mapped_column(String(16), default="R3")  # R1..R5
    risk_notice: Mapped[str] = mapped_column(String(255), default="模拟市场行情，非真实证券交易，过往表现不代表未来收益。")
    history_json: Mapped[str] = mapped_column(Text, default="[]")  # deterministic 30-day points
    simulated_as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class MarketWatchlist(Base):
    __tablename__ = "market_watchlists"
    __table_args__ = (UniqueConstraint("user_id", "asset_id", name="uq_watchlist"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("wch_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("market_assets.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Holding(Base):
    __tablename__ = "holdings"
    __table_args__ = (UniqueConstraint("user_id", "asset_id", name="uq_user_holding"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("hlg_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    asset_id: Mapped[str] = mapped_column(ForeignKey("market_assets.id"), index=True)
    quantity_micros: Mapped[int] = mapped_column(BigInteger, default=0)  # 1.0000 units = 10000
    avg_cost_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    realized_pnl_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class WealthOrder(Base):
    __tablename__ = "wealth_orders"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("wlo_"))
    biz_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    asset_id: Mapped[str] = mapped_column(ForeignKey("market_assets.id"))
    side: Mapped[str] = mapped_column(String(8))  # BUY, SELL
    quantity_micros: Mapped[int] = mapped_column(BigInteger)  # scaled by 10000
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)
    gross_amount_minor: Mapped[int] = mapped_column(BigInteger)
    fee_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    realized_pnl_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    journal_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ============================================================================
# 7. Analytics: Categories, Budgets, Savings Goals
# ============================================================================

class Category(Base):
    __tablename__ = "categories"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("cat_"))
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    name_zh: Mapped[str] = mapped_column(String(64))
    name_en: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16), default="EXPENSE")  # EXPENSE, INCOME, TRANSFER
    color: Mapped[str] = mapped_column(String(16), default="#2457F5")
    icon: Mapped[str] = mapped_column(String(32), default="tag")


class Budget(Base):
    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("user_id", "category_code", "month", name="uq_user_budget"),)

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("bdg_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    category_code: Mapped[str] = mapped_column(String(32))
    month: Mapped[str] = mapped_column(String(16))  # e.g. 2026-12
    limit_minor: Mapped[int] = mapped_column(BigInteger)
    alert_threshold_pct: Mapped[int] = mapped_column(Integer, default=80)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SavingsGoal(Base):
    __tablename__ = "savings_goals"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("gol_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    linked_account_id: Mapped[str | None] = mapped_column(ForeignKey("accounts.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    target_minor: Mapped[int] = mapped_column(BigInteger)
    current_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    target_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ============================================================================
# 8. Corporate Payroll / Batch & Multi-Level Approvals
# ============================================================================

class PayrollBatch(Base):
    __tablename__ = "payroll_batches"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("pbt_"))
    batch_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    enterprise_id: Mapped[str] = mapped_column(ForeignKey("enterprises.id"), index=True)
    from_account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    batch_type: Mapped[str] = mapped_column(String(24), default="PAYROLL")  # PAYROLL, BATCH_TRANSFER
    title: Mapped[str] = mapped_column(String(160), default="工资代发批次")
    filename: Mapped[str] = mapped_column(String(160), default="payroll.csv")
    file_hash: Mapped[str] = mapped_column(String(128), index=True)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    valid_rows: Mapped[int] = mapped_column(Integer, default=0)
    error_rows: Mapped[int] = mapped_column(Integer, default=0)
    total_amount_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(32), default="DRAFT", index=True)
    # DRAFT, PRECHECK_FAILED, READY, PENDING_APPROVAL, APPROVED, REJECTED, COMPLETED, PARTIAL_FAILED, CANCELLED
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    approval_request_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    payload_hash: Mapped[str] = mapped_column(String(128), default="")
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PayrollItem(Base):
    __tablename__ = "payroll_items"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("pit_"))
    batch_id: Mapped[str] = mapped_column(ForeignKey("payroll_batches.id"), index=True)
    row_no: Mapped[int] = mapped_column(Integer)
    employee_name: Mapped[str] = mapped_column(String(120))
    account_no: Mapped[str] = mapped_column(String(40))
    bank_name: Mapped[str] = mapped_column(String(100), default="极光银行 Aurora Bank")
    amount_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    raw_amount_str: Mapped[str] = mapped_column(String(64), default="")
    memo: Mapped[str] = mapped_column(String(255), default="")
    validation_error: Mapped[str | None] = mapped_column(String(255), nullable=True)
    exec_status: Mapped[str] = mapped_column(String(24), default="PENDING")  # PENDING, SUCCESS, FAILED
    exec_biz_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    exec_error: Mapped[str | None] = mapped_column(String(255), nullable=True)


class ApprovalRequest(Base):
    __tablename__ = "approval_requests"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("apr_"))
    biz_no: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    target_type: Mapped[str] = mapped_column(String(32), index=True)  # CORP_PAYROLL, CORP_PAYMENT, LOAN_APPLY, CARD_APPLY, LEDGER_ADJUSTMENT, KYC_REVIEW
    target_id: Mapped[str] = mapped_column(String(64), index=True)
    enterprise_id: Mapped[str | None] = mapped_column(ForeignKey("enterprises.id"), nullable=True, index=True)
    requester_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    amount_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    currency: Mapped[str] = mapped_column(String(8), default="CNY")
    required_levels: Mapped[int] = mapped_column(Integer, default=1)
    current_level: Mapped[int] = mapped_column(Integer, default=0)
    payload_hash: Mapped[str] = mapped_column(String(128), default="")
    status: Mapped[str] = mapped_column(String(24), default="PENDING", index=True)  # PENDING, APPROVED, REJECTED, RETURNED, INVALIDATED, CANCELLED
    reason: Mapped[str] = mapped_column(String(255), default="")
    meta_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ApprovalAction(Base):
    __tablename__ = "approval_actions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("apa_"))
    request_id: Mapped[str] = mapped_column(ForeignKey("approval_requests.id"), index=True)
    approver_user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    level: Mapped[int] = mapped_column(Integer, default=1)
    decision: Mapped[str] = mapped_column(String(24))  # APPROVE, REJECT, RETURN
    comment: Mapped[str] = mapped_column(String(255), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# ============================================================================
# 9. Products, Portal CMS, Notifications, Tickets, System Params, Audit
# ============================================================================

class Product(Base):
    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("prd_"))
    code: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    category: Mapped[str] = mapped_column(String(32), index=True)  # SAVINGS, DEBIT_CARD, CREDIT_CARD, FIXED_DEPOSIT, PERSONAL_LOAN, MORTGAGE, AUTO_LOAN, INVESTMENT, FX, CORPORATE
    name_zh: Mapped[str] = mapped_column(String(120))
    name_en: Mapped[str] = mapped_column(String(120))
    summary_zh: Mapped[str] = mapped_column(String(255))
    summary_en: Mapped[str] = mapped_column(String(255))
    eligibility_zh: Mapped[str] = mapped_column(Text, default="")
    fee_desc_zh: Mapped[str] = mapped_column(Text, default="")
    example_zh: Mapped[str] = mapped_column(Text, default="")
    current_rate_bps: Mapped[int] = mapped_column(Integer, default=0)
    current_fee_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(16), default="ACTIVE")
    featured: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ProductVersion(Base):
    __tablename__ = "product_versions"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("pvr_"))
    product_id: Mapped[str] = mapped_column(ForeignKey("products.id"), index=True)
    version_no: Mapped[int] = mapped_column(Integer, default=1)
    rate_bps: Mapped[int] = mapped_column(Integer, default=0)
    fee_minor: Mapped[int] = mapped_column(BigInteger, default=0)
    notes: Mapped[str] = mapped_column(String(255), default="")
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(40), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PortalContent(Base):
    __tablename__ = "portal_contents"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("cnt_"))
    content_type: Mapped[str] = mapped_column(String(24), index=True)  # ANNOUNCEMENT, NEWS, HELP, PROMO
    title_zh: Mapped[str] = mapped_column(String(200))
    title_en: Mapped[str] = mapped_column(String(200))
    body_zh: Mapped[str] = mapped_column(Text)
    body_en: Mapped[str] = mapped_column(Text)
    tag: Mapped[str] = mapped_column(String(32), default="公告")
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_by: Mapped[str] = mapped_column(String(40), default="admin")


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("ntf_"))
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(160))
    content: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(24), default="SYSTEM")  # TRANSACTION, APPROVAL, SECURITY, SYSTEM, BILL
    ref_biz_no: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class SupportTicket(Base):
    __tablename__ = "support_tickets"

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("tkt_"))
    ticket_no: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    contact_email: Mapped[str] = mapped_column(String(120), default="")
    category: Mapped[str] = mapped_column(String(32), default="GENERAL")
    subject: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="OPEN", index=True)  # OPEN, IN_PROGRESS, RESOLVED, CLOSED
    admin_reply: Mapped[str | None] = mapped_column(Text, nullable=True)
    handled_by: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SystemParam(Base):
    __tablename__ = "system_params"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(255))
    description: Mapped[str] = mapped_column(String(255), default="")
    updated_by: Mapped[str] = mapped_column(String(40), default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_biz_created", "biz_no", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: gen_id("aud_"))
    actor_user_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    actor_role: Mapped[str] = mapped_column(String(32), default="SYSTEM")
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[str] = mapped_column(String(64), index=True)
    biz_no: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    reason: Mapped[str] = mapped_column(String(255), default="")
    detail_json: Mapped[str] = mapped_column(Text, default="{}")
    ip_address: Mapped[str] = mapped_column(String(64), default="127.0.0.1")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
