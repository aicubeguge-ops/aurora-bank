import { api } from "../api.js";
import { openModal, showToast, statusPill } from "../components.js";
import { escapeHtml, fmtDateTime, fmtMoney } from "../i18n.js";

const CAT_CN = {
  ALL: "全部缴费", WATER: "水费", ELECTRIC: "电费", GAS: "燃气费",
  MOBILE: "手机话费", BROADBAND: "光纤宽带", PROPERTY: "物业费", TRANSIT: "交通卡",
};

export async function renderUtilitiesView(container, ctx) {
  const { store } = ctx;
  const masked = store.amountMasked;

  let data = await api("/api/v1/utilities/bills");
  const accs = ((await api("/api/v1/accounts")).items || []).filter((a) => a.status === "ACTIVE" && a.currency === "CNY" && a.account_type !== "CREDIT_CARD");
  let cat = "ALL";
  let payAccId = accs[0]?.id || "";

  const draw = () => {
    const bills = (data.bills || []).filter((b) => cat === "ALL" || b.category === cat);
    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <h1 class="card-title" style="font-size:20px;">生活缴费中心（7 大民生场景）</h1>
          <p class="card-subtitle">水、电、燃气、手机、宽带、物业、交通卡一站式模拟查缴与自动代扣 · 已结账单严禁重复扣款</p>
        </div>
        <select class="select" id="util-pay-acc" style="width:260px;">
          ${accs.map((a) => `<option value="${a.id}" ${a.id === payAccId ? "selected" : ""}>扣款户：${escapeHtml(a.alias)} (${fmtMoney(a.available_balance_minor, "CNY", masked)})</option>`).join("")}
        </select>
      </div>

      <div class="tabs" style="margin-bottom:16px;">
        ${Object.entries(CAT_CN).map(([k, lbl]) => `<button class="tab-btn ${cat === k ? "active" : ""}" data-util-cat="${k}">${lbl}</button>`).join("")}
      </div>

      <div class="grid-12">
        <div class="card col-8">
          <div class="card-header"><h2 class="card-title">账单列表与历史凭证（${bills.length}）</h2></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>类别 / 机构</th><th>户号 / 账期</th><th class="num">金额</th><th>状态</th><th>操作</th></tr></thead>
              <tbody>
                ${bills.map((b) => `
                  <tr>
                    <td><div class="font-semibold">${CAT_CN[b.category] || b.category} · ${escapeHtml(b.provider_name)}</div><div class="text-xs text-muted">到期日 ${b.due_date}</div></td>
                    <td><div class="mono text-xs">${escapeHtml(b.customer_no)}</div><div class="text-xs text-muted">${escapeHtml(b.billing_period)}</div></td>
                    <td class="num font-bold">${fmtMoney(b.amount_minor, b.currency, masked)}</td>
                    <td>${statusPill(b.status, store.locale)}</td>
                    <td>
                      ${b.status === "UNPAID"
                        ? `<button class="btn btn-primary btn-sm" data-pay-bill="${b.id}">立即缴费</button>`
                        : `<button class="btn btn-outline btn-sm" data-bill-voucher="${escapeHtml(b.paid_biz_no || "")}" data-bill-prov="${escapeHtml(b.provider_name)}" data-bill-amt="${b.amount_minor}">查看凭证</button>`}
                    </td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>
        </div>

        <div class="col-4" style="display:flex;flex-direction:column;gap:16px;">
          <div class="card">
            <div class="card-header"><h2 class="card-title">新增模拟账单查询</h2></div>
            <form id="util-lookup-form">
              <div class="form-group"><label class="form-label">缴费类别</label>
                <select class="select" name="category">
                  ${Object.entries(CAT_CN).filter(([k]) => k !== "ALL").map(([k, v]) => `<option value="${k}">${v}</option>`).join("")}
                </select>
              </div>
              <div class="form-group"><label class="form-label">模拟户号 / 手机号 / 卡号</label><input class="input mono" name="customer_no" required placeholder="例如 EC-2026888" /></div>
              <button type="submit" class="btn btn-primary" style="width:100%;">查询本月账单</button>
            </form>
          </div>

          <div class="card">
            <div class="card-header"><h2 class="card-title">自动缴费代扣协议</h2></div>
            ${(data.autopays || []).map((ap) => `
              <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-bottom:1px solid var(--border);">
                <div>
                  <div class="font-semibold text-sm">${escapeHtml(ap.provider_name)}</div>
                  <div class="mono text-xs text-muted">${escapeHtml(ap.customer_no)} · 上限 ${fmtMoney(ap.max_amount_minor, "CNY", masked)}</div>
                </div>
                <button class="btn btn-sm ${ap.enabled ? "btn-success" : "btn-secondary"}" data-toggle-ap="${ap.id}" data-next="${ap.enabled ? "false" : "true"}">${ap.enabled ? "已开启" : "已暂停"}</button>
              </div>`).join("") || `<div class="text-sm text-muted">暂无自动代扣协议</div>`}
          </div>
        </div>
      </div>`;

    document.getElementById("util-pay-acc")?.addEventListener("change", (e) => { payAccId = e.target.value; });
    container.querySelectorAll("[data-util-cat]").forEach((b) => b.addEventListener("click", () => { cat = b.dataset.utilCat; draw(); }));

    container.querySelectorAll("[data-pay-bill]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          const r = await api(`/api/v1/utilities/bills/${b.dataset.payBill}/pay`, { method: "POST", body: { account_id: payAccId } });
          showToast(`缴费成功！凭证编号 ${r.biz_no}`, "success");
          data = await api("/api/v1/utilities/bills");
          draw();
        } catch (err) { showToast(err.message, "error"); }
      });
    });

    container.querySelectorAll("[data-bill-voucher]").forEach((b) => {
      b.addEventListener("click", () => {
        openModal("生活缴费电子凭证（模拟）", `
          <div class="sandbox-pill" style="margin-bottom:12px;">模拟环境 · 无真实资金效力</div>
          <div class="wise-breakdown">
            <div class="wise-row"><span class="text-muted">凭证编号</span><strong class="mono">${escapeHtml(b.dataset.billVoucher)}</strong></div>
            <div class="wise-row"><span class="text-muted">收费机构</span><span>${escapeHtml(b.dataset.billProv)}</span></div>
            <div class="wise-row total"><span>实缴金额</span><span class="num" style="color:var(--success);">${fmtMoney(Number(b.dataset.billAmt), "CNY", masked, true)}</span></div>
          </div>`);
      });
    });

    document.getElementById("util-lookup-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      await api("/api/v1/utilities/bills/lookup", { method: "POST", body: Object.fromEntries(fd.entries()) });
      showToast("已查询到模拟当期账单", "success");
      data = await api("/api/v1/utilities/bills");
      draw();
    });

    container.querySelectorAll("[data-toggle-ap]").forEach((b) => {
      b.addEventListener("click", async () => {
        await api(`/api/v1/utilities/autopay/${b.dataset.toggleAp}?enabled=${b.dataset.next}`, { method: "PATCH" });
        data = await api("/api/v1/utilities/bills");
        showToast("自动缴费设置已更新", "info");
        draw();
      });
    });
  };

  draw();
}
