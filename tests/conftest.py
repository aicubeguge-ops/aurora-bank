from __future__ import annotations

import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import set_business_clock
from backend.database import Base, configure_database
from backend.ledger import EntrySpec, ensure_system_gl_accounts, post_journal
from backend.models import (
    Account,
    Card,
    Category,
    Enterprise,
    EnterpriseMember,
    FxRate,
    MarketAsset,
    User,
    UtilityBill,
)
from backend.security import hash_password, mask_card_no


@pytest.fixture()
def isolated_env(tmp_path: Path):
    """Create a completely isolated deterministic test database for every test."""
    db_file = tmp_path / "test_aurora.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = configure_database(db_url)
    Base.metadata.create_all(bind=engine)
    set_business_clock(None)

    from backend.database import SessionLocal
    from backend.main import app

    db = SessionLocal()
    try:
        gl = ensure_system_gl_accounts(db)
        pw = hash_password("Test@2026")

        # Deterministic test users
        u_a = User(id="usr_t_a", username="user_a", email="a@test.bank", phone="13800000001", full_name="测试甲", password_hash=pw, role="PERSONAL")
        u_b = User(id="usr_t_b", username="user_b", email="b@test.bank", phone="13800000002", full_name="测试乙", password_hash=pw, role="PERSONAL")
        u_maker = User(id="usr_t_maker", username="t_maker", email="maker@corp.bank", phone="13900000001", full_name="企业经办", password_hash=pw, role="CORP_USER")
        u_appr1 = User(id="usr_t_appr1", username="t_appr1", email="appr1@corp.bank", phone="13900000002", full_name="一级审批", password_hash=pw, role="CORP_USER")
        u_appr2 = User(id="usr_t_appr2", username="t_appr2", email="appr2@corp.bank", phone="13900000003", full_name="二级审批", password_hash=pw, role="CORP_USER")
        u_other_corp = User(id="usr_t_other", username="t_other", email="other@corp2.bank", phone="13900000009", full_name="他企人员", password_hash=pw, role="CORP_USER")
        u_admin = User(id="usr_t_admin", username="t_admin", email="admin@test.bank", phone="13700000001", full_name="运营管理", password_hash=pw, role="ADMIN")
        u_auditor = User(id="usr_t_auditor", username="t_auditor", email="auditor@test.bank", phone="13700000002", full_name="只读审计", password_hash=pw, role="AUDITOR")
        db.add_all([u_a, u_b, u_maker, u_appr1, u_appr2, u_other_corp, u_admin, u_auditor])
        db.flush()

        # Enterprises
        e1 = Enterprise(id="ent_t1", code="TENT01", name="测试企业一", tax_id_masked="9131****01", l2_approval_threshold_minor=5000000)
        e2 = Enterprise(id="ent_t2", code="TENT02", name="测试企业二", tax_id_masked="9131****02")
        db.add_all([e1, e2])
        db.flush()
        db.add_all([
            EnterpriseMember(id="emb_t1", enterprise_id="ent_t1", user_id="usr_t_maker", corp_role="MAKER"),
            EnterpriseMember(id="emb_t2", enterprise_id="ent_t1", user_id="usr_t_appr1", corp_role="APPROVER_L1"),
            EnterpriseMember(id="emb_t3", enterprise_id="ent_t1", user_id="usr_t_appr2", corp_role="APPROVER_L2"),
            EnterpriseMember(id="emb_t4", enterprise_id="ent_t2", user_id="usr_t_other", corp_role="MAKER"),
        ])

        # Accounts with exact initial balances via double-entry OPENING journals
        acc_a = Account(id="acc_t_a", account_no="6228000000000001", owner_user_id="usr_t_a", account_type="CHECKING", normal_side="CREDIT", currency="CNY", alias="甲活期户")
        acc_a_sav = Account(id="acc_t_a_sav", account_no="6228000000000002", owner_user_id="usr_t_a", account_type="SAVINGS", normal_side="CREDIT", currency="CNY", alias="甲储蓄户")
        acc_a_cc = Account(id="acc_t_a_cc", account_no="4532000000000003", owner_user_id="usr_t_a", account_type="CREDIT_CARD", normal_side="DEBIT", currency="CNY", alias="甲信用卡", credit_limit_minor=500000)
        acc_a_usd = Account(id="acc_t_a_usd", account_no="6228000000000004", owner_user_id="usr_t_a", account_type="MULTI_CURRENCY", normal_side="CREDIT", currency="USD", alias="甲美元户")
        acc_b = Account(id="acc_t_b", account_no="6228000000000010", owner_user_id="usr_t_b", account_type="CHECKING", normal_side="CREDIT", currency="CNY", alias="乙活期户")
        acc_c1 = Account(id="acc_t_c1", account_no="8800000000000001", enterprise_id="ent_t1", account_type="CORPORATE", normal_side="CREDIT", currency="CNY", alias="企一结算户")
        acc_c2 = Account(id="acc_t_c2", account_no="8800000000000002", enterprise_id="ent_t2", account_type="CORPORATE", normal_side="CREDIT", currency="CNY", alias="企二结算户")
        db.add_all([acc_a, acc_a_sav, acc_a_cc, acc_a_usd, acc_b, acc_c1, acc_c2])
        db.flush()

        # Cards for user A
        db.add_all([
            Card(id="crd_t_a_deb", account_id="acc_t_a", user_id="usr_t_a", card_no="6228000011112222", masked_no=mask_card_no("6228000011112222"), holder_name="USER A", card_type="DEBIT", skin="aurora_blue", status="ACTIVE", single_limit_minor=50000, daily_limit_minor=100000),
            Card(id="crd_t_a_cc", account_id="acc_t_a_cc", user_id="usr_t_a", card_no="4532000011113333", masked_no=mask_card_no("4532000011113333"), holder_name="USER A", card_type="CREDIT", skin="obsidian_black", status="ACTIVE", single_limit_minor=200000, daily_limit_minor=500000),
        ])

        # FX Rates (USD -> CNY = 7.20 exact for T12!)
        db.add_all([
            FxRate(id="fx_usd_cny", base_currency="USD", quote_currency="CNY", rate_str="7.200000"),
            FxRate(id="fx_cny_usd", base_currency="CNY", quote_currency="USD", rate_str="0.138889"),
        ])

        # Categories
        db.add_all([
            Category(id="c_din", code="DINING", name_zh="餐饮", name_en="Dining", kind="EXPENSE"),
            Category(id="c_shp", code="SHOPPING", name_zh="购物", name_en="Shopping", kind="EXPENSE"),
            Category(id="c_trf", code="TRANSFER", name_zh="转账", name_en="Transfer", kind="TRANSFER"),
            Category(id="c_ccr", code="CC_REPAY", name_zh="信用卡还款", name_en="CC Repay", kind="TRANSFER"),
            Category(id="c_utl", code="UTILITIES", name_zh="水电", name_en="Utilities", kind="EXPENSE"),
            Category(id="c_oth", code="OTHER", name_zh="其他", name_en="Other", kind="EXPENSE"),
        ])

        # Market Asset & Utility Bill
        db.add(MarketAsset(id="ast_t1", symbol="TESTETF", name="测试科技ETF", name_en="Test ETF", asset_class="STOCK", currency="CNY", price_minor=1000, prev_close_minor=980))
        db.add(UtilityBill(id="utl_t1", user_id="usr_t_a", category="ELECTRIC", provider_name="测试电网", customer_no="EC-999", billing_period="2026-12", amount_minor=15000, currency="CNY", due_date=datetime(2026, 12, 31, tzinfo=timezone.utc), status="UNPAID"))

        # Opening funding:
        # A checking = 1,000.00 CNY (100000), B checking = 200.00 CNY (20000), A USD = 100.00 USD (10000), Corp1 = 100,000.00 CNY
        for biz, aid, ccy, amt in [
            ("OPEN_A", "acc_t_a", "CNY", 100000),
            ("OPEN_B", "acc_t_b", "CNY", 20000),
            ("OPEN_A_USD", "acc_t_a_usd", "USD", 10000),
            ("OPEN_C1", "acc_t_c1", "CNY", 10000000),
            ("OPEN_C2", "acc_t_c2", "CNY", 5000000),
        ]:
            gl_init = gl[f"SYS_INITIAL_EQUITY:{ccy}"]
            post_journal(
                db, biz_no=biz, journal_type="OPENING", description="测试期初余额",
                entries=[
                    EntrySpec(account_id=gl_init.id, direction="DEBIT", amount_minor=amt, currency=ccy, is_internal_transfer=True),
                    EntrySpec(account_id=aid, direction="CREDIT", amount_minor=amt, currency=ccy, is_internal_transfer=True),
                ],
                created_by="system",
            )
        db.commit()
    finally:
        db.close()

    client = TestClient(app)

    def login_as(username: str) -> dict[str, str]:
        r = client.post("/api/v1/auth/login", json={"identifier": username, "password": "Test@2026"})
        assert r.status_code == 200, r.text
        tok = r.json()["token"]
        return {"Authorization": f"Bearer {tok}"}

    yield {"client": client, "login_as": login_as, "db_url": db_url, "SessionLocal": SessionLocal}
    set_business_clock(None)
