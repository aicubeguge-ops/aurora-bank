import { api, downloadWithAuth } from "./api.js";
import { escapeHtml, fmtDateTime, fmtMoney, t } from "./i18n.js";

// Original Aurora Bank Folded Ribbon SVG Mark
export function auroraLogoSvg(size = 32) {
  return `<svg width="${size}" height="${size}" viewBox="0 0 40 40" fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">
    <rect width="40" height="40" rx="11" fill="#0B1838"/>
    <path d="M9 29L18.5 10H24.5L15 29H9Z" fill="url(#ag1)"/>
    <path d="M18.5 10H24.5L31 29H25L18.5 10Z" fill="url(#ag2)"/>
    <path d="M14 23.5L26.5 19.5L27.8 23.2L15.3 27.2L14 23.5Z" fill="#10B981" fill-opacity="0.92"/>
    <defs>
      <linearGradient id="ag1" x1="9" y1="29" x2="24" y2="10" gradientUnits="userSpaceOnUse">
        <stop stop-color="#2457F5"/><stop offset="1" stop-color="#60A5FA"/>
      </linearGradient>
      <linearGradient id="ag2" x1="18" y1="10" x2="31" y2="29" gradientUnits="userSpaceOnUse">
        <stop stop-color="#7657FF"/><stop offset="1" stop-color="#2457F5"/>
      </linearGradient>
    </defs>
  </svg>`;
}

// Clean inline SVG Icons (zero external icon font dependency!)
const ICONS = {
  home: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 10.5L12 3l9 7.5"/><path d="M5 9.5V20a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9.5"/></svg>`,
  wallet: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M16 12h4"/></svg>`,
  card: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="5" width="20" height="14" rx="2"/><line x1="2" y1="10" x2="22" y2="10"/></svg>`,
  send: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>`,
  zap: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>`,
  trending: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 6 13.5 15.5 8.5 10.5 1 18"/><polyline points="17 6 23 6 23 12"/></svg>`,
  pie: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21.21 15.89A10 10 0 1 1 8 2.83"/><path d="M22 12A10 10 0 0 0 12 2v10z"/></svg>`,
  building: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="2" width="16" height="20" rx="2"/><line x1="9" y1="6" x2="9" y2="6.01"/><line x1="15" y1="6" x2="15" y2="6.01"/><line x1="9" y1="10" x2="9" y2="10.01"/><line x1="15" y1="10" x2="15" y2="10.01"/><line x1="9" y1="14" x2="9" y2="14.01"/><line x1="15" y1="14" x2="15" y2="14.01"/></svg>`,
  shield: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>`,
  user: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>`,
  globe: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>`,
  search: `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>`,
  bell: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/></svg>`,
  eye: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/></svg>`,
  eyeOff: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94"/><line x1="1" y1="1" x2="23" y2="23"/></svg>`,
  sun: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="5"/><line x1="12" y1="1" x2="12" y2="3"/><line x1="12" y1="21" x2="12" y2="23"/><line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/><line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/><line x1="1" y1="12" x2="3" y2="12"/><line x1="21" y1="12" x2="23" y2="12"/></svg>`,
  moon: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`,
  inbox: `<svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/></svg>`,
  file: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>`,
  menu: `<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="3" y1="12" x2="21" y2="12"/><line x1="3" y1="6" x2="21" y2="6"/><line x1="3" y1="18" x2="21" y2="18"/></svg>`,
};

export function icon(name) {
  return ICONS[name] || "";
}

export function statusPill(status, locale = "zh-CN") {
  const s = String(status || "").toUpperCase();
  const label = t(`status${s}`, locale) === `status${s}` ? s : t(`status${s}`, locale);
  let cls = "status-neutral";
  let sym = "•";
  if (["SUCCESS", "ACTIVE", "COMPLETED", "PAID", "APPROVED", "VERIFIED", "READY", "DISBURSED"].includes(s)) {
    cls = "status-success"; sym = "✓";
  } else if (["PENDING", "PENDING_APPROVAL", "DELAYED", "PARTIAL", "PARTIAL_FAILED", "CONFIRMING", "INACTIVE", "LOCKED", "OPEN", "RETURNED"].includes(s)) {
    cls = "status-warning"; sym = "◔";
  } else if (["FAILED", "REJECTED", "PRECHECK_FAILED", "FROZEN", "LOST", "REVERSED", "OVERDUE", "INVALIDATED"].includes(s)) {
    cls = "status-error"; sym = "!";
  }
  return `<span class="status-pill ${cls}"><span aria-hidden="true">${sym}</span>${escapeHtml(label)}</span>`;
}

export function renderBankCard(card, opts = {}) {
  const skin = card.skin || "aurora_blue";
  const flipped = opts.flipped ? "flipped" : "";
  const idAttr = opts.id ? `id="${opts.id}"` : "";
  const numberText = opts.revealed ? (card.card_no || card.masked_no) : (card.masked_no || "6228 **** **** 8801");
  const cvvText = opts.revealed ? (card.cvv_sim || "812") : "***";
  return `
  <div class="bank-card-scene ${flipped}" ${idAttr} data-card-flip="${escapeHtml(card.id || 'demo')}" role="button" tabindex="0" aria-label="点击翻转查看银行卡背面">
    <div class="bank-card-inner">
      <div class="bank-card-face skin-${escapeHtml(skin)}">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <div style="display:flex;align-items:center;gap:8px;">
            ${auroraLogoSvg(26)}
            <span style="font-weight:800;font-size:13px;letter-spacing:0.8px;">AURORA</span>
          </div>
          <span style="font-size:11px;font-weight:700;opacity:0.9;padding:2px 8px;border-radius:99px;background:rgba(255,255,255,0.16);">${escapeHtml(card.card_type || "DEBIT")} · SIM</span>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;margin:8px 0;">
          <div class="card-chip"></div>
          <span style="font-size:11px;opacity:0.82;">${escapeHtml(card.status || "ACTIVE")}</span>
        </div>
        <div class="card-number-display">${escapeHtml(numberText)}</div>
        <div style="display:flex;justify-content:space-between;align-items:flex-end;font-size:11px;">
          <div>
            <div style="opacity:0.7;font-size:9px;">CARDHOLDER</div>
            <div style="font-weight:700;letter-spacing:0.5px;">${escapeHtml(card.holder_name || "AURORA MEMBER")}</div>
          </div>
          <div style="text-align:right;">
            <div style="opacity:0.7;font-size:9px;">VALID THRU</div>
            <div class="mono" style="font-weight:700;">${escapeHtml(card.expiry_mm_yy || "12/30")}</div>
          </div>
        </div>
      </div>
      <div class="bank-card-face bank-card-back skin-${escapeHtml(skin)}">
        <div class="card-magstripe"></div>
        <div class="card-cvv-row">
          <span style="font-size:11px;">AURORA SANDBOX SECURITY CODE</span>
          <span class="mono" style="font-size:15px;">CVV ${escapeHtml(cvvText)}</span>
        </div>
        <div style="padding:0 22px 16px;font-size:10px;opacity:0.82;">
          模拟环境 · 无真实资金效力 | 再次点击翻回正面
        </div>
      </div>
    </div>
  </div>`;
}

// Toast Notification
export function showToast(message, type = "info", durationMs = 3400) {
  const root = document.getElementById("toast-root");
  if (!root) return;
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 200ms";
    setTimeout(() => el.remove(), 220);
  }, durationMs);
}

// Modal Dialog
export function openModal(title, bodyHtml, opts = {}) {
  const root = document.getElementById("modal-root");
  if (!root) return null;
  const largeCls = opts.large ? "modal-lg" : "";
  root.innerHTML = `
  <div class="modal-backdrop" id="active-modal-backdrop">
    <div class="modal-panel ${largeCls}" role="dialog" aria-modal="true" aria-label="${escapeHtml(title)}">
      <div class="card-header" style="margin-bottom:14px;">
        <h3 class="card-title">${escapeHtml(title)}</h3>
        <button class="icon-btn" id="modal-close-btn" aria-label="关闭弹窗">✕</button>
      </div>
      <div id="modal-body-slot">${bodyHtml}</div>
    </div>
  </div>`;
  const close = () => {
    root.innerHTML = "";
    if (opts.onClose) opts.onClose();
  };
  document.getElementById("modal-close-btn")?.addEventListener("click", close);
  document.getElementById("active-modal-backdrop")?.addEventListener("click", (e) => {
    if (e.target.id === "active-modal-backdrop") close();
  });
  return { close, body: document.getElementById("modal-body-slot") };
}

export function closeModal() {
  const root = document.getElementById("modal-root");
  if (root) root.innerHTML = "";
}

// Electronic Receipt Modal (with real PDF download)
export async function showReceiptModal(bizNo, locale = "zh-CN", masked = false) {
  try {
    const res = await api(`/api/v1/transfers/by-biz/${encodeURIComponent(bizNo)}`);
    const o = res.order;
    const html = `
      <div class="sandbox-pill" style="margin-bottom:12px;">${t("sandboxNotice", locale)}</div>
      <div class="wise-breakdown" style="margin-bottom:16px;">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="text-muted text-sm">${t("netCredit", locale)}</span>
          ${statusPill(o.status, locale)}
        </div>
        <div class="num font-bold" style="font-size:26px;color:var(--brand-blue);">
          ${fmtMoney(o.target_amount_minor, o.target_currency, masked, true)}
        </div>
        <div class="wise-row"><span class="text-muted">${t("bizNo", locale)}</span><span class="mono font-semibold">${escapeHtml(o.biz_no)}</span></div>
        <div class="wise-row"><span class="text-muted">${t("payer", locale)}</span><span>${escapeHtml(o.from_account_alias)} (${escapeHtml(o.from_account_masked)})</span></div>
        <div class="wise-row"><span class="text-muted">${t("payee", locale)}</span><span>${escapeHtml(o.to_name)} (${escapeHtml(o.to_account_masked)})</span></div>
        <div class="wise-row"><span class="text-muted">${t("principal", locale)}</span><span class="num">${fmtMoney(o.source_amount_minor, o.source_currency, masked, true)}</span></div>
        <div class="wise-row"><span class="text-muted">${t("fee", locale)}</span><span class="num">${fmtMoney(o.fee_minor, o.source_currency, masked, true)}</span></div>
        <div class="wise-row total"><span>${t("totalDebit", locale)}</span><span class="num">${fmtMoney(o.total_debit_minor, o.source_currency, masked, true)}</span></div>
        <div class="wise-row"><span class="text-muted">${t("fxRate", locale)}</span><span class="mono">1 ${o.source_currency} = ${escapeHtml(o.fx_rate_str)} ${o.target_currency}</span></div>
        <div class="wise-row"><span class="text-muted">${t("executedAt", locale)}</span><span>${fmtDateTime(o.executed_at, locale)}</span></div>
        <div class="wise-row"><span class="text-muted">${t("memo", locale)}</span><span>${escapeHtml(o.memo || "-")}</span></div>
      </div>
      <div style="display:flex;gap:10px;justify-content:flex-end;flex-wrap:wrap;">
        <button class="btn btn-primary" id="btn-dl-receipt-pdf">${t("downloadPdf", locale)}</button>
      </div>`;
    openModal(t("receiptTitle", locale), html);
    document.getElementById("btn-dl-receipt-pdf")?.addEventListener("click", async () => {
      try {
        await downloadWithAuth(`/api/v1/receipts/${encodeURIComponent(o.biz_no)}/pdf?locale=${locale}`, `aurora_receipt_${o.biz_no}.pdf`);
        showToast(locale === "en-US" ? "PDF receipt downloaded" : "PDF 电子回单已下载", "success");
      } catch (e) {
        showToast(e.message, "error");
      }
    });
  } catch (e) {
    showToast(e.message, "error");
  }
}

// Dev Mock Inbox Modal (view SMS/Email OTP codes)
export async function showMockInboxModal(locale = "zh-CN") {
  try {
    const data = await api("/api/v1/auth/mock-inbox");
    const rows = data.items || [];
    const html = rows.length === 0
      ? `<div class="empty-state">模拟收件箱暂无消息。发起注册、2FA 登录、找回密码或转账验证码后将实时显示于此。</div>`
      : `<div style="display:flex;flex-direction:column;gap:10px;">
          ${rows.map((m) => `
            <div class="card" style="padding:12px;">
              <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;">
                <strong>${escapeHtml(m.subject)}</strong>
                <span class="status-pill ${m.consumed ? "status-neutral" : "status-info"}">${escapeHtml(m.channel)} · ${m.consumed ? "已用" : "有效"}</span>
              </div>
              <div class="text-sm text-muted" style="margin:4px 0;">收件人: ${escapeHtml(m.recipient)} · ${fmtDateTime(m.created_at, locale)}</div>
              <div style="font-size:13px;">${escapeHtml(m.body)}</div>
              ${m.code ? `<div style="margin-top:6px;"><span class="mono font-bold" style="font-size:16px;color:var(--brand-blue);background:var(--info-bg);padding:3px 10px;border-radius:8px;">验证码: ${escapeHtml(m.code)}</span></div>` : ""}
            </div>
          `).join("")}
        </div>`;
    openModal(t("mockInbox", locale) + " (Dev Only)", html, { large: true });
  } catch (e) {
    showToast(e.message, "error");
  }
}

// Three.js WebGL Aurora Folded-Ribbon Background (with automatic static fallback on reduced-motion / low-perf)
export function mountThreeAurora(canvas) {
  if (!canvas || !window.THREE) return () => {};
  const reduced = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const lowPerf = (navigator.hardwareConcurrency && navigator.hardwareConcurrency <= 2);
  if (reduced || lowPerf) return () => {};

  try {
    const THREE = window.THREE;
    const renderer = new THREE.WebGLRenderer({ canvas, alpha: true, antialias: true });
    const w = canvas.clientWidth || 800;
    const h = canvas.clientHeight || 360;
    renderer.setSize(w, h, false);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(45, w / h, 0.1, 100);
    camera.position.z = 5.5;

    const geo = new THREE.PlaneGeometry(11, 3.6, 48, 12);
    const mat = new THREE.MeshBasicMaterial({
      color: 0x2457f5,
      wireframe: true,
      transparent: true,
      opacity: 0.32,
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.rotation.x = -0.35;
    scene.add(mesh);

    const geo2 = new THREE.PlaneGeometry(10, 2.6, 36, 10);
    const mat2 = new THREE.MeshBasicMaterial({
      color: 0x7657ff,
      wireframe: true,
      transparent: true,
      opacity: 0.25,
    });
    const mesh2 = new THREE.Mesh(geo2, mat2);
    mesh2.rotation.x = -0.4;
    mesh2.position.y = -0.5;
    scene.add(mesh2);

    let rafId = 0;
    let alive = true;
    const pos = geo.attributes.position;
    const pos2 = geo2.attributes.position;
    const animate = (time) => {
      if (!alive) return;
      const tSec = time * 0.0008;
      for (let i = 0; i < pos.count; i++) {
        const x = pos.getX(i);
        const y = pos.getY(i);
        pos.setZ(i, Math.sin(x * 0.7 + tSec) * 0.45 + Math.cos(y * 1.1 + tSec) * 0.25);
      }
      pos.needsUpdate = true;
      for (let i = 0; i < pos2.count; i++) {
        const x = pos2.getX(i);
        pos2.setZ(i, Math.cos(x * 0.6 - tSec * 1.1) * 0.38);
      }
      pos2.needsUpdate = true;
      renderer.render(scene, camera);
      rafId = requestAnimationFrame(animate);
    };
    rafId = requestAnimationFrame(animate);
    return () => {
      alive = false;
      cancelAnimationFrame(rafId);
      renderer.dispose();
    };
  } catch {
    return () => {};
  }
}

// ECharts helper that handles dark/light theme colors & cleans up instances
const activeCharts = new Set();

export function disposeAllCharts() {
  for (const ch of activeCharts) {
    try { ch.dispose(); } catch {}
  }
  activeCharts.clear();
}

export function initChart(el, option, onClick) {
  if (!el || !window.echarts) return null;
  const chart = window.echarts.init(el);
  chart.setOption(option);
  if (onClick) chart.on("click", onClick);
  activeCharts.add(chart);
  const ro = new ResizeObserver(() => {
    try { chart.resize(); } catch {}
  });
  ro.observe(el);
  return chart;
}
