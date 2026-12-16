import { api, downloadWithAuth } from "../api.js";
import { initChart, openModal, showToast, statusPill } from "../components.js";
import { escapeHtml, fmtMoney } from "../i18n.js";

export async function renderAnalyticsView(container, ctx) {
  const { store } = ctx;
  const masked = store.amountMasked;
  let months = 12;
  let showDataTables = false;

  const loadAndDraw = async () => {
    const data = await api(`/api/v1/analytics/overview?months=${months}`);
    const s = data.summary;
    const ch = data.charts;

    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <h1 class="card-title" style="font-size:20px;">九维智能财务分析与现金流预测</h1>
          <p class="card-subtitle">严格统计口径：已自动排除本人账户互转与信用卡还款，退款抵减原消费 · 图表/明细/导出完全一致</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
          <div class="tabs">
            ${[3, 6, 12, 24].map((m) => `<button class="tab-btn ${months === m ? "active" : ""}" data-an-m="${m}">近${m}个月</button>`).join("")}
          </div>
          <button class="btn btn-secondary btn-sm" id="btn-toggle-tables">${showDataTables ? "隐藏无障碍数据表" : "展开无障碍数据表"}</button>
          <button class="btn btn-primary btn-sm" id="btn-an-export">导出同口径 CSV</button>
        </div>
      </div>

      <!-- KPI Strip -->
      <div class="grid-12" style="margin-bottom:18px;">
        <div class="card col-3"><div class="text-xs text-muted">区间有效收入</div><div class="num font-bold" style="font-size:22px;color:var(--success);">+${fmtMoney(s.total_income_minor, "CNY", masked)}</div></div>
        <div class="card col-3"><div class="text-xs text-muted">区间有效消费（已去重）</div><div class="num font-bold" style="font-size:22px;color:var(--error);">-${fmtMoney(s.total_expense_minor, "CNY", masked)}</div></div>
        <div class="card col-3"><div class="text-xs text-muted">区间净结余</div><div class="num font-bold" style="font-size:22px;color:var(--brand-blue);">${fmtMoney(s.net_savings_minor, "CNY", masked)}</div></div>
        <div class="card col-3"><div class="text-xs text-muted">储蓄率 / 本月消费</div><div class="num font-bold" style="font-size:22px;">${masked ? "••%" : `${s.savings_rate_pct}%`}</div><div class="text-xs text-muted">本月 ${fmtMoney(s.current_month_expense_minor, "CNY", masked)}</div></div>
      </div>

      <!-- 9 Interactive ECharts Grid -->
      <div class="grid-12" style="margin-bottom:18px;">
        <!-- 1. Income/Expense Line -->
        <div class="card col-8">
          <div class="card-header"><h2 class="card-title">1. 月度收支折线趋势</h2><span class="text-xs text-muted">点击柱/点可下钻明细</span></div>
          <div id="ch-1-line" class="chart-box"></div>
        </div>
        <!-- 2. Category Donut -->
        <div class="card col-4">
          <div class="card-header"><h2 class="card-title">2. 消费分类环形图</h2><span class="text-xs text-muted">点击扇区下钻</span></div>
          <div id="ch-2-donut" class="chart-box"></div>
        </div>
        <!-- 3. Monthly Spend Bar -->
        <div class="card col-6">
          <div class="card-header"><h2 class="card-title">3. 月度消费柱状对比</h2></div>
          <div id="ch-3-bar" class="chart-box"></div>
        </div>
        <!-- 4. Annual Asset Area -->
        <div class="card col-6">
          <div class="card-header"><h2 class="card-title">4. 年度总资产面积图</h2></div>
          <div id="ch-4-area" class="chart-box"></div>
        </div>
        <!-- 5. Allocation Treemap -->
        <div class="card col-6">
          <div class="card-header"><h2 class="card-title">5. 资产配置矩形树图</h2></div>
          <div id="ch-5-treemap" class="chart-box"></div>
        </div>
        <!-- 6. Spending Heatmap -->
        <div class="card col-6">
          <div class="card-header"><h2 class="card-title">6. 近 90 日消费热力图</h2></div>
          <div id="ch-6-heatmap" class="chart-box"></div>
        </div>
        <!-- 7. Cashflow Sankey -->
        <div class="card col-8">
          <div class="card-header"><h2 class="card-title">7. 资金流向桑基图（收入 → 资金池 → 支出与结余）</h2></div>
          <div id="ch-7-sankey" class="chart-box-lg"></div>
        </div>
        <!-- 8. Budget Progress -->
        <div class="card col-4">
          <div class="card-header">
            <h2 class="card-title">8. 本月预算进度与超支预警</h2>
            <button class="btn btn-outline btn-sm" id="btn-add-budget">+ 设预算</button>
          </div>
          <div id="ch-8-budgets" style="display:flex;flex-direction:column;gap:12px;">
            ${(ch.budget_progress || []).map((b) => `
              <div>
                <div style="display:flex;justify-content:space-between;font-size:13px;margin-bottom:4px;">
                  <span class="font-semibold">${escapeHtml(b.category_name_zh)} ${b.overspent ? '<span class="status-pill status-error">超支</span>' : b.alert ? '<span class="status-pill status-warning">预警</span>' : ""}</span>
                  <span class="num">${fmtMoney(b.spent_minor, "CNY", masked)} / ${fmtMoney(b.limit_minor, "CNY", masked)}</span>
                </div>
                <div class="progress-track"><div class="progress-fill ${b.overspent ? "danger" : b.alert ? "warn" : ""}" style="width:${Math.min(100, b.pct)}%;"></div></div>
              </div>`).join("") || `<div class="text-sm text-muted">尚未设置分类预算</div>`}
          </div>
        </div>
        <!-- 9. Net Worth Curve -->
        <div class="card col-7">
          <div class="card-header"><h2 class="card-title">9. 净资产演变曲线（总资产 − 总负债）</h2></div>
          <div id="ch-9-networth" class="chart-box"></div>
        </div>

        <!-- Forecast & Subscriptions -->
        <div class="col-5" style="display:flex;flex-direction:column;gap:16px;">
          <div class="card">
            <div class="card-header"><h2 class="card-title">未来 3 个月现金流预测</h2></div>
            ${data.forecast.available ? `
              <p class="text-xs text-muted" style="margin:0 0 10px;">预测依据：${escapeHtml(data.forecast.basis)}</p>
              <table class="data-table">
                <thead><tr><th>月份</th><th class="num">预计收入</th><th class="num">预计支出</th><th class="num">预计结余</th></tr></thead>
                <tbody>
                  ${data.forecast.points.map((p) => `<tr><td>${p.month}</td><td class="num" style="color:var(--success);">${fmtMoney(p.projected_income_minor, "CNY", masked)}</td><td class="num">${fmtMoney(p.projected_expense_minor, "CNY", masked)}</td><td class="num font-bold">${fmtMoney(p.projected_net_minor, "CNY", masked)}</td></tr>`).join("")}
                </tbody>
              </table>
            ` : `<div class="status-pill status-warning">${escapeHtml(data.forecast.reason)}</div>`}
          </div>

          <div class="card">
            <div class="card-header"><h2 class="card-title">识别到的周期支出与订阅</h2></div>
            ${(data.subscriptions || []).slice(0, 5).map((sub) => `
              <div style="display:flex;justify-content:space-between;padding:7px 0;border-bottom:1px solid var(--border);font-size:13px;">
                <span><strong>${escapeHtml(sub.merchant)}</strong> <span class="text-xs text-muted">(${sub.months_count}个月连续)</span></span>
                <span class="num font-semibold">${fmtMoney(sub.typical_amount_minor, "CNY", masked)}/月</span>
              </div>`).join("") || `<div class="text-sm text-muted">暂未检测到连续周期订阅</div>`}
          </div>
        </div>
      </div>

      ${showDataTables ? `
      <div class="card" style="margin-bottom:18px;">
        <div class="card-header"><h2 class="card-title">无障碍图表数据表（供键盘与读屏访问）</h2></div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>月份</th><th class="num">有效收入</th><th class="num">有效支出</th><th class="num">净结余</th></tr></thead>
            <tbody>
              ${(ch.monthly_series || []).map((m) => `<tr><td>${m.month}</td><td class="num">${fmtMoney(m.income_minor, "CNY", masked)}</td><td class="num">${fmtMoney(m.expense_minor, "CNY", masked)}</td><td class="num font-bold">${fmtMoney(m.net_minor, "CNY", masked)}</td></tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>` : ""}

      <!-- Recent Recategorizable Entries -->
      <div class="card">
        <div class="card-header"><h2 class="card-title">明细分类手动纠正与标签</h2></div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>日期</th><th>对手方 / 备注</th><th>当前分类</th><th class="num">折算 CNY</th><th>纠正分类</th></tr></thead>
            <tbody>
              ${(data.drilldown_sample || []).slice(0, 10).map((r) => `
                <tr>
                  <td class="text-xs text-muted">${r.date}</td>
                  <td><strong>${escapeHtml(r.counterparty_name || r.memo)}</strong> <span class="mono text-xs text-muted">${escapeHtml(r.biz_no)}</span></td>
                  <td><span class="status-pill status-neutral">${escapeHtml(r.category_name_zh)}</span></td>
                  <td class="num font-bold">${fmtMoney(r.amount_cny_minor, "CNY", masked)}</td>
                  <td>
                    <select class="select" style="min-height:30px;padding:4px 8px;width:130px;" data-recat-entry="${r.entry_id}">
                      ${(data.categories || []).map((c) => `<option value="${c.code}" ${c.code === r.category_code ? "selected" : ""}>${escapeHtml(c.name_zh)}</option>`).join("")}
                    </select>
                  </td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>`;

    // Render all ECharts with Masking & Theme Awareness
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    const axCol = isDark ? "#94A3B8" : "#64748B";
    const gridLine = isDark ? "#1F325C" : "#E2E8F0";
    const moneyTip = (val) => (masked ? "••••••" : `¥${Number(val).toLocaleString("en-US", { minimumFractionDigits: 2 })}`);
    const ms = ch.monthly_series || [];

    const openDrilldown = async (opts) => {
      const qs = new URLSearchParams({ months: String(months) });
      if (opts.category) qs.set("category", opts.category);
      if (opts.month) qs.set("month", opts.month);
      const dd = await api(`/api/v1/analytics/drilldown?${qs.toString()}`);
      openModal(`明细下钻 (${opts.label || ""}) · 共 ${dd.count} 笔`, `
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>日期</th><th>对手方</th><th>分类</th><th class="num">金额 (CNY)</th></tr></thead>
            <tbody>
              ${(dd.items || []).slice(0, 40).map((r) => `<tr><td>${r.date}</td><td>${escapeHtml(r.counterparty_name || r.memo)}</td><td>${escapeHtml(r.category_name_zh)}</td><td class="num font-bold">${fmtMoney(r.amount_cny_minor, "CNY", masked)}</td></tr>`).join("")}
            </tbody>
          </table>
        </div>`, { large: true });
    };

    // 1. Line
    initChart(document.getElementById("ch-1-line"), {
      tooltip: { trigger: "axis", formatter: (ps) => ps.map((p) => `${p.marker}${p.seriesName}: ${moneyTip(p.value)}`).join("<br/>") },
      legend: { textStyle: { color: axCol }, top: 0 },
      grid: { top: 32, right: 16, bottom: 26, left: 56 },
      xAxis: { type: "category", data: ms.map((x) => x.month), axisLabel: { color: axCol } },
      yAxis: { type: "value", axisLabel: { color: axCol, formatter: (v) => (masked ? "••" : `¥${(v / 1000).toFixed(0)}k`) }, splitLine: { lineStyle: { color: gridLine, type: "dashed" } } },
      series: [
        { name: "收入", type: "line", smooth: true, data: ms.map((x) => +(x.income_minor / 100).toFixed(2)), itemStyle: { color: "#10B981" } },
        { name: "支出", type: "line", smooth: true, data: ms.map((x) => +(x.expense_minor / 100).toFixed(2)), itemStyle: { color: "#2457F5" } },
      ],
    }, (p) => openDrilldown({ month: p.name, label: p.name }));

    // 2. Donut
    const dn = ch.category_donut || [];
    initChart(document.getElementById("ch-2-donut"), {
      tooltip: { trigger: "item", formatter: (p) => `${p.name}: ${moneyTip(p.value)} (${p.percent}%)` },
      series: [{
        type: "pie", radius: ["48%", "74%"], itemStyle: { borderRadius: 6, borderColor: isDark ? "#0E1A35" : "#fff", borderWidth: 2 },
        label: { color: axCol, fontSize: 11 },
        data: dn.slice(0, 8).map((d) => ({ name: d.name_zh, value: +(d.amount_minor / 100).toFixed(2), code: d.code, itemStyle: { color: d.color } })),
      }],
    }, (p) => p.data?.code && openDrilldown({ category: p.data.code, label: p.name }));

    // 3. Monthly Bar
    initChart(document.getElementById("ch-3-bar"), {
      tooltip: { trigger: "axis", formatter: (ps) => `${ps[0]?.name}: ${moneyTip(ps[0]?.value)}` },
      grid: { top: 18, right: 16, bottom: 26, left: 56 },
      xAxis: { type: "category", data: ms.map((x) => x.month), axisLabel: { color: axCol } },
      yAxis: { type: "value", axisLabel: { color: axCol, formatter: (v) => (masked ? "••" : `¥${(v / 1000).toFixed(0)}k`) }, splitLine: { lineStyle: { color: gridLine, type: "dashed" } } },
      series: [{ type: "bar", barMaxWidth: 26, itemStyle: { color: "#7657FF", borderRadius: [6, 6, 0, 0] }, data: ms.map((x) => +(x.expense_minor / 100).toFixed(2)) }],
    }, (p) => openDrilldown({ month: p.name, label: p.name }));

    // 4. Annual Asset Area
    const nw = ch.net_worth_curve || [];
    initChart(document.getElementById("ch-4-area"), {
      tooltip: { trigger: "axis", formatter: (ps) => `${ps[0]?.name}: ${moneyTip(ps[0]?.value)}` },
      grid: { top: 18, right: 16, bottom: 26, left: 56 },
      xAxis: { type: "category", data: nw.map((x) => x.month), axisLabel: { color: axCol } },
      yAxis: { type: "value", axisLabel: { color: axCol, formatter: (v) => (masked ? "••" : `¥${(v / 10000).toFixed(0)}w`) }, splitLine: { lineStyle: { color: gridLine, type: "dashed" } } },
      series: [{ type: "line", smooth: true, areaStyle: { color: "rgba(36,87,245,0.22)" }, itemStyle: { color: "#2457F5" }, data: nw.map((x) => +(x.assets_minor / 100).toFixed(2)) }],
    });

    // 5. Treemap
    initChart(document.getElementById("ch-5-treemap"), {
      tooltip: { formatter: (p) => `${p.name}: ${moneyTip(p.value)}` },
      series: [{ type: "treemap", roam: false, breadcrumb: { show: false }, data: (ch.allocation_treemap || []).map((t) => ({ name: t.name, value: +(t.value_minor / 100).toFixed(2) })) }],
    });

    // 6. Daily Spending Heatmap
    const hm = ch.spending_heatmap || [];
    const hmData = hm.map((x, idx) => [idx % 15, Math.floor(idx / 15), +(x.amount_minor / 100).toFixed(2), x.date]);
    initChart(document.getElementById("ch-6-heatmap"), {
      tooltip: { formatter: (p) => `${p.value[3]}: ${moneyTip(p.value[2])}` },
      grid: { top: 14, right: 14, bottom: 32, left: 26 },
      xAxis: { type: "category", show: false },
      yAxis: { type: "category", show: false },
      visualMap: { min: 0, max: Math.max(500, ...hm.map((x) => x.amount_minor / 100)), orient: "horizontal", left: "center", bottom: 0, inRange: { color: [isDark ? "#142347" : "#E0E7FF", "#2457F5", "#7657FF"] }, show: !masked },
      series: [{ type: "heatmap", data: hmData, itemStyle: { borderRadius: 4, borderColor: isDark ? "#0E1A35" : "#fff", borderWidth: 2 } }],
    });

    // 7. Cashflow Sankey
    const sk = ch.cashflow_sankey || { nodes: [], links: [] };
    if (sk.links && sk.links.length) {
      initChart(document.getElementById("ch-7-sankey"), {
        tooltip: { trigger: "item", formatter: (p) => (p.dataType === "edge" ? `${p.data.source} → ${p.data.target}: ${moneyTip(p.data.value)}` : p.name) },
        series: [{ type: "sankey", data: sk.nodes, links: sk.links, label: { color: isDark ? "#E2E8F0" : "#111827", fontSize: 11 }, lineStyle: { color: "gradient", curveness: 0.5 } }],
      });
    } else {
      document.getElementById("ch-7-sankey").innerHTML = `<div class="empty-state">暂无足够收支流向数据</div>`;
    }

    // 9. Net Worth Curve
    initChart(document.getElementById("ch-9-networth"), {
      tooltip: { trigger: "axis", formatter: (ps) => `${ps[0]?.name} 净资产: ${moneyTip(ps[0]?.value)}` },
      grid: { top: 18, right: 16, bottom: 26, left: 56 },
      xAxis: { type: "category", data: nw.map((x) => x.month), axisLabel: { color: axCol } },
      yAxis: { type: "value", axisLabel: { color: axCol, formatter: (v) => (masked ? "••" : `¥${(v / 10000).toFixed(0)}w`) }, splitLine: { lineStyle: { color: gridLine, type: "dashed" } } },
      series: [{ type: "line", smooth: true, itemStyle: { color: "#10B981" }, areaStyle: { color: "rgba(16,185,129,0.16)" }, data: nw.map((x) => +(x.net_worth_minor / 100).toFixed(2)) }],
    });

    // Controls
    container.querySelectorAll("[data-an-m]").forEach((b) => b.addEventListener("click", () => { months = Number(b.dataset.anM); loadAndDraw(); }));
    document.getElementById("btn-toggle-tables")?.addEventListener("click", () => { showDataTables = !showDataTables; loadAndDraw(); });
    document.getElementById("btn-an-export")?.addEventListener("click", async () => {
      await downloadWithAuth(`/api/v1/analytics/export?months=${months}`, `aurora_analytics_${months}m.csv`);
      showToast("已按同口径导出 CSV 分析明细", "success");
    });
    container.querySelectorAll("[data-recat-entry]").forEach((sel) => {
      sel.addEventListener("change", async () => {
        await api(`/api/v1/analytics/entries/${sel.dataset.recatEntry}`, { method: "PATCH", body: { category_code: sel.value, tags: [] } });
        showToast("分类已手动纠正，图表将立即同步", "success");
        loadAndDraw();
      });
    });
    document.getElementById("btn-add-budget")?.addEventListener("click", () => {
      const m = openModal("设置月度分类预算", `
        <form id="bdg-f">
          <div class="form-group"><label class="form-label">消费分类</label>
            <select class="select" name="category_code">${(data.categories || []).filter((c) => c.kind === "EXPENSE").map((c) => `<option value="${c.code}">${escapeHtml(c.name_zh)}</option>`).join("")}</select>
          </div>
          <div class="form-group"><label class="form-label">预算上限 (CNY)</label><input class="input num" name="limit" type="number" step="0.01" value="3000" required /></div>
          <button type="submit" class="btn btn-primary" style="width:100%;">保存预算</button>
        </form>`);
      m.body.querySelector("#bdg-f")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        await api("/api/v1/analytics/budgets", { method: "POST", body: { category_code: fd.get("category_code"), limit_minor: Math.round(Number(fd.get("limit")) * 100) } });
        m.close();
        showToast("预算已保存", "success");
        loadAndDraw();
      });
    });
  };

  await loadAndDraw();
}
