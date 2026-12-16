import { api } from "../api.js";
import { closeModal, initChart, openModal, showToast, statusPill } from "../components.js";
import { escapeHtml, fmtMoney } from "../i18n.js";

export async function renderFinanceView(container, ctx) {
  const { store } = ctx;
  const masked = store.amountMasked;

  let tab = "wealth"; // wealth | credit | deposits | loans
  let selectedAssetId = "";

  const loadAndDraw = async () => {
    const [accRes, creditData, depData, loanData, wealthData] = await Promise.all([
      api("/api/v1/accounts"),
      api("/api/v1/credit/overview"),
      api("/api/v1/deposits"),
      api("/api/v1/loans"),
      api("/api/v1/wealth/overview"),
    ]);
    const cnyAccs = (accRes.items || []).filter((a) => a.status === "ACTIVE" && a.currency === "CNY" && a.account_type !== "CREDIT_CARD");
    const assets = wealthData.assets || [];
    if (!selectedAssetId && assets.length) selectedAssetId = assets[0].id;

    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <h1 class="card-title" style="font-size:20px;">信用卡、存贷款与模拟财富中心</h1>
          <p class="card-subtitle">复式记账同步驱动现金、持仓、信贷余额与还款计划（全部为模拟数据）</p>
        </div>
        <div class="tabs">
          <button class="tab-btn ${tab === "wealth" ? "active" : ""}" data-fin-tab="wealth">模拟财富与行情</button>
          <button class="tab-btn ${tab === "credit" ? "active" : ""}" data-fin-tab="credit">信用卡与分期</button>
          <button class="tab-btn ${tab === "deposits" ? "active" : ""}" data-fin-tab="deposits">定存与大额存单</button>
          <button class="tab-btn ${tab === "loans" ? "active" : ""}" data-fin-tab="loans">消费/房/车贷</button>
        </div>
      </div>

      ${tab === "wealth" ? renderWealth(wealthData, cnyAccs) : ""}
      ${tab === "credit" ? renderCredit(creditData, cnyAccs) : ""}
      ${tab === "deposits" ? renderDeposits(depData, cnyAccs) : ""}
      ${tab === "loans" ? renderLoans(loanData, cnyAccs) : ""}
    `;

    container.querySelectorAll("[data-fin-tab]").forEach((b) => b.addEventListener("click", () => { tab = b.dataset.finTab; loadAndDraw(); }));

    // ---- WEALTH WIRING ----
    if (tab === "wealth") {
      const curAsset = assets.find((a) => a.id === selectedAssetId) || assets[0];
      if (curAsset && curAsset.history) {
        const isDark = document.documentElement.getAttribute("data-theme") === "dark";
        initChart(document.getElementById("wealth-price-chart"), {
          tooltip: { trigger: "axis" },
          grid: { top: 18, right: 16, bottom: 26, left: 54 },
          xAxis: { type: "category", data: curAsset.history.map((h) => h.date), axisLabel: { color: isDark ? "#94A3B8" : "#64748B", fontSize: 10 } },
          yAxis: { type: "value", scale: true, axisLabel: { color: isDark ? "#94A3B8" : "#64748B", fontSize: 10, formatter: (v) => `¥${(v / 100).toFixed(2)}` } },
          series: [{ name: curAsset.name, type: "line", smooth: true, showSymbol: false, data: curAsset.history.map((h) => h.price_minor), itemStyle: { color: "#2457F5" }, areaStyle: { color: "rgba(36,87,245,0.14)" } }],
        });
      }
      container.querySelectorAll("[data-pick-asset]").forEach((el) => el.addEventListener("click", () => { selectedAssetId = el.dataset.pickAsset; loadAndDraw(); }));
      container.querySelectorAll("[data-watch-asset]").forEach((b) => {
        b.addEventListener("click", async (e) => {
          e.stopPropagation();
          await api(`/api/v1/wealth/watchlist/${b.dataset.watchAsset}`, { method: "POST" });
          loadAndDraw();
        });
      });
      document.getElementById("wealth-trade-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const r = await api("/api/v1/wealth/orders", { method: "POST", body: Object.fromEntries(fd.entries()) });
          showToast(`模拟${r.side === "BUY" ? "买入" : "卖出"}成交 (${r.biz_no})，资金与持仓已同步记账`, "success");
          loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
    }

    // ---- CREDIT WIRING ----
    if (tab === "credit") {
      document.getElementById("cc-repay-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          await api("/api/v1/credit/repay", {
            method: "POST",
            body: {
              credit_account_id: fd.get("credit_account_id"),
              from_account_id: fd.get("from_account_id"),
              amount_minor: Math.round(Number(fd.get("amount")) * 100),
            },
          });
          showToast("信用卡还款成功（已自动排除在重复消费统计之外）", "success");
          loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
      document.getElementById("cc-inst-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const r = await api("/api/v1/credit/installments", {
            method: "POST",
            body: {
              credit_account_id: fd.get("credit_account_id"),
              principal_minor: Math.round(Number(fd.get("principal")) * 100),
              periods: Number(fd.get("periods")),
              fee_rate_bps: 60,
            },
          });
          showToast(`分期已办理：每期本金 ${fmtMoney(r.installment.monthly_principal_minor)} + 费用 ${fmtMoney(r.installment.monthly_fee_minor)}`, "success");
          loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
      container.querySelectorAll("[data-redeem-pts]").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            await api("/api/v1/credit/points/redeem", { method: "POST", body: { points: Number(b.dataset.redeemPts), reward_name: b.dataset.reward } });
            showToast(`积分兑换成功：${b.dataset.reward}`, "success");
            loadAndDraw();
          } catch (err) { showToast(err.message, "error"); }
        });
      });
    }

    // ---- DEPOSITS WIRING ----
    if (tab === "deposits") {
      document.getElementById("dep-open-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const r = await api("/api/v1/deposits/open", {
            method: "POST",
            body: {
              funding_account_id: fd.get("funding_account_id"),
              deposit_type: fd.get("deposit_type"),
              principal_minor: Math.round(Number(fd.get("principal")) * 100),
              term_months: Number(fd.get("term_months")),
              auto_renew: Boolean(fd.get("auto_renew")),
            },
          });
          showToast(`定存已开立 (${r.biz_no})，到期日 ${r.maturity_date}`, "success");
          loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
      container.querySelectorAll("[data-early-wd]").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            const r = await api(`/api/v1/deposits/${b.dataset.earlyWd}/early-withdraw`, { method: "POST" });
            showToast(`提前支取成功：本金 ${fmtMoney(r.principal_minor)} + 活期利息 ${fmtMoney(r.interest_minor)} 已返还`, "success");
            loadAndDraw();
          } catch (err) { showToast(err.message, "error"); }
        });
      });
      container.querySelectorAll("[data-toggle-renew]").forEach((b) => {
        b.addEventListener("click", async () => {
          await api(`/api/v1/deposits/${b.dataset.toggleRenew}/auto-renew?auto_renew=${b.dataset.next}`, { method: "PATCH" });
          loadAndDraw();
        });
      });
    }

    // ---- LOANS WIRING ----
    if (tab === "loans") {
      document.getElementById("loan-apply-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const r = await api("/api/v1/loans/apply", {
            method: "POST",
            body: {
              disbursement_account_id: fd.get("disbursement_account_id"),
              loan_type: fd.get("loan_type"),
              principal_minor: Math.round(Number(fd.get("principal")) * 100),
              term_months: Number(fd.get("term_months")),
              apr_bps: Math.round(Number(fd.get("apr")) * 100),
              repayment_method: fd.get("repayment_method"),
              auto_disburse_for_sandbox: Boolean(fd.get("auto_disburse")),
            },
          });
          showToast(r.status === "DISBURSED" ? `模拟贷款已放款 (${r.biz_no})` : `贷款申请已进入运营审批队列 (${r.biz_no})`, "success");
          loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
      container.querySelectorAll("[data-repay-loan]").forEach((b) => {
        b.addEventListener("click", async () => {
          try {
            const r = await api(`/api/v1/loans/${b.dataset.repayLoan}/repay`, {
              method: "POST",
              body: { from_account_id: cnyAccs[0]?.id, prepay_full: b.dataset.prepay === "1" },
            });
            showToast(`还款成功！剩余本金 ${fmtMoney(r.remaining_principal_minor)}`, "success");
            loadAndDraw();
          } catch (err) { showToast(err.message, "error"); }
        });
      });
    }
  };

  const renderWealth = (w, cnyAccs) => {
    const s = w.summary;
    const cur = (w.assets || []).find((a) => a.id === selectedAssetId) || w.assets?.[0];
    return `
      <div class="grid-12" style="margin-bottom:16px;">
        <div class="card col-3"><div class="text-xs text-muted">持仓总市值</div><div class="num font-bold" style="font-size:22px;">${fmtMoney(s.market_value_minor, "CNY", masked)}</div></div>
        <div class="card col-3"><div class="text-xs text-muted">持仓成本</div><div class="num font-bold" style="font-size:22px;">${fmtMoney(s.cost_basis_minor, "CNY", masked)}</div></div>
        <div class="card col-3"><div class="text-xs text-muted">未实现收益</div><div class="num font-bold" style="font-size:22px;color:${s.unrealized_pnl_minor >= 0 ? "var(--success)" : "var(--error)"};">${s.unrealized_pnl_minor >= 0 ? "+" : ""}${fmtMoney(s.unrealized_pnl_minor, "CNY", masked)}</div></div>
        <div class="card col-3"><div class="text-xs text-muted">已实现收益</div><div class="num font-bold" style="font-size:22px;color:${s.realized_pnl_minor >= 0 ? "var(--success)" : "var(--error)"};">${s.realized_pnl_minor >= 0 ? "+" : ""}${fmtMoney(s.realized_pnl_minor, "CNY", masked)}</div></div>
      </div>

      <div class="grid-12">
        <div class="card col-7">
          <div class="card-header">
            <div>
              <h2 class="card-title">${cur ? `${escapeHtml(cur.name)} (${escapeHtml(cur.symbol)})` : "模拟市场行情"}</h2>
              <p class="card-subtitle">${cur ? `${escapeHtml(cur.risk_level)} · ${escapeHtml(cur.risk_notice)}` : ""}</p>
            </div>
            ${cur ? `<div class="num font-bold" style="font-size:22px;color:var(--brand-blue);">${fmtMoney(cur.price_minor)} <span class="text-sm" style="color:${cur.change_pct >= 0 ? "var(--success)" : "var(--error)"};">${cur.change_pct >= 0 ? "+" : ""}${cur.change_pct}%</span></div>` : ""}
          </div>
          <div id="wealth-price-chart" class="chart-box-sm"></div>

          <div class="table-wrap" style="margin-top:14px;">
            <table class="data-table">
              <thead><tr><th>自选</th><th>标的</th><th>类别</th><th class="num">模拟最新价</th><th class="num">涨跌幅</th><th>风险</th></tr></thead>
              <tbody>
                ${(w.assets || []).map((a) => `
                  <tr style="cursor:pointer;${a.id === selectedAssetId ? "background:var(--info-bg);" : ""}" data-pick-asset="${a.id}">
                    <td><button class="btn btn-ghost btn-sm" data-watch-asset="${a.id}">${a.watched ? "★" : "☆"}</button></td>
                    <td><div class="font-semibold">${escapeHtml(a.name)}</div><div class="mono text-xs text-muted">${escapeHtml(a.symbol)}</div></td>
                    <td><span class="status-pill status-neutral">${escapeHtml(a.asset_class)}</span></td>
                    <td class="num font-bold">${fmtMoney(a.price_minor)}</td>
                    <td class="num" style="color:${a.change_pct >= 0 ? "var(--success)" : "var(--error)"};">${a.change_pct >= 0 ? "+" : ""}${a.change_pct}%</td>
                    <td><span class="status-pill status-warning">${a.risk_level}</span></td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>
        </div>

        <div class="col-5" style="display:flex;flex-direction:column;gap:16px;">
          <div class="card">
            <div class="card-header"><h2 class="card-title">模拟申购 / 买卖下单</h2></div>
            <form id="wealth-trade-form">
              <input type="hidden" name="asset_id" value="${cur?.id || ""}" />
              <div class="form-group"><label class="form-label">交易标的</label><input class="input" value="${cur ? `${cur.name} (${fmtMoney(cur.price_minor)}/份)` : ""}" disabled /></div>
              <div class="form-group"><label class="form-label">结算资金户</label>
                <select class="select" name="account_id">${cnyAccs.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)} (${fmtMoney(a.available_balance_minor, "CNY", masked)})</option>`).join("")}</select>
              </div>
              <div class="form-row">
                <div class="form-group"><label class="form-label">方向</label><select class="select" name="side"><option value="BUY">申购 / 买入 BUY</option><option value="SELL">赎回 / 卖出 SELL</option></select></div>
                <div class="form-group"><label class="form-label">份额 (支持小数)</label><input class="input num" name="quantity_units" value="10" required /></div>
              </div>
              <button type="submit" class="btn btn-primary" style="width:100%;">确认下单（资金与持仓同步更新）</button>
            </form>
          </div>

          <div class="card">
            <div class="card-header"><h2 class="card-title">当前持仓明细</h2></div>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>标的</th><th class="num">份额</th><th class="num">市值</th><th class="num">浮动盈亏</th></tr></thead>
                <tbody>
                  ${(w.holdings || []).map((h) => `
                    <tr>
                      <td><div class="font-semibold">${escapeHtml(h.name)}</div><div class="mono text-xs text-muted">成本 ${fmtMoney(h.avg_cost_minor)}</div></td>
                      <td class="num mono">${h.quantity}</td>
                      <td class="num font-bold">${fmtMoney(h.market_value_minor, "CNY", masked)}</td>
                      <td class="num" style="color:${h.unrealized_pnl_minor >= 0 ? "var(--success)" : "var(--error)"};">${h.unrealized_pnl_minor >= 0 ? "+" : ""}${fmtMoney(h.unrealized_pnl_minor, "CNY", masked)}</td>
                    </tr>`).join("") || `<tr><td colspan="4" class="text-muted" style="text-align:center;">暂无持仓</td></tr>`}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>`;
  };

  const renderCredit = (c, cnyAccs) => {
    const cc = c.credit_accounts?.[0];
    return `
      <div class="grid-12">
        <div class="card col-7">
          <div class="card-header">
            <div><h2 class="card-title">${cc ? escapeHtml(cc.alias) : "信用卡账单中心"}</h2><p class="card-subtitle">信用额度、已用/可用额度、账单还款与分期管理</p></div>
            <span class="status-pill status-info">可用积分 ${c.points_balance.toLocaleString()}</span>
          </div>
          ${cc ? `
          <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:16px;">
            <div class="wise-breakdown"><span class="text-xs text-muted">授信总额度</span><strong class="num">${fmtMoney(cc.credit_limit_minor, "CNY", masked)}</strong></div>
            <div class="wise-breakdown"><span class="text-xs text-muted">已用欠款</span><strong class="num" style="color:var(--warning);">${fmtMoney(cc.used_minor, "CNY", masked)}</strong></div>
            <div class="wise-breakdown"><span class="text-xs text-muted">可用额度</span><strong class="num" style="color:var(--success);">${fmtMoney(cc.available_minor, "CNY", masked)}</strong></div>
          </div>` : `<div class="empty-state">您尚未开通模拟信用卡</div>`}

          <h3 class="text-sm font-bold" style="margin:12px 0 8px;">历史与当期账单</h3>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>账单月</th><th>还款日</th><th class="num">应还总额</th><th class="num">最低还款</th><th class="num">已还</th><th>状态</th></tr></thead>
              <tbody>
                ${(c.statements || []).map((s) => `
                  <tr>
                    <td class="font-semibold">${s.statement_month}</td><td>${s.due_date}</td>
                    <td class="num font-bold">${fmtMoney(s.total_due_minor, "CNY", masked)}</td>
                    <td class="num">${fmtMoney(s.min_due_minor, "CNY", masked)}</td>
                    <td class="num" style="color:var(--success);">${fmtMoney(s.paid_minor, "CNY", masked)}</td>
                    <td>${statusPill(s.status, store.locale)}</td>
                  </tr>`).join("") || `<tr><td colspan="6" class="text-muted">暂无账单</td></tr>`}
              </tbody>
            </table>
          </div>

          <h3 class="text-sm font-bold" style="margin:16px 0 8px;">积分兑换与优惠活动</h3>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:10px;">
            ${(c.promos || []).map((pm) => `
              <div style="padding:12px;border:1px solid var(--border);border-radius:12px;display:flex;flex-direction:column;justify-content:space-between;gap:8px;">
                <div class="text-sm font-semibold">${escapeHtml(pm.title)}</div>
                <button class="btn btn-outline btn-sm" data-redeem-pts="${pm.points_cost}" data-reward="${escapeHtml(pm.title)}">${pm.points_cost} 积分兑换</button>
              </div>`).join("")}
          </div>
        </div>

        <div class="col-5" style="display:flex;flex-direction:column;gap:16px;">
          ${cc ? `
          <div class="card">
            <div class="card-header"><h2 class="card-title">信用卡还款（全额 / 部分）</h2></div>
            <form id="cc-repay-form">
              <input type="hidden" name="credit_account_id" value="${cc.id}" />
              <div class="form-group"><label class="form-label">付款借记户</label><select class="select" name="from_account_id">${cnyAccs.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)}</option>`).join("")}</select></div>
              <div class="form-group"><label class="form-label">还款金额 (CNY)</label><input class="input num" name="amount" type="number" step="0.01" value="${(Math.max(10000, cc.used_minor) / 100).toFixed(2)}" required /></div>
              <button type="submit" class="btn btn-primary" style="width:100%;">立即还款</button>
            </form>
          </div>
          <div class="card">
            <div class="card-header"><h2 class="card-title">账单 / 消费分期办理</h2></div>
            <form id="cc-inst-form">
              <input type="hidden" name="credit_account_id" value="${cc.id}" />
              <div class="form-row">
                <div class="form-group"><label class="form-label">分期金额 (CNY)</label><input class="input num" name="principal" type="number" step="0.01" value="6000" required /></div>
                <div class="form-group"><label class="form-label">分期期数</label><select class="select" name="periods"><option value="3">3 期 (0.6%/期)</option><option value="6" selected>6 期 (0.6%/期)</option><option value="12">12 期 (0.6%/期)</option></select></div>
              </div>
              <button type="submit" class="btn btn-secondary" style="width:100%;">试算并办理分期</button>
            </form>
            ${(c.installments || []).length ? `<div style="margin-top:10px;font-size:12px;">已办分期 ${c.installments.length} 笔，最新每期本金 ${fmtMoney(c.installments[0].monthly_principal_minor)} + 费 ${fmtMoney(c.installments[0].monthly_fee_minor)}</div>` : ""}
          </div>` : ""}
        </div>
      </div>`;
  };

  const renderDeposits = (d, cnyAccs) => `
    <div class="grid-12">
      <div class="card col-5">
        <div class="card-header"><h2 class="card-title">开立定期存款 / 大额存单</h2></div>
        <div class="wise-breakdown" style="margin-bottom:14px;font-size:12px;">
          <div><strong>计息基准：</strong>${escapeHtml(d.rules.day_count_basis)}</div>
          <div><strong>舍入方式：</strong>${escapeHtml(d.rules.rounding)}</div>
          <div><strong>提前支取：</strong>${escapeHtml(d.rules.early_withdrawal)}</div>
        </div>
        <form id="dep-open-form">
          <div class="form-group"><label class="form-label">资金来源账户</label><select class="select" name="funding_account_id">${cnyAccs.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)} (${fmtMoney(a.available_balance_minor, "CNY", masked)})</option>`).join("")}</select></div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">产品类型</label><select class="select" name="deposit_type"><option value="FIXED">定期存款 (100元起)</option><option value="CD">大额存单 (20万元起)</option></select></div>
            <div class="form-group"><label class="form-label">期限</label><select class="select" name="term_months"><option value="3">3 个月 (1.65%)</option><option value="6">6 个月 (1.85%)</option><option value="12" selected>12 个月 (2.15%)</option><option value="36">36 个月 (2.85%)</option></select></div>
          </div>
          <div class="form-group"><label class="form-label">存入本金 (CNY)</label><input class="input num" name="principal" type="number" step="0.01" value="10000" required /></div>
          <label style="display:flex;align-items:center;gap:8px;margin-bottom:12px;"><input type="checkbox" name="auto_renew" checked /> 到期自动续存</label>
          <button type="submit" class="btn btn-primary" style="width:100%;">确认转存</button>
        </form>
      </div>
      <div class="card col-7">
        <div class="card-header"><h2 class="card-title">我的定存与存单合约</h2></div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>编号/类型</th><th class="num">本金</th><th class="num">年化</th><th>到期日</th><th>续存</th><th>状态</th><th>操作</th></tr></thead>
            <tbody>
              ${(d.items || []).map((x) => `
                <tr>
                  <td><div class="font-semibold">${x.deposit_type} · ${x.term_months}个月</div><div class="mono text-xs text-muted">${escapeHtml(x.biz_no)}</div></td>
                  <td class="num font-bold">${fmtMoney(x.principal_minor, x.currency, masked)}</td>
                  <td class="num mono">${(x.apr_bps / 100).toFixed(2)}%</td>
                  <td class="text-xs">${x.maturity_date}</td>
                  <td><button class="btn btn-ghost btn-sm" data-toggle-renew="${x.id}" data-next="${!x.auto_renew}">${x.auto_renew ? "自动续存" : "到期转出"}</button></td>
                  <td>${statusPill(x.status, store.locale)}</td>
                  <td>${x.status === "ACTIVE" ? `<button class="btn btn-outline btn-sm" data-early-wd="${x.id}">提前支取</button>` : `已结息 ${fmtMoney(x.interest_paid_minor)}`}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>`;

  const renderLoans = (l, cnyAccs) => `
    <div class="grid-12">
      <div class="card col-5">
        <div class="card-header">
          <div><h2 class="card-title">模拟贷款申请（支持 0% 利率）</h2><p class="card-subtitle">模拟预授信额度 ${fmtMoney(l.simulated_credit_limit_minor, "CNY", masked)}</p></div>
        </div>
        <form id="loan-apply-form">
          <div class="form-group"><label class="form-label">放款收款账户</label><select class="select" name="disbursement_account_id">${cnyAccs.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)}</option>`).join("")}</select></div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">贷款品种</label><select class="select" name="loan_type"><option value="CONSUMER">个人消费贷</option><option value="MORTGAGE">住房按揭贷</option><option value="AUTO">新能源汽车贷</option></select></div>
            <div class="form-group"><label class="form-label">还款方式</label><select class="select" name="repayment_method"><option value="EQUAL_INSTALLMENT">等额本息</option><option value="EQUAL_PRINCIPAL">等额本金</option></select></div>
          </div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">借款本金 (CNY)</label><input class="input num" name="principal" type="number" step="0.01" value="1000" required /></div>
            <div class="form-group"><label class="form-label">期数 (月)</label><input class="input num" name="term_months" type="number" value="3" min="1" max="360" required /></div>
          </div>
          <div class="form-group"><label class="form-label">年化利率 (%)（可填 0 体验零利率末期尾差）</label><input class="input num" name="apr" type="number" step="0.01" value="0" min="0" max="24" required /></div>
          <label style="display:flex;align-items:center;gap:8px;margin-bottom:12px;"><input type="checkbox" name="auto_disburse" /> 沙盒极速放款（不勾选则进入运营后台审批队列）</label>
          <button type="submit" class="btn btn-primary" style="width:100%;">提交贷款申请</button>
        </form>
      </div>
      <div class="card col-7">
        <div class="card-header"><h2 class="card-title">我的贷款与还款计划</h2></div>
        ${(l.items || []).map((ln) => `
          <div class="card" style="padding:14px;margin-bottom:12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
              <div>
                <strong>${escapeHtml(ln.loan_type)} · ${escapeHtml(ln.biz_no)}</strong>
                <div class="text-xs text-muted">年化 ${(ln.apr_bps / 100).toFixed(2)}% · ${ln.term_months} 期 · ${ln.repayment_method}</div>
              </div>
              <div style="display:flex;gap:8px;align-items:center;">
                ${statusPill(ln.status, store.locale)}
                ${ln.status === "DISBURSED" ? `<button class="btn btn-primary btn-sm" data-repay-loan="${ln.id}" data-prepay="0">还本期</button><button class="btn btn-outline btn-sm" data-repay-loan="${ln.id}" data-prepay="1">提前结清</button>` : ""}
              </div>
            </div>
            <div class="text-sm" style="margin-bottom:8px;">本金 <strong class="num">${fmtMoney(ln.principal_minor, ln.currency, masked)}</strong> · 剩余本金 <strong class="num" style="color:var(--warning);">${fmtMoney(ln.remaining_principal_minor, ln.currency, masked)}</strong> · 总利息 <strong class="num">${fmtMoney(ln.total_interest_minor, ln.currency, masked)}</strong></div>
            <div class="table-wrap" style="max-height:170px;overflow-y:auto;">
              <table class="data-table">
                <thead><tr><th>期次</th><th>到期日</th><th class="num">本金</th><th class="num">利息</th><th class="num">应还</th><th class="num">剩余本金</th><th>状态</th></tr></thead>
                <tbody>
                  ${(ln.schedule || []).slice(0, 12).map((s) => `
                    <tr><td>第${s.period_no}期</td><td>${s.due_date}</td><td class="num">${fmtMoney(s.principal_minor, ln.currency, masked)}</td><td class="num">${fmtMoney(s.interest_minor, ln.currency, masked)}</td><td class="num font-semibold">${fmtMoney(s.total_minor, ln.currency, masked)}</td><td class="num">${fmtMoney(s.remaining_after_minor, ln.currency, masked)}</td><td>${statusPill(s.status, store.locale)}</td></tr>
                  `).join("")}
                </tbody>
              </table>
            </div>
          </div>`).join("") || `<div class="empty-state">暂无贷款记录</div>`}
      </div>
    </div>`;

  await loadAndDraw();
}
