import { api, getToken, setToken } from "./api.js";
import {
  auroraLogoSvg,
  closeModal,
  disposeAllCharts,
  icon,
  openModal,
  showMockInboxModal,
  showToast,
} from "./components.js";
import { escapeHtml, fmtMoney, t } from "./i18n.js";

import { renderPortalView } from "./views/portal.js";
import { renderDashboardView } from "./views/dashboard.js";
import { renderAccountsView } from "./views/accounts.js";
import { renderCardsView } from "./views/cards.js";
import { renderTransferView } from "./views/transfer.js";
import { renderUtilitiesView } from "./views/utilities.js";
import { renderFinanceView } from "./views/finance.js";
import { renderAnalyticsView } from "./views/analytics.js";
import { renderCorporateView } from "./views/corporate.js";
import { renderAdminView } from "./views/admin.js";
import { renderProfileView } from "./views/profile.js";

// Global Application Store
export const store = {
  user: null,
  route: "portal",
  locale: localStorage.getItem("aurora_locale") || "zh-CN",
  themePref: localStorage.getItem("aurora_theme") || "system", // system | light | dark
  amountMasked: localStorage.getItem("aurora_masked") === "true",
  sidebarCollapsed: false,
  pendingProductId: null, // Restores selected product after login!
  transferPrefill: null, // For 2-click mobile favorite payee jump & back-step retention!
  cleanupFns: [],
};

export function effectiveTheme() {
  if (store.themePref === "dark") return "dark";
  if (store.themePref === "light") return "light";
  return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

export function applyTheme() {
  const th = effectiveTheme();
  document.documentElement.setAttribute("data-theme", th);
  document.documentElement.lang = store.locale;
}

export function registerCleanup(fn) {
  if (typeof fn === "function") store.cleanupFns.push(fn);
}

function runCleanups() {
  disposeAllCharts();
  for (const fn of store.cleanupFns) {
    try { fn(); } catch {}
  }
  store.cleanupFns = [];
}

export function navigate(route, opts = {}) {
  if (opts.transferPrefill) store.transferPrefill = opts.transferPrefill;
  if (opts.pendingProductId) store.pendingProductId = opts.pendingProductId;

  // Guard authenticated routes
  if (route !== "portal" && !store.user) {
    showAuthModal("login", () => navigate(route, opts));
    return;
  }
  store.route = route;
  if (window.location.hash !== `#${route}`) {
    window.history.replaceState(null, "", `#${route}`);
  }
  renderApp();
}

export async function refreshMe() {
  if (!getToken()) {
    store.user = null;
    return null;
  }
  try {
    const res = await api("/api/v1/auth/me");
    store.user = res.user;
    return store.user;
  } catch {
    setToken("");
    store.user = null;
    return null;
  }
}

export async function showAuthModal(initialTab = "login", onSuccess = null) {
  let demoRoles = [];
  try {
    const dr = await api("/api/v1/auth/demo-roles");
    demoRoles = dr.roles || [];
  } catch {}

  const renderTab = (tab) => {
    const isEn = store.locale === "en-US";
    const tabsHtml = `
      <div class="sandbox-pill" style="margin-bottom:14px;">${t("sandboxNotice", store.locale)}</div>
      <div class="tabs" style="margin-bottom:16px;">
        <button class="tab-btn ${tab === "login" ? "active" : ""}" data-auth-tab="login">${isEn ? "Sign In" : "账号登录"}</button>
        <button class="tab-btn ${tab === "register" ? "active" : ""}" data-auth-tab="register">${isEn ? "Register" : "新用户注册"}</button>
        <button class="tab-btn ${tab === "reset" ? "active" : ""}" data-auth-tab="reset">${isEn ? "Reset Password" : "找回密码"}</button>
      </div>`;

    let formHtml = "";
    if (tab === "login") {
      formHtml = `
        <form id="auth-login-form">
          <div class="form-group">
            <label class="form-label">${isEn ? "Username or Email" : "用户名 / 邮箱"}</label>
            <input class="input" name="identifier" placeholder="alice / corp_maker / admin" value="alice" required />
          </div>
          <div class="form-group">
            <label class="form-label">${isEn ? "Password" : "登录密码"}</label>
            <input class="input" type="password" name="password" value="Aurora@2026" required />
          </div>
          <div class="form-group" id="twofa-group" style="display:none;">
            <label class="form-label">${isEn ? "2FA Code (Check Mock Inbox)" : "双因素验证码（见模拟收件箱）"}</label>
            <input class="input mono" name="two_factor_code" placeholder="6位验证码 (或开发码 888888)" />
          </div>
          <div style="display:flex;gap:10px;align-items:center;margin-top:8px;">
            <button type="submit" class="btn btn-primary" style="flex:1;">${isEn ? "Sign In" : "安全登录"}</button>
            <button type="button" class="btn btn-secondary" id="auth-open-inbox">${t("mockInbox", store.locale)}</button>
          </div>
        </form>
        ${demoRoles.length ? `
        <div style="margin-top:18px;border-top:1px solid var(--border);padding-top:14px;">
          <div class="text-sm font-semibold" style="margin-bottom:8px;">${isEn ? "One-Click Local Sandbox Roles (Password: Aurora@2026)" : "本地沙盒角色一键体验（默认密码 Aurora@2026）"}</div>
          <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:8px;">
            ${demoRoles.map((r) => `
              <button type="button" class="btn btn-outline" style="justify-content:flex-start;flex-direction:column;align-items:flex-start;padding:8px 11px;height:auto;text-align:left;" data-quick-role="${escapeHtml(r.username)}">
                <span class="font-bold text-sm">${escapeHtml(isEn ? r.label_en : r.label_zh)}</span>
                <span class="text-xs text-muted" style="white-space:normal;">${escapeHtml(r.scene)}</span>
              </button>
            `).join("")}
          </div>
        </div>` : ""}`;
    } else if (tab === "register") {
      formHtml = `
        <form id="auth-register-form">
          <div class="form-row">
            <div class="form-group"><label class="form-label">用户名</label><input class="input" name="username" required placeholder="如 aurora_neo" /></div>
            <div class="form-group"><label class="form-label">姓名</label><input class="input" name="full_name" required placeholder="如 林新星" /></div>
          </div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">邮箱</label><input class="input" type="email" name="email" required placeholder="neo@aurora.bank" /></div>
            <div class="form-group"><label class="form-label">手机号</label><input class="input" name="phone" required placeholder="13800138999" /></div>
          </div>
          <div class="form-group"><label class="form-label">密码（至少 8 位）</label><input class="input" type="password" name="password" minlength="8" required /></div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">模拟验证码</label><input class="input mono" name="verify_code" placeholder="点击右侧发送" /></div>
            <div class="form-group" style="justify-content:flex-end;"><button type="button" class="btn btn-secondary" id="btn-send-reg-code">发送模拟验证码</button></div>
          </div>
          <button type="submit" class="btn btn-primary" style="width:100%;">完成模拟注册并自动开户</button>
        </form>`;
    } else {
      formHtml = `
        <form id="auth-reset-form">
          <div class="form-group"><label class="form-label">用户名 / 邮箱 / 手机号</label><input class="input" name="identifier" required placeholder="alice@aurora.bank" /></div>
          <div class="form-row">
            <div class="form-group"><label class="form-label">模拟重置验证码</label><input class="input mono" name="code" required placeholder="6位验证码" /></div>
            <div class="form-group" style="justify-content:flex-end;"><button type="button" class="btn btn-secondary" id="btn-send-rst-code">获取重置验证码</button></div>
          </div>
          <div class="form-group"><label class="form-label">新密码（至少 8 位）</label><input class="input" type="password" name="new_password" minlength="8" required /></div>
          <button type="submit" class="btn btn-primary" style="width:100%;">重置密码并撤销旧会话</button>
        </form>`;
    }

    const modal = openModal(isEn ? "Aurora Bank Sign In" : "AURORA BANK · 身份认证", tabsHtml + formHtml, { large: tab === "login" });
    if (!modal) return;

    modal.body.querySelectorAll("[data-auth-tab]").forEach((btn) => {
      btn.addEventListener("click", () => renderTab(btn.dataset.authTab));
    });
    modal.body.querySelector("#auth-open-inbox")?.addEventListener("click", () => showMockInboxModal(store.locale));

    const finishLogin = (user) => {
      store.user = user;
      closeModal();
      showToast(`${store.locale === "en-US" ? "Welcome," : "欢迎回来，"} ${user.full_name}`, "success");
      if (onSuccess) {
        onSuccess();
      } else if (store.pendingProductId) {
        store.route = "portal";
        renderApp();
      } else if (user.role === "ADMIN" || user.role === "AUDITOR") {
        navigate("admin");
      } else if (user.role === "CORP_USER") {
        navigate("corporate");
      } else {
        navigate("dashboard");
      }
    };

    const doLogin = async (identifier, password, two_factor_code = null) => {
      try {
        const res = await api("/api/v1/auth/login", {
          method: "POST",
          body: { identifier, password, device_name: navigator.userAgent.slice(0, 40), two_factor_code },
        });
        if (res.requires_2fa) {
          const g = modal.body.querySelector("#twofa-group");
          if (g) g.style.display = "flex";
          const inp = modal.body.querySelector('input[name="two_factor_code"]');
          if (inp && res.dev_code_hint) inp.value = res.dev_code_hint;
          showToast(`双因素验证码已发至模拟收件箱：${res.dev_code_hint || "请查收"}`, "warning", 5000);
          return;
        }
        setToken(res.token);
        finishLogin(res.user);
      } catch (e) {
        showToast(e.message, "error");
      }
    };

    modal.body.querySelector("#auth-login-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      await doLogin(fd.get("identifier"), fd.get("password"), fd.get("two_factor_code") || null);
    });

    modal.body.querySelectorAll("[data-quick-role]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const uname = btn.dataset.quickRole;
        await doLogin(uname, "Aurora@2026", uname === "admin" ? "888888" : null);
      });
    });

    modal.body.querySelector("#btn-send-reg-code")?.addEventListener("click", async () => {
      const email = modal.body.querySelector('input[name="email"]')?.value || "new@aurora.bank";
      const r = await api("/api/v1/auth/send-code", { method: "POST", body: { recipient: email, channel: "EMAIL", purpose: "REGISTER" } });
      if (r.dev_code_hint) modal.body.querySelector('input[name="verify_code"]').value = r.dev_code_hint;
      showToast(`模拟验证码已发送：${r.dev_code_hint || "见收件箱"}`, "success");
    });

    modal.body.querySelector("#auth-register-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        const res = await api("/api/v1/auth/register", { method: "POST", body: Object.fromEntries(fd.entries()) });
        setToken(res.token);
        finishLogin(res.user);
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    modal.body.querySelector("#btn-send-rst-code")?.addEventListener("click", async () => {
      const ident = modal.body.querySelector('input[name="identifier"]')?.value;
      if (!ident) return showToast("请先输入账号或邮箱", "warning");
      const r = await api("/api/v1/auth/send-code", { method: "POST", body: { recipient: ident, channel: "EMAIL", purpose: "PASSWORD_RESET" } });
      if (r.dev_code_hint) modal.body.querySelector('input[name="code"]').value = r.dev_code_hint;
      showToast(`重置验证码已发送：${r.dev_code_hint || "见收件箱"}`, "success");
    });

    modal.body.querySelector("#auth-reset-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      try {
        await api("/api/v1/auth/reset-password", { method: "POST", body: Object.fromEntries(fd.entries()) });
        showToast("密码重置成功，请使用新密码登录", "success");
        renderTab("login");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  };
  renderTab(initialTab);
}

function getNavItems() {
  const u = store.user;
  const loc = store.locale;
  const items = [
    { section: loc === "en-US" ? "PUBLIC" : "门户", id: "portal", label: t("navPortal", loc), ico: "globe", always: true },
  ];
  if (u) {
    items.push(
      { section: loc === "en-US" ? "PERSONAL" : "个人网银", id: "dashboard", label: t("navDashboard", loc), ico: "home" },
      { section: loc === "en-US" ? "PERSONAL" : "个人网银", id: "accounts", label: t("navAccounts", loc), ico: "wallet" },
      { section: loc === "en-US" ? "PERSONAL" : "个人网银", id: "cards", label: t("navCards", loc), ico: "card" },
      { section: loc === "en-US" ? "PERSONAL" : "个人网银", id: "transfer", label: t("navTransfer", loc), ico: "send" },
      { section: loc === "en-US" ? "PERSONAL" : "个人网银", id: "utilities", label: t("navUtilities", loc), ico: "zap" },
      { section: loc === "en-US" ? "PERSONAL" : "个人网银", id: "finance", label: t("navFinance", loc), ico: "trending" },
      { section: loc === "en-US" ? "PERSONAL" : "个人网银", id: "analytics", label: t("navAnalytics", loc), ico: "pie" },
    );
    if ((u.enterprises && u.enterprises.length > 0) || u.role === "CORP_USER") {
      items.push({ section: loc === "en-US" ? "CORPORATE" : "企业网银", id: "corporate", label: t("navCorporate", loc), ico: "building" });
    }
    if (u.role === "ADMIN" || u.role === "AUDITOR") {
      items.push({ section: loc === "en-US" ? "OPERATIONS" : "运营与风控", id: "admin", label: t("navAdmin", loc), ico: "shield" });
    }
    items.push({ section: loc === "en-US" ? "ACCOUNT" : "安全设置", id: "profile", label: t("navProfile", loc), ico: "user" });
  }
  return items;
}

export async function renderApp() {
  applyTheme();
  runCleanups();

  const root = document.getElementById("app");
  const loc = store.locale;
  const u = store.user;
  const navItems = getNavItems();

  // Group nav by section
  let navHtml = "";
  let lastSec = "";
  for (const item of navItems) {
    if (item.section !== lastSec) {
      navHtml += `<div class="sidebar-section-title">${escapeHtml(item.section)}</div>`;
      lastSec = item.section;
    }
    navHtml += `
      <button class="nav-item ${store.route === item.id ? "active" : ""}" data-nav="${item.id}" title="${escapeHtml(item.label)}">
        <span class="nav-icon">${icon(item.ico)}</span>
        <span class="nav-label">${escapeHtml(item.label)}</span>
      </button>`;
  }

  const themeIcon = effectiveTheme() === "dark" ? icon("sun") : icon("moon");
  const maskIcon = store.amountMasked ? icon("eyeOff") : icon("eye");

  root.innerHTML = `
  <div class="sandbox-ribbon">
    <div style="display:flex;align-items:center;gap:10px;">
      <span class="sandbox-pill">● ${t("sandboxNotice", loc)}</span>
      <span class="text-xs ribbon-subtitle" style="opacity:0.85;">AURORA BANK Digital Core Sandbox · Double-Entry Ledger Verified</span>
    </div>
    <div style="display:flex;align-items:center;gap:10px;">
      <button class="btn btn-ghost btn-sm" style="color:#E2E8F0;min-height:24px;padding:2px 8px;" id="top-btn-inbox">${icon("inbox")} ${t("mockInbox", loc)}</button>
      <button class="btn btn-ghost btn-sm" style="color:#E2E8F0;min-height:24px;padding:2px 8px;" id="top-btn-role">${u ? `${escapeHtml(u.full_name)} (${escapeHtml(u.role)}) · 切换` : t("login", loc)}</button>
    </div>
  </div>
  <div class="app-layout">
    <aside class="sidebar ${store.sidebarCollapsed ? "collapsed" : ""}" aria-label="主导航">
      <div class="sidebar-header">
        <div class="brand-lockup" data-nav="${u ? "dashboard" : "portal"}">
          ${auroraLogoSvg(32)}
          <div class="brand-text">
            <div class="brand-title">AURORA BANK</div>
            <div class="brand-sub">极光银行沙盒</div>
          </div>
        </div>
        <button class="icon-btn" id="btn-collapse-sidebar" aria-label="收起或展开侧边栏">${icon("menu")}</button>
      </div>
      <nav class="sidebar-nav">${navHtml}</nav>
      ${u ? `
      <div style="padding:12px;border-top:1px solid var(--border);display:flex;align-items:center;gap:10px;">
        <div class="avatar-circle" style="background:${escapeHtml(u.avatar_color || "#2457F5")};">${escapeHtml(u.avatar_initials || "AU")}</div>
        <div class="role-card-info" style="min-width:0;flex:1;">
          <div class="font-semibold text-sm truncate">${escapeHtml(u.full_name)}</div>
          <div class="text-xs text-muted truncate">${escapeHtml(u.role)}</div>
        </div>
      </div>` : ""}
    </aside>

    <div class="main-area">
      <header class="topbar">
        <div class="topbar-left">
          <div class="brand-lockup mobile-brand" id="mobile-brand-lockup" data-nav="${u ? "dashboard" : "portal"}">
            ${auroraLogoSvg(28)}
            <span class="font-bold">AURORA</span>
          </div>
          ${u ? `
          <div class="global-search">
            <span class="search-ico">${icon("search")}</span>
            <input type="search" id="global-search-input" placeholder="${t("searchPlaceholder", loc)}" aria-label="${t("searchPlaceholder", loc)}" autocomplete="off" />
            <div id="global-search-results" class="search-dropdown" style="display:none;"></div>
          </div>` : `<div class="font-bold" style="font-size:15px;">${t("brand", loc)}</div>`}
        </div>
        <div class="topbar-right">
          <button class="icon-btn" id="btn-toggle-mask" title="${store.amountMasked ? "显示金额" : "隐藏金额"}" aria-label="切换金额脱敏">${maskIcon}</button>
          <button class="btn btn-secondary btn-sm" id="btn-toggle-locale" aria-label="切换语言">${loc === "zh-CN" ? "EN" : "中文"}</button>
          <button class="icon-btn" id="btn-toggle-theme" title="切换明/暗/系统主题 (${store.themePref})" aria-label="切换主题">${themeIcon}</button>
          ${u ? `
            <button class="icon-btn" id="btn-notifs" aria-label="站内通知">${icon("bell")}</button>
            <button class="btn btn-outline btn-sm" id="btn-logout">${t("logout", loc)}</button>
          ` : `
            <button class="btn btn-primary btn-sm" id="btn-top-login">${t("login", loc)}</button>
          `}
        </div>
      </header>

      <main class="page-content" id="view-root" tabindex="-1">
        <div class="empty-state"><div class="boot-spinner" style="margin:0 auto 12px;"></div>加载中...</div>
      </main>
    </div>
  </div>

  <!-- Mobile Bottom 5-Tab Navigation Bar -->
  <nav class="mobile-bottom-nav" aria-label="移动端底部导航">
    <button class="mobile-tab ${store.route === (u ? "dashboard" : "portal") ? "active" : ""}" data-nav="${u ? "dashboard" : "portal"}">
      ${icon("home")}<span>${t("mobHome", loc)}</span>
    </button>
    <button class="mobile-tab ${store.route === "accounts" ? "active" : ""}" data-nav="accounts">
      ${icon("wallet")}<span>${t("mobAccounts", loc)}</span>
    </button>
    <button class="mobile-tab ${store.route === "transfer" ? "active" : ""}" data-nav="transfer">
      ${icon("send")}<span>${t("mobTransfer", loc)}</span>
    </button>
    <button class="mobile-tab ${store.route === "finance" ? "active" : ""}" data-nav="finance">
      ${icon("trending")}<span>${t("mobWealth", loc)}</span>
    </button>
    <button class="mobile-tab ${store.route === "profile" ? "active" : ""}" data-nav="profile">
      ${icon("user")}<span>${t("mobMe", loc)}</span>
    </button>
  </nav>`;

  // Wire shell events
  root.querySelectorAll("[data-nav]").forEach((el) => {
    el.addEventListener("click", () => navigate(el.dataset.nav));
  });
  document.getElementById("btn-collapse-sidebar")?.addEventListener("click", () => {
    store.sidebarCollapsed = !store.sidebarCollapsed;
    renderApp();
  });
  document.getElementById("top-btn-inbox")?.addEventListener("click", () => showMockInboxModal(store.locale));
  document.getElementById("top-btn-role")?.addEventListener("click", () => showAuthModal("login"));
  document.getElementById("btn-top-login")?.addEventListener("click", () => showAuthModal("login"));
  document.getElementById("btn-toggle-mask")?.addEventListener("click", () => {
    store.amountMasked = !store.amountMasked;
    localStorage.setItem("aurora_masked", String(store.amountMasked));
    renderApp();
  });
  document.getElementById("btn-toggle-locale")?.addEventListener("click", () => {
    store.locale = store.locale === "zh-CN" ? "en-US" : "zh-CN";
    localStorage.setItem("aurora_locale", store.locale);
    renderApp();
  });
  document.getElementById("btn-toggle-theme")?.addEventListener("click", () => {
    const order = ["light", "dark", "system"];
    const next = order[(order.indexOf(store.themePref) + 1) % order.length];
    store.themePref = next;
    localStorage.setItem("aurora_theme", next);
    showToast(next === "dark" ? t("themeDark", store.locale) : next === "light" ? t("themeLight", store.locale) : t("themeAuto", store.locale), "info", 1600);
    renderApp();
  });
  document.getElementById("btn-logout")?.addEventListener("click", async () => {
    try { await api("/api/v1/auth/logout", { method: "POST" }); } catch {}
    setToken("");
    store.user = null;
    navigate("portal");
    showToast(store.locale === "en-US" ? "Signed out securely" : "已安全退出登录", "info");
  });
  document.getElementById("btn-notifs")?.addEventListener("click", async () => {
    try {
      const data = await api("/api/v1/notifications");
      const items = data.items || [];
      openModal(store.locale === "en-US" ? "Notifications" : "站内消息通知", items.length === 0
        ? `<div class="empty-state">暂无通知</div>`
        : `<div style="display:flex;flex-direction:column;gap:10px;">
            ${items.map((n) => `
              <div class="card" style="padding:12px;">
                <div style="display:flex;justify-content:space-between;">
                  <strong>${escapeHtml(n.title)}</strong>
                  <span class="text-xs text-muted">${escapeHtml(n.category)}</span>
                </div>
                <div class="text-sm" style="margin-top:4px;">${escapeHtml(n.content)}</div>
              </div>`).join("")}
          </div>`);
    } catch (e) {
      showToast(e.message, "error");
    }
  });

  // Global search
  const gsInput = document.getElementById("global-search-input");
  const gsDrop = document.getElementById("global-search-results");
  if (gsInput && gsDrop) {
    let timer = null;
    gsInput.addEventListener("input", () => {
      clearTimeout(timer);
      const q = gsInput.value.trim();
      if (!q) { gsDrop.style.display = "none"; return; }
      timer = setTimeout(async () => {
        try {
          const res = await api(`/api/v1/search?q=${encodeURIComponent(q)}`);
          const accs = res.accounts || [];
          const txns = res.transactions || [];
          if (!accs.length && !txns.length) {
            gsDrop.innerHTML = `<div class="text-sm text-muted" style="padding:10px;">未找到相关账户或流水</div>`;
          } else {
            gsDrop.innerHTML = `
              ${accs.map((a) => `<div style="padding:8px;cursor:pointer;border-radius:8px;" class="gs-item" data-gs-acc="${a.id}"><strong>${escapeHtml(a.alias)}</strong> <span class="mono text-xs text-muted">${escapeHtml(a.masked)} (${a.currency})</span></div>`).join("")}
              ${txns.map((x) => `<div style="padding:8px;cursor:pointer;border-radius:8px;" class="gs-item" data-gs-biz="${escapeHtml(x.biz_no)}"><div class="text-sm"><strong>${escapeHtml(x.counterparty || x.memo)}</strong> · <span class="num">${fmtMoney(x.amount_minor, x.currency, store.amountMasked)}</span></div><div class="mono text-xs text-muted">${escapeHtml(x.biz_no)}</div></div>`).join("")}`;
          }
          gsDrop.style.display = "block";
          gsDrop.querySelectorAll("[data-gs-acc]").forEach((el) => el.addEventListener("click", () => { gsDrop.style.display = "none"; navigate("accounts"); }));
          gsDrop.querySelectorAll("[data-gs-biz]").forEach((el) => el.addEventListener("click", () => { gsDrop.style.display = "none"; navigate("accounts"); }));
        } catch {}
      }, 220);
    });
    document.addEventListener("click", (e) => {
      if (!gsInput.contains(e.target) && !gsDrop.contains(e.target)) gsDrop.style.display = "none";
    }, { once: true });
  }

  // Render active view
  const viewRoot = document.getElementById("view-root");
  const ctx = { store, navigate, showAuthModal, renderApp, registerCleanup };
  try {
    switch (store.route) {
      case "portal": await renderPortalView(viewRoot, ctx); break;
      case "dashboard": await renderDashboardView(viewRoot, ctx); break;
      case "accounts": await renderAccountsView(viewRoot, ctx); break;
      case "cards": await renderCardsView(viewRoot, ctx); break;
      case "transfer": await renderTransferView(viewRoot, ctx); break;
      case "utilities": await renderUtilitiesView(viewRoot, ctx); break;
      case "finance": await renderFinanceView(viewRoot, ctx); break;
      case "analytics": await renderAnalyticsView(viewRoot, ctx); break;
      case "corporate": await renderCorporateView(viewRoot, ctx); break;
      case "admin": await renderAdminView(viewRoot, ctx); break;
      case "profile": await renderProfileView(viewRoot, ctx); break;
      default: await renderPortalView(viewRoot, ctx);
    }
  } catch (err) {
    viewRoot.innerHTML = `<div class="card"><h3 style="color:var(--error);">页面加载异常</h3><p class="text-muted">${escapeHtml(err.message)}</p><button class="btn btn-primary" onclick="location.reload()">刷新重试</button></div>`;
  }

  // Wire global card flip delegation
  viewRoot.querySelectorAll("[data-card-flip]").forEach((el) => {
    const flip = () => el.classList.toggle("flipped");
    el.addEventListener("click", flip);
    el.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); flip(); } });
  });
}

// Boot
async function boot() {
  applyTheme();
  await refreshMe();
  const hashRoute = (window.location.hash || "").replace(/^#/, "");
  if (hashRoute && (hashRoute === "portal" || store.user)) {
    store.route = hashRoute;
  } else if (store.user) {
    if (store.user.role === "ADMIN" || store.user.role === "AUDITOR") store.route = "admin";
    else if (store.user.role === "CORP_USER") store.route = "corporate";
    else store.route = "dashboard";
  } else {
    store.route = "portal";
  }
  await renderApp();
}

boot();
