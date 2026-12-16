from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import select

from backend.ledger import run_reconciliation
from backend.models import Account, TransferOrder


def test_t01_transfer_and_fee(isolated_env):
    """
    T01: A has 1,000.00 CNY, B has 200.00 CNY; transfer 128.35 CNY with 1.00 CNY fee.
    Expected: A = 870.65 CNY (87065), B = 328.35 CNY (32835), SYS_FEE_INCOME:CNY = 1.00 CNY (100),
    entries and electronic receipt match, double-entry reconciliation passes.
    """
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    hdr_b = isolated_env["login_as"]("user_b")

    res = client.post(
        "/api/v1/transfers",
        headers={**hdr_a, "Idempotency-Key": "t01-key-001"},
        json={
            "from_account_id": "acc_t_a",
            "to_account_id": "acc_t_b",
            "to_name": "测试乙",
            "transfer_type": "INTERNAL",
            "amount_minor": 12835,
            "fee_minor": 100,
            "memo": "T01核心转账",
        },
    )
    assert res.status_code == 200, res.text
    order = res.json()["order"]
    assert order["status"] == "SUCCESS"
    assert order["source_amount_minor"] == 12835
    assert order["fee_minor"] == 100
    assert order["total_debit_minor"] == 12935
    assert order["target_amount_minor"] == 12835

    # Check A & B balances & Fee GL account directly in DB
    db = isolated_env["SessionLocal"]()
    try:
        acc_a = db.execute(select(Account).where(Account.id == "acc_t_a")).scalar_one()
        acc_b = db.execute(select(Account).where(Account.id == "acc_t_b")).scalar_one()
        gl_fee = db.execute(select(Account).where(Account.system_code == "SYS_FEE_INCOME:CNY")).scalar_one()
        assert acc_a.ledger_balance_minor == 87065
        assert acc_b.ledger_balance_minor == 32835
        assert gl_fee.ledger_balance_minor == 100
        recon = run_reconciliation(db)
        assert recon["balanced"] is True, recon
    finally:
        db.close()

    # Verify both A and B see matching entries & receipt PDF generates cleanly
    tx_a = client.get("/api/v1/accounts/acc_t_a/transactions", headers=hdr_a).json()["items"]
    tx_b = client.get("/api/v1/accounts/acc_t_b/transactions", headers=hdr_b).json()["items"]
    assert tx_a[0]["biz_no"] == order["biz_no"] and tx_a[0]["amount_minor"] == 12935
    assert tx_b[0]["biz_no"] == order["biz_no"] and tx_b[0]["amount_minor"] == 12835

    pdf_r = client.get(f"/api/v1/receipts/{order['biz_no']}/pdf", headers=hdr_a)
    assert pdf_r.status_code == 200
    assert pdf_r.content.startswith(b"%PDF")


def test_t02_idempotency_concurrency_and_conflict(isolated_env):
    """
    T02: Submit T01 concurrently 10 times with the SAME Idempotency-Key -> ONLY ONE financial posting!
    Then reuse the same Idempotency-Key with a DIFFERENT amount -> REJECTED with 409!
    """
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    payload = {
        "from_account_id": "acc_t_a",
        "to_account_id": "acc_t_b",
        "to_name": "测试乙",
        "transfer_type": "INTERNAL",
        "amount_minor": 12835,
        "fee_minor": 100,
        "memo": "T02并发幂等",
    }

    def _submit(_i: int):
        return client.post("/api/v1/transfers", headers={**hdr_a, "Idempotency-Key": "t02-concurrent-key"}, json=payload)

    with ThreadPoolExecutor(max_workers=10) as pool:
        responses = list(pool.map(_submit, range(10)))

    assert all(r.status_code == 200 for r in responses), [r.text for r in responses]
    biz_nos = {r.json()["order"]["biz_no"] for r in responses}
    assert len(biz_nos) == 1  # Strictly one transaction created!

    # Check A balance was debited ONCE
    db = isolated_env["SessionLocal"]()
    try:
        acc_a = db.execute(select(Account).where(Account.id == "acc_t_a")).scalar_one()
        assert acc_a.ledger_balance_minor == 87065
        assert run_reconciliation(db)["balanced"] is True
    finally:
        db.close()

    # Now reuse same Idempotency-Key with a modified amount -> MUST reject (409)
    bad_payload = {**payload, "amount_minor": 20000}
    conflict_r = client.post("/api/v1/transfers", headers={**hdr_a, "Idempotency-Key": "t02-concurrent-key"}, json=bad_payload)
    assert conflict_r.status_code == 409
    assert conflict_r.json()["detail"]["code"] == "IDEMPOTENCY_CONFLICT"


def test_t03_concurrent_overdraft_prevention(isolated_env):
    """
    T03: Available 100.00 CNY (after spending 900.00); concurrently submit TWO distinct 80.00 CNY fee-free payments.
    Expected: EXACTLY ONE succeeds, remaining available = 20.00 CNY (2000), NO negative balance!
    """
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")

    # Bring A from 1,000.00 CNY down to 100.00 CNY
    r0 = client.post(
        "/api/v1/transfers",
        headers=hdr_a,
        json={"from_account_id": "acc_t_a", "to_account_id": "acc_t_b", "transfer_type": "INTERNAL", "amount_minor": 90000, "fee_minor": 0},
    )
    assert r0.status_code == 200

    def _pay(idx: int):
        return client.post(
            "/api/v1/transfers",
            headers={**hdr_a, "Idempotency-Key": f"t03-distinct-{idx}"},
            json={
                "from_account_id": "acc_t_a",
                "to_account_id": "acc_t_b",
                "transfer_type": "INTERNAL",
                "amount_minor": 8000,
                "fee_minor": 0,
                "biz_no": f"T03_BIZ_{idx}",
            },
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        res_list = list(pool.map(_pay, [1, 2]))

    codes = sorted(r.status_code for r in res_list)
    assert codes == [200, 400], [(r.status_code, r.text) for r in res_list]

    db = isolated_env["SessionLocal"]()
    try:
        acc_a = db.execute(select(Account).where(Account.id == "acc_t_a")).scalar_one()
        assert acc_a.ledger_balance_minor == 2000
        assert acc_a.available_balance_minor == 2000
        assert run_reconciliation(db)["balanced"] is True
    finally:
        db.close()


def test_t04_hold_and_release(isolated_env):
    """
    T04: Ledger 500.00 CNY, hold 400.00 CNY -> attempt to pay 101.00 CNY -> REJECTED without debit!
    After releasing hold -> payment of 101.00 CNY SUCCEEDS!
    """
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")

    # Reduce A from 1,000.00 to 500.00 CNY
    assert client.post(
        "/api/v1/transfers", headers=hdr_a,
        json={"from_account_id": "acc_t_a", "to_account_id": "acc_t_b", "transfer_type": "INTERNAL", "amount_minor": 50000, "fee_minor": 0},
    ).status_code == 200

    # Place 400.00 CNY hold
    h_res = client.post("/api/v1/accounts/acc_t_a/holds", headers=hdr_a, json={"amount_minor": 40000, "reason": "T04保证金冻结"})
    assert h_res.status_code == 200
    hold_id = h_res.json()["hold_id"]
    assert h_res.json()["available_balance_minor"] == 10000

    # Attempt 101.00 CNY -> must fail with INSUFFICIENT_FUNDS
    fail_r = client.post(
        "/api/v1/transfers", headers=hdr_a,
        json={"from_account_id": "acc_t_a", "to_account_id": "acc_t_b", "transfer_type": "INTERNAL", "amount_minor": 10100, "fee_minor": 0},
    )
    assert fail_r.status_code == 400
    assert fail_r.json()["detail"]["code"] == "INSUFFICIENT_FUNDS"

    # Confirm untouched balance
    acc_info = client.get("/api/v1/accounts/acc_t_a", headers=hdr_a).json()["account"]
    assert acc_info["ledger_balance_minor"] == 50000
    assert acc_info["held_amount_minor"] == 40000

    # Release hold -> retry 101.00 CNY -> succeeds!
    rel_r = client.post(f"/api/v1/holds/{hold_id}/release", headers=hdr_a)
    assert rel_r.status_code == 200
    assert rel_r.json()["available_balance_minor"] == 50000

    ok_r = client.post(
        "/api/v1/transfers", headers=hdr_a,
        json={"from_account_id": "acc_t_a", "to_account_id": "acc_t_b", "transfer_type": "INTERNAL", "amount_minor": 10100, "fee_minor": 0},
    )
    assert ok_r.status_code == 200
    assert ok_r.json()["from_account_balance_minor"] == 39900


def test_t05_rollback_and_timeout_recovery(isolated_env):
    """
    T05:
      Part 1: Simulate mid-write failure while writing ledger entries -> complete DB rollback, zero balance change!
      Part 2: Simulate response timeout after commit -> returns 504 with biz_no, querying by biz_no returns the unique SUCCESS order!
    """
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")

    # Part 1: Mid-write exception must roll back completely
    try:
        r_fail = client.post(
            "/api/v1/transfers",
            headers=hdr_a,
            json={
                "from_account_id": "acc_t_a", "to_account_id": "acc_t_b",
                "transfer_type": "INTERNAL", "amount_minor": 10000, "fee_minor": 0,
                "biz_no": "T05_ROLLBACK_01", "simulate_mid_write_failure": True,
            },
        )
        assert r_fail.status_code == 500
    except RuntimeError:
        pass

    # Verify full rollback: A still 100000, B still 20000, no T05_ROLLBACK_01 order!
    db = isolated_env["SessionLocal"]()
    try:
        assert db.execute(select(Account).where(Account.id == "acc_t_a")).scalar_one().ledger_balance_minor == 100000
        assert db.execute(select(Account).where(Account.id == "acc_t_b")).scalar_one().ledger_balance_minor == 20000
        assert db.execute(select(TransferOrder).where(TransferOrder.biz_no == "T05_ROLLBACK_01")).scalar_one_or_none() is None
        assert run_reconciliation(db)["balanced"] is True
    finally:
        db.close()

    # Part 2: Commit succeeds, response times out -> query by original biz_no finds unique SUCCESS result
    r_timeout = client.post(
        "/api/v1/transfers",
        headers={**hdr_a, "Idempotency-Key": "t05-timeout-key"},
        json={
            "from_account_id": "acc_t_a", "to_account_id": "acc_t_b",
            "transfer_type": "INTERNAL", "amount_minor": 15000, "fee_minor": 0,
            "biz_no": "T05_TIMEOUT_01", "simulate_response_timeout": True,
        },
    )
    assert r_timeout.status_code == 504
    assert r_timeout.json()["detail"]["biz_no"] == "T05_TIMEOUT_01"

    q_res = client.get("/api/v1/transfers/by-biz/T05_TIMEOUT_01", headers=hdr_a)
    assert q_res.status_code == 200
    assert q_res.json()["order"]["status"] == "SUCCESS"
    assert q_res.json()["order"]["source_amount_minor"] == 15000


def test_t06_full_reversal_and_no_double_refund(isolated_env):
    """
    T06: Fully reverse T01 including fee refund -> restores A=1000.00, B=200.00, SYS_FEE_INCOME=0.
    Original transfer stays queryable (marked REVERSED). Repeating reversal is rejected (409) with no second refund!
    """
    client = isolated_env["client"]
    hdr_a = isolated_env["login_as"]("user_a")
    hdr_admin = isolated_env["login_as"]("t_admin")

    tr = client.post(
        "/api/v1/transfers", headers=hdr_a,
        json={"from_account_id": "acc_t_a", "to_account_id": "acc_t_b", "transfer_type": "INTERNAL", "amount_minor": 12835, "fee_minor": 100},
    )
    assert tr.status_code == 200
    biz_no = tr.json()["order"]["biz_no"]

    # Reverse once
    rev1 = client.post(f"/api/v1/transfers/{biz_no}/reverse", headers=hdr_admin, json={"reason": "T06全额冲正退费"})
    assert rev1.status_code == 200, rev1.text

    # Verify restored balances + original order still queryable + balanced ledger
    db = isolated_env["SessionLocal"]()
    try:
        assert db.execute(select(Account).where(Account.id == "acc_t_a")).scalar_one().ledger_balance_minor == 100000
        assert db.execute(select(Account).where(Account.id == "acc_t_b")).scalar_one().ledger_balance_minor == 20000
        assert db.execute(select(Account).where(Account.system_code == "SYS_FEE_INCOME:CNY")).scalar_one().ledger_balance_minor == 0
        assert run_reconciliation(db)["balanced"] is True
    finally:
        db.close()

    orig_q = client.get(f"/api/v1/transfers/by-biz/{biz_no}", headers=hdr_a)
    assert orig_q.status_code == 200
    assert orig_q.json()["order"]["status"] == "REVERSED"

    # Second reversal MUST be rejected
    rev2 = client.post(f"/api/v1/transfers/{biz_no}/reverse", headers=hdr_admin, json={"reason": "重复冲正尝试"})
    assert rev2.status_code == 409
    assert rev2.json()["detail"]["code"] == "ALREADY_REVERSED"
