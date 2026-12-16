import { api, downloadWithAuth } from "../api.js";
import { closeModal, openModal, showToast, statusPill } from "../components.js";
import { escapeHtml, fmtDateTime, fmtMoney } from "../i18n.js";

const SAMPLE_ERR_CSV = `employee_name,account_no,bank_name,amount,memo
林知行 (Alice),6228480010000001,极光银行 Aurora Bank,18500.00,2026年12月薪资
陈明远 (Bob),6228480020000001,极光银行 Aurora Bank,14200.50,2026年12月薪资
错误测试员工,BAD_ACC_NO,极光银行 Aurora Bank,-500,待修正错误行`;

export async function renderCorporateView(container, ctx) {
  const { store } = ctx;
  const masked = store.amountMasked;

  const entsRes = await api("/api/v1/corp/enterprises");
  const enterprises = entsRes.items || [];
  if (!enterprises.length) {
    container.innerHTML = `<div class="card empty-state">当前账号（${escapeHtml(store.user?.username || "")}）未归属任何企业工作区。请通过右上角角色切换为 <strong>企业经办 (corp_maker)</strong> 或 <strong>企业审批人 (corp_l1 / corp_l2)</strong> 体验企业网银。</div>`;
    return;
  }

  let entId = enterprises[0].id;
  let tab = "payroll"; // payroll | approvals | payment | members | cashflow
  let activeBatchId = "";

  const loadAndDraw = async () => {
    const ws = await api(`/api/v1/corp/${entId}/workspace`);
    const ent = ws.enterprise;
    const accs = ws.accounts || [];
    const batches = ws.batches || [];
    if (!activeBatchId && batches.length) activeBatchId = batches[0].id;
    let activeBatchDetail = null;
    if (activeBatchId && batches.some((b) => b.id === activeBatchId)) {
      activeBatchDetail = await api(`/api/v1/corp/${entId}/payroll/${activeBatchId}`);
    }

    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;">
            <h1 class="card-title" style="font-size:20px;">${escapeHtml(ent.name)} · 企业网银工作区</h1>
            <span class="status-pill status-info">我的角色：${escapeHtml(ws.my_role)}</span>
          </div>
          <p class="card-subtitle">税号 ${escapeHtml(ent.tax_id_masked)} · ${escapeHtml(ent.industry)} · 二级审批阈值 ${fmtMoney(ent.l2_approval_threshold_minor, "CNY", masked)} · 严格经办审批分离</p>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button class="btn btn-outline btn-sm" id="corp-export-csv">导出企业司库报表 CSV</button>
          <div class="tabs">
            <button class="tab-btn ${tab === "payroll" ? "active" : ""}" data-corp-tab="payroll">工资代发与预检</button>
            <button class="tab-btn ${tab === "approvals" ? "active" : ""}" data-corp-tab="approvals">多级审批工作台 (${(ws.approvals || []).filter((a) => a.status === "PENDING").length})</button>
            <button class="tab-btn ${tab === "payment" ? "active" : ""}" data-corp-tab="payment">对公单笔付款</button>
            <button class="tab-btn ${tab === "members" ? "active" : ""}" data-corp-tab="members">成员与权限</button>
            <button class="tab-btn ${tab === "cashflow" ? "active" : ""}" data-corp-tab="cashflow">现金流与流水</button>
          </div>
        </div>
      </div>

      <!-- Corporate Accounts Summary -->
      <div class="grid-12" style="margin-bottom:18px;">
        ${accs.map((a) => `
          <div class="card col-6">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <div><strong>${escapeHtml(a.alias)}</strong> <span class="mono text-xs text-muted">${escapeHtml(a.account_no_masked)}</span></div>
              ${statusPill(a.status, store.locale)}
            </div>
            <div class="num font-bold" style="font-size:24px;margin-top:6px;color:var(--brand-blue);">${fmtMoney(a.available_balance_minor, a.currency, masked, true)}</div>
            <div class="text-xs text-muted">账面 ${fmtMoney(a.ledger_balance_minor, a.currency, masked)} · 冻结 ${fmtMoney(a.held_amount_minor, a.currency, masked)}</div>
          </div>`).join("")}
      </div>

      ${tab === "payroll" ? renderPayrollTab(ws, accs, batches, activeBatchDetail) : ""}
      ${tab === "approvals" ? renderApprovalsTab(ws) : ""}
      ${tab === "payment" ? renderPaymentTab(accs) : ""}
      ${tab === "members" ? renderMembersTab(ws) : ""}
      ${tab === "cashflow" ? renderCashflowTab(ws) : ""}
    `;

    wireEvents(ws, accs, activeBatchDetail);
  };

  const renderPayrollTab = (ws, accs, batches, detail) => `
    <div class="grid-12">
      <!-- Upload CSV Form (for Maker / Corp Admin) -->
      <div class="card col-5">
        <div class="card-header">
          <div><h2 class="card-title">导入工资单 / 批量代发 CSV</h2><p class="card-subtitle">逐行预检错误行号 · 重复文件检测 · 预检有错默认整批不执行</p></div>
          <button class="btn btn-outline btn-sm" id="btn-dl-payroll-tpl">下载 CSV 模板</button>
        </div>
        <form id="payroll-upload-form">
          <div class="form-group"><label class="form-label">付款企业账户</label>
            <select class="select" name="from_account_id">${accs.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)} (${a.currency})</option>`).join("")}</select>
          </div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">批次名称</label><input class="input" name="title" value="2026年12月全员薪资代发" required /></div>
            <div class="form-group"><label class="form-label">文件名</label><input class="input" name="filename" value="payroll_2026_12.csv" required /></div>
          </div>
          <div class="form-group">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <label class="form-label">CSV 内容（可上传文件或直接粘贴）</label>
              <button type="button" class="btn btn-ghost btn-sm" id="btn-fill-err-csv">填入含错示例 CSV</button>
            </div>
            <input type="file" id="payroll-file-input" accept=".csv,text/csv" style="margin-bottom:6px;font-size:12px;" />
            <textarea class="textarea mono" name="csv_text" id="payroll-csv-text" rows="5" required placeholder="employee_name,account_no,bank_name,amount,memo">${escapeHtml(SAMPLE_ERR_CSV)}</textarea>
          </div>
          <label style="display:flex;align-items:center;gap:8px;margin-bottom:12px;font-size:12px;"><input type="checkbox" name="allow_duplicate_file" /> 允许重复文件哈希上传（演示重传时勾选）</label>
          <button type="submit" class="btn btn-primary" style="width:100%;" ${!["MAKER", "CORP_ADMIN"].includes(ws.my_role) ? "disabled" : ""}>上传并执行逐行预检（不扣款）</button>
        </form>

        <div style="margin-top:16px;border-top:1px solid var(--border);padding-top:12px;">
          <div class="text-xs font-bold text-muted" style="margin-bottom:8px;">近期代发批次（点击查看明细）</div>
          ${batches.map((b) => `
            <div style="padding:10px;border:1px solid ${b.id === activeBatchId ? "var(--brand-blue)" : "var(--border)"};border-radius:10px;margin-bottom:8px;cursor:pointer;" data-pick-batch="${b.id}">
              <div style="display:flex;justify-content:space-between;align-items:center;">
                <strong class="text-sm">${escapeHtml(b.title)}</strong>
                ${statusPill(b.status, store.locale)}
              </div>
              <div class="text-xs text-muted" style="margin-top:3px;">${escapeHtml(b.batch_no)} · 共 ${b.total_rows} 行（错 ${b.error_rows}）· 总额 <span class="num font-semibold">${fmtMoney(b.total_amount_minor, b.currency, masked)}</span></div>
            </div>`).join("")}
        </div>
      </div>

      <!-- Batch Precheck & Inline Row Fixer -->
      <div class="card col-7">
        ${detail ? `
          <div class="card-header">
            <div>
              <h2 class="card-title">${escapeHtml(detail.batch.title)}</h2>
              <p class="card-subtitle mono">${escapeHtml(detail.batch.batch_no)} · 有效 ${detail.batch.valid_rows}/${detail.batch.total_rows} 行 · 错误 ${detail.batch.error_rows} 行 · 总额 ${fmtMoney(detail.batch.total_amount_minor, detail.batch.currency, masked, true)}</p>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              ${statusPill(detail.batch.status, store.locale)}
              ${detail.batch.status === "READY" && ["MAKER", "CORP_ADMIN"].includes(ws.my_role)
                ? `<button class="btn btn-primary btn-sm" id="btn-submit-batch">提交审批</button>` : ""}
              ${detail.batch.status === "PARTIAL_FAILED"
                ? `<button class="btn btn-warning btn-sm" id="btn-retry-failed">仅重试失败行</button>` : ""}
              ${["DRAFT", "PRECHECK_FAILED", "READY", "PENDING_APPROVAL", "REJECTED"].includes(detail.batch.status) && ["MAKER", "CORP_ADMIN"].includes(ws.my_role)
                ? `<button class="btn btn-ghost btn-sm" style="color:var(--error);" id="btn-cancel-batch">撤销批次</button>` : ""}
            </div>
          </div>

          ${detail.batch.error_rows > 0 ? `<div class="status-pill status-error" style="margin-bottom:12px;">预检发现 ${detail.batch.error_rows} 行错误（已标红），整批暂不可提交执行。点击错误行右侧「在线修正」。</div>` : ""}

          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>行号</th><th>收款员工</th><th>收款账号</th><th class="num">金额</th><th>预检 / 执行结果</th><th>操作</th></tr></thead>
              <tbody>
                ${detail.items.map((it) => `
                  <tr class="${it.validation_error ? "row-error" : it.exec_status === "SUCCESS" ? "row-success" : ""}">
                    <td class="mono">#${it.row_no}</td>
                    <td class="font-semibold">${escapeHtml(it.employee_name)}</td>
                    <td class="mono text-xs">${escapeHtml(it.account_no)}</td>
                    <td class="num font-bold">${it.validation_error ? escapeHtml(it.raw_amount_str) : fmtMoney(it.amount_minor, detail.batch.currency, masked)}</td>
                    <td class="text-xs">
                      ${it.validation_error
                        ? `<span style="color:var(--error);font-weight:600;">✖ ${escapeHtml(it.validation_error)}</span>`
                        : it.exec_status === "SUCCESS"
                          ? `<span style="color:var(--success);font-weight:600;">✓ 已成功 (${escapeHtml(it.exec_biz_no || "")})</span>`
                          : it.exec_status === "FAILED"
                            ? `<span style="color:var(--error);">✖ 失败: ${escapeHtml(it.exec_error || "")}</span>`
                            : `<span class="text-muted">✓ 预检通过</span>`}
                    </td>
                    <td>
                      ${!["COMPLETED", "PARTIAL_FAILED", "CANCELLED"].includes(detail.batch.status) && ["MAKER", "CORP_ADMIN"].includes(ws.my_role)
                        ? `<button class="btn btn-secondary btn-sm" data-fix-item="${it.id}">在线修正</button>` : "-"}
                    </td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>
        ` : `<div class="empty-state">请先上传工资单 CSV 或从左侧选择一个代发批次。</div>`}
      </div>
    </div>`;

  const renderApprovalsTab = (ws) => `
    <div class="card">
      <div class="card-header">
        <div><h2 class="card-title">多级审批工作台（经办人禁止自批）</h2><p class="card-subtitle">点击「逐笔复核」可核查薪资批次每一笔收款人与金额；金额超阈值需 L1 + L2 两级复核</p></div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>业务编号</th><th>申请标题</th><th>经办人</th><th class="num">金额</th><th>进度</th><th>状态</th><th>审批操作</th></tr></thead>
          <tbody>
            ${(ws.approvals || []).map((a) => `
              <tr>
                <td class="mono text-xs">${escapeHtml(a.biz_no)}</td>
                <td>
                  <div class="font-semibold">${escapeHtml(a.title)}</div>
                  <div class="text-xs text-muted">${escapeHtml(a.reason)}</div>
                  ${a.actions.length ? `<div class="text-xs" style="margin-top:3px;">轨迹: ${a.actions.map((x) => `L${x.level} ${x.approver_name} ${x.decision}`).join(" → ")}</div>` : ""}
                </td>
                <td class="text-sm">${escapeHtml(a.requester_name)}</td>
                <td class="num font-bold">${fmtMoney(a.amount_minor, a.currency, masked, true)}</td>
                <td class="mono text-xs">${a.current_level} / ${a.required_levels}</td>
                <td>${statusPill(a.status, store.locale)}</td>
                <td>
                  <div style="display:flex;gap:6px;flex-wrap:wrap;">
                    ${a.target_type === "CORP_PAYROLL" ? `<button class="btn btn-outline btn-sm" data-inspect-batch="${a.target_id}">逐笔复核</button>` : ""}
                    ${a.status === "PENDING" ? `
                      <button class="btn btn-success btn-sm" data-decide-apr="${a.id}" data-dec="APPROVE">通过</button>
                      <button class="btn btn-secondary btn-sm" data-decide-apr="${a.id}" data-dec="RETURN">退回修改</button>
                      <button class="btn btn-danger btn-sm" data-decide-apr="${a.id}" data-dec="REJECT">拒绝</button>
                    ` : "-"}
                  </div>
                </td>
              </tr>`).join("") || `<tr><td colspan="7" class="text-muted" style="text-align:center;">暂无企业审批单</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>`;

  const renderPaymentTab = (accs) => `
    <div class="card" style="max-width:640px;">
      <div class="card-header"><h2 class="card-title">发起企业对公单笔付款申请</h2></div>
      <form id="corp-single-pay-form">
        <div class="form-group"><label class="form-label">付款企业户</label><select class="select" name="from_account_id">${accs.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)} (${fmtMoney(a.available_balance_minor, a.currency, masked)})</option>`).join("")}</select></div>
        <div class="form-row">
          <div class="form-group"><label class="form-label">收款方户名</label><input class="input" name="to_name" value="极光新能源装备集团" required /></div>
          <div class="form-group"><label class="form-label">收款账号</label><input class="input mono" name="to_account_no" value="8800100000020001" required /></div>
        </div>
        <div class="form-row">
          <div class="form-group"><label class="form-label">金额 (CNY)（≥5万触发二级审批）</label><input class="input num" name="amount" type="number" step="0.01" value="60000" required /></div>
          <div class="form-group"><label class="form-label">用途附言</label><input class="input" name="memo" value="季度设备采购尾款" required /></div>
        </div>
        <button type="submit" class="btn btn-primary" style="width:100%;">提交对公付款审批</button>
      </form>
    </div>`;

  const renderMembersTab = (ws) => `
    <div class="card">
      <div class="card-header"><h2 class="card-title">企业成员与审批权限矩阵</h2></div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>姓名</th><th>用户名</th><th>企业角色</th><th class="num">单日审批/经办限额</th></tr></thead>
          <tbody>
            ${(ws.members || []).map((m) => `<tr><td class="font-semibold">${escapeHtml(m.full_name)}</td><td class="mono">${escapeHtml(m.username)}</td><td><span class="status-pill status-info">${escapeHtml(m.corp_role)}</span></td><td class="num font-bold">${fmtMoney(m.daily_limit_minor, "CNY", masked)}</td></tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>`;

  const renderCashflowTab = (ws) => `
    <div class="card">
      <div class="card-header">
        <div><h2 class="card-title">企业账户近期现金流与流水</h2><p class="card-subtitle">近期流入 +${fmtMoney(ws.cashflow.recent_inflow_minor, "CNY", masked)} · 近期流出 -${fmtMoney(ws.cashflow.recent_outflow_minor, "CNY", masked)}</p></div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>时间</th><th>业务编号</th><th>企业账户</th><th>对手方 / 备注</th><th class="num">金额</th><th class="num">余额</th></tr></thead>
          <tbody>
            ${(ws.cashflow.recent_entries || []).map((e) => `
              <tr>
                <td class="text-xs text-muted">${fmtDateTime(e.posted_at, store.locale)}</td>
                <td class="mono text-xs">${escapeHtml(e.biz_no)}</td>
                <td class="text-sm">${escapeHtml(e.account_alias)}</td>
                <td><strong>${escapeHtml(e.counterparty_name)}</strong> <span class="text-xs text-muted">${escapeHtml(e.memo)}</span></td>
                <td class="num font-bold" style="color:${e.direction === "CREDIT" ? "var(--success)" : "var(--text)"};">${e.direction === "CREDIT" ? "+" : "-"}${fmtMoney(e.amount_minor, e.currency, masked)}</td>
                <td class="num text-muted">${fmtMoney(e.balance_after_minor, e.currency, masked)}</td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>`;

  const wireEvents = (ws, accs, detail) => {
    container.querySelectorAll("[data-corp-tab]").forEach((b) => b.addEventListener("click", () => { tab = b.dataset.corpTab; loadAndDraw(); }));
    document.getElementById("corp-export-csv")?.addEventListener("click", async () => {
      await downloadWithAuth(`/api/v1/corp/${entId}/report/export`, `aurora_corp_${ws.enterprise.code}_report.csv`);
      showToast("企业对账报表 CSV 已导出", "success");
    });

    document.getElementById("btn-dl-payroll-tpl")?.addEventListener("click", async () => {
      await downloadWithAuth(`/api/v1/corp/${entId}/payroll/template`, "aurora_payroll_template.csv");
      showToast("工资单 CSV 模板已下载", "success");
    });
    document.getElementById("btn-fill-err-csv")?.addEventListener("click", () => {
      const ta = document.getElementById("payroll-csv-text");
      if (ta) ta.value = SAMPLE_ERR_CSV;
    });
    document.getElementById("payroll-file-input")?.addEventListener("change", (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => {
        const ta = document.getElementById("payroll-csv-text");
        if (ta) ta.value = String(reader.result || "");
      };
      reader.readAsText(f);
    });

    document.getElementById("payroll-upload-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const r = await api(`/api/v1/corp/${entId}/payroll/upload`, {
          method: "POST",
          body: {
            from_account_id: fd.get("from_account_id"),
            title: fd.get("title"),
            filename: fd.get("filename"),
            csv_text: fd.get("csv_text"),
            allow_duplicate_file: Boolean(fd.get("allow_duplicate_file")),
          },
        });
        activeBatchId = r.batch.id;
        showToast(r.batch.error_rows > 0 ? `预检完成：发现 ${r.batch.error_rows} 行错误，请修正后提交` : "预检全部通过！可提交审批", r.batch.error_rows > 0 ? "warning" : "success");
        loadAndDraw();
      } catch (err) { showToast(err.message, "error", 5000); }
    });

    container.querySelectorAll("[data-pick-batch]").forEach((el) => el.addEventListener("click", () => { activeBatchId = el.dataset.pickBatch; loadAndDraw(); }));

    container.querySelectorAll("[data-fix-item]").forEach((b) => {
      b.addEventListener("click", () => {
        const it = detail?.items?.find((x) => x.id === b.dataset.fixItem);
        if (!it) return;
        const m = openModal(`在线修正第 #${it.row_no} 行`, `
          <form id="fix-row-form">
            <div class="form-group"><label class="form-label">员工姓名</label><input class="input" name="employee_name" value="${escapeHtml(it.employee_name)}" required /></div>
            <div class="form-group"><label class="form-label">收款账号（≥8位纯数字，如 6228481000010001）</label><input class="input mono" name="account_no" value="${escapeHtml(it.account_no)}" required /></div>
            <div class="form-group"><label class="form-label">金额 (CNY)</label><input class="input num" name="raw_amount_str" value="${escapeHtml(it.raw_amount_str)}" required /></div>
            <div class="form-group"><label class="form-label">备注</label><input class="input" name="memo" value="${escapeHtml(it.memo)}" /></div>
            <button type="submit" class="btn btn-primary" style="width:100%;">保存修正并重新预检</button>
          </form>`);
        m.body.querySelector("#fix-row-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const fd = new FormData(e.target);
          await api(`/api/v1/corp/${entId}/payroll/${detail.batch.id}/items/${it.id}`, { method: "PATCH", body: Object.fromEntries(fd.entries()) });
          closeModal();
          showToast("已修正并完成重新预检", "success");
          loadAndDraw();
        });
      });
    });

    document.getElementById("btn-submit-batch")?.addEventListener("click", async () => {
      try {
        const r = await api(`/api/v1/corp/${entId}/payroll/${detail.batch.id}/submit`, { method: "POST" });
        showToast(`已提交 ${r.required_levels} 级审批！请切换至审批人账号复核`, "success", 4500);
        loadAndDraw();
      } catch (err) { showToast(err.message, "error"); }
    });
    document.getElementById("btn-cancel-batch")?.addEventListener("click", async () => {
      await api(`/api/v1/corp/${entId}/payroll/${detail.batch.id}/cancel`, { method: "POST" });
      showToast("批次已撤销", "info"); loadAndDraw();
    });
    document.getElementById("btn-retry-failed")?.addEventListener("click", async () => {
      const r = await api(`/api/v1/corp/${entId}/payroll/${detail.batch.id}/retry-failed`, { method: "POST" });
      showToast(`失败行重试完成：成功 ${r.executed_now_success} 笔（原成功行未重付）`, "success");
      loadAndDraw();
    });

    container.querySelectorAll("[data-inspect-batch]").forEach((b) => {
      b.addEventListener("click", async () => {
        const bd = await api(`/api/v1/corp/${entId}/payroll/${b.dataset.inspectBatch}`);
        openModal(`逐笔复核：${bd.batch.title}`, `
          <div class="text-sm text-muted" style="margin-bottom:10px;">批次 ${escapeHtml(bd.batch.batch_no)} · 共 ${bd.batch.total_rows} 笔 · 总额 <strong>${fmtMoney(bd.batch.total_amount_minor, bd.batch.currency, masked, true)}</strong></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>#</th><th>收款员工</th><th>收款账号</th><th class="num">金额</th><th>备注</th><th>执行状态</th></tr></thead>
              <tbody>
                ${bd.items.map((x) => `<tr><td>${x.row_no}</td><td>${escapeHtml(x.employee_name)}</td><td class="mono text-xs">${escapeHtml(x.account_no)}</td><td class="num font-bold">${fmtMoney(x.amount_minor, bd.batch.currency, masked)}</td><td class="text-xs">${escapeHtml(x.memo)}</td><td>${statusPill(x.exec_status, store.locale)}</td></tr>`).join("")}
              </tbody>
            </table>
          </div>`, { large: true });
      });
    });

    container.querySelectorAll("[data-decide-apr]").forEach((b) => {
      b.addEventListener("click", async () => {
        try {
          const r = await api(`/api/v1/corp/${entId}/approvals/${b.dataset.decideApr}/decide`, {
            method: "POST",
            body: { decision: b.dataset.dec, comment: b.dataset.dec === "APPROVE" ? "逐笔核验通过" : "退回或拒绝" },
          });
          showToast(`审批操作已执行：状态 ${r.status}`, "success");
          loadAndDraw();
        } catch (err) { showToast(err.message, "error", 5000); }
      });
    });

    document.getElementById("corp-single-pay-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const r = await api(`/api/v1/corp/${entId}/payments`, {
          method: "POST",
          body: {
            from_account_id: fd.get("from_account_id"),
            to_name: fd.get("to_name"), to_account_no: fd.get("to_account_no"),
            amount_minor: Math.round(Number(fd.get("amount")) * 100), memo: fd.get("memo"),
          },
        });
        showToast(`对公付款已提交 ${r.required_levels} 级审批（${r.biz_no}）`, "success");
        tab = "approvals"; loadAndDraw();
      } catch (err) { showToast(err.message, "error"); }
    });
  };

  await loadAndDraw();
}
