from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fpdf import FPDF

from backend.ledger import format_minor


CJK_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\Deng.ttf",
    r"C:\Windows\Fonts\msyh.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
]


def _find_cjk_font() -> str | None:
    for p in CJK_FONT_CANDIDATES:
        if os.path.exists(p):
            return p
    return None


class AuroraPDF(FPDF):
    def __init__(self, locale: str = "zh-CN") -> None:
        super().__init__(orientation="P", unit="mm", format="A4")
        self.locale = locale
        self.set_auto_page_break(auto=True, margin=18)
        self.font_family_name = "Helvetica"
        font_path = _find_cjk_font()
        if font_path:
            try:
                self.add_font("AuroraCJK", "", font_path)
                self.add_font("AuroraCJK", "B", font_path)
                self.font_family_name = "AuroraCJK"
            except Exception:
                self.font_family_name = "Helvetica"

    def draw_aurora_header(self, title: str, subtitle: str) -> None:
        # Deep Ocean Blue banner #0B1838
        self.set_fill_color(11, 24, 56)
        self.rect(0, 0, 210, 34, style="F")

        # Original Folded Ribbon Logo (vector polygons)
        self.set_fill_color(36, 87, 245)  # Aurora Blue #2457F5
        self.polygon([(14, 24), (21, 10), (27, 10), (20, 24)], style="F")
        self.set_fill_color(118, 87, 255)  # Accent Purple #7657FF
        self.polygon([(21, 10), (27, 10), (33, 24), (27, 24)], style="F")
        self.set_fill_color(16, 185, 129)  # Mint highlight
        self.polygon([(18, 20), (28, 17), (29, 20), (19, 23)], style="F")

        self.set_text_color(255, 255, 255)
        self.set_font(self.font_family_name, "B", 15)
        self.set_xy(38, 9)
        self.cell(100, 8, "AURORA BANK  |  极光银行")

        self.set_font(self.font_family_name, "", 9)
        self.set_text_color(186, 202, 240)
        self.set_xy(38, 18)
        self.cell(120, 6, subtitle)

        # Sandbox pill badge top-right
        self.set_fill_color(245, 158, 11)
        self.set_text_color(11, 24, 56)
        self.set_font(self.font_family_name, "B", 8)
        self.set_xy(138, 11)
        badge = "模拟环境 · 无真实资金效力" if self.locale.startswith("zh") else "SANDBOX · NO REAL FUNDS"
        self.cell(58, 7, badge, align="C", fill=True)

        # Document Title
        self.set_xy(14, 41)
        self.set_text_color(17, 24, 39)
        self.set_font(self.font_family_name, "B", 14)
        self.cell(182, 9, title, new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(226, 232, 240)
        self.line(14, 51, 196, 51)
        self.ln(4)

    def footer(self) -> None:
        self.set_y(-14)
        self.set_font(self.font_family_name, "", 8)
        self.set_text_color(100, 116, 139)
        notice = (
            "模拟环境 · 无真实资金效力  |  AURORA BANK 极光银行电子回单系统  |  第 "
            f"{self.page_no()} 页"
            if self.locale.startswith("zh")
            else f"SANDBOX ENVIRONMENT · NO REAL MONETARY VALUE  |  AURORA BANK  |  Page {self.page_no()}"
        )
        self.cell(0, 8, notice, align="C")


def generate_transfer_receipt_pdf(receipt: dict[str, Any], locale: str = "zh-CN") -> bytes:
    is_zh = locale.startswith("zh")
    pdf = AuroraPDF(locale=locale)
    pdf.add_page()
    pdf.draw_aurora_header(
        "电子交易回单（模拟）" if is_zh else "Electronic Transaction Receipt (Sandbox)",
        "模拟环境 · 无真实资金效力" if is_zh else "Simulated Banking Sandbox · No Real Funds",
    )

    # Highlight amount card
    pdf.set_fill_color(245, 247, 251)
    pdf.set_draw_color(203, 213, 225)
    pdf.rect(14, 55, 182, 26, style="DF")

    pdf.set_xy(20, 59)
    pdf.set_font(pdf.font_family_name, "", 9)
    pdf.set_text_color(100, 116, 139)
    pdf.cell(80, 5, "到账金额 / 交易金额" if is_zh else "Arrival / Transfer Amount")

    pdf.set_xy(20, 66)
    pdf.set_font(pdf.font_family_name, "B", 18)
    pdf.set_text_color(11, 24, 56)
    target_ccy = receipt.get("target_currency", "CNY")
    target_amt = format_minor(int(receipt.get("target_amount_minor", 0)), target_ccy)
    pdf.cell(110, 10, f"{target_amt} {target_ccy}")

    # Status pill
    status = str(receipt.get("status", "SUCCESS"))
    pdf.set_xy(145, 64)
    if status == "SUCCESS":
        pdf.set_fill_color(16, 185, 129)
    elif status in ("REVERSED", "RETURNED", "DELAYED"):
        pdf.set_fill_color(245, 158, 11)
    else:
        pdf.set_fill_color(239, 68, 68)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font(pdf.font_family_name, "B", 10)
    pdf.cell(44, 8, status, align="C", fill=True)

    # Key-Value rows
    pdf.set_xy(14, 88)
    src_ccy = receipt.get("source_currency", "CNY")
    src_amt = format_minor(int(receipt.get("source_amount_minor", 0)), src_ccy)
    fee_amt = format_minor(int(receipt.get("fee_minor", 0)), src_ccy)
    total_debit = format_minor(int(receipt.get("source_amount_minor", 0)) + int(receipt.get("fee_minor", 0)), src_ccy)

    rows = [
        ("业务编号 / Biz No" if is_zh else "Business Reference", str(receipt.get("biz_no", "-"))),
        ("交易类型 / Type" if is_zh else "Transfer Type", str(receipt.get("transfer_type", "-"))),
        ("付款账户 / Payer" if is_zh else "Payer Account", f"{receipt.get('from_account_alias', '')} ({receipt.get('from_account_masked', '-')})"),
        ("收款方 / Payee" if is_zh else "Payee Account", f"{receipt.get('to_name', '-')} ({receipt.get('to_account_masked', '-')})"),
        ("收款银行 / Bank" if is_zh else "Recipient Bank", str(receipt.get("to_bank_name", "极光银行 Aurora Bank"))),
        ("转出本金 / Principal" if is_zh else "Principal Debited", f"{src_amt} {src_ccy}"),
        ("手续费 / Fee" if is_zh else "Fee Charged", f"{fee_amt} {src_ccy}"),
        ("付款总额 / Total Debit" if is_zh else "Total Debited", f"{total_debit} {src_ccy}"),
        ("成交汇率快照 / FX Snapshot" if is_zh else "Locked FX Rate", f"1 {src_ccy} = {receipt.get('fx_rate_str', '1.000000')} {target_ccy}"),
        ("实际到账 / Net Credit" if is_zh else "Net Credited", f"{target_amt} {target_ccy}"),
        ("账务凭证号 / Journal ID" if is_zh else "Ledger Journal ID", str(receipt.get("journal_id", "-"))),
        ("入账时间 / Executed At" if is_zh else "Executed At", str(receipt.get("executed_at", "-"))),
        ("附言备注 / Memo" if is_zh else "Memo", str(receipt.get("memo") or "-")),
    ]

    for idx, (label, val) in enumerate(rows):
        y = 88 + idx * 10
        if idx % 2 == 0:
            pdf.set_fill_color(249, 250, 251)
            pdf.rect(14, y, 182, 10, style="F")
        pdf.set_xy(18, y + 2)
        pdf.set_font(pdf.font_family_name, "", 9)
        pdf.set_text_color(100, 116, 139)
        pdf.cell(58, 6, label)

        pdf.set_xy(78, y + 2)
        pdf.set_font(pdf.font_family_name, "B", 9)
        pdf.set_text_color(17, 24, 39)
        pdf.cell(114, 6, val[:72])

    # Stamp notice
    pdf.set_xy(14, 226)
    pdf.set_fill_color(254, 243, 199)
    pdf.set_draw_color(245, 158, 11)
    pdf.rect(14, 226, 182, 18, style="DF")
    pdf.set_xy(18, 229)
    pdf.set_font(pdf.font_family_name, "B", 9)
    pdf.set_text_color(146, 64, 14)
    warn = (
        "重要声明：本回单由 AURORA BANK 极光银行仿真沙盒生成，仅用于系统演示与对账验证，"
        "所有资金、汇率和身份均为模拟，不具备任何真实金融或法律效力。"
        if is_zh
        else "NOTICE: Generated by AURORA BANK Sandbox for demonstration and reconciliation verification only. "
        "All funds, FX rates, and identities are simulated with no real financial validity."
    )
    pdf.multi_cell(174, 5, warn)

    return bytes(pdf.output())


def generate_account_statement_pdf(
    account_info: dict[str, Any],
    entries: list[dict[str, Any]],
    locale: str = "zh-CN",
) -> bytes:
    is_zh = locale.startswith("zh")
    pdf = AuroraPDF(locale=locale)
    pdf.add_page()
    pdf.draw_aurora_header(
        "账户对账单（模拟）" if is_zh else "Account Statement (Sandbox)",
        f"{account_info.get('alias', '')}  |  {account_info.get('account_no_masked', '')}  |  {account_info.get('currency', 'CNY')}",
    )

    pdf.set_xy(14, 55)
    pdf.set_font(pdf.font_family_name, "", 9)
    pdf.set_text_color(51, 65, 85)
    ccy = account_info.get("currency", "CNY")
    bal_str = format_minor(int(account_info.get("ledger_balance_minor", 0)), ccy)
    avail_str = format_minor(int(account_info.get("available_balance_minor", 0)), ccy)
    pdf.cell(
        182,
        7,
        f"账面余额: {bal_str} {ccy}    可用余额: {avail_str} {ccy}    共 {len(entries)} 条流水（模拟环境 · 无真实资金效力）"
        if is_zh
        else f"Ledger Balance: {bal_str} {ccy}   Available: {avail_str} {ccy}   Rows: {len(entries)} (Sandbox)",
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(2)

    # Table Header
    pdf.set_fill_color(11, 24, 56)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font(pdf.font_family_name, "B", 8)
    headers = (
        [("时间", 34), ("业务编号", 36), ("对手方 / 摘要", 52), ("方向", 14), ("金额", 23), ("余额", 23)]
        if is_zh
        else [("Date", 34), ("Biz No", 36), ("Counterparty / Memo", 52), ("Dir", 14), ("Amount", 23), ("Balance", 23)]
    )
    for text_h, width in headers:
        pdf.cell(width, 7, text_h, align="L" if width > 25 else "R", fill=True)
    pdf.ln()

    pdf.set_font(pdf.font_family_name, "", 7.5)
    for idx, row in enumerate(entries[:200]):
        if pdf.get_y() > 268:
            pdf.add_page()
            pdf.set_y(20)
        if idx % 2 == 0:
            pdf.set_fill_color(248, 250, 252)
        else:
            pdf.set_fill_color(255, 255, 255)
        pdf.set_text_color(17, 24, 39)
        posted = str(row.get("posted_at", ""))[:16].replace("T", " ")
        biz = str(row.get("biz_no", ""))[:18]
        desc = f"{row.get('counterparty_name', '')} {row.get('memo', '')}".strip()[:24]
        direction = row.get("direction", "")
        amt = format_minor(int(row.get("amount_minor", 0)), ccy)
        bal = format_minor(int(row.get("balance_after_minor", 0)), ccy)

        pdf.cell(34, 6.5, posted, fill=True)
        pdf.cell(36, 6.5, biz, fill=True)
        pdf.cell(52, 6.5, desc, fill=True)
        pdf.cell(14, 6.5, direction, align="R", fill=True)
        pdf.cell(23, 6.5, amt, align="R", fill=True)
        pdf.cell(23, 6.5, bal, align="R", fill=True)
        pdf.ln()

    return bytes(pdf.output())
