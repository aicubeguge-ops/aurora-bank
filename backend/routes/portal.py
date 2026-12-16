from __future__ import annotations

from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from backend.config import now_utc
from backend.database import get_db
from backend.deps import get_optional_user
from backend.ledger import generate_biz_no
from backend.models import FxRate, PortalContent, Product, ProductVersion, SupportTicket, User, gen_id
from backend.seed import compute_loan_schedule

router = APIRouter(prefix="/api/v1/portal", tags=["Portal & Products"])


class SupportTicketReq(BaseModel):
    contact_email: str = Field(..., min_length=4, max_length=120)
    category: str = "GENERAL"
    subject: str = Field(..., min_length=2, max_length=180)
    description: str = Field(..., min_length=4, max_length=2000)


class LoanCalcReq(BaseModel):
    principal_minor: int = Field(..., gt=0)
    term_months: int = Field(..., ge=1, le=360)
    apr_bps: int = Field(..., ge=0, le=3600)
    method: str = "EQUAL_INSTALLMENT"


class DepositCalcReq(BaseModel):
    principal_minor: int = Field(..., gt=0)
    term_months: int = Field(..., ge=1, le=60)
    apr_bps: int = Field(..., ge=0, le=2000)


@router.get("/overview")
def portal_overview(db: Session = Depends(get_db)):
    fx = db.execute(select(FxRate).order_by(FxRate.base_currency, FxRate.quote_currency)).scalars().all()
    contents = db.execute(
        select(PortalContent).where(PortalContent.published == True).order_by(desc(PortalContent.published_at))
    ).scalars().all()
    featured_products = db.execute(
        select(Product).where(Product.status == "ACTIVE", Product.featured == True).order_by(Product.code)
    ).scalars().all()
    all_products_count = len(db.execute(select(Product.id).where(Product.status == "ACTIVE")).all())

    return {
        "sandbox_notice_zh": "模拟环境 · 无真实资金效力",
        "sandbox_notice_en": "Sandbox Environment · No Real Monetary Value",
        "simulated_as_of": now_utc().isoformat(),
        "total_products": all_products_count,
        "fx_rates": [
            {
                "base": r.base_currency,
                "quote": r.quote_currency,
                "rate_str": r.rate_str,
                "simulated_as_of": r.simulated_as_of.isoformat() if r.simulated_as_of else now_utc().isoformat(),
            }
            for r in fx
        ],
        "deposit_rates": [
            {"term_zh": "活期储蓄", "term_en": "Demand Savings", "apr_pct": "0.35%", "bps": 35},
            {"term_zh": "3 个月定期", "term_en": "3M Fixed", "apr_pct": "1.65%", "bps": 165},
            {"term_zh": "6 个月定期", "term_en": "6M Fixed", "apr_pct": "1.85%", "bps": 185},
            {"term_zh": "1 年期定期", "term_en": "12M Fixed", "apr_pct": "2.15%", "bps": 215},
            {"term_zh": "3 年大额存单", "term_en": "3Y CD (20万起)", "apr_pct": "2.85%", "bps": 285},
        ],
        "featured_products": [_serialize_product(p) for p in featured_products],
        "announcements": [_serialize_content(c) for c in contents if c.content_type == "ANNOUNCEMENT"],
        "news": [_serialize_content(c) for c in contents if c.content_type == "NEWS"],
        "help": [_serialize_content(c) for c in contents if c.content_type == "HELP"],
        "promos": [_serialize_content(c) for c in contents if c.content_type == "PROMO"],
    }


def _serialize_product(p: Product) -> dict:
    return {
        "id": p.id,
        "code": p.code,
        "category": p.category,
        "name_zh": p.name_zh,
        "name_en": p.name_en,
        "summary_zh": p.summary_zh,
        "summary_en": p.summary_en,
        "eligibility_zh": p.eligibility_zh,
        "fee_desc_zh": p.fee_desc_zh,
        "example_zh": p.example_zh,
        "current_rate_bps": p.current_rate_bps,
        "current_rate_pct": f"{p.current_rate_bps / 100:.2f}%",
        "current_fee_minor": p.current_fee_minor,
        "status": p.status,
        "featured": p.featured,
    }


def _serialize_content(c: PortalContent) -> dict:
    return {
        "id": c.id,
        "content_type": c.content_type,
        "title_zh": c.title_zh,
        "title_en": c.title_en,
        "body_zh": c.body_zh,
        "body_en": c.body_en,
        "tag": c.tag,
        "published_at": c.published_at.isoformat() if c.published_at else None,
    }


@router.get("/products")
def list_products(category: Optional[str] = None, q: Optional[str] = None, db: Session = Depends(get_db)):
    stmt = select(Product).where(Product.status == "ACTIVE").order_by(Product.category, Product.code)
    if category and category != "ALL":
        stmt = stmt.where(Product.category == category)
    rows = db.execute(stmt).scalars().all()
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in r.name_zh.lower() or ql in r.name_en.lower() or ql in r.summary_zh.lower()]
    return {"items": [_serialize_product(p) for p in rows]}


@router.get("/products/{product_id}")
def get_product_detail(product_id: str, db: Session = Depends(get_db)):
    p = db.execute(select(Product).where((Product.id == product_id) | (Product.code == product_id))).scalar_one_or_none()
    if not p:
        raise HTTPException(status_code=404, detail={"code": "PRODUCT_NOT_FOUND", "message": "产品不存在"})
    versions = db.execute(
        select(ProductVersion).where(ProductVersion.product_id == p.id).order_by(desc(ProductVersion.version_no))
    ).scalars().all()
    return {
        "product": _serialize_product(p),
        "versions": [
            {
                "version_no": v.version_no,
                "rate_bps": v.rate_bps,
                "rate_pct": f"{v.rate_bps / 100:.2f}%",
                "fee_minor": v.fee_minor,
                "notes": v.notes,
                "effective_from": v.effective_from.isoformat() if v.effective_from else None,
            }
            for v in versions
        ],
    }


@router.post("/calculators/loan")
def calc_loan(req: LoanCalcReq):
    sched = compute_loan_schedule(req.principal_minor, req.term_months, req.apr_bps, req.method, now_utc())
    total_interest = sum(r["interest_minor"] for r in sched)
    total_principal = sum(r["principal_minor"] for r in sched)
    return {
        "principal_minor": req.principal_minor,
        "term_months": req.term_months,
        "apr_bps": req.apr_bps,
        "method": req.method,
        "total_principal_minor": total_principal,
        "total_interest_minor": total_interest,
        "total_repayment_minor": total_principal + total_interest,
        "first_month_minor": sched[0]["total_minor"] if sched else 0,
        "schedule": [
            {
                "period_no": r["period_no"],
                "due_date": r["due_date"].strftime("%Y-%m-%d"),
                "principal_minor": r["principal_minor"],
                "interest_minor": r["interest_minor"],
                "total_minor": r["total_minor"],
                "remaining_after_minor": r["remaining_after_minor"],
            }
            for r in sched[:60]
        ],
    }


@router.post("/calculators/deposit")
def calc_deposit(req: DepositCalcReq):
    days = req.term_months * 30
    interest = int(
        (Decimal(req.principal_minor) * Decimal(req.apr_bps) / Decimal(10000) * Decimal(days) / Decimal(365))
        .quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    )
    return {
        "principal_minor": req.principal_minor,
        "term_months": req.term_months,
        "days_basis": f"ACT/365 ({days}天模拟)",
        "rounding_rule": "四舍五入至分 (ROUND_HALF_UP)",
        "early_withdrawal_rule": "提前支取按模拟活期利率 0.30% (ACT/365) 计息",
        "apr_bps": req.apr_bps,
        "estimated_interest_minor": interest,
        "maturity_total_minor": req.principal_minor + interest,
    }


@router.post("/tickets")
def create_support_ticket(
    req: SupportTicketReq,
    user: Optional[User] = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    t = SupportTicket(
        id=gen_id("tkt_"),
        ticket_no=generate_biz_no("CS"),
        user_id=user.id if user else None,
        contact_email=req.contact_email.strip(),
        category=req.category,
        subject=req.subject.strip(),
        description=req.description.strip(),
        status="OPEN",
        created_at=now_utc(),
    )
    db.add(t)
    db.commit()
    return {"ticket_no": t.ticket_no, "id": t.id, "status": t.status}


@router.get("/tickets")
def list_my_tickets(user: Optional[User] = Depends(get_optional_user), db: Session = Depends(get_db)):
    if not user:
        return {"items": []}
    rows = db.execute(
        select(SupportTicket).where(SupportTicket.user_id == user.id).order_by(desc(SupportTicket.created_at)).limit(30)
    ).scalars().all()
    return {
        "items": [
            {
                "id": t.id,
                "ticket_no": t.ticket_no,
                "category": t.category,
                "subject": t.subject,
                "description": t.description,
                "status": t.status,
                "admin_reply": t.admin_reply,
                "created_at": t.created_at.isoformat() if t.created_at else None,
            }
            for t in rows
        ]
    }
