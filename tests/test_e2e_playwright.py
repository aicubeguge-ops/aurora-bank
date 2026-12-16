from __future__ import annotations

import os
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from playwright.sync_api import sync_playwright

BASE_DIR = Path(__file__).resolve().parent.parent
SCREENSHOT_DIR = BASE_DIR / "docs" / "screenshots"
SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _find_browser_launch_kwargs() -> dict:
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for p in edge_paths:
        if os.path.exists(p):
            return {"executable_path": p, "headless": True}
    return {"headless": True}


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    """Run live Aurora Bank server against a seeded copy of the database for real E2E Playwright tests."""
    tmp_dir = tmp_path_factory.mktemp("e2e_live")
    src_db = BASE_DIR / "data" / "aurora_bank.db"
    test_db = tmp_dir / "e2e_aurora.db"
    if src_db.exists():
        shutil.copy2(src_db, test_db)
        db_url = f"sqlite:///{test_db.as_posix()}"
        from backend.database import configure_database
        configure_database(db_url)
    else:
        db_url = f"sqlite:///{test_db.as_posix()}"
        from backend.seed import run_seed
        run_seed(db_url=db_url, reset=True)

    from backend.main import app

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True)
    t.start()

    # Wait until health endpoint responds
    import urllib.request
    base_url = f"http://127.0.0.1:{port}"
    for _ in range(50):
        try:
            with urllib.request.urlopen(f"{base_url}/api/health", timeout=1) as resp:
                if resp.status == 200:
                    break
        except Exception:
            time.sleep(0.15)
    yield base_url
    server.should_exit = True
    t.join(timeout=3)


def _check_no_overflow(page, label: str):
    dims = page.evaluate("() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })")
    assert dims["sw"] <= dims["iw"] + 2, f"Horizontal overflow on {label}: scrollWidth={dims['sw']} > innerWidth={dims['iw']}"


def _login_ui(page, base_url: str, username: str, password: str = "Aurora@2026", twofa: str | None = None):
    page.goto(base_url, wait_until="networkidle")
    # Open auth modal via topbar/ribbon login button
    btn = page.locator("#top-btn-role")
    btn.click()
    page.wait_for_selector("#auth-login-form")
    page.fill('#auth-login-form input[name="identifier"]', username)
    page.fill('#auth-login-form input[name="password"]', password)
    if twofa:
        page.locator('#auth-login-form button[type="submit"]').click()
        page.wait_for_selector('#twofa-group', state="visible", timeout=5000)
        page.fill('#auth-login-form input[name="two_factor_code"]', twofa)
    page.locator('#auth-login-form button[type="submit"]').click()
    page.wait_for_selector("#active-modal-backdrop", state="detached", timeout=8000)
    page.wait_for_timeout(450)


def test_t13_mobile_transfer_pdf_and_desktop_en_dark(live_server):
    """
    T13: Complete transfer on mobile (390x844), export PDF receipt,
    then switch to desktop (1440x900) in English + Dark mode and verify same transaction consistency.
    """
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**_find_browser_launch_kwargs())
        context = browser.new_context(viewport={"width": 390, "height": 844}, accept_downloads=True)
        page = context.new_page()
        page.on("pageerror", lambda err: errors.append(str(err)))

        # 1. Mobile Home login as Alice
        _login_ui(page, live_server, "alice")
        page.wait_for_selector("#dash-available-val")
        _check_no_overflow(page, "mobile-390-dashboard")
        page.screenshot(path=str(SCREENSHOT_DIR / "mobile_390_home.png"), full_page=False)

        # 2. Tap Favorite Payee on Mobile Home -> goes directly into prefilled Transfer Form (<= 2 taps!)
        page.locator("[data-fast-payee]").first.click()
        page.wait_for_selector("#trf-step1-form")
        page.fill('#trf-step1-form input[name="amount"]', "88.88")
        page.fill('#trf-step1-form input[name="memo"]', "T13手机端测试转账")
        _check_no_overflow(page, "mobile-390-transfer-step1")
        page.click("#btn-trf-quote")

        # 3. Review quote & confirmation page on mobile
        page.wait_for_selector("#btn-trf-submit")
        _check_no_overflow(page, "mobile-390-transfer-confirm")
        page.screenshot(path=str(SCREENSHOT_DIR / "mobile_390_transfer_confirm.png"), full_page=False)
        page.click("#btn-trf-submit")

        # 4. Result page & PDF Download
        page.wait_for_selector("#trf-result-bizno")
        biz_no = page.locator("#trf-result-bizno").inner_text().strip()
        assert biz_no.startswith("TRF"), f"Unexpected biz_no: {biz_no}"
        page.screenshot(path=str(SCREENSHOT_DIR / "mobile_390_transfer_result.png"), full_page=False)

        with page.expect_download() as dl_info:
            page.click("#btn-step3-pdf")
        download = dl_info.value
        pdf_path = download.path()
        assert pdf_path is not None
        pdf_bytes = Path(pdf_path).read_bytes()
        assert pdf_bytes.startswith(b"%PDF") and len(pdf_bytes) > 1500

        # 5. Switch to Desktop (1440x900) + English + Dark Mode and inspect the SAME biz_no!
        page.set_viewport_size({"width": 1440, "height": 900})
        page.click("#btn-toggle-locale")  # -> en-US
        page.wait_for_timeout(300)
        # Click theme toggle until dark mode active
        for _ in range(3):
            if page.evaluate('() => document.documentElement.getAttribute("data-theme")') == "dark":
                break
            page.click("#btn-toggle-theme")
            page.wait_for_timeout(200)
        assert page.evaluate('() => document.documentElement.getAttribute("data-theme")') == "dark"

        # Navigate to Transfer History and verify exact biz_no, 88.88, Completed
        page.click('[data-nav="transfer"]')
        page.wait_for_selector('[data-trf-tab="history"]')
        page.click('[data-trf-tab="history"]')
        page.wait_for_timeout(350)
        body_text = page.locator("#view-root").inner_text()
        assert biz_no in body_text, f"{biz_no} not found in desktop English dark mode history"
        assert "88.88" in body_text
        _check_no_overflow(page, "desktop-1440-en-dark-transfer-history")
        page.screenshot(path=str(SCREENSHOT_DIR / "desktop_1440_en_dark_history.png"), full_page=False)

        browser.close()

    assert errors == [], f"Uncaught JS page errors: {errors}"


def test_multi_viewport_visual_and_modules_audit(live_server):
    """
    Verify all 7 required viewports (1920x1080, 1440x900, 1366x768, 1024x768, 430x932, 390x844, 360x800)
    across Portal, Personal Dashboard, Cards, Analytics (9 charts), Corporate Payroll, and Admin Tracer.
    """
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**_find_browser_launch_kwargs())

        # 1. Portal & Personal views across Desktop viewports
        ctx = browser.new_context(viewport={"width": 1920, "height": 1080})
        page = ctx.new_page()
        page.on("pageerror", lambda err: errors.append(str(err)))

        # Portal 1920x1080
        page.goto(live_server, wait_until="networkidle")
        page.wait_for_selector(".portal-hero")
        _check_no_overflow(page, "portal-1920")
        page.screenshot(path=str(SCREENSHOT_DIR / "desktop_1920_portal.png"), full_page=False)

        # Login Alice -> Dashboard 1920x1080 & 1440x900 & 1366x768 & 1024x768
        _login_ui(page, live_server, "alice")
        page.wait_for_selector("#dash-available-val")
        _check_no_overflow(page, "dashboard-1920")
        page.screenshot(path=str(SCREENSHOT_DIR / "desktop_1920_dashboard.png"), full_page=False)

        for vw, vh in [(1440, 900), (1366, 768), (1024, 768)]:
            page.set_viewport_size({"width": vw, "height": vh})
            page.wait_for_timeout(250)
            _check_no_overflow(page, f"dashboard-{vw}x{vh}")

        # Cards 1440x900
        page.set_viewport_size({"width": 1440, "height": 900})
        page.click('[data-nav="cards"]')
        page.wait_for_selector(".bank-card-scene")
        _check_no_overflow(page, "cards-1440")
        page.screenshot(path=str(SCREENSHOT_DIR / "desktop_1440_cards.png"), full_page=False)

        # Analytics (9 charts) 1920x1080
        page.set_viewport_size({"width": 1920, "height": 1080})
        page.click('[data-nav="analytics"]')
        page.wait_for_selector("#ch-7-sankey")
        page.wait_for_timeout(600)
        _check_no_overflow(page, "analytics-1920")
        page.screenshot(path=str(SCREENSHOT_DIR / "desktop_1920_analytics.png"), full_page=False)

        # Mobile 430x932 & 360x800 checks
        for vw, vh in [(430, 932), (360, 800)]:
            page.set_viewport_size({"width": vw, "height": vh})
            page.click('.mobile-tab[data-nav="dashboard"]')
            page.wait_for_timeout(300)
            _check_no_overflow(page, f"mobile-{vw}x{vh}-home")
            if vw == 360:
                page.screenshot(path=str(SCREENSHOT_DIR / "mobile_360_home.png"), full_page=False)
            page.click('.mobile-tab[data-nav="profile"]')
            page.wait_for_timeout(300)
            _check_no_overflow(page, f"mobile-{vw}x{vh}-profile")

        ctx.close()

        # 2. Corporate Maker (1440x900)
        ctx_corp = browser.new_context(viewport={"width": 1440, "height": 900})
        p_corp = ctx_corp.new_page()
        p_corp.on("pageerror", lambda err: errors.append(str(err)))
        _login_ui(p_corp, live_server, "corp_maker")
        p_corp.wait_for_selector("#payroll-upload-form")
        _check_no_overflow(p_corp, "corp-1440")
        p_corp.screenshot(path=str(SCREENSHOT_DIR / "desktop_1440_corporate_payroll.png"), full_page=False)
        ctx_corp.close()

        # 3. Admin Operations Console (1440x900)
        ctx_adm = browser.new_context(viewport={"width": 1440, "height": 900})
        p_adm = ctx_adm.new_page()
        p_adm.on("pageerror", lambda err: errors.append(str(err)))
        _login_ui(p_adm, live_server, "admin", twofa="888888")
        p_adm.wait_for_selector("#adm-trace-input")
        # Click first transaction to render full-chain double-entry ledger trace!
        p_adm.locator("[data-click-trace]").first.click()
        p_adm.wait_for_timeout(450)
        _check_no_overflow(p_adm, "admin-1440")
        p_adm.screenshot(path=str(SCREENSHOT_DIR / "desktop_1440_admin_trace.png"), full_page=False)
        ctx_adm.close()

        browser.close()

    assert errors == [], f"Uncaught JS errors across multi-viewport audit: {errors}"
