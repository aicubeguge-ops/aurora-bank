from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from backend.config import set_business_clock
from backend.ledger import run_reconciliation
from backend.models import Account


def test_t07_analytics_dedup_rules(isolated_env):
    """
    T07: Self-transfer 300 CNY + Credit card spend 80 CNY + Full CC repayment 80 CNY.
    Expected: Analytics current-period expense = ONLY 80.00 CNY (8000) across charts, drilldown, and CSV export!
    """
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")

    # 1. Self-transfer 300.00 CNY
    r1 = client.post(
        "/api/v1/transfers", headers=hdr_a,
        json={"from_account_id": "acc_t_a", "to_account_id": "acc_t_a_sav", "transfer_type": "SELF", "amount_minor": 30000, "fee_minor": 0},
    )
    assert r1.status_code == 200

    # 2. Credit card spend 80.00 CNY
    r2 = client.post(
        "/api/v1/cards/crd_t_a_cc/simulate-spend", headers=hdr_a,
        json={"merchant_name": "测试咖啡店", "amount_minor": 8000, "category_code": "DINING"},
    )
    assert r2.status_code == 200

    # 3. Full CC repayment 80.00 CNY
    r3 = client.post(
        "/api/v1/credit/repay", headers=hdr_a,
        json={"credit_account_id": "acc_t_a_cc", "from_account_id": "acc_t_a", "amount_minor": 8000},
    )
    assert r3.status_code == 200

    ov = client.get("/api/v1/analytics/overview?months=1", headers=hdr_a).json()
    assert ov["summary"]["total_expense_minor"] == 8000
    assert ov["summary"]["current_month_expense_minor"] == 8000

    dd = client.get("/api/v1/analytics/drilldown?months=1", headers=hdr_a).json()
    assert dd["total_expense_minor"] == 8000

    csv_r = client.get("/api/v1/analytics/export?months=1", headers=hdr_a)
    assert csv_r.status_code == 200
    assert "80.00" in csv_r.text
    assert "300.00" not in csv_r.text


def test_t08_corporate_payroll_workflow(isolated_env):
    """
    T08: Upload payroll CSV with an invalid row -> error row localized, NO funds debited, cannot submit.
    Fix row inline -> submit -> self-approval by Maker REJECTED (403) -> independent Approver L1 approves -> executed ONCE!
    """
    client = isolated_env["client"]
    hdr_maker = isolated_env["login_as"]("t_maker")
    hdr_appr1 = isolated_env["login_as"]("t_appr1")

    bad_csv = (
        "employee_name,account_no,bank_name,amount,memo\n"
        "测试甲,6228000000000001,极光银行,1500.00,12月工资\n"
        "错误员工,BADACC,极光银行,-200,错误行\n"
    )
    up = client.post(
        "/api/v1/corp/ent_t1/payroll/upload", headers=hdr_maker,
        json={"from_account_id": "acc_t_c1", "title": "T08工资单", "filename": "t08.csv", "csv_text": bad_csv},
    )
    assert up.status_code == 200, up.text
    data = up.json()
    batch_id = data["batch"]["id"]
    assert data["batch"]["error_rows"] == 1
    assert data["batch"]["status"] == "PRECHECK_FAILED"
    bad_item = [it for it in data["items"] if it["validation_error"]][0]
    assert bad_item["row_no"] == 2

    # Cannot submit with error rows; zero debit occurred
    sub_fail = client.post(f"/api/v1/corp/ent_t1/payroll/{batch_id}/submit", headers=hdr_maker)
    assert sub_fail.status_code == 400
    db = isolated_env["SessionLocal"]()
    assert db.execute(select(Account).where(Account.id == "acc_t_c1")).scalar_one().ledger_balance_minor == 10000000
    db.close()

    # Fix row 2 inline -> status becomes READY
    fix = client.patch(
        f"/api/v1/corp/ent_t1/payroll/{batch_id}/items/{bad_item['id']}", headers=hdr_maker,
        json={"employee_name": "测试乙", "account_no": "6228000000000010", "raw_amount_str": "1000.00", "memo": "修正后工资"},
    )
    assert fix.status_code == 200
    assert fix.json()["batch"]["error_rows"] == 0
    assert fix.json()["batch"]["status"] == "READY"
    assert fix.json()["batch"]["total_amount_minor"] == 250000

    # Submit for approval
    sub_ok = client.post(f"/api/v1/corp/ent_t1/payroll/{batch_id}/submit", headers=hdr_maker)
    assert sub_ok.status_code == 200
    apr_id = sub_ok.json()["approval_request_id"]

    # Attempt self-approval by Maker -> MUST reject (403)
    self_apr = client.post(f"/api/v1/corp/ent_t1/approvals/{apr_id}/decide", headers=hdr_maker, json={"decision": "APPROVE", "comment": "自批尝试"})
    assert self_apr.status_code == 403

    # Independent Approver L1 approves -> executes ONCE!
    ok_apr = client.post(f"/api/v1/corp/ent_t1/approvals/{apr_id}/decide", headers=hdr_appr1, json={"decision": "APPROVE", "comment": "逐笔核验通过"})
    assert ok_apr.status_code == 200, ok_apr.text
    assert ok_apr.json()["execution"]["batch_status"] == "COMPLETED"

    # Re-approving MUST reject
    dup_apr = client.post(f"/api/v1/corp/ent_t1/approvals/{apr_id}/decide", headers=hdr_appr1, json={"decision": "APPROVE"})
    assert dup_apr.status_code == 400

    db = isolated_env["SessionLocal"]()
    try:
        assert db.execute(select(Account).where(Account.id == "acc_t_c1")).scalar_one().ledger_balance_minor == 10000000 - 250000
        assert db.execute(select(Account).where(Account.id == "acc_t_a")).scalar_one().ledger_balance_minor == 100000 + 150000
        assert db.execute(select(Account).where(Account.id == "acc_t_b")).scalar_one().ledger_balance_minor == 20000 + 100000
        assert run_reconciliation(db)["balanced"] is True
    finally:
        db.close()


def test_t09_idor_and_tenant_isolation(isolated_env):
    """T09: Cross-user and cross-enterprise account/transaction/statement/report access strictly denied (403)."""
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    hdr_other = isolated_env["login_as"]("t_other")

    # Personal A tries to inspect/export B's account
    assert client.get("/api/v1/accounts/acc_t_b", headers=hdr_a).status_code == 403
    assert client.get("/api/v1/accounts/acc_t_b/transactions", headers=hdr_a).status_code == 403
    assert client.get("/api/v1/accounts/acc_t_b/statement?fmt=csv", headers=hdr_a).status_code == 403
    assert client.get("/api/v1/accounts/acc_t_b/statement?fmt=pdf", headers=hdr_a).status_code == 403

    # Enterprise 2 user tries to access Enterprise 1 workspace or export report
    assert client.get("/api/v1/corp/ent_t1/workspace", headers=hdr_other).status_code == 403
    assert client.get("/api/v1/corp/ent_t1/report/export", headers=hdr_other).status_code == 403
    assert client.get("/api/v1/accounts/acc_t_c1/transactions", headers=hdr_other).status_code == 403


def test_t10_scheduled_transfer_idempotent(isolated_env):
    """T10: Repeated triggers & post-restart scheduler triggers NEVER double-debit the same period!"""
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")

    due_t = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)
    set_business_clock(due_t - timedelta(days=2))
    cr = client.post(
        "/api/v1/scheduled-transfers", headers=hdr_a,
        json={
            "from_account_id": "acc_t_a", "to_account_id": "acc_t_b", "to_external_name": "测试乙",
            "amount_minor": 10000, "frequency": "MONTHLY", "next_run_at": due_t.isoformat(), "total_periods": 3, "memo": "T10预约",
        },
    )
    assert cr.status_code == 200
    sch_id = cr.json()["scheduled_transfer"]["id"]

    # Advance clock to due time and trigger 3 times repeatedly!
    set_business_clock(due_t + timedelta(minutes=1))
    t1 = client.post(f"/api/v1/scheduled-transfers/trigger?schedule_id={sch_id}", headers=hdr_a).json()
    t2 = client.post(f"/api/v1/scheduled-transfers/trigger?schedule_id={sch_id}", headers=hdr_a).json()
    t3 = client.post(f"/api/v1/scheduled-transfers/trigger?schedule_id={sch_id}", headers=hdr_a).json()
    assert len(t1["executed"]) == 1
    assert len(t2["executed"]) == 0
    assert len(t3["executed"]) == 0

    # Verify A debited ONCE (1000.00 -> 900.00), executed_periods == 1, next_run_at advanced 30 days!
    db = isolated_env["SessionLocal"]()
    assert db.execute(select(Account).where(Account.id == "acc_t_a")).scalar_one().ledger_balance_minor == 90000
    db.close()

    lst = client.get("/api/v1/scheduled-transfers", headers=hdr_a).json()["items"]
    sch = [x for x in lst if x["id"] == sch_id][0]
    assert sch["executed_periods"] == 1
    assert sch["next_run_at"].startswith("2027-01-19")


def test_t11_zero_rate_loan_tail_rounding(isolated_env):
    """T11: 0% loan of 1,000.00 CNY over 3 periods -> principal sums to 1,000.00 (333.33 + 333.33 + 333.34), interest = 0, balance = 0 after period 3."""
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")

    r = client.post(
        "/api/v1/loans/apply", headers=hdr_a,
        json={
            "disbursement_account_id": "acc_t_a", "loan_type": "CONSUMER",
            "principal_minor": 100000, "term_months": 3, "apr_bps": 0,
            "repayment_method": "EQUAL_INSTALLMENT", "auto_disburse_for_sandbox": True,
        },
    )
    assert r.status_code == 200, r.text
    loan_id = r.json()["loan_id"]
    sched = r.json()["schedule"]
    assert [s["principal_minor"] for s in sched] == [33333, 33333, 33334]
    assert sum(s["principal_minor"] for s in sched) == 100000
    assert sum(s["interest_minor"] for s in sched) == 0
    assert sched[-1]["remaining_after_minor"] == 0

    # Repay all 3 periods and confirm PAID_OFF & remaining == 0
    for _ in range(3):
        rp = client.post(f"/api/v1/loans/{loan_id}/repay", headers=hdr_a, json={"from_account_id": "acc_t_a"})
        assert rp.status_code == 200
    assert rp.json()["remaining_principal_minor"] == 0
    assert rp.json()["loan_status"] == "PAID_OFF"


def test_t12_fx_snapshot_and_multicurrency_balance(isolated_env):
    """T12: Exchange 100 USD @ 7.20 -> 720 CNY (no fee). Then update live FX rate to 7.50 -> both currencies balanced & old receipt still displays 7.20!"""
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    hdr_admin = isolated_env["login_as"]("t_admin")

    ex = client.post(
        "/api/v1/transfers", headers=hdr_a,
        json={
            "from_account_id": "acc_t_a_usd", "to_account_id": "acc_t_a",
            "transfer_type": "FX", "amount_minor": 10000, "fee_minor": 0, "memo": "T12美元换汇",
        },
    )
    assert ex.status_code == 200, ex.text
    order = ex.json()["order"]
    assert order["target_amount_minor"] == 72000
    assert order["fx_rate_str"] == "7.200000"

    # Admin updates live FX rate to 7.500000
    upd = client.put("/api/v1/admin/fx-rates", headers=hdr_admin, json={"base_currency": "USD", "quote_currency": "CNY", "rate_str": "7.500000"})
    assert upd.status_code == 200

    # Verify old receipt STILL shows locked snapshot 7.200000 and 720.00 CNY!
    old_r = client.get(f"/api/v1/transfers/by-biz/{order['biz_no']}", headers=hdr_a).json()["order"]
    assert old_r["fx_rate_str"] == "7.200000"
    assert old_r["target_amount_minor"] == 72000

    db = isolated_env["SessionLocal"]()
    recon = run_reconciliation(db)
    db.close()
    assert recon["balanced"] is True
    assert recon["by_currency"]["USD"]["balanced"] is True
    assert recon["by_currency"]["CNY"]["balanced"] is True


# ============================================================================
# Extended Required Scenarios (EXT-01 .. EXT-09)
# ============================================================================

def test_ext01_register_and_password_reset(isolated_env):
    client = isolated_env["client"]
    c1 = client.post("/api/v1/auth/send-code", json={"recipient": "newuser@aurora.bank", "channel": "EMAIL", "purpose": "REGISTER"}).json()
    reg = client.post("/api/v1/auth/register", json={
        "username": "fresh_user", "email": "newuser@aurora.bank", "phone": "13611112222",
        "full_name": "新注册用户", "password": "Password@123", "verify_code": c1["dev_code_hint"],
    })
    assert reg.status_code == 200

    c2 = client.post("/api/v1/auth/send-code", json={"recipient": "newuser@aurora.bank", "channel": "EMAIL", "purpose": "PASSWORD_RESET"}).json()
    rst = client.post("/api/v1/auth/reset-password", json={"identifier": "fresh_user", "code": c2["dev_code_hint"], "new_password": "NewPassword@456"})
    assert rst.status_code == 200
    # Old password fails, new password works
    assert client.post("/api/v1/auth/login", json={"identifier": "fresh_user", "password": "Password@123"}).status_code == 401
    assert client.post("/api/v1/auth/login", json={"identifier": "fresh_user", "password": "NewPassword@456"}).status_code == 200


def test_ext02_session_revocation(isolated_env):
    client = isolated_env["client"]
    r = client.post("/api/v1/auth/login", json={"identifier": "user_a", "password": "Test@2026"})
    tok, sid = r.json()["token"], r.json()["session_id"]
    hdr = {"Authorization": f"Bearer {tok}"}
    assert client.get("/api/v1/auth/me", headers=hdr).status_code == 200
    assert client.post(f"/api/v1/auth/sessions/{sid}/revoke", headers=hdr).status_code == 200
    assert client.get("/api/v1/auth/me", headers=hdr).status_code == 401


def test_ext03_card_freeze_lost_and_limits(isolated_env):
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    # Exceed single limit (500.00 CNY) -> rejected
    r_lim = client.post("/api/v1/cards/crd_t_a_deb/simulate-spend", headers=hdr_a, json={"merchant_name": "大额商户", "amount_minor": 60000})
    assert r_lim.status_code == 400 and r_lim.json()["detail"]["code"] == "SINGLE_LIMIT_EXCEEDED"
    # Report lost -> subsequent spend rejected!
    lost = client.post("/api/v1/cards/crd_t_a_deb/report-lost", headers=hdr_a)
    assert lost.status_code == 200 and lost.json()["replacement_card"] is not None
    r_lost = client.post("/api/v1/cards/crd_t_a_deb/simulate-spend", headers=hdr_a, json={"merchant_name": "小额商户", "amount_minor": 1000})
    assert r_lost.status_code == 400 and r_lost.json()["detail"]["code"] == "CARD_LOST"


def test_ext04_deposit_early_withdrawal(isolated_env):
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    op = client.post("/api/v1/deposits/open", headers=hdr_a, json={"funding_account_id": "acc_t_a", "deposit_type": "FIXED", "principal_minor": 50000, "term_months": 12})
    assert op.status_code == 200
    dep_id = op.json()["deposit_id"]
    wd = client.post(f"/api/v1/deposits/{dep_id}/early-withdraw", headers=hdr_a)
    assert wd.status_code == 200
    assert wd.json()["principal_minor"] == 50000
    assert wd.json()["total_credited_minor"] >= 50000


def test_ext05_credit_installment(isolated_env):
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    ins = client.post("/api/v1/credit/installments", headers=hdr_a, json={"credit_account_id": "acc_t_a_cc", "principal_minor": 60000, "periods": 6, "fee_rate_bps": 60})
    assert ins.status_code == 200
    assert ins.json()["installment"]["monthly_principal_minor"] == 10000
    assert ins.json()["installment"]["monthly_fee_minor"] == 360


def test_ext06_wealth_buy_sell_pnl(isolated_env):
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    buy = client.post("/api/v1/wealth/orders", headers=hdr_a, json={"account_id": "acc_t_a", "asset_id": "ast_t1", "side": "BUY", "quantity_units": "10"})
    assert buy.status_code == 200
    sell = client.post("/api/v1/wealth/orders", headers=hdr_a, json={"account_id": "acc_t_a", "asset_id": "ast_t1", "side": "SELL", "quantity_units": "4"})
    assert sell.status_code == 200
    assert sell.json()["holding_quantity_micros"] == 60000


def test_ext07_utility_no_double_pay(isolated_env):
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    p1 = client.post("/api/v1/utilities/bills/utl_t1/pay", headers=hdr_a, json={"account_id": "acc_t_a"})
    assert p1.status_code == 200
    p2 = client.post("/api/v1/utilities/bills/utl_t1/pay", headers=hdr_a, json={"account_id": "acc_t_a"})
    assert p2.status_code == 409 and p2.json()["detail"]["code"] == "BILL_ALREADY_PAID"


def test_ext08_approval_return_and_admin_adjustment(isolated_env):
    client = isolated_env["client"]
    hdr_admin = isolated_env["login_as"]("t_admin")
    hdr_auditor = isolated_env["login_as"]("t_auditor")

    # Auditor cannot initiate ledger adjustment (read-only)
    assert client.post("/api/v1/admin/adjustments", headers=hdr_auditor, json={"account_id": "acc_t_a", "direction": "CREDIT", "amount_minor": 500, "reason": "审计员越权尝试"}).status_code == 403

    # Admin requests adjustment -> creates PENDING approval (balance NOT directly mutated yet!)
    req_r = client.post("/api/v1/admin/adjustments", headers=hdr_admin, json={"account_id": "acc_t_a", "direction": "CREDIT", "amount_minor": 500, "reason": "运营差错补账测试", "related_biz_no": "OPEN_A"})
    assert req_r.status_code == 200
    apr_id = req_r.json()["approval_request_id"]
    biz_no = req_r.json()["biz_no"]

    # Approve -> posts real double-entry journal & traceable via biz_no!
    dec_r = client.post(f"/api/v1/admin/approvals/{apr_id}/decide", headers=hdr_admin, json={"decision": "APPROVE", "comment": "核实无误同意调账"})
    assert dec_r.status_code == 200 and dec_r.json()["journal_id"] is not None

    trace = client.get(f"/api/v1/admin/trace/{biz_no}", headers=hdr_auditor).json()
    assert len(trace["journals"]) == 1
    assert len(trace["journals"][0]["entries"]) == 2
    assert len(trace["audit_logs"]) >= 2


def test_ext09_empty_state_and_closure_guard(isolated_env):
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    # User A has non-zero balances -> closure check MUST block!
    chk = client.get("/api/v1/auth/closure-check", headers=hdr_a).json()
    assert chk["can_close"] is False and len(chk["blockers"]) > 0

    # Brand new zero-balance user -> analytics forecast says available=False & closure succeeds!
    reg = client.post("/api/v1/auth/register", json={"username": "empty_u", "email": "empty@aurora.bank", "phone": "13500001111", "full_name": "空数据用户", "password": "Password@123"})
    hdr_e = {"Authorization": f"Bearer {reg.json()['token']}"}
    an = client.get("/api/v1/analytics/overview", headers=hdr_e).json()
    assert an["forecast"]["available"] is False
    assert client.get("/api/v1/auth/closure-check", headers=hdr_e).json()["can_close"] is True
    assert client.post("/api/v1/auth/close-account", headers=hdr_e).status_code == 200
