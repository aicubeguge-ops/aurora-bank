from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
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
from backend.models import (
    Account,
    ApprovalRequest,
    CreditStatement,
    DepositContract,
    Holding,
    InstallmentPlan,
    Loan,
    LoanSchedule,
    MarketAsset,
    MarketWatchlist,
    PointsLedger,
    User,
    WealthOrder,
    gen_id,
)
from backend.seed import compute_loan_schedule

router = APIRouter(prefix="/api/v1", tags=["Credit, Deposits, Loans & Wealth"])


# ============================================================================
# 1. CREDIT CARDS (Limits, Statements, Repay, Auto-Repay, Installments, Points)
# ============================================================================

class CreditRepayReq(BaseModel):
    credit_account_id: str
    from_account_id: str
    amount_minor: int = Field(..., gt=0)


class AutoRepayConfigReq(BaseModel):
    statement_id: str
    auto_repay_account_id: Optional[str] = None
    auto_repay_mode: str = "FULL"  # NONE, MIN, FULL


class InstallmentReq(BaseModel):
    credit_account_id: str
    principal_minor: int = Field(..., gt=0)
    periods: int = Field(..., ge=3, le=36)
    fee_rate_bps: int = Field(60, ge=0, le=500)  # 0.60% per period
    source_ref: str = "BILL"


class RedeemPointsReq(BaseModel):
    points: int = Field(..., gt=0)
    reward_name: str = Field(..., min_length=1, max_length=120)


@router.get("/credit/overview")
def credit_overview(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    cc_accs = db.execute(
        select(Account).where(Account.owner_user_id == user.id, Account.account_type == "CREDIT_CARD", Account.status != "CLOSED")
    ).scalars().all()
    stmts = db.execute(
        select(CreditStatement).where(CreditStatement.user_id == user.id).order_by(desc(CreditStatement.billing_date))
    ).scalars().all()
    insts = db.execute(
        select(InstallmentPlan).where(InstallmentPlan.user_id == user.id).order_by(desc(InstallmentPlan.created_at))
    ).scalars().all()
    pts_hist = db.execute(
        select(PointsLedger).where(PointsLedger.user_id == user.id).order_by(desc(PointsLedger.created_at)).limit(20)
    ).scalars().all()
    return {
        "credit_accounts": [
            {
                "id": a.id, "alias": a.alias, "currency": a.currency,
                "credit_limit_minor": a.credit_limit_minor,
                "used_minor": a.ledger_balance_minor,
                "available_minor": a.available_balance_minor,
            }
            for a in cc_accs
        ],
        "statements": [
            {
                "id": s.id, "account_id": s.account_id, "statement_month": s.statement_month,
                "billing_date": s.billing_date.strftime("%Y-%m-%d"),
                "due_date": s.due_date.strftime("%Y-%m-%d"),
                "total_due_minor": s.total_due_minor, "min_due_minor": s.min_due_minor,
                "paid_minor": s.paid_minor, "remaining_minor": max(0, s.total_due_minor - s.paid_minor),
                "status": s.status, "auto_repay_mode": s.auto_repay_mode,
                "auto_repay_account_id": s.auto_repay_account_id,
            }
            for s in stmts
        ],
        "installments": [
            {
                "id": i.id, "account_id": i.account_id, "source_ref": i.source_ref,
                "principal_minor": i.principal_minor, "periods": i.periods, "paid_periods": i.paid_periods,
                "fee_rate_bps": i.fee_rate_bps, "monthly_principal_minor": i.monthly_principal_minor,
                "monthly_fee_minor": i.monthly_fee_minor, "remaining_principal_minor": i.remaining_principal_minor,
                "status": i.status, "created_at": i.created_at.isoformat(),
            }
            for i in insts
        ],
        "points_balance": user.points_balance,
        "points_history": [
            {"id": p.id, "delta": p.delta_points, "balance_after": p.balance_after, "reason": p.reason, "created_at": p.created_at.isoformat()}
            for p in pts_hist
        ],
        "promos": [
            {"id": "pm1", "title": "极光白金卡积分兑换 50 元咖啡模拟礼券", "points_cost": 2500},
            {"id": "pm2", "title": "极光里程兑换（1,000 模拟航空里程）", "points_cost": 5000},
            {"id": "pm3", "title": "极光商城 100 元模拟立减金", "points_cost": 4800},
        ],
    }


@router.post("/credit/repay")
def credit_repay(req: CreditRepayReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    cc = db.execute(select(Account).where(Account.id == req.credit_account_id, Account.account_type == "CREDIT_CARD")).scalar_one_or_none()
    src = db.execute(select(Account).where(Account.id == req.from_account_id)).scalar_one_or_none()
    if not cc or not src:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "信用卡或付款账户不存在"})
    check_account_access(db, user, cc, require_transact=True)
    check_account_access(db, user, src, require_transact=True)

    try:
        with atomic_write_transaction(db, [src.id, cc.id]):
            cc_l = db.execute(select(Account).where(Account.id == cc.id)).scalar_one()
            src_l = db.execute(select(Account).where(Account.id == src.id)).scalar_one()
            repay_amt = min(req.amount_minor, max(req.amount_minor, cc_l.ledger_balance_minor)) if cc_l.ledger_balance_minor > 0 else req.amount_minor
            biz_no = generate_biz_no("CCR")
            journal, _ = post_journal(
                db,
                biz_no=biz_no,
                journal_type="CC_REPAY",
                description="信用卡账单还款",
                entries=[
                    EntrySpec(
                        account_id=src_l.id, direction="DEBIT", amount_minor=repay_amt, currency=src_l.currency,
                        counterparty_account_id=cc_l.id, counterparty_name=cc_l.alias,
                        category_code="CC_REPAY", is_internal_transfer=True, is_cc_repayment=True,
                        memo="信用卡还款（不重复计入消费）",
                    ),
                    EntrySpec(
                        account_id=cc_l.id, direction="CREDIT", amount_minor=repay_amt, currency=cc_l.currency,
                        counterparty_account_id=src_l.id, counterparty_name=src_l.alias,
                        category_code="CC_REPAY", is_internal_transfer=True, is_cc_repayment=True,
                        memo="收到信用卡还款",
                    ),
                ],
                created_by=user.id,
            )
            # Update open statement if exists
            stmt = db.execute(
                select(CreditStatement)
                .where(CreditStatement.account_id == cc_l.id, CreditStatement.status != "PAID")
                .order_by(desc(CreditStatement.billing_date))
            ).scalars().first()
            if stmt:
                stmt.paid_minor += repay_amt
                stmt.status = "PAID" if stmt.paid_minor >= stmt.total_due_minor else "PARTIAL"
            return {
                "biz_no": biz_no, "journal_id": journal.id, "repaid_minor": repay_amt,
                "credit_used_minor": cc_l.ledger_balance_minor, "credit_available_minor": cc_l.available_balance_minor,
            }
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


@router.post("/credit/auto-repay")
def config_auto_repay(req: AutoRepayConfigReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    stmt = db.execute(select(CreditStatement).where(CreditStatement.id == req.statement_id, CreditStatement.user_id == user.id)).scalar_one_or_none()
    if not stmt:
        raise HTTPException(status_code=404, detail={"code": "STATEMENT_NOT_FOUND", "message": "账单不存在"})
    stmt.auto_repay_mode = req.auto_repay_mode
    stmt.auto_repay_account_id = req.auto_repay_account_id
    db.commit()
    return {"ok": True, "auto_repay_mode": stmt.auto_repay_mode}


@router.post("/credit/installments")
def create_installment(req: InstallmentReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    cc = db.execute(select(Account).where(Account.id == req.credit_account_id, Account.owner_user_id == user.id)).scalar_one_or_none()
    if not cc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "信用卡账户不存在"})
    m_princ = req.principal_minor // req.periods
    m_fee = int((Decimal(req.principal_minor) * Decimal(req.fee_rate_bps) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    plan = InstallmentPlan(
        id=gen_id("ins_"), account_id=cc.id, user_id=user.id, source_ref=req.source_ref,
        principal_minor=req.principal_minor, periods=req.periods, paid_periods=0,
        fee_rate_bps=req.fee_rate_bps, monthly_principal_minor=m_princ,
        monthly_fee_minor=m_fee, remaining_principal_minor=req.principal_minor,
        status="ACTIVE", created_at=now_utc(),
    )
    db.add(plan)
    write_audit_log(
        db, actor_user_id=user.id, actor_role=user.role, action="CREDIT_INSTALLMENT_CREATE",
        target_type="INSTALLMENT", target_id=plan.id,
        detail={"principal_minor": req.principal_minor, "periods": req.periods, "monthly_fee_minor": m_fee},
    )
    db.commit()
    return {
        "installment": {
            "id": plan.id, "principal_minor": plan.principal_minor, "periods": plan.periods,
            "monthly_principal_minor": m_princ, "monthly_fee_minor": m_fee,
            "total_fee_minor": m_fee * req.periods, "monthly_total_minor": m_princ + m_fee,
        }
    }


@router.post("/credit/points/redeem")
def redeem_points(req: RedeemPointsReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.points_balance < req.points:
        raise HTTPException(status_code=400, detail={"code": "INSUFFICIENT_POINTS", "message": "可用积分不足"})
    user.points_balance -= req.points
    pl = PointsLedger(
        id=gen_id("pts_"), user_id=user.id, delta_points=-req.points,
        balance_after=user.points_balance, reason=f"兑换：{req.reward_name}",
        ref_biz_no=generate_biz_no("PTS"), created_at=now_utc(),
    )
    db.add(pl)
    db.commit()
    return {"redeemed": True, "points_balance": user.points_balance}


# ============================================================================
# 2. DEPOSITS (Fixed Deposit & CD, Open, Early Withdrawal, Auto-Renew)
# ============================================================================

class OpenDepositReq(BaseModel):
    funding_account_id: str
    deposit_type: str = "FIXED"  # FIXED, CD
    principal_minor: int = Field(..., ge=10000)  # >= 100.00
    term_months: int = Field(..., ge=3, le=60)
    auto_renew: bool = False


def _deposit_apr_for_term(dep_type: str, term_months: int) -> int:
    if dep_type == "CD":
        return 285 if term_months >= 36 else 245
    if term_months <= 3:
        return 165
    if term_months <= 6:
        return 185
    if term_months <= 12:
        return 215
    return 255


@router.get("/deposits")
def list_deposits(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.execute(
        select(DepositContract).where(DepositContract.user_id == user.id).order_by(desc(DepositContract.created_at))
    ).scalars().all()
    return {
        "rules": {
            "day_count_basis": "ACT/365",
            "rounding": "ROUND_HALF_UP 至最小货币单位（分）",
            "early_withdrawal": "提前支取按 0.30% 模拟活期年利率按实际持有天数计息",
        },
        "items": [
            {
                "id": d.id, "biz_no": d.biz_no, "deposit_type": d.deposit_type,
                "funding_account_id": d.funding_account_id, "deposit_account_id": d.deposit_account_id,
                "principal_minor": d.principal_minor, "currency": d.currency,
                "term_months": d.term_months, "apr_bps": d.apr_bps, "early_rate_bps": d.early_rate_bps,
                "day_count_basis": d.day_count_basis, "rounding_rule": d.rounding_rule,
                "auto_renew": d.auto_renew, "status": d.status,
                "interest_paid_minor": d.interest_paid_minor,
                "start_date": d.start_date.strftime("%Y-%m-%d"),
                "maturity_date": d.maturity_date.strftime("%Y-%m-%d"),
            }
            for d in rows
        ],
    }


@router.post("/deposits/open")
def open_deposit(req: OpenDepositReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if req.deposit_type == "CD" and req.principal_minor < 20000000:
        raise HTTPException(status_code=400, detail={"code": "CD_MIN_AMOUNT", "message": "大额存单起存金额为 200,000.00 CNY"})
    src = db.execute(select(Account).where(Account.id == req.funding_account_id)).scalar_one_or_none()
    if not src:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "资金转出账户不存在"})
    check_account_access(db, user, src, require_transact=True)

    # Create or reuse user's fixed-deposit subaccount
    dep_acc = db.execute(
        select(Account).where(Account.owner_user_id == user.id, Account.account_type == "FIXED_DEPOSIT", Account.currency == src.currency, Account.status == "ACTIVE")
    ).scalars().first()
    if dep_acc is None:
        dep_acc = Account(
            id=gen_id("acc_"), account_no=f"62284855{abs(hash(gen_id())) % 100000000:08d}",
            owner_user_id=user.id, account_type="FIXED_DEPOSIT", normal_side="CREDIT",
            currency=src.currency, alias=f"极光定期专户 ({src.currency})", status="ACTIVE",
            created_at=now_utc(),
        )
        db.add(dep_acc)
        db.commit()

    apr_bps = _deposit_apr_for_term(req.deposit_type, req.term_months)
    biz_no = generate_biz_no("DEP")

    try:
        with atomic_write_transaction(db, [src.id, dep_acc.id]):
            post_journal(
                db, biz_no=biz_no, journal_type="DEPOSIT",
                description=f"开立{req.deposit_type}定期存款 {req.term_months}个月",
                entries=[
                    EntrySpec(
                        account_id=src.id, direction="DEBIT", amount_minor=req.principal_minor, currency=src.currency,
                        counterparty_account_id=dep_acc.id, counterparty_name=dep_acc.alias,
                        category_code="TRANSFER", is_internal_transfer=True, memo=f"转存定期 ({req.term_months}M)",
                    ),
                    EntrySpec(
                        account_id=dep_acc.id, direction="CREDIT", amount_minor=req.principal_minor, currency=src.currency,
                        counterparty_account_id=src.id, counterparty_name=src.alias,
                        category_code="TRANSFER", is_internal_transfer=True, memo=f"定期本金入账 ({apr_bps / 100:.2f}%)",
                    ),
                ],
                created_by=user.id,
            )
            now = now_utc()
            contract = DepositContract(
                id=gen_id("dep_"), user_id=user.id, funding_account_id=src.id, deposit_account_id=dep_acc.id,
                deposit_type=req.deposit_type, principal_minor=req.principal_minor, currency=src.currency,
                term_months=req.term_months, apr_bps=apr_bps, early_rate_bps=30,
                auto_renew=req.auto_renew, start_date=now, maturity_date=now + timedelta(days=req.term_months * 30),
                status="ACTIVE", biz_no=biz_no, created_at=now,
            )
            db.add(contract)
            db.flush()
            return {"deposit_id": contract.id, "biz_no": biz_no, "apr_bps": apr_bps, "maturity_date": contract.maturity_date.strftime("%Y-%m-%d")}
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


@router.post("/deposits/{deposit_id}/early-withdraw")
def early_withdraw_deposit(deposit_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Early withdrawal: return principal + accrued demand-rate interest (ACT/365) atomically."""
    dep_pre = db.execute(select(DepositContract).where(DepositContract.id == deposit_id, DepositContract.user_id == user.id)).scalar_one_or_none()
    if not dep_pre:
        raise HTTPException(status_code=404, detail={"code": "DEPOSIT_NOT_FOUND", "message": "定存合约不存在"})
    if dep_pre.status != "ACTIVE":
        raise HTTPException(status_code=400, detail={"code": "DEPOSIT_NOT_ACTIVE", "message": f"定存状态为 {dep_pre.status}，不可支取"})

    gl_int_exp = get_system_gl_account(db, "SYS_INTEREST_EXPENSE", dep_pre.currency)
    lock_ids = [dep_pre.funding_account_id, dep_pre.deposit_account_id, gl_int_exp.id]

    try:
        with atomic_write_transaction(db, lock_ids):
            dep = db.execute(select(DepositContract).where(DepositContract.id == deposit_id)).scalar_one()
            if dep.status != "ACTIVE":
                raise LedgerError("DEPOSIT_NOT_ACTIVE", "定存已支取")
            now = now_utc()
            start = dep.start_date
            if start.tzinfo is None:
                from datetime import timezone
                start = start.replace(tzinfo=timezone.utc)
            held_days = max(1, (now - start).days)
            interest_minor = int(
                (Decimal(dep.principal_minor) * Decimal(dep.early_rate_bps) / Decimal(10000) * Decimal(held_days) / Decimal(365))
                .quantize(Decimal("1"), rounding=ROUND_HALF_UP)
            )
            biz_no = generate_biz_no("DWD")
            legs = [
                EntrySpec(
                    account_id=dep.deposit_account_id, direction="DEBIT", amount_minor=dep.principal_minor, currency=dep.currency,
                    counterparty_account_id=dep.funding_account_id, counterparty_name="提前支取转回活期",
                    category_code="TRANSFER", is_internal_transfer=True, memo=f"定存提前支取本金 ({dep.biz_no})",
                ),
                EntrySpec(
                    account_id=dep.funding_account_id, direction="CREDIT", amount_minor=dep.principal_minor, currency=dep.currency,
                    counterparty_account_id=dep.deposit_account_id, counterparty_name="定期存款本金返还",
                    category_code="TRANSFER", is_internal_transfer=True, memo="定存提前支取本金入账",
                ),
            ]
            if interest_minor > 0:
                legs.extend([
                    EntrySpec(
                        account_id=gl_int_exp.id, direction="DEBIT", amount_minor=interest_minor, currency=dep.currency,
                        counterparty_account_id=dep.funding_account_id, counterparty_name=user.full_name,
                        category_code="INVEST_INC", memo=f"定存提前支取活期利息 ({held_days}天 @ {dep.early_rate_bps}bps)",
                    ),
                    EntrySpec(
                        account_id=dep.funding_account_id, direction="CREDIT", amount_minor=interest_minor, currency=dep.currency,
                        counterparty_account_id=gl_int_exp.id, counterparty_name="极光银行结息",
                        category_code="INVEST_INC", memo=f"定存提前支取利息（{held_days}天）",
                    ),
                ])
            journal, _ = post_journal(
                db, biz_no=biz_no, journal_type="DEPOSIT",
                description=f"定存提前支取 ({dep.biz_no})", entries=legs, created_by=user.id,
                skip_balance_check=False,
            )
            dep.status = "EARLY_WITHDRAWN"
            dep.interest_paid_minor = interest_minor
            return {
                "biz_no": biz_no, "journal_id": journal.id, "principal_minor": dep.principal_minor,
                "interest_minor": interest_minor, "total_credited_minor": dep.principal_minor + interest_minor,
                "held_days": held_days, "applied_rate_bps": dep.early_rate_bps,
            }
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


@router.patch("/deposits/{deposit_id}/auto-renew")
def toggle_deposit_autorenew(deposit_id: str, auto_renew: bool, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    dep = db.execute(select(DepositContract).where(DepositContract.id == deposit_id, DepositContract.user_id == user.id)).scalar_one_or_none()
    if not dep:
        raise HTTPException(status_code=404, detail={"code": "DEPOSIT_NOT_FOUND", "message": "定存不存在"})
    dep.auto_renew = auto_renew
    db.commit()
    return {"id": dep.id, "auto_renew": dep.auto_renew}


# ============================================================================
# 3. LOANS (Apply, Schedule w/ T11 Zero-Rate Tail Rounding, Disburse, Repay, Prepay)
# ============================================================================

class LoanApplyReq(BaseModel):
    disbursement_account_id: str
    loan_type: str = "CONSUMER"  # CONSUMER, MORTGAGE, AUTO
    principal_minor: int = Field(..., ge=10000, le=500000000)
    term_months: int = Field(..., ge=1, le=360)
    apr_bps: int = Field(420, ge=0, le=2400)
    repayment_method: str = "EQUAL_INSTALLMENT"  # EQUAL_INSTALLMENT, EQUAL_PRINCIPAL
    auto_disburse_for_sandbox: bool = False


class LoanRepayReq(BaseModel):
    from_account_id: str
    prepay_full: bool = False


@router.get("/loans")
def list_loans(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    loans = db.execute(select(Loan).where(Loan.user_id == user.id).order_by(desc(Loan.created_at))).scalars().all()
    items = []
    for l in loans:
        scheds = db.execute(
            select(LoanSchedule).where(LoanSchedule.loan_id == l.id).order_by(LoanSchedule.period_no)
        ).scalars().all()
        items.append({
            "id": l.id, "biz_no": l.biz_no, "loan_type": l.loan_type,
            "disbursement_account_id": l.disbursement_account_id,
            "principal_minor": l.principal_minor, "remaining_principal_minor": l.remaining_principal_minor,
            "currency": l.currency, "term_months": l.term_months, "apr_bps": l.apr_bps,
            "repayment_method": l.repayment_method, "status": l.status,
            "reject_reason": l.reject_reason,
            "total_interest_minor": sum(s.interest_minor for s in scheds),
            "schedule": [
                {
                    "id": s.id, "period_no": s.period_no, "due_date": s.due_date.strftime("%Y-%m-%d"),
                    "principal_minor": s.principal_minor, "interest_minor": s.interest_minor,
                    "total_minor": s.total_minor, "remaining_after_minor": s.remaining_after_minor,
                    "status": s.status, "paid_biz_no": s.paid_biz_no,
                }
                for s in scheds
            ],
        })
    return {"simulated_credit_limit_minor": 30000000, "items": items}


@router.post("/loans/apply")
def apply_loan(req: LoanApplyReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    acc = db.execute(select(Account).where(Account.id == req.disbursement_account_id)).scalar_one_or_none()
    if not acc:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "收款放款账户不存在"})
    check_account_access(db, user, acc, require_transact=True)

    biz_no = generate_biz_no("LON")
    now = now_utc()
    loan = Loan(
        id=gen_id("lon_"), user_id=user.id, disbursement_account_id=acc.id, loan_type=req.loan_type,
        principal_minor=req.principal_minor, remaining_principal_minor=req.principal_minor,
        currency=acc.currency, term_months=req.term_months, apr_bps=req.apr_bps,
        repayment_method=req.repayment_method, status="PENDING", biz_no=biz_no, created_at=now,
    )
    db.add(loan)
    db.flush()

    sched = compute_loan_schedule(req.principal_minor, req.term_months, req.apr_bps, req.repayment_method, now)
    for r in sched:
        db.add(LoanSchedule(
            id=gen_id("lsc_"), loan_id=loan.id, period_no=r["period_no"], due_date=r["due_date"],
            principal_minor=r["principal_minor"], interest_minor=r["interest_minor"],
            total_minor=r["total_minor"], remaining_after_minor=r["remaining_after_minor"], status="PENDING",
        ))

    if req.auto_disburse_for_sandbox:
        gl_loan = get_system_gl_account(db, "SYS_LOAN_PRINCIPAL", acc.currency)
        db.commit()
        with atomic_write_transaction(db, [acc.id, gl_loan.id]):
            ln_l = db.execute(select(Loan).where(Loan.id == loan.id)).scalar_one()
            post_journal(
                db, biz_no=biz_no, journal_type="LOAN_DISBURSE",
                description=f"{req.loan_type} 模拟贷款放款",
                entries=[
                    EntrySpec(account_id=gl_loan.id, direction="DEBIT", amount_minor=req.principal_minor, currency=acc.currency, counterparty_account_id=acc.id, counterparty_name=user.full_name, category_code="TRANSFER", is_internal_transfer=True, memo="贷款本金投放"),
                    EntrySpec(account_id=acc.id, direction="CREDIT", amount_minor=req.principal_minor, currency=acc.currency, counterparty_account_id=gl_loan.id, counterparty_name="极光银行贷款放款", category_code="TRANSFER", is_internal_transfer=True, memo=f"贷款到账 ({biz_no})"),
                ],
                created_by=user.id,
            )
            ln_l.status = "DISBURSED"
            ln_l.approved_by = "auto_sandbox"
            ln_l.disbursed_at = now_utc()
    else:
        db.add(ApprovalRequest(
            id=gen_id("apr_"), biz_no=biz_no, target_type="LOAN_APPLY", target_id=loan.id,
            requester_user_id=user.id, title=f"{user.full_name} 申请{req.loan_type}贷款 ({req.principal_minor / 100:.2f} {acc.currency})",
            amount_minor=req.principal_minor, currency=acc.currency, required_levels=1, current_level=0,
            status="PENDING", reason="等待运营审批", created_at=now,
        ))
        db.commit()

    return {
        "loan_id": loan.id, "biz_no": biz_no, "status": "DISBURSED" if req.auto_disburse_for_sandbox else "PENDING",
        "schedule": [
            {"period_no": r["period_no"], "principal_minor": r["principal_minor"], "interest_minor": r["interest_minor"], "total_minor": r["total_minor"], "remaining_after_minor": r["remaining_after_minor"]}
            for r in sched
        ],
    }


@router.post("/loans/{loan_id}/repay")
def repay_loan(loan_id: str, req: LoanRepayReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    loan_pre = db.execute(select(Loan).where(Loan.id == loan_id, Loan.user_id == user.id)).scalar_one_or_none()
    if not loan_pre:
        raise HTTPException(status_code=404, detail={"code": "LOAN_NOT_FOUND", "message": "贷款不存在"})
    if loan_pre.status != "DISBURSED":
        raise HTTPException(status_code=400, detail={"code": "LOAN_NOT_DISBURSED", "message": f"贷款状态为 {loan_pre.status}，无法还款"})
    src = db.execute(select(Account).where(Account.id == req.from_account_id)).scalar_one_or_none()
    if not src:
        raise HTTPException(status_code=404, detail={"code": "ACCOUNT_NOT_FOUND", "message": "还款账户不存在"})
    check_account_access(db, user, src, require_transact=True)

    gl_loan = get_system_gl_account(db, "SYS_LOAN_PRINCIPAL", loan_pre.currency)
    gl_int = get_system_gl_account(db, "SYS_INTEREST_INCOME", loan_pre.currency)

    try:
        with atomic_write_transaction(db, [src.id, gl_loan.id, gl_int.id]):
            loan = db.execute(select(Loan).where(Loan.id == loan_id)).scalar_one()
            pending = db.execute(
                select(LoanSchedule).where(LoanSchedule.loan_id == loan.id, LoanSchedule.status == "PENDING").order_by(LoanSchedule.period_no)
            ).scalars().all()
            if not pending or loan.remaining_principal_minor <= 0:
                raise LedgerError("LOAN_ALREADY_PAID", "该笔贷款已全部结清")

            if req.prepay_full:
                pay_princ = loan.remaining_principal_minor
                pay_int = 0
                targets = pending
            else:
                nxt = pending[0]
                pay_princ = nxt.principal_minor
                pay_int = nxt.interest_minor
                targets = [nxt]

            total_pay = pay_princ + pay_int
            biz_no = generate_biz_no("LRP")
            legs = [
                EntrySpec(
                    account_id=src.id, direction="DEBIT", amount_minor=total_pay, currency=loan.currency,
                    counterparty_account_id=gl_loan.id, counterparty_name="极光银行贷款还款",
                    category_code="TRANSFER", is_internal_transfer=False, memo=f"贷款还款 ({loan.biz_no})",
                ),
                EntrySpec(
                    account_id=gl_loan.id, direction="CREDIT", amount_minor=pay_princ, currency=loan.currency,
                    counterparty_account_id=src.id, counterparty_name=user.full_name,
                    category_code="TRANSFER", memo="归还贷款本金",
                ),
            ]
            if pay_int > 0:
                legs.append(EntrySpec(
                    account_id=gl_int.id, direction="CREDIT", amount_minor=pay_int, currency=loan.currency,
                    counterparty_account_id=src.id, counterparty_name=user.full_name,
                    category_code="OTHER", memo="贷款利息收入",
                ))
            journal, _ = post_journal(
                db, biz_no=biz_no, journal_type="LOAN_REPAY",
                description=f"归还贷款 ({loan.biz_no})", entries=legs, created_by=user.id,
            )
            now = now_utc()
            for t in targets:
                t.status = "PAID"
                t.paid_at = now
                t.paid_biz_no = biz_no
            loan.remaining_principal_minor = max(0, loan.remaining_principal_minor - pay_princ)
            if loan.remaining_principal_minor == 0:
                loan.status = "PAID_OFF"
            return {
                "biz_no": biz_no, "journal_id": journal.id, "principal_paid_minor": pay_princ,
                "interest_paid_minor": pay_int, "remaining_principal_minor": loan.remaining_principal_minor,
                "loan_status": loan.status,
            }
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})


# ============================================================================
# 4. WEALTH & SIMULATED MARKETS (Quotes, Watchlist, Buy/Sell, Holdings, PnL)
# ============================================================================

class WealthOrderReq(BaseModel):
    account_id: str
    asset_id: str
    side: str  # BUY, SELL
    quantity_units: str = Field(..., description="Decimal quantity e.g. '10' or '2.5'")


@router.get("/wealth/overview")
def wealth_overview(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    assets = db.execute(select(MarketAsset).order_by(MarketAsset.asset_class, MarketAsset.symbol)).scalars().all()
    watch_ids = {
        r[0] for r in db.execute(select(MarketWatchlist.asset_id).where(MarketWatchlist.user_id == user.id)).all()
    }
    holdings = db.execute(
        select(Holding, MarketAsset).join(MarketAsset, MarketAsset.id == Holding.asset_id).where(Holding.user_id == user.id)
    ).all()
    orders = db.execute(
        select(WealthOrder, MarketAsset).join(MarketAsset, MarketAsset.id == WealthOrder.asset_id).where(WealthOrder.user_id == user.id).order_by(desc(WealthOrder.created_at)).limit(30)
    ).all()

    holding_list = []
    total_mv = 0
    total_cost = 0
    total_realized = 0
    for h, a in holdings:
        if h.quantity_micros <= 0 and h.realized_pnl_minor == 0:
            continue
        mv = int((Decimal(h.quantity_micros) * Decimal(a.price_minor) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        cost = int((Decimal(h.quantity_micros) * Decimal(h.avg_cost_minor) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        unrealized = mv - cost
        total_mv += mv
        total_cost += cost
        total_realized += h.realized_pnl_minor
        holding_list.append({
            "asset_id": a.id, "symbol": a.symbol, "name": a.name, "asset_class": a.asset_class,
            "quantity": f"{Decimal(h.quantity_micros) / Decimal(10000):.4f}",
            "quantity_micros": h.quantity_micros,
            "avg_cost_minor": h.avg_cost_minor, "current_price_minor": a.price_minor,
            "market_value_minor": mv, "cost_basis_minor": cost,
            "unrealized_pnl_minor": unrealized, "realized_pnl_minor": h.realized_pnl_minor,
        })

    return {
        "summary": {
            "market_value_minor": total_mv, "cost_basis_minor": total_cost,
            "unrealized_pnl_minor": total_mv - total_cost, "realized_pnl_minor": total_realized,
        },
        "assets": [
            {
                "id": a.id, "symbol": a.symbol, "name": a.name, "name_en": a.name_en,
                "asset_class": a.asset_class, "currency": a.currency,
                "price_minor": a.price_minor, "prev_close_minor": a.prev_close_minor,
                "change_pct": round((a.price_minor - a.prev_close_minor) * 100 / max(1, a.prev_close_minor), 2),
                "risk_level": a.risk_level, "risk_notice": a.risk_notice,
                "watched": a.id in watch_ids,
                "history": json.loads(a.history_json or "[]"),
                "simulated_as_of": a.simulated_as_of.isoformat() if a.simulated_as_of else now_utc().isoformat(),
            }
            for a in assets
        ],
        "holdings": holding_list,
        "orders": [
            {
                "id": o.id, "biz_no": o.biz_no, "symbol": a.symbol, "asset_name": a.name,
                "side": o.side, "quantity": f"{Decimal(o.quantity_micros) / Decimal(10000):.4f}",
                "unit_price_minor": o.unit_price_minor, "gross_amount_minor": o.gross_amount_minor,
                "fee_minor": o.fee_minor, "realized_pnl_minor": o.realized_pnl_minor,
                "created_at": o.created_at.isoformat(),
            }
            for o, a in orders
        ],
    }


@router.post("/wealth/watchlist/{asset_id}")
def toggle_watchlist(asset_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    ex = db.execute(select(MarketWatchlist).where(MarketWatchlist.user_id == user.id, MarketWatchlist.asset_id == asset_id)).scalar_one_or_none()
    if ex:
        db.delete(ex)
        db.commit()
        return {"watched": False}
    db.add(MarketWatchlist(id=gen_id("wch_"), user_id=user.id, asset_id=asset_id, created_at=now_utc()))
    db.commit()
    return {"watched": True}


@router.post("/wealth/orders")
def place_wealth_order(req: WealthOrderReq, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Atomic simulated wealth BUY/SELL: updates cash account ledger + holding + realized PnL together."""
    side = req.side.upper()
    if side not in ("BUY", "SELL"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_SIDE", "message": "交易方向必须为 BUY 或 SELL"})
    try:
        qty_dec = Decimal(req.quantity_units.strip())
        qty_micros = int((qty_dec * Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except Exception:
        raise HTTPException(status_code=400, detail={"code": "INVALID_QTY", "message": "无效交易份额"})
    if qty_micros <= 0:
        raise HTTPException(status_code=400, detail={"code": "INVALID_QTY", "message": "份额必须大于 0"})

    acc = db.execute(select(Account).where(Account.id == req.account_id)).scalar_one_or_none()
    asset = db.execute(select(MarketAsset).where(MarketAsset.id == req.asset_id)).scalar_one_or_none()
    if not acc or not asset:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "账户或标的资产不存在"})
    check_account_access(db, user, acc, require_transact=True)

    gross_minor = int((Decimal(qty_micros) * Decimal(asset.price_minor) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if gross_minor <= 0:
        raise HTTPException(status_code=400, detail={"code": "AMOUNT_TOO_SMALL", "message": "成交金额过小"})
    fee_minor = max(0, int((Decimal(gross_minor) * Decimal("0.0005")).quantize(Decimal("1"), rounding=ROUND_HALF_UP)))

    gl_wealth = get_system_gl_account(db, "SYS_WEALTH_CLEARING", acc.currency)
    gl_fee = get_system_gl_account(db, "SYS_FEE_INCOME", acc.currency)
    biz_no = generate_biz_no("WLT")

    try:
        with atomic_write_transaction(db, [acc.id, gl_wealth.id, gl_fee.id]):
            holding = db.execute(
                select(Holding).where(Holding.user_id == user.id, Holding.asset_id == asset.id)
            ).scalar_one_or_none()
            realized_pnl = 0

            if side == "BUY":
                total_debit = gross_minor + fee_minor
                legs = [
                    EntrySpec(account_id=acc.id, direction="DEBIT", amount_minor=total_debit, currency=acc.currency, counterparty_account_id=gl_wealth.id, counterparty_name=asset.name, category_code="TRANSFER", is_internal_transfer=True, memo=f"申购/买入 {asset.symbol}"),
                    EntrySpec(account_id=gl_wealth.id, direction="CREDIT", amount_minor=gross_minor, currency=acc.currency, counterparty_account_id=acc.id, counterparty_name=user.full_name, category_code="TRANSFER", is_internal_transfer=True, memo="财富买入清算"),
                ]
                if fee_minor > 0:
                    legs.append(EntrySpec(account_id=gl_fee.id, direction="CREDIT", amount_minor=fee_minor, currency=acc.currency, counterparty_account_id=acc.id, counterparty_name=user.full_name, category_code="OTHER", memo="模拟交易手续费"))
                journal, _ = post_journal(db, biz_no=biz_no, journal_type="WEALTH_BUY", description=f"买入 {asset.name}", entries=legs, created_by=user.id)

                if holding is None:
                    holding = Holding(id=gen_id("hlg_"), user_id=user.id, asset_id=asset.id, quantity_micros=qty_micros, avg_cost_minor=asset.price_minor, realized_pnl_minor=0)
                    db.add(holding)
                else:
                    old_cost = Decimal(holding.quantity_micros) * Decimal(holding.avg_cost_minor)
                    new_cost = Decimal(qty_micros) * Decimal(asset.price_minor)
                    new_qty = holding.quantity_micros + qty_micros
                    holding.avg_cost_minor = int(((old_cost + new_cost) / Decimal(new_qty)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                    holding.quantity_micros = new_qty
            else:
                if holding is None or holding.quantity_micros < qty_micros:
                    raise LedgerError("INSUFFICIENT_HOLDING", "可卖出持仓份额不足")
                net_credit = max(1, gross_minor - fee_minor)
                cost_sold = int((Decimal(qty_micros) * Decimal(holding.avg_cost_minor) / Decimal(10000)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
                realized_pnl = net_credit - cost_sold

                legs = [
                    EntrySpec(account_id=gl_wealth.id, direction="DEBIT", amount_minor=gross_minor, currency=acc.currency, counterparty_account_id=acc.id, counterparty_name=user.full_name, category_code="TRANSFER", is_internal_transfer=True, memo="财富卖出清算"),
                    EntrySpec(account_id=acc.id, direction="CREDIT", amount_minor=net_credit, currency=acc.currency, counterparty_account_id=gl_wealth.id, counterparty_name=asset.name, category_code="INVEST_INC" if realized_pnl > 0 else "TRANSFER", is_internal_transfer=True, memo=f"赎回/卖出 {asset.symbol}"),
                ]
                if fee_minor > 0:
                    legs.append(EntrySpec(account_id=gl_fee.id, direction="CREDIT", amount_minor=fee_minor, currency=acc.currency, counterparty_account_id=acc.id, counterparty_name=user.full_name, category_code="OTHER", memo="模拟赎回手续费"))
                journal, _ = post_journal(db, biz_no=biz_no, journal_type="WEALTH_SELL", description=f"卖出 {asset.name}", entries=legs, created_by=user.id)

                holding.quantity_micros -= qty_micros
                holding.realized_pnl_minor += realized_pnl

            order = WealthOrder(
                id=gen_id("wlo_"), biz_no=biz_no, user_id=user.id, account_id=acc.id, asset_id=asset.id,
                side=side, quantity_micros=qty_micros, unit_price_minor=asset.price_minor,
                gross_amount_minor=gross_minor, fee_minor=fee_minor, realized_pnl_minor=realized_pnl,
                journal_id=journal.id, created_at=now_utc(),
            )
            db.add(order)
            db.flush()
            return {
                "biz_no": biz_no, "journal_id": journal.id, "side": side,
                "gross_amount_minor": gross_minor, "fee_minor": fee_minor,
                "realized_pnl_minor": realized_pnl,
                "holding_quantity_micros": holding.quantity_micros,
                "holding_realized_pnl_minor": holding.realized_pnl_minor,
            }
    except LedgerError as e:
        raise HTTPException(status_code=e.status_code, detail={"code": e.code, "message": e.message})
