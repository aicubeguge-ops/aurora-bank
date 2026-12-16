import { api, downloadWithAuth } from "../api.js";
import { closeModal, openModal, showReceiptModal, showToast, statusPill } from "../components.js";
import { escapeHtml, fmtDateTime, fmtMoney, t } from "../i18n.js";

export async function renderAccountsView(container, ctx) {
  const { store, navigate } = ctx;
  const loc = store.locale;
  const isEn = loc === "en-US";
  const masked = store.amountMasked;

  let accData = await api("/api/v1/accounts");
  let accounts = accData.items || [];
  let selectedId = accounts[0]?.id || "";
  let filterQ = "";
  let filterDir = "";
  let page = 1;

  const loadAndDraw = async () => {
    const selected = accounts.find((a) => a.id === selectedId) || accounts[0];
    if (selected) selectedId = selected.id;
    let detail = null;
    let txRes = { total: 0, items: [] };
    if (selected) {
      const qs = new URLSearchParams({ page: String(page), page_size: "15" });
      if (filterQ) qs.set("q", filterQ);
      if (filterDir) qs.set("direction", filterDir);
      [detail, txRes] = await Promise.all([
        api(`/api/v1/accounts/${selected.id}`),
        api(`/api/v1/accounts/${selected.id}/transactions?${qs.toString()}`),
      ]);
    }

    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <h1 class="card-title" style="font-size:20px;">${isEn ? "Accounts & Ledger Statements" : "个人账户与双边流水对账"}</h1>
          <p class="card-subtitle">支持活期、储蓄、定期、多币种及联名账户管理与 PDF/CSV 对账单导出</p>
        </div>
        <button class="btn btn-primary" id="btn-open-account">+ ${isEn ? "Open Account" : "自助开立新账户"}</button>
      </div>

      <div class="grid-12">
        <!-- Left Account List -->
        <div class="col-4" style="display:flex;flex-direction:column;gap:10px;">
          ${accounts.map((a) => `
            <div class="card" style="padding:14px;cursor:pointer;border-color:${a.id === selectedId ? "var(--brand-blue)" : "var(--border)"};box-shadow:${a.id === selectedId ? "0 0 0 2px rgba(36,87,245,0.18)" : "var(--shadow-sm)"};" data-select-acc="${a.id}">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;">
                <strong>${escapeHtml(a.alias)}</strong>
                ${statusPill(a.status, loc)}
              </div>
              <div class="num font-bold" style="font-size:20px;">${fmtMoney(a.available_balance_minor, a.currency, masked, true)}</div>
              <div class="text-xs text-muted mono" style="margin-top:4px;">${escapeHtml(a.account_no_masked)} · ${escapeHtml(a.account_type)}</div>
              ${a.held_amount_minor > 0 ? `<div class="text-xs" style="color:var(--warning);margin-top:3px;">账面 ${fmtMoney(a.ledger_balance_minor, a.currency, masked)} · 冻结 ${fmtMoney(a.held_amount_minor, a.currency, masked)}</div>` : ""}
              ${a.members && a.members.length ? `<div class="text-xs text-muted" style="margin-top:4px;">联名成员: ${a.members.map((m) => `${m.full_name}(${m.permission})`).join(", ")}</div>` : ""}
            </div>
          `).join("")}
        </div>

        <!-- Right Account Detail + Ledger Transactions -->
        <div class="col-8" style="display:flex;flex-direction:column;gap:16px;">
          ${selected ? `
          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">${escapeHtml(selected.alias)}</h2>
                <div class="mono text-xs text-muted">${escapeHtml(selected.account_no)} · ${escapeHtml(selected.account_type)} (${selected.currency})</div>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button class="btn btn-primary btn-sm" id="acc-btn-transfer">发起转账</button>
                <button class="btn btn-secondary btn-sm" id="acc-btn-rename">修改别名</button>
                <button class="btn btn-secondary btn-sm" id="acc-btn-hold">资金冻结/解冻</button>
                ${selected.status === "ACTIVE"
                  ? `<button class="btn btn-outline btn-sm" id="acc-btn-freeze">冻结账户</button>`
                  : `<button class="btn btn-success btn-sm" id="acc-btn-unfreeze">解冻账户</button>`}
                <button class="btn btn-ghost btn-sm" id="acc-btn-close" style="color:var(--error);">销户</button>
              </div>
            </div>

            <div style="display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-bottom:12px;">
              <div class="wise-breakdown"><span class="text-xs text-muted">可用余额</span><strong class="num" style="font-size:18px;color:var(--brand-blue);">${fmtMoney(selected.available_balance_minor, selected.currency, masked)}</strong></div>
              <div class="wise-breakdown"><span class="text-xs text-muted">账面余额</span><strong class="num" style="font-size:18px;">${fmtMoney(selected.ledger_balance_minor, selected.currency, masked)}</strong></div>
              <div class="wise-breakdown"><span class="text-xs text-muted">冻结金额</span><strong class="num" style="font-size:18px;color:var(--warning);">${fmtMoney(selected.held_amount_minor, selected.currency, masked)}</strong></div>
            </div>

            ${(detail?.holds || []).filter((h) => h.status === "ACTIVE").length ? `
            <div style="padding:10px 12px;background:var(--warning-bg);border:1px solid var(--warning-border);border-radius:10px;margin-bottom:10px;">
              <div class="text-xs font-bold" style="margin-bottom:6px;">当前生效资金冻结记录</div>
              ${detail.holds.filter((h) => h.status === "ACTIVE").map((h) => `
                <div style="display:flex;justify-content:space-between;align-items:center;font-size:12px;padding:3px 0;">
                  <span>${escapeHtml(h.reason)} · <strong class="num">${fmtMoney(h.amount_minor, h.currency, masked)}</strong></span>
                  <button class="btn btn-secondary btn-sm" data-release-hold="${h.id}">解除冻结</button>
                </div>`).join("")}
            </div>` : ""}
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">${isEn ? `Ledger Transactions (${txRes.total})` : `账户明细流水（共 ${txRes.total} 笔）`}</h2>
                <p class="card-subtitle">复式记账不可篡改分录 · 导出文件标注「模拟环境 · 无真实资金效力」</p>
              </div>
              <div style="display:flex;gap:8px;flex-wrap:wrap;">
                <button class="btn btn-outline btn-sm" id="btn-export-csv">${t("downloadCsv", loc)}</button>
                <button class="btn btn-primary btn-sm" id="btn-export-pdf">${isEn ? "PDF Statement" : "下载 PDF 对账单"}</button>
              </div>
            </div>

            <div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px;">
              <input class="input" id="tx-filter-q" value="${escapeHtml(filterQ)}" placeholder="搜索对手方 / 备注 / 业务编号..." style="flex:1;min-width:180px;" />
              <select class="select" id="tx-filter-dir" style="width:130px;">
                <option value="">全部方向</option>
                <option value="DEBIT" ${filterDir === "DEBIT" ? "selected" : ""}>支出 DEBIT</option>
                <option value="CREDIT" ${filterDir === "CREDIT" ? "selected" : ""}>收入 CREDIT</option>
              </select>
              <button class="btn btn-secondary" id="tx-filter-go">筛选</button>
            </div>

            <div class="table-wrap">
              <table class="data-table">
                <thead>
                  <tr>
                    <th>入账时间</th>
                    <th>业务编号 / 摘要</th>
                    <th>分类</th>
                    <th class="num">金额</th>
                    <th class="num">交易后余额</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  ${(txRes.items || []).map((tx) => {
                    const isInc = tx.direction === "CREDIT" && selected.account_type !== "CREDIT_CARD";
                    return `
                      <tr>
                        <td class="text-xs text-muted" style="white-space:nowrap;">${fmtDateTime(tx.posted_at, loc)}</td>
                        <td>
                          <div class="font-semibold">${escapeHtml(tx.counterparty_name || tx.description)}</div>
                          <div class="mono text-xs text-muted">${escapeHtml(tx.biz_no)} ${tx.memo ? `· ${escapeHtml(tx.memo)}` : ""}</div>
                        </td>
                        <td><span class="status-pill status-neutral">${escapeHtml(tx.category_code)}</span></td>
                        <td class="num font-bold" style="color:${isInc ? "var(--success)" : "var(--text)"};">${isInc ? "+" : "-"}${fmtMoney(tx.amount_minor, tx.currency, masked)}</td>
                        <td class="num text-muted">${fmtMoney(tx.balance_after_minor, tx.currency, masked)}</td>
                        <td>
                          ${["TRANSFER", "FX_EXCHANGE"].includes(tx.journal_type)
                            ? `<button class="btn btn-ghost btn-sm" data-view-rcpt="${escapeHtml(tx.biz_no)}">回单</button>`
                            : `<span class="text-xs text-muted">${escapeHtml(tx.journal_type)}</span>`}
                        </td>
                      </tr>`;
                  }).join("")}
                </tbody>
              </table>
            </div>

            <div style="display:flex;justify-content:space-between;align-items:center;margin-top:14px;">
              <span class="text-xs text-muted">第 ${page} 页 · 每页 15 条</span>
              <div style="display:flex;gap:8px;">
                <button class="btn btn-secondary btn-sm" id="tx-prev" ${page <= 1 ? "disabled" : ""}>上一页</button>
                <button class="btn btn-secondary btn-sm" id="tx-next" ${page * 15 >= txRes.total ? "disabled" : ""}>下一页</button>
              </div>
            </div>
          </div>` : `<div class="card empty-state">暂无账户</div>`}
        </div>
      </div>`;

    container.querySelectorAll("[data-select-acc]").forEach((el) => {
      el.addEventListener("click", () => { selectedId = el.dataset.selectAcc; page = 1; loadAndDraw(); });
    });
    container.querySelectorAll("[data-view-rcpt]").forEach((b) => {
      b.addEventListener("click", () => showReceiptModal(b.dataset.viewRcpt, loc, masked));
    });
    container.querySelectorAll("[data-release-hold]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          await api(`/api/v1/holds/${b.dataset.releaseHold}/release`, { method: "POST" });
          showToast("已解除冻结，可用余额立即恢复", "success");
          accData = await api("/api/v1/accounts");
          accounts = accData.items || [];
          loadAndDraw();
        } catch (e) { showToast(e.message, "error"); }
      });
    });

    document.getElementById("tx-filter-go")?.addEventListener("click", () => {
      filterQ = document.getElementById("tx-filter-q").value.trim();
      filterDir = document.getElementById("tx-filter-dir").value;
      page = 1;
      loadAndDraw();
    });
    document.getElementById("tx-prev")?.addEventListener("click", () => { if (page > 1) { page--; loadAndDraw(); } });
    document.getElementById("tx-next")?.addEventListener("click", () => { page++; loadAndDraw(); });
    document.getElementById("acc-btn-transfer")?.addEventListener("click", () => navigate("transfer"));

    document.getElementById("btn-export-csv")?.addEventListener("click", async () => {
      await downloadWithAuth(`/api/v1/accounts/${selected.id}/statement?fmt=csv`, `aurora_statement_${selected.account_no.slice(-4)}.csv`);
      showToast("CSV 对账单已导出", "success");
    });
    document.getElementById("btn-export-pdf")?.addEventListener("click", async () => {
      await downloadWithAuth(`/api/v1/accounts/${selected.id}/statement?fmt=pdf&locale=${loc}`, `aurora_statement_${selected.account_no.slice(-4)}.pdf`);
      showToast("PDF 对账单已生成下载", "success");
    });

    document.getElementById("btn-open-account")?.addEventListener("click", () => {
      const m = openModal("自助开立新账户（模拟）", `
        <form id="open-acc-form">
          <div class="form-row">
            <div class="form-group"><label class="form-label">账户类型</label>
              <select class="select" name="account_type" id="new-acc-type">
                <option value="CHECKING">活期结算户 CHECKING</option>
                <option value="SAVINGS">储蓄账户 SAVINGS</option>
                <option value="MULTI_CURRENCY">多币种外币户 MULTI_CURRENCY</option>
                <option value="JOINT">家庭联名账户 JOINT</option>
              </select>
            </div>
            <div class="form-group"><label class="form-label">币种</label>
              <select class="select" name="currency">
                <option value="CNY">CNY 人民币</option><option value="USD">USD 美元</option><option value="EUR">EUR 欧元</option><option value="HKD">HKD 港币</option><option value="GBP">GBP 英镑</option><option value="JPY">JPY 日元</option>
              </select>
            </div>
          </div>
          <div class="form-group"><label class="form-label">账户别名</label><input class="input" name="alias" required placeholder="例如：旅游外汇储备户" /></div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">联名成员用户名（仅联名户）</label><input class="input" name="joint_member_username" placeholder="如 bob" /></div>
            <div class="form-group"><label class="form-label">联名成员权限</label>
              <select class="select" name="joint_permission"><option value="TRANSACT">可动账 TRANSACT</option><option value="VIEW_ONLY">仅查看 VIEW_ONLY</option></select>
            </div>
          </div>
          <button type="submit" class="btn btn-primary" style="width:100%;">确认开户</button>
        </form>`);
      m.body.querySelector("#open-acc-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const r = await api("/api/v1/accounts", { method: "POST", body: Object.fromEntries(fd.entries()) });
          closeModal();
          showToast("新账户开立成功", "success");
          accData = await api("/api/v1/accounts");
          accounts = accData.items || [];
          selectedId = r.account.id;
          loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
    });

    document.getElementById("acc-btn-rename")?.addEventListener("click", () => {
      const m = openModal("修改账户别名", `<form id="ren-f"><div class="form-group"><label class="form-label">新别名</label><input class="input" name="alias" value="${escapeHtml(selected.alias)}" required /></div><button class="btn btn-primary" style="width:100%;">保存</button></form>`);
      m.body.querySelector("#ren-f")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        await api(`/api/v1/accounts/${selected.id}/alias`, { method: "PATCH", body: { alias: new FormData(e.target).get("alias") } });
        closeModal();
        accData = await api("/api/v1/accounts"); accounts = accData.items || [];
        showToast("别名已更新", "success"); loadAndDraw();
      });
    });

    document.getElementById("acc-btn-hold")?.addEventListener("click", () => {
      const m = openModal("新增资金冻结（可用余额扣减演练）", `
        <form id="hld-f">
          <div class="form-group"><label class="form-label">冻结金额 (${selected.currency})</label><input class="input num" name="amt" type="number" step="0.01" value="100" required /></div>
          <div class="form-group"><label class="form-label">冻结原因</label><input class="input" name="reason" value="模拟保证金冻结" required /></div>
          <button class="btn btn-primary" style="width:100%;">确认冻结资金</button>
        </form>`);
      m.body.querySelector("#hld-f")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          await api(`/api/v1/accounts/${selected.id}/holds`, { method: "POST", body: { amount_minor: Math.round(Number(fd.get("amt")) * 100), reason: fd.get("reason") } });
          closeModal();
          accData = await api("/api/v1/accounts"); accounts = accData.items || [];
          showToast("资金已冻结，可用余额已同步扣减", "warning"); loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
    });

    document.getElementById("acc-btn-freeze")?.addEventListener("click", async () => {
      try {
        await api(`/api/v1/accounts/${selected.id}/freeze`, { method: "POST", body: { reason: "用户自助安全冻结" } });
        accData = await api("/api/v1/accounts"); accounts = accData.items || [];
        showToast("账户已冻结", "warning"); loadAndDraw();
      } catch (e) { showToast(e.message, "error"); }
    });
    document.getElementById("acc-btn-unfreeze")?.addEventListener("click", async () => {
      try {
        await api(`/api/v1/accounts/${selected.id}/unfreeze`, { method: "POST", body: { reason: "用户自助申请解冻" } });
        accData = await api("/api/v1/accounts"); accounts = accData.items || [];
        showToast("账户已恢复正常", "success"); loadAndDraw();
      } catch (e) { showToast(e.message, "error"); }
    });
    document.getElementById("acc-btn-close")?.addEventListener("click", async () => {
      try {
        await api(`/api/v1/accounts/${selected.id}/close`, { method: "POST" });
        accData = await api("/api/v1/accounts"); accounts = accData.items || [];
        selectedId = accounts[0]?.id || "";
        showToast("账户已销户", "info"); loadAndDraw();
      } catch (e) { showToast(e.message, "error"); }
    });
  };

  await loadAndDraw();
}
