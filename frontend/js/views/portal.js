import { api } from "../api.js";
import {
  auroraLogoSvg,
  closeModal,
  mountThreeAurora,
  openModal,
  renderBankCard,
  showToast,
} from "../components.js";
import { escapeHtml, fmtDateTime, fmtMoney, t } from "../i18n.js";

const CAT_LABELS = {
  ALL: { zh: "全部产品", en: "All Products" },
  SAVINGS: { zh: "活期储蓄", en: "Savings" },
  DEBIT_CARD: { zh: "借记卡", en: "Debit Cards" },
  CREDIT_CARD: { zh: "信用卡", en: "Credit Cards" },
  FIXED_DEPOSIT: { zh: "定存与存单", en: "Deposits & CDs" },
  PERSONAL_LOAN: { zh: "个人贷款", en: "Personal Loans" },
  MORTGAGE: { zh: "住房按揭", en: "Mortgages" },
  AUTO_LOAN: { zh: "汽车金融", en: "Auto Loans" },
  INVESTMENT: { zh: "财富投资", en: "Investments" },
  FX: { zh: "全球外汇", en: "FX" },
  CORPORATE: { zh: "企业服务", en: "Corporate" },
};

export async function renderPortalView(container, ctx) {
  const { store, navigate, showAuthModal, registerCleanup } = ctx;
  const isEn = store.locale === "en-US";
  const [overview, prodsRes] = await Promise.all([
    api("/api/v1/portal/overview"),
    api("/api/v1/portal/products"),
  ]);
  const allProducts = prodsRes.items || [];
  let selectedCat = "ALL";
  let infoTab = "ANNOUNCEMENT";

  const draw = () => {
    const filtered = selectedCat === "ALL" ? allProducts : allProducts.filter((p) => p.category === selectedCat);
    const infoList = infoTab === "ANNOUNCEMENT" ? overview.announcements : infoTab === "NEWS" ? overview.news : overview.help;

    container.innerHTML = `
      <section class="portal-hero">
        <canvas id="aurora-three-canvas" class="portal-hero-canvas" aria-hidden="true"></canvas>
        <div class="portal-hero-grid">
          <div>
            <div class="sandbox-pill" style="margin-bottom:14px;">● ${t("sandboxNotice", store.locale)}</div>
            <h1 class="hero-headline">${isEn ? "Precision Digital Banking,<br/>Reimagined in Sandbox." : "极光数字金融，<br/>每一分流转皆可验证。"}</h1>
            <p class="hero-desc">${isEn
              ? "Experience commercial-grade personal, corporate payroll, multi-currency FX, 9-view financial analytics, and double-entry operations — all simulated with zero real funds."
              : "集个人网银、多币种锁价换汇、九维交互式财务分析、企业薪税代发多级审批与复式记账运营后台于一体，全链路模拟体验。"}</p>
            <div style="display:flex;gap:12px;flex-wrap:wrap;">
              ${store.user
                ? `<button class="btn btn-primary btn-lg" id="hero-enter-bank">${isEn ? "Open Banking Workspace" : "进入我的极光网银"}</button>`
                : `<button class="btn btn-primary btn-lg" id="hero-start-demo">${isEn ? "Sign In / Switch Demo Role" : "立即登录 / 一键切换体验角色"}</button>`}
              <button class="btn btn-secondary btn-lg" style="background:rgba(255,255,255,0.12);color:#fff;border-color:rgba(255,255,255,0.22);" id="hero-open-calc">${isEn ? "Loan & Deposit Calculator" : "存贷款试算工具"}</button>
            </div>
          </div>
          <div style="display:flex;flex-direction:column;align-items:center;gap:14px;">
            ${renderBankCard({
              id: "portal-hero-card",
              masked_no: "6228 **** **** 8801",
              holder_name: "AURORA PLATINUM",
              card_type: "AURORA",
              skin: "aurora_blue",
              status: "3D INTERACTIVE",
              expiry_mm_yy: "12/30",
            })}
            <span class="text-xs" style="color:#CBD5E1;">${isEn ? "Click card to flip · Static fallback on low-power devices" : "点击卡片体验 3D 翻面 · 低性能设备自动降级静态卡面"}</span>
          </div>
        </div>
      </section>

      <!-- Live Simulated FX & Deposit Rates -->
      <div class="grid-12" style="margin-bottom:24px;">
        <div class="card col-7">
          <div class="card-header">
            <div>
              <h2 class="card-title">${isEn ? "Simulated FX Rates" : "模拟外汇牌价"}</h2>
              <p class="card-subtitle">${isEn ? "Simulated as of:" : "模拟牌价更新时间："} ${fmtDateTime(overview.simulated_as_of, store.locale)}</p>
            </div>
            <span class="status-pill status-info">实时锁价换汇</span>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>币种对</th><th class="num">模拟参考汇率</th><th class="num">100 外币折算</th></tr></thead>
              <tbody>
                ${(overview.fx_rates || []).filter((r) => r.quote === "CNY").map((r) => `
                  <tr>
                    <td class="font-semibold">${escapeHtml(r.base)} / ${escapeHtml(r.quote)}</td>
                    <td class="num mono font-bold">${escapeHtml(r.rate_str)}</td>
                    <td class="num mono">${(Number(r.rate_str) * 100).toFixed(2)} CNY</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        </div>
        <div class="card col-5">
          <div class="card-header">
            <div>
              <h2 class="card-title">${isEn ? "Simulated Interest Rates" : "模拟存款参考年利率"}</h2>
              <p class="card-subtitle">计息基准 ACT/365 · 按分四舍五入</p>
            </div>
          </div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>存款期限</th><th class="num">模拟年化利率</th></tr></thead>
              <tbody>
                ${(overview.deposit_rates || []).map((d) => `
                  <tr>
                    <td>${escapeHtml(isEn ? d.term_en : d.term_zh)}</td>
                    <td class="num mono font-bold" style="color:var(--brand-blue);">${escapeHtml(d.apr_pct)}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      <!-- Product Catalog (10 Categories) -->
      <div class="card" style="margin-bottom:24px;">
        <div class="card-header">
          <div>
            <h2 class="card-title">${isEn ? `Financial Products (${allProducts.length})` : `产品与服务矩阵（共 ${allProducts.length} 款）`}</h2>
            <p class="card-subtitle">${isEn ? "Select any product to inspect eligibility, fees, examples, or apply after sign-in." : "覆盖储蓄、借记/信用卡、定存、贷款、投资、外汇与企业服务，登录后自动恢复所选产品。"}</p>
          </div>
        </div>
        <div class="tabs" style="margin-bottom:16px;">
          ${Object.entries(CAT_LABELS).map(([k, lbl]) => `
            <button class="tab-btn ${selectedCat === k ? "active" : ""}" data-prod-cat="${k}">${escapeHtml(isEn ? lbl.en : lbl.zh)}</button>
          `).join("")}
        </div>
        <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px;">
          ${filtered.map((p) => `
            <div class="card" style="padding:16px;display:flex;flex-direction:column;justify-content:space-between;gap:10px;">
              <div>
                <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:6px;">
                  <span class="status-pill status-neutral">${escapeHtml(CAT_LABELS[p.category]?.[isEn ? "en" : "zh"] || p.category)}</span>
                  ${p.current_rate_bps > 0 ? `<span class="mono font-bold" style="color:var(--brand-blue);">${escapeHtml(p.current_rate_pct)}</span>` : ""}
                </div>
                <div class="font-bold" style="font-size:15px;margin-bottom:4px;">${escapeHtml(isEn ? p.name_en : p.name_zh)}</div>
                <p class="text-sm text-muted" style="margin:0;">${escapeHtml(isEn ? p.summary_en : p.summary_zh)}</p>
              </div>
              <div style="display:flex;justify-content:space-between;align-items:center;padding-top:8px;border-top:1px solid var(--border);">
                <span class="mono text-xs text-muted">${escapeHtml(p.code)}</span>
                <button class="btn btn-outline btn-sm" data-prod-detail="${escapeHtml(p.id)}">${isEn ? "Details & Apply" : "详情与申请"}</button>
              </div>
            </div>
          `).join("")}
        </div>
      </div>

      <!-- Announcements, News, Help & Support Ticket -->
      <div class="grid-12">
        <div class="card col-7">
          <div class="card-header">
            <h2 class="card-title">${isEn ? "Announcements, News & Help" : "公告、资讯与帮助中心"}</h2>
            <div class="tabs">
              <button class="tab-btn ${infoTab === "ANNOUNCEMENT" ? "active" : ""}" data-info-tab="ANNOUNCEMENT">公告</button>
              <button class="tab-btn ${infoTab === "NEWS" ? "active" : ""}" data-info-tab="NEWS">资讯</button>
              <button class="tab-btn ${infoTab === "HELP" ? "active" : ""}" data-info-tab="HELP">帮助</button>
            </div>
          </div>
          <div style="display:flex;flex-direction:column;gap:12px;">
            ${(infoList || []).map((c) => `
              <div style="padding:12px;border:1px solid var(--border);border-radius:12px;">
                <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;">
                  <strong>${escapeHtml(isEn ? c.title_en : c.title_zh)}</strong>
                  <span class="status-pill status-info">${escapeHtml(c.tag)}</span>
                </div>
                <p class="text-sm text-muted" style="margin:6px 0 0;">${escapeHtml(isEn ? c.body_en : c.body_zh)}</p>
              </div>
            `).join("")}
          </div>
        </div>

        <div class="card col-5">
          <div class="card-header">
            <div>
              <h2 class="card-title">${isEn ? "Customer Support Ticket" : "在线客服工单"}</h2>
              <p class="card-subtitle">提交后自动进入运营后台工单处理队列</p>
            </div>
          </div>
          <form id="portal-ticket-form">
            <div class="form-group">
              <label class="form-label">联系邮箱</label>
              <input class="input" type="email" name="contact_email" value="${escapeHtml(store.user?.email || "")}" placeholder="you@aurora.bank" required />
            </div>
            <div class="form-group">
              <label class="form-label">问题类别</label>
              <select class="select" name="category">
                <option value="GENERAL">综合咨询</option>
                <option value="TRANSFER">转账与回单</option>
                <option value="CARD">银行卡业务</option>
                <option value="CORPORATE">企业网银</option>
              </select>
            </div>
            <div class="form-group">
              <label class="form-label">主题</label>
              <input class="input" name="subject" placeholder="简要描述您的问题" required />
            </div>
            <div class="form-group">
              <label class="form-label">详细说明</label>
              <textarea class="textarea" name="description" rows="3" placeholder="请说明模拟业务场景或业务编号..." required></textarea>
            </div>
            <button type="submit" class="btn btn-primary" style="width:100%;">提交客服工单</button>
          </form>
        </div>
      </div>`;

    const cleanup = mountThreeAurora(document.getElementById("aurora-three-canvas"));
    registerCleanup(cleanup);

    document.getElementById("hero-start-demo")?.addEventListener("click", () => showAuthModal("login"));
    document.getElementById("hero-enter-bank")?.addEventListener("click", () => {
      if (store.user.role === "ADMIN" || store.user.role === "AUDITOR") navigate("admin");
      else if (store.user.role === "CORP_USER") navigate("corporate");
      else navigate("dashboard");
    });
    document.getElementById("hero-open-calc")?.addEventListener("click", () => openCalculatorModal(store.locale));

    container.querySelectorAll("[data-prod-cat]").forEach((btn) => {
      btn.addEventListener("click", () => { selectedCat = btn.dataset.prodCat; draw(); });
    });
    container.querySelectorAll("[data-info-tab]").forEach((btn) => {
      btn.addEventListener("click", () => { infoTab = btn.dataset.infoTab; draw(); });
    });
    container.querySelectorAll("[data-prod-detail]").forEach((btn) => {
      btn.addEventListener("click", () => openProductDetail(btn.dataset.prodDetail, ctx));
    });

    document.getElementById("portal-ticket-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api("/api/v1/portal/tickets", { method: "POST", body: Object.fromEntries(fd.entries()) });
        showToast(`工单已提交（编号 ${res.ticket_no}），运营人员将在后台回复`, "success");
        e.target.reset();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    container.querySelectorAll("[data-card-flip]").forEach((el) => {
      el.addEventListener("click", () => el.classList.toggle("flipped"));
    });
  };

  draw();

  // If user just signed in after clicking a product, automatically restore that product modal!
  if (store.pendingProductId && store.user) {
    const pid = store.pendingProductId;
    store.pendingProductId = null;
    openProductDetail(pid, ctx);
  }
}

async function openProductDetail(productId, ctx) {
  const { store, navigate, showAuthModal } = ctx;
  try {
    const res = await api(`/api/v1/portal/products/${encodeURIComponent(productId)}`);
    const p = res.product;
    const vers = res.versions || [];
    const html = `
      <div class="sandbox-pill" style="margin-bottom:10px;">${escapeHtml(p.code)} · 模拟产品详情</div>
      <p style="margin:0 0 12px;">${escapeHtml(p.summary_zh)}</p>
      <div class="wise-breakdown" style="margin-bottom:14px;">
        <div class="wise-row"><span class="text-muted">适用条件</span><span>${escapeHtml(p.eligibility_zh)}</span></div>
        <div class="wise-row"><span class="text-muted">费用与利率说明</span><span>${escapeHtml(p.fee_desc_zh)}</span></div>
        <div class="wise-row"><span class="text-muted">收益/费用示例</span><span>${escapeHtml(p.example_zh)}</span></div>
        <div class="wise-row"><span class="text-muted">当前参考年化</span><span class="mono font-bold" style="color:var(--brand-blue);">${escapeHtml(p.current_rate_pct)}</span></div>
      </div>
      ${vers.length ? `
      <div class="text-xs text-muted" style="margin-bottom:12px;">
        <strong>利率版本记录：</strong>
        ${vers.map((v) => `v${v.version_no} (${v.rate_pct}, 生效 ${fmtDateTime(v.effective_from)})`).join(" · ")}
      </div>` : ""}
      <div style="display:flex;gap:10px;justify-content:flex-end;">
        <button class="btn btn-secondary" id="prod-open-calc">收益/月供试算</button>
        <button class="btn btn-primary" id="prod-apply-now">${store.user ? "立即前往办理" : "登录后办理（自动恢复本产品）"}</button>
      </div>`;
    openModal(p.name_zh, html);
    document.getElementById("prod-open-calc")?.addEventListener("click", () => openCalculatorModal(store.locale));
    document.getElementById("prod-apply-now")?.addEventListener("click", () => {
      if (!store.user) {
        store.pendingProductId = p.id;
        showAuthModal("login");
        return;
      }
      closeModal();
      if (["DEBIT_CARD", "CREDIT_CARD"].includes(p.category)) navigate("cards");
      else if (["FIXED_DEPOSIT", "PERSONAL_LOAN", "MORTGAGE", "AUTO_LOAN", "INVESTMENT"].includes(p.category)) navigate("finance");
      else if (p.category === "FX") navigate("transfer");
      else if (p.category === "CORPORATE") navigate("corporate");
      else navigate("accounts");
    });
  } catch (e) {
    showToast(e.message, "error");
  }
}

function openCalculatorModal(locale) {
  const html = `
    <div class="tabs" style="margin-bottom:14px;">
      <button class="tab-btn active" data-calc-tab="loan">贷款月供试算</button>
      <button class="tab-btn" data-calc-tab="deposit">定期存款试算</button>
    </div>
    <div id="calc-loan-pane">
      <form id="calc-loan-form">
        <div class="form-row">
          <div class="form-group"><label class="form-label">借款本金 (CNY)</label><input class="input num" name="principal" type="number" step="0.01" value="1000" required /></div>
          <div class="form-group"><label class="form-label">期限 (月)</label><input class="input num" name="term" type="number" value="3" min="1" max="360" required /></div>
        </div>
        <div class="form-row">
          <div class="form-group"><label class="form-label">年化利率 (%)（支持 0%）</label><input class="input num" name="apr" type="number" step="0.01" value="0" min="0" max="24" required /></div>
          <div class="form-group"><label class="form-label">还款方式</label><select class="select" name="method"><option value="EQUAL_INSTALLMENT">等额本息</option><option value="EQUAL_PRINCIPAL">等额本金</option></select></div>
        </div>
        <button type="submit" class="btn btn-primary" style="width:100%;">计算精确还款计划</button>
      </form>
      <div id="calc-loan-out" style="margin-top:14px;"></div>
    </div>
    <div id="calc-dep-pane" style="display:none;">
      <form id="calc-dep-form">
        <div class="form-row">
          <div class="form-group"><label class="form-label">存款本金 (CNY)</label><input class="input num" name="principal" type="number" step="0.01" value="100000" required /></div>
          <div class="form-group"><label class="form-label">期限 (月)</label><input class="input num" name="term" type="number" value="12" min="1" max="60" required /></div>
        </div>
        <div class="form-group"><label class="form-label">年化利率 (%)</label><input class="input num" name="apr" type="number" step="0.01" value="2.15" required /></div>
        <button type="submit" class="btn btn-primary" style="width:100%;">试算到期利息</button>
      </form>
      <div id="calc-dep-out" style="margin-top:14px;"></div>
    </div>`;
  const modal = openModal("存贷款精确试算工具（按分舍入）", html, { large: true });
  modal.body.querySelectorAll("[data-calc-tab]").forEach((b) => {
    b.addEventListener("click", () => {
      modal.body.querySelectorAll("[data-calc-tab]").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      modal.body.querySelector("#calc-loan-pane").style.display = b.dataset.calcTab === "loan" ? "block" : "none";
      modal.body.querySelector("#calc-dep-pane").style.display = b.dataset.calcTab === "deposit" ? "block" : "none";
    });
  });

  modal.body.querySelector("#calc-loan-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const res = await api("/api/v1/portal/calculators/loan", {
      method: "POST",
      body: {
        principal_minor: Math.round(Number(fd.get("principal")) * 100),
        term_months: Number(fd.get("term")),
        apr_bps: Math.round(Number(fd.get("apr")) * 100),
        method: fd.get("method"),
      },
    });
    modal.body.querySelector("#calc-loan-out").innerHTML = `
      <div class="wise-breakdown" style="margin-bottom:10px;">
        <div class="wise-row"><span>总本金</span><span class="num font-bold">${fmtMoney(res.total_principal_minor)}</span></div>
        <div class="wise-row"><span>总利息</span><span class="num font-bold">${fmtMoney(res.total_interest_minor)}</span></div>
        <div class="wise-row total"><span>还款总额</span><span class="num">${fmtMoney(res.total_repayment_minor)}</span></div>
      </div>
      <div class="table-wrap" style="max-height:200px;overflow-y:auto;">
        <table class="data-table">
          <thead><tr><th>期次</th><th>日期</th><th class="num">本金</th><th class="num">利息</th><th class="num">本期应还</th><th class="num">剩余本金</th></tr></thead>
          <tbody>
            ${res.schedule.map((s) => `<tr><td>第${s.period_no}期</td><td>${s.due_date}</td><td class="num">${fmtMoney(s.principal_minor)}</td><td class="num">${fmtMoney(s.interest_minor)}</td><td class="num font-semibold">${fmtMoney(s.total_minor)}</td><td class="num">${fmtMoney(s.remaining_after_minor)}</td></tr>`).join("")}
          </tbody>
        </table>
      </div>`;
  });

  modal.body.querySelector("#calc-dep-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    const res = await api("/api/v1/portal/calculators/deposit", {
      method: "POST",
      body: {
        principal_minor: Math.round(Number(fd.get("principal")) * 100),
        term_months: Number(fd.get("term")),
        apr_bps: Math.round(Number(fd.get("apr")) * 100),
      },
    });
    modal.body.querySelector("#calc-dep-out").innerHTML = `
      <div class="wise-breakdown">
        <div class="wise-row"><span>计息基准</span><span>${escapeHtml(res.days_basis)}</span></div>
        <div class="wise-row"><span>舍入规则</span><span>${escapeHtml(res.rounding_rule)}</span></div>
        <div class="wise-row"><span>提前支取规则</span><span>${escapeHtml(res.early_withdrawal_rule)}</span></div>
        <div class="wise-row"><span>预计到期利息</span><span class="num font-bold" style="color:var(--success);">${fmtMoney(res.estimated_interest_minor)}</span></div>
        <div class="wise-row total"><span>到期本息合计</span><span class="num">${fmtMoney(res.maturity_total_minor)}</span></div>
      </div>`;
  });
}
