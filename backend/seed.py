from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

from sqlalchemy import func, insert, select

from backend.config import settings
from backend.database import Base, SessionLocal, configure_database, engine
from backend.ledger import (
    SUPPORTED_CURRENCIES,
    ensure_system_gl_accounts,
    run_reconciliation,
)
from backend.models import (
    Account,
    AccountMember,
    ApprovalAction,
    ApprovalRequest,
    AuditLog,
    Budget,
    Card,
    Category,
    CreditStatement,
    DepositContract,
    Enterprise,
    EnterpriseMember,
    FxRate,
    Hold,
    Holding,
    LedgerEntry,
    LedgerJournal,
    Loan,
    LoanSchedule,
    MarketAsset,
    MarketWatchlist,
    Notification,
    Payee,
    PayrollBatch,
    PayrollItem,
    PointsLedger,
    PortalContent,
    Product,
    ProductVersion,
    SavingsGoal,
    ScheduledTransfer,
    SupportTicket,
    SystemParam,
    TransferOrder,
    User,
    UtilityAutoPay,
    UtilityBill,
    WealthOrder,
)
from backend.security import hash_password, mask_card_no


CATEGORIES_SEED = [
    ("SALARY", "薪资收入", "Salary", "INCOME", "#10B981", "wallet"),
    ("BONUS", "奖金分红", "Bonus & Dividend", "INCOME", "#059669", "sparkles"),
    ("INVEST_INC", "理财收益", "Investment Return", "INCOME", "#14B8A6", "trending-up"),
    ("FREELANCE", "咨询兼职", "Consulting", "INCOME", "#0EA5E9", "briefcase"),
    ("DINING", "餐饮美食", "Dining", "EXPENSE", "#2457F5", "utensils"),
    ("GROCERIES", "生鲜超市", "Groceries", "EXPENSE", "#3B82F6", "shopping-cart"),
    ("TRANSPORT", "交通出行", "Transport", "EXPENSE", "#6366F1", "car"),
    ("HOUSING", "房租物业", "Housing", "EXPENSE", "#7657FF", "home"),
    ("UTILITIES", "水电燃气", "Utilities", "EXPENSE", "#8B5CF6", "zap"),
    ("SHOPPING", "服饰百货", "Shopping", "EXPENSE", "#EC4899", "shopping-bag"),
    ("DIGITAL", "数码电器", "Electronics", "EXPENSE", "#06B6D4", "smartphone"),
    ("TRAVEL", "差旅酒店", "Travel", "EXPENSE", "#F59E0B", "plane"),
    ("HEALTH", "医疗健康", "Healthcare", "EXPENSE", "#EF4444", "heart"),
    ("EDUCATION", "教育培训", "Education", "EXPENSE", "#10B981", "book"),
    ("ENTERTAIN", "影音娱乐", "Entertainment", "EXPENSE", "#A855F7", "film"),
    ("SUBSCRIPTION", "会员订阅", "Subscriptions", "EXPENSE", "#64748B", "repeat"),
    ("FITNESS", "运动健身", "Fitness", "EXPENSE", "#22C55E", "activity"),
    ("INSURANCE", "保险保障", "Insurance", "EXPENSE", "#0284C7", "shield"),
    ("GIFT", "人情礼金", "Gifts", "EXPENSE", "#F97316", "gift"),
    ("TRANSFER", "资金转账", "Transfer", "TRANSFER", "#475569", "arrow-right-left"),
    ("CC_REPAY", "信用卡还款", "Card Repayment", "TRANSFER", "#334155", "credit-card"),
    ("OTHER", "其他收支", "Other", "EXPENSE", "#94A3B8", "tag"),
]

CARD_SKINS = [
    "aurora_blue",
    "obsidian_black",
    "champagne_gold",
    "starlight_purple",
    "glacier_silver",
    "emerald_green",
]

PRODUCTS_SEED = [
    # SAVINGS (3)
    ("SAV-LIVE-01", "SAVINGS", "极光智享活期", "Aurora Smart Savings", "灵活存取，每日模拟计息，支持自动归集与目标储蓄。", "Flexible liquidity with daily simulated accrual.", "年满18周岁个人客户", "免账户管理费、免行内转账手续费", "存入 100,000 元，按模拟年化 0.35% 计息，年收益约 350.00 元", 35, 0, True),
    ("SAV-MULTI-02", "SAVINGS", "极光全球多币种账户", "Aurora Multi-Currency", "一户覆盖 CNY/USD/EUR/HKD/GBP/JPY 六大主流币种。", "Six major currencies in one unified sandbox account.", "已完成模拟身份认证的个人用户", "零开户费，换汇采用实时模拟牌价", "持有 10,000 USD 可一键锁价兑换 CNY", 50, 0, True),
    ("SAV-JOINT-03", "SAVINGS", "极光家庭联名账户", "Aurora Family Joint Account", "支持双人共管家庭开支，区分查看与动账权限。", "Shared household account with granular member permissions.", "任意两名已认证个人用户", "免年费与月费", "成员 A 与 B 共同管理育儿及房贷资金", 40, 0, False),
    # DEBIT_CARD (3)
    ("DEB-AURORA-01", "DEBIT_CARD", "极光蓝标准借记卡", "Aurora Blue Debit", "经典折叠光带卡面，支持境内外模拟消费与限额自控。", "Signature folded ribbon debit card with real-time limits.", "极光活期账户持有人", "首卡免工本费，免年费", "单笔限额最高可调至 50,000 元", 0, 0, True),
    ("DEB-OBSIDIAN-02", "DEBIT_CARD", "曜石黑尊享借记卡", "Obsidian Black Debit", "金属拉丝质感卡面，优先体验高额跨行通道。", "Brushed metallic skin with higher daily limits.", "日均模拟资产满 50,000 元", "免年费，模拟跨行免前 10 笔手续费", "支持一键锁卡与挂失补卡", 0, 0, False),
    ("DEB-GLACIER-03", "DEBIT_CARD", "冰川银青年借记卡", "Glacier Silver Debit", "极简银白卡面，自带消费预算与订阅提醒。", "Minimalist card with built-in budget alerts.", "个人标准客户", "终身免年费", "支持网付开关与境外消费独立管控", 0, 0, False),
    # CREDIT_CARD (3)
    ("CRD-AURORA-01", "CREDIT_CARD", "极光白金信用卡", "Aurora Platinum Credit", "最长 50 天模拟免息期，消费双倍积分，灵活账单分期。", "Up to 50 days grace period, 2x points & flexible installments.", "模拟信用评分良好", "模拟年费 300 元（刷满 6 笔免除）", "账单 6,000 元分 6 期，每期本金 1,000 元，模拟分期费率 0.60%/期", 1825, 0, True),
    ("CRD-GOLD-02", "CREDIT_CARD", "香槟金商旅信用卡", "Champagne Gold Travel", "差旅餐饮消费 3 倍积分，支持自动全额或最低还款。", "3x points on travel & dining with auto-repay.", "月模拟收入 10,000 元以上", "首年免年费", "积分可兑换航空里程或抵扣模拟账单", 1825, 0, False),
    ("CRD-STAR-03", "CREDIT_CARD", "星空紫数字信用卡", "Starlight Purple Digital", "即时核发虚拟卡面，线上支付安全可控。", "Instant virtual card issuance for online spending.", "已认证个人用户", "终身免年费", "消费 1,200 元可一键转为 3/6/12 期分期", 1825, 0, False),
    # FIXED_DEPOSIT (4)
    ("FIX-3M-01", "FIXED_DEPOSIT", "极光季享定存（3个月）", "3M Fixed Deposit", "短期稳健锁定收益，支持到期自动续存。", "3-month term deposit with optional auto-renewal.", "1,000 元起存", "无手续费；提前支取按模拟活期 0.30% 计息", "存入 50,000 元，年化 1.65%（ACT/365），到期利息约 203.42 元", 165, 0, False),
    ("FIX-6M-02", "FIXED_DEPOSIT", "极光半年定存（6个月）", "6M Fixed Deposit", "中期流动与收益均衡配置。", "6-month balanced fixed term deposit.", "1,000 元起存", "无手续费；提前支取按 0.30% 计息", "存入 100,000 元，年化 1.85%，到期利息约 912.33 元", 185, 0, False),
    ("FIX-12M-03", "FIXED_DEPOSIT", "极光年丰定存（1年期）", "12M Fixed Deposit", "主力定期储蓄产品，计息透明可随时试算。", "Flagship 1-year fixed deposit with transparent accrual.", "1,000 元起存", "无手续费；支持到期续存提醒", "存入 100,000 元，年化 2.15%，到期利息 2,150.00 元", 215, 0, True),
    ("CD-36M-04", "FIXED_DEPOSIT", "极光大额存单（3年期）", "3Y Certificate of Deposit", "20 万元起存，享更高模拟固定年化利率。", "High-yield 3-year CD starting at 200,000 CNY.", "200,000 元起存", "无手续费；提前支取按活期计息", "存入 200,000 元，年化 2.85%，3 年模拟利息 17,100.00 元", 285, 0, True),
    # PERSONAL_LOAN (3)
    ("LON-CON-01", "PERSONAL_LOAN", "极光随心消费贷", "Aurora Flex Personal Loan", "纯线上模拟授信，支持等额本息与等额本金，随借随还。", "Flexible online consumer credit with early repayment.", "已完成身份认证的个人客户", "无放款手续费，提前还款零违约金", "借款 30,000 元 12 期，年化 4.20%，月供约 2,557.28 元", 420, 0, True),
    ("LON-ZERO-02", "PERSONAL_LOAN", "极光零息体验分期贷", "Aurora 0% Promo Loan", "面向新用户的零利率免息分期体验产品，精确处理末期尾差。", "Zero-interest promotional loan with cent-accurate tail adjustment.", "所有个人模拟用户", "0% 利率、0 手续费", "借款 1,000 元分 3 期：前两期 333.33 元，末期 333.34 元，总利息 0 元", 0, 0, True),
    ("LON-EDU-03", "PERSONAL_LOAN", "极光进修助学贷", "Aurora Education Loan", "专享优惠模拟利率，助力职业提升。", "Preferential rate for education financing.", "个人认证用户", "无额外服务费", "借款 50,000 元 24 期，年化 3.45%", 345, 0, False),
    # MORTGAGE (3)
    ("MTG-FIRST-01", "MORTGAGE", "极光首套住房按揭贷", "First-Home Mortgage", "最长 30 年模拟按揭试算，支持 LPR 联动与提前还本。", "Long-term simulated mortgage up to 30 years.", "个人认证用户（模拟购房场景）", "免评估费（模拟）", "贷款 1,000,000 元 360 期，年化 3.30%，等额本息月供约 4,379.57 元", 330, 0, True),
    ("MTG-IMP-02", "MORTGAGE", "极光改善型住房贷款", "Upgrade Home Mortgage", "支持等额本金逐月递减压力，透明展示总利息。", "Equal principal or equal installment home loan.", "个人认证用户", "无提前还款罚息", "贷款 800,000 元 240 期，年化 3.65%", 365, 0, False),
    ("MTG-REN-03", "MORTGAGE", "极光家装分期贷", "Home Renovation Loan", "专为房屋装修打造的 1–5 年期模拟贷款。", "1-5 year renovation financing.", "个人认证用户", "无手续费", "贷款 150,000 元 36 期，年化 3.80%", 380, 0, False),
    # AUTO_LOAN (3)
    ("AUT-EV-01", "AUTO_LOAN", "极光新能源绿行车贷", "EV Green Auto Loan", "新能源车专属低息模拟金融方案。", "Preferential EV financing plan.", "个人认证用户", "零金融服务费", "贷款 200,000 元 36 期，年化 2.99%", 299, 0, True),
    ("AUT-STD-02", "AUTO_LOAN", "极光标准汽车消费贷", "Standard Auto Loan", "灵活 12–60 期期限选择，快速审批模拟放款。", "Flexible 12-60 month auto loan.", "个人认证用户", "无额外收费", "贷款 150,000 元 36 期，年化 3.90%", 390, 0, False),
    ("AUT-USED-03", "AUTO_LOAN", "极光认证二手车贷", "Certified Pre-Owned Auto Loan", "透明利率与还款计划，随时试算剩余本金。", "Transparent used vehicle financing.", "个人认证用户", "无隐形费用", "贷款 100,000 元 24 期，年化 4.50%", 450, 0, False),
    # INVESTMENT (4)
    ("INV-FUND-01", "INVESTMENT", "极光稳健债基组合", "Aurora Bond Fund", "R2 中低风险模拟债券基金，适合稳健配置。", "R2 simulated bond fund portfolio.", "完成风险测评用户", "模拟申购费 0.10%", "可随时申购赎回，资金与持仓同步记账", 380, 0, True),
    ("INV-EQ-02", "INVESTMENT", "极光科技成长ETF", "Aurora Tech ETF", "R4 模拟权益指数基金，跟踪可复现模拟行情。", "R4 simulated tech equity ETF.", "平衡型及以上用户", "模拟交易费 0.05%", "按实时模拟净值成交并计算持仓成本与盈亏", 850, 0, True),
    ("INV-GOLD-03", "INVESTMENT", "极光积存金", "Aurora Gold Accumulation", "1 克起模拟配置黄金资产，支持随时变现。", "Simulated gold investment tracking reproducible prices.", "所有个人用户", "买卖点差模拟 0.15%", "支持查看历史净值曲线与已实现收益", 520, 0, False),
    ("INV-BOND-04", "INVESTMENT", "极光国债精选", "Aurora Sovereign Bond", "R1 低风险模拟利率债产品。", "R1 low-risk sovereign bond simulation.", "所有个人用户", "免交易手续费", "稳健固收基石资产", 245, 0, False),
    # FX (3)
    ("FX-SPOT-01", "FX", "极光实时结售汇", "Aurora Spot FX", "支持 USD/EUR/HKD/GBP/JPY 对人民币锁价兑换，回单永久保留成交汇率快照。", "Instant FX conversion with locked quote snapshots.", "多币种账户持有人", "模拟零手续费或低点差", "100 USD 按 7.20 兑换 720.00 CNY，双币种独立借贷平衡", 0, 0, True),
    ("FX-REMIT-02", "FX", "极光模拟跨境汇款", "Aurora Global Transfer", "透明展示源币种、目标币种、汇率、手续费与预计到账时间。", "Wise-style transparent fee & arrival breakdown.", "多币种账户持有人", "按笔展示明确费用", "支持查看完整多币种回单", 0, 1500, False),
    ("FX-ALERT-03", "FX", "汇率牌价看板", "FX Rate Monitor", "标注模拟时间的实时牌价参考与换汇试算。", "Timestamped simulated FX rate board.", "所有用户", "免费", "支持历史汇率快照核验", 0, 0, False),
    # CORPORATE (3)
    ("CRP-BASIC-01", "CORPORATE", "极光企业基本结算户", "Corporate Settlement Account", "支持企业对公收付、银企对账、多级审批与审计追踪。", "Enterprise treasury account with multi-level approvals.", "企业认证客户", "免开户费，对公标准手续费", "经办人与审批人职责分离，杜绝自批", 25, 0, True),
    ("CRP-PAYROLL-02", "CORPORATE", "极光薪税代发平台", "Corporate Payroll Batch", "支持 CSV 模板导入、逐行预检错误定位、在线修正与失败行独立重试。", "CSV payroll upload, row-level precheck, inline fix & safe retry.", "企业认证客户", "代发免手续费（模拟）", "预检有错整批不扣款，审批通过后仅执行一次", 0, 0, True),
    ("CRP-CASH-03", "CORPORATE", "企业现金流与司库报表", "Corporate Treasury Analytics", "多维度监控企业收入、支出、代发汇总与可导出对账单。", "Enterprise cashflow dashboard and audit reports.", "企业认证客户", "免费增值服务", "支持按业务编号全链路追溯审批与入账分录", 0, 0, False),
]

MARKET_ASSETS_SEED = [
    ("AURBOND", "极光安盈纯债A", "Aurora Pure Bond A", "FUND", "CNY", 1285, "R2"),
    ("AURTECH", "极光创新科技ETF", "Aurora Tech Growth ETF", "STOCK", "CNY", 4820, "R4"),
    ("AURCSI3", "极光沪深核心300", "Aurora Core 300 Index", "FUND", "CNY", 3960, "R3"),
    ("AURGOLD", "极光实物积存金", "Aurora Gold Spot (g)", "GOLD", "CNY", 61850, "R3"),
    ("AURGOVT", "极光十年期国债模拟", "Aurora 10Y Treasury", "BOND", "CNY", 10340, "R1"),
    ("AURGLBL", "极光全球红利精选", "Aurora Global Dividend", "FUND", "CNY", 2150, "R3"),
    ("AURSEMI", "极光半导体先锋", "Aurora Semiconductor", "STOCK", "CNY", 7450, "R5"),
    ("AURUSDC", "美元/人民币外汇模拟", "USD/CNY FX Tracker", "FX", "CNY", 72000, "R3"),
]

FX_RATES_SEED = [
    ("USD", "CNY", "7.200000"),
    ("CNY", "USD", "0.138889"),
    ("EUR", "CNY", "7.820000"),
    ("CNY", "EUR", "0.127877"),
    ("HKD", "CNY", "0.925000"),
    ("CNY", "HKD", "1.081081"),
    ("GBP", "CNY", "9.120000"),
    ("CNY", "GBP", "0.109649"),
    ("JPY", "CNY", "0.048000"),
    ("CNY", "JPY", "20.833333"),
    ("EUR", "USD", "1.086111"),
    ("USD", "EUR", "0.920716"),
]

SURNAMES = ["林", "陈", "张", "李", "王", "周", "吴", "徐", "孙", "马", "朱", "胡", "郭", "何", "高", "罗", "郑", "梁", "谢", "宋"]
GIVEN_NAMES = ["知行", "明远", "清欢", "子墨", "嘉禾", "思源", "星河", "云舒", "景行", "若汐", "宇航", "安然", "书瑶", "博文", "诗涵", "浩宇", "锦程", "语桐", "泽宇", "初夏"]
MERCHANTS_BY_CAT = {
    "DINING": ["星光精品咖啡", "江南雅苑餐厅", "极光食堂", "悦味轻食", "山海日料"],
    "GROCERIES": ["盒马鲜生模拟店", "山姆精选超市", "绿洲有机生鲜", "邻里便利店"],
    "TRANSPORT": ["城市地铁通", "极光出行快车", "高铁票务中心", "云停智慧停车"],
    "HOUSING": ["泊寓品质公寓", "万象物业服务中心", "翠湖家园租房"],
    "UTILITIES": ["国家电网模拟缴费", "城市供水集团", "华润燃气模拟", "极光光纤宽带"],
    "SHOPPING": ["优衣库概念店", "极光百货商城", "无印生活馆", "运动旗舰店"],
    "DIGITAL": ["极光数码官方店", "云端配件商城", "音频实验室"],
    "TRAVEL": ["国航模拟票务", "柏悦精选酒店", "高铁商旅管家"],
    "HEALTH": ["仁和健康体检", "益丰大药房", "口腔护理中心"],
    "EDUCATION": ["极光在线学院", "得到知识订阅", "英语精进课堂"],
    "ENTERTAIN": ["万达影城模拟", "云音乐黑胶", "美术馆票务"],
    "SUBSCRIPTION": ["云存储 Pro 月费", "视频会员自动续费", "音乐会员订阅", "效率工具年卡"],
    "FITNESS": ["乐刻健身月卡", "城市游泳馆", "羽毛球运动中心"],
    "INSURANCE": ["极光健康守护险", "家财安心保障"],
    "GIFT": ["花艺礼品坊", "节日礼盒专营"],
}


def compute_loan_schedule(
    principal_minor: int,
    term_months: int,
    apr_bps: int,
    method: str,
    start_date: datetime,
) -> list[dict]:
    """Exact Decimal repayment schedule with cent rounding and tail-period reconciliation."""
    rows: list[dict] = []
    remaining = principal_minor
    monthly_rate = Decimal(apr_bps) / Decimal(10000) / Decimal(12)

    if apr_bps == 0:
        base_principal = principal_minor // term_months
        for m in range(1, term_months + 1):
            p = remaining if m == term_months else base_principal
            remaining -= p
            rows.append({
                "period_no": m,
                "due_date": start_date + timedelta(days=30 * m),
                "principal_minor": p,
                "interest_minor": 0,
                "total_minor": p,
                "remaining_after_minor": remaining,
            })
        return rows

    if method == "EQUAL_PRINCIPAL":
        base_principal = principal_minor // term_months
        for m in range(1, term_months + 1):
            interest = int((Decimal(remaining) * monthly_rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            p = remaining if m == term_months else base_principal
            remaining -= p
            rows.append({
                "period_no": m,
                "due_date": start_date + timedelta(days=30 * m),
                "principal_minor": p,
                "interest_minor": interest,
                "total_minor": p + interest,
                "remaining_after_minor": remaining,
            })
    else:
        # EQUAL_INSTALLMENT (PMT formula in high-precision Decimal)
        one_plus_r_n = (Decimal(1) + monthly_rate) ** term_months
        pmt_dec = Decimal(principal_minor) * monthly_rate * one_plus_r_n / (one_plus_r_n - Decimal(1))
        pmt = int(pmt_dec.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        for m in range(1, term_months + 1):
            interest = int((Decimal(remaining) * monthly_rate).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            if m == term_months:
                p = remaining
            else:
                p = max(0, min(remaining, pmt - interest))
            remaining -= p
            rows.append({
                "period_no": m,
                "due_date": start_date + timedelta(days=30 * m),
                "principal_minor": p,
                "interest_minor": interest,
                "total_minor": p + interest,
                "remaining_after_minor": remaining,
            })
    return rows


def run_seed(
    *,
    db_url: str | None = None,
    seed_val: int | None = None,
    base_date_str: str | None = None,
    reset: bool = False,
) -> dict:
    t0 = time.time()
    if db_url:
        configure_database(db_url)

    from backend.database import engine as active_engine, SessionLocal as ActiveSession

    if reset:
        Base.metadata.drop_all(bind=active_engine)
    Base.metadata.create_all(bind=active_engine)

    rng = random.Random(seed_val if seed_val is not None else settings.seed_random_seed)
    base_dt = datetime.strptime(base_date_str or settings.seed_base_date, "%Y-%m-%d").replace(
        hour=12, minute=0, second=0, tzinfo=timezone.utc
    )

    db = ActiveSession()
    try:
        existing_users = db.execute(select(func.count(User.id))).scalar_one()
        if existing_users > 0 and not reset:
            recon = run_reconciliation(db)
            return {
                "skipped": True,
                "message": "Database already seeded; preserving existing data.",
                "counts": {"users": int(existing_users)},
                "reconciliation": recon,
            }

        # Precompute shared password hash once (fast & deterministic)
        demo_pw_hash = hash_password("Aurora@2026")

        # 1. System GL Accounts
        gl_accounts = ensure_system_gl_accounts(db, SUPPORTED_CURRENCIES)
        db.commit()

        # 2. Categories (22)
        for code, zh, en, kind, color, icon in CATEGORIES_SEED:
            db.add(Category(id=f"cat_{code.lower()}", code=code, name_zh=zh, name_en=en, kind=kind, color=color, icon=icon))

        # 3. FX Rates
        for base_c, quote_c, r_str in FX_RATES_SEED:
            db.add(FxRate(
                id=f"fxr_{base_c}_{quote_c}",
                base_currency=base_c,
                quote_currency=quote_c,
                rate_str=r_str,
                spread_bps=0,
                simulated_as_of=base_dt,
                updated_by="system",
            ))

        # 4. Products (32) + Product Versions
        product_objs: list[Product] = []
        for idx, (code, cat, nzh, nen, szh, sen, elig, fee_d, ex_d, rate_bps, fee_m, feat) in enumerate(PRODUCTS_SEED, 1):
            pid = f"prd_{idx:03d}"
            p = Product(
                id=pid, code=code, category=cat, name_zh=nzh, name_en=nen,
                summary_zh=szh, summary_en=sen, eligibility_zh=elig,
                fee_desc_zh=fee_d, example_zh=ex_d, current_rate_bps=rate_bps,
                current_fee_minor=fee_m, status="ACTIVE", featured=feat,
                created_at=base_dt - timedelta(days=400),
            )
            db.add(p)
            product_objs.append(p)
            db.add(ProductVersion(
                id=f"pvr_{idx:03d}_v1",
                product_id=pid, version_no=1, rate_bps=max(0, rate_bps - 10 if rate_bps > 20 else rate_bps),
                fee_minor=fee_m, notes="初始发行版本", effective_from=base_dt - timedelta(days=365),
                created_by="usr_admin", created_at=base_dt - timedelta(days=365),
            ))
            db.add(ProductVersion(
                id=f"pvr_{idx:03d}_v2",
                product_id=pid, version_no=2, rate_bps=rate_bps,
                fee_minor=fee_m, notes="2026 Q4 利率调整版本", effective_from=base_dt - timedelta(days=60),
                created_by="usr_admin", created_at=base_dt - timedelta(days=60),
            ))

        # 5. Portal CMS Contents
        cms_items = [
            ("ANNOUNCEMENT", "极光银行 2026 冬季利率与服务升级公告", "Aurora Bank Winter 2026 Rate & Service Update", "即日起，极光银行模拟沙盒全新上线多币种锁价汇兑、企业薪税代发预检与九维交互式财务分析，所有资金与交易均为模拟，无真实资金效力。", "Aurora Bank Sandbox now features locked-rate multi-currency FX, corporate payroll precheck, and 9 interactive analytics views. All funds are simulated.", "重要公告"),
            ("ANNOUNCEMENT", "关于模拟环境维护与账务对账说明", "Sandbox Maintenance & Reconciliation Notice", "系统内置复式记账引擎与实时试算平衡检查，支持按币种、账户和业务编号一键对账，确保每笔余额变动可追溯。", "Built-in double-entry ledger engine with real-time trial balance reconciliation across every currency, account, and business reference.", "系统通知"),
            ("NEWS", "如何利用 50/30/20 法则规划年度现金流", "Mastering Annual Cashflow with 50/30/20", "在极光银行「财务分析」页面中，您可以自动排除本人账户互转与信用卡还款重复统计，清晰查看真实消费结构与未来现金流趋势。", "Use Aurora Analytics to exclude self-transfers and duplicate credit repayments for accurate spending insight.", "财富资讯"),
            ("NEWS", "企业多级审批如何降低大额付款操作风险", "Reducing Payment Risk with Multi-Level Approvals", "极光企业网银强制实行经办与审批分离机制，金额或收款人变更后原审批自动失效，并支持失败行单独重试不重付。", "Aurora Corporate Banking enforces strict maker-checker separation and safe row-level retry.", "企业洞察"),
            ("HELP", "为什么我的转账显示「结果确认中」？", "Why does my transfer show 'Confirming'?", "当网络超时或模拟跨行清算延迟时，系统会展示结果确认中。您可通过原业务编号查询最终账务状态，绝不会因重试造成重复扣款。", "On timeout or simulated interbank delay, query by your original business reference. Idempotency guarantees zero duplicate debits.", "常见问题"),
            ("HELP", "如何获取短信/邮件模拟验证码？", "How do I read simulated SMS/Email OTP codes?", "开发环境内置「模拟收件箱」面板（顶部工具栏或登录弹窗即可打开），所有注册、登录 2FA、找回密码和转账验证码均实时落箱。", "Open the built-in Dev Mock Inbox from the header or login modal to inspect OTP codes instantly.", "常见问题"),
            ("PROMO", "极光白金信用卡新户消费满额赠 5,000 模拟积分", "Earn 5,000 Bonus Sandbox Points on Platinum Card", "申请并激活极光白金信用卡，当月累计模拟消费满 1,000 元即可获赠积分奖励，可用于积分商城礼券兑换。", "Activate Aurora Platinum Credit Card and spend 1,000 CNY in sandbox to unlock 5,000 points.", "限时活动"),
        ]
        for idx, (ctype, tzh, ten, bzh, ben, tag) in enumerate(cms_items, 1):
            db.add(PortalContent(
                id=f"cnt_{idx:03d}", content_type=ctype, title_zh=tzh, title_en=ten,
                body_zh=bzh, body_en=ben, tag=tag, published=True,
                published_at=base_dt - timedelta(days=idx * 3), updated_by="usr_admin",
            ))

        # 6. Market Assets (8 deterministic series over 60 days)
        market_assets: list[MarketAsset] = []
        for idx, (sym, nzh, nen, aclass, ccy, price_m, rlvl) in enumerate(MARKET_ASSETS_SEED, 1):
            hist = []
            cur_p = int(price_m * 0.94)
            for d in range(60, 0, -1):
                dt_str = (base_dt - timedelta(days=d)).strftime("%Y-%m-%d")
                drift = rng.randint(-180, 210)
                cur_p = max(100, int(cur_p * (10000 + drift) // 10000))
                hist.append({"date": dt_str, "price_minor": cur_p})
            hist[-1]["price_minor"] = price_m
            prev_c = hist[-2]["price_minor"]
            ma = MarketAsset(
                id=f"ast_{idx:03d}", symbol=sym, name=nzh, name_en=nen,
                asset_class=aclass, currency=ccy, price_minor=price_m,
                prev_close_minor=prev_c, risk_level=rlvl,
                history_json=json.dumps(hist), simulated_as_of=base_dt,
            )
            db.add(ma)
            market_assets.append(ma)

        # 7. System Params
        for k, v, desc in [
            ("INTERBANK_FEE_MINOR", "100", "默认跨行转账手续费（分），100=1.00元"),
            ("INTERNAL_FEE_MINOR", "0", "行内转账默认手续费（分）"),
            ("MAX_SINGLE_TRANSFER_MINOR", "50000000", "个人单笔默认最高转账限额（50万元）"),
            ("CORP_L2_THRESHOLD_MINOR", "5000000", "企业二级审批金额阈值（5万元）"),
            ("SANDBOX_BANNER_TEXT", "模拟环境 · 无真实资金效力", "全局沙盒合规提示文案"),
        ]:
            db.add(SystemParam(key=k, value=v, description=desc, updated_by="usr_admin", updated_at=base_dt))

        # 8. Users: 7 Named Demo Users + 103 Additional Personal Users = 110 total users (>= 100 personal!)
        demo_users = [
            ("usr_alice", "alice", "alice@aurora.bank", "13800138001", "林知行 (Alice)", "PERSONAL", "#2457F5", "LZ", 12850),
            ("usr_bob", "bob", "bob@aurora.bank", "13800138002", "陈明远 (Bob)", "PERSONAL", "#7657FF", "CM", 6400),
            ("usr_corp_maker", "corp_maker", "maker@xinghe.corp", "13900139001", "周经办 (企业经办)", "CORP_USER", "#0EA5E9", "ZJ", 2100),
            ("usr_corp_l1", "corp_l1", "l1@xinghe.corp", "13900139002", "吴复核 (一级审批)", "CORP_USER", "#10B981", "WF", 3500),
            ("usr_corp_l2", "corp_l2", "l2@xinghe.corp", "13900139003", "郑总监 (二级审批)", "CORP_USER", "#F59E0B", "ZZ", 5200),
            ("usr_admin", "admin", "admin@aurora.bank", "13700137001", "苏运营 (运营管理员)", "ADMIN", "#0B1838", "SY", 0),
            ("usr_auditor", "auditor", "auditor@aurora.bank", "13700137002", "何审计 (只读审计员)", "AUDITOR", "#64748B", "HS", 0),
        ]
        all_personal_users: list[User] = []
        for uid, uname, email, phone, fname, role, col, init, pts in demo_users:
            u = User(
                id=uid, username=uname, email=email, phone=phone, full_name=fname,
                password_hash=demo_pw_hash, role=role, status="ACTIVE",
                avatar_color=col, avatar_initials=init, kyc_status="VERIFIED",
                kyc_id_masked="310***********1824", two_factor_enabled=(uid == "usr_admin"),
                points_balance=pts, created_at=base_dt - timedelta(days=750),
            )
            db.add(u)
            if role == "PERSONAL":
                all_personal_users.append(u)

        colors = ["#2457F5", "#7657FF", "#0EA5E9", "#10B981", "#F59E0B", "#EC4899"]
        for i in range(1, 104):
            uid = f"usr_p{i:03d}"
            sn = SURNAMES[i % len(SURNAMES)]
            gn = GIVEN_NAMES[(i * 7) % len(GIVEN_NAMES)]
            fname = f"{sn}{gn}"
            u = User(
                id=uid,
                username=f"user{i:03d}",
                email=f"user{i:03d}@aurora.bank",
                phone=f"138{i:04d}{(i * 13) % 10000:04d}",
                full_name=fname,
                password_hash=demo_pw_hash,
                role="PERSONAL",
                status="ACTIVE",
                avatar_color=colors[i % len(colors)],
                avatar_initials=sn,
                kyc_status="VERIFIED",
                kyc_id_masked=f"310***********{1000 + i}",
                points_balance=rng.randint(500, 15000),
                created_at=base_dt - timedelta(days=rng.randint(365, 760)),
            )
            db.add(u)
            all_personal_users.append(u)

        # 9. Enterprises (12 enterprises >= 10) + Members
        ent_names = [
            ("ENT001", "星河智算科技有限公司", "91310115MA1K****01", "人工智能"),
            ("ENT002", "极光新能源装备集团", "91310115MA1K****02", "新能源"),
            ("ENT003", "沧海跨境贸易有限公司", "91310115MA1K****03", "跨境电商"),
            ("ENT004", "青云生物医药研究院", "91310115MA1K****04", "生物医药"),
            ("ENT005", "云帆物流供应链股份", "91310115MA1K****05", "智慧物流"),
            ("ENT006", "晨曦数字传媒工作室", "91310115MA1K****06", "数字文化"),
            ("ENT007", "天枢精密制造有限公司", "91310115MA1K****07", "高端制造"),
            ("ENT008", "锦绣文旅发展集团", "91310115MA1K****08", "文旅消费"),
            ("ENT009", "蓝海云计算服务公司", "91310115MA1K****09", "云服务"),
            ("ENT010", "明德企业咨询事务所", "91310115MA1K****10", "专业服务"),
            ("ENT011", "恒远新材料科技股份", "91310115MA1K****11", "新材料"),
            ("ENT012", "瑞丰现代农业科技公司", "91310115MA1K****12", "智慧农业"),
        ]
        enterprises: list[Enterprise] = []
        for idx, (code, name, tax, ind) in enumerate(ent_names, 1):
            ent = Enterprise(
                id=f"ent_{idx:03d}", code=code, name=name, tax_id_masked=tax,
                industry=ind, status="ACTIVE", l2_approval_threshold_minor=5000000,
                created_at=base_dt - timedelta(days=730),
            )
            db.add(ent)
            enterprises.append(ent)

        db.flush()

        # Assign demo corporate roles to ENT001 (星河智算)
        db.add(EnterpriseMember(id="emb_001", enterprise_id="ent_001", user_id="usr_corp_maker", corp_role="MAKER", daily_limit_minor=50000000))
        db.add(EnterpriseMember(id="emb_002", enterprise_id="ent_001", user_id="usr_corp_l1", corp_role="APPROVER_L1", daily_limit_minor=50000000))
        db.add(EnterpriseMember(id="emb_003", enterprise_id="ent_001", user_id="usr_corp_l2", corp_role="APPROVER_L2", daily_limit_minor=200000000))
        # Also assign some other personal users as enterprise members on ENT002..ENT012
        for idx in range(2, 13):
            u_idx = idx + 10
            db.add(EnterpriseMember(id=f"emb_{idx:03d}a", enterprise_id=f"ent_{idx:03d}", user_id=f"usr_p{u_idx:03d}", corp_role="MAKER"))
            db.add(EnterpriseMember(id=f"emb_{idx:03d}b", enterprise_id=f"ent_{idx:03d}", user_id=f"usr_p{u_idx + 20:03d}", corp_role="APPROVER_L1"))

        db.flush()

        # 10. Accounts (>= 300 accounts) & Cards (>= 200 cards)
        # Keep in-memory dict of account_id -> running balance so bulk ledger seeding matches 100%!
        acc_balances: dict[str, int] = {a.id: 0 for a in gl_accounts.values()}
        acc_normal: dict[str, str] = {a.id: a.normal_side for a in gl_accounts.values()}
        acc_currency: dict[str, str] = {a.id: a.currency for a in gl_accounts.values()}
        acc_objects: list[Account] = []
        card_objects: list[Card] = []

        def _make_acc(
            aid: str, ano: str, uid: str | None, eid: str | None, atype: str,
            ccy: str, alias: str, credit_limit: int = 0
        ) -> Account:
            nside = "DEBIT" if atype == "CREDIT_CARD" else "CREDIT"
            a = Account(
                id=aid, account_no=ano, owner_user_id=uid, enterprise_id=eid,
                is_system=False, account_type=atype, normal_side=nside,
                currency=ccy, alias=alias, status="ACTIVE",
                ledger_balance_minor=0, held_amount_minor=0,
                credit_limit_minor=credit_limit, created_at=base_dt - timedelta(days=740),
            )
            acc_objects.append(a)
            acc_balances[aid] = 0
            acc_normal[aid] = nside
            acc_currency[aid] = ccy
            return a

        # Alice's rich account portfolio
        _make_acc("acc_alice_cny", "6228480010000001", "usr_alice", None, "CHECKING", "CNY", "极光主力活期账户")
        _make_acc("acc_alice_sav", "6228480010000002", "usr_alice", None, "SAVINGS", "CNY", "极光梦想储蓄罐")
        _make_acc("acc_alice_usd", "6228480010000003", "usr_alice", None, "MULTI_CURRENCY", "USD", "全球多币种美元户")
        _make_acc("acc_alice_hkd", "6228480010000004", "usr_alice", None, "MULTI_CURRENCY", "HKD", "全球多币种港币户")
        _make_acc("acc_alice_jnt", "6228480010000005", "usr_alice", None, "JOINT", "CNY", "家庭共管联名户")
        _make_acc("acc_alice_cc", "4532880010000006", "usr_alice", None, "CREDIT_CARD", "CNY", "极光白金信用卡", credit_limit=10000000)

        # Bob's accounts
        _make_acc("acc_bob_cny", "6228480020000001", "usr_bob", None, "CHECKING", "CNY", "陈明远活期结算户")
        _make_acc("acc_bob_sav", "6228480020000002", "usr_bob", None, "SAVINGS", "CNY", "陈明远储蓄账户")
        _make_acc("acc_bob_usd", "6228480020000003", "usr_bob", None, "MULTI_CURRENCY", "USD", "陈明远美元户")

        # Corporate Accounts for 12 enterprises (24 corporate accounts)
        corp_cny_accs: list[str] = []
        for idx in range(1, 13):
            c1 = f"acc_corp_{idx:03d}_cny"
            c2 = f"acc_corp_{idx:03d}_usd"
            _make_acc(c1, f"88001000{idx:04d}0001", None, f"ent_{idx:03d}", "CORPORATE", "CNY", f"{ent_names[idx - 1][1][:6]}基本结算户")
            _make_acc(c2, f"88001000{idx:04d}0002", None, f"ent_{idx:03d}", "CORPORATE", "USD", f"{ent_names[idx - 1][1][:6]}外币结算户")
            corp_cny_accs.append(c1)

        # 103 additional personal users -> 3 accounts each = 309 accounts! Total non-system accounts = 342+!
        personal_checking_ids: list[str] = ["acc_alice_cny", "acc_bob_cny"]
        for i in range(1, 104):
            uid = f"usr_p{i:03d}"
            cny_id = f"acc_p{i:03d}_cny"
            sav_id = f"acc_p{i:03d}_sav"
            cc_id = f"acc_p{i:03d}_cc"
            _make_acc(cny_id, f"62284810{i:04d}0001", uid, None, "CHECKING", "CNY", "极光活期账户")
            _make_acc(sav_id, f"62284810{i:04d}0002", uid, None, "SAVINGS", "CNY", "极光储蓄账户")
            if i % 3 == 0:
                _make_acc(f"acc_p{i:03d}_usd", f"62284810{i:04d}0003", uid, None, "MULTI_CURRENCY", "USD", "美元多币种户")
            else:
                _make_acc(cc_id, f"45328810{i:04d}0003", uid, None, "CREDIT_CARD", "CNY", "极光信用卡", credit_limit=5000000)
            personal_checking_ids.append(cny_id)

        db.add_all(acc_objects)
        db.flush()

        # Joint account members (Alice OWNER, Bob TRANSACT)
        db.add(AccountMember(id="acm_jnt_1", account_id="acc_alice_jnt", user_id="usr_alice", permission="OWNER"))
        db.add(AccountMember(id="acm_jnt_2", account_id="acc_alice_jnt", user_id="usr_bob", permission="TRANSACT"))

        # Cards (Alice gets 3 cards with signature skins; Bob gets 2; 103 users get 2 cards each = 211 cards >= 200!)
        alice_cards = [
            ("crd_alice_01", "acc_alice_cny", "usr_alice", "6228480010008801", "LIN ZHIXING", "DEBIT", "aurora_blue"),
            ("crd_alice_02", "acc_alice_cc", "usr_alice", "4532880010006688", "LIN ZHIXING", "CREDIT", "obsidian_black"),
            ("crd_alice_03", "acc_alice_sav", "usr_alice", "6228480010009912", "LIN ZHIXING", "DEBIT", "champagne_gold"),
        ]
        for cid, aid, uid, cno, holder, ctype, skin in alice_cards:
            card_objects.append(Card(
                id=cid, account_id=aid, user_id=uid, card_no=cno, masked_no=mask_card_no(cno),
                holder_name=holder, cvv_sim="812", expiry_mm_yy="12/30", card_type=ctype,
                skin=skin, status="ACTIVE", created_at=base_dt - timedelta(days=700),
            ))
        card_objects.append(Card(
            id="crd_bob_01", account_id="acc_bob_cny", user_id="usr_bob", card_no="6228480020007701",
            masked_no=mask_card_no("6228480020007701"), holder_name="CHEN MINGYUAN",
            cvv_sim="349", expiry_mm_yy="08/29", card_type="DEBIT", skin="glacier_silver", status="ACTIVE",
        ))
        card_objects.append(Card(
            id="crd_bob_02", account_id="acc_bob_sav", user_id="usr_bob", card_no="6228480020007702",
            masked_no=mask_card_no("6228480020007702"), holder_name="CHEN MINGYUAN",
            cvv_sim="517", expiry_mm_yy="11/30", card_type="DEBIT", skin="emerald_green", status="ACTIVE",
        ))
        for i in range(1, 104):
            uid = f"usr_p{i:03d}"
            cno1 = f"62284810{i:04d}1001"
            card_objects.append(Card(
                id=f"crd_p{i:03d}_1", account_id=f"acc_p{i:03d}_cny", user_id=uid, card_no=cno1,
                masked_no=mask_card_no(cno1), holder_name=f"AURORA USER {i:03d}",
                cvv_sim=f"{100 + (i * 7) % 899}", expiry_mm_yy="10/30", card_type="DEBIT",
                skin=CARD_SKINS[i % len(CARD_SKINS)], status="ACTIVE",
            ))
            cno2 = f"45328810{i:04d}2002"
            target_acc = f"acc_p{i:03d}_sav" if i % 3 == 0 else f"acc_p{i:03d}_cc"
            card_objects.append(Card(
                id=f"crd_p{i:03d}_2", account_id=target_acc, user_id=uid, card_no=cno2,
                masked_no=mask_card_no(cno2), holder_name=f"AURORA USER {i:03d}",
                cvv_sim=f"{200 + (i * 11) % 799}", expiry_mm_yy="09/31",
                card_type="DEBIT" if i % 3 == 0 else "CREDIT",
                skin=CARD_SKINS[(i + 2) % len(CARD_SKINS)], status="ACTIVE",
            ))
        db.add_all(card_objects)
        db.flush()

        # ====================================================================
        # 11. Bulk Double-Entry Ledger Transactions (>= 20,000 business txns over 24+ months!)
        # ====================================================================
        journals_rows: list[dict] = []
        entries_rows: list[dict] = []
        transfers_rows: list[dict] = []
        j_seq = 0
        e_seq = 0

        def _append_journal(
            biz_no: str,
            jtype: str,
            desc: str,
            legs: list[tuple[str, str, int, str, str | None, str, str, bool, bool, bool, str]],
            created_by: str,
            posted_at: datetime,
            ent_id: str | None = None,
            meta: dict | None = None,
        ) -> str:
            nonlocal j_seq, e_seq
            j_seq += 1
            jid = f"jrn_sd_{j_seq:06d}"
            journals_rows.append({
                "id": jid,
                "biz_no": biz_no,
                "journal_type": jtype,
                "description": desc,
                "status": "POSTED",
                "reversal_of_journal_id": None,
                "reversed_by_journal_id": None,
                "created_by": created_by,
                "enterprise_id": ent_id,
                "meta_json": json.dumps(meta or {}, ensure_ascii=False),
                "posted_at": posted_at,
            })
            for (aid, direction, amt, ccy, cp_aid, cp_name, cat, is_int, is_ccr, is_ref, memo) in legs:
                e_seq += 1
                nside = acc_normal[aid]
                if nside == "CREDIT":
                    delta = amt if direction == "CREDIT" else -amt
                else:
                    delta = amt if direction == "DEBIT" else -amt
                acc_balances[aid] += delta
                entries_rows.append({
                    "id": f"ent_sd_{e_seq:07d}",
                    "journal_id": jid,
                    "account_id": aid,
                    "direction": direction,
                    "amount_minor": amt,
                    "currency": ccy,
                    "balance_after_minor": acc_balances[aid],
                    "counterparty_account_id": cp_aid,
                    "counterparty_name": cp_name,
                    "category_code": cat,
                    "is_internal_transfer": is_int,
                    "is_cc_repayment": is_ccr,
                    "is_refund": is_ref,
                    "related_entry_id": None,
                    "tags_json": "[]",
                    "memo": memo,
                    "posted_at": posted_at,
                })
            return jid

        open_dt = base_dt - timedelta(days=745)  # > 24 months ago!

        # 11a. Opening Balances (double-entry via SYS_INITIAL_EQUITY)
        opening_specs = [
            ("acc_alice_cny", "CNY", 32850000, "usr_alice"),   # 328,500 CNY
            ("acc_alice_sav", "CNY", 18500000, "usr_alice"),   # 185,000 CNY
            ("acc_alice_usd", "USD", 1850000, "usr_alice"),    # 18,500 USD
            ("acc_alice_hkd", "HKD", 4500000, "usr_alice"),    # 45,000 HKD
            ("acc_alice_jnt", "CNY", 6200000, "usr_alice"),    # 62,000 CNY
            ("acc_bob_cny", "CNY", 9680000, "usr_bob"),        # 96,800 CNY
            ("acc_bob_sav", "CNY", 5400000, "usr_bob"),        # 54,000 CNY
            ("acc_bob_usd", "USD", 500000, "usr_bob"),         # 5,000 USD
        ]
        for idx in range(1, 13):
            opening_specs.append((f"acc_corp_{idx:03d}_cny", "CNY", 580000000 + idx * 25000000, "usr_corp_maker"))
            opening_specs.append((f"acc_corp_{idx:03d}_usd", "USD", 45000000 + idx * 2000000, "usr_corp_maker"))
        for i in range(1, 104):
            uid = f"usr_p{i:03d}"
            opening_specs.append((f"acc_p{i:03d}_cny", "CNY", rng.randint(8000000, 45000000), uid))
            opening_specs.append((f"acc_p{i:03d}_sav", "CNY", rng.randint(5000000, 25000000), uid))
            if i % 3 == 0:
                opening_specs.append((f"acc_p{i:03d}_usd", "USD", rng.randint(200000, 1500000), uid))

        for idx, (aid, ccy, amt, uid) in enumerate(opening_specs, 1):
            gl_init = gl_accounts[f"SYS_INITIAL_EQUITY:{ccy}"].id
            _append_journal(
                f"OPEN{idx:05d}", "OPENING", "沙盒账户初始期初入账",
                [
                    (gl_init, "DEBIT", amt, ccy, aid, "客户期初资金", "TRANSFER", True, False, False, "期初初始余额"),
                    (aid, "CREDIT", amt, ccy, gl_init, "极光银行期初入账", "TRANSFER", True, False, False, "沙盒模拟期初资金"),
                ],
                uid, open_dt,
            )

        # 11b. Alice & Bob rich 25-month history (~900 personal transactions for lush Analytics charts!)
        gl_card_cny = gl_accounts["SYS_CARD_SETTLEMENT:CNY"].id
        gl_fee_cny = gl_accounts["SYS_FEE_INCOME:CNY"].id
        gl_util_cny = gl_accounts["SYS_UTILITY_CLEARING:CNY"].id
        gl_init_cny = gl_accounts["SYS_INITIAL_EQUITY:CNY"].id

        expense_cats = list(MERCHANTS_BY_CAT.keys())
        for m_offset in range(24, -1, -1):
            month_dt = base_dt - timedelta(days=m_offset * 30)
            # Monthly Salary for Alice (28,500 CNY) & Bob (19,800 CNY)
            sal_dt = month_dt.replace(day=min(10, 28), hour=9, minute=30)
            if sal_dt > base_dt:
                sal_dt = base_dt - timedelta(days=2)
            _append_journal(
                f"SAL_A_{m_offset:02d}", "PAYROLL", "星河智算科技月度薪资入账",
                [
                    ("acc_corp_001_cny", "DEBIT", 2850000, "CNY", "acc_alice_cny", "林知行 (Alice)", "SALARY", False, False, False, f"{sal_dt.strftime('%Y-%m')} 月度薪资代发"),
                    ("acc_alice_cny", "CREDIT", 2850000, "CNY", "acc_corp_001_cny", "星河智算科技有限公司", "SALARY", False, False, False, f"{sal_dt.strftime('%Y-%m')} 工资收入"),
                ],
                "usr_corp_maker", sal_dt, ent_id="ent_001",
            )
            _append_journal(
                f"SAL_B_{m_offset:02d}", "PAYROLL", "星河智算科技月度薪资入账",
                [
                    ("acc_corp_001_cny", "DEBIT", 1980000, "CNY", "acc_bob_cny", "陈明远 (Bob)", "SALARY", False, False, False, f"{sal_dt.strftime('%Y-%m')} 月度薪资代发"),
                    ("acc_bob_cny", "CREDIT", 1980000, "CNY", "acc_corp_001_cny", "星河智算科技有限公司", "SALARY", False, False, False, f"{sal_dt.strftime('%Y-%m')} 工资收入"),
                ],
                "usr_corp_maker", sal_dt, ent_id="ent_001",
            )
            # Monthly self-transfer Alice Checking -> Savings (3,000 CNY, excluded from expense!)
            self_dt = sal_dt + timedelta(days=1)
            _append_journal(
                f"SELF_A_{m_offset:02d}", "TRANSFER", "自有账户每月定存归集",
                [
                    ("acc_alice_cny", "DEBIT", 300000, "CNY", "acc_alice_sav", "极光梦想储蓄罐", "TRANSFER", True, False, False, "每月定投归集"),
                    ("acc_alice_sav", "CREDIT", 300000, "CNY", "acc_alice_cny", "极光主力活期账户", "TRANSFER", True, False, False, "每月定投归集"),
                ],
                "usr_alice", self_dt,
            )
            # Monthly Housing Rent (5,200 CNY) & Subscription (38 CNY)
            rent_dt = sal_dt + timedelta(days=2)
            _append_journal(
                f"RENT_A_{m_offset:02d}", "CARD_SPEND", "泊寓品质公寓月租",
                [
                    ("acc_alice_cny", "DEBIT", 520000, "CNY", gl_card_cny, "泊寓品质公寓", "HOUSING", False, False, False, "房屋月租金"),
                    (gl_card_cny, "CREDIT", 520000, "CNY", "acc_alice_cny", "林知行 (Alice)", "HOUSING", False, False, False, "商户清算"),
                ],
                "usr_alice", rent_dt,
            )
            sub_dt = sal_dt + timedelta(days=3)
            _append_journal(
                f"SUB_A_{m_offset:02d}", "CARD_SPEND", "云存储 Pro 周期订阅",
                [
                    ("acc_alice_cny", "DEBIT", 3800, "CNY", gl_card_cny, "云存储 Pro 月费", "SUBSCRIPTION", False, False, False, "月度自动续费"),
                    (gl_card_cny, "CREDIT", 3800, "CNY", "acc_alice_cny", "林知行 (Alice)", "SUBSCRIPTION", False, False, False, "商户清算"),
                ],
                "usr_alice", sub_dt,
            )
            # 24 varied daily expenses for Alice per month (~600 txns over 25 months)
            cc_month_spend = 0
            for k in range(24):
                cat = expense_cats[(m_offset * 7 + k) % len(expense_cats)]
                if cat in ("HOUSING", "SUBSCRIPTION"):
                    cat = "DINING"
                merchant = MERCHANTS_BY_CAT[cat][k % len(MERCHANTS_BY_CAT[cat])]
                amt = rng.randint(1800, 68000) if cat != "TRAVEL" else rng.randint(45000, 180000)
                tx_dt = min(base_dt - timedelta(hours=rng.randint(2, 48)), month_dt + timedelta(days=rng.randint(-12, 12), hours=rng.randint(8, 21)))
                use_cc = (k % 4 == 0)
                src_acc = "acc_alice_cc" if use_cc else "acc_alice_cny"
                if use_cc:
                    cc_month_spend += amt
                _append_journal(
                    f"SP_A_{m_offset:02d}_{k:02d}", "CARD_SPEND", f"{merchant} 消费",
                    [
                        (src_acc, "DEBIT", amt, "CNY", gl_card_cny, merchant, cat, False, False, False, f"{merchant} 模拟消费"),
                        (gl_card_cny, "CREDIT", amt, "CNY", src_acc, "林知行 (Alice)", cat, False, False, False, "商户清算"),
                    ],
                    "usr_alice", tx_dt,
                )
            # Repay previous months' credit card spend (flagged is_cc_repayment=True so never double-counted!)
            if m_offset > 0 and cc_month_spend > 0:
                repay_dt = min(base_dt - timedelta(days=1), sal_dt + timedelta(days=5))
                _append_journal(
                    f"CCR_A_{m_offset:02d}", "CC_REPAY", "极光白金信用卡账单全额还款",
                    [
                        ("acc_alice_cny", "DEBIT", cc_month_spend, "CNY", "acc_alice_cc", "极光白金信用卡", "CC_REPAY", True, True, False, "信用卡自动全额还款"),
                        ("acc_alice_cc", "CREDIT", cc_month_spend, "CNY", "acc_alice_cny", "极光主力活期账户", "CC_REPAY", True, True, False, "信用卡账单还款入账"),
                    ],
                    "usr_alice", repay_dt,
                )
            # Monthly P2P transfer Alice -> Bob (recorded in transfer_orders too!)
            trf_dt = min(base_dt - timedelta(hours=6), sal_dt + timedelta(days=4))
            trf_amt = rng.randint(20000, 120000)
            trf_biz = f"TRF_AB_{m_offset:02d}"
            jid = _append_journal(
                trf_biz, "TRANSFER", "行内转账至陈明远",
                [
                    ("acc_alice_cny", "DEBIT", trf_amt, "CNY", "acc_bob_cny", "陈明远 (Bob)", "TRANSFER", False, False, False, "日常分摊转账"),
                    ("acc_bob_cny", "CREDIT", trf_amt, "CNY", "acc_alice_cny", "林知行 (Alice)", "TRANSFER", False, False, False, "日常分摊收款"),
                ],
                "usr_alice", trf_dt,
            )
            transfers_rows.append({
                "id": f"trf_sd_ab_{m_offset:02d}",
                "biz_no": trf_biz,
                "initiator_user_id": "usr_alice",
                "enterprise_id": None,
                "transfer_type": "INTERNAL",
                "from_account_id": "acc_alice_cny",
                "to_account_id": "acc_bob_cny",
                "to_external_account": None,
                "to_external_name": "陈明远 (Bob)",
                "to_bank_name": "极光银行 Aurora Bank",
                "source_currency": "CNY",
                "target_currency": "CNY",
                "source_amount_minor": trf_amt,
                "fee_minor": 0,
                "target_amount_minor": trf_amt,
                "fx_rate_str": "1.000000",
                "fx_quote_id": None,
                "rounding_diff_str": "0",
                "eta_text": "实时到账",
                "status": "SUCCESS",
                "failure_reason": None,
                "interbank_sim_mode": "NORMAL",
                "memo": "日常分摊转账",
                "journal_id": jid,
                "reversal_journal_id": None,
                "rate_snapshot_json": json.dumps({"fee_minor": 0, "rate": "1.000000"}),
                "executed_at": trf_dt,
                "created_at": trf_dt,
            })

        # 11c. Bulk 19,600+ transactions across the 103 other personal users & 12 enterprises over 24+ months!
        # Total journals = ~350 opening + ~760 Alice/Bob + 19,400 bulk = 20,510+ business transactions!
        bulk_target = 19400
        for b in range(bulk_target):
            day_back = rng.randint(1, 735)  # 24+ months span
            tx_dt = base_dt - timedelta(days=day_back, hours=rng.randint(0, 23), minutes=rng.randint(0, 59))
            kind_roll = b % 10
            if kind_roll < 6:
                # Personal card/account spend
                u_num = (b % 103) + 1
                aid = f"acc_p{u_num:03d}_cny"
                cat = expense_cats[b % len(expense_cats)]
                merchant = MERCHANTS_BY_CAT[cat][b % len(MERCHANTS_BY_CAT[cat])]
                amt = rng.randint(1200, 45000)
                if acc_balances[aid] > amt + 50000:
                    _append_journal(
                        f"BKS{b:06d}", "CARD_SPEND", f"{merchant}消费",
                        [
                            (aid, "DEBIT", amt, "CNY", gl_card_cny, merchant, cat, False, False, False, merchant),
                            (gl_card_cny, "CREDIT", amt, "CNY", aid, f"用户{u_num:03d}", cat, False, False, False, "商户清算"),
                        ],
                        f"usr_p{u_num:03d}", tx_dt,
                    )
                else:
                    # Top up salary from a corporate account
                    corp_aid = corp_cny_accs[u_num % len(corp_cny_accs)]
                    sal = rng.randint(800000, 1800000)
                    _append_journal(
                        f"BKI{b:06d}", "PAYROLL", "企业薪资代发",
                        [
                            (corp_aid, "DEBIT", sal, "CNY", aid, f"员工{u_num:03d}", "SALARY", False, False, False, "月度薪资"),
                            (aid, "CREDIT", sal, "CNY", corp_aid, "企业代发户", "SALARY", False, False, False, "工资收入"),
                        ],
                        "usr_corp_maker", tx_dt,
                    )
            elif kind_roll < 8:
                # Personal P2P internal transfer
                u1 = (b % 103) + 1
                u2 = ((b * 7 + 13) % 103) + 1
                if u1 == u2:
                    u2 = (u2 % 103) + 1
                a1, a2 = f"acc_p{u1:03d}_cny", f"acc_p{u2:03d}_cny"
                amt = rng.randint(5000, 60000)
                if acc_balances[a1] > amt + 10000:
                    _append_journal(
                        f"BKT{b:06d}", "TRANSFER", "行内个人转账",
                        [
                            (a1, "DEBIT", amt, "CNY", a2, f"用户{u2:03d}", "TRANSFER", False, False, False, "行内转账"),
                            (a2, "CREDIT", amt, "CNY", a1, f"用户{u1:03d}", "TRANSFER", False, False, False, "行内收款"),
                        ],
                        f"usr_p{u1:03d}", tx_dt,
                    )
            elif kind_roll == 8:
                # Interbank transfer with 1.00 CNY fee -> exercises SYS_FEE_INCOME!
                u1 = (b % 103) + 1
                a1 = f"acc_p{u1:03d}_cny"
                amt = rng.randint(10000, 80000)
                fee = 100
                gl_ib = gl_accounts["SYS_INTERBANK_CLEARING:CNY"].id
                if acc_balances[a1] > amt + fee + 10000:
                    _append_journal(
                        f"BKB{b:06d}", "TRANSFER", "模拟跨行转账",
                        [
                            (a1, "DEBIT", amt + fee, "CNY", gl_ib, "外部他行账户", "TRANSFER", False, False, False, "跨行汇款含手续费"),
                            (gl_ib, "CREDIT", amt, "CNY", a1, f"用户{u1:03d}", "TRANSFER", False, False, False, "跨行清算本金"),
                            (gl_fee_cny, "CREDIT", fee, "CNY", a1, f"用户{u1:03d}", "OTHER", False, False, False, "跨行转账手续费"),
                        ],
                        f"usr_p{u1:03d}", tx_dt,
                    )
            else:
                # Corporate supplier settlement or salary income
                c_idx = (b % 12) + 1
                c_to = ((b + 3) % 12) + 1
                if c_idx == c_to:
                    c_to = (c_to % 12) + 1
                a1, a2 = f"acc_corp_{c_idx:03d}_cny", f"acc_corp_{c_to:03d}_cny"
                amt = rng.randint(50000, 450000)
                if acc_balances[a1] > amt + 100000:
                    _append_journal(
                        f"BKC{b:06d}", "TRANSFER", "企业对公供应链结算",
                        [
                            (a1, "DEBIT", amt, "CNY", a2, ent_names[c_to - 1][1], "TRANSFER", False, False, False, "采购货款结算"),
                            (a2, "CREDIT", amt, "CNY", a1, ent_names[c_idx - 1][1], "TRANSFER", False, False, False, "货款收入"),
                        ],
                        "usr_corp_maker", tx_dt, ent_id=f"ent_{c_idx:03d}",
                    )

        # Bulk insert journals, entries, transfers in chunks (fast!)
        chunk = 2000
        for start in range(0, len(journals_rows), chunk):
            db.execute(insert(LedgerJournal), journals_rows[start : start + chunk])
        for start in range(0, len(entries_rows), chunk):
            db.execute(insert(LedgerEntry), entries_rows[start : start + chunk])
        if transfers_rows:
            db.execute(insert(TransferOrder), transfers_rows)

        # Persist exact computed ledger_balance_minor back onto Account rows!
        all_accs = db.execute(select(Account)).scalars().all()
        for acc in all_accs:
            if acc.id in acc_balances:
                acc.ledger_balance_minor = acc_balances[acc.id]
        db.flush()

        # 12. Payees for Alice, Bob, Corporate
        payees_seed = [
            ("pay_alice_bob", "usr_alice", None, "陈明远 (Bob)", "极光银行 Aurora Bank", "6228480020000001", "CNY", True, True),
            ("pay_alice_sav", "usr_alice", None, "林知行梦想储蓄罐", "极光银行 Aurora Bank", "6228480010000002", "CNY", True, True),
            ("pay_alice_ext1", "usr_alice", None, "招商模拟合作商户", "招商模拟银行", "6214830099887766", "CNY", False, True),
            ("pay_alice_ext2", "usr_alice", None, "林母家庭账户", "工商模拟银行", "6222021000881234", "CNY", False, False),
            ("pay_bob_alice", "usr_bob", None, "林知行 (Alice)", "极光银行 Aurora Bank", "6228480010000001", "CNY", True, True),
            ("pay_corp_1", "usr_corp_maker", "ent_001", "极光新能源装备集团", "极光银行 Aurora Bank", "8800100000020001", "CNY", True, True),
            ("pay_corp_2", "usr_corp_maker", "ent_001", "蓝海云计算服务公司", "极光银行 Aurora Bank", "8800100000090001", "CNY", True, True),
        ]
        for pid, uid, eid, name, bname, ano, ccy, is_int, fav in payees_seed:
            db.add(Payee(
                id=pid, owner_user_id=uid, enterprise_id=eid, name=name, bank_name=bname,
                account_no=ano, currency=ccy, is_internal=is_int, is_favorite=fav,
            ))

        # 13. Scheduled Transfers for Alice
        db.add(ScheduledTransfer(
            id="sch_alice_01", owner_user_id="usr_alice", from_account_id="acc_alice_cny",
            to_account_id="acc_alice_sav", to_external_name="极光梦想储蓄罐",
            amount_minor=250000, currency="CNY", frequency="MONTHLY",
            next_run_at=base_dt + timedelta(days=15), total_periods=12, executed_periods=3,
            status="ACTIVE", memo="每月自动梦想储蓄",
        ))

        # 14. Utility Bills (7 categories for Alice)
        util_seed = [
            ("utl_01", "ELECTRIC", "国家电网（上海模拟）", "EC-202600182", "2026-12", 26850, "UNPAID"),
            ("utl_02", "WATER", "城投水务集团", "WT-202609311", "2026-12", 7420, "UNPAID"),
            ("utl_03", "GAS", "城市燃气模拟公司", "GS-202604421", "2026-12", 9680, "UNPAID"),
            ("utl_04", "MOBILE", "极光移动通信", "13800138001", "2026-12", 12800, "UNPAID"),
            ("utl_05", "BROADBAND", "极光千兆光纤宽带", "BB-88291044", "2026-12", 19900, "UNPAID"),
            ("utl_06", "PROPERTY", "万象物业服务中心", "PM-1208-01", "2026-12", 42000, "UNPAID"),
            ("utl_07", "TRANSIT", "都市交通卡充值", "TC-99018821", "2026-12", 10000, "UNPAID"),
            ("utl_08", "ELECTRIC", "国家电网（上海模拟）", "EC-202600182", "2026-11", 24100, "PAID"),
        ]
        for uid_b, cat, prov, cno, period, amt, st in util_seed:
            db.add(UtilityBill(
                id=uid_b, user_id="usr_alice", category=cat, provider_name=prov,
                customer_no=cno, billing_period=period, amount_minor=amt, currency="CNY",
                due_date=base_dt + timedelta(days=9), status=st,
                paid_biz_no="UTL_HIST_01" if st == "PAID" else None,
                paid_at=base_dt - timedelta(days=20) if st == "PAID" else None,
            ))
        db.add(UtilityAutoPay(
            id="uap_01", user_id="usr_alice", account_id="acc_alice_cny",
            category="BROADBAND", provider_name="极光千兆光纤宽带", customer_no="BB-88291044",
            max_amount_minor=30000, enabled=True,
        ))

        # 15. Credit Statement & Points for Alice
        alice_cc_bal = max(0, acc_balances["acc_alice_cc"])
        db.add(CreditStatement(
            id="cst_alice_cur", account_id="acc_alice_cc", user_id="usr_alice",
            statement_month=base_dt.strftime("%Y-%m"),
            billing_date=base_dt - timedelta(days=5), due_date=base_dt + timedelta(days=15),
            total_due_minor=alice_cc_bal, min_due_minor=max(10000, alice_cc_bal // 10),
            paid_minor=0, status="OPEN" if alice_cc_bal > 0 else "PAID",
            auto_repay_account_id="acc_alice_cny", auto_repay_mode="FULL",
        ))
        db.add(PointsLedger(
            id="pts_alice_01", user_id="usr_alice", delta_points=12850,
            balance_after=12850, reason="历史白金信用卡消费累积模拟积分", ref_biz_no="PTS_INIT",
        ))

        # 16. Fixed Deposits (Alice)
        db.add(DepositContract(
            id="dep_alice_01", user_id="usr_alice", funding_account_id="acc_alice_cny",
            deposit_account_id="acc_alice_sav", product_id="prd_012", deposit_type="FIXED",
            principal_minor=10000000, currency="CNY", term_months=12, apr_bps=215,
            early_rate_bps=30, auto_renew=True,
            start_date=base_dt - timedelta(days=120), maturity_date=base_dt + timedelta(days=245),
            status="ACTIVE", biz_no="DEP20260818001",
        ))
        db.add(DepositContract(
            id="dep_alice_02", user_id="usr_alice", funding_account_id="acc_alice_cny",
            deposit_account_id="acc_alice_sav", product_id="prd_013", deposit_type="CD",
            principal_minor=20000000, currency="CNY", term_months=36, apr_bps=285,
            early_rate_bps=30, auto_renew=False,
            start_date=base_dt - timedelta(days=200), maturity_date=base_dt + timedelta(days=895),
            status="ACTIVE", biz_no="DEP20260530002",
        ))

        # 17. Loans (>= 50 loans, including Alice's active mortgage + zero-rate promo loan + pending admin queue loan!)
        loan_specs = [
            ("lon_001", "usr_alice", "acc_alice_cny", "prd_017", "MORTGAGE", 120000000, 240, 330, "EQUAL_INSTALLMENT", "DISBURSED"),
            ("lon_002", "usr_alice", "acc_alice_cny", "prd_015", "CONSUMER", 100000, 3, 0, "EQUAL_INSTALLMENT", "DISBURSED"),  # 0% 1,000 CNY 3 periods!
            ("lon_003", "usr_bob", "acc_bob_cny", "prd_014", "CONSUMER", 5000000, 12, 420, "EQUAL_PRINCIPAL", "PENDING"),
        ]
        loan_types = ["CONSUMER", "MORTGAGE", "AUTO"]
        for i in range(4, 56):  # 55 loans >= 50!
            u_num = ((i * 3) % 103) + 1
            lt = loan_types[i % 3]
            princ = 80000000 if lt == "MORTGAGE" else (18000000 if lt == "AUTO" else rng.randint(1000000, 8000000))
            term = 120 if lt == "MORTGAGE" else (36 if lt == "AUTO" else 12)
            apr = 330 if lt == "MORTGAGE" else (299 if lt == "AUTO" else (0 if i % 11 == 0 else 420))
            st = "PENDING" if i >= 52 else "DISBURSED"
            loan_specs.append((f"lon_{i:03d}", f"usr_p{u_num:03d}", f"acc_p{u_num:03d}_cny", "prd_014", lt, princ, term, apr, "EQUAL_INSTALLMENT" if i % 2 == 0 else "EQUAL_PRINCIPAL", st))

        sched_rows: list[dict] = []
        for idx, (lid, uid, aid, pid, ltype, princ, term, apr, method, st) in enumerate(loan_specs, 1):
            start_d = base_dt - timedelta(days=30 if st == "DISBURSED" else 0)
            sched = compute_loan_schedule(princ, term, apr, method, start_d)
            rem = princ
            db.add(Loan(
                id=lid, user_id=uid, disbursement_account_id=aid, product_id=pid,
                loan_type=ltype, principal_minor=princ, remaining_principal_minor=rem,
                currency="CNY", term_months=term, apr_bps=apr, repayment_method=method,
                status=st, approved_by="usr_admin" if st == "DISBURSED" else None,
                biz_no=f"LON2026{idx:05d}", disbursed_at=start_d if st == "DISBURSED" else None,
                created_at=start_d,
            ))
            for r in sched[: min(len(sched), 36)]:  # store full schedules for <=36m, and first 36 for long mortgages
                sched_rows.append({
                    "id": f"lsc_{lid}_{r['period_no']:03d}",
                    "loan_id": lid,
                    "period_no": r["period_no"],
                    "due_date": r["due_date"],
                    "principal_minor": r["principal_minor"],
                    "interest_minor": r["interest_minor"],
                    "total_minor": r["total_minor"],
                    "remaining_after_minor": r["remaining_after_minor"],
                    "status": "PENDING",
                    "paid_at": None,
                    "paid_biz_no": None,
                })
            # Put PENDING loans in Admin approval queue
            if st == "PENDING":
                db.add(ApprovalRequest(
                    id=f"apr_lon_{idx:03d}", biz_no=f"APR_LON_{idx:03d}", target_type="LOAN_APPLY",
                    target_id=lid, requester_user_id=uid, title=f"个人{ltype}贷款审批 ({princ // 100:,} CNY)",
                    amount_minor=princ, currency="CNY", required_levels=1, current_level=0,
                    status="PENDING", reason="等待运营风控审批", created_at=base_dt - timedelta(hours=idx),
                ))
        db.flush()
        if sched_rows:
            for start in range(0, len(sched_rows), 1000):
                db.execute(insert(LoanSchedule), sched_rows[start : start + 1000])

        # 18. Wealth Holdings & Watchlist for Alice
        db.add(Holding(id="hlg_a1", user_id="usr_alice", asset_id="ast_001", quantity_micros=5000000, avg_cost_minor=1220, realized_pnl_minor=34500))  # 500 units
        db.add(Holding(id="hlg_a2", user_id="usr_alice", asset_id="ast_002", quantity_micros=1500000, avg_cost_minor=4510, realized_pnl_minor=18200))  # 150 units
        db.add(Holding(id="hlg_a3", user_id="usr_alice", asset_id="ast_004", quantity_micros=300000, avg_cost_minor=58500, realized_pnl_minor=0))       # 30g gold
        for aid_w in ("ast_001", "ast_002", "ast_004", "ast_007"):
            db.add(MarketWatchlist(id=f"wch_a_{aid_w}", user_id="usr_alice", asset_id=aid_w))

        # 19. Budgets & Savings Goals for Alice
        cur_m = base_dt.strftime("%Y-%m")
        for idx, (cc, lim) in enumerate([("DINING", 350000), ("SHOPPING", 400000), ("TRANSPORT", 150000), ("TRAVEL", 600000), ("GROCERIES", 250000), ("ENTERTAIN", 120000)], 1):
            db.add(Budget(id=f"bdg_a_{idx}", user_id="usr_alice", category_code=cc, month=cur_m, limit_minor=lim, alert_threshold_pct=80))

        db.add(SavingsGoal(id="gol_a1", user_id="usr_alice", linked_account_id="acc_alice_sav", name="北欧极光之旅基金", target_minor=8000000, current_minor=5600000, target_date=base_dt + timedelta(days=180)))
        db.add(SavingsGoal(id="gol_a2", user_id="usr_alice", linked_account_id="acc_alice_sav", name="家庭应急备用金（6个月）", target_minor=15000000, current_minor=12900000, target_date=base_dt + timedelta(days=365)))

        # 20. Corporate Pre-seeded Payroll Batch (Pending L1 Approval for instant demo!)
        demo_batch_hash = hashlib.sha256(b"demo-dec-2026-payroll").hexdigest()
        db.add(PayrollBatch(
            id="pbt_demo_01", batch_no="PAY20261216001", enterprise_id="ent_001",
            from_account_id="acc_corp_001_cny", batch_type="PAYROLL",
            title="星河智算 2026年12月研发团队绩效奖金代发", filename="dec_bonus_2026.csv",
            file_hash=demo_batch_hash, currency="CNY", total_rows=3, valid_rows=3, error_rows=0,
            total_amount_minor=4500000, status="PENDING_APPROVAL", created_by="usr_corp_maker",
            approval_request_id="apr_corp_demo_01", payload_hash=demo_batch_hash,
            created_at=base_dt - timedelta(hours=3),
        ))
        db.flush()
        db.add_all([
            PayrollItem(id="pit_d1", batch_id="pbt_demo_01", row_no=1, employee_name="林知行 (Alice)", account_no="6228480010000001", amount_minor=1800000, raw_amount_str="18000.00", memo="Q4研发绩效"),
            PayrollItem(id="pit_d2", batch_id="pbt_demo_01", row_no=2, employee_name="陈明远 (Bob)", account_no="6228480020000001", amount_minor=1500000, raw_amount_str="15000.00", memo="Q4产品绩效"),
            PayrollItem(id="pit_d3", batch_id="pbt_demo_01", row_no=3, employee_name="林知行 (User001)", account_no="6228481000010001", amount_minor=1200000, raw_amount_str="12000.00", memo="Q4设计绩效"),
        ])
        db.add(ApprovalRequest(
            id="apr_corp_demo_01", biz_no="PAY20261216001", target_type="CORP_PAYROLL",
            target_id="pbt_demo_01", enterprise_id="ent_001", requester_user_id="usr_corp_maker",
            title="星河智算 2026年12月研发团队绩效奖金代发（3笔，45,000.00 CNY）",
            amount_minor=4500000, currency="CNY", required_levels=1, current_level=0,
            payload_hash=demo_batch_hash, status="PENDING", reason="待一级审批人复核",
            created_at=base_dt - timedelta(hours=3),
        ))

        # 21. Notifications, Support Tickets, Audit Logs
        db.add_all([
            Notification(id="ntf_01", user_id="usr_alice", title="本月电费账单已出账", content="您尾号 0182 的电力户号 2026-12 账单 268.50 CNY 待缴，请于 9 日内完成支付。", category="BILL"),
            Notification(id="ntf_02", user_id="usr_alice", title="极光白金信用卡账单提醒", content="本月账单已生成，已为您开启自动全额还款保障。", category="BILL"),
            Notification(id="ntf_03", user_id="usr_corp_l1", title="待审批企业薪资批次", content="周经办提交了「星河智算 2026年12月研发团队绩效奖金代发」（45,000.00 CNY），请及时复核。", category="APPROVAL", ref_biz_no="PAY20261216001"),
        ])
        db.add(SupportTicket(
            id="tkt_001", ticket_no="CS20261216001", user_id="usr_alice",
            contact_email="alice@aurora.bank", category="CARD",
            subject="咨询极光白金卡境外消费限额调整方式",
            description="请问在沙盒中如何临时调高单笔境外消费限额？",
            status="OPEN", created_at=base_dt - timedelta(hours=5),
        ))
        db.add(AuditLog(
            id="aud_seed_01", actor_user_id="usr_admin", actor_role="ADMIN",
            action="SYSTEM_SEED_INIT", target_type="SYSTEM", target_id="aurora_sandbox",
            biz_no="SEED_INIT", reason="确定性沙盒初始数据播种",
            detail_json=json.dumps({"seed": settings.seed_random_seed, "base_date": settings.seed_base_date}),
            created_at=base_dt,
        ))

        db.commit()

        counts = {
            "users": int(db.execute(select(func.count(User.id))).scalar_one()),
            "personal_users": int(db.execute(select(func.count(User.id)).where(User.role == "PERSONAL")).scalar_one()),
            "enterprises": int(db.execute(select(func.count(Enterprise.id))).scalar_one()),
            "accounts": int(db.execute(select(func.count(Account.id))).scalar_one()),
            "cards": int(db.execute(select(func.count(Card.id))).scalar_one()),
            "ledger_journals": int(db.execute(select(func.count(LedgerJournal.id))).scalar_one()),
            "ledger_entries": int(db.execute(select(func.count(LedgerEntry.id))).scalar_one()),
            "products": int(db.execute(select(func.count(Product.id))).scalar_one()),
            "loans": int(db.execute(select(func.count(Loan.id))).scalar_one()),
            "categories": int(db.execute(select(func.count(Category.id))).scalar_one()),
        }
        recon = run_reconciliation(db)
        elapsed = round(time.time() - t0, 2)
        return {
            "skipped": False,
            "elapsed_seconds": elapsed,
            "seed": seed_val if seed_val is not None else settings.seed_random_seed,
            "base_date": base_date_str or settings.seed_base_date,
            "counts": counts,
            "reconciliation": recon,
        }
    finally:
        db.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="AURORA BANK Deterministic Seed Script")
    parser.add_argument("--seed", type=int, default=settings.seed_random_seed)
    parser.add_argument("--base-date", type=str, default=settings.seed_base_date)
    parser.add_argument("--reset", action="store_true", help="Drop and recreate tables before seeding")
    parser.add_argument("--db-url", type=str, default=None)
    args = parser.parse_args()
    result = run_seed(db_url=args.db_url, seed_val=args.seed, base_date_str=args.base_date, reset=args.reset)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["reconciliation"]["balanced"] else 2


if __name__ == "__main__":
    sys.exit(main())
