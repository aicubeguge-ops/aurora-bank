import { api, downloadWithAuth, genIdempotencyKey } from "../api.js";
import { closeModal, openModal, showReceiptModal, showToast, statusPill } from "../components.js";
import { escapeHtml, fmtDateTime, fmtMoney, t } from "../i18n.js";

export async function renderTransferView(container, ctx) {
  const { store } = ctx;
  const loc = store.locale;
  const isEn = loc === "en-US";
  const masked = store.amountMasked;

  const [accRes, payeeRes, histRes, schRes] = await Promise.all([
    api("/api/v1/accounts"),
    api("/api/v1/payees"),
    api("/api/v1/transfers"),
    api("/api/v1/scheduled-transfers"),
  ]);
  const accounts = (accRes.items || []).filter((a) => a.status === "ACTIVE" && a.account_type !== "CREDIT_CARD");
  let payees = payeeRes.items || [];
  let transfers = histRes.items || [];
  let schedules = schRes.items || [];

  // Preserve non-sensitive form state when stepping back!
  const pre = store.transferPrefill || {};
  store.transferPrefill = null;
  let activeTab = "single"; // single | scheduled | payees | history
  let step = 1; // 1 = form, 2 = quote & confirm, 3 = result
  let formState = {
    from_account_id: accounts[0]?.id || "",
    transfer_type: pre.transfer_type || "INTERNAL",
    to_account_id: "",
    to_account_no: pre.to_account_no || (payees[0]?.account_no || ""),
    to_name: pre.to_name || (payees[0]?.name || ""),
    to_bank_name: pre.to_bank_name || (payees[0]?.bank_name || "极光银行 Aurora Bank"),
    amount: "128.35",
    fee_override: "",
    memo: pre.memo || "",
    interbank_sim_mode: "NORMAL",
    verify_code: "",
  };
  let currentQuote = null;
  let idempKey = genIdempotencyKey("trf");
  let lastOrder = null;

  const draw = () => {
    const fromAcc = accounts.find((a) => a.id === formState.from_account_id) || accounts[0];

    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <h1 class="card-title" style="font-size:20px;">${isEn ? "Transfers & Multi-Currency FX" : "转账汇款与结售汇"}</h1>
          <p class="card-subtitle">${isEn ? "Transparent Wise-style fee & arrival preview · Idempotent ledger execution" : "支持本人互转、行内、模拟跨行、外币锁价换汇与预约转账 · 付款前透明核对费用与到账金额"}</p>
        </div>
        <div class="tabs">
          <button class="tab-btn ${activeTab === "single" ? "active" : ""}" data-trf-tab="single">${isEn ? "Send Money" : "单笔/外币转账"}</button>
          <button class="tab-btn ${activeTab === "scheduled" ? "active" : ""}" data-trf-tab="scheduled">${isEn ? "Scheduled" : "预约/周期转账"}</button>
          <button class="tab-btn ${activeTab === "payees" ? "active" : ""}" data-trf-tab="payees">${isEn ? "Payees" : "收款人名册"}</button>
          <button class="tab-btn ${activeTab === "history" ? "active" : ""}" data-trf-tab="history">${isEn ? "History & Lookup" : "转账记录/查结果"}</button>
        </div>
      </div>

      ${activeTab === "single" ? renderSingleWizard(fromAcc) : ""}
      ${activeTab === "scheduled" ? renderScheduledPane() : ""}
      ${activeTab === "payees" ? renderPayeesPane() : ""}
      ${activeTab === "history" ? renderHistoryPane() : ""}
    `;

    wireEvents();
  };

  const renderSingleWizard = (fromAcc) => {
    if (step === 1) {
      return `
      <div class="grid-12">
        <div class="card col-7">
          <div class="card-header">
            <h2 class="card-title">1. ${isEn ? "Transfer Details" : "填写付款信息"}</h2>
            <span class="status-pill status-info">步骤 1 / 3</span>
          </div>

          ${payees.length ? `
          <div style="margin-bottom:14px;">
            <div class="text-xs font-bold text-muted" style="margin-bottom:6px;">${t("favoritePayees", loc)}</div>
            <div class="payee-strip">
              ${payees.map((p) => `
                <button type="button" class="payee-chip" data-fill-payee="${escapeHtml(p.id)}" style="${formState.to_account_no === p.account_no ? "border-color:var(--brand-blue);background:var(--info-bg);" : ""}">
                  <span class="avatar-circle" style="background:#2457F5;">${escapeHtml(p.name.slice(0, 1))}</span>
                  <div style="text-align:left;"><div class="text-sm font-semibold">${escapeHtml(p.name)}</div><div class="mono text-xs text-muted">${escapeHtml(p.account_no_masked)}</div></div>
                </button>`).join("")}
            </div>
          </div>` : ""}

          <form id="trf-step1-form">
            <div class="form-row">
              <div class="form-group">
                <label class="form-label">${isEn ? "Transfer Type" : "转账类型"}</label>
                <select class="select" name="transfer_type" id="trf-type-sel">
                  <option value="INTERNAL" ${formState.transfer_type === "INTERNAL" ? "selected" : ""}>行内转账（实时·免手续费）</option>
                  <option value="SELF" ${formState.transfer_type === "SELF" ? "selected" : ""}>本人账户互转（不计入收支）</option>
                  <option value="FX" ${formState.transfer_type === "FX" ? "selected" : ""}>外币锁价换汇（USD/HKD ↔ CNY）</option>
                  <option value="INTERBANK" ${formState.transfer_type === "INTERBANK" ? "selected" : ""}>模拟跨行汇款（手续费 1.00 元）</option>
                </select>
              </div>
              <div class="form-group">
                <label class="form-label">${isEn ? "From Account" : "付款账户"}</label>
                <select class="select" name="from_account_id" id="trf-from-sel">
                  ${accounts.map((a) => `<option value="${a.id}" ${a.id === formState.from_account_id ? "selected" : ""}>${escapeHtml(a.alias)} (${a.currency} · 可用 ${fmtMoney(a.available_balance_minor, a.currency, masked)})</option>`).join("")}
                </select>
              </div>
            </div>

            ${(formState.transfer_type === "SELF" || formState.transfer_type === "FX") ? `
            <div class="form-group">
              <label class="form-label">${isEn ? "My Target Account" : "本人收款账户"}</label>
              <select class="select" name="to_account_id">
                ${accounts.filter((a) => a.id !== formState.from_account_id).map((a) => `<option value="${a.id}" ${a.id === formState.to_account_id ? "selected" : ""}>${escapeHtml(a.alias)} (${a.currency} · ${escapeHtml(a.account_no_masked)})</option>`).join("")}
              </select>
            </div>` : `
            <div class="form-row">
              <div class="form-group"><label class="form-label">${isEn ? "Recipient Name" : "收款人户名"}</label><input class="input" name="to_name" value="${escapeHtml(formState.to_name)}" required placeholder="例如：陈明远 (Bob)" /></div>
              <div class="form-group"><label class="form-label">${isEn ? "Recipient Account No" : "收款账号"}</label><input class="input mono" name="to_account_no" value="${escapeHtml(formState.to_account_no)}" required placeholder="6228480020000001" /></div>
            </div>
            <div class="form-group"><label class="form-label">收款银行</label><input class="input" name="to_bank_name" value="${escapeHtml(formState.to_bank_name)}" /></div>
            `}

            <div class="form-row">
              <div class="form-group">
                <label class="form-label">${isEn ? `Amount (${fromAcc?.currency || "CNY"})` : `转账金额 (${fromAcc?.currency || "CNY"})`}</label>
                <input class="input num" style="font-size:20px;font-weight:700;" name="amount" type="number" step="0.01" min="0.01" value="${escapeHtml(formState.amount)}" required />
              </div>
              <div class="form-group">
                <label class="form-label">${isEn ? "Memo" : "附言备注"}</label>
                <input class="input" name="memo" value="${escapeHtml(formState.memo)}" placeholder="选填：款项用途" />
              </div>
            </div>

            ${formState.transfer_type === "INTERBANK" ? `
            <div class="form-group">
              <label class="form-label">模拟跨行清算行为（沙盒演示）</label>
              <select class="select" name="interbank_sim_mode">
                <option value="NORMAL" ${formState.interbank_sim_mode === "NORMAL" ? "selected" : ""}>正常清算成功 (NORMAL)</option>
                <option value="DELAY" ${formState.interbank_sim_mode === "DELAY" ? "selected" : ""}>模拟延迟清算 (DELAY)</option>
                <option value="RETURN" ${formState.interbank_sim_mode === "RETURN" ? "selected" : ""}>模拟他行退票自动退回 (RETURN)</option>
                <option value="FAIL" ${formState.interbank_sim_mode === "FAIL" ? "selected" : ""}>模拟收款行拒收失败 (FAIL·不扣款)</option>
              </select>
            </div>` : ""}

            <button type="submit" class="btn btn-primary btn-lg" style="width:100%;" id="btn-trf-quote">${t("nextStep", loc)} →</button>
          </form>
        </div>

        <div class="card col-5">
          <div class="card-header"><h2 class="card-title">透明费用与账务保障</h2></div>
          <div class="wise-breakdown">
            <div class="wise-row"><span class="text-muted">行内与本人互转</span><span class="status-pill status-success">¥0.00 免费</span></div>
            <div class="wise-row"><span class="text-muted">模拟跨行转账</span><span class="num font-semibold">¥1.00 / 笔</span></div>
            <div class="wise-row"><span class="text-muted">外币换汇牌价</span><span>锁价 5 分钟 · 回单永久保留快照</span></div>
            <div class="wise-row"><span class="text-muted">防重放保护</span><span class="mono text-xs">Idempotency-Key 自动绑定</span></div>
          </div>
          <p class="text-xs text-muted" style="margin-top:12px;">返回上一步将自动保留您输入的非敏感表单信息；变更付款要素后系统将要求重新获取报价并复核。</p>
        </div>
      </div>`;
    }

    if (step === 2 && currentQuote) {
      const q = currentQuote;
      return `
      <div class="grid-12">
        <div class="card col-8">
          <div class="card-header">
            <div>
              <h2 class="card-title">2. ${isEn ? "Review Quote & Verify" : "核对付款总额、费用与到账金额"}</h2>
              <p class="card-subtitle">${t("sandboxNotice", loc)} · 服务端将在提交时二次校验余额与限额</p>
            </div>
            <span class="status-pill status-warning">步骤 2 / 3 · 确认页</span>
          </div>

          <div class="wise-breakdown" style="margin-bottom:16px;">
            <div class="wise-row"><span class="text-muted">${t("payer", loc)}</span><strong>${escapeHtml(q.from_account_alias)} (${escapeHtml(q.from_account_masked)})</strong></div>
            <div class="wise-row"><span class="text-muted">${t("payee", loc)}</span><strong>${escapeHtml(q.to_name)} (${escapeHtml(q.to_account_masked)})</strong></div>
            <div class="wise-row"><span class="text-muted">${t("principal", loc)}</span><span class="num font-semibold">${fmtMoney(q.source_amount_minor, q.source_currency, masked, true)}</span></div>
            <div class="wise-row"><span class="text-muted">${t("fee", loc)}</span><span class="num font-semibold">${fmtMoney(q.fee_minor, q.source_currency, masked, true)}</span></div>
            <div class="wise-row total"><span>${t("totalDebit", loc)}</span><span class="num" style="color:var(--error);">${fmtMoney(q.total_debit_minor, q.source_currency, masked, true)}</span></div>
            <div class="wise-row"><span class="text-muted">${t("fxRate", loc)}</span><span class="mono">1 ${q.source_currency} = ${escapeHtml(q.fx_rate_str)} ${q.target_currency}</span></div>
            <div class="wise-row total"><span>${t("netCredit", loc)}</span><span class="num" style="color:var(--success);font-size:18px;">${fmtMoney(q.target_amount_minor, q.target_currency, masked, true)}</span></div>
            <div class="wise-row"><span class="text-muted">预计到账 / 生效时间</span><span>${escapeHtml(q.eta_text)} · ${fmtDateTime(q.effective_time, loc)}</span></div>
          </div>

          ${!q.sufficient_funds ? `<div class="status-pill status-error" style="margin-bottom:12px;">可用余额不足（当前可用 ${fmtMoney(q.from_available_minor, q.source_currency, masked, true)}），请返回调整金额</div>` : ""}

          <div class="form-row" style="align-items:end;margin-bottom:16px;">
            <div class="form-group" style="margin-bottom:0;">
              <label class="form-label">模拟交易验证码（可选·绑定本笔交易要素）</label>
              <input class="input mono" id="trf-otp-input" value="${escapeHtml(formState.verify_code)}" placeholder="点击右侧发送模拟短信验证码" />
            </div>
            <button type="button" class="btn btn-secondary" id="btn-trf-send-otp">获取绑定验证码</button>
          </div>

          <div style="display:flex;gap:12px;flex-wrap:wrap;">
            <button type="button" class="btn btn-outline btn-lg" id="btn-trf-back">← ${t("backStep", loc)}</button>
            <button type="button" class="btn btn-primary btn-lg" style="flex:1;" id="btn-trf-submit" ${!q.sufficient_funds ? "disabled" : ""}>${t("confirmPay", loc)}</button>
          </div>
        </div>
      </div>`;
    }

    // Step 3: Result + Receipt
    const o = lastOrder;
    return `
      <div class="card" style="max-width:680px;margin:0 auto;">
        <div style="text-align:center;padding:12px 0 18px;">
          ${statusPill(o?.status || "SUCCESS", loc)}
          <h2 style="margin:10px 0 4px;">${o?.status === "SUCCESS" ? (isEn ? "Transfer Completed" : "转账已过账成功") : (o?.failure_reason || "交易已提交")}</h2>
          <div class="num font-bold" style="font-size:32px;color:var(--brand-blue);margin:6px 0;">
            ${fmtMoney(o?.target_amount_minor || 0, o?.target_currency || "CNY", masked, true)}
          </div>
          <div class="mono text-sm text-muted">${t("bizNo", loc)}: <strong id="trf-result-bizno">${escapeHtml(o?.biz_no || "")}</strong></div>
        </div>
        <div class="wise-breakdown" style="margin-bottom:16px;">
          <div class="wise-row"><span class="text-muted">${t("payer", loc)}</span><span>${escapeHtml(o?.from_account_alias)} (${escapeHtml(o?.from_account_masked)})</span></div>
          <div class="wise-row"><span class="text-muted">${t("payee", loc)}</span><span>${escapeHtml(o?.to_name)} (${escapeHtml(o?.to_account_masked)})</span></div>
          <div class="wise-row"><span class="text-muted">${t("fee", loc)}</span><span class="num">${fmtMoney(o?.fee_minor || 0, o?.source_currency || "CNY", masked, true)}</span></div>
          <div class="wise-row"><span class="text-muted">${t("fxRate", loc)}</span><span class="mono">1 ${o?.source_currency} = ${escapeHtml(o?.fx_rate_str || "1.000000")} ${o?.target_currency}</span></div>
          <div class="wise-row"><span class="text-muted">账务凭证号</span><span class="mono">${escapeHtml(o?.journal_id || "-")}</span></div>
        </div>
        <div style="display:flex;gap:10px;justify-content:center;flex-wrap:wrap;">
          ${o?.journal_id ? `<button class="btn btn-primary" id="btn-step3-pdf">${t("downloadPdf", loc)}</button>` : ""}
          <button class="btn btn-secondary" id="btn-step3-new">${isEn ? "New Transfer" : "再转一笔"}</button>
          <button class="btn btn-outline" id="btn-step3-hist">${isEn ? "View History" : "查看转账记录"}</button>
        </div>
      </div>`;
  };

  const renderScheduledPane = () => `
    <div class="grid-12">
      <div class="card col-5">
        <div class="card-header"><h2 class="card-title">新建预约 / 周期转账</h2></div>
        <form id="sch-create-form">
          <div class="form-group"><label class="form-label">付款账户</label>
            <select class="select" name="from_account_id">${accounts.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)} (${a.currency})</option>`).join("")}</select>
          </div>
          <div class="form-group"><label class="form-label">收款账号</label><input class="input mono" name="to_external_account" value="${escapeHtml(payees[0]?.account_no || "6228480020000001")}" required /></div>
          <div class="form-group"><label class="form-label">收款人姓名</label><input class="input" name="to_external_name" value="${escapeHtml(payees[0]?.name || "陈明远 (Bob)")}" required /></div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">金额 (CNY)</label><input class="input num" name="amount" type="number" step="0.01" value="500" required /></div>
            <div class="form-group"><label class="form-label">周期频率</label>
              <select class="select" name="frequency"><option value="ONCE">单次预约 ONCE</option><option value="WEEKLY">每周 WEEKLY</option><option value="MONTHLY">每月 MONTHLY</option></select>
            </div>
          </div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">首次执行日期</label><input class="input" type="date" name="run_date" value="2026-12-20" required /></div>
            <div class="form-group"><label class="form-label">总期数</label><input class="input num" type="number" name="total_periods" value="3" min="1" max="36" required /></div>
          </div>
          <div class="form-group"><label class="form-label">附言</label><input class="input" name="memo" value="定期自动转账计划" /></div>
          <button type="submit" class="btn btn-primary" style="width:100%;">创建预约计划</button>
        </form>
      </div>
      <div class="card col-7">
        <div class="card-header">
          <h2 class="card-title">我的预约与周期任务</h2>
          <button class="btn btn-secondary btn-sm" id="btn-trigger-sch">手动触发到期任务（防重验证）</button>
        </div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>收款人</th><th class="num">金额</th><th>频率/进度</th><th>下次执行</th><th>状态</th><th>操作</th></tr></thead>
            <tbody>
              ${schedules.map((s) => `
                <tr>
                  <td><div class="font-semibold">${escapeHtml(s.to_external_name || "内部账户")}</div><div class="text-xs text-muted">${escapeHtml(s.memo)}</div></td>
                  <td class="num font-bold">${fmtMoney(s.amount_minor, s.currency, masked)}</td>
                  <td class="text-xs">${s.frequency} (${s.executed_periods}/${s.total_periods})</td>
                  <td class="text-xs">${fmtDateTime(s.next_run_at, loc)}</td>
                  <td>${statusPill(s.status, loc)}</td>
                  <td>${s.status === "ACTIVE" ? `<button class="btn btn-ghost btn-sm" style="color:var(--error);" data-cancel-sch="${s.id}">取消</button>` : "-"}</td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>`;

  const renderPayeesPane = () => `
    <div class="grid-12">
      <div class="card col-5">
        <div class="card-header"><h2 class="card-title">新增常用收款人</h2></div>
        <form id="payee-add-form">
          <div class="form-group"><label class="form-label">收款人姓名</label><input class="input" name="name" required /></div>
          <div class="form-group"><label class="form-label">收款账号</label><input class="input mono" name="account_no" required /></div>
          <div class="form-group"><label class="form-label">收款银行</label><input class="input" name="bank_name" value="极光银行 Aurora Bank" /></div>
          <label style="display:flex;align-items:center;gap:8px;margin-bottom:12px;"><input type="checkbox" name="is_favorite" checked /> 设为首页常用收款人（2次点击直达）</label>
          <button type="submit" class="btn btn-primary" style="width:100%;">保存收款人</button>
        </form>
      </div>
      <div class="card col-7">
        <div class="card-header"><h2 class="card-title">收款人名册（${payees.length}）</h2></div>
        <div class="table-wrap">
          <table class="data-table">
            <thead><tr><th>姓名</th><th>银行与账号</th><th>常用</th><th>操作</th></tr></thead>
            <tbody>
              ${payees.map((p) => `
                <tr>
                  <td class="font-semibold">${escapeHtml(p.name)}</td>
                  <td><div>${escapeHtml(p.bank_name)}</div><div class="mono text-xs text-muted">${escapeHtml(p.account_no)}</div></td>
                  <td>${p.is_favorite ? "★" : "-"}</td>
                  <td>
                    <button class="btn btn-primary btn-sm" data-quick-send-payee="${p.id}">立即转账</button>
                    <button class="btn btn-ghost btn-sm" style="color:var(--error);" data-del-payee="${p.id}">删除</button>
                  </td>
                </tr>`).join("")}
            </tbody>
          </table>
        </div>
      </div>
    </div>`;

  const renderHistoryPane = () => `
    <div class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">${isEn ? "Transfer History & Status Lookup" : "转账记录与按业务编号查结果"}</h2>
          <p class="card-subtitle">${isEn ? "Look up any transfer by Business Reference to verify final ledger status and download PDF receipts." : "超时显示「结果确认中」时，可通过原业务编号精准核对唯一入账结果与下载 PDF 回单"}</p>
        </div>
        <div style="display:flex;gap:8px;">
          <input class="input mono" id="biz-lookup-input" placeholder="${isEn ? "Enter Biz Ref (e.g. TRF...)" : "输入业务编号如 TRF..."}" style="width:220px;" />
          <button class="btn btn-secondary" id="btn-biz-lookup">${isEn ? "Lookup" : "查结果 / 回单"}</button>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr>
            <th>${isEn ? "Time" : "时间"}</th>
            <th>${t("bizNo", loc)}</th>
            <th>${isEn ? "Type" : "类型"}</th>
            <th>${t("payee", loc)}</th>
            <th class="num">${t("principal", loc)}</th>
            <th class="num">${t("fee", loc)}</th>
            <th class="num">${t("netCredit", loc)}</th>
            <th>${isEn ? "Status" : "状态"}</th>
            <th>${isEn ? "Receipt" : "回单"}</th>
          </tr></thead>
          <tbody>
            ${transfers.map((o) => `
              <tr>
                <td class="text-xs text-muted">${fmtDateTime(o.executed_at || o.created_at, loc)}</td>
                <td class="mono text-xs font-semibold">${escapeHtml(o.biz_no)}</td>
                <td><span class="status-pill status-neutral">${escapeHtml(o.transfer_type)}</span></td>
                <td>${escapeHtml(o.to_name)}</td>
                <td class="num">${fmtMoney(o.source_amount_minor, o.source_currency, masked)}</td>
                <td class="num text-muted">${fmtMoney(o.fee_minor, o.source_currency, masked)}</td>
                <td class="num font-bold">${fmtMoney(o.target_amount_minor, o.target_currency, masked, true)}</td>
                <td>${statusPill(o.status, loc)}</td>
                <td><button class="btn btn-outline btn-sm" data-open-rcpt="${escapeHtml(o.biz_no)}">${isEn ? "Receipt / PDF" : "回单 / PDF"}</button></td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>`;

  const wireEvents = () => {
    container.querySelectorAll("[data-trf-tab]").forEach((b) => {
      b.addEventListener("click", () => { activeTab = b.dataset.trfTab; draw(); });
    });

    container.querySelectorAll("[data-fill-payee]").forEach((b) => {
      b.addEventListener("click", () => {
        const p = payees.find((x) => x.id === b.dataset.fillPayee);
        if (!p) return;
        formState.to_account_no = p.account_no;
        formState.to_name = p.name;
        formState.to_bank_name = p.bank_name;
        formState.transfer_type = p.is_internal ? "INTERNAL" : "INTERBANK";
        draw();
      });
    });

    document.getElementById("trf-type-sel")?.addEventListener("change", (e) => {
      formState.transfer_type = e.target.value;
      if (formState.transfer_type === "FX") {
        const usd = accounts.find((a) => a.currency !== "CNY");
        const cny = accounts.find((a) => a.currency === "CNY");
        if (usd && cny) { formState.from_account_id = usd.id; formState.to_account_id = cny.id; }
      }
      draw();
    });
    document.getElementById("trf-from-sel")?.addEventListener("change", (e) => {
      formState.from_account_id = e.target.value;
      draw();
    });

    document.getElementById("trf-step1-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      formState.from_account_id = fd.get("from_account_id");
      formState.transfer_type = fd.get("transfer_type");
      formState.to_account_id = fd.get("to_account_id") || "";
      formState.to_account_no = fd.get("to_account_no") || "";
      formState.to_name = fd.get("to_name") || "";
      formState.to_bank_name = fd.get("to_bank_name") || "极光银行 Aurora Bank";
      formState.amount = fd.get("amount");
      formState.memo = fd.get("memo") || "";
      formState.interbank_sim_mode = fd.get("interbank_sim_mode") || "NORMAL";
      formState.verify_code = "";

      const amount_minor = Math.round(Number(formState.amount) * 100);
      if (!amount_minor || amount_minor <= 0) return showToast("请输入大于 0 的有效金额", "error");

      try {
        currentQuote = await api("/api/v1/transfers/quote", {
          method: "POST",
          body: {
            from_account_id: formState.from_account_id,
            to_account_id: formState.to_account_id || null,
            to_account_no: formState.to_account_no || null,
            to_name: formState.to_name || null,
            to_bank_name: formState.to_bank_name,
            transfer_type: formState.transfer_type,
            amount_minor,
            memo: formState.memo,
          },
        });
        idempKey = genIdempotencyKey("trf");
        step = 2;
        draw();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("btn-trf-back")?.addEventListener("click", () => { step = 1; currentQuote = null; draw(); });

    document.getElementById("btn-trf-send-otp")?.addEventListener("click", async () => {
      try {
        const targetAcc = accounts.find((a) => a.id === formState.to_account_id);
        const r = await api("/api/v1/transfers/send-verify", {
          method: "POST",
          body: {
            from_account_id: formState.from_account_id,
            to_account_no: targetAcc ? targetAcc.account_no : formState.to_account_no,
            amount_minor: currentQuote.source_amount_minor,
            target_currency: currentQuote.target_currency,
          },
        });
        if (r.dev_code_hint) {
          formState.verify_code = r.dev_code_hint;
          const inp = document.getElementById("trf-otp-input");
          if (inp) inp.value = r.dev_code_hint;
        }
        showToast(`绑定交易验证码已发至模拟收件箱：${r.dev_code_hint || "请查收"}`, "success");
      } catch (err) { showToast(err.message, "error"); }
    });

    document.getElementById("btn-trf-submit")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "服务端核验并记账中...";
      const otpVal = document.getElementById("trf-otp-input")?.value?.trim() || null;
      try {
        const res = await api("/api/v1/transfers", {
          method: "POST",
          headers: { "Idempotency-Key": idempKey },
          body: {
            from_account_id: formState.from_account_id,
            to_account_id: formState.to_account_id || null,
            to_account_no: formState.to_account_no || null,
            to_name: currentQuote.to_name,
            to_bank_name: formState.to_bank_name,
            transfer_type: formState.transfer_type,
            amount_minor: currentQuote.source_amount_minor,
            fee_minor: currentQuote.fee_minor,
            fx_quote_id: currentQuote.fx_quote_id,
            memo: formState.memo,
            interbank_sim_mode: formState.interbank_sim_mode,
            verify_code: otpVal,
          },
        });
        lastOrder = res.order;
        transfers = (await api("/api/v1/transfers")).items || [];
        step = 3;
        showToast(`转账已提交：${lastOrder.biz_no}`, "success");
        draw();
      } catch (err) {
        btn.disabled = false;
        btn.textContent = t("confirmPay", loc);
        showToast(err.message, "error", 5000);
      }
    });

    document.getElementById("btn-step3-pdf")?.addEventListener("click", async () => {
      if (!lastOrder) return;
      await downloadWithAuth(`/api/v1/receipts/${encodeURIComponent(lastOrder.biz_no)}/pdf?locale=${loc}`, `aurora_receipt_${lastOrder.biz_no}.pdf`);
      showToast("PDF 电子回单已下载", "success");
    });
    document.getElementById("btn-step3-new")?.addEventListener("click", () => { step = 1; currentQuote = null; lastOrder = null; draw(); });
    document.getElementById("btn-step3-hist")?.addEventListener("click", () => { activeTab = "history"; step = 1; draw(); });

    // Scheduled transfers events
    document.getElementById("sch-create-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api("/api/v1/scheduled-transfers", {
          method: "POST",
          body: {
            from_account_id: fd.get("from_account_id"),
            to_external_account: fd.get("to_external_account"),
            to_external_name: fd.get("to_external_name"),
            amount_minor: Math.round(Number(fd.get("amount")) * 100),
            frequency: fd.get("frequency"),
            next_run_at: `${fd.get("run_date")}T09:00:00Z`,
            total_periods: Number(fd.get("total_periods")),
            memo: fd.get("memo"),
          },
        });
        schedules = (await api("/api/v1/scheduled-transfers")).items || [];
        showToast("预约转账计划已创建", "success");
        draw();
      } catch (err) { showToast(err.message, "error"); }
    });
    document.getElementById("btn-trigger-sch")?.addEventListener("click", async () => {
      const r = await api("/api/v1/scheduled-transfers/trigger", { method: "POST" });
      schedules = (await api("/api/v1/scheduled-transfers")).items || [];
      showToast(`已检查到期任务：执行 ${r.executed.length} 笔，跳过 ${r.skipped.length} 笔`, "info");
      draw();
    });
    container.querySelectorAll("[data-cancel-sch]").forEach((b) => {
      b.addEventListener("click", async () => {
        await api(`/api/v1/scheduled-transfers/${b.dataset.cancelSch}/cancel`, { method: "POST" });
        schedules = (await api("/api/v1/scheduled-transfers")).items || [];
        showToast("预约已取消", "info"); draw();
      });
    });

    // Payees CRUD
    document.getElementById("payee-add-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      await api("/api/v1/payees", {
        method: "POST",
        body: {
          name: fd.get("name"), account_no: fd.get("account_no"), bank_name: fd.get("bank_name"),
          is_internal: String(fd.get("bank_name")).includes("极光") || String(fd.get("bank_name")).toLowerCase().includes("aurora"),
          is_favorite: Boolean(fd.get("is_favorite")),
        },
      });
      payees = (await api("/api/v1/payees")).items || [];
      showToast("收款人已保存", "success"); draw();
    });
    container.querySelectorAll("[data-quick-send-payee]").forEach((b) => {
      b.addEventListener("click", () => {
        const p = payees.find((x) => x.id === b.dataset.quickSendPayee);
        if (!p) return;
        formState.to_account_no = p.account_no;
        formState.to_name = p.name;
        formState.to_bank_name = p.bank_name;
        formState.transfer_type = p.is_internal ? "INTERNAL" : "INTERBANK";
        activeTab = "single"; step = 1; draw();
      });
    });
    container.querySelectorAll("[data-del-payee]").forEach((b) => {
      b.addEventListener("click", async () => {
        await api(`/api/v1/payees/${b.dataset.delPayee}`, { method: "DELETE" });
        payees = (await api("/api/v1/payees")).items || [];
        showToast("已删除收款人", "info"); draw();
      });
    });

    // History lookup & receipt modal
    container.querySelectorAll("[data-open-rcpt]").forEach((b) => {
      b.addEventListener("click", () => showReceiptModal(b.dataset.openRcpt, loc, masked));
    });
    document.getElementById("btn-biz-lookup")?.addEventListener("click", () => {
      const code = document.getElementById("biz-lookup-input")?.value?.trim();
      if (!code) return showToast("请输入业务编号", "warning");
      showReceiptModal(code, loc, masked);
    });
  };

  draw();
}
