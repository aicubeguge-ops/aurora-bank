import { api } from "../api.js";
import { closeModal, openModal, renderBankCard, showToast, statusPill } from "../components.js";
import { escapeHtml, fmtDateTime, fmtMoney } from "../i18n.js";

const SKIN_META = [
  { id: "aurora_blue", name: "极光蓝 Aurora Blue" },
  { id: "obsidian_black", name: "曜石黑 Obsidian Black" },
  { id: "champagne_gold", name: "香槟金 Champagne Gold" },
  { id: "starlight_purple", name: "星空紫 Starlight Purple" },
  { id: "glacier_silver", name: "冰川银 Glacier Silver" },
  { id: "emerald_green", name: "翡翠绿 Emerald Green" },
];

export async function renderCardsView(container, ctx) {
  const { store } = ctx;
  const masked = store.amountMasked;

  let res = await api("/api/v1/cards");
  let cards = res.items || [];
  let accRes = await api("/api/v1/accounts");
  let accounts = (accRes.items || []).filter((a) => a.status === "ACTIVE");
  let activeId = cards[0]?.id || "";
  let revealedCard = null;

  const draw = async () => {
    const cur = cards.find((c) => c.id === activeId) || cards[0];
    if (cur) activeId = cur.id;
    let txns = [];
    if (cur) {
      try { txns = (await api(`/api/v1/cards/${cur.id}/transactions`)).items || []; } catch {}
    }

    const displayCard = (revealedCard && cur && revealedCard.id === cur.id) ? revealedCard : cur;

    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <h1 class="card-title" style="font-size:20px;">银行卡中心 · 6 款原创极光卡面</h1>
          <p class="card-subtitle">参考 Apple Wallet 交互：点击卡面 3D 翻面、实时换肤、脱敏查看、锁卡、挂失补卡及真实限额消费规则</p>
        </div>
        <button class="btn btn-primary" id="btn-apply-card">+ 申请新卡</button>
      </div>

      <div class="grid-12">
        <!-- Left Card Selector & 3D Card Showcase -->
        <div class="card col-5" style="display:flex;flex-direction:column;align-items:center;gap:16px;">
          <div style="width:100%;display:flex;gap:8px;overflow-x:auto;padding-bottom:4px;">
            ${cards.map((c) => `
              <button class="btn btn-sm ${c.id === activeId ? "btn-primary" : "btn-secondary"}" data-pick-card="${c.id}">
                ${escapeHtml(c.card_type)} · ${escapeHtml(c.masked_no.slice(-4))}
              </button>`).join("")}
          </div>

          ${displayCard ? `
            ${renderBankCard(displayCard, { revealed: Boolean(revealedCard && revealedCard.id === cur.id) })}
            <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:center;">
              <button class="btn btn-outline btn-sm" id="btn-reveal-card">${revealedCard && revealedCard.id === cur.id ? "重新脱敏隐藏" : "查看卡号与模拟CVV"}</button>
              ${cur.status === "INACTIVE" ? `<button class="btn btn-success btn-sm" id="btn-activate-card">立即激活</button>` : ""}
              ${cur.status === "ACTIVE" ? `<button class="btn btn-secondary btn-sm" id="btn-lock-card">一键锁卡</button>` : ""}
              ${cur.status === "LOCKED" ? `<button class="btn btn-success btn-sm" id="btn-unlock-card">解锁恢复</button>` : ""}
              ${cur.status !== "LOST" && cur.status !== "REPLACED" ? `<button class="btn btn-danger btn-sm" id="btn-lost-card">挂失并补卡</button>` : ""}
            </div>

            <div style="width:100%;border-top:1px solid var(--border);padding-top:14px;">
              <div class="text-xs font-bold text-muted" style="margin-bottom:8px;">实时切换 6 款原创卡面</div>
              <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;">
                ${SKIN_META.map((sk) => `
                  <button class="btn btn-sm ${cur.skin === sk.id ? "btn-primary" : "btn-outline"}" data-reskin="${sk.id}">${sk.name}</button>
                `).join("")}
              </div>
            </div>
          ` : `<div class="empty-state">您尚未持有银行卡，点击右上角立即申请。</div>`}
        </div>

        <!-- Right Controls + Simulated Spend + Spend History -->
        <div class="col-7" style="display:flex;flex-direction:column;gap:16px;">
          ${cur ? `
          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">安全开关与消费限额</h2>
                <p class="card-subtitle">关联账户：${escapeHtml(cur.account_alias)} · 可用 ${fmtMoney(cur.account_available_minor, cur.account_currency, masked)}</p>
              </div>
              ${statusPill(cur.status, store.locale)}
            </div>
            <form id="card-ctrl-form">
              <div class="form-row">
                <div class="form-group"><label class="form-label">单笔消费限额 (CNY)</label><input class="input num" name="single_limit" type="number" step="0.01" value="${(cur.single_limit_minor / 100).toFixed(2)}" /></div>
                <div class="form-group"><label class="form-label">单日消费限额 (CNY)</label><input class="input num" name="daily_limit" type="number" step="0.01" value="${(cur.daily_limit_minor / 100).toFixed(2)}" /></div>
              </div>
              <div style="display:flex;gap:18px;flex-wrap:wrap;margin:6px 0 14px;">
                <label style="display:flex;align-items:center;gap:6px;"><input type="checkbox" name="online_enabled" ${cur.online_enabled ? "checked" : ""} /> 网络支付</label>
                <label style="display:flex;align-items:center;gap:6px;"><input type="checkbox" name="intl_enabled" ${cur.intl_enabled ? "checked" : ""} /> 境外消费</label>
                <label style="display:flex;align-items:center;gap:6px;"><input type="checkbox" name="auto_debit_enabled" ${cur.auto_debit_enabled ? "checked" : ""} /> 自动扣款</label>
              </div>
              <button type="submit" class="btn btn-primary btn-sm">保存风控配置</button>
            </form>
          </div>

          <div class="card">
            <div class="card-header">
              <div>
                <h2 class="card-title">模拟刷卡消费（实时执行卡状态与限额规则）</h2>
                <p class="card-subtitle">锁卡、挂失、关停网付/境外或超额将真实拦截；成功则生成复式记账分录</p>
              </div>
            </div>
            <form id="card-spend-form">
              <div class="form-row">
                <div class="form-group"><label class="form-label">模拟商户名称</label><input class="input" name="merchant_name" value="星光精品咖啡" required /></div>
                <div class="form-group"><label class="form-label">消费金额 (CNY)</label><input class="input num" name="amount" type="number" step="0.01" value="80.00" required /></div>
              </div>
              <div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap;margin-bottom:12px;">
                <select class="select" name="category_code" style="width:160px;">
                  <option value="DINING">餐饮美食</option><option value="SHOPPING">服饰百货</option><option value="DIGITAL">数码电器</option><option value="TRAVEL">差旅酒店</option>
                </select>
                <label style="display:flex;align-items:center;gap:6px;"><input type="checkbox" name="is_online" /> 线上网付</label>
                <label style="display:flex;align-items:center;gap:6px;"><input type="checkbox" name="is_international" /> 境外交易</label>
              </div>
              <button type="submit" class="btn btn-primary">执行模拟消费</button>
            </form>
          </div>

          <div class="card">
            <div class="card-header"><h2 class="card-title">近期刷卡消费流水</h2></div>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>时间</th><th>商户</th><th>分类</th><th class="num">金额</th></tr></thead>
                <tbody>
                  ${txns.length === 0
                    ? `<tr><td colspan="4" class="text-muted" style="text-align:center;">暂无刷卡消费记录</td></tr>`
                    : txns.slice(0, 10).map((tx) => `
                      <tr>
                        <td class="text-xs text-muted">${fmtDateTime(tx.posted_at, store.locale)}</td>
                        <td><div class="font-semibold">${escapeHtml(tx.merchant)}</div><div class="mono text-xs text-muted">${escapeHtml(tx.biz_no)}</div></td>
                        <td><span class="status-pill status-neutral">${escapeHtml(tx.category_code)}</span></td>
                        <td class="num font-bold">-${fmtMoney(tx.amount_minor, tx.currency, masked)}</td>
                      </tr>`).join("")}
                </tbody>
              </table>
            </div>
          </div>` : ""}
        </div>
      </div>`;

    container.querySelectorAll("[data-card-flip]").forEach((el) => el.addEventListener("click", () => el.classList.toggle("flipped")));
    container.querySelectorAll("[data-pick-card]").forEach((b) => b.addEventListener("click", () => { activeId = b.dataset.pickCard; revealedCard = null; draw(); }));

    const reload = async () => { res = await api("/api/v1/cards"); cards = res.items || []; draw(); };

    document.getElementById("btn-reveal-card")?.addEventListener("click", async () => {
      if (revealedCard && revealedCard.id === cur.id) { revealedCard = null; draw(); return; }
      const r = await api(`/api/v1/cards/${cur.id}/reveal`);
      revealedCard = r.card;
      draw();
    });
    document.getElementById("btn-activate-card")?.addEventListener("click", async () => {
      await api(`/api/v1/cards/${cur.id}/activate`, { method: "POST" });
      showToast("银行卡已激活", "success"); reload();
    });
    document.getElementById("btn-lock-card")?.addEventListener("click", async () => {
      await api(`/api/v1/cards/${cur.id}/lock?lock=true`, { method: "POST" });
      showToast("已一键锁卡，所有消费均会被拦截", "warning"); reload();
    });
    document.getElementById("btn-unlock-card")?.addEventListener("click", async () => {
      await api(`/api/v1/cards/${cur.id}/lock?lock=false`, { method: "POST" });
      showToast("卡片已解锁恢复使用", "success"); reload();
    });
    document.getElementById("btn-lost-card")?.addEventListener("click", async () => {
      const r = await api(`/api/v1/cards/${cur.id}/report-lost?issue_replacement=true`, { method: "POST" });
      showToast(`原卡已永久挂失，已补发新卡 ${r.replacement_card?.masked_no || ""}（待激活）`, "warning", 4500);
      reload();
    });

    container.querySelectorAll("[data-reskin]").forEach((b) => {
      b.addEventListener("click", async () => {
        await api(`/api/v1/cards/${cur.id}`, { method: "PATCH", body: { skin: b.dataset.reskin } });
        showToast("卡面皮肤已切换", "success"); reload();
      });
    });

    document.getElementById("card-ctrl-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api(`/api/v1/cards/${cur.id}`, {
          method: "PATCH",
          body: {
            single_limit_minor: Math.round(Number(fd.get("single_limit")) * 100),
            daily_limit_minor: Math.round(Number(fd.get("daily_limit")) * 100),
            online_enabled: Boolean(fd.get("online_enabled")),
            intl_enabled: Boolean(fd.get("intl_enabled")),
            auto_debit_enabled: Boolean(fd.get("auto_debit_enabled")),
          },
        });
        showToast("卡片限额与安全开关已更新", "success"); reload();
      } catch (err) { showToast(err.message, "error"); }
    });

    document.getElementById("card-spend-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const r = await api(`/api/v1/cards/${cur.id}/simulate-spend`, {
          method: "POST",
          body: {
            merchant_name: fd.get("merchant_name"),
            amount_minor: Math.round(Number(fd.get("amount")) * 100),
            category_code: fd.get("category_code"),
            is_online: Boolean(fd.get("is_online")),
            is_international: Boolean(fd.get("is_international")),
          },
        });
        showToast(`消费成功 (${r.biz_no})${r.points_earned ? ` · 获赠 ${r.points_earned} 积分` : ""}`, "success");
        reload();
      } catch (err) { showToast(err.message, "error"); }
    });

    document.getElementById("btn-apply-card")?.addEventListener("click", () => {
      const m = openModal("申请新银行卡（模拟）", `
        <form id="apply-card-form">
          <div class="form-group"><label class="form-label">关联账户</label>
            <select class="select" name="account_id">${accounts.map((a) => `<option value="${a.id}">${escapeHtml(a.alias)} (${a.currency})</option>`).join("")}</select>
          </div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">卡片类型</label><select class="select" name="card_type"><option value="DEBIT">借记卡（即时核发待激活）</option><option value="CREDIT">信用卡（进运营审批队列）</option></select></div>
            <div class="form-group"><label class="form-label">选择卡面</label><select class="select" name="skin">${SKIN_META.map((s) => `<option value="${s.id}">${s.name}</option>`).join("")}</select></div>
          </div>
          <button type="submit" class="btn btn-primary" style="width:100%;">提交申卡</button>
        </form>`);
      m.body.querySelector("#apply-card-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fd = new FormData(e.target);
        try {
          const r = await api("/api/v1/cards/apply", { method: "POST", body: Object.fromEntries(fd.entries()) });
          closeModal();
          activeId = r.card.id;
          showToast(r.card.status === "PENDING" ? "信用卡申请已进入运营审批队列" : "借记卡已核发，请点击激活", "success");
          reload();
        } catch (err) { showToast(err.message, "error"); }
      });
    });
  };

  await draw();
}
