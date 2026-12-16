import { api } from "../api.js";
import {
  closeModal,
  icon,
  initChart,
  openModal,
  renderBankCard,
  showReceiptModal,
  showToast,
} from "../components.js";
import { escapeHtml, fmtDateTime, fmtMoney, t } from "../i18n.js";

export async function renderDashboardView(container, ctx) {
  const { store, navigate } = ctx;
  const loc = store.locale;
  const isEn = loc === "en-US";
  const masked = store.amountMasked;

  const data = await api("/api/v1/dashboard/summary");
  const k = data.kpis;
  const cards = data.cards || [];
  let activeCardIdx = 0;

  // User customizable widget visibility & order
  const defaultWidgets = ["recent_txns", "budgets_goals", "todos_alloc"];
  const savedPrefs = store.user?.dashboard_prefs || {};
  const widgetOrder = Array.isArray(savedPrefs.order) && savedPrefs.order.length ? savedPrefs.order : defaultWidgets;
  const hiddenSet = new Set(savedPrefs.hidden || []);

  const draw = () => {
    const curCard = cards[activeCardIdx] || {
      id: "demo", masked_no: "尚未开立实体卡", holder_name: store.user?.full_name || "AURORA",
      card_type: "DEBIT", skin: "aurora_blue", status: "ACTIVE", expiry_mm_yy: "12/30",
    };

    const widgetBlocks = {
      recent_txns: () => `
        <div class="card col-8">
          <div class="card-header">
            <div>
              <h2 class="card-title">${t("recentTxns", loc)}</h2>
              <p class="card-subtitle">${isEn ? "Click any transfer row to open its verified electronic receipt" : "点击转账流水可直接核验电子回单与下载 PDF"}</p>
            </div>
            <button class="btn btn-outline btn-sm" id="dash-view-all-tx">${t("viewAll", loc)}</button>
          </div>
          ${(data.recent_transactions || []).length === 0
            ? `<div class="empty-state">暂无交易流水，点击上方「立即转账」体验首笔模拟交易。</div>`
            : `<div class="table-wrap">
                <table class="data-table">
                  <thead>
                    <tr>
                      <th>时间</th>
                      <th>对手方 / 摘要</th>
                      <th>账户</th>
                      <th class="num">金额</th>
                      <th class="num">交易后余额</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${data.recent_transactions.slice(0, 8).map((tx) => {
                      const isCredit = tx.direction === "CREDIT" && tx.account_type !== "CREDIT_CARD";
                      const sign = isCredit ? "+" : "-";
                      const col = isCredit ? "var(--success)" : "var(--text)";
                      return `
                        <tr style="cursor:pointer;" data-open-biz="${escapeHtml(tx.biz_no)}" data-jtype="${escapeHtml(tx.journal_type)}">
                          <td class="text-xs text-muted" style="white-space:nowrap;">${fmtDateTime(tx.posted_at, loc)}</td>
                          <td>
                            <div class="font-semibold">${escapeHtml(tx.counterparty_name || tx.memo || tx.journal_type)}</div>
                            <div class="mono text-xs text-muted">${escapeHtml(tx.biz_no)}</div>
                          </td>
                          <td class="text-sm">${escapeHtml(tx.account_alias)}</td>
                          <td class="num font-bold" style="color:${col};">${sign}${fmtMoney(tx.amount_minor, tx.currency, masked)}</td>
                          <td class="num text-muted">${fmtMoney(tx.balance_after_minor, tx.currency, masked)}</td>
                        </tr>`;
                    }).join("")}
                  </tbody>
                </table>
              </div>`}
        </div>`,
      budgets_goals: () => `
        <div class="card col-4">
          <div class="card-header">
            <h2 class="card-title">${isEn ? "Savings Goals & Todos" : "储蓄目标与待办提醒"}</h2>
            <button class="btn btn-ghost btn-sm" id="dash-go-analytics">${isEn ? "Analytics" : "分析"}</button>
          </div>
          <div style="display:flex;flex-direction:column;gap:14px;">
            ${(data.savings_goals || []).map((g) => `
              <div>
                <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:5px;">
                  <span class="font-semibold">${escapeHtml(g.name)}</span>
                  <span class="num font-bold" style="color:var(--brand-blue);">${g.pct}%</span>
                </div>
                <div class="progress-track"><div class="progress-fill success" style="width:${g.pct}%;"></div></div>
                <div class="text-xs text-muted num" style="margin-top:4px;">${fmtMoney(g.current_minor, "CNY", masked)} / ${fmtMoney(g.target_minor, "CNY", masked)}</div>
              </div>
            `).join("")}
            <div style="border-top:1px solid var(--border);padding-top:12px;">
              <div class="text-xs font-bold text-muted" style="margin-bottom:8px;">${isEn ? "UPCOMING BILLS & TODOS" : "待办账单与提醒"}</div>
              ${(data.todos || []).length === 0
                ? `<div class="text-sm text-muted">暂无到期账单 🎉</div>`
                : data.todos.map((td) => `
                  <div style="display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-bottom:1px solid var(--border);">
                    <div>
                      <div class="text-sm font-semibold">${escapeHtml(td.title)}</div>
                      <div class="text-xs text-muted">到期 ${escapeHtml(td.due)}</div>
                    </div>
                    <button class="btn btn-secondary btn-sm" data-todo-nav="${escapeHtml(td.action)}">${fmtMoney(td.amount_minor, td.currency, masked)}</button>
                  </div>`).join("")}
            </div>
          </div>
        </div>`,
      todos_alloc: () => `
        <div class="card col-12">
          <div class="card-header">
            <div>
              <h2 class="card-title">${isEn ? "Multi-Currency Accounts & Asset Allocation" : "多币种账户汇总与资产配置"}</h2>
              <p class="card-subtitle">${isEn ? "FX valuation as of:" : "多币种折算参考时间："} ${fmtDateTime(data.fx_valuation.simulated_as_of, loc)} (USD=${data.fx_valuation.rates.USD || "7.20"}, HKD=${data.fx_valuation.rates.HKD || "0.925"})</p>
            </div>
            <button class="btn btn-outline btn-sm" id="dash-go-accounts">${isEn ? "Manage Accounts" : "管理全部账户"}</button>
          </div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px;">
            ${(data.accounts || []).map((a) => `
              <div style="padding:14px;border:1px solid var(--border);border-radius:14px;cursor:pointer;" data-acc-card="${a.id}">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                  <span class="font-semibold text-sm">${escapeHtml(a.alias)}</span>
                  <span class="status-pill status-neutral">${escapeHtml(a.currency)}</span>
                </div>
                <div class="num font-bold" style="font-size:18px;">${fmtMoney(a.available_balance_minor, a.currency, masked)}</div>
                <div class="text-xs text-muted mono" style="margin-top:4px;">${escapeHtml(a.account_no_masked)} · ${escapeHtml(a.account_type)}</div>
                ${a.held_amount_minor > 0 ? `<div class="text-xs" style="color:var(--warning);margin-top:2px;">冻结 ${fmtMoney(a.held_amount_minor, a.currency, masked)}</div>` : ""}
              </div>
            `).join("")}
          </div>
        </div>`,
    };

    container.innerHTML = `
      <!-- Row 1: 12-Col Desktop Split (Left 8-Col Net Worth & Trend + 1 Primary CTA | Right 4-Col Interactive Card) -->
      <div class="grid-12" style="margin-bottom:18px;">
        <div class="card col-8">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:14px;flex-wrap:wrap;margin-bottom:14px;">
            <div>
              <div class="text-sm text-muted">${t("availableBalance", loc)}</div>
              <div class="num font-bold" style="font-size:clamp(26px,3.2vw,36px);letter-spacing:-0.6px;margin:2px 0;" id="dash-available-val">
                ${fmtMoney(k.available_balance_cny_minor, "CNY", masked)}
              </div>
              <div style="display:flex;gap:16px;flex-wrap:wrap;margin-top:6px;font-size:12px;">
                <span><span class="text-muted">${t("netWorth", loc)}:</span> <strong class="num">${fmtMoney(k.net_worth_cny_minor, "CNY", masked)}</strong></span>
                <span><span class="text-muted">${t("totalAssets", loc)}:</span> <strong class="num">${fmtMoney(k.total_assets_cny_minor, "CNY", masked)}</strong></span>
                <span><span class="text-muted">${t("heldAmount", loc)}:</span> <strong class="num">${fmtMoney(k.held_amount_cny_minor, "CNY", masked)}</strong></span>
                <span><span class="text-muted">${t("totalLiabilities", loc)}:</span> <strong class="num" style="color:var(--warning);">${fmtMoney(k.total_liabilities_cny_minor, "CNY", masked)}</strong></span>
              </div>
            </div>
            <div style="display:flex;gap:8px;align-items:center;">
              <button class="btn btn-primary btn-lg" id="dash-primary-transfer">${icon("send")} ${t("transferNow", loc)}</button>
              <button class="icon-btn" id="dash-customize-btn" title="自定义首页模块" aria-label="自定义首页模块">⚙</button>
            </div>
          </div>

          <div style="display:flex;gap:20px;margin-bottom:8px;font-size:13px;">
            <span>${t("monthIncome", loc)} <strong class="num" style="color:var(--success);">+${fmtMoney(k.month_income_cny_minor, "CNY", masked)}</strong></span>
            <span>${t("monthExpense", loc)} <strong class="num" style="color:var(--error);">-${fmtMoney(k.month_expense_cny_minor, "CNY", masked)}</strong></span>
          </div>
          <div id="dash-trend-chart" class="chart-box-sm" aria-label="近6个月收支趋势图"></div>
        </div>

        <div class="card col-4" style="display:flex;flex-direction:column;justify-content:space-between;gap:14px;">
          <div style="display:flex;justify-content:space-between;align-items:center;">
            <div>
              <h2 class="card-title">${isEn ? "Active Card" : "当前主力卡片"}</h2>
              <p class="card-subtitle">${cards.length ? `${activeCardIdx + 1} / ${cards.length}` : "0 张卡"}</p>
            </div>
            <div style="display:flex;gap:6px;">
              <button class="icon-btn" id="dash-card-prev" aria-label="上一张卡">‹</button>
              <button class="icon-btn" id="dash-card-next" aria-label="下一张卡">›</button>
            </div>
          </div>
          <div id="dash-card-swipe-zone" style="display:flex;justify-content:center;">
            ${renderBankCard(curCard)}
          </div>
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
            <span class="text-xs text-muted">${isEn ? "Daily Limit" : "单日限额"}: <strong class="num">${fmtMoney(curCard.daily_limit_minor || 10000000, "CNY", masked)}</strong></span>
            <button class="btn btn-outline btn-sm" id="dash-manage-cards">${isEn ? "Manage Cards" : "卡片管理"}</button>
          </div>
        </div>
      </div>

      <!-- Quick Actions & 1-Tap Favorite Payees (2-Click Mobile Transfer Path!) -->
      <div class="grid-12" style="margin-bottom:20px;">
        <div class="col-5">
          <div class="quick-actions-grid">
            <button class="quick-action-btn" id="qa-transfer"><div class="qa-icon-circle">${icon("send")}</div><span>${t("quickTransfer", loc)}</span></button>
            <button class="quick-action-btn" id="qa-receive"><div class="qa-icon-circle" style="background:var(--success-bg);color:var(--success);">${icon("wallet")}</div><span>${t("quickReceive", loc)}</span></button>
            <button class="quick-action-btn" id="qa-utilities"><div class="qa-icon-circle" style="background:var(--warning-bg);color:var(--warning);">${icon("zap")}</div><span>${t("quickUtilities", loc)}</span></button>
            <button class="quick-action-btn" id="qa-statement"><div class="qa-icon-circle" style="background:rgba(118,87,255,0.14);color:var(--brand-purple);">${icon("file")}</div><span>${t("quickStatement", loc)}</span></button>
          </div>
        </div>
        <div class="card col-7" style="padding:12px 16px;display:flex;flex-direction:column;justify-content:center;gap:8px;">
          <div class="text-xs font-bold text-muted">${t("favoritePayees", loc)}</div>
          <div class="payee-strip">
            ${(data.favorite_payees || []).length === 0
              ? `<span class="text-sm text-muted">暂无常用收款人</span>`
              : data.favorite_payees.map((p, idx) => `
                <button class="payee-chip" data-fast-payee="${escapeHtml(p.id)}" data-payee-no="${escapeHtml(p.account_no)}" data-payee-name="${escapeHtml(p.name)}" data-payee-bank="${escapeHtml(p.bank_name)}" data-payee-int="${p.is_internal ? "1" : "0"}">
                  <span class="avatar-circle" style="background:${idx % 2 === 0 ? "#2457F5" : "#7657FF"};">${escapeHtml(p.name.slice(0, 1))}</span>
                  <div style="text-align:left;">
                    <div class="font-semibold text-sm">${escapeHtml(p.name)}</div>
                    <div class="mono text-xs text-muted">${escapeHtml(p.account_no_masked)}</div>
                  </div>
                </button>`).join("")}
          </div>
        </div>
      </div>

      <!-- Second Screen: Customizable Widgets -->
      <div class="grid-12">
        ${widgetOrder.filter((w) => !hiddenSet.has(w) && widgetBlocks[w]).map((w) => widgetBlocks[w]()).join("")}
      </div>`;

    // Render 6-Month ECharts Trend
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const textCol = isDark ? "#94A3B8" : "#64748B";
    const trend = data.trend || [];
    initChart(document.getElementById("dash-trend-chart"), {
      tooltip: {
        trigger: "axis",
        formatter: (params) => {
          if (masked) return `${params[0]?.axisValue || ""}<br/>金额已隐藏 (••••••)`;
          return params.map((p) => `${p.marker} ${p.seriesName}: ¥${Number(p.value).toLocaleString("en-US", { minimumFractionDigits: 2 })}`).join("<br/>");
        },
      },
      grid: { top: 14, right: 14, bottom: 24, left: 52 },
      xAxis: { type: "category", data: trend.map((x) => x.month), axisLabel: { color: textCol, fontSize: 11 } },
      yAxis: {
        type: "value",
        axisLabel: { color: textCol, fontSize: 11, formatter: (v) => (masked ? "••" : `¥${(v / 1000).toFixed(0)}k`) },
        splitLine: { lineStyle: { color: isDark ? "#1F325C" : "#E2E8F0", type: "dashed" } },
      },
      series: [
        { name: t("monthIncome", loc), type: "line", smooth: true, data: trend.map((x) => +(x.income_minor / 100).toFixed(2)), itemStyle: { color: "#10B981" }, areaStyle: { color: "rgba(16,185,129,0.12)" } },
        { name: t("monthExpense", loc), type: "line", smooth: true, data: trend.map((x) => +(x.expense_minor / 100).toFixed(2)), itemStyle: { color: "#2457F5" }, areaStyle: { color: "rgba(36,87,245,0.12)" } },
      ],
    });

    // Wire events
    document.getElementById("dash-primary-transfer")?.addEventListener("click", () => navigate("transfer"));
    document.getElementById("qa-transfer")?.addEventListener("click", () => navigate("transfer"));
    document.getElementById("qa-utilities")?.addEventListener("click", () => navigate("utilities"));
    document.getElementById("qa-statement")?.addEventListener("click", () => navigate("accounts"));
    document.getElementById("qa-receive")?.addEventListener("click", () => {
      const defAcc = (data.accounts || []).find((a) => a.account_type === "CHECKING") || data.accounts?.[0];
      openModal(isEn ? "Receive Funds" : "收款账户信息（模拟）", defAcc
        ? `<div class="wise-breakdown">
            <div class="wise-row"><span class="text-muted">户名</span><strong>${escapeHtml(store.user.full_name)}</strong></div>
            <div class="wise-row"><span class="text-muted">开户行</span><span>极光银行 Aurora Bank</span></div>
            <div class="wise-row"><span class="text-muted">模拟账号</span><span class="mono font-bold">${escapeHtml(defAcc.account_no)}</span></div>
            <div class="wise-row"><span class="text-muted">币种</span><span>${escapeHtml(defAcc.currency)}</span></div>
          </div>`
        : `<div class="empty-state">暂无收款账户</div>`);
    });

    // 1-tap Favorite Payee -> directly opens prefilled Transfer form!
    container.querySelectorAll("[data-fast-payee]").forEach((btn) => {
      btn.addEventListener("click", () => {
        navigate("transfer", {
          transferPrefill: {
            to_account_no: btn.dataset.payeeNo,
            to_name: btn.dataset.payeeName,
            to_bank_name: btn.dataset.payeeBank,
            transfer_type: btn.dataset.payeeInt === "1" ? "INTERNAL" : "INTERBANK",
          },
        });
      });
    });

    // Card prev/next & touch swipe
    const stepCard = (dir) => {
      if (!cards.length) return;
      activeCardIdx = (activeCardIdx + dir + cards.length) % cards.length;
      draw();
    };
    document.getElementById("dash-card-prev")?.addEventListener("click", () => stepCard(-1));
    document.getElementById("dash-card-next")?.addEventListener("click", () => stepCard(1));
    const swipeZone = document.getElementById("dash-card-swipe-zone");
    if (swipeZone) {
      let sx = 0;
      swipeZone.addEventListener("touchstart", (e) => { sx = e.touches[0].clientX; }, { passive: true });
      swipeZone.addEventListener("touchend", (e) => {
        const dx = e.changedTouches[0].clientX - sx;
        if (Math.abs(dx) > 40) stepCard(dx < 0 ? 1 : -1);
      }, { passive: true });
      swipeZone.querySelector("[data-card-flip]")?.addEventListener("click", (e) => e.currentTarget.classList.toggle("flipped"));
    }

    document.getElementById("dash-manage-cards")?.addEventListener("click", () => navigate("cards"));
    document.getElementById("dash-view-all-tx")?.addEventListener("click", () => navigate("accounts"));
    document.getElementById("dash-go-accounts")?.addEventListener("click", () => navigate("accounts"));
    document.getElementById("dash-go-analytics")?.addEventListener("click", () => navigate("analytics"));
    container.querySelectorAll("[data-todo-nav]").forEach((b) => b.addEventListener("click", () => navigate(b.dataset.todoNav)));
    container.querySelectorAll("[data-acc-card]").forEach((b) => b.addEventListener("click", () => navigate("accounts")));
    container.querySelectorAll("[data-open-biz]").forEach((tr) => {
      tr.addEventListener("click", () => {
        if (["TRANSFER", "FX_EXCHANGE"].includes(tr.dataset.jtype)) {
          showReceiptModal(tr.dataset.openBiz, loc, masked);
        } else {
          navigate("accounts");
        }
      });
    });

    // Customize Dashboard Widgets Modal
    document.getElementById("dash-customize-btn")?.addEventListener("click", () => {
      const labels = { recent_txns: "最近交易流水", budgets_goals: "储蓄目标与待办", todos_alloc: "多币种账户与资产配置" };
      const html = `
        <form id="widget-pref-form">
          <p class="text-sm text-muted">勾选需要展示的首页模块并保存个人偏好：</p>
          ${defaultWidgets.map((w) => `
            <label style="display:flex;align-items:center;gap:10px;padding:10px;border:1px solid var(--border);border-radius:10px;margin-bottom:8px;">
              <input type="checkbox" name="show_${w}" ${!hiddenSet.has(w) ? "checked" : ""} />
              <span class="font-semibold">${labels[w]}</span>
            </label>
          `).join("")}
          <button type="submit" class="btn btn-primary" style="width:100%;">保存首页布局偏好</button>
        </form>`;
      const modal = openModal("自定义个人首页模块", html);
      modal.body.querySelector("#widget-pref-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        const hidden = defaultWidgets.filter((w) => !fd.get(`show_${w}`));
        const prefs = { order: defaultWidgets, hidden };
        const res = await api("/api/v1/auth/me", { method: "PATCH", body: { dashboard_prefs: prefs } });
        store.user = res.user;
        hiddenSet.clear();
        hidden.forEach((h) => hiddenSet.add(h));
        closeModal();
        showToast("首页偏好已保存", "success");
        draw();
      });
    });
  };

  draw();
}
