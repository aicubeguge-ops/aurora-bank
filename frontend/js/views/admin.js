import { api } from "../api.js";
import { closeModal, openModal, showToast, statusPill } from "../components.js";
import { escapeHtml, fmtDateTime, fmtMoney } from "../i18n.js";

export async function renderAdminView(container, ctx) {
  const { store } = ctx;
  const masked = store.amountMasked;

  let tab = "trace"; // trace | approvals | accounts | products | cms | audit
  let traceBizNo = "";
  let traceResult = null;

  const loadAndDraw = async () => {
    const [ov, txns, aprs, accs, tickets, audits, params] = await Promise.all([
      api("/api/v1/admin/overview"),
      api("/api/v1/admin/transactions?limit=25"),
      api("/api/v1/admin/approvals"),
      api("/api/v1/admin/accounts?include_system=true&limit=40"),
      api("/api/v1/admin/tickets"),
      api("/api/v1/admin/audit-logs?limit=40"),
      api("/api/v1/admin/params"),
    ]);
    const ro = ov.readonly;
    const st = ov.stats;
    const recon = ov.reconciliation;

    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            <h1 class="card-title" style="font-size:20px;">极光银行运营与风控后台</h1>
            ${ro ? `<span class="status-pill status-warning">只读审计员模式 (READ-ONLY)</span>` : `<span class="status-pill status-success">运营管理员 (FULL ACCESS)</span>`}
            ${recon.balanced ? `<span class="status-pill status-success">✓ 复式总账借贷平衡</span>` : `<span class="status-pill status-error">! 账务异常</span>`}
          </div>
          <p class="card-subtitle">当前业务时钟：${fmtDateTime(ov.current_business_time, store.locale)} · 严禁直接修改余额，一切调账均走审批并生成新分录</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn btn-secondary btn-sm" id="adm-run-recon">执行全库复式对账</button>
          ${!ro ? `<button class="btn btn-primary btn-sm" id="adm-req-adj">+ 发起审批调账</button>` : ""}
          ${!ro ? `<button class="btn btn-outline btn-sm" id="adm-set-clock">业务时钟</button>` : ""}
        </div>
      </div>

      <!-- Ops KPI Strip -->
      <div class="grid-12" style="margin-bottom:18px;">
        <div class="card col-3"><div class="text-xs text-muted">个人与企业用户 / 账户</div><div class="num font-bold" style="font-size:20px;">${st.total_users} / ${st.total_accounts}</div><div class="text-xs text-muted">${st.total_enterprises} 家企业 · ${st.total_cards} 张卡</div></div>
        <div class="card col-3"><div class="text-xs text-muted">复式账务凭证总数</div><div class="num font-bold" style="font-size:20px;color:var(--brand-blue);">${st.total_journals.toLocaleString()}</div><div class="text-xs text-muted">${recon.summary.total_entries.toLocaleString()} 条不可篡改分录</div></div>
        <div class="card col-3"><div class="text-xs text-muted">待处理审批队列</div><div class="num font-bold" style="font-size:20px;color:var(--warning);">${st.pending_approvals}</div><div class="text-xs text-muted">贷款 / 发卡 / 调账</div></div>
        <div class="card col-3"><div class="text-xs text-muted">待回复客服工单</div><div class="num font-bold" style="font-size:20px;">${st.open_tickets}</div><div class="text-xs text-muted">门户用户实时提交</div></div>
      </div>

      <div class="tabs" style="margin-bottom:16px;">
        <button class="tab-btn ${tab === "trace" ? "active" : ""}" data-adm-tab="trace">异常交易与账务全链路追溯</button>
        <button class="tab-btn ${tab === "approvals" ? "active" : ""}" data-adm-tab="approvals">审批与调账队列 (${st.pending_approvals})</button>
        <button class="tab-btn ${tab === "accounts" ? "active" : ""}" data-adm-tab="accounts">账户冻结与总账科目</button>
        <button class="tab-btn ${tab === "products" ? "active" : ""}" data-adm-tab="products">利率版本 / 汇率 / 参数</button>
        <button class="tab-btn ${tab === "cms" ? "active" : ""}" data-adm-tab="cms">门户 CMS 与客服工单</button>
        <button class="tab-btn ${tab === "audit" ? "active" : ""}" data-adm-tab="audit">不可篡改审计日志</button>
      </div>

      ${tab === "trace" ? renderTraceTab(txns.items || [], ro) : ""}
      ${tab === "approvals" ? renderApprovalsTab(aprs.items || [], ro) : ""}
      ${tab === "accounts" ? renderAccountsTab(accs.items || [], ro) : ""}
      ${tab === "products" ? renderProductsTab(params.items || [], ro) : ""}
      ${tab === "cms" ? renderCmsTicketsTab(tickets.items || [], ro) : ""}
      ${tab === "audit" ? renderAuditTab(audits.items || []) : ""}
    `;

    wireEvents(ro, accs.items || []);
  };

  const renderTraceTab = (recentTxns, ro) => `
    <div class="grid-12">
      <div class="card col-5">
        <div class="card-header"><h2 class="card-title">按业务编号追溯全链路</h2></div>
        <div style="display:flex;gap:8px;margin-bottom:14px;">
          <input class="input mono" id="adm-trace-input" value="${escapeHtml(traceBizNo)}" placeholder="输入业务编号，例如 TRF_AB_00 或 ADJ..." />
          <button class="btn btn-primary" id="adm-trace-go">追溯</button>
        </div>
        <div class="text-xs font-bold text-muted" style="margin-bottom:8px;">近期已过账业务凭证（点击即追溯）</div>
        <div style="max-height:420px;overflow-y:auto;">
          ${recentTxns.map((j) => `
            <div style="padding:9px 10px;border:1px solid var(--border);border-radius:10px;margin-bottom:7px;cursor:pointer;" data-click-trace="${escapeHtml(j.biz_no)}">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <span class="mono font-bold text-xs">${escapeHtml(j.biz_no)}</span>
                <span class="status-pill ${j.reversed ? "status-error" : "status-neutral"}">${j.reversed ? "已冲正" : escapeHtml(j.journal_type)}</span>
              </div>
              <div class="text-xs text-muted" style="margin-top:3px;">${escapeHtml(j.description)} · ${fmtDateTime(j.posted_at, store.locale)}</div>
            </div>`).join("")}
        </div>
      </div>

      <div class="card col-7">
        <div class="card-header">
          <h2 class="card-title">账务全景详情与余额变动解释</h2>
          ${traceResult?.transfer_order && traceResult.transfer_order.status === "SUCCESS" && !ro
            ? `<button class="btn btn-danger btn-sm" id="adm-btn-reverse" data-rev-biz="${escapeHtml(traceResult.biz_no)}">全额冲正并退费</button>` : ""}
        </div>
        ${traceResult ? `
          <div class="mono text-sm font-bold" style="margin-bottom:10px;">业务编号：${escapeHtml(traceResult.biz_no)}</div>
          ${traceResult.transfer_order ? `
            <div class="wise-breakdown" style="margin-bottom:14px;">
              <div class="wise-row"><span class="text-muted">交易状态</span>${statusPill(traceResult.transfer_order.status, store.locale)}</div>
              <div class="wise-row"><span class="text-muted">本金 / 手续费</span><span class="num">${fmtMoney(traceResult.transfer_order.source_amount_minor, traceResult.transfer_order.source_currency, masked)} / ${fmtMoney(traceResult.transfer_order.fee_minor, traceResult.transfer_order.source_currency, masked)}</span></div>
              <div class="wise-row"><span class="text-muted">汇率快照</span><span class="mono">${escapeHtml(traceResult.transfer_order.fx_rate_str)}</span></div>
            </div>` : ""}

          ${(traceResult.journals || []).map((j) => `
            <div style="margin-bottom:14px;">
              <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;">
                <strong class="text-sm">账务凭证 ${escapeHtml(j.id)} (${escapeHtml(j.journal_type)})</strong>
                <span class="text-xs text-muted">${fmtDateTime(j.posted_at, store.locale)}</span>
              </div>
              <div class="table-wrap">
                <table class="data-table">
                  <thead><tr><th>账户 / 总账科目</th><th>方向</th><th class="num">金额</th><th class="num">入账后余额</th><th>摘要</th></tr></thead>
                  <tbody>
                    ${j.entries.map((e) => `
                      <tr>
                        <td><div class="font-semibold text-xs">${escapeHtml(e.account_alias)}</div><div class="mono text-xs text-muted">${escapeHtml(e.system_code || e.account_no)}</div></td>
                        <td><span class="status-pill ${e.direction === "CREDIT" ? "status-success" : "status-warning"}">${e.direction}</span></td>
                        <td class="num font-bold">${fmtMoney(e.amount_minor, e.currency, masked, true)}</td>
                        <td class="num text-muted">${fmtMoney(e.balance_after_minor, e.currency, masked)}</td>
                        <td class="text-xs">${escapeHtml(e.memo)}</td>
                      </tr>`).join("")}
                  </tbody>
                </table>
              </div>
            </div>`).join("")}

          ${(traceResult.audit_logs || []).length ? `
          <div style="border-top:1px solid var(--border);padding-top:10px;">
            <strong class="text-xs text-muted">关联审计记录</strong>
            ${traceResult.audit_logs.map((al) => `<div class="text-xs" style="padding:4px 0;">[${fmtDateTime(al.created_at, store.locale)}] <strong>${escapeHtml(al.action)}</strong> by ${escapeHtml(al.actor)} (${escapeHtml(al.role)}) — ${escapeHtml(al.reason)}</div>`).join("")}
          </div>` : ""}
        ` : `<div class="empty-state">请从左侧选择一笔交易或输入业务编号，查看每一笔余额变化的复式分录、审批人与审计轨迹。</div>`}
      </div>
    </div>`;

  const renderApprovalsTab = (aprs, ro) => `
    <div class="card">
      <div class="card-header"><h2 class="card-title">运营审批队列（贷款 / 信用卡 / 账务调账）</h2></div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>编号</th><th>类型</th><th>标题与原因</th><th class="num">金额</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            ${aprs.map((a) => `
              <tr>
                <td class="mono text-xs">${escapeHtml(a.biz_no)}</td>
                <td><span class="status-pill status-info">${escapeHtml(a.target_type)}</span></td>
                <td><div class="font-semibold">${escapeHtml(a.title)}</div><div class="text-xs text-muted">${escapeHtml(a.reason)}</div></td>
                <td class="num font-bold">${fmtMoney(a.amount_minor, a.currency, masked, true)}</td>
                <td>${statusPill(a.status, store.locale)}</td>
                <td>
                  ${a.status === "PENDING" && !ro ? `
                    <button class="btn btn-success btn-sm" data-adm-decide="${a.id}" data-dec="APPROVE">批准</button>
                    <button class="btn btn-danger btn-sm" data-adm-decide="${a.id}" data-dec="REJECT">拒绝</button>
                  ` : "-"}
                </td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>`;

  const renderAccountsTab = (accs, ro) => `
    <div class="card">
      <div class="card-header"><h2 class="card-title">客户账户风控冻结与内部总账科目 (COA)</h2><p class="card-subtitle">冻结操作必须填写原因并记录操作人与时间</p></div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>账户 / 科目代码</th><th>类型</th><th>币种</th><th class="num">账面余额</th><th class="num">冻结额</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>
            ${accs.map((a) => `
              <tr>
                <td><div class="font-semibold">${escapeHtml(a.alias)}</div><div class="mono text-xs text-muted">${escapeHtml(a.system_code || a.account_no_masked)}</div></td>
                <td><span class="status-pill ${a.is_system ? "status-info" : "status-neutral"}">${escapeHtml(a.account_type)}</span></td>
                <td>${a.currency}</td>
                <td class="num font-bold">${fmtMoney(a.ledger_balance_minor, a.currency, masked)}</td>
                <td class="num text-muted">${fmtMoney(a.held_amount_minor, a.currency, masked)}</td>
                <td>${statusPill(a.status, store.locale)} ${a.freeze_reason ? `<div class="text-xs text-muted">${escapeHtml(a.freeze_reason)}</div>` : ""}</td>
                <td>
                  ${!a.is_system && !ro ? (a.status === "ACTIVE"
                    ? `<button class="btn btn-outline btn-sm" data-adm-freeze="${a.id}">冻结</button>`
                    : `<button class="btn btn-success btn-sm" data-adm-unfreeze="${a.id}">解冻</button>`) : "-"}
                </td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>`;

  const renderProductsTab = (params, ro) => `
    <div class="grid-12">
      <div class="card col-6">
        <div class="card-header"><h2 class="card-title">实时模拟外汇牌价调整</h2><p class="card-subtitle">修改牌价不影响历史已成交回单的汇率快照（T12 保障）</p></div>
        <form id="adm-fx-form">
          <div class="form-row">
            <div class="form-group"><label class="form-label">源币种</label><select class="select" name="base_currency"><option value="USD">USD</option><option value="EUR">EUR</option><option value="HKD">HKD</option><option value="GBP">GBP</option></select></div>
            <div class="form-group"><label class="form-label">目标币种</label><input class="input" name="quote_currency" value="CNY" readonly /></div>
          </div>
          <div class="form-group"><label class="form-label">新模拟汇率（精确小数）</label><input class="input mono" name="rate_str" value="7.250000" required /></div>
          <button type="submit" class="btn btn-primary" ${ro ? "disabled" : ""}>更新实时牌价</button>
        </form>
      </div>
      <div class="card col-6">
        <div class="card-header"><h2 class="card-title">系统运行参数</h2></div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>参数键</th><th>当前值</th><th>说明</th></tr></thead>
            <tbody>
              ${params.map((p) => `<tr><td class="mono text-xs font-bold">${escapeHtml(p.key)}</td><td class="mono">${escapeHtml(p.value)}</td><td class="text-xs text-muted">${escapeHtml(p.description)}</td></tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>`;

  const renderCmsTicketsTab = (tickets, ro) => `
    <div class="grid-12">
      <div class="card col-5">
        <div class="card-header"><h2 class="card-title">发布门户公告 / 资讯 / 帮助</h2></div>
        <form id="adm-cms-form">
          <div class="form-row">
            <div class="form-group"><label class="form-label">内容类别</label><select class="select" name="content_type"><option value="ANNOUNCEMENT">公告</option><option value="NEWS">资讯</option><option value="HELP">帮助</option></select></div>
            <div class="form-group"><label class="form-label">标签</label><input class="input" name="tag" value="最新公告" /></div>
          </div>
          <div class="form-group"><label class="form-label">中文标题</label><input class="input" name="title_zh" required /></div>
          <div class="form-group"><label class="form-label">英文标题</label><input class="input" name="title_en" required /></div>
          <div class="form-group"><label class="form-label">中文正文</label><textarea class="textarea" name="body_zh" rows="2" required></textarea></div>
          <div class="form-group"><label class="form-label">英文正文</label><textarea class="textarea" name="body_en" rows="2" required></textarea></div>
          <button type="submit" class="btn btn-primary" style="width:100%;" ${ro ? "disabled" : ""}>立即发布至门户</button>
        </form>
      </div>
      <div class="card col-7">
        <div class="card-header"><h2 class="card-title">用户客服工单队列（${tickets.length}）</h2></div>
        ${tickets.map((tk) => `
          <div style="padding:12px;border:1px solid var(--border);border-radius:12px;margin-bottom:10px;">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <strong>${escapeHtml(tk.subject)} <span class="mono text-xs text-muted">${escapeHtml(tk.ticket_no)}</span></strong>
              ${statusPill(tk.status, store.locale)}
            </div>
            <p class="text-sm text-muted" style="margin:5px 0;">${escapeHtml(tk.description)}</p>
            ${tk.admin_reply ? `<div class="text-xs" style="color:var(--success);">客服回复：${escapeHtml(tk.admin_reply)}</div>` : ""}
            ${tk.status === "OPEN" && !ro ? `<button class="btn btn-outline btn-sm" style="margin-top:6px;" data-reply-ticket="${tk.id}">回复并结单</button>` : ""}
          </div>`).join("")}
      </div>
    </div>`;

  const renderAuditTab = (audits) => `
    <div class="card">
      <div class="card-header"><h2 class="card-title">系统全量不可篡改审计日志</h2></div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>时间</th><th>操作人 / 角色</th><th>动作</th><th>目标 / 业务号</th><th>原因</th></tr></thead>
          <tbody>
            ${audits.map((a) => `
              <tr>
                <td class="text-xs text-muted" style="white-space:nowrap;">${fmtDateTime(a.created_at, store.locale)}</td>
                <td class="text-xs"><strong>${escapeHtml(a.actor_user_id || "system")}</strong> (${escapeHtml(a.actor_role)})</td>
                <td><span class="status-pill status-neutral">${escapeHtml(a.action)}</span></td>
                <td class="mono text-xs">${escapeHtml(a.biz_no || a.target_id)}</td>
                <td class="text-xs">${escapeHtml(a.reason)}</td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>`;

  const wireEvents = (ro, accs) => {
    container.querySelectorAll("[data-adm-tab]").forEach((b) => b.addEventListener("click", () => { tab = b.dataset.admTab; loadAndDraw(); }));

    const doTrace = async (code) => {
      if (!code) return;
      traceBizNo = code.trim();
      try {
        traceResult = await api(`/api/v1/admin/trace/${encodeURIComponent(traceBizNo)}`);
        loadAndDraw();
      } catch (err) { showToast(err.message, "error"); }
    };
    document.getElementById("adm-trace-go")?.addEventListener("click", () => doTrace(document.getElementById("adm-trace-input")?.value));
    container.querySelectorAll("[data-click-trace]").forEach((el) => el.addEventListener("click", () => doTrace(el.dataset.clickTrace)));

    document.getElementById("adm-btn-reverse")?.addEventListener("click", async (e) => {
      const code = e.currentTarget.dataset.revBiz;
      const reason = prompt("请输入冲正原因（将记入不可篡改审计日志）：", "运营核查异常交易全额冲正退费");
      if (!reason) return;
      try {
        await api(`/api/v1/transfers/${encodeURIComponent(code)}/reverse`, { method: "POST", body: { reason } });
        showToast("已全额冲正并退回手续费，原交易仍可追溯", "success");
        await doTrace(code);
      } catch (err) { showToast(err.message, "error"); }
    });

    document.getElementById("adm-run-recon")?.addEventListener("click", async () => {
      const r = await api("/api/v1/admin/reconcile", { method: "POST" });
      openModal("全库复式记账对账报告", `
        <div class="status-pill ${r.balanced ? "status-success" : "status-error"}" style="margin-bottom:12px;">${r.balanced ? "✓ 全部币种与账户 100% 借贷平衡" : "! 发现异常"}</div>
        <pre class="mono text-xs" style="background:var(--surface-alt);padding:12px;border-radius:10px;overflow:auto;max-height:380px;">${escapeHtml(JSON.stringify(r, null, 2))}</pre>`, { large: true });
    });

    document.getElementById("adm-req-adj")?.addEventListener("click", () => {
      const custAccs = accs.filter((a) => !a.is_system);
      const m = openModal("发起运营账务调账申请（须经审批生成新分录）", `
        <form id="adj-req-form">
          <div class="form-group"><label class="form-label">目标客户账户</label>
            <select class="select" name="account_id">${custAccs.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)} (${escapeHtml(a.account_no_masked)} · ${a.currency})</option>`).join("")}</select>
          </div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">调账方向</label><select class="select" name="direction"><option value="CREDIT">调增贷记 (CREDIT)</option><option value="DEBIT">调减借记 (DEBIT)</option></select></div>
            <div class="form-group"><label class="form-label">金额</label><input class="input num" name="amount" type="number" step="0.01" value="50.00" required /></div>
          </div>
          <div class="form-group"><label class="form-label">关联原交易编号（选填）</label><input class="input mono" name="related_biz_no" placeholder="如 TRF_AB_00" /></div>
          <div class="form-group"><label class="form-label">调账原因（必填，记入分录与审计）</label><input class="input" name="reason" required placeholder="例如：跨行差错长短款调整" /></div>
          <button type="submit" class="btn btn-primary" style="width:100%;">提交调账审批单</button>
        </form>`);
      m.body.querySelector("#adj-req-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const r = await api("/api/v1/admin/adjustments", {
            method: "POST",
            body: {
              account_id: fd.get("account_id"), direction: fd.get("direction"),
              amount_minor: Math.round(Number(fd.get("amount")) * 100),
              reason: fd.get("reason"), related_biz_no: fd.get("related_biz_no") || null,
            },
          });
          closeModal();
          showToast(`调账申请 ${r.biz_no} 已进入审批队列，批准后生成复式分录`, "success");
          tab = "approvals"; loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
    });

    document.getElementById("adm-set-clock")?.addEventListener("click", () => {
      const m = openModal("可控业务时钟（开发/沙盒专用）", `
        <form id="clk-form">
          <div class="form-group"><label class="form-label">指定模拟业务时间 (ISO，留空恢复系统真实时间)</label><input class="input mono" name="iso" placeholder="2026-12-31T10:00:00Z" /></div>
          <button type="submit" class="btn btn-primary" style="width:100%;">应用业务时钟</button>
        </form>`);
      m.body.querySelector("#clk-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const iso = new FormData(e.target).get("iso").trim() || null;
        await api("/api/v1/admin/dev/clock", { method: "POST", body: { iso_datetime: iso } });
        closeModal(); showToast("业务时钟已更新", "success"); loadAndDraw();
      });
    });

    container.querySelectorAll("[data-adm-decide]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          await api(`/api/v1/admin/approvals/${b.dataset.admDecide}/decide`, {
            method: "POST",
            body: { decision: b.dataset.dec, comment: b.dataset.dec === "APPROVE" ? "运营审核通过" : "运营审核拒绝" },
          });
          showToast("审批已完成并已同步通知用户端", "success"); loadAndDraw();
        } catch (err) { showToast(err.message, "error"); }
      });
    });

    container.querySelectorAll("[data-adm-freeze]").forEach((b) => {
      b.addEventListener("click", async () => {
        const reason = prompt("请输入冻结理由（必填）：", "疑似异常交易临时风控冻结");
        if (!reason) return;
        await api(`/api/v1/admin/accounts/${b.dataset.admFreeze}/freeze`, { method: "POST", body: { reason } });
        showToast("已冻结账户并写入审计日志", "warning"); loadAndDraw();
      });
    });
    container.querySelectorAll("[data-adm-unfreeze]").forEach((b) => {
      b.addEventListener("click", async () => {
        const reason = prompt("请输入解冻理由：", "核实无异常恢复使用");
        if (!reason) return;
        await api(`/api/v1/admin/accounts/${b.dataset.admUnfreeze}/unfreeze`, { method: "POST", body: { reason } });
        showToast("已解冻账户", "success"); loadAndDraw();
      });
    });

    document.getElementById("adm-fx-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      await api("/api/v1/admin/fx-rates", { method: "PUT", body: Object.fromEntries(new FormData(e.target).entries()) });
      showToast("实时模拟汇率已更新（历史回单快照保持不变）", "success");
    });

    document.getElementById("adm-cms-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      await api("/api/v1/admin/cms", { method: "POST", body: Object.fromEntries(new FormData(e.target).entries()) });
      showToast("门户内容已发布，返回门户页即可查看", "success");
      e.target.reset();
    });

    container.querySelectorAll("[data-reply-ticket]").forEach((b) => {
      b.addEventListener("click", async () => {
        const reply = prompt("输入客服回复内容：", "您好，您可在「卡片中心」自助调整单笔与单日消费限额，立即生效。");
        if (!reply) return;
        await api(`/api/v1/admin/tickets/${b.dataset.replyTicket}/reply`, { method: "POST", body: { status: "RESOLVED", admin_reply: reply } });
        showToast("工单已回复结单", "success"); loadAndDraw();
      });
    });
  };

  await loadAndDraw();
}
