// AURORA BANK i18n dictionary (zh-CN & en-US) + currency/date formatters

export const DICT = {
  "zh-CN": {
    brand: "AURORA BANK · 极光银行",
    sandboxNotice: "模拟环境 · 无真实资金效力",
    navPortal: "银行门户",
    navDashboard: "个人首页",
    navAccounts: "账户与流水",
    navCards: "卡片中心",
    navTransfer: "转账汇款",
    navUtilities: "生活缴费",
    navFinance: "信贷与财富",
    navAnalytics: "财务分析",
    navCorporate: "企业网银",
    navAdmin: "运营后台",
    navProfile: "个人中心",
    mobHome: "首页",
    mobAccounts: "账户",
    mobTransfer: "转账",
    mobWealth: "财富",
    mobMe: "我的",
    login: "登录 / 切换角色",
    logout: "安全退出",
    searchPlaceholder: "搜索账户、商户、业务编号...",
    netWorth: "净资产（折算 CNY）",
    availableBalance: "可用余额（折算 CNY）",
    totalAssets: "总资产",
    totalLiabilities: "总负债",
    heldAmount: "冻结资金",
    monthIncome: "本月收入",
    monthExpense: "本月支出",
    quickTransfer: "转账",
    quickReceive: "收款",
    quickUtilities: "缴费",
    quickStatement: "对账单",
    transferNow: "立即转账",
    favoritePayees: "常用收款人 · 一键直达",
    recentTxns: "最近交易流水",
    viewAll: "查看全部",
    downloadPdf: "下载 PDF 回单",
    downloadCsv: "导出 CSV",
    mockInbox: "模拟收件箱",
    themeAuto: "跟随系统",
    themeLight: "浅色模式",
    themeDark: "深色模式",
    amountHidden: "••••••",
    statusSUCCESS: "交易成功",
    statusPENDING: "处理中",
    statusCONFIRMING: "结果确认中",
    statusDELAYED: "延迟清算中",
    statusRETURNED: "已退票退回",
    statusFAILED: "交易失败",
    statusREVERSED: "已全额冲正",
    statusACTIVE: "正常",
    statusFROZEN: "已冻结",
    statusLOCKED: "已锁卡",
    statusLOST: "已挂失",
    statusCLOSED: "已销户",
    receiptTitle: "电子交易回单（模拟）",
    bizNo: "业务编号",
    payer: "付款账户",
    payee: "收款方",
    principal: "转出本金",
    fee: "手续费",
    totalDebit: "付款总额",
    netCredit: "实际到账",
    fxRate: "成交汇率快照",
    memo: "附言备注",
    executedAt: "入账时间",
    confirmPay: "确认并提交付款",
    backStep: "返回上一步",
    nextStep: "下一步 · 核对报价",
  },
  "en-US": {
    brand: "AURORA BANK",
    sandboxNotice: "Sandbox · No Real Monetary Value",
    navPortal: "Bank Portal",
    navDashboard: "Overview",
    navAccounts: "Accounts",
    navCards: "Cards",
    navTransfer: "Transfers",
    navUtilities: "Bill Pay",
    navFinance: "Credit & Wealth",
    navAnalytics: "Analytics",
    navCorporate: "Corporate",
    navAdmin: "Operations",
    navProfile: "Profile",
    mobHome: "Home",
    mobAccounts: "Accounts",
    mobTransfer: "Transfer",
    mobWealth: "Wealth",
    mobMe: "Me",
    login: "Sign In / Roles",
    logout: "Sign Out",
    searchPlaceholder: "Search accounts, merchants, biz ref...",
    netWorth: "Net Worth (CNY Equiv.)",
    availableBalance: "Available Balance (CNY)",
    totalAssets: "Total Assets",
    totalLiabilities: "Total Liabilities",
    heldAmount: "Held Funds",
    monthIncome: "Monthly Income",
    monthExpense: "Monthly Spend",
    quickTransfer: "Transfer",
    quickReceive: "Receive",
    quickUtilities: "Bills",
    quickStatement: "Statements",
    transferNow: "Send Money",
    favoritePayees: "Favorite Payees · Quick Send",
    recentTxns: "Recent Transactions",
    viewAll: "View All",
    downloadPdf: "Download PDF Receipt",
    downloadCsv: "Export CSV",
    mockInbox: "Mock Inbox",
    themeAuto: "System",
    themeLight: "Light",
    themeDark: "Dark",
    amountHidden: "••••••",
    statusSUCCESS: "Completed",
    statusPENDING: "Pending",
    statusCONFIRMING: "Confirming",
    statusDELAYED: "Delayed",
    statusRETURNED: "Returned",
    statusFAILED: "Failed",
    statusREVERSED: "Reversed",
    statusACTIVE: "Active",
    statusFROZEN: "Frozen",
    statusLOCKED: "Locked",
    statusLOST: "Reported Lost",
    statusCLOSED: "Closed",
    receiptTitle: "Electronic Transaction Receipt (Sandbox)",
    bizNo: "Business Reference",
    payer: "Payer Account",
    payee: "Recipient",
    principal: "Principal",
    fee: "Fee",
    totalDebit: "Total Debited",
    netCredit: "Net Arrived",
    fxRate: "Locked FX Rate",
    memo: "Memo",
    executedAt: "Executed At",
    confirmPay: "Confirm & Pay",
    backStep: "Back",
    nextStep: "Next · Review Quote",
  },
};

export function t(key, locale = "zh-CN") {
  const lang = DICT[locale] ? locale : "zh-CN";
  return DICT[lang][key] || DICT["zh-CN"][key] || key;
}

const CURRENCY_SYM = { CNY: "¥", USD: "$", EUR: "€", HKD: "HK$", GBP: "£", JPY: "¥" };

export function fmtMoney(minor, currency = "CNY", masked = false, showCcy = false) {
  if (masked) return showCcy ? `•••• ${currency}` : "••••••";
  const val = Number(minor || 0);
  const sign = val < 0 ? "-" : "";
  const abs = Math.abs(val);
  const major = Math.floor(abs / 100).toLocaleString("en-US");
  const cents = String(abs % 100).padStart(2, "0");
  const sym = CURRENCY_SYM[currency] || `${currency} `;
  return showCcy ? `${sign}${major}.${cents} ${currency}` : `${sign}${sym}${major}.${cents}`;
}

export function fmtDateTime(iso, locale = "zh-CN") {
  if (!iso) return "-";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 19);
  return d.toLocaleString(locale === "en-US" ? "en-US" : "zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  });
}

export function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}
