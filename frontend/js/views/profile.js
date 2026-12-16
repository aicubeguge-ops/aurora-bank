import { api, setToken } from "../api.js";
import { showToast, statusPill } from "../components.js";
import { escapeHtml, fmtDateTime } from "../i18n.js";

export async function renderProfileView(container, ctx) {
  const { store, navigate, renderApp } = ctx;

  const loadAndDraw = async () => {
    const [meRes, sessRes, histRes, closureRes] = await Promise.all([
      api("/api/v1/auth/me"),
      api("/api/v1/auth/sessions"),
      api("/api/v1/auth/login-history"),
      api("/api/v1/auth/closure-check"),
    ]);
    const u = meRes.user;
    store.user = u;

    container.innerHTML = `
      <div class="card-header" style="margin-bottom:16px;">
        <div>
          <h1 class="card-title" style="font-size:20px;">个人资料与账户安全中心</h1>
          <p class="card-subtitle">资料编辑、模拟身份认证、双因素验证 (2FA)、活跃设备会话撤销、登录历史与销户前置检查</p>
        </div>
      </div>

      <div class="grid-12">
        <!-- Profile & 2FA -->
        <div class="card col-6">
          <div class="card-header">
            <div style="display:flex;align-items:center;gap:12px;">
              <div class="avatar-circle" style="width:46px;height:46px;font-size:17px;background:${escapeHtml(u.avatar_color)};">${escapeHtml(u.avatar_initials)}</div>
              <div>
                <h2 class="card-title">${escapeHtml(u.full_name)}</h2>
                <div class="text-xs text-muted">${escapeHtml(u.username)} · ${escapeHtml(u.email_masked)} · ${escapeHtml(u.role)}</div>
              </div>
            </div>
            ${statusPill(u.kyc_status, store.locale)}
          </div>
          <form id="prof-update-form">
            <div class="form-row">
              <div class="form-group"><label class="form-label">显示姓名</label><input class="input" name="full_name" value="${escapeHtml(u.full_name)}" required /></div>
              <div class="form-group"><label class="form-label">手机号</label><input class="input" name="phone" value="${escapeHtml(u.phone)}" required /></div>
            </div>
            <div class="form-row">
              <div class="form-group"><label class="form-label">头像主题色</label>
                <select class="select" name="avatar_color">
                  ${["#2457F5", "#7657FF", "#0B1838", "#10B981", "#F59E0B", "#EC4899"].map((c) => `<option value="${c}" ${u.avatar_color === c ? "selected" : ""}>${c}</option>`).join("")}
                </select>
              </div>
              <div class="form-group"><label class="form-label">投资风险偏好</label>
                <select class="select" name="risk_level">
                  <option value="CONSERVATIVE" ${u.risk_level === "CONSERVATIVE" ? "selected" : ""}>稳健型 CONSERVATIVE</option>
                  <option value="BALANCED" ${u.risk_level === "BALANCED" ? "selected" : ""}>平衡型 BALANCED</option>
                  <option value="GROWTH" ${u.risk_level === "GROWTH" ? "selected" : ""}>进取型 GROWTH</option>
                </select>
              </div>
            </div>
            <label style="display:flex;align-items:center;gap:8px;margin-bottom:14px;">
              <input type="checkbox" name="two_factor_enabled" ${u.two_factor_enabled ? "checked" : ""} /> 启用登录双因素验证 (2FA 验证码落入模拟收件箱)
            </label>
            <button type="submit" class="btn btn-primary">保存资料与安全设置</button>
          </form>

          <div style="margin-top:18px;border-top:1px solid var(--border);padding-top:14px;">
            <h3 class="text-sm font-bold" style="margin:0 0 8px;">模拟身份认证（不收集真实证件）</h3>
            <p class="text-xs text-muted">当前认证状态：${escapeHtml(u.kyc_status)} ${u.kyc_id_masked ? `(${escapeHtml(u.kyc_id_masked)})` : ""}</p>
            <form id="kyc-form" style="display:flex;gap:8px;flex-wrap:wrap;">
              <input class="input mono" name="sim_id_no" placeholder="输入任意模拟编号如 SIM20260001" style="flex:1;" required />
              <button type="submit" class="btn btn-secondary">提交模拟认证</button>
            </form>
          </div>
        </div>

        <!-- Sessions & Closure Precheck -->
        <div class="col-6" style="display:flex;flex-direction:column;gap:16px;">
          <div class="card">
            <div class="card-header"><h2 class="card-title">活跃设备与会话管理</h2></div>
            <div class="table-wrap">
              <table class="data-table">
                <thead><tr><th>设备 / IP</th><th>最近活跃</th><th>状态</th><th>操作</th></tr></thead>
                <tbody>
                  ${(sessRes.sessions || []).slice(0, 8).map((s) => `
                    <tr>
                      <td><div class="font-semibold text-xs">${escapeHtml(s.device_name)} ${s.is_current ? '<span class="status-pill status-info">当前设备</span>' : ""}</div><div class="mono text-xs text-muted">${escapeHtml(s.ip_address)}</div></td>
                      <td class="text-xs text-muted">${fmtDateTime(s.last_active_at, store.locale)}</td>
                      <td>${s.active ? statusPill("ACTIVE", store.locale) : statusPill("CLOSED", store.locale)}</td>
                      <td>${s.active ? `<button class="btn btn-outline btn-sm" data-revoke-sess="${s.id}">撤销会话</button>` : "-"}</td>
                    </tr>`).join("")}
                </tbody>
              </table>
            </div>
          </div>

          <div class="card">
            <div class="card-header"><h2 class="card-title">注销账户前置安全核验</h2></div>
            ${closureRes.can_close
              ? `<div class="status-pill status-success" style="margin-bottom:10px;">✓ 余额、负债、定存与冻结项全部清零，满足销户条件</div>
                 <button class="btn btn-danger btn-sm" id="btn-close-user">确认注销个人网银账号</button>`
              : `<div class="status-pill status-warning" style="margin-bottom:10px;">暂不可销户：请先按以下指引处理未结清业务</div>
                 <ul style="margin:0;padding-left:18px;font-size:12px;color:var(--text-secondary);">
                   ${(closureRes.blockers || []).map((b) => `<li style="margin-bottom:4px;">${escapeHtml(b.message)}</li>`).join("")}
                 </ul>`}
          </div>
        </div>

        <!-- Login History -->
        <div class="card col-12">
          <div class="card-header"><h2 class="card-title">近期登录安全历史</h2></div>
          <div class="table-wrap">
            <table class="data-table">
              <thead><tr><th>时间</th><th>登录账号</th><th>设备</th><th>IP 地址</th><th>结果</th><th>说明</th></tr></thead>
              <tbody>
                ${(histRes.items || []).map((h) => `
                  <tr>
                    <td class="text-xs text-muted">${fmtDateTime(h.created_at, store.locale)}</td>
                    <td class="mono text-xs">${escapeHtml(h.identifier)}</td>
                    <td class="text-xs">${escapeHtml(h.device_name)}</td>
                    <td class="mono text-xs">${escapeHtml(h.ip_address)}</td>
                    <td>${h.success ? statusPill("SUCCESS", store.locale) : statusPill("FAILED", store.locale)}</td>
                    <td class="text-xs text-muted">${escapeHtml(h.failure_reason || "正常登录")}</td>
                  </tr>`).join("")}
              </tbody>
            </table>
          </div>
        </div>
      </div>`;

    document.getElementById("prof-update-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const r = await api("/api/v1/auth/me", {
        method: "PATCH",
        body: {
          full_name: fd.get("full_name"), phone: fd.get("phone"),
          avatar_color: fd.get("avatar_color"), risk_level: fd.get("risk_level"),
          two_factor_enabled: Boolean(fd.get("two_factor_enabled")),
        },
      });
      store.user = r.user;
      showToast("资料与安全设置已保存", "success");
      renderApp();
    });

    document.getElementById("kyc-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      await api("/api/v1/auth/kyc", { method: "POST", body: { sim_id_no: new FormData(e.target).get("sim_id_no"), full_name: u.full_name } });
      showToast("模拟身份认证已通过", "success");
      loadAndDraw();
    });

    container.querySelectorAll("[data-revoke-sess]").forEach((b) => {
      b.addEventListener("click", async () => {
        const sid = b.dataset.revokeSess;
        await api(`/api/v1/auth/sessions/${sid}/revoke`, { method: "POST" });
        showToast("设备会话已撤销", "warning");
        if (sid === sessRes.current_session_id) {
          setToken("");
          store.user = null;
          navigate("portal");
        } else {
          loadAndDraw();
        }
      });
    });

    document.getElementById("btn-close-user")?.addEventListener("click", async () => {
      if (!confirm("确认注销该模拟账号？注销后所有会话将失效。")) return;
      try {
        await api("/api/v1/auth/close-account", { method: "POST" });
        setToken("");
        store.user = null;
        showToast("账号已注销", "info");
        navigate("portal");
      } catch (err) { showToast(err.message, "error"); }
    });
  };

  await loadAndDraw();
}
