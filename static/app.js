"use strict";
/* 智能办公室 Agent 前端：原生 JS，零外部依赖，不加载外部资源。
   硬性规则：无降级/模拟模式。setup 未 ready 时只锁定智能体任务执行（及启动线），
   查看数据、建线、设置、岗位、建任务单、审批等准备工作可用；向导为首屏引导。
   所有 API 请求（含敏感 GET 与下载/导出）统一带 X-MLA-Token
   （首页 meta[name=mla-token] 注入）；下载走 fetch blob，不用裸链接。
   所有状态来自后端 API 真实返回；保存后回读校验，未落库明确报错，不报假成功。 */

const state = {
  ready: false, setup: null, lines: [], currentLineId: null, currentLine: null,
  roles: [], tasks: [], view: "setup", templates: null, shareArtifacts: [],
};

const TEMPLATE_NAMES = {
  blank: "空白线", invoice_ocr: "文档 / OCR 发票台账",
  ecommerce_content: "电商内容包", research_report: "研究报告",
};
/* 后端未提供模板接口时的说明兜底；有后端数据时以后端为准（见 loadTemplates） */
const TEMPLATE_FALLBACK = {
  blank: { name: "空白线", description: "只有总控/研究/制作/审查基础岗位，业务流程自己搭。",
    roles: ["总控：拆解目标与验收", "研究：查资料", "制作：产出交付物", "审查：按验收标准把关"],
    example_tasks: ["把目标拆成第一批任务单并排优先级"], deliverables: ["自定义交付物"] },
  invoice_ocr: { name: "文档 / OCR 发票台账",
    description: "面向接单做票据整理：导入真实票据记录后本地校验，产出台账与异常清单。样品只在样品台账自检页运行，真实任务绝不用样品代替。",
    roles: ["总控：确认批次与交付口径", "研究：核对票据字段与税率规则", "制作：导入票据记录、跑校验、整理台账", "审查：逐条核异常清单后才交付"],
    example_tasks: ["导入客户本月票据记录，生成台账与异常清单", "复核重复发票号与金额不勾稽的异常行"],
    deliverables: ["发票台账（CSV/XLSX）", "异常清单"] },
  ecommerce_content: { name: "电商内容包",
    description: "面向商品上架内容：商品信息进，标题/卖点/详情文案包出，发布走审批且批准后待人工执行。",
    roles: ["总控：定品类与文案口径", "研究：看竞品与关键词", "制作：批量写标题、卖点与详情文案", "审查：查夸大宣传与敏感词"],
    example_tasks: ["根据商品表生成一批标题与卖点文案", "为新品写详情页文案包并附图片位说明"],
    deliverables: ["文案包（标题/卖点/详情）", "发布前检查清单"] },
  research_report: { name: "研究报告",
    description: "面向调研交付：先定提纲与来源，再写带引用的报告骨架，结论与来源可追溯。",
    roles: ["总控：定研究问题与提纲", "研究：收集来源并标注出处", "制作：按提纲写报告", "审查：核引用与结论是否对得上"],
    example_tasks: ["围绕主题列提纲与待查来源清单", "产出带引用标注的报告初稿"],
    deliverables: ["研究报告（带引用）", "来源清单"] },
};
const PROVIDER_PRESETS = {
  amd: { base_url: "https://developer.amd.com.cn/radeon/api/v1", model: "DeepSeek-V4-Flash",
    note: "AMD Radeon Cloud · Token Factory：已有账号登录 developer.amd.com.cn，进 Token Factory 复制 rc- 开头 Key 填下面即可；先到「积分与用量」兑换任意额度积分一次才能建 Key。免费基础档每日重置，模型名以拉取列表为准；免费层不要跑敏感内容。" },
  deepseek: { base_url: "https://api.deepseek.com", model: "deepseek-flash",
    note: "DeepSeek 官方平台 platform.deepseek.com 创建 Key；模型 deepseek-flash（旧名 deepseek-chat 已下线）；闲时输入 ¥1/输出 ¥4 每百万 token，高峰（工作日 9–12、14–18 点）翻倍，晚上和周末跑活半价。" },
  doubao: { base_url: "https://ark.cn-beijing.volces.com/api/v3", model: "",
    note: "豆包（火山方舟）官方控制台 console.volcengine.com 创建 Key；模型名填控制台的模型名或接入点 ID。" },
  openai: { base_url: "https://api.openai.com/v1", model: "gpt-4o-mini",
    note: "OpenAI 官方平台 platform.openai.com 创建 Key；接口地址 https://api.openai.com/v1。" },
  custom: { base_url: "", model: "",
    note: "自定义 OpenAI 兼容接口：填服务商给的接口地址（通常以 /v1 结尾）与模型名。" },
};
const ROLE_NAMES = { controller: "总控", research: "研究", production: "制作", review: "审查",
  总控: "总控", 研究: "研究", 制作: "制作", 审查: "审查" };
const TASK_STATUS = {
  pending: ["待处理", "tag-gray"], running: ["执行中", "tag-info"],
  review: ["待审查", "tag-warn"], done: ["已完成", "tag-ok"],
  rejected: ["已打回", "tag-bad"], failed: ["执行失败", "tag-bad"],
  cancelled: ["已取消", "tag-gray"], canceled: ["已取消", "tag-gray"],
};
const TASK_PRIORITY = {
  high: ["高优先级", "tag-bad"], normal: ["中优先级", "tag-info"],
  low: ["低优先级", "tag-gray"],
};
const LINE_STATUS = {
  running: ["运行中", "tag-ok"], active: ["运行中", "tag-ok"],
  stopped: ["已停止", "tag-gray"], idle: ["待命", "tag-info"],
  paused: ["已暂停", "tag-warn"], error: ["异常", "tag-bad"],
};
const STOP_REASONS = { manual: "手动停止", budget: "超预算自动停线",
  budget_exceeded: "超预算自动停线", error: "异常停止" };
const APPROVAL_TYPES = { publish: "发布", payment: "付款", send_external: "对外发送",
  delete: "删除", cross_line: "跨线转交", share: "素材共享",
  permission_change: "关闭审批开关", sandbox_access: "本地沙箱越界访问" };
const MANUAL_APPROVAL_TYPES = ["publish", "payment", "send_external"];
const APPROVAL_STATUS = {
  pending: ["待审批", "tag-warn"], approved: ["已批准", "tag-ok"],
  approved_pending_manual: ["已批准，待人工执行", "tag-warn"],
  authorized: ["已批准，待人工执行", "tag-warn"],
  rejected: ["已拒绝", "tag-bad"], failed: ["执行失败", "tag-bad"],
  executed: ["已批准并执行", "tag-ok"],
};
const ANOMALY_TYPES = {
  duplicate_invoice_no: "发票号重复", duplicate: "重复票据",
  missing_tax_rate: "税率缺失", tax_rate_missing: "税率缺失",
  amount_mismatch: "金额不勾稽", total_mismatch: "金额不勾稽",
  invalid_date: "日期异常", invalid_tax_rate: "税率不合法",
  missing_field: "字段缺失", negative_amount: "金额为负",
};
const LOG_ACTIONS = {
  line_created: "建线", line_started: "启动线", line_stopped: "停止线",
  line_cloned: "复制线", line_deleted: "删除线", line_updated: "更新线设置",
  task_created: "建任务单", task_run: "运行任务", task_running: "任务执行中",
  task_receipt: "提交回执", task_review: "审查任务", task_done: "任务完成",
  task_rejected: "任务打回", task_cancelled: "取消任务",
  task_reassigned: "任务转派", cost_recorded: "成本记账",
  approval_created: "创建审批单", approval_approved: "批准审批单",
  approval_rejected: "拒绝审批单", cross_line_transfer: "跨线转交",
  share_approved: "共享素材", budget_exceeded: "超预算停线",
  model_verified: "模型检测通过", sample_run: "样品自检",
};
const SUMMARY_LABELS = {
  total: "票据总数", count: "票据总数", invoice_count: "票据总数", total_invoices: "票据总数",
  clean: "正常票据", clean_count: "正常票据", ok_count: "正常票据",
  anomaly_count: "异常数量", anomalies: "异常数量", exception_count: "异常数量",
  total_amount: "金额合计", amount_total: "金额合计", sum_total: "金额合计",
  duplicate_count: "重复数量", message: "说明", detail: "说明", note: "说明",
  total_records: "票据总数", clean_rows: "正常票据", anomaly_rows: "异常票据",
  by_type: "按异常类型", expected_total_amount: "应有金额合计",
  status: "状态", engine: "引擎",
};
const PERMISSIONS = [
  ["allow_web_search", "允许联网搜索"],
  ["allow_file_write", "允许写入本线目录文件"],
  ["allow_code_exec", "允许在沙箱中执行代码（本地沙箱模式命令工具禁用，仅 Docker 模式可用）"],
  ["allow_cross_line_request", "允许发起跨线请求（仍需审批）"],
];
const DEFAULT_BUDGET_CNY = 20;

/* ---------- 基础工具 ---------- */
function $(sel, root) { return (root || document).querySelector(sel); }
function $$(sel, root) { return Array.from((root || document).querySelectorAll(sel)); }
function esc(v) {
  const s = v == null ? "" : typeof v === "object" ? JSON.stringify(v) : String(v);
  return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}
function fmtValue(v) {
  if (v == null || v === "") return "—";
  if (typeof v === "boolean") return v ? "是" : "否";
  if (Array.isArray(v)) return v.length ? v.map(fmtValue).join("；") : "（空）";
  if (typeof v === "object") {
    const parts = Object.keys(v).map((k) =>
      (SUMMARY_LABELS[k] || ANOMALY_TYPES[k] || k) + "：" + fmtValue(v[k]));
    return parts.length ? parts.join("；") : "（空）";
  }
  return String(v);
}
function valueHtml(v) {
  if (v == null || v === "") return "—";
  if (typeof v === "object") return '<pre class="mono-pre">' + esc(JSON.stringify(v, null, 2)) + "</pre>";
  return esc(v);
}
function asArray(data, keys) {
  if (Array.isArray(data)) return data;
  if (data && typeof data === "object") {
    for (const k of keys || []) if (Array.isArray(data[k])) return data[k];
    for (const k of Object.keys(data)) if (Array.isArray(data[k])) return data[k];
  }
  return [];
}
/* 线性 SVG 图标（currentColor，随主题；替代 emoji） */
const ICON_PATHS = {
  mic: '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3"/>',
  stop: '<rect x="6" y="6" width="12" height="12" rx="2"/>',
  warn: '<path d="M12 4 21 20H3z"/><path d="M12 10v4.5M12 17.4v.1"/>',
  check: '<path d="m4.5 12.5 5 5 10-11"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  external: '<path d="M9 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-3"/><path d="M14 4h6v6M20 4l-9 9"/>',
  download: '<path d="M12 4v11M7 11l5 5 5-5M5 20h14"/>',
};
function icon(name) {
  return '<svg class="ui-icon" viewBox="0 0 24 24" fill="none" ' +
    'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" ' +
    'stroke-linejoin="round" aria-hidden="true">' +
    (ICON_PATHS[name] || "") + "</svg>";
}
function fmtMoney(v) { const n = Number(v); return Number.isFinite(n) ? "¥" + n.toFixed(2) : "—"; }
/* ---------- 动效（ui_motion_design）：数字滚动，尊重动效开关与系统偏好 ---------- */
function motionAllowed() {
  return !document.body.classList.contains("no-motion") &&
    !(window.matchMedia &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches);
}
function animateNumber(el, from, to, format, dur) {
  if (!el) return;
  cancelAnimationFrame(el._numRaf || 0);
  if (!motionAllowed() || from == null || !Number.isFinite(from) ||
      !Number.isFinite(to) || from === to) {
    el.textContent = format(to); return;
  }
  const t0 = performance.now(), span = dur || 550;
  const frame = (now) => {
    const t = Math.min(1, (now - t0) / span);
    const eased = 1 - Math.pow(1 - t, 5); /* easeOutQuint */
    el.textContent = format(from + (to - from) * eased);
    if (t < 1) el._numRaf = requestAnimationFrame(frame);
  };
  el._numRaf = requestAnimationFrame(frame);
}
/* 顶栏数字：旧值存 dataset，轮询时仅变化才滚动；首次直接落定 */
function setGstatNumber(id, prefix, value, suffix, format, hot) {
  const el = $(id); if (!el) return;
  el.classList.toggle("hot", !!hot);
  const n = Number(value);
  if (!Number.isFinite(n)) {
    delete el.dataset.numValue;
    cancelAnimationFrame(el._numRaf || 0);
    el.textContent = prefix + format(value) + suffix; return;
  }
  const prev = el.dataset.numValue == null ? null : Number(el.dataset.numValue);
  el.dataset.numValue = String(n);
  animateNumber(el, prev, n, (v) => prefix + format(v) + suffix);
}
function fmtTime(v) {
  if (v == null || v === "") return "—";
  const d = typeof v === "number" ? new Date(v < 1e12 ? v * 1000 : v) : new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString("zh-CN", { hour12: false });
}
function fmtSize(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return "—";
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
  return (n / 1024 / 1024).toFixed(2) + " MB";
}
let toastTimer = null;
function toast(msg) {
  const el = $("#toast"); el.textContent = msg; el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 4600);
}
function showBanner(msg, kind) {
  const el = $("#global-banner");
  if (!msg) { el.hidden = true; el.textContent = ""; return; }
  el.className = "banner " + (kind === "warn" ? "banner-warn" : "banner-bad");
  el.textContent = msg; el.hidden = false;
}
let modalReturnFocus = null;
function showModal(title, bodyHtml, opts) {
  modalReturnFocus = document.activeElement;
  const genericClose = $("#modal .form-actions");
  if (genericClose) genericClose.hidden = !!(opts && opts.hideClose);
  const modalEl = $("#modal");
  if (modalEl) modalEl.classList.toggle("modal-wide", !!(opts && opts.wide));
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = bodyHtml;
  $("#modal-backdrop").hidden = false;
  const first = $("#modal-body input, #modal-body select, #modal-body textarea, #modal-body button")
    || $("#modal-close");
  if (first) setTimeout(() => first.focus(), 30);
}
function closeModal() {
  $("#modal-backdrop").hidden = true;
  if (modalReturnFocus && modalReturnFocus.focus) {
    modalReturnFocus.focus({ preventScroll: true });
    modalReturnFocus = null;
  }
}
function resultBox(el, ok, html) {
  if (!el) return;
  el.innerHTML = '<div class="result-box ' + (ok ? "result-ok" : "result-bad") + '">' + html + "</div>";
}
function setBusy(btn, busy, busyText) {
  if (!btn) return;
  if (busy) { btn.dataset.oldText = btn.textContent; btn.textContent = busyText || "处理中…"; btn.disabled = true; }
  else { btn.textContent = btn.dataset.oldText || btn.textContent; btn.disabled = false; }
}
function downloadJson(data, filename) {
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function dateStamp() {
  const d = new Date(); const p = (n) => String(n).padStart(2, "0");
  return d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate());
}

/* ---------- API：所有请求统一带 X-MLA-Token（含敏感 GET） ---------- */
function mlaToken() {
  for (const m of $$('meta[name="mla-token"]')) {
    const v = (m.getAttribute("content") || "").trim();
    if (v) return v;
  }
  return "";
}
class ApiError extends Error {
  constructor(status, data) {
    super((data && (data.error || data.message || data.detail)) || ("请求失败（HTTP " + status + "）"));
    this.status = status; this.data = data || {};
  }
}
async function api(method, path, body, opts) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const token = mlaToken();
  if (token) headers["X-MLA-Token"] = token;
  let resp;
  const timeoutMs = opts && opts.timeoutMs;
  const ctrl = timeoutMs && typeof AbortController !== "undefined"
    ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  try {
    resp = await fetch(path, { method,
      headers: Object.keys(headers).length ? headers : undefined,
      signal: ctrl ? ctrl.signal : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined });
  } catch (e) {
    if (ctrl && e && e.name === "AbortError") {
      throw new ApiError(0, { error: "等待超时（已等 " +
        Math.round(timeoutMs / 1000) + " 秒）：对方服务可能无响应或" +
        "正在逐家切换重试。请稍后再试，或检查网络与服务商状态。" });
    }
    throw new ApiError(0, { error: "无法连接本机服务（" + path + "）。请确认软件后端已启动后重试。" });
  } finally { if (timer) clearTimeout(timer); }
  let data = null;
  const text = await resp.text();
  if (text) { try { data = JSON.parse(text); } catch (e) { data = { error: text }; } }
  if (!resp.ok) {
    if ((resp.status === 401 || resp.status === 403) && !(data && data.error)) {
      data = { error: "写请求令牌校验失败（HTTP " + resp.status + "）。请刷新页面重新获取令牌后再试。" };
    }
    throw new ApiError(resp.status, data || {});
  }
  return data;
}
/* GET 下载/导出：fetch blob 带 X-MLA-Token，文件名取响应头或兜底 */
async function apiDownload(url, fallbackName) {
  const headers = {};
  const token = mlaToken();
  if (token) headers["X-MLA-Token"] = token;
  let resp;
  try {
    resp = await fetch(url, { method: "GET", headers });
  } catch (e) {
    throw new ApiError(0, { error: "下载失败：无法连接本机服务，请确认软件后端已启动后重试。" });
  }
  if (!resp.ok) {
    let msg = "下载失败（HTTP " + resp.status + "）";
    try {
      const d = await resp.json();
      if (d && (d.error || d.detail)) msg += "：" + (d.error || d.detail);
    } catch (e) { /* 非 JSON 错误体保留状态码说明 */ }
    if (resp.status === 403) msg += "。令牌可能已失效，请刷新页面后重试。";
    throw new ApiError(resp.status, { error: msg });
  }
  const blob = await resp.blob();
  let name = fallbackName || "下载文件";
  const disp = resp.headers.get("Content-Disposition") || "";
  const m = /filename\*=UTF-8''([^;]+)|filename="?([^";]+)"?/i.exec(disp);
  if (m) { try { name = decodeURIComponent(m[1] || m[2]); } catch (e) { name = m[1] || m[2]; } }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = name; a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  return name;
}
/* 产物/样品下载按钮：/api/ 地址走带令牌的 fetch blob，外部地址才用链接 */
function downloadButtonHtml(url, label, fallbackName) {
  if (!url) return "";
  if (String(url).startsWith("/api/") || String(url).startsWith("api/")) {
    return '<button type="button" class="btn btn-small" data-download-url="' +
      esc(url) + '" data-download-name="' + esc(fallbackName || "") + '">' +
      icon("download") + esc(label || "打开/下载") + "</button> ";
  }
  return '<a class="btn btn-small" href="' + esc(url) +
    '" target="_blank" rel="noopener">' + esc(label || "打开/下载") + "</a> ";
}
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest && ev.target.closest("[data-download-url]");
  if (!b) return;
  ev.preventDefault();
  setBusy(b, true, "下载中…");
  try {
    const name = await apiDownload(b.dataset.downloadUrl,
      b.dataset.downloadName || undefined);
    toast("已下载：" + name);
  } catch (err) { handleError(err, "下载失败"); }
  finally { setBusy(b, false); }
});
function missingListHtml(err) {
  const d = err.data || {};
  const items = [].concat(asArray(d, ["missing", "missing_items", "checks", "blockers"])).filter(Boolean);
  let html = "<p><strong>" + esc(fmtValue(err.message)) + "</strong></p>";
  if (items.length) {
    html += "<p>缺失 / 未通过项：</p><ul class=\"plain\">" + items.map((it) => {
      if (typeof it === "string") return "<li>" + esc(it) + "</li>";
      const name = it.name || it.id || "未命名检查项";
      return "<li><strong>" + esc(name) + "</strong>" +
        esc((it.detail ? "：" + it.detail : "") + (it.fix ? "。补齐方法：" + it.fix : "")) + "</li>";
    }).join("") + "</ul>";
  }
  html += "<p>请到「首次设置向导」按补齐方法处理后重新检测。本软件不会用模拟结果代替真实执行；查看数据与准备工作不受影响。</p>";
  return html;
}
function handleError(err, context) {
  if (err instanceof ApiError && err.status === 409) showModal("被门禁拦截，未执行", missingListHtml(err));
  else showModal(context || "操作失败", "<p>" + esc(fmtValue(err.message || err)) + "</p>");
}

/* ---------- 线 / 模型辅助 ---------- */
function lineById(id) { return state.lines.find((l) => String(l.id) === String(id)) || null; }
function lineName(id) {
  if (id == null || id === "") return "—";
  const l = lineById(id);
  return l ? (l.name || id) : String(id);
}
function modelOf(line) {
  if (!line) return { base_url: "", model: "", masked: "", verified: null,
    verified_at: "", has_key: null, allow_local: false, verified_expired: false };
  const m = (line.model_config && typeof line.model_config === "object") ? line.model_config
    : (line.model && typeof line.model === "object") ? line.model : {};
  let verified = null;
  for (const v of [m.verified, m.model_verified, line.model_verified, line.verified]) {
    if (typeof v === "boolean") { verified = v; break; }
  }
  let hasKey = null;
  for (const v of [m.has_api_key, m.has_key, line.has_api_key, line.has_key]) {
    if (typeof v === "boolean") { hasKey = v; break; }
  }
  const masked = m.api_key_masked || m.masked_api_key || line.api_key_masked ||
    (typeof m.api_key === "string" && m.api_key.includes("*") ? m.api_key : "") || "";
  if (hasKey === null && masked) hasKey = true;
  return { base_url: m.base_url || line.model_base_url || "",
    model: m.model || line.model_name || (typeof line.model === "string" ? line.model : "") || "",
    masked, verified,
    verified_at: m.verified_at || line.model_verified_at || line.verified_at || "",
    has_key: hasKey,
    allow_local: !!(m.allow_local || line.allow_local),
    verified_expired: !!(m.verified_expired || line.verified_expired) };
}
function modelBadge(line) {
  const m = modelOf(line);
  if (m.verified === true) return '<span class="tag tag-ok">模型已验证</span>' +
    (m.verified_at ? ' <span class="muted small-note">' + esc(fmtTime(m.verified_at)) + "</span>" : "");
  if (m.verified_expired) return '<span class="tag tag-warn">Key 验证已过期，需重新检测</span>';
  if (m.verified === false) return '<span class="tag tag-bad">模型未验证</span>';
  if (m.has_key === false) return '<span class="tag tag-gray">未配置模型</span>';
  if (m.base_url || m.model) return '<span class="tag tag-warn">模型已配置（验证状态未知）</span>';
  return '<span class="tag tag-gray">未配置模型</span>';
}
function lineStatusTag(lineOrStatus) {
  const line = typeof lineOrStatus === "object" && lineOrStatus !== null ? lineOrStatus : null;
  const status = line ? line.status : lineOrStatus;
  const s = LINE_STATUS[status] || [status || "未知", "tag-gray"];
  let html = '<span class="tag ' + s[1] + '">' + esc(s[0]) + "</span>";
  const reason = line && (line.stop_reason || line.stopped_reason);
  if (reason && status !== "running" && status !== "active") {
    html += ' <span class="muted small-note">（' + esc(STOP_REASONS[reason] || reason) + "）</span>";
  }
  return html;
}
function gateMissingNames() {
  if (!state.setup) return ["检测结果未知"];
  return (state.setup.checks || []).filter((c) => !c.ok).map((c) => c.name || c.id);
}
function agentLockReason(line) {
  if (!state.ready) return "运行条件未就绪（缺：" + (gateMissingNames().join("、") || "见设置向导") + "），智能体执行已锁定";
  if (line) {
    if (line.status !== "running" && line.status !== "active") return "线未启动，请先启动该线";
    const m = modelOf(line);
    if (m.verified === false) return "该线模型未通过连通性检测，请到线设置检测并保存";
    if (m.has_key === false) return "该线未配置模型 Key，请到线设置填写并检测";
  }
  return "";
}
function isInvoiceLine(line) { return !!line && line.template === "invoice_ocr"; }
function taskRecords(t) {
  if (!t) return null;
  if (Array.isArray(t.records)) return t.records;
  if (t.input && typeof t.input === "object" && Array.isArray(t.input.records)) return t.input.records;
  return null;
}

/* ---------- records 解析（JSON / CSV） ---------- */
const CSV_HEADER_MAP = {
  date: "date", "日期": "date", "开票日期": "date",
  vendor: "vendor", "供应商": "vendor", "销售方": "vendor", "销方": "vendor",
  invoice_no: "invoice_no", "发票号": "invoice_no", "发票号码": "invoice_no",
  invoice_code: "invoice_code", "发票代码": "invoice_code",
  item: "item", "项目": "item", "货物": "item", "商品": "item",
  qty: "qty", quantity: "qty", "数量": "qty",
  unit_price: "unit_price", "单价": "unit_price",
  tax_rate: "tax_rate", "税率": "tax_rate",
  tax_amount: "tax_amount", "税额": "tax_amount",
  amount: "amount", "金额": "amount", "不含税金额": "amount",
  total: "total", "价税合计": "total", "合计": "total", "总金额": "total",
};
const NUMERIC_FIELDS = ["qty", "unit_price", "tax_rate", "tax_amount", "amount", "total"];
function parseCsv(text) {
  const rows = []; let row = [], cell = "", inQuotes = false;
  const src = String(text).replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  for (let i = 0; i < src.length; i++) {
    const ch = src[i];
    if (inQuotes) {
      if (ch === '"') { if (src[i + 1] === '"') { cell += '"'; i++; } else inQuotes = false; }
      else cell += ch;
    } else if (ch === '"') inQuotes = true;
    else if (ch === ",") { row.push(cell); cell = ""; }
    else if (ch === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; }
    else cell += ch;
  }
  if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
  return rows.filter((r) => r.some((c) => String(c).trim() !== ""));
}
function parseRecords(text) {
  const raw = String(text || "").trim();
  if (!raw) return null;
  let records = null;
  if (raw.startsWith("[") || raw.startsWith("{")) {
    let parsed;
    try { parsed = JSON.parse(raw); }
    catch (e) { throw new Error("records 不是合法 JSON：" + e.message); }
    records = Array.isArray(parsed) ? parsed
      : Array.isArray(parsed.records) ? parsed.records : null;
    if (!records) throw new Error("JSON 需为 records 数组，或包含 records 数组的对象。");
  } else {
    const rows = parseCsv(raw);
    if (rows.length < 2) throw new Error("CSV 需包含表头行与至少一行数据。");
    const headers = rows[0].map((h) => CSV_HEADER_MAP[String(h).trim()] || String(h).trim());
    records = rows.slice(1).map((r) => {
      const obj = {};
      headers.forEach((h, i) => { if (h) obj[h] = r[i] == null ? "" : String(r[i]).trim(); });
      return obj;
    });
  }
  records = records.map((r) => {
    if (!r || typeof r !== "object" || Array.isArray(r)) {
      throw new Error("每条 record 必须是对象（包含 date/vendor/invoice_no 等字段）。");
    }
    const out = Object.assign({}, r);
    for (const f of NUMERIC_FIELDS) {
      if (out[f] != null && out[f] !== "") {
        const n = Number(String(out[f]).replace(/[%¥,，\s]/g, ""));
        if (Number.isFinite(n)) out[f] = f === "tax_rate" && String(r[f]).includes("%") ? n / 100 : n;
      }
    }
    return out;
  });
  if (!records.length) throw new Error("records 为空：真实发票任务必须提供至少一条真实票据记录。");
  return records;
}
function recordsPreviewHtml(records) {
  if (!records) return "";
  const first = records[0] || {};
  return "已解析 " + records.length + " 条真实 records（首条：" +
    esc(fmtValue(first.invoice_no || first.vendor || first.date || "—")) + "）。";
}

/* ---------- 视图切换与分级锁定 ---------- */
const VIEW_TITLES = {
  office: ["办公室", "岗位按实际分配动态生成，形象与气泡绑定后端真实任务状态。"],
  setup: ["首次设置向导", "真实检测运行条件，缺什么补什么；未就绪只锁定智能体执行。"],
  dashboard: ["总控台看板", "各线状态、任务数、今日成本与待审批数（后端实时数据）。"],
  lines: ["线管理", "新建、复制、启停、导出/导入线；删除须走审批。"],
  "line-detail": ["线详情", "线设置、岗位卡、任务、共享收件箱、成本与结构化日志。"],
  interactions: ["跨线交互", "默认隔离；打开开关即授权该方向转交与共享，关闭即隔离。"],
  approvals: ["审批中心", "发布/付款/外发批准后待人工执行；其余高风险动作批准后由系统执行。"],
  knowledge: ["知识库", "本地资料导入与自动吸收，岗位执行自动检索引用；便携模式随移动硬盘走。"],
  capabilities: ["能力包库", "开源技能精选目录：自动匹配赋予岗位，按需安装，许可证逐项标注。"],
  mcp: ["MCP 市场", "精选目录离线可用，在线搜索官方 MCP Registry；安装前明示命令/许可证/权限。"],
  integrations: ["集成设置", "SKILL.md 互通、LiteLLM/Mem0/OpenHands 可选模块与本地模型，状态真实检测。"],
  sample: ["样品台账自检", "本地确定性校验引擎的真实计算，不是智能体执行。"],
  tasks: ["任务", "全部业务线任务总览：进度、状态、负责岗位一处看清。"],
  operations: ["运营中心", "一键诊断、3 分钟向导、成本看板、结果预览、定时任务、备份恢复、线健康度。"],
  modelpool: ["模型池", "免费优先、无缝切换到主力；注册引导与额度状态。"],
};
function showView(view) {
  if (view === "modelpool") {
    showView("setup");
    // 模型池是设置页内的卡片：导航高亮与标题仍显示「模型池」，
    // 不让用户以为点错了页（旧版高亮跳到首次向导、标题也变了）
    state.view = "modelpool";
    $$("#main-nav .nav-item").forEach((el) => {
      el.classList.toggle("active", el.dataset.view === "modelpool");
    });
    $("#page-title").textContent = VIEW_TITLES.modelpool[0];
    $("#page-subtitle").textContent = VIEW_TITLES.modelpool[1];
    const card = document.getElementById("model-pool-card");
    if (card) { card.open = true; card.dataset.userToggled = "1";
      setTimeout(() => card.scrollIntoView({ behavior: "smooth" }), 60); }
    loadModelPool();
    return;
  }
  state.view = view;
  $$(".view").forEach((el) => { el.hidden = el.id !== "view-" + view; });
  $$("#main-nav .nav-item").forEach((el) => {
    el.classList.toggle("active", el.dataset.view === view ||
      (view === "line-detail" && el.dataset.view === "lines"));
  });
  const t = VIEW_TITLES[view] || [view, ""];
  $("#page-title").textContent = t[0];
  $("#page-subtitle").textContent = t[1];
  applyGateBanner();
  if (office.scene) office.scene.setActive(view === "office");
  if (view === "office") { loadOffice(); }
  if (view === "dashboard") loadDashboard();
  if (view === "lines") { loadLines(); renderTemplateCards(); }
  if (view === "interactions") loadLines().then(() => { fillLineSelects(); loadShareArtifacts(); loadCrossLinks(); });
  if (view === "approvals") loadApprovals();
  if (view === "knowledge") loadKnowledge();
  if (view === "capabilities") loadCapabilities();
  if (view === "mcp") loadMcp(false);
  if (view === "integrations") loadIntegrations();
  if (view === "tasks") loadTasksOverview();
  if (view === "operations") loadOperations();
}
function applyGateBanner() {
  if (!state.setup) return;
  if (!state.ready && state.view !== "setup") {
    showBanner("运行条件未就绪（缺：" + (gateMissingNames().join("、") || "见设置向导") +
      "）：可查看数据与做准备工作，智能体任务执行已锁定。请到「首次设置向导」补齐。", "warn");
  } else if (state.ready) {
    showBanner("");
  } else {
    showBanner("");
  }
}
/* 设置页未就绪时折叠次要卡片（模型池/样品自检/关于），先聚焦两步；
   用户手动展开/收起后尊重其选择，不被刷新折回。 */
function applySetupFolds() {
  ["model-pool-card", "sample-selfcheck-card", "about-settings"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el || el.tagName !== "DETAILS") return;
    if (!el.dataset.foldBound) {
      el.dataset.foldBound = "1";
      el.addEventListener("toggle", () => {
        if (el.dataset.programmatic) { delete el.dataset.programmatic; return; }
        el.dataset.userToggled = "1";
      });
    }
    if (el.dataset.userToggled) return;
    const wantOpen = !!state.ready;
    if (el.open !== wantOpen) {
      el.dataset.programmatic = "1";
      el.open = wantOpen;
    }
  });
}
function applyGate() {
  const badge = $("#gate-badge");
  /* 分级锁定：导航不禁用，只锁执行 */
  $$("#main-nav .nav-item").forEach((el) => { el.disabled = false; });
  $("#setup-lock-note").hidden = state.ready;
  $("#setup-ready-note").hidden = !state.ready;
  if (!state.setup) {
    badge.className = "gate-badge gate-unknown";
    badge.textContent = "正在检测运行条件…";
  } else if (state.ready) {
    badge.className = "gate-badge gate-ready";
    badge.textContent = "● 运行条件就绪";
  } else {
    badge.className = "gate-badge gate-locked";
    badge.textContent = "● 未就绪（执行锁定）";
    badge.title = "缺：" + (gateMissingNames().join("、") || "见设置向导");
  }
  applyGateBanner();
  applySetupFolds();
}

/* ---------- 1. 设置向导 ---------- */
const CHECK_GUIDANCE = {
  sandbox: "沙箱模式三选一：本地沙箱（默认，无需 Docker，勾选确认风险后解锁）；Docker 沙箱（可选增强，需 Docker Desktop 运行中）；云沙箱（预留，未接入，选它不能解锁）。在上方「沙箱模式」区切换并保存，门禁即时按新模式判定。",
  docker: "仅 Docker 沙箱模式需要：到官方站点 docker.com 下载 Docker Desktop（文档 docs.docker.com）；Windows 需 WSL2 与虚拟化，装完重启并启动 Docker Desktop，等鲸鱼图标稳定运行后再重新检测。只安装未启动守护进程仍不通过。不想装 Docker 可切换本地沙箱模式。",
  model_api: "在下方选服务商预设（DeepSeek/豆包/OpenAI 兼容），填 Key 与模型名，选择保存到线，点「检测并保存到线」一步完成。Key 去服务商官方平台创建，先确认账户有余额。",
  deerflow_vendor: "内置智能体运行时文件不完整，请重新安装本软件或联系提供方补齐，不要用模拟模式绕过。",
  data_dir_writable: "数据目录不可写：请确认安装目录/数据目录有写入权限，不要装在受限目录后无权限运行。",
  python_runtime: "运行环境异常，请重新安装本软件。",
};
function translateDetail(detail) {
  const d = String(detail || "");
  const hints = [];
  if (/connection refused|errno 111/i.test(d)) hints.push("连接被拒绝：服务未启动或地址/端口不对");
  if (/timed out|timeout/i.test(d)) hints.push("连接超时：网络不通或服务无响应");
  if (/\b401\b|unauthorized|invalid api key/i.test(d)) hints.push("鉴权失败：Key 不对或已失效");
  if (/\b404\b|not found/i.test(d)) hints.push("接口或模型不存在：核对接口地址与模型名");
  if (/\b402\b|insufficient|balance/i.test(d)) hints.push("余额不足：请到服务商后台充值");
  if (/docker/i.test(d) && /not|no such|cannot|failed/i.test(d)) hints.push("Docker 未安装或守护进程未启动");
  if (/fake-?ip|198\.18\./i.test(d)) hints.push("这是代理软件（如 Clash）的 fake-IP 域名解析，不是内网地址；" +
    "已按公网加密接口处理。若你没开代理，请检查本机 DNS/代理设置");
  if (/allow_local|内网|私网|本地地址/i.test(d)) hints.push("该地址在本机/局域网：确为本地模型（如 Ollama）时，" +
    "请勾选「这是本地 / 内网模型」再检测；公网服务商地址不要勾");
  if (/验证已过期|verified_expired/i.test(d)) hints.push("Key 验证结论 24 小时有效，过期后点顶栏「一键重新检测」即可，不用重填 Key");
  return hints.length ? "（" + hints.join("；") + "）" : "";
}
/* ---------- 界面主题（右上角下拉 + 设置向导预览卡，两处同步） ----------
   ink 墨夜（默认）/ cloud 云白 / forest 森系 / sunset 落日 /
   system 跟随系统（深->ink，浅->cloud，监听 matchMedia 实时切换）。
   选择经 PUT /api/setup/theme 落全局设置库；localStorage 只作首屏
   防闪烁镜像，读不到/非法一律默认 ink。右上角控件在所有页面
   顶栏一致可见（3D 场景/动效开关旁），与设置页主题卡共用
   selectTheme，applyTheme 统一同步两处选中状态。 */
const THEME_OPTIONS = [
  ["ink", "墨夜", "深石墨 · 青色强调"], ["cloud", "云白", "浅灰白 · 柔和蓝"],
  ["forest", "森系", "深绿 · 暖木"], ["sunset", "落日", "深梅紫 · 暖橙"],
  ["system", "跟随系统", "随系统深浅自动切换"],
];
/* 纯函数（可测）：主题选择 + 系统是否深色 -> 实际应用的主题 id */
/* resolveTheme:start */
function resolveTheme(choice, prefersDark) {
  if (choice === "system") return prefersDark ? "ink" : "cloud";
  if (["ink", "cloud", "forest", "sunset"].includes(choice)) return choice;
  return "ink";
}
/* resolveTheme:end */
function validThemeChoice(choice) {
  return THEME_OPTIONS.some(([id]) => id === choice) ? choice : "ink";
}
function systemPrefersDark() {
  return !!(window.matchMedia &&
    window.matchMedia("(prefers-color-scheme: dark)").matches);
}
function applyTheme(choice) {
  const valid = validThemeChoice(choice);
  state.themeChoice = valid;
  const resolved = resolveTheme(valid, systemPrefersDark());
  document.documentElement.dataset.theme = resolved;
  try { localStorage.setItem("mla-theme", valid); } catch (e) { /* 镜像失败不阻塞 */ }
  try {
    if (typeof office !== "undefined" && office.scene &&
        typeof office.scene.setTheme === "function") {
      office.scene.setTheme(resolved);
    }
  } catch (e) { /* 3D 尚未就绪/无 setTheme 时不报错，建场景后会再应用 */ }
  syncThemeUI(valid);
  return resolved;
}
/* 同步右上角主题控件与设置页主题卡的选中状态（任一入口切换都走这里） */
function syncThemeUI(choice) {
  const valid = validThemeChoice(choice);
  const opt = THEME_OPTIONS.find(([id]) => id === valid) || THEME_OPTIONS[0];
  const label = $("#theme-switcher-label");
  if (label) label.textContent = "主题 · " + opt[1];
  const dot = $("#theme-switcher-dot");
  if (dot) dot.className = "theme-dot theme-dot-" + valid;
  $$("#theme-menu [data-theme-choice]").forEach((item) => {
    const on = item.dataset.themeChoice === valid;
    item.classList.toggle("selected", on);
    item.setAttribute("aria-checked", String(on));
  });
  $$("#theme-settings [data-theme-choice]").forEach((card) => {
    const on = card.dataset.themeChoice === valid;
    card.classList.toggle("selected", on);
    card.setAttribute("aria-pressed", String(on));
  });
}
function renderThemeMenu() {
  const menu = $("#theme-menu");
  if (!menu) return;
  menu.innerHTML = '<div class="theme-menu-head">界面主题</div>' +
    THEME_OPTIONS.map(([id, label, desc]) =>
      '<button type="button" class="theme-menu-item" role="menuitemradio" ' +
      'aria-checked="false" data-theme-choice="' + id + '">' +
      '<span class="theme-dot theme-dot-' + id + '" aria-hidden="true"></span>' +
      '<span class="theme-menu-text"><span class="theme-menu-name">' +
      esc(label) + '</span><span class="theme-menu-desc">' +
      esc(desc || "") + "</span></span>" +
      '<span class="theme-menu-check" aria-hidden="true">' + icon("check") + '</span>' +
      "</button>").join("");
  $$("[data-theme-choice]", menu).forEach((item) =>
    item.addEventListener("click", () => {
      closeThemeMenu();
      selectTheme(item.dataset.themeChoice);
    }));
  syncThemeUI(state.themeChoice || "ink");
}
function closeThemeMenu() {
  const menu = $("#theme-menu");
  const btn = $("#theme-switcher-btn");
  if (menu) menu.hidden = true;
  if (btn) btn.setAttribute("aria-expanded", "false");
}
let themeSwitcherBound = false;
function bindThemeSwitcher() {
  if (themeSwitcherBound) return;
  const btn = $("#theme-switcher-btn");
  const menu = $("#theme-menu");
  if (!btn || !menu) return;
  themeSwitcherBound = true;
  renderThemeMenu();
  btn.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const open = menu.hidden;
    menu.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
    if (open) syncThemeUI(state.themeChoice || "ink");
  });
  document.addEventListener("click", (ev) => {
    if (!menu.hidden && !ev.target.closest(".theme-switcher")) {
      closeThemeMenu();
    }
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && !menu.hidden) {
      closeThemeMenu();
      btn.focus();
    }
  });
}
let themeMediaBound = false;
function bindSystemThemeListener() {
  if (themeMediaBound || !window.matchMedia) return;
  themeMediaBound = true;
  const mq = window.matchMedia("(prefers-color-scheme: dark)");
  const onChange = () => {
    if (state.themeChoice === "system") applyTheme("system");
  };
  if (mq.addEventListener) mq.addEventListener("change", onChange);
  else if (mq.addListener) mq.addListener(onChange);
}
async function initThemeFromServer() {
  bindThemeSwitcher(); /* 右上角主题下拉（所有页面顶栏一致可见） */
  let cached = "ink";
  try { cached = validThemeChoice(localStorage.getItem("mla-theme")); }
  catch (e) { cached = "ink"; }
  applyTheme(cached); /* 先应用镜像/默认，避免闪烁 */
  bindSystemThemeListener();
  try {
    const data = await api("GET", "/api/setup/theme");
    applyTheme(data && data.theme);
  } catch (e) { /* 读不到设置保持镜像/默认 ink，不阻塞启动 */ }
}
function renderThemeSettings(themeData) {
  const anchor = $("#sandbox-settings") || $("#setup-checks");
  if (!anchor) return;
  let host = $("#theme-settings");
  if (!host) {
    host = document.createElement("div");
    host.id = "theme-settings";
    host.className = "theme-settings";
    anchor.insertAdjacentElement("afterend", host);
  }
  const current = validThemeChoice(
    (themeData && themeData.theme) || state.themeChoice);
  if (state.themeChoice !== current) applyTheme(current);
  host.innerHTML = "<h3>界面主题</h3>" +
    '<p class="muted small-note">点选即时切换并保存，下次打开自动应用；' +
    "跟随系统时按系统深浅色在墨夜/云白间实时切换。</p>" +
    '<div class="theme-grid">' + THEME_OPTIONS.map(([id, label, desc]) =>
      '<button type="button" class="theme-card' +
      (id === current ? " selected" : "") + '" data-theme-choice="' + id +
      '" aria-pressed="' + (id === current) + '">' +
      '<span class="theme-swatch theme-swatch-' + id + '"></span>' +
      '<span class="theme-name">' + esc(label) + "</span>" +
      '<span class="theme-desc">' + esc(desc || "") + "</span>" +
      "</button>").join("") + "</div>" +
    '<div id="theme-save-result" aria-live="polite"></div>';
  $$("[data-theme-choice]", host).forEach((card) =>
    card.addEventListener("click", () =>
      selectTheme(card.dataset.themeChoice)));
}
/* ---------- 软件版本（单一来源 app/version.py，经 /api/version 读取） ----------
   界面各处 [data-app-version] 与窗口标题统一由此填充；静态 HTML 里的
   v1.0.1 只是接口返回前的兜底，测试校验其与版本源一致。 */
async function initVersion() {
  try {
    const data = await api("GET", "/api/version");
    const label = data && (data.version_label ||
      (data.version ? "v" + data.version : ""));
    if (label) {
      $$("[data-app-version]").forEach((el) => { el.textContent = label; });
      document.title = (data.name || "智能办公室 Agent") + " " + label;
    }
    const dirEl = $("#about-data-dir");
    if (dirEl && data && data.data_dir) dirEl.textContent = data.data_dir;
  } catch (e) { /* 读不到版本保持静态兜底，不阻塞启动 */ }
}
async function selectTheme(choice) {
  const valid = validThemeChoice(choice);
  const previous = state.themeChoice || "ink";
  applyTheme(valid); /* 即时切换不刷新 */
  $$("#theme-settings [data-theme-choice]").forEach((card) => {
    const on = card.dataset.themeChoice === valid;
    card.classList.toggle("selected", on);
    card.setAttribute("aria-pressed", String(on));
  });
  try {
    const data = await api("PUT", "/api/setup/theme", { theme: valid });
    applyTheme(data && data.theme);
    renderThemeSettings(data);
  } catch (err) {
    applyTheme(previous); /* 落库失败回退，不假装已保存 */
    renderThemeSettings({ theme: previous });
    resultBox($("#theme-save-result"), false,
      "<strong>主题保存失败，已回退：</strong>" + esc(fmtValue(err.message)));
    toast("主题保存失败，已回退到原主题：" + fmtValue(err.message));
  }
}

/* ---------- 沙箱模式设置（动态渲染进向导，不依赖 index.html 结构） ----------
   local 默认无需 Docker，勾选确认风险才解锁；docker 可选增强；
   cloud 预留未接入，选它不解锁。保存走 PUT /api/setup/sandbox，
   后端回 setup 门禁，界面即时按新模式判定。 */
let sandboxDraft = null; /* 未保存的模式选择，loadSetup 重渲染时保留 */
function sandboxModeLabel(mode) {
  return { local: "本地沙箱（默认，无需 Docker）",
    docker: "Docker 沙箱（可选增强，隔离更强）",
    cloud: "云沙箱（预留，未接入）" }[mode] || mode;
}
function renderSandboxSettings(sb) {
  const checksBox = $("#setup-checks");
  if (!checksBox || !sb) return;
  let host = $("#sandbox-settings");
  if (!host) {
    host = document.createElement("div");
    host.id = "sandbox-settings";
    host.className = "sandbox-settings";
    checksBox.insertAdjacentElement("afterend", host);
  }
  const mode = sandboxDraft || sb.mode || "local";
  const ack = sb.risk_ack || {};
  const cloud = sb.cloud || {};
  const radio = (value, desc) =>
    '<label class="sandbox-mode-option">' +
    '<input type="radio" name="sandbox-mode" value="' + value + '"' +
    (mode === value ? " checked" : "") + "> <strong>" +
    esc(sandboxModeLabel(value)) + "</strong>" +
    '<span class="muted small-note"> ' + esc(desc) + "</span></label>";
  host.innerHTML =
    "<h3>第 1 步 · 沙箱模式（勾选确认后点保存）</h3>" +
    '<p class="muted small-note">当前生效：<strong>' +
    esc(sandboxModeLabel(sb.mode)) + "</strong>" +
    (sb.mode === "local"
      ? (ack.local_confirmed
        ? "；本地沙箱风险已确认（" + esc(fmtTime(ack.local_confirmed_at)) + "）"
        : "；本地沙箱风险尚未确认，智能体执行锁定")
      : "") + "。切换模式保存后，执行门禁即时按新模式判定。</p>" +
    radio("local", "DeerFlow 官方默认 LocalSandboxProvider；文件工具只挂本线「产物文件夹 / 资料文件夹」，命令工具禁用。") +
    radio("docker", "AioSandboxProvider 容器隔离，命令可在容器内执行；需 Docker Desktop 运行中。") +
    radio("cloud", "仅预留配置位，尚未接入；填写地址也不会解锁执行。") +
    '<div id="sandbox-local-risk" class="result-box result-warn sandbox-risk"' +
    (mode === "local" ? "" : " hidden") + ">" +
    "<strong>本地沙箱风险说明（确认后才解锁）</strong><p>" +
    esc(sb.risk_text || "") + "</p>" +
    (ack.local_confirmed
      ? '<p><span class="tag tag-ok">已确认</span> 确认时间：' +
        esc(fmtTime(ack.local_confirmed_at)) + "（切走再切回无需重复确认）</p>"
      : '<label><input type="checkbox" id="sandbox-risk-confirm"> ' +
        "我已阅读并理解上述风险，确认使用本地沙箱</label>") +
    "</div>" +
    '<div id="sandbox-cloud-fields"' + (mode === "cloud" ? "" : " hidden") + ">" +
    '<p class="muted small-note">' + esc(sb.cloud_note || "云沙箱尚未接入。") + "</p>" +
    '<label>云沙箱地址（预留）<input id="sandbox-cloud-endpoint" type="url" ' +
    'placeholder="https://…（未接入，填了也不解锁）" value="' +
    esc(cloud.endpoint || "") + '"></label>' +
    '<label>区域（预留）<input id="sandbox-cloud-region" type="text" value="' +
    esc(cloud.region || "") + '"></label>' +
    '<label>工作区编号（预留）<input id="sandbox-cloud-workspace" type="text" value="' +
    esc(cloud.workspace_id || "") + '"></label></div>' +
    '<div class="form-actions"><button type="button" class="btn btn-primary" ' +
    'id="btn-save-sandbox">保存沙箱模式</button></div>' +
    '<div id="sandbox-save-result" aria-live="polite"></div>';
  $$('input[name="sandbox-mode"]', host).forEach((el) =>
    el.addEventListener("change", () => {
      sandboxDraft = el.value;
      const risk = $("#sandbox-local-risk");
      const cloudBox = $("#sandbox-cloud-fields");
      if (risk) risk.hidden = el.value !== "local";
      if (cloudBox) cloudBox.hidden = el.value !== "cloud";
    }));
  const btn = $("#btn-save-sandbox", host);
  if (btn) btn.addEventListener("click", saveSandboxSettings);
  syncStaticDockerGuidance(sb.mode);
}
/* index.html 静态补齐指引含 Docker 段：非 docker 模式时改标题并隐藏
   Docker 段，避免本地模式界面仍像在要求装 Docker（另一路重做
   index.html 后此兼容逻辑可删）。 */
function syncStaticDockerGuidance(mode) {
  const readyNote = $("#setup-ready-note p");
  if (readyNote && /Docker/.test(readyNote.textContent)) {
    readyNote.textContent = "运行条件就绪，可以进入总控台。模型或沙箱模式状态变化时，执行会重新锁定并说明原因（查看与准备工作不受影响）。";
  }
  $$("#view-setup h2, #view-setup h3").forEach((h) => {
    if (/补齐指引/.test(h.textContent)) {
      h.textContent = mode === "docker"
        ? "补齐指引（Docker / 模型 Key）" : "补齐指引（模型 Key）";
    }
    if (/^Docker 沙箱运行时$/.test(h.textContent.trim())) {
      const show = mode === "docker";
      h.hidden = !show;
      let sib = h.nextElementSibling;
      if (sib && sib.tagName === "OL") sib.hidden = !show;
    }
  });
}
async function saveSandboxSettings() {
  const checked = $('input[name="sandbox-mode"]:checked');
  const mode = checked ? checked.value : "local";
  const resultEl = $("#sandbox-save-result");
  const acked = state.setup && state.setup.sandbox &&
    state.setup.sandbox.risk_ack &&
    state.setup.sandbox.risk_ack.local_confirmed;
  const confirmEl = $("#sandbox-risk-confirm");
  const confirmRisk = !!(confirmEl && confirmEl.checked);
  if (mode === "local" && !acked && !confirmRisk) {
    resultBox(resultEl, false,
      "<strong>尚未勾选确认本地沙箱风险，未保存。</strong>请阅读上方风险说明，勾选「我已阅读并理解上述风险」后再点保存；未确认时智能体执行保持锁定。");
    toast("未保存：请先勾选「我已阅读并理解上述风险，确认使用本地沙箱」。");
    if (confirmEl) {
      confirmEl.scrollIntoView({ behavior: "smooth", block: "center" });
      confirmEl.focus({ preventScroll: true });
    }
    return;
  }
  const btn = $("#btn-save-sandbox");
  setBusy(btn, true, "正在保存…");
  try {
    const payload = { mode, confirm_risk: mode === "local" && confirmRisk,
      cloud: {
        endpoint: ($("#sandbox-cloud-endpoint") || {}).value || "",
        region: ($("#sandbox-cloud-region") || {}).value || "",
        workspace_id: ($("#sandbox-cloud-workspace") || {}).value || "",
      } };
    const data = await api("PUT", "/api/setup/sandbox", payload);
    sandboxDraft = null;
    await loadSetup();
    const sb = (data && data.sandbox) || {};
    resultBox($("#sandbox-save-result"), true,
      "<strong>沙箱模式已保存：" + esc(sandboxModeLabel(sb.mode || mode)) + "。</strong>" +
      (mode === "cloud"
        ? "云沙箱未接入，智能体执行保持锁定（不假装可用）。"
        : state.ready
          ? "全部检测已通过，智能体执行已解锁。"
          : "门禁已按新模式重新判定，仍有未通过项见上方检测表。"));
    if (state.ready) toast("全部检测通过，智能体执行已解锁。");
  } catch (err) {
    resultBox(resultEl, false, "<strong>保存沙箱模式失败：</strong>" +
      esc(fmtValue(err.message)));
  } finally { setBusy(btn, false); }
}
function renderUpgradeStatus(upgrade) {
  const strip = $("#upgrade-strip");
  if (!strip) return;
  if (!upgrade || !upgrade.show_progress) { strip.hidden = true; return; }
  strip.hidden = false;
  $("#upgrade-title").textContent = upgrade.deferred
    ? "升级记录已延期（数据库被占用），软件已正常打开"
    : "已无缝升级到 " + (upgrade.version_label || upgrade.to_version || "");
  $("#upgrade-message").textContent = upgrade.message ||
    "业务线、任务、Key 设置与知识库索引已保留，无需重新吸收。";
  const percent = Math.max(0, Math.min(100, Number(upgrade.percent) || 0));
  $("#upgrade-progress-bar").style.width = percent + "%";
  $("#upgrade-steps").innerHTML = (upgrade.steps || []).map((step) =>
    '<span class="upgrade-step ' + esc(step.status || "") + '">' +
    esc(step.label || step.id || "") +
    (step.detail ? "：" + esc(step.detail) : "") + "</span>").join("");
  const kb = upgrade.knowledge || {};
  const backup = upgrade.backup_path
    ? "迁移前备份：" + upgrade.backup_path + "（保留最近 3 份）"
    : "本次无需迁移备份";
  $("#upgrade-backup").textContent = backup +
    " · 知识库 " + (kb.docs || 0) + " 份/" + (kb.chunks || 0) +
    " 段 · " + (kb.index_action || "索引直接沿用，未重新吸收");
}
document.addEventListener("click", (event) => {
  if (event.target && event.target.id === "btn-upgrade-dismiss") {
    $("#upgrade-strip").hidden = true;
  }
});
document.addEventListener("click", async (event) => {
  const btn = event.target.closest && event.target.closest("[data-test-pool-entry]");
  if (!btn || btn.disabled) return;
  const old = btn.textContent;
  btn.disabled = true; btn.textContent = "正在检测已保存的 API…";
  try {
    const pool = await api("POST", "/api/model-pool/entries/" +
      encodeURIComponent(btn.dataset.testPoolEntry) + "/test-connectivity",
      {}, { timeoutMs: 60000 });
    const r = pool.connectivity_result || {};
    toast(r.ok ? ("检测通过" + (r.synced_lines && r.synced_lines.length
      ? "，已自动同步到线：" + r.synced_lines.join("、") : ""))
      : ("检测失败：" + (r.detail || "见模型池状态")));
    await loadSetup();
    if (typeof loadModelPool === "function") loadModelPool();
  } catch (e) {
    toast("检测失败：" + (e.message || e));
    btn.disabled = false; btn.textContent = old;
  }
});
async function loadSetup() {
  const box = $("#setup-checks");
  try {
    const data = await api("GET", "/api/setup/status");
    state.setup = data;
    state.ready = !!data.ready;
    const checks = data.checks || [];
    if (!checks.length) {
      box.innerHTML = '<p class="empty">后端未返回检测项，无法确认就绪状态，智能体执行保持锁定。</p>';
      state.ready = false;
    } else {
      box.innerHTML = checks.map((c) => `
        <div class="check-row">
          <div class="check-icon ${c.ok ? "ok" : "bad"}">${icon(c.ok ? "check" : "x")}</div>
          <div class="check-main">
            <span class="check-name">${esc(c.name || c.id)}</span>
            <span class="tag ${c.ok ? "tag-ok" : "tag-bad"}">${c.ok ? "通过" : "未通过"}</span>
            ${c.connectivity_status && c.connectivity_status !== "ok" ? `<span class="tag tag-warn">${esc({saved_untested:"已保存，未检测",failed:"已保存，检测失败",expired:"检测已过期",not_saved:"未保存"}[c.connectivity_status] || c.connectivity_status)}</span>` : ""}
            ${c.detail ? `<div class="check-detail">${esc(fmtValue(c.detail))}${esc(translateDetail(c.detail))}</div>` : ""}
            ${c.action && c.action.type === "test_pool_entry" ? `<div class="form-actions"><button type="button" class="btn btn-primary" data-test-pool-entry="${esc(c.action.entry_id)}">${esc(c.action.label || "一键检测已保存的 API")}</button></div>` : ""}
            ${!c.ok ? `<div class="check-fix"><strong>怎么补齐：</strong>${esc(c.fix || CHECK_GUIDANCE[c.id] || "见下方补齐指引。")}${c.fix && CHECK_GUIDANCE[c.id] ? '<details class="check-guidance-fold"><summary>详细说明</summary>' + esc(CHECK_GUIDANCE[c.id]) + "</details>" : ""}</div>` : ""}
          </div>
        </div>`).join("");
    }
    const meta = [];
    if (data.version) meta.push("版本：" + data.version);
    if (data.data_dir) meta.push("数据目录：" + data.data_dir);
    $("#setup-meta").textContent = meta.join("　");
    const dirEl = $("#about-data-dir");
    if (dirEl && data.data_dir) dirEl.textContent = data.data_dir;
    if (data.version) {
      $$("[data-app-version]").forEach((el) => {
        el.textContent = data.version;
      });
    }
    renderUpgradeStatus(data.upgrade);
    renderSandboxSettings(data.sandbox);
    renderThemeSettings(data.theme);
  } catch (err) {
    state.setup = null;
    state.ready = false;
    box.innerHTML = '<div class="result-box result-bad">检测失败：' + esc(fmtValue(err.message)) +
      "<br>在拿到真实检测结果之前，智能体执行保持锁定，不会假装就绪；查看与准备工作仍可进行。</div>";
    showBanner("无法获取设置检测结果：" + fmtValue(err.message), "bad");
  }
  applyGate();
  loadLinesForSetup();
}
/* Key 验证过期（24 小时）顶栏提示：逐线读完整配置判定，一键用已保存 Key 重检 */
let keyExpiryChecking = false;
async function refreshKeyExpiry() {
  const strip = $("#key-expiry-strip");
  if (!strip || keyExpiryChecking) return;
  keyExpiryChecking = true;
  try {
    const lines = state.lines || [];
    const expired = [];
    for (const l of lines) {
      try {
        const full = await api("GET", "/api/lines/" + encodeURIComponent(l.id));
        const m = modelOf(full);
        if (m.verified_expired) expired.push({ id: l.id, name: full.name || l.name || l.id });
      } catch (e) { /* 单线读取失败不阻塞其余判定 */ }
    }
    state.expiredKeyLines = expired;
    if (!expired.length) { strip.hidden = true; return; }
    $("#key-expiry-text").textContent =
      "模型 Key 验证已过期（验证结论 24 小时有效）：" +
      expired.map((x) => "线「" + x.name + "」").join("、") +
      "。点右侧一键重新检测即可，用已保存的 Key，不用重填。";
    strip.hidden = false;
  } finally { keyExpiryChecking = false; }
}
async function recheckExpiredKeys(btn) {
  const expired = state.expiredKeyLines || [];
  if (!expired.length) { toast("没有验证过期的线。"); return; }
  setBusy(btn, true, "重新检测中…");
  const okNames = [], failNames = [];
  try {
    for (const l of expired) {
      try {
        const data = await api("POST", "/api/setup/check-model",
          { line_id: l.id }, { timeoutMs: 60000 });
        if (data && data.ok) okNames.push(l.name);
        else failNames.push(l.name + "（" +
          fmtValue((data && (data.detail || data.error)) || "检测未通过") + "）");
      } catch (e) { failNames.push(l.name + "（" + fmtValue(e.message) + "）"); }
    }
    if (okNames.length) {
      toast("已重新检测通过：" + okNames.join("、") + "，验证有效期已刷新。");
    }
    if (failNames.length) {
      showModal("部分线重新检测未通过",
        "<p>以下线用已保存 Key 检测未通过，验证状态未刷新：</p><ul class=\"plain\">" +
        failNames.map((x) => "<li>" + esc(x) + "</li>").join("") +
        "</ul><p>请到「首次设置向导」核对接口地址、Key 与账户余额后重试。</p>");
    }
    await loadSetup();
    await refreshKeyExpiry();
  } finally { setBusy(btn, false); }
}
async function loadLinesForSetup() {
  try {
    const lines = asArray(await api("GET", "/api/lines"), ["lines"]);
    state.lines = lines;
    const sel = $("#setup-save-line");
    const cur = sel.value;
    sel.innerHTML = '<option value="">（不选择则新建线）</option>' + lines.map((l) =>
      `<option value="${esc(l.id)}">${esc(l.name || l.id)}</option>`).join("");
    sel.value = cur;
    fillLineSelects();
    refreshKeyExpiry();
  } catch (e) { /* 向导阶段线列表失败不阻塞检测展示 */ }
}
function applyPreset(presetKey, baseInput, modelInput, noteEl) {
  const p = PROVIDER_PRESETS[presetKey] || PROVIDER_PRESETS.custom;
  if (p.base_url) baseInput.value = p.base_url;
  if (p.model) modelInput.value = p.model;
  if (presetKey === "doubao") modelInput.placeholder = "填控制台模型名或接入点 ID（如 ep-…）";
  if (noteEl) noteEl.textContent = p.note;
}
/* 检测模型：成功返回后端数据（含 verification_token）；失败返回 null 并已展示原因。
   带 line_id 时后端可能直接保存并标记 verified（data.saved）。 */
async function checkModelRequest(values, lineId) {
  const payload = Object.assign({}, values);
  if (lineId) payload.line_id = lineId;
  const data = await api("POST", "/api/setup/check-model", payload);
  return data;
}
/* fake-IP 人话提示：后端 warning/fake_ip 字段 -> 一句人话 */
function fakeIpNoteHtml(data) {
  if (!data || !(data.fake_ip || /fake-?ip|198\.18\./i.test(
      String(data.warning || data.detail || "")))) return "";
  return '<br><span class="warn-text">提示：检测到代理软件（如 Clash）的 ' +
    "fake-IP 域名解析——这不是内网地址，已按公网加密接口放行。" +
    "如果你并没有使用代理，请检查本机 DNS / 代理设置后再试。</span>";
}
function checkFailHtml(data) {
  const detail = data && (data.detail || data.error || data.message);
  return "<strong>连通性检测未通过，未保存任何配置。</strong>" +
    (detail ? "<br>" + esc(fmtValue(detail)) + esc(translateDetail(detail)) : "<br>后端未返回详情。") +
    "<br>请核对接口地址（DeepSeek/OpenAI 通常以 /v1 结尾，豆包为 /api/v3）、Key 是否完整、模型名是否存在、账户是否有余额后重试。" +
    fakeIpNoteHtml(data);
}
/* 一步完成：检测 + 保存到线（已有线或新建线） */
async function wizardCheckAndSave(ev) {
  ev.preventDefault();
  const f = $("#form-check-model");
  const resultEl = $("#check-model-result");
  const values = {
    base_url: f.base_url.value.trim(),
    api_key: f.api_key.value,
    model: f.model.value.trim(),
    allow_local: !!(f.allow_local && f.allow_local.checked),
  };
  if (!values.base_url || !values.api_key || !values.model) {
    const fold = $("#setup-base-url-fold");
    if (!values.base_url && fold) fold.open = true;
    resultBox(resultEl, false, "请填好接口地址、API Key 与模型名（接口地址在上方折叠区，选预设会自动填）。");
    return;
  }
  let lineId = $("#setup-save-line").value;
  const newName = $("#setup-new-line-name").value.trim();
  if (!lineId && !newName) {
    resultBox(resultEl, false, "请选择保存到已有线，或填写新线名称。检测与保存同一步完成，不会先保存未检测的配置。");
    return;
  }
  const btn = $("#btn-check-model");
  setBusy(btn, true, "正在真实检测并保存…");
  try {
    /* 已有线：带 line_id 检测；新建线：先检测拿到 verification_token 再建线保存 */
    const data = await checkModelRequest(values, lineId || null);
    if (!data || !data.ok) {
      resultBox(resultEl, false, checkFailHtml(data));
      return;
    }
    const token = data.verification_token || data.token || null;
    if (!lineId) {
      const created = await api("POST", "/api/lines", {
        name: newName, goal: "", template: $("#setup-new-line-template").value,
        budget_daily_cny: DEFAULT_BUDGET_CNY,
      });
      lineId = created && (created.id || (created.line && created.line.id));
      if (!lineId) throw new Error("检测已通过、新线已建，但后端未返回线 ID，模型配置未保存。请到线管理打开该线重新填写。");
      $("#setup-save-line").value = lineId;
    }
    if (!(data.saved === true && !token)) {
      if (token) {
        await api("PUT", "/api/lines/" + encodeURIComponent(lineId),
          { model_config: values, verification_token: token });
      } else {
        /* 后端未返回 verification_token 时，带 line_id 再检测一次由后端保存并标记 verified，
           避免普通 PUT 清零验证状态；用户仍是一步操作 */
        const again = await checkModelRequest(values, lineId);
        if (!again || !again.ok) {
          resultBox(resultEl, false, checkFailHtml(again));
          return;
        }
        if (again.saved !== true && !again.verification_token) {
          await api("PUT", "/api/lines/" + encodeURIComponent(lineId),
            { model_config: values });
        } else if (again.verification_token) {
          await api("PUT", "/api/lines/" + encodeURIComponent(lineId),
            { model_config: values, verification_token: again.verification_token });
        }
      }
    }
    /* 回读校验：保存不清零、verified 真实为真才报成功 */
    const line = await api("GET", "/api/lines/" + encodeURIComponent(lineId));
    const m = modelOf(line);
    f.api_key.value = "";
    await loadSetup();
    if (m.verified === false) {
      resultBox(resultEl, false, "<strong>检测通过但保存后回读仍为未验证，未解锁。</strong>" +
        "请重试「检测并保存到线」；若反复出现，请把本提示反馈给维护者（后端保存清零了验证状态）。");
      return;
    }
    resultBox(resultEl, true, "<strong>检测通过，模型配置已保存到线「" + esc(line.name || lineId) + "」。</strong>" +
      (data.detail ? "<br>" + esc(fmtValue(data.detail)) : "") +
      fakeIpNoteHtml(data) +
      (state.ready ? "<br>全部检测已通过，智能体执行已解锁。" :
        "<br>模型项已补齐，但仍有其他未通过项（见上方检测表），智能体执行继续锁定。"));
    if (state.ready) toast("全部检测通过，智能体执行已解锁。");
  } catch (err) {
    resultBox(resultEl, false, "<strong>检测并保存失败：</strong>" + esc(fmtValue(err.message)) +
      esc(translateDetail(err.message)));
  } finally { setBusy(btn, false); }
}

/* ---------- 样品线（向导自检与样品页共用，只走样品入口） ---------- */
function artifactLinkHtml(label, path, url) {
  let html = "<li><strong>" + esc(label) + "：</strong>";
  if (url) {
    html += downloadButtonHtml(url, "打开/下载",
      path ? String(path).split(/[\\/]/).pop() : label);
  }
  if (path) {
    html += '<span class="mono">' + esc(path) + "</span> " +
      '<button type="button" class="btn btn-small" data-copy-path="' + esc(path) + '">复制路径</button>';
  }
  return html + "</li>";
}
function sampleResultHtml(data) {
  data = data || {};
  const anomalies = asArray(data, ["anomalies", "anomaly_list", "issues", "exceptions"]);
  /* 主字段：csv_path / anomalies_csv_path / xlsx_path */
  const fileItems = [];
  if (data.csv_path) fileItems.push(["台账 CSV", data.csv_path, data.csv_download_url || data.csv_url]);
  if (data.anomalies_csv_path) fileItems.push(["异常清单 CSV", data.anomalies_csv_path, data.anomalies_csv_download_url]);
  if (data.xlsx_path) fileItems.push(["台账 XLSX", data.xlsx_path, data.xlsx_download_url || data.xlsx_url]);
  if (!fileItems.length) {
    for (const a of asArray(data, ["artifacts", "files", "outputs"])) {
      if (typeof a === "string") fileItems.push(["产物", a, null]);
      else if (a) fileItems.push([a.label || a.name || "产物", a.path || a.file || a.name, a.download_url || a.url]);
    }
    for (const p of (data.artifact_paths || [])) fileItems.push(["产物", p, null]);
  }
  let html = '<div class="result-box result-info"><strong>本地校验自检完成</strong>（确定性计算，不是智能体执行）。';
  if (data.summary_text) html += "<br>" + esc(data.summary_text);
  else if (data.summary != null) html += "<br>" + esc(fmtValue(data.summary));
  if (data.note) html += "<br>" + esc(fmtValue(data.note));
  if (data.xlsx_note) html += "<br>" + esc(fmtValue(data.xlsx_note));
  const total = data.total != null ? data.total : data.invoice_count;
  if (total != null && !(data.summary && typeof data.summary === "object")) {
    html += "<br>票据总数：" + esc(total);
  }
  html += "<br>异常数量：" + anomalies.length + "</div>";
  html += "<h3>异常清单</h3>";
  if (!anomalies.length) {
    html += '<p class="empty">未发现异常。</p>';
  } else {
    html += '<div class="table-wrap"><table><thead><tr><th>票据</th><th>异常类型</th><th>说明</th></tr></thead><tbody>' +
      anomalies.map((a) => {
        if (typeof a === "string") return '<tr><td colspan="3">' + esc(a) + "</td></tr>";
        const type = a.type || a.kind || a.rule || "";
        return "<tr><td>" + esc(a.invoice_no || a.invoice_id || a.id || a.file || "—") +
          (a.vendor ? '<div class="muted">' + esc(a.vendor) + "</div>" : "") +
          "</td><td>" + esc(a.type_label || ANOMALY_TYPES[type] || type || "—") +
          "</td><td>" + esc(fmtValue(a.detail || a.message || a.description || a)) + "</td></tr>";
      }).join("") + "</tbody></table></div>";
  }
  html += "<h3>产物文件</h3>";
  if (fileItems.length) {
    html += '<ul class="plain">' + fileItems.map(([label, path, url]) =>
      artifactLinkHtml(label, path, url)).join("") + "</ul>";
    if (!fileItems.some(([, , url]) => url)) {
      html += '<p class="muted small-note">后端未提供产物下载接口，请复制路径到本机文件管理器打开。</p>';
    }
  } else {
    html += '<p class="empty">后端未返回产物路径（csv_path/xlsx_path 均为空）。</p>';
  }
  return html;
}
async function runSample(resultEl, btn) {
  setBusy(btn, true, "本地校验引擎运行中…");
  try {
    const data = await api("POST", "/api/sample/invoice-ledger/run",
      office.lineId ? { line_id: office.lineId } : {});
    resultEl.innerHTML = sampleResultHtml(data || {});
    loadOffice();
  } catch (err) {
    resultEl.innerHTML = '<div class="result-box result-bad">样品自检失败：' + esc(fmtValue(err.message)) + "</div>";
  } finally { setBusy(btn, false); }
}

/* ---------- 模板展示（后端数据为准） ---------- */
function normalizeTemplate(id, t) {
  t = t || {};
  const listText = (v) => asArray({ v }, ["v"]).map((x) =>
    typeof x === "string" ? x
      : [x.name || x.title || x.role, x.responsibility || x.description || x.duty]
          .filter(Boolean).join("：")).filter(Boolean);
  return {
    id,
    name: t.name || t.title || TEMPLATE_NAMES[id] || id,
    description: t.description || t.summary || "",
    roles: listText(t.roles || t.role_cards),
    example_tasks: listText(t.example_tasks || t.sample_tasks || t.examples || t.tasks),
    deliverables: listText(t.deliverables || t.outputs),
  };
}
async function loadTemplates() {
  try {
    const data = await api("GET", "/api/templates");
    const items = asArray(data, ["templates", "items"]);
    const map = {};
    if (items.length) {
      for (const t of items) {
        const id = t.id || t.key || t.template;
        if (id) map[id] = normalizeTemplate(id, t);
      }
    } else if (data && typeof data === "object") {
      for (const id of Object.keys(TEMPLATE_NAMES)) {
        if (data[id]) map[id] = normalizeTemplate(id, data[id]);
      }
    }
    state.templates = Object.keys(map).length ? map : null;
  } catch (e) {
    state.templates = null; /* 后端未提供模板接口时用内置说明展示差异 */
  }
  renderTemplateCards();
  updateTemplatePreviews();
}
function templateInfo(id) {
  if (state.templates && state.templates[id]) return state.templates[id];
  return normalizeTemplate(id, TEMPLATE_FALLBACK[id] || {});
}
function templatePreviewHtml(id) {
  const t = templateInfo(id);
  const parts = [];
  if (t.description) parts.push("<p>" + esc(t.description) + "</p>");
  if (t.roles.length) parts.push("<p><strong>预置岗位：</strong>" + esc(t.roles.join("；")) + "</p>");
  if (t.example_tasks.length) parts.push("<p><strong>任务示例：</strong>" + esc(t.example_tasks.join("；")) + "</p>");
  if (t.deliverables.length) parts.push("<p><strong>交付物：</strong>" + esc(t.deliverables.join("；")) + "</p>");
  return parts.join("");
}
function toggleSwitchHtml(attrs, checked, onText, offText) {
  return '<label class="toggle-switch"><input type="checkbox" ' + attrs +
    (checked ? " checked" : "") + '><span class="track"></span>' +
    '<span class="toggle-text">' + esc(checked ? onText : offText) + "</span></label>";
}
async function renderTemplateCards() {
  const box = $("#template-cards");
  if (!box) return;
  try {
    const data = await api("GET", "/api/examples");
    const examples = asArray(data, ["examples"]);
    box.innerHTML = '<div class="example-list">' + examples.map((ex) =>
      '<div class="example-row' + (ex.enabled ? " on" : "") + '">' +
      '<div class="example-main"><h3>' + esc(ex.title) +
      (ex.enabled ? '<span class="badge-example">示例已打开</span>' : "") + "</h3>" +
      "<p>" + esc(ex.description) + "</p>" +
      '<div class="example-meta">' +
      (ex.roles || []).map((r) => '<span class="meta-chip">' + esc(r) + "</span>").join("") +
      (ex.deliverables || []).map((d) => '<span class="meta-chip">交付：' + esc(d) + "</span>").join("") +
      "</div></div>" +
      '<span class="btn-row"><button class="btn btn-small" data-template-new="' +
        esc(ex.key) + '">用此模板建线</button>' +
      toggleSwitchHtml('data-example-toggle="' + esc(ex.key) + '" aria-label="示例开关 ' +
        esc(ex.title) + '"', !!ex.enabled, "已打开", "已关闭") +
      "</span></div>").join("") +
      '<div class="example-row"><div class="example-main"><h3>空白线（自己搭）</h3>' +
      "<p>只有总控/研究/制作/审查基础岗位，业务流程自己搭；也可用新建向导填业务内容自动生成岗位。</p></div>" +
      '<button class="btn btn-primary" id="btn-blank-new-line">＋ 新建线</button></div></div>';
    $$("input[data-example-toggle]", box).forEach((el) =>
      el.addEventListener("change", () => toggleExample(el)));
    $$("[data-template-new]", box).forEach((el) =>
      el.addEventListener("click", () =>
        openLineWizard("create", null, el.dataset.templateNew)));
    const blankBtn = $("#btn-blank-new-line", box);
    if (blankBtn) blankBtn.addEventListener("click", () => openLineWizard("create"));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">示例加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}
async function toggleExample(el) {
  const key = el.dataset.exampleToggle;
  const enabled = el.checked;
  el.disabled = true;
  try {
    const data = await api("POST", "/api/examples/" + encodeURIComponent(key) + "/toggle",
      { enabled });
    toast(enabled ? "示例已打开：示例线已生成，去线列表或 3D 办公室看效果。"
                  : "示例已关闭，示例线已移除。");
    await loadLines(); renderTemplateCards();
    if (enabled && data && data.line && data.line.id) {
      office.lineId = data.line.id;
    }
  } catch (err) {
    if (err instanceof ApiError && err.status === 409 && !enabled) {
      const detail = (err.data && err.data.note) || err.message;
      if (confirm(detail + "\n\n确认关闭并移除这条示例线？")) {
        try {
          await api("POST", "/api/examples/" + encodeURIComponent(key) + "/toggle",
            { enabled: false, force: true });
          toast("示例已关闭，示例线已移除。");
          await loadLines(); renderTemplateCards();
          return;
        } catch (e2) { handleError(e2, "关闭示例失败"); }
      }
    } else {
      handleError(err, enabled ? "打开示例失败" : "关闭示例失败");
    }
    renderTemplateCards();
  } finally { el.disabled = false; }
}
/* ---------- 跨线交互开关 ---------- */
async function loadCrossLinks() {
  const box = $("#cross-links");
  if (!box) return;
  try {
    const data = await api("GET", "/api/interactions/links");
    const links = asArray(data, ["links"]);
    if (!links.length) {
      box.innerHTML = '<p class="empty">至少要有两条线才能设跨线交互。先去「线管理」打开一个示例或新建线。</p>';
      return;
    }
    box.innerHTML = links.map((l) =>
      '<div class="cross-link-row"><div class="cross-link-main">' +
      "<strong>" + esc(l.from_name) + '</strong><span class="arrow">→</span><strong>' +
      esc(l.to_name) + "</strong>" +
      '<div class="cross-link-note">' + (l.enabled
        ? "已授权：该方向任务转交与共享素材直接生效"
        : "隔离中：转交/共享需走审批中心") + "</div></div>" +
      toggleSwitchHtml('data-cross-toggle data-from="' + esc(l.from_line) +
        '" data-to="' + esc(l.to_line) + '" aria-label="跨线开关 ' +
        esc(l.from_name) + " 到 " + esc(l.to_name) + '"',
        !!l.enabled, "已打开", "已关闭") + "</div>").join("");
    $$("input[data-cross-toggle]", box).forEach((el) =>
      el.addEventListener("change", () => toggleCrossLink(el)));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">跨线关系加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}
async function toggleCrossLink(el) {
  el.disabled = true;
  try {
    const data = await api("POST", "/api/interactions/link", {
      from_line: el.dataset.from, to_line: el.dataset.to, enabled: el.checked,
    });
    toast(el.checked
      ? "跨线已打开：" + data.from_name + " → " + data.to_name + " 转交/共享直接生效。"
      : "跨线已关闭：" + data.from_name + " → " + data.to_name + " 恢复隔离。");
    loadCrossLinks();
  } catch (err) {
    handleError(err, "跨线开关失败");
    loadCrossLinks();
  } finally { el.disabled = false; }
}
function updateTemplatePreviews() {
  const createSel = $('#form-create-line select[name="template"]');
  if (createSel) $("#create-template-preview").innerHTML = templatePreviewHtml(createSel.value);
  const setupSel = $("#setup-new-line-template");
  if (setupSel) $("#setup-template-preview").innerHTML = templatePreviewHtml(setupSel.value);
}


/* ---------- 任务真实阶段进度（v1.3.2）：阶段刻度，非伪造百分比 ---------- */
function taskProgressHtml(t, compact) {
  const pr = t && t.progress;
  if (!pr || !Array.isArray(pr.segments)) return "";
  const segs = pr.segments.map((seg) =>
    `<span class="tp-seg tp-${esc(seg.state)}" title="${esc(seg.label)}"></span>`).join("");
  const meta = [pr.current_action, pr.elapsed ? "已用时 " + pr.elapsed : ""]
    .filter(Boolean).join(" · ");
  return `<div class="task-progress${compact ? " tp-compact" : ""}" role="img"
    aria-label="任务阶段：${esc(pr.stage_label || "")}。${esc(pr.note || "")}">
    <div class="tp-head"><span class="tp-stage">${esc(pr.stage_label || "")}</span>
    ${compact ? "" : `<span class="tp-note">${esc(pr.note || "")}</span>`}</div>
    <div class="tp-bar">${segs}</div>
    <div class="tp-labels">${pr.segments.map((seg) =>
      `<span class="${seg.state === "current" || seg.state === "rejected" || seg.state === "failed" ? "tp-on" : ""}">${esc(seg.label)}</span>`).join("")}</div>
    ${meta ? `<div class="tp-meta">${esc(meta)}</div>` : ""}
  </div>`;
}
function taskEventsHtml(t) {
  const evs = (t && t.progress && t.progress.events) || [];
  if (!evs.length) return "";
  return '<div class="task-events"><h4>过程记录</h4>' + evs.map((e) =>
    `<div class="task-event"><span class="task-event-time">${esc(fmtTime(e.ts))}</span>` +
    `<span class="task-event-dot kind-${esc(e.kind || "")}"></span>` +
    `<span>${esc(e.label || "")}</span></div>`).join("") + "</div>";
}
function lineFlowHtml(line) {
  const flow = line && line.flow;
  if (!flow || !flow.nodes || !flow.nodes.length) return "";
  const reject = (flow.edges || []).some((e) => e.kind === "reject" && e.active);
  const nodes = flow.nodes.map((n, i) => {
    const edge = (flow.edges || []).find((e) => e.from === i && e.kind === "handoff");
    return `<div class="flow-node flow-${esc(n.state)}">
      <span class="flow-dot"></span><strong>${esc(n.name)}</strong>
      <span class="flow-task">${esc(n.current_task || (n.task_total ? n.task_total + " 个任务" : "空闲"))}</span>
    </div>` + (i < flow.nodes.length - 1
      ? `<div class="flow-arrow${edge && edge.active ? " flow-active" : ""}" aria-hidden="true"><span></span></div>` : "");
  }).join("");
  return `<div class="line-flow" aria-label="线内流程图，当前岗位高亮">
    <div class="line-flow-head">流程动态${reject ? '<span class="flow-reject-note">审查打回，正在回流修改</span>' : ""}</div>
    <div class="line-flow-track">${nodes}</div></div>`;
}

/* ---------- 2. 总控台看板 ---------- */
function budgetCell(line) {
  const spent = Number(line.spent_today_cny);
  const budget = Number(line.budget_daily_cny);
  let html = fmtMoney(line.spent_today_cny);
  if (Number.isFinite(budget)) {
    html += " / " + fmtMoney(budget);
    if (budget === 0) html += '<div class="muted small-note">零预算（不是不限额）</div>';
    else {
      const pct = Math.min(100, Math.round((Number.isFinite(spent) ? spent : 0) / budget * 100));
      html += '<div class="progress' + (pct >= 100 ? " over" : "") + '"><div style="width:' + pct + '%"></div></div>';
    }
  }
  return html;
}
async function loadDashboard() {
  const stats = $("#dashboard-stats");
  const box = $("#dashboard-lines");
  try {
    const data = await api("GET", "/api/dashboard") || {};
    const lines = asArray(data, ["lines"]);
    if (lines.length) state.lines = lines;
    /* 主字段 task_total */
    const taskTotal = data.task_total != null ? data.task_total
      : data.task_count != null ? data.task_count
      : lines.reduce((s, l) => s + (Number(l.task_total != null ? l.task_total : l.task_count) || 0), 0);
    const costToday = data.spent_today_cny != null ? data.spent_today_cny
      : data.cost_today_cny != null ? data.cost_today_cny
      : data.today_cost_cny != null ? data.today_cost_cny
      : lines.reduce((s, l) => s + (Number(l.spent_today_cny) || 0), 0);
    const pending = data.pending_approvals != null ? data.pending_approvals
      : data.pending_approval_count != null ? data.pending_approval_count : null;
    const pendingReview = data.pending_review_tasks != null ? data.pending_review_tasks
      : data.review_task_count != null ? data.review_task_count
      : data.pending_reviews != null ? data.pending_reviews
      : lines.some((l) => l.task_counts)
        ? lines.reduce((sum, l) => sum + (Number(l.task_counts && l.task_counts.review) || 0), 0)
        : null;
    updateApprovalBadge(pending);
    renderFirstUseChecklist(data, lines);
    /* 第 4/5 元：可滚动的原始数值与是否金额（null 表示不滚动） */
    const statItems = [
      ["线总数", lines.length, "独立运营、默认隔离", lines.length, false],
      ["运行中", lines.filter((l) => ["running", "active"].includes(l.status)).length, "其余为停止/待命",
        lines.filter((l) => ["running", "active"].includes(l.status)).length, false],
      ["任务总数", taskTotal, "全部线合计", Number(taskTotal), false],
      ["今日成本", fmtMoney(costToday), "全部线合计", Number(costToday), true],
      ["待审批", pending == null ? "—" : pending, "批准后才生效",
        pending == null ? null : Number(pending), false],
    ];
    if (pendingReview != null) statItems.push(["待审查任务", pendingReview,
      "到各线任务页审查", Number(pendingReview), false]);
    stats.innerHTML = statItems.map(([label, value, note]) =>
      `<div class="stat"><div class="stat-label">${esc(label)}</div>` +
      `<div class="stat-value">${esc(value)}</div><div class="stat-note">${esc(note)}</div></div>`).join("");
    $$(".stat-value", stats).forEach((el, i) => {
      const raw = statItems[i] && statItems[i][3];
      if (raw == null || !Number.isFinite(raw)) return;
      animateNumber(el, 0, raw, statItems[i][4]
        ? fmtMoney : (v) => String(Math.round(v)), 600);
    });
    const activeBox = $("#dashboard-active");
    if (activeBox) {
      const active = data.active_tasks || [];
      activeBox.innerHTML = active.length ? active.map((t) =>
        `<div class="active-task"><div class="active-task-head"><strong>${esc(t.title)}</strong>` +
        `<span class="muted small-note">${esc(t.line_name)} · ${esc(ROLE_NAMES[t.assignee_role] || t.assignee_role || "未分配")}</span></div>` +
        taskProgressHtml(t, true) + "</div>").join("")
        : '<p class="empty">当前没有进行中的任务。派活后这里实时显示阶段进度。</p>';
    }
    box.innerHTML = lines.length ? linesTableHtml(lines, true)
      : '<p class="empty">还没有线。去「线管理」新建第一条线。</p>';
    bindLineRowActions(box);
    const anomalies = asArray(data, ["anomalies", "alerts", "warnings"]);
    $("#dashboard-anomalies-card").hidden = !anomalies.length;
    if (anomalies.length) {
      $("#dashboard-anomalies").innerHTML = '<ul class="plain">' + anomalies.map((a) =>
        "<li>" + esc(fmtValue(typeof a === "string" ? a : a.detail || a.message || a)) + "</li>").join("") + "</ul>";
    }
  } catch (err) {
    stats.innerHTML = "";
    box.innerHTML = '<div class="result-box result-bad">看板加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
}
function updateApprovalBadge(n) {
  const el = $("#nav-approval-count");
  if (n == null || Number(n) <= 0) { el.hidden = true; return; }
  el.textContent = n;
  el.hidden = false;
}

/* ---------- 3. 线管理 ---------- */
function linesTableHtml(lines, compact) {
  return '<div class="table-wrap"><table><thead><tr><th>线</th><th>状态</th><th>模板</th>' +
    (compact ? "<th>任务数</th>" : "<th>目标</th>") +
    "<th>今日成本 / 预算</th><th>创建时间</th><th>操作</th></tr></thead><tbody>" +
    lines.map((l) => `<tr>
      <td><strong>${esc(l.name || l.id)}</strong>${l.is_example ? ' <span class="badge-example">示例</span>' : ""}<div class="mono muted">${esc(l.id)}</div>
        <div>${modelBadge(l)}</div></td>
      <td>${lineStatusTag(l)}</td>
      <td>${esc(TEMPLATE_NAMES[l.template] || l.template || "—")}</td>
      <td>${compact ? esc(l.task_total != null ? l.task_total : l.task_count != null ? l.task_count : "—")
                     : esc(l.goal || "—")}</td>
      <td>${budgetCell(l)}</td>
      <td>${esc(fmtTime(l.created_at))}</td>
      <td><div class="btn-row">
        <button class="btn btn-small" data-act="open" data-id="${esc(l.id)}">进入</button>
        ${toggleSwitchHtml('data-line-toggle="' + esc(l.id) + '" aria-label="线启停开关 ' + esc(l.name || l.id) + '"', l.status === "running", "运行中", "已停止")}
        <button class="btn btn-small" data-act="clone" data-id="${esc(l.id)}">复制</button>
        <button class="btn btn-small" data-act="export" data-id="${esc(l.id)}">导出</button>
        <button class="btn btn-small btn-danger-outline" data-act="delete" data-id="${esc(l.id)}">删除</button>
      </div></td></tr>`).join("") + "</tbody></table></div>";
}
async function loadLines() {
  const box = $("#lines-table");
  try {
    state.lines = asArray(await api("GET", "/api/lines"), ["lines"]);
    box.innerHTML = state.lines.length ? linesTableHtml(state.lines, false)
      : '<p class="empty">还没有线。用右侧表单新建，或导入已有配置。</p>';
    bindLineRowActions(box);
    fillLineSelects();
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">线列表加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
  return state.lines;
}
function fillLineSelects() {
  $$(".line-select").forEach((sel) => {
    const cur = sel.value;
    sel.innerHTML = state.lines.length
      ? state.lines.map((l) => `<option value="${esc(l.id)}">${esc(l.name || l.id)}</option>`).join("")
      : '<option value="">（暂无线，请先新建）</option>';
    if (cur) sel.value = cur;
  });
  const approvalSel = $("#approval-line-select");
  if (approvalSel) {
    const cur = approvalSel.value;
    approvalSel.innerHTML = '<option value="">（不指定）</option>' + state.lines.map((l) =>
      `<option value="${esc(l.id)}">${esc(l.name || l.id)}</option>`).join("");
    approvalSel.value = cur;
  }
  const setupSel = $("#setup-save-line");
  if (setupSel) {
    const cur = setupSel.value;
    setupSel.innerHTML = '<option value="">（不选择则新建线）</option>' + state.lines.map((l) =>
      `<option value="${esc(l.id)}">${esc(l.name || l.id)}</option>`).join("");
    setupSel.value = cur;
  }
}
function bindLineRowActions(root) {
  $$("button[data-act]", root).forEach((btn) => {
    btn.addEventListener("click", () => lineAction(btn.dataset.act, btn.dataset.id, btn));
  });
  $$("input[data-line-toggle]", root).forEach((el) => {
    el.addEventListener("change", async () => {
      const id = el.dataset.lineToggle;
      if (el.checked && !state.ready) {
        el.checked = false;
        lineAction("start", id, el);
        return;
      }
      el.disabled = true;
      try {
        await api("POST", "/api/lines/" + encodeURIComponent(id) +
          (el.checked ? "/start" : "/stop"), {});
        toast(el.checked ? "线已打开（运行中）。" : "线已关闭（已停止）。");
        await loadLines();
        if (state.view === "dashboard") loadDashboard();
      } catch (err) {
        handleError(err, "线启停失败");
        loadLines();
      } finally { el.disabled = false; }
    });
  });
}
async function lineAction(act, id, btn) {
  if (!id) return;
  try {
    if (act === "open") return openLine(id);
    if (act === "start") {
      const line = lineById(id) || (state.currentLineId === id ? state.currentLine : null);
      if (!state.ready) {
        showModal("未就绪，不可启动",
          "<p>运行条件未全部满足（缺：" + esc(gateMissingNames().join("、") || "见设置向导") +
          "），线不能启动、智能体任务不能执行。</p><p>查看数据、建线、改设置等准备工作不受影响。请先到「首次设置向导」补齐。</p>" +
          '<div class="form-actions"><button class="btn btn-primary" id="modal-goto-setup">去设置向导</button></div>');
        const b = $("#modal-goto-setup");
        if (b) b.addEventListener("click", () => { closeModal(); showView("setup"); });
        return;
      }
      if (line && modelOf(line).verified === false) {
        showModal("该线模型未验证，不可启动",
          "<p>线「" + esc(line.name || id) + "」的模型未通过连通性检测。请进入该线设置，填写 Key 后点「检测并保存模型配置」。</p>");
        return;
      }
      setBusy(btn, true);
      await api("POST", "/api/lines/" + encodeURIComponent(id) + "/start", {});
      toast("线已启动。");
    } else if (act === "stop") {
      setBusy(btn, true);
      await api("POST", "/api/lines/" + encodeURIComponent(id) + "/stop", {});
      toast("线已停止。");
    } else if (act === "clone") {
      const src = lineById(id) || state.currentLine || {};
      const budget = src.budget_daily_cny != null ? fmtMoney(src.budget_daily_cny) : "默认 " + fmtMoney(DEFAULT_BUDGET_CNY);
      const name = prompt(
        "复制线的新名称。注意：复制配置、岗位卡与预算（" + budget + "/日），" +
        "不复制任务、记忆与成本，也【不复制 API Key】——副本线需重新填写 Key 并检测后才能执行：",
        (src.name || "线") + " 副本");
      if (!name) return;
      setBusy(btn, true);
      const created = await api("POST", "/api/lines/" + encodeURIComponent(id) + "/clone", { name });
      toast("已复制为新线「" + name + "」。副本不含 Key，请到线设置重新填写并检测。");
      await loadLines();
      const newId = created && (created.id || (created.line && created.line.id));
      if (newId) openLine(newId);
      return;
    } else if (act === "export") {
      const data = await api("GET", "/api/lines/" + encodeURIComponent(id) + "/export");
      const line = lineById(id);
      const safeName = String((line && line.name) || id).replace(/[\\/:*?"<>|]/g, "_");
      downloadJson(data, safeName + "-线配置-" + dateStamp() + ".json");
      toast("配置已导出（不含 Key 明文）。");
      return;
    } else if (act === "delete") {
      const line = lineById(id);
      if (!confirm("删除线「" + (line ? line.name : id) + "」是高风险动作，必须先创建审批单并人工批准后才会真正删除。继续提交删除审批？")) return;
      setBusy(btn, true);
      const data = await api("DELETE", "/api/lines/" + encodeURIComponent(id));
      if (data && (data.approval_id || data.approval || data.status === "pending")) {
        toast("删除审批已提交，请到审批中心批准后才会删除。");
      } else {
        toast("删除请求已提交，状态以审批中心/线列表为准。");
      }
      loadApprovals();
    }
    await loadLines();
    if (state.view === "dashboard") loadDashboard();
    if (state.currentLineId === id && state.view === "line-detail") openLine(id, true);
  } catch (err) {
    if (act === "delete" && err instanceof ApiError && err.status === 409) {
      showModal("删除须走审批",
        "<p>" + esc(fmtValue(err.message)) + "</p><p>删除审批单已生成（或需先生成），请到「审批中心」核对要删的线并批准，批准后才会真正删除该线及其数据。</p>" +
        '<div class="form-actions"><button class="btn btn-primary" id="modal-goto-approvals">去审批中心</button></div>');
      const b = $("#modal-goto-approvals");
      if (b) b.addEventListener("click", () => { closeModal(); showView("approvals"); });
      loadApprovals();
    } else {
      handleError(err, "线操作失败");
    }
  } finally { setBusy(btn, false); }
}
function validateBudgetInput(raw, label) {
  if (raw === "" || raw == null) throw new Error((label || "每日预算") + "不能为空，请填数字（默认 " + DEFAULT_BUDGET_CNY + " 元/日）。");
  const n = Number(raw);
  if (!Number.isFinite(n) || n < 0) throw new Error((label || "每日预算") + "必须是大于等于 0 的数字。");
  if (n === 0 && !confirm("预算设为 0 是零预算（不是不限额），任务执行会被预算拦截。确认设为 0？")) {
    throw new Error("已取消：预算未设为 0。");
  }
  if (n > 200 && !confirm("每日预算 " + fmtMoney(n) + " 较高，失控时单日敞口较大。确认这个预算？")) {
    throw new Error("已取消：请改小预算或再次确认。");
  }
  return n;
}

/* ---------- 线详情：设置 / 岗位卡 ---------- */
async function openLine(id, keepTab) {
  state.currentLineId = id;
  showView("line-detail");
  if (!keepTab) switchTab("settings");
  $("#line-detail-title").textContent = "线详情";
  try {
    const line = await api("GET", "/api/lines/" + encodeURIComponent(id));
    state.currentLine = line;
    fillLineSettingsForm(line);
  } catch (err) {
    handleError(err, "线详情加载失败");
  }
  loadRoles(); loadTasks(); loadCosts(); loadLogs(); loadSharedInbox(); loadLearning();
}
function fillLineSettingsForm(line) {
  $("#line-detail-title").textContent = line.name || line.id;
  $("#line-detail-status").innerHTML = lineStatusTag(line) +
    ' <span class="tag tag-gray">' + esc(TEMPLATE_NAMES[line.template] || line.template || "") + "</span> " +
    modelBadge(line);
  const f = $("#form-line-settings");
  const m = modelOf(line);
  f.elements.name.value = line.name || "";
  f.goal.value = line.goal || "";
  f.acceptance.value = line.acceptance != null ? line.acceptance
    : line.acceptance_criteria != null ? line.acceptance_criteria : "";
  f.budget_daily_cny.value = line.budget_daily_cny != null ? line.budget_daily_cny : DEFAULT_BUDGET_CNY;
  f.base_url.value = m.base_url;
  if (f.allow_local) f.allow_local.checked = !!m.allow_local;
  f.model.value = m.model;
  f.api_key_masked.value = m.masked || "";
  f.api_key.value = "";
  $("#line-model-verified").innerHTML = modelBadge(line);
  const perms = line.permissions || {};
  $("#permission-switches").innerHTML = PERMISSIONS.map(([key, label]) =>
    `<label class="switch-row"><span>${esc(label)}</span>` +
    `<input type="checkbox" data-perm="${esc(key)}" ${perms[key] ? "checked" : ""}></label>`).join("");
}
function switchTab(tab) {
  $$(".tab").forEach((el) => el.classList.toggle("active", el.dataset.tab === tab));
  ["settings", "roles", "tasks", "shared", "costs", "logs", "learning"].forEach((t) => {
    $("#tab-" + t).hidden = t !== tab;
  });
  if (tab === "shared") loadSharedInbox();
  if (tab === "learning") loadLearning();
}
function textEq(a, b) { return String(a == null ? "" : a).trim() === String(b == null ? "" : b).trim(); }
/* 保存线设置：模型变更时同一次保存里先检测后保存；非模型变更不带 model_config，不清零验证。
   保存后回读逐项校验，未落库明确报错。 */
async function saveLineSettings(ev) {
  ev.preventDefault();
  const f = ev.target;
  const resultEl = $("#line-settings-result");
  const lineId = state.currentLineId;
  let budget;
  try { budget = validateBudgetInput(f.budget_daily_cny.value); }
  catch (e) { resultBox(resultEl, false, esc(e.message)); return; }
  const permissions = {};
  $$("#permission-switches input[data-perm]").forEach((el) => { permissions[el.dataset.perm] = el.checked; });
  const current = modelOf(state.currentLine || {});
  const baseUrl = f.base_url.value.trim();
  const modelName = f.model.value.trim();
  const newKey = f.api_key.value;
  const allowLocal = !!(f.allow_local && f.allow_local.checked);
  const modelChanged = !!newKey || baseUrl !== current.base_url ||
    modelName !== current.model || allowLocal !== !!current.allow_local;
  const payload = {
    name: f.elements.name.value.trim(),
    goal: f.goal.value,
    acceptance: f.acceptance.value,
    budget_daily_cny: budget,
    permissions,
  };
  const submitBtn = f.querySelector('button[type="submit"]');
  setBusy(submitBtn, true, "保存中…");
  try {
    let modelSavedByCheck = false;
    if (modelChanged) {
      if (!baseUrl || !modelName) {
        resultBox(resultEl, false, "模型配置不完整：接口地址与模型名不能为空，未保存。");
        return;
      }
      if (!newKey) {
        resultBox(resultEl, false, "已修改接口地址或模型名，需在「更换 / 重新输入 API Key」框重新输入 Key，" +
          "保存时将先真实检测、通过才保存。未保存任何更改。");
        return;
      }
      const values = { base_url: baseUrl, api_key: newKey, model: modelName,
        allow_local: allowLocal };
      const data = await checkModelRequest(values, lineId);
      if (!data || !data.ok) {
        resultBox(resultEl, false, checkFailHtml(data) + "<br>线设置其余更改也未保存。");
        return;
      }
      const token = data.verification_token || data.token || null;
      if (data.saved === true && !token) {
        modelSavedByCheck = true;
      } else {
        payload.model_config = values;
        if (token) payload.verification_token = token;
      }
    }
    await api("PUT", "/api/lines/" + encodeURIComponent(lineId), payload);
    /* 回读校验 */
    const line = await api("GET", "/api/lines/" + encodeURIComponent(lineId));
    state.currentLine = line;
    const mismatches = [];
    if (!textEq(line.name, payload.name)) mismatches.push("线名称");
    if (!textEq(line.goal, payload.goal)) mismatches.push("目标");
    const acc = line.acceptance != null ? line.acceptance : line.acceptance_criteria;
    if (!textEq(acc, payload.acceptance)) mismatches.push("验收标准");
    if (Number(line.budget_daily_cny) !== budget) mismatches.push("每日预算");
    const perms = line.permissions || {};
    for (const [key, label] of PERMISSIONS) {
      if (!!perms[key] !== !!permissions[key]) mismatches.push("权限开关「" + label + "」");
    }
    const m = modelOf(line);
    if (modelChanged) {
      if (m.base_url !== baseUrl) mismatches.push("接口地址");
      if (m.model !== modelName) mismatches.push("模型名");
      if (!!m.allow_local !== allowLocal) mismatches.push("本地/内网模型勾选");
      if (m.verified === false) mismatches.push("模型验证状态（保存后未验证）");
    }
    fillLineSettingsForm(line);
    if (mismatches.length) {
      resultBox(resultEl, false, "<strong>保存后回读不一致，以下字段后端未落库或被改写，未报成功：</strong>" +
        esc(mismatches.join("、")) + "。表单已恢复为后端真实值，请核对后重试；若反复出现请反馈维护者。");
      return;
    }
    resultBox(resultEl, true, "线设置已保存并回读确认。" +
      (modelChanged ? "模型已检测通过并保存。" : "未改模型配置，已验证状态保留。") +
      "Key 仅保存在本机配置中，界面只显示掩码。");
    toast("线设置已保存。");
    loadSetup(); loadLines();
  } catch (err) {
    resultBox(resultEl, false, "保存失败：" + esc(fmtValue(err.message)));
  } finally { setBusy(submitBtn, false); }
}
/* 线设置页单独「检测并保存模型配置」一步完成 */
async function lineCheckAndSaveModel(btn) {
  const f = $("#form-line-settings");
  const resultEl = $("#line-settings-result");
  const values = { base_url: f.base_url.value.trim(), api_key: f.api_key.value,
    model: f.model.value.trim(),
    allow_local: !!(f.allow_local && f.allow_local.checked) };
  if (!values.base_url || !values.model) {
    const fold = $("#line-base-url-fold");
    if (!values.base_url && fold) fold.open = true;
    resultBox(resultEl, false, "请先填接口地址与模型名（接口地址在上方折叠区）。");
    return;
  }
  setBusy(btn, true, "正在真实检测并保存…");
  try {
    /* 未输入新 Key 时尝试用已保存 Key 检测（带 line_id）；后端不支持会明确失败 */
    const checkValues = values.api_key ? values
      : { base_url: values.base_url, model: values.model,
          allow_local: values.allow_local };
    const data = await checkModelRequest(checkValues, state.currentLineId);
    if (!data || !data.ok) {
      resultBox(resultEl, false, checkFailHtml(data) +
        (values.api_key ? "" : "<br>若后端无法用已保存 Key 检测，请在「更换 / 重新输入 API Key」框重新输入 Key 再试。"));
      return;
    }
    const token = data.verification_token || data.token || null;
    if (!(data.saved === true && !token)) {
      if (!values.api_key) {
        resultBox(resultEl, false, "检测通过，但保存需要明文 Key 与验证令牌：请重新输入 Key 后再点「检测并保存模型配置」。");
        return;
      }
      const payload = { model_config: values };
      if (token) payload.verification_token = token;
      await api("PUT", "/api/lines/" + encodeURIComponent(state.currentLineId), payload);
    }
    const line = await api("GET", "/api/lines/" + encodeURIComponent(state.currentLineId));
    state.currentLine = line;
    fillLineSettingsForm(line);
    if (modelOf(line).verified === false) {
      resultBox(resultEl, false, "<strong>检测通过但保存后回读仍为未验证，未解锁。</strong>请重试；若反复出现请反馈维护者。");
      return;
    }
    resultBox(resultEl, true, "<strong>模型检测通过并已保存到本线。</strong>" +
      (data.detail ? "<br>" + esc(fmtValue(data.detail)) : "") +
      fakeIpNoteHtml(data));
    loadSetup(); loadLines();
  } catch (err) {
    resultBox(resultEl, false, "检测并保存失败：" + esc(fmtValue(err.message)) + esc(translateDetail(err.message)));
  } finally { setBusy(btn, false); }
}

/* 岗位卡 */
async function loadRoles() {
  const box = $("#roles-list");
  if (!state.currentLineId) return;
  try {
    state.roles = asArray(
      await api("GET", "/api/lines/" + encodeURIComponent(state.currentLineId) + "/roles"), ["roles"]);
    renderRoles();
    fillAssigneeSelect();
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">岗位卡加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
}
function roleFieldText(v) {
  if (Array.isArray(v)) return v.map(fmtValue).join("\n");
  return v == null ? "" : String(v);
}
function renderRoles() {
  const box = $("#roles-list");
  if (!state.roles.length) {
    box.innerHTML = '<p class="empty">暂无岗位卡。点「新增岗位」添加总控 / 研究 / 制作 / 审查等岗位（至少保留一个）。</p>';
    return;
  }
  box.innerHTML = state.roles.map((r, i) => `
    <div class="role-card" data-role-idx="${i}">
      <div class="role-head">
        <strong>${esc(ROLE_NAMES[r.role || r.key || r.name] || r.name || r.role || "岗位")}</strong>
        <button class="btn btn-small btn-danger-outline" data-del-role="${i}">删除此岗位</button>
      </div>
      <div class="grid-2">
        <label>岗位标识 role<input data-field="role" value="${esc(r.role || r.key || "")}" placeholder="controller / research / production / review"></label>
        <label>岗位名称<input data-field="name" value="${esc(r.name || "")}" placeholder="例如 总控"></label>
      </div>
      <label>职责（负责什么）<textarea data-field="responsibility" rows="2">${esc(r.responsibility || r.duty || r.description || "")}</textarea></label>
      <label>不负责什么<textarea data-field="scope_out" rows="2">${esc(r.scope_out || "")}</textarea></label>
      <div class="grid-2">
        <label>可用工具 / 技能<input data-field="tools" value="${esc(r.tools || "")}"></label>
        <label>汇报对象<input data-field="reports_to" value="${esc(r.reports_to || "")}"></label>
      </div>
      <label>系统提示词 / 工作要求<textarea data-field="prompt" rows="4">${esc(r.prompt || r.system_prompt || r.instructions || "")}</textarea></label>
      <div class="grid-2">
        <label>输入 inputs（每行一项）<textarea data-field="inputs" rows="3">${esc(roleFieldText(r.inputs))}</textarea></label>
        <label>输出 outputs（每行一项）<textarea data-field="outputs" rows="3">${esc(roleFieldText(r.outputs))}</textarea></label>
      </div>
      <div class="grid-2">
        <label>输出交付物 *<textarea data-field="deliverable" rows="2" placeholder="没有交付物不能保存为正式岗位">${esc(r.deliverable || "")}</textarea></label>
        <label>验收标准 *<textarea data-field="acceptance" rows="2" placeholder="没有验收标准不能保存为正式岗位">${esc(r.acceptance || "")}</textarea></label>
      </div>
      <div class="grid-2">
        <label>形象<select data-field="avatar_style">${avatarSelectHtml((r.avatar && r.avatar.style) || "auto")}</select></label>
        <label>配色<select data-field="avatar_color">${colorSelectHtml((r.avatar && r.avatar.color) || "")}</select></label>
      </div>
      <div class="grid-2">
        <label class="switch-row">发布需审批<input type="checkbox" data-boundary="publish" ${!r.boundary || r.boundary.publish !== false ? "checked" : ""}></label>
        <label class="switch-row">付款需审批<input type="checkbox" data-boundary="payment" ${!r.boundary || r.boundary.payment !== false ? "checked" : ""}></label>
        <label class="switch-row">对外发送需审批<input type="checkbox" data-boundary="send_external" ${!r.boundary || r.boundary.send_external !== false ? "checked" : ""}></label>
        <label class="switch-row">删除需审批<input type="checkbox" data-boundary="delete" ${!r.boundary || r.boundary.delete !== false ? "checked" : ""}></label>
      </div>
    </div>`).join("");
  $$("button[data-del-role]", box).forEach((btn) => btn.addEventListener("click", () => {
    collectRoles();
    if (state.roles.length <= 1) { toast("至少保留一个岗位，不能删光。"); return; }
    const r = state.roles[Number(btn.dataset.delRole)];
    if ((r.role === "controller" || r.name === "总控") &&
        !confirm("删除总控岗位后任务拆解与验收可能无人负责，确认删除？")) return;
    state.roles.splice(Number(btn.dataset.delRole), 1);
    renderRoles();
  }));
}
function collectRoles() {
  $$("#roles-list .role-card").forEach((card) => {
    const i = Number(card.dataset.roleIdx);
    const get = (f) => { const el = card.querySelector('[data-field="' + f + '"]'); return el ? el.value : ""; };
    const orig = state.roles[i] || {};
    const linesOrText = (text, origVal) => Array.isArray(origVal)
      ? text.split("\n").map((x) => x.trim()).filter(Boolean) : text;
    state.roles[i] = Object.assign({}, orig, {
      role: get("role").trim(), name: get("name").trim(),
      responsibility: get("responsibility"),
      prompt: get("prompt"), system_prompt: get("prompt"),
      inputs: linesOrText(get("inputs"), orig.inputs),
      outputs: linesOrText(get("outputs"), orig.outputs),
      deliverable: get("deliverable"), acceptance: get("acceptance"),
      scope_out: get("scope_out"), tools: get("tools"),
      reports_to: get("reports_to"),
      avatar: { style: get("avatar_style") || "auto",
                color: get("avatar_color") || undefined },
      boundary: {
        publish: !!(card.querySelector('[data-boundary="publish"]') || {}).checked,
        payment: !!(card.querySelector('[data-boundary="payment"]') || {}).checked,
        send_external: !!(card.querySelector('[data-boundary="send_external"]') || {}).checked,
        delete: !!(card.querySelector('[data-boundary="delete"]') || {}).checked,
      },
    });
  });
  return state.roles;
}
function fillAssigneeSelect() {
  const sel = $('#form-create-task select[name="assignee_role"]');
  if (!sel) return;
  const cur = sel.value;
  if (state.roles.length) {
    sel.innerHTML = state.roles.map((r) => {
      const value = r.role || r.key || r.name || "";
      const label = r.name || ROLE_NAMES[value] || value;
      return `<option value="${esc(value)}">${esc(label)}</option>`;
    }).join("");
  } else {
    sel.innerHTML = '<option value="">（这条线还没有岗位，先到岗位卡制定）</option>';
  }
  if (cur && Array.from(sel.options).some((o) => o.value === cur)) {
    sel.value = cur;
  }
}
async function saveRoles() {
  const roles = collectRoles();
  const resultEl = $("#roles-result");
  if (!roles.length) { resultBox(resultEl, false, "至少保留一个岗位，未保存。"); return; }
  const seen = new Set();
  for (const r of roles) {
    if (!r.name) { resultBox(resultEl, false, "有岗位名称为空，请填好再保存。未保存。"); return; }
    if (!r.role) { resultBox(resultEl, false, "岗位「" + esc(r.name) + "」标识 role 为空，未保存。"); return; }
    const missing = [];
    if (!String(r.deliverable || "").trim()) missing.push("输出交付物");
    if (!String(r.acceptance || "").trim()) missing.push("验收标准");
    if (missing.length) {
      resultBox(resultEl, false, "岗位「" + esc(r.name) + "」缺少" + missing.join("、") +
        "，不能保存为正式岗位，未保存。请补齐后再保存。");
      return;
    }
    if (seen.has(r.role)) { resultBox(resultEl, false, "岗位编号重复：" + esc(r.role) + "，未保存。"); return; }
    seen.add(r.role);
  }
  const btn = $("#btn-save-roles");
  setBusy(btn, true, "保存中…");
  try {
    await api("PUT", "/api/lines/" + encodeURIComponent(state.currentLineId) + "/roles", { roles });
    const saved = asArray(
      await api("GET", "/api/lines/" + encodeURIComponent(state.currentLineId) + "/roles"), ["roles"]);
    const mismatches = [];
    if (saved.length !== roles.length) mismatches.push("岗位数量（保存 " + roles.length + "，回读 " + saved.length + "）");
    roles.forEach((r, i) => {
      const s = saved.find((x) => (x.role || x.key) === r.role) || saved[i] || {};
      const label = r.name || r.role;
      if (!textEq(s.name, r.name)) mismatches.push(label + "·名称");
      if (!textEq(s.responsibility || s.duty || s.description, r.responsibility)) mismatches.push(label + "·职责");
      if (!textEq(s.prompt || s.system_prompt || s.instructions, r.prompt)) mismatches.push(label + "·系统提示词");
      if (!textEq(roleFieldText(s.inputs), roleFieldText(r.inputs))) mismatches.push(label + "·输入");
      if (!textEq(roleFieldText(s.outputs), roleFieldText(r.outputs))) mismatches.push(label + "·输出");
      if (!textEq(s.deliverable, r.deliverable)) mismatches.push(label + "·交付物");
      if (!textEq(s.acceptance, r.acceptance)) mismatches.push(label + "·验收标准");
    });
    state.roles = saved;
    renderRoles();
    fillAssigneeSelect();
    if (mismatches.length) {
      resultBox(resultEl, false, "<strong>保存后回读不一致，以下字段后端未落库，未报成功：</strong>" +
        esc(mismatches.join("、")) + "。已恢复为后端真实值。");
      return;
    }
    resultBox(resultEl, true, "岗位卡已保存并回读确认（职责、提示词、输入、输出、交付物、验收、形象均已落库）。3D 办公室工位已按实际岗位数更新。");
    loadOffice();
    toast("岗位卡已保存。");
  } catch (err) {
    resultBox(resultEl, false, "岗位卡保存失败：" + esc(fmtValue(err.message)));
  } finally { setBusy(btn, false); }
}


/* ---------- 产出质量门禁 ----------
   后端契约：task.quality = {score, threshold, passed, grade, type, tier,
   issues:[], checks:[{name, passed, detail}], source}；
   建线 payload.quality_tier ∈ standard|premium|flagship；
   GET /api/quality/standards → {tiers, templates, standards}；
   POST /api/quality/sample-document → 样品信息（html 或 path/name）。
   未返回 quality 时如实标「未评估」，绝不把未评估当作已通过。 */
const QUALITY_TIERS = [
  { key: "standard", label: "标准档", threshold: 70, cost: "成本低",
    desc: "单轮产出＋基础检查，适合内部草稿与低风险交付。" },
  { key: "premium", label: "高级档", threshold: 85, cost: "推荐",
    desc: "产出后自检＋审查复核，适合对外交付。" },
  { key: "flagship", label: "旗舰档", threshold: 92,
    cost: "成本最高 · 多轮审查",
    desc: "多轮审查与返工直至达标，适合投标、合同等高要求交付。" },
];
function normalizeQualityTier(v) {
  return QUALITY_TIERS.some((t) => t.key === v) ? v : "premium";
}
function qualityTierInfo(key) {
  return QUALITY_TIERS.find((t) => t.key === key) || null;
}
function qualityTierLabel(tier) {
  const info = qualityTierInfo(tier);
  if (info) return info.label;
  return tier ? String(tier) : "";
}
function taskQuality(t) {
  const q = t && t.quality;
  return q && typeof q === "object" && !Array.isArray(q) ? q : null;
}
function qualityThreshold(q) {
  if (!q) return null;
  const n = Number(q.threshold);
  if (Number.isFinite(n)) return n;
  const info = qualityTierInfo(q.tier);
  return info ? info.threshold : null;
}
function qualityPassed(q) {
  if (!q) return null;
  const score = Number(q.score), threshold = qualityThreshold(q);
  if (Number.isFinite(score) && threshold != null) return score >= threshold;
  if (typeof q.passed === "boolean") return q.passed;
  return null;
}
function qualityFailed(q) { return qualityPassed(q) === false; }
function qualityScoreText(q) {
  const n = Number(q && q.score);
  if (!Number.isFinite(n)) return "—";
  return String(Math.round(n * 10) / 10).replace(/\.0$/, "");
}
function qualityFailText(q) {
  const threshold = qualityThreshold(q);
  const tier = qualityTierLabel(q && q.tier);
  return "当前 " + qualityScoreText(q) + " 分" +
    (threshold != null
      ? "，低于" + (tier || "") + "门禁阈值 " + threshold + " 分" : "") +
    "，未达质量门禁";
}
function qualityBadgeHtml(q, opts) {
  if (!q) {
    return opts && opts.showEmpty
      ? '<span class="quality-badge quality-unknown" ' +
        'title="后端未返回 task.quality，尚未评估">质量未评估</span>' : "";
  }
  const passed = qualityPassed(q);
  const threshold = qualityThreshold(q);
  const tier = qualityTierLabel(q.tier);
  const cls = passed === true ? "quality-pass"
    : passed === false ? "quality-fail" : "quality-unknown";
  const status = passed === true ? icon("check") + " 通过门禁"
    : passed === false ? icon("x") + " 未达门禁" : "门禁待判定";
  const title = ["产出质量评分",
    q.type ? "类型：" + q.type : "",
    tier ? "档位：" + tier : "",
    threshold != null ? "门禁阈值：" + threshold + " 分" : "",
    q.grade ? "等级：" + q.grade : "",
    q.source ? "评分来源：" + q.source : ""].filter(Boolean).join(" · ");
  return '<span class="quality-badge ' + cls + '" title="' + esc(title) +
    '">质量 <strong>' + esc(qualityScoreText(q)) + "分</strong>" +
    (q.grade ? "（" + esc(q.grade) + "）" : "") +
    (tier ? " · " + esc(tier) : "") +
    ' · <span class="quality-badge-status">' + status + "</span>" +
    (passed === false && threshold != null
      ? "（阈值 " + esc(threshold) + "）" : "") + "</span>";
}
function qualityIssueText(it) {
  if (typeof it === "string") return it;
  if (it && typeof it === "object") {
    const head = it.name || it.title || it.message || it.issue || "";
    const tail = it.detail || it.description || it.fix || it.suggestion || "";
    const sev = it.severity || it.level || "";
    return [sev ? "【" + sev + "】" : "", head,
      head && tail ? "：" : "", tail].join("") || fmtValue(it);
  }
  return fmtValue(it);
}
function qualityGateHtml(t) {
  const q = taskQuality(t);
  if (!q) {
    return '<section class="quality-panel quality-panel-unknown">' +
      '<div class="quality-panel-head"><h3>产出质量门禁</h3>' +
      qualityBadgeHtml(null, { showEmpty: true }) + "</div>" +
      '<p class="muted small-note">后端未返回质量评分（task.quality），' +
      "暂无法判断是否达到门禁；审查时请按验收标准人工核对，" +
      "不要把未评估当作已通过。</p></section>";
  }
  const passed = qualityPassed(q);
  const threshold = qualityThreshold(q);
  const score = Number(q.score);
  const pct = Number.isFinite(score)
    ? Math.max(0, Math.min(100, score)) : 0;
  const checks = Array.isArray(q.checks) ? q.checks : [];
  const issues = Array.isArray(q.issues) ? q.issues : [];
  const meta = [
    ["得分", qualityScoreText(q) + " 分"],
    ["门禁阈值", threshold != null ? threshold + " 分" : "—"],
    ["质量档位", qualityTierLabel(q.tier) || "—"],
    ["等级", q.grade || "—"],
    ["产物类型", q.type || "—"],
    ["评分来源", q.source || "—"],
  ].map(([k, v]) => "<div><dt>" + esc(k) + "</dt><dd>" + esc(v) +
    "</dd></div>").join("");
  const checksHtml = checks.length
    ? '<h4>分数构成（逐项：得分 / 满分，补齐约涨多少分）</h4>' +
      '<ul class="quality-checks">' +
      checks.map((c) => {
        const item = typeof c === "string" ? { name: c } : (c || {});
        const ok = typeof item.passed === "boolean" ? item.passed : null;
        const hasScore = Number.isFinite(Number(item.score)) &&
          Number.isFinite(Number(item.max)) && Number(item.max) > 0;
        const gain = hasScore
          ? Math.max(0, Math.round(Number(item.max) - Number(item.score))) : 0;
        const fix = item.suggestion || item.fix || "";
        return '<li class="' + (ok === true ? "quality-check-ok"
          : ok === false ? "quality-check-bad" : "") + '">' +
          '<span class="quality-check-icon" aria-hidden="true">' +
          icon(ok === true ? "check" : ok === false ? "x" : "warn") + "</span>" +
          '<span class="quality-check-main"><strong>' +
          esc(item.label || item.name || item.title || "未命名检查项") +
          "</strong>" + (hasScore
            ? ' <span class="quality-check-score">' + esc(item.score) +
              " / " + esc(item.max) + " 分</span>" : "") +
          (item.detail
            ? '<span class="muted">：' + esc(item.detail) + "</span>" : "") +
          (ok === false && (fix || gain)
            ? '<span class="quality-check-fix">补什么：' +
              esc(fix || "按上方问题整改本项") +
              (gain ? ' <strong>补齐约涨 ' + gain + " 分</strong>" : "") +
              "</span>" : "") +
          "</span></li>";
      }).join("") + "</ul>" +
      (Array.isArray(q.caps) && q.caps.length
        ? '<p class="warn-text small-note">另有抗刷分封顶：' +
          q.caps.map((c) => "最高 " + esc(c.limit) + " 分（" +
            esc(c.reason) + "）").join("；") +
          "。先解除封顶原因，其余涨分才生效。</p>" : "") +
      (Number.isFinite(Number(q.raw_score)) &&
        Number(q.raw_score) !== Number(q.score)
        ? '<p class="muted small-note">逐项原始分合计 ' +
          esc(q.raw_score) + " 分，封顶后计 " + esc(qualityScoreText(q)) +
          " 分。</p>" : "")
    : "";
  const gainByLabel = {};
  checks.forEach((c) => {
    if (c && typeof c === "object" && c.label &&
        Number.isFinite(Number(c.score)) && Number(c.max) > 0) {
      gainByLabel[c.label] = Math.max(0,
        Math.round(Number(c.max) - Number(c.score)));
    }
  });
  const issuesHtml = issues.length
    ? '<h4>问题清单（须逐项整改，附补齐约涨分）</h4>' +
      '<ul class="quality-issues">' +
      issues.map((it) => {
        const text = qualityIssueText(it);
        const label = Object.keys(gainByLabel).find(
          (k) => text.startsWith(k));
        const gain = label ? gainByLabel[label] : 0;
        return "<li>" + esc(text) + (gain
          ? ' <strong class="quality-issue-gain">补齐约涨 ' + gain +
            " 分</strong>" : "") + "</li>";
      }).join("") + "</ul>"
    : "";
  return '<section class="quality-panel ' +
    (passed === true ? "quality-panel-pass"
      : passed === false ? "quality-panel-fail" : "quality-panel-unknown") +
    '"><div class="quality-panel-head"><h3>产出质量门禁</h3>' +
    qualityBadgeHtml(q) + "</div>" +
    '<div class="quality-meter" role="img" aria-label="质量得分 ' +
    esc(qualityScoreText(q)) + " 分" +
    (threshold != null ? "，门禁阈值 " + esc(threshold) + " 分" : "") +
    '"><span class="quality-meter-fill" style="width:' + pct + '%"></span>' +
    (threshold != null
      ? '<span class="quality-meter-threshold" style="left:' +
        Math.max(0, Math.min(100, threshold)) +
        '%" title="门禁阈值 ' + esc(threshold) + ' 分"></span>' : "") +
    '</div><div class="quality-meter-scale"><span>0</span>' +
    (threshold != null ? "<span>门禁 " + esc(threshold) + " 分</span>" : "") +
    "<span>100</span></div>" +
    '<dl class="quality-meta">' + meta + "</dl>" +
    (passed === false
      ? '<div class="result-box result-bad"><strong>' +
        esc(qualityFailText(q)) + "。</strong>" +
        "审查通过已禁用，必须打回重做；整改后重新提交并重新评分，" +
        "达标后才能审查通过。</div>"
      : passed === true
        ? '<p class="ok-text small-note">已达到门禁阈值，' +
          "审查岗仍须按验收标准复核后再放行。</p>" : "") +
    checksHtml + issuesHtml +
    (!checks.length && !issues.length
      ? '<p class="muted small-note">后端未返回逐项检查结果与问题清单。</p>'
      : "") + "</section>";
}
/* 建线向导：质量档位选择卡（验收步骤） */
function qualityTierSelectorHtml(current) {
  const cur = normalizeQualityTier(current);
  return '<fieldset class="quality-tier-fieldset">' +
    "<legend>产出质量档位（门禁阈值）</legend>" +
    '<p class="muted small-note">每份产出都会按所选档位评分：' +
    "未达阈值不能审查通过，须打回重做。档位越高，审查轮次与模型成本越高。" +
    "各类型标准与模板库可在「能力包库」或线详情的「质量标准」中查看。</p>" +
    '<div class="quality-tier-grid" role="radiogroup" ' +
    'aria-label="产出质量档位">' +
    QUALITY_TIERS.map((t) =>
      '<label class="quality-tier-card' +
      (t.key === cur ? " selected" : "") +
      (t.key === "premium" ? " quality-tier-recommended" : "") + '">' +
      '<input type="radio" name="lw2-quality-tier" value="' + t.key + '"' +
      (t.key === cur ? " checked" : "") + ">" +
      '<span class="quality-tier-head"><strong>' + esc(t.label) +
      '</strong><span class="quality-tier-cost">' + esc(t.cost) +
      "</span></span>" +
      '<span class="quality-tier-threshold">' + t.threshold +
      "<small> 分门禁</small></span>" +
      '<span class="quality-tier-desc">' + esc(t.desc) + "</span>" +
      "</label>").join("") +
    "</div></fieldset>";
}
/* 质量标准 / 模板库 modal（能力包库与线详情入口共用） */
const QUALITY_FIELD_LABELS = {
  name: "名称", title: "标题", type: "类型", category: "分类",
  description: "说明", summary: "说明", note: "说明", threshold: "门禁阈值",
  min_score: "门禁阈值", cost: "成本提示", cost_hint: "成本提示",
  sections: "章节结构", outline: "章节结构", checklist: "检查清单",
  checks: "检查项", criteria: "判定标准", requirements: "要求",
  rules: "规则", format: "格式", example: "示例", source: "来源",
  grade: "等级", tier: "档位", key: "标识", id: "标识",
  deliverable: "交付物", acceptance: "验收标准", pitfalls: "防坑要点",
};
function qualityEntries(v) {
  if (Array.isArray(v)) {
    return v.map((item, i) => [
      (item && typeof item === "object" &&
        (item.key || item.id || item.type || item.name)) || String(i + 1),
      item]);
  }
  if (v && typeof v === "object") return Object.entries(v);
  return [];
}
function qualityValueHtml(v, depth) {
  if (v == null || v === "") return "";
  if (typeof v !== "object") return esc(v);
  if (Array.isArray(v)) {
    if (!v.length) return "";
    return '<ul class="quality-std-list">' + v.map((it) =>
      "<li>" + (it && typeof it === "object"
        ? qualityValueHtml(it, (depth || 0) + 1) : esc(it)) +
      "</li>").join("") + "</ul>";
  }
  if ((depth || 0) >= 3) return esc(fmtValue(v));
  const rows = Object.entries(v).filter(([, val]) =>
    val != null && val !== "" &&
    !(Array.isArray(val) && !val.length));
  if (!rows.length) return "";
  return '<ul class="quality-std-list">' + rows.map(([k, val]) =>
    "<li><strong>" + esc(QUALITY_FIELD_LABELS[k] || k) + "：</strong>" +
    qualityValueHtml(val, (depth || 0) + 1) + "</li>").join("") + "</ul>";
}
function qualityStdCardHtml(key, item) {
  const obj = item && typeof item === "object" ? item : { description: item };
  const title = obj.name || obj.title || obj.label || obj.type || key;
  const sub = [obj.type && obj.type !== title ? obj.type : "",
    obj.category || ""].filter(Boolean).join(" · ");
  const skip = ["name", "title", "label", "key", "id"];
  const rest = {};
  for (const [k, v] of Object.entries(obj)) {
    if (!skip.includes(k) && !(k === "type" && sub)) rest[k] = v;
  }
  return '<article class="quality-std-card"><div class="quality-std-head">' +
    "<strong>" + esc(title) + "</strong>" +
    (sub ? '<span class="tag tag-info">' + esc(sub) + "</span>" : "") +
    "</div>" + (qualityValueHtml(rest, 0) ||
      '<p class="muted small-note">后端未返回该项的详细清单。</p>') +
    "</article>";
}
function qualityTiersStdHtml(tiers) {
  const entries = qualityEntries(tiers);
  const byKey = {};
  for (const [k, v] of entries) {
    const key = (v && typeof v === "object" && (v.key || v.id || v.tier)) || k;
    byKey[key] = v;
  }
  const known = QUALITY_TIERS.map((t) => {
    const raw = byKey[t.key];
    const obj = raw && typeof raw === "object" ? raw : {};
    const threshold = Number(obj.threshold != null ? obj.threshold
      : obj.min_score);
    return '<article class="quality-std-card quality-std-tier' +
      (t.key === "premium" ? " quality-tier-recommended" : "") + '">' +
      '<div class="quality-std-head"><strong>' +
      esc(obj.name || obj.label || t.label) + "</strong>" +
      '<span class="quality-tier-cost">' +
      esc(obj.cost || obj.cost_hint || t.cost) + "</span></div>" +
      '<div class="quality-tier-threshold">' +
      esc(Number.isFinite(threshold) ? threshold : t.threshold) +
      "<small> 分门禁</small></div>" +
      '<p class="muted small-note">' +
      esc(obj.description || obj.note || t.desc) + "</p></article>";
  }).join("");
  const extra = entries.filter(([k, v]) => {
    const key = (v && typeof v === "object" && (v.key || v.id || v.tier)) || k;
    return !qualityTierInfo(key);
  }).map(([k, v]) => qualityStdCardHtml(k, v)).join("");
  return '<div class="quality-std-grid">' + known + extra + "</div>" +
    (entries.length ? "" :
      '<p class="muted small-note">后端未返回 tiers，以上为建线时可选的' +
      "三档门禁预设。</p>");
}
async function loadQualityStandards() {
  const box = $("#quality-standards-body");
  if (!box) return;
  box.innerHTML = '<p class="empty">正在加载质量标准…</p>';
  try {
    const data = await api("GET", "/api/quality/standards") || {};
    const templates = qualityEntries(data.templates);
    const standards = qualityEntries(data.standards);
    box.innerHTML =
      "<h3>质量档位与门禁阈值</h3>" + qualityTiersStdHtml(data.tiers) +
      "<h3>交付模板库</h3>" + (templates.length
        ? '<div class="quality-std-grid">' + templates.map(([k, v]) =>
            qualityStdCardHtml(k, v)).join("") + "</div>"
        : '<p class="muted">后端未返回模板库（templates 为空）。</p>') +
      "<h3>各类型质量标准清单</h3>" + (standards.length
        ? '<div class="quality-std-grid">' + standards.map(([k, v]) =>
            qualityStdCardHtml(k, v)).join("") + "</div>"
        : '<p class="muted">后端未返回各类型标准清单（standards 为空）。</p>');
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">' +
      "<strong>质量标准加载失败：</strong>" + esc(fmtValue(err.message)) +
      "<br>接口 GET /api/quality/standards 可能尚未就绪，" +
      "此处不展示任何编造的标准。确认后端已更新后可重试。</div>" +
      '<div class="form-actions"><button type="button" class="btn" ' +
      'id="btn-quality-standards-retry">重试加载</button></div>';
    const retry = $("#btn-quality-standards-retry");
    if (retry) retry.addEventListener("click", loadQualityStandards);
  }
}
async function generateQualitySample(btn) {
  const box = $("#quality-sample-result");
  if (!box) return;
  setBusy(btn, true, "生成中…");
  box.innerHTML = '<p class="empty">正在生成样品文档…</p>';
  try {
    const data = await api("POST", "/api/quality/sample-document", {}) || {};
    const d = typeof data === "string" ? { message: data } : data;
    const path = d.path || d.file_path || d.file || "";
    const url = d.url || d.download_url || d.preview_url || "";
    const rest = {};
    for (const [k, v] of Object.entries(d)) {
      if (!["html", "path", "file_path", "file", "url", "download_url",
        "preview_url", "name", "title", "quality"].includes(k)) rest[k] = v;
    }
    box.innerHTML =
      '<div class="result-box result-ok"><strong>样品已生成' +
      ((d.name || d.title) ? "：" + esc(d.name || d.title) : "") +
      "</strong>" +
      (taskQuality(d)
        ? " " + qualityBadgeHtml(taskQuality(d)) : "") +
      (path ? '<br><span class="mono">' + esc(path) + "</span> " +
        '<button type="button" class="btn btn-small" data-copy-path="' +
        esc(path) + '">复制路径</button>' : "") +
      (url ? "<br>" + downloadButtonHtml(url, "打开 / 下载样品",
        path ? String(path).split(/[\\/]/).pop() : "样品文档") : "") +
      "</div>" +
      (Object.keys(rest).length ? qualityValueHtml(rest, 0) : "") +
      (typeof d.html === "string" && d.html.trim()
        ? '<iframe class="quality-sample-frame" sandbox="" ' +
          'title="样品文档预览" srcdoc="' + esc(d.html) + '"></iframe>'
        : (!path && !url
          ? '<p class="muted small-note">后端已返回样品信息，但未包含 ' +
            "html 预览或文件路径。</p>" : ""));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">' +
      "<strong>样品文档生成失败：</strong>" + esc(fmtValue(err.message)) +
      "<br>接口 POST /api/quality/sample-document 可能尚未就绪，" +
      "未用任何本地内容冒充样品。</div>";
  } finally { setBusy(btn, false); }
}
function openQualityStandards() {
  showModal("产出质量标准与模板库",
    '<p class="muted">产出按所选质量档位评分，未达门禁阈值不能审查通过、' +
    "须打回重做。以下标准与模板来自后端接口，如实展示。</p>" +
    '<div id="quality-standards-body"></div>' +
    '<section class="quality-sample"><h3>样品文档</h3>' +
    '<p class="muted small-note">生成一份样品文档，预览达标产出的样子；' +
    "样品只作参照，不代替真实交付。</p>" +
    '<div class="form-actions"><button type="button" class="btn" ' +
    'id="btn-quality-sample">生成样品文档</button></div>' +
    '<div id="quality-sample-result" aria-live="polite"></div></section>',
    { wide: true });
  const sampleBtn = $("#btn-quality-sample");
  if (sampleBtn) sampleBtn.addEventListener("click",
    (ev) => generateQualitySample(ev.target));
  loadQualityStandards();
}
document.addEventListener("click", (ev) => {
  if (ev.target.closest && ev.target.closest("[data-quality-standards]")) {
    openQualityStandards();
  }
});

/* ---------- 任务闭环 ---------- */
function taskPath(tid) {
  return "/api/lines/" + encodeURIComponent(state.currentLineId) +
    "/tasks/" + encodeURIComponent(tid);
}
function taskRunLock(t) {
  /* 返回锁定原因；空串可运行。发票 records 本地校验不依赖模型/沙箱，但需线已启动 */
  const line = state.currentLine;
  const records = taskRecords(t);
  if (isInvoiceLine(line) || (records && records.length)) {
    if (!records || !records.length) return "真实发票任务需先导入真实票据记录（不会用样品代替）";
    if (line && line.status !== "running" && line.status !== "active") return "线未启动，请先启动该线";
    return "";
  }
  return agentLockReason(line);
}
async function loadTasks() {
  const box = $("#tasks-table");
  if (!state.currentLineId) return;
  try {
    state.tasks = asArray(
      await api("GET", "/api/lines/" + encodeURIComponent(state.currentLineId) + "/tasks"), ["tasks"]);
    if (!state.tasks.length) {
      box.innerHTML = '<p class="empty">暂无任务单。用右侧表单建第一张任务单。</p>';
      return;
    }
    box.innerHTML = '<div class="table-wrap"><table><thead><tr><th>任务</th><th>负责岗位</th><th>状态</th><th>创建时间</th><th>操作</th></tr></thead><tbody>' +
      state.tasks.map((t) => {
        const s = TASK_STATUS[t.status] || [t.status || "未知", "tag-gray"];
        const runnable = ["pending", "rejected", "failed"].includes(t.status);
        const lock = runnable ? taskRunLock(t) : "";
        const records = taskRecords(t);
        const pr = TASK_PRIORITY[t.priority || "normal"] || TASK_PRIORITY.normal;
        return `<tr><td><strong>${esc(t.title || t.id)}</strong>${t.goal ? `<div class="muted">${esc(fmtValue(t.goal))}</div>` : ""}
          ${t.deliverable ? `<div class="muted small-note">交付物：${esc(t.deliverable)}</div>` : ""}
          ${taskProgressHtml(t, true)}
          ${taskQuality(t) ? `<div class="quality-badge-row">${qualityBadgeHtml(taskQuality(t))}</div>` : ""}
          ${t.status === "review" && qualityFailed(taskQuality(t)) ? `<div class="warn-text small-note">未达质量门禁，审查不能通过，须打回重做。</div>` : ""}
          ${records ? `<div class="muted small-note">真实 records：${records.length} 条</div>` : ""}
          ${t.status === "rejected" && t.review_comment ? `<div class="warn-text small-note">打回理由：${esc(fmtValue(t.review_comment))}</div>` : ""}
          ${t.error ? `<div class="warn-text small-note">错误：${esc(fmtValue(t.error))}</div>` : ""}</td>
          <td>${esc(ROLE_NAMES[t.assignee_role] || t.assignee_role || "—")}</td>
          <td><span class="tag ${s[1]}">${esc(s[0])}</span>
            <span class="tag ${pr[1]}">${esc(pr[0])}</span></td>
          <td>${esc(fmtTime(t.created_at))}</td>
          <td><div class="btn-row">
            ${runnable ? `<button class="btn btn-small btn-primary" data-task-run="${esc(t.id)}"
              ${lock ? 'disabled title="' + esc(lock) + '"' : ""}>${t.status === "rejected" ? "打回重做（运行）" : "运行"}</button>` : ""}
            ${t.status === "review" ? `<button class="btn btn-small btn-danger-outline" data-task-reject="${esc(t.id)}">打回重做</button>` : ""}
            ${["pending", "rejected"].includes(t.status)
              ? `<button class="btn btn-small" data-task-reassign="${esc(t.id)}">转派</button>` : ""}
            ${["pending", "rejected", "review"].includes(t.status)
              ? `<button class="btn btn-small" data-task-cancel="${esc(t.id)}">取消</button>` : ""}
            <button class="btn btn-small" data-task-detail="${esc(t.id)}">详情 / 回执 / 审查 / 产物</button>
          </div>${lock ? `<div class="muted small-note">${esc(lock)}</div>` : ""}</td></tr>`;
      }).join("") + "</tbody></table></div>";
    $$("button[data-task-run]", box).forEach((b) =>
      b.addEventListener("click", () => runTask(b.dataset.taskRun, b)));
    $$("button[data-task-detail]", box).forEach((b) =>
      b.addEventListener("click", () => showTaskDetail(b.dataset.taskDetail)));
    $$("button[data-task-cancel]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm("取消这个任务？取消后不再执行，记录保留。")) return;
        try {
          await api("POST", taskPath(b.dataset.taskCancel) + "/cancel", {});
          toast("任务已取消。");
          await loadTasks(); loadOffice();
        } catch (err) { handleError(err, "取消任务失败"); }
      }));
    $$("button[data-task-reject]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        const comment = prompt("打回理由（执行者需要看到，必填）：");
        if (!comment || !comment.trim()) { toast("打回必须填写理由，未打回。"); return; }
        try {
          await api("POST", taskPath(b.dataset.taskReject) + "/review",
            { approved: false, comment: comment.trim() });
          toast("已打回重做，理由已展示在任务详情。");
          await loadTasks(); loadOffice();
        } catch (err) { handleError(err, "打回失败"); }
      }));
    $$("button[data-task-reassign]", box).forEach((b) =>
      b.addEventListener("click", () => openReassign(b.dataset.taskReassign)));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">任务列表加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
}
function openReassign(tid) {
  const t = state.tasks.find((x) => String(x.id) === String(tid)) || {};
  const options = state.roles.map((r) => {
    const value = r.role || r.name || "";
    return `<option value="${esc(value)}" ${value === t.assignee_role ? "selected" : ""}>${esc(r.name || value)}</option>`;
  }).join("");
  showModal("转派任务", `
    <p>把「<strong>${esc(t.title || tid)}</strong>」转派给本线另一个岗位，任务保持排队状态。</p>
    <label>转派给<select id="reassign-role">${options}</select></label>
    <div class="form-actions">
      <button type="button" class="btn" id="reassign-cancel">取消</button>
      <button type="button" class="btn btn-primary" id="reassign-submit">确认转派</button>
    </div>`, { hideClose: true });
  $("#reassign-cancel").addEventListener("click", closeModal);
  $("#reassign-submit").addEventListener("click", async (ev) => {
    setBusy(ev.target, true, "转派中…");
    try {
      await api("POST", taskPath(tid) + "/reassign",
        { assignee_role: $("#reassign-role").value });
      closeModal();
      toast("已转派，任务进入新岗位队列。");
      await loadTasks(); loadOffice();
    } catch (err) { handleError(err, "转派失败"); }
    finally { setBusy(ev.target, false); }
  });
}
async function runTask(tid, btn, records) {
  setBusy(btn, true, "执行中…");
  try {
    const body = records && records.length
      ? { records, input: { records } } : {};
    const data = await api("POST", taskPath(tid) + "/run", body) || {};
    const statusText = data.status
      ? (TASK_STATUS[data.status] ? TASK_STATUS[data.status][0] : data.status) : "";
    let html = "";
    if (statusText) html += "<p>任务状态：<strong>" + esc(statusText) + "</strong></p>";
    const main = data.summary != null ? data.summary
      : data.result != null ? data.result
      : data.detail != null ? data.detail
      : data.message != null ? data.message : null;
    if (main != null) html += "<div>" + valueHtml(main) + "</div>";
    const rest = {};
    for (const k of Object.keys(data)) {
      if (!["summary", "result", "detail", "message", "status"].includes(k)) rest[k] = data[k];
    }
    if (Object.keys(rest).length) html += valueHtml(rest);
    if (!html) html = "<p>后端已受理，状态以任务列表为准。</p>";
    showModal("执行返回", html);
    toast("任务已提交执行，状态以任务列表为准。");
    await loadTasks(); loadCosts(); loadLogs();
    if ($("#task-detail").innerHTML) showTaskDetail(tid);
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      showModal("任务未执行：门禁或预算拦截", missingListHtml(err));
      loadSetup();
    } else {
      handleError(err, "任务运行失败");
    }
    loadTasks();
  } finally { setBusy(btn, false); }
}
function showTaskDetail(tid) {
  const t = state.tasks.find((x) => String(x.id) === String(tid)) || { id: tid };
  const s = TASK_STATUS[t.status] || [t.status || "未知", "tag-gray"];
  const records = taskRecords(t);
  const inputText = typeof t.input === "string" ? t.input
    : t.input && typeof t.input === "object" ? (t.input.text || "") : "";
  const runnable = ["pending", "rejected", "failed"].includes(t.status);
  const lock = runnable ? taskRunLock(t) : "";
  const canReceipt = ["running", "rejected"].includes(t.status);
  const canReview = t.status === "review";
  const qFailed = qualityFailed(taskQuality(t));
  $("#task-detail").innerHTML = `
    <div class="card card-inset" style="margin-top:14px">
      <h3>任务详情：${esc(t.title || tid)} <span class="tag ${s[1]}">${esc(s[0])}</span>
        ${qualityBadgeHtml(taskQuality(t), { showEmpty: true })}</h3>
      <dl class="kv">
        <dt>目标</dt><dd>${esc(fmtValue(t.goal))}</dd>
        <dt>负责岗位 / 优先级</dt><dd>${esc(ROLE_NAMES[t.assignee_role] || t.assignee_role || "未分配")} · ${esc((TASK_PRIORITY[t.priority || "normal"] || [])[0] || t.priority || "中优先级")}</dd>
        <dt>交付物要求</dt><dd>${esc(fmtValue(t.deliverable))}</dd>
        <dt>输入</dt><dd>${inputText ? esc(inputText) : records ? "真实 records " + records.length + " 条" : "—"}</dd>
        ${records ? `<dt>真实 records</dt><dd>${records.length} 条（首条：${esc(fmtValue(records[0] && (records[0].invoice_no || records[0].vendor || records[0].date))) }）</dd>` : ""}
        <dt>验收标准</dt><dd>${esc(fmtValue(t.acceptance))}</dd>
        <dt>回执摘要</dt><dd>${valueHtml(t.receipt_summary != null ? t.receipt_summary
          : t.summary != null ? t.summary : t.result != null ? t.result : "暂无回执")}</dd>
        ${t.review_comment ? `<dt>${t.status === "rejected" ? "打回理由" : "审查意见"}</dt>
          <dd class="${t.status === "rejected" ? "warn-text" : ""}">${esc(fmtValue(t.review_comment))}</dd>` : ""}
        ${t.error ? `<dt>错误</dt><dd class="warn-text">${esc(fmtValue(t.error))}</dd>` : ""}
        ${t.model_dispatch ? `<dt>实际模型（自动调配）</dt><dd>${esc(t.model_dispatch.category_label || "任务")} → 「${esc(t.model_dispatch.entry_name || "")}」模型 <span class="mono">${esc(t.model_dispatch.model || "")}</span>${t.model_dispatch.locked ? "（手动锁定）" : ""}${t.model_dispatch.switches && t.model_dispatch.switches.length ? `，中途切换 ${t.model_dispatch.switches.length} 次（${t.model_dispatch.switches.map(x => esc(x.from) + " " + esc(x.model || "") + "：" + esc(x.reason)).join("；")}）` : ""}<br>调配理由：${esc(t.model_dispatch.reason || "")}</dd>` : ""}
      </dl>
      ${taskProgressHtml(t)}
      ${taskEventsHtml(t)}
      ${qualityGateHtml(t)}
      ${runnable ? `
      <h3>${t.status === "rejected" ? "修改后重新运行" : "运行任务"}</h3>
      ${lock ? `<p class="warn-text">${esc(lock)}</p>` : ""}
      <label>真实票据 records（发票任务必填；粘贴 JSON 数组或 CSV，非发票任务留空）
        <textarea id="detail-records" rows="4" placeholder="粘贴 JSON 数组或带表头 CSV"></textarea></label>
      <label>或选择 records 文件（.json / .csv）
        <input id="detail-records-file" type="file" accept=".json,.csv,application/json,text/csv"></label>
      <div id="detail-records-preview" class="muted small-note"></div>
      <div class="form-actions"><button class="btn btn-primary" id="btn-detail-run">运行</button></div>` : ""}
      ${canReceipt ? `
      <h3>${t.status === "rejected" ? "重交回执（针对打回理由修改后）" : "提交回执"}</h3>
      <label>回执摘要<textarea id="receipt-summary" rows="3" placeholder="做了什么、结果如何"></textarea></label>
      <div id="receipt-artifact-picker"></div>
      <label>其他产物路径（每行一个，须位于本线产物文件夹内）<textarea id="receipt-artifacts" rows="2"></textarea></label>
      <div class="form-actions"><button class="btn" id="btn-receipt">${t.status === "rejected" ? "重交回执（进入待审查）" : "提交回执（进入待审查）"}</button></div>` :
      t.status === "pending" ? '<p class="muted">任务尚未运行，不能直接提交回执冒充完成；请先运行任务。</p>' : ""}
      ${canReview ? `
      <h3>审查</h3>
      ${qFailed ? `<div class="result-box result-bad"><strong>${esc(qualityFailText(taskQuality(t)))}，不能审查通过。</strong>请填写打回理由并打回重做；整改后重新提交、重新评分，达标后才能审查通过。</div>` : ""}
      <label>审查意见（打回时必填，将展示给执行者）<input id="review-comment" placeholder="${qFailed ? "打回原因（必填，执行者需要看到）" : "通过说明或打回原因"}"></label>
      <div class="form-actions">
        <button class="btn btn-primary" id="btn-review-approve" ${qFailed ? 'disabled title="未达质量门禁，不能审查通过，须打回重做"' : ""}>${qFailed ? "审查通过（未达门禁，已禁用）" : "审查通过"}</button>
        <button class="btn btn-danger-outline" id="btn-review-reject">${qFailed ? "打回重做" : "打回"}</button>
      </div>` : ""}
      <div class="form-actions"><button class="btn" id="btn-artifacts">刷新产物清单</button></div>
      <div id="artifacts-box"></div>
    </div>`;
  const refreshDetail = async () => { await loadTasks(); showTaskDetail(tid); };
  const runBtn = $("#btn-detail-run");
  if (runBtn) {
    const fileInput = $("#detail-records-file");
    if (fileInput) fileInput.addEventListener("change", () => {
      const file = fileInput.files[0];
      if (!file) return;
      file.text().then((text) => {
        $("#detail-records").value = text;
        try { $("#detail-records-preview").textContent = recordsPreviewHtml(parseRecords(text)); }
        catch (e) { $("#detail-records-preview").textContent = e.message; }
      }).catch(() => toast("文件读取失败，请改用粘贴。"));
    });
    runBtn.addEventListener("click", async (ev) => {
      let recs = null;
      const text = $("#detail-records").value.trim();
      if (text) {
        try { recs = parseRecords(text); }
        catch (e) { toast(e.message); return; }
      }
      if ((isInvoiceLine(state.currentLine) || records) && !recs && !(records && records.length)) {
        toast("真实发票任务必须先导入真实 records，不会用样品数据代替。");
        return;
      }
      await runTask(tid, ev.target, recs);
    });
  }
  const receiptBtn = $("#btn-receipt");
  if (receiptBtn) receiptBtn.addEventListener("click", async (ev) => {
    const summary = $("#receipt-summary").value.trim();
    if (!summary) { toast("请填写回执摘要。"); return; }
    const picked = $$("#receipt-artifact-picker input[type=checkbox]:checked").map((el) => el.value);
    const manual = $("#receipt-artifacts").value.split("\n").map((x) => x.trim()).filter(Boolean);
    setBusy(ev.target, true);
    try {
      if (t.status === "rejected") {
        /* 打回后重交：先尝试进入人工执行状态（后端无此接口时直接交回执） */
        try { await api("POST", taskPath(tid) + "/manual-start", {}); }
        catch (e) { if (!(e instanceof ApiError) || ![404, 405, 409].includes(e.status)) throw e; }
      }
      await api("POST", taskPath(tid) + "/receipt", {
        summary, artifacts: picked.concat(manual), manual: true,
      });
      toast("回执已提交，任务进入待审查。");
      await refreshDetail();
    } catch (err) { handleError(err, "回执提交失败"); }
    finally { setBusy(ev.target, false); }
  });
  const review = async (approved, btn) => {
    if (approved && qualityFailed(taskQuality(t))) {
      toast(qualityFailText(taskQuality(t)) + "，不能审查通过，请打回重做。");
      return;
    }
    const comment = $("#review-comment").value.trim();
    if (!approved && !comment) { toast("打回必须填写理由，执行者需要看到。"); return; }
    setBusy(btn, true);
    try {
      await api("POST", taskPath(tid) + "/review", { approved, comment });
      toast(approved ? "审查已通过。" : "已打回，理由已展示在任务详情。");
      await refreshDetail();
    } catch (err) { handleError(err, "审查失败"); }
    finally { setBusy(btn, false); }
  };
  const approveBtn = $("#btn-review-approve");
  if (approveBtn) approveBtn.addEventListener("click", (ev) => review(true, ev.target));
  const rejectBtn = $("#btn-review-reject");
  if (rejectBtn) rejectBtn.addEventListener("click", (ev) => review(false, ev.target));
  $("#btn-artifacts").addEventListener("click", () => loadArtifacts(tid));
  loadArtifacts(tid);
}
function artifactRowHtml(a, quality) {
  const badge = qualityBadgeHtml(
    (a && typeof a === "object" && taskQuality(a)) || quality || null,
    { showEmpty: true });
  if (typeof a === "string") {
    return '<tr><td class="mono">' + esc(a) + "</td><td>" + badge +
      "</td><td>—</td><td>—</td><td>" +
      '<button type="button" class="btn btn-small" data-copy-path="' + esc(a) + '">复制路径</button></td></tr>';
  }
  const path = a.path || a.relative_path || a.name || a.file || "—";
  const url = a.download_url || a.url || a.preview_url || "";
  const exists = a.exists;
  return '<tr><td class="mono">' + esc(path) +
    (exists === false ? ' <span class="tag tag-bad">文件不存在</span>' : "") +
    "</td><td>" + badge + "</td><td>" +
    esc(fmtSize(a.size != null ? a.size : a.size_bytes)) + "</td><td>" +
    esc(fmtTime(a.modified_at || a.created_at || a.mtime || a.time)) + "</td><td>" +
    (url ? downloadButtonHtml(url, "打开/下载",
      String(path).split(/[\\/]/).pop()) : "") +
    '<button type="button" class="btn btn-small" data-copy-path="' + esc(path) + '">复制路径</button>' +
    "</td></tr>";
}
async function fetchTaskArtifacts(tid) {
  return asArray(await api("GET", taskPath(tid) + "/artifacts"), ["artifacts", "files"]);
}
async function loadArtifacts(tid) {
  const box = $("#artifacts-box");
  if (!box) return;
  box.innerHTML = '<p class="empty">正在加载产物清单…</p>';
  try {
    const items = await fetchTaskArtifacts(tid);
    const task = state.tasks.find((x) => String(x.id) === String(tid)) || {};
    const quality = taskQuality(task);
    const hasUrl = items.some((a) => a && typeof a === "object" && (a.download_url || a.url || a.preview_url));
    box.innerHTML = "<h3>中间产物清单</h3>" + (items.length
      ? '<div class="table-wrap"><table><thead><tr><th>路径</th><th>质量门禁</th><th>大小</th><th>修改时间</th><th>操作</th></tr></thead><tbody>' +
        items.map((a) => artifactRowHtml(a, quality)).join("") + "</tbody></table></div>" +
        (hasUrl ? "" : '<p class="muted small-note">后端未提供产物下载/预览接口，请复制路径到本机文件管理器打开。</p>')
      : '<p class="empty">暂无产物。任务真实执行并落盘后会出现在这里。</p>');
    const picker = $("#receipt-artifact-picker");
    if (picker) {
      const paths = items.map((a) => typeof a === "string" ? a : a.path || a.relative_path || a.name)
        .filter(Boolean);
      picker.innerHTML = paths.length
        ? "<p><strong>回执产物（从本任务产物中勾选）</strong></p>" + paths.map((p) =>
            '<label class="switch-row"><span class="mono">' + esc(p) + " " +
            qualityBadgeHtml(quality, { showEmpty: true }) + '</span>' +
            '<input type="checkbox" value="' + esc(p) + '"></label>').join("")
        : "";
    }
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">产物清单加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
}

/* ---------- 成本与日志 ---------- */
async function loadCosts() {
  const box = $("#costs-table"), sum = $("#costs-summary");
  if (!state.currentLineId) return;
  try {
    const data = await api("GET", "/api/lines/" + encodeURIComponent(state.currentLineId) + "/costs") || {};
    const records = asArray(data, ["records", "costs", "items"]);
    const today = data.spent_today_cny != null ? data.spent_today_cny
      : data.today_total_cny != null ? data.today_total_cny
      : data.today_cny != null ? data.today_cny
      : data.spent_today_cny != null ? data.spent_today_cny : null;
    sum.innerHTML = today == null ? ""
      : '<div class="result-box result-info">今日成本合计：<strong>' + esc(fmtMoney(today)) + "</strong>" +
        (data.budget_daily_cny != null ? "，每日预算上限：" + esc(fmtMoney(data.budget_daily_cny)) : "") +
        (data.remaining_cny != null ? "，剩余额度：" + esc(fmtMoney(data.remaining_cny)) : "") +
        "。超预算时任务执行会被拦截（409）并自动停线。" +
        (data.unknown_costs_today ? "今日有 " + esc(data.unknown_costs_today) +
          " 笔成本未知（用量未回收），预算护栏可能低估实际花费。" : "") +
        (data.cost_note ? esc(fmtValue(data.cost_note)) : "") + "</div>";
    if (!records.length) {
      box.innerHTML = '<p class="empty">暂无成本记录。任务真实调用模型后会在这里记账。</p>';
      return;
    }
    const showModel = records.some((r) => r.model);
    const showUsage = records.some((r) => r.tokens != null || r.usage != null ||
      r.input_tokens != null || r.output_tokens != null);
    box.innerHTML = '<div class="table-wrap"><table><thead><tr><th>时间</th><th>任务 / 说明</th>' +
      (showModel ? "<th>模型</th>" : "") + (showUsage ? "<th>用量</th>" : "") +
      "<th>金额</th></tr></thead><tbody>" +
      records.map((r) => {
        const usage = r.tokens != null ? r.tokens + " tokens"
          : r.input_tokens != null || r.output_tokens != null
            ? "输入 " + (r.input_tokens || 0) + " / 输出 " + (r.output_tokens || 0) + " tokens"
          : r.usage != null ? fmtValue(r.usage) : "—";
        return "<tr><td>" + esc(fmtTime(r.ts || r.created_at || r.time)) + "</td><td>" +
          esc(fmtValue(r.description || r.task_title || r.task_id || r.note)) + "</td>" +
          (showModel ? "<td>" + esc(r.model || "—") + "</td>" : "") +
          (showUsage ? "<td>" + esc(usage) + "</td>" : "") +
          "<td>" + esc(fmtMoney(r.amount_cny != null ? r.amount_cny
            : r.cost_cny != null ? r.cost_cny : r.amount)) + "</td></tr>";
      }).join("") + "</tbody></table></div>";
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">成本加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
}
async function loadLogs() {
  const box = $("#logs-table");
  if (!state.currentLineId) return;
  try {
    const records = asArray(
      await api("GET", "/api/lines/" + encodeURIComponent(state.currentLineId) + "/logs"),
      ["logs", "records", "items"]);
    box.innerHTML = records.length
      ? '<div class="table-wrap"><table><thead><tr><th>时间</th><th>动作</th><th>详情</th><th>产物</th><th>成本</th><th>耗时</th></tr></thead><tbody>' +
        records.map((r) => {
          const action = r.action || r.event || "";
          return "<tr><td>" + esc(fmtTime(r.ts || r.created_at || r.time || r.timestamp)) + "</td><td>" +
            esc(r.action_label || LOG_ACTIONS[action] || action || r.level || "—") +
            (action ? '<div class="mono muted">' + esc(action) + "</div>" : "") +
            "</td><td>" + esc(fmtValue(r.detail || r.input_summary || r.summary || r.message)) +
            '</td><td class="mono">' +
            esc(Array.isArray(r.artifacts) ? r.artifacts.join(", ") : fmtValue(r.artifacts || r.output)) +
            "</td><td>" + esc(r.cost_cny != null ? fmtMoney(r.cost_cny) : "—") + "</td><td>" +
            esc(r.duration_ms != null ? r.duration_ms + " ms" : r.duration || "—") + "</td></tr>";
        }).join("") + "</tbody></table></div>"
      : '<p class="empty">暂无日志。线内动作发生后会按时间记录，可回放。</p>';
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">日志加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
}

/* ---------- 共享收件箱 / 来源线产物挑选 ---------- */
function relativeArtifactPath(a) {
  if (typeof a === "string") return a;
  const rel = a.relative_path || a.rel_path;
  if (rel) return rel;
  const path = a.path || a.file || a.name || "";
  const idx = String(path).indexOf("artifacts/");
  if (idx >= 0) return String(path).slice(idx);
  return path;
}
async function fetchLineArtifacts(lineId) {
  /* 优先后端线级产物接口；不存在时汇总各任务产物（上限 20 个任务） */
  try {
    const data = await api("GET", "/api/lines/" + encodeURIComponent(lineId) + "/artifacts");
    return { items: asArray(data, ["artifacts", "files", "items"]), viaLineEndpoint: true };
  } catch (e) {
    if (!(e instanceof ApiError) || ![404, 405].includes(e.status)) throw e;
  }
  const tasks = asArray(await api("GET", "/api/lines/" + encodeURIComponent(lineId) + "/tasks"), ["tasks"]);
  const items = [];
  for (const t of tasks.slice(0, 20)) {
    try {
      const arts = asArray(await api("GET",
        "/api/lines/" + encodeURIComponent(lineId) + "/tasks/" + encodeURIComponent(t.id) + "/artifacts"),
        ["artifacts", "files"]);
      for (const a of arts) items.push(a);
    } catch (e) { /* 单个任务产物失败不阻塞其余 */ }
  }
  return { items, viaLineEndpoint: false };
}
async function loadSharedInbox() {
  const box = $("#shared-inbox");
  if (!box || !state.currentLineId) return;
  box.innerHTML = '<p class="empty">正在加载共享收件箱…</p>';
  const lineId = state.currentLineId;
  let items = null;
  let endpointMissing = false;
  for (const suffix of ["/shared-artifacts", "/shared"]) {
    try {
      const data = await api("GET", "/api/lines/" + encodeURIComponent(lineId) + suffix);
      items = asArray(data, ["artifacts", "files", "items", "shared"]);
      break;
    } catch (e) {
      if (e instanceof ApiError && [404, 405].includes(e.status)) { endpointMissing = true; continue; }
      box.innerHTML = '<div class="result-box result-bad">共享收件箱加载失败：' + esc(fmtValue(e.message)) + "</div>";
      return;
    }
  }
  if (items === null) {
    try {
      const { items: all } = await fetchLineArtifacts(lineId);
      items = all.filter((a) => relativeArtifactPath(a).includes("shared/"));
      endpointMissing = false;
    } catch (e) {
      items = [];
    }
  }
  if (!items.length) {
    box.innerHTML = '<p class="empty">暂无共享素材。其他线共享并经审批批准后，素材会出现在这里' +
      (endpointMissing ? "（后端未提供共享收件箱接口时，素材位于本线「产物文件夹/共享」目录）" : "") + "。</p>";
    return;
  }
  box.innerHTML = '<div class="table-wrap"><table><thead><tr><th>路径</th><th>大小</th><th>修改时间</th><th>操作</th></tr></thead><tbody>' +
    items.map(artifactRowHtml).join("") + "</tbody></table></div>";
}
async function loadShareArtifacts() {
  const box = $("#share-artifact-list");
  const sel = $("#share-from-line");
  if (!box || !sel || !sel.value) {
    if (box) box.innerHTML = '<p class="empty">请先新建线，再从来源线产物中挑选素材。</p>';
    return;
  }
  box.innerHTML = '<p class="empty">正在加载来源线产物…</p>';
  try {
    const { items } = await fetchLineArtifacts(sel.value);
    const usable = items.filter((a) => {
      const rel = relativeArtifactPath(a);
      return rel && rel.startsWith("artifacts/") && !rel.includes("artifacts/shared/") &&
        !/(config\.json|line\.db|\.key|\.pem)$/.test(rel);
    });
    state.shareArtifacts = usable;
    if (!usable.length) {
      box.innerHTML = '<p class="empty">来源线暂无可共享产物。先在该线运行任务产生产物，再回来挑选（不再手填路径，也不能共享配置文件）。</p>';
      return;
    }
    box.innerHTML = usable.map((a, i) => {
      const rel = relativeArtifactPath(a);
      const meta = typeof a === "object"
        ? [a.size != null ? fmtSize(a.size) : "", a.modified_at ? fmtTime(a.modified_at) : ""]
            .filter(Boolean).join(" · ") : "";
      return '<label class="switch-row"><span><span class="mono">' + esc(rel) + "</span>" +
        (meta ? '<span class="muted small-note"> ' + esc(meta) + "</span>" : "") +
        '</span><input type="radio" name="share-artifact" value="' + esc(rel) + '"' +
        (i === 0 ? " checked" : "") + "></label>";
    }).join("");
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">来源线产物加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
}

/* ---------- 审批中心 ---------- */
function approvalSummaryHtml(a) {
  const p = (a.payload && typeof a.payload === "object") ? a.payload : {};
  const nested = (p.payload && typeof p.payload === "object") ? p.payload : {};
  const lines = [];
  if (a.summary) lines.push("<strong>" + esc(fmtValue(a.summary)) + "</strong>");
  const title = a.title || p.title || p.task_title || a.summary || p.summary;
  if (a.type === "delete") {
    const lineId = p.line_id || a.line_id;
    const name = p.line_name || p.name || a.line_name || lineName(lineId);
    lines.push("<strong>删除线「" + esc(name) + "」</strong>" +
      (lineId ? ' <span class="mono muted">' + esc(lineId) + "</span>" : ""));
    const impact = p.impact || p.detail || a.detail;
    if (impact) lines.push(esc(fmtValue(impact)));
    if (p.task_count != null || p.task_total != null) {
      lines.push("该线任务数：" + esc(p.task_total != null ? p.task_total : p.task_count));
    }
    lines.push('<span class="warn-text">批准后将删除该线及其数据，请确认无误。</span>');
  } else if (a.type === "cross_line") {
    if (title && !a.summary) lines.push("<strong>" + esc(fmtValue(title)) + "</strong>");
    const content = nested.content || p.content || nested.goal || p.goal;
    if (content && !a.summary) lines.push(esc(fmtValue(content)));
    else if (nested.content && a.summary && !String(a.summary).includes(nested.content)) {
      lines.push(esc(fmtValue(nested.content)));
    }
    const acceptance = nested.acceptance || p.acceptance;
    if (acceptance) lines.push("验收：" + esc(fmtValue(acceptance)));
    const goal = nested.goal || p.goal;
    if (goal && goal !== content) lines.push("目标：" + esc(fmtValue(goal)));
  } else if (a.type === "share") {
    const path = p.path || p.file || a.path;
    lines.push("<strong>共享素材</strong>" + (path ? '：<span class="mono">' + esc(path) + "</span>" : ""));
    if (p.size != null) lines.push("大小：" + esc(fmtSize(p.size)));
  } else if (MANUAL_APPROVAL_TYPES.includes(a.type)) {
    if (title && !a.summary) lines.push("<strong>" + esc(fmtValue(title)) + "</strong>");
    const amount = p.amount_cny != null ? p.amount_cny : p.amount != null ? p.amount : a.amount_cny;
    if (amount != null) lines.push("金额：" + esc(fmtMoney(amount)));
    const recipient = p.recipient || p.channel || p.target || a.recipient;
    if (recipient) lines.push("接收方/渠道：" + esc(fmtValue(recipient)));
    const content = p.content || p.summary || a.content || a.detail;
    if (content && content !== title) lines.push(esc(fmtValue(content)));
    lines.push('<span class="muted small-note">批准后仅记录授权，待人工执行，不会自动' +
      esc(APPROVAL_TYPES[a.type]) + "。</span>");
  } else {
    if (title) lines.push("<strong>" + esc(fmtValue(title)) + "</strong>");
    if (a.detail) lines.push(esc(fmtValue(a.detail)));
    else if (Object.keys(p).length) lines.push(esc(fmtValue(p)));
  }
  return lines.length ? lines.join("<br>") : "—";
}
async function loadApprovals() {
  const box = $("#approvals-table");
  try {
    if (!state.lines.length) await loadLinesForSetup();
    const items = asArray(await api("GET", "/api/approvals"), ["approvals", "items"]);
    updateApprovalBadge(items.filter((a) => !a.status || a.status === "pending").length);
    if (!items.length) {
      box.innerHTML = '<p class="empty">暂无审批单。跨线转交、素材共享、删除、发布、付款、对外发送都会先出现在这里。</p>';
      return;
    }
    box.innerHTML = '<div class="table-wrap"><table><thead><tr><th>类型</th><th>内容摘要</th><th>来源 → 目标</th><th>状态</th><th>时间</th><th>操作</th></tr></thead><tbody>' +
      items.map((a) => {
        const p = (a.payload && typeof a.payload === "object") ? a.payload : {};
        const st = a.status || "pending";
        const stInfo = APPROVAL_STATUS[st] || [st, "tag-gray"];
        const fromId = p.from_line || a.from_line || p.line_id || a.line_id;
        const toId = p.to_line || a.to_line;
        const fromName = p.from_line_name || a.from_line_name || lineName(fromId);
        const toName = p.to_line_name || a.to_line_name || (toId ? lineName(toId) : "—");
        const rejectReason = a.reject_reason || a.rejection_reason ||
          (st === "rejected" ? a.comment || a.review_comment : "");
        return `<tr><td>${esc(APPROVAL_TYPES[a.type] || a.type || "—")}</td>
          <td>${approvalSummaryHtml(a)}
            ${rejectReason ? `<div class="warn-text small-note">拒绝理由：${esc(fmtValue(rejectReason))}</div>` : ""}</td>
          <td>${esc(fromName)} → ${esc(toName)}</td>
          <td><span class="tag ${stInfo[1]}">${esc(stInfo[0])}</span></td>
          <td>${esc(fmtTime(a.created_at || a.ts))}</td>
          <td>${st === "pending" ? `<div class="btn-row">
            <button class="btn btn-small btn-primary" data-approve="${esc(a.id)}"
              data-approval-type="${esc(a.type || "")}">批准</button>
            <button class="btn btn-small btn-danger-outline" data-reject="${esc(a.id)}">拒绝</button></div>` : "—"}
          </td></tr>`;
      }).join("") + "</tbody></table></div>";
    $$("button[data-approve]", box).forEach((b) =>
      b.addEventListener("click", () => decideApproval(b.dataset.approve, true, b, b.dataset.approvalType)));
    $$("button[data-reject]", box).forEach((b) =>
      b.addEventListener("click", () => decideApproval(b.dataset.reject, false, b)));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">审批单加载失败：' + esc(fmtValue(err.message)) + "</div>";
  }
}
async function decideApproval(id, approved, btn, type) {
  let body = {};
  if (approved) {
    const isManual = MANUAL_APPROVAL_TYPES.includes(type);
    if (!confirm(isManual
      ? "批准后仅记录授权，状态变为「已批准，待人工执行」，系统不会自动发布/付款/对外发送。确认批准？"
      : "批准后将立即执行对应动作，确认批准？")) return;
  } else {
    const reason = prompt("拒绝理由（必填，将展示给发起方）：", "");
    if (reason == null) return;
    if (!reason.trim()) { toast("拒绝必须填写理由。"); return; }
    body = { reason: reason.trim(), comment: reason.trim() };
  }
  setBusy(btn, true);
  try {
    const data = await api("POST",
      "/api/approvals/" + encodeURIComponent(id) + (approved ? "/approve" : "/reject"), body) || {};
    if (!approved) {
      toast("已拒绝，理由已记录。");
    } else if (data.status === "approved_pending_manual" || MANUAL_APPROVAL_TYPES.includes(type)) {
      toast("已批准，待人工执行（尚未发布/付款/外发）。");
    } else if (data.status === "approved" || data.status === "executed" || data.executed) {
      toast("已批准并执行。");
    } else {
      toast("已批准，状态以审批列表为准。");
    }
    loadApprovals(); loadLines();
  } catch (err) { handleError(err, "审批处理失败"); }
  finally { setBusy(btn, false); }
}

/* ---------- 导入预览 / 全量备份 ---------- */
function previewImportLine(config) {
  if (!config || typeof config !== "object" || Array.isArray(config)) {
    throw new Error("导入内容必须是配置对象 JSON。");
  }
  const cfg = config.config && typeof config.config === "object" ? config.config : config;
  if (!cfg.name || typeof cfg.name !== "string" || !cfg.name.trim()) {
    throw new Error("配置缺少线名称 name，拒绝导入（坏文件不会建线）。");
  }
  if (cfg.template && !TEMPLATE_NAMES[cfg.template]) {
    throw new Error("未知模板：" + cfg.template + "，拒绝导入。");
  }
  if (cfg.budget_daily_cny != null &&
      (!Number.isFinite(Number(cfg.budget_daily_cny)) || Number(cfg.budget_daily_cny) < 0)) {
    throw new Error("预算 budget_daily_cny 不合法，拒绝导入。");
  }
  const roles = Array.isArray(cfg.roles) ? cfg.roles : null;
  return { cfg, roles };
}
async function backupExport(btn) {
  const resultEl = $("#backup-result");
  setBusy(btn, true, "导出中…");
  try {
    let data = null;
    let lastErr = null;
    for (const path of ["/api/backup/export", "/api/backup"]) {
      try { data = await api("GET", path); break; }
      catch (e) {
        lastErr = e;
        if (!(e instanceof ApiError) || ![404, 405].includes(e.status)) throw e;
      }
    }
    if (data == null) {
      resultBox(resultEl, false, "后端未提供全量备份导出接口（/api/backup/export 返回 " +
        esc(lastErr ? lastErr.status : "未知") + "）。目前只能逐线导出配置，或手动备份数据目录。");
      return;
    }
    downloadJson(data, "智能办公室Agent全量备份-" + dateStamp() + ".json");
    resultBox(resultEl, true, "全量备份已导出。文件可能含业务数据，请妥善保管，不要外发。");
  } catch (err) {
    resultBox(resultEl, false, "备份导出失败：" + esc(fmtValue(err.message)));
  } finally { setBusy(btn, false); }
}
async function backupImport(btn) {
  const resultEl = $("#backup-result");
  let parsed;
  try { parsed = JSON.parse($("#backup-import-text").value); }
  catch (e) { resultBox(resultEl, false, "备份内容不是合法 JSON，未恢复。"); return; }
  if (!parsed || typeof parsed !== "object") {
    resultBox(resultEl, false, "备份内容必须是 JSON 对象，未恢复。");
    return;
  }
  const keys = Object.keys(parsed);
  const lineCount = asArray(parsed, ["lines"]).length;
  showModal("确认恢复全量备份",
    "<p>备份包含字段：" + esc(keys.join("、") || "（无）") +
    (lineCount ? "，其中线 " + lineCount + " 条" : "") + "。</p>" +
    '<p class="warn-text">恢复可能覆盖现有数据。确认已另行备份当前数据后，再点确认恢复。</p>' +
    '<div class="form-actions"><button class="btn btn-danger-outline" id="modal-confirm-backup">确认恢复</button></div>');
  const confirmBtn = $("#modal-confirm-backup");
  confirmBtn.addEventListener("click", async () => {
    setBusy(confirmBtn, true, "恢复中…");
    try {
      await api("POST", "/api/backup/import", parsed);
      closeModal();
      resultBox(resultEl, true, "备份已恢复，正在刷新全部状态。");
      $("#backup-import-text").value = "";
      await loadSetup(); await loadLines(); loadApprovals();
    } catch (err) {
      closeModal();
      if (err instanceof ApiError && [404, 405].includes(err.status)) {
        resultBox(resultEl, false, "后端未提供全量备份恢复接口（/api/backup/import 返回 " +
          err.status + "），未恢复任何数据。");
      } else {
        resultBox(resultEl, false, "备份恢复失败：" + esc(fmtValue(err.message)));
      }
    } finally { setBusy(confirmBtn, false); }
  });
}

/* ---------- 事件绑定与启动 ---------- */

/* ---------- 3D 办公室：动态岗位 + 真实状态绑定 ---------- */
const OFFICE_STATE_TEXT = { busy: "忙碌中", attention: "需处理", failed: "失败待重试",
  celebrate: "刚完成", queued: "排队中", idle: "空闲", offline: "线已停止" };
const ROLE_PALETTE = ["#2f5fd0", "#1d9e75", "#f08c2e", "#d6455b", "#7c5cd6",
  "#0e9bb5", "#c9a227", "#5b8c3e", "#b565a7", "#4a6fa5"];
const AVATAR_STYLE_NAMES = { auto: "自动（按岗位分配）", commander: "指挥官（耳麦）",
  scholar: "学者（眼镜+长发）", maker: "制作人（鸭舌帽）", inspector: "审查员（眼镜+围巾）",
  headset: "耳麦", glasses: "眼镜", cap: "鸭舌帽", scarf: "围巾", bow: "蝴蝶结",
  visor: "遮阳帽", bun: "丸子头", spiky: "刺猬头" };
const office = { data: null, lineId: null, roleId: null, scene: null,
  sceneFailed: false, timer: null, fetching: false };
function roleColor(role, index) {
  if (role.avatar && role.avatar.color) return role.avatar.color;
  const preset = { controller: "#2f5fd0", research: "#1d9e75",
    production: "#f08c2e", review: "#d6455b" };
  if (preset[role.role]) return preset[role.role];
  let h = 2166136261;
  const str = String(role.role || "") + "|" + String(role.name || "");
  for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
  return ROLE_PALETTE[Math.abs(h) % ROLE_PALETTE.length];
}
function officeLine() {
  if (!office.data || !office.data.lines.length) return null;
  return office.data.lines.find((l) => String(l.id) === String(office.lineId))
    || office.data.lines[0];
}
function displayPrefs() {
  let prefs = {};
  try { prefs = JSON.parse(localStorage.getItem("mla-display") || "{}"); } catch (e) { prefs = {}; }
  const reduced = window.matchMedia &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  return { threeD: prefs.threeD !== false,
           motion: prefs.motion != null ? !!prefs.motion : !reduced };
}
function saveDisplayPrefs(prefs) {
  try { localStorage.setItem("mla-display", JSON.stringify(prefs)); } catch (e) { /* 本地存储不可用时忽略 */ }
}
function applyDisplayPrefs() {
  const prefs = displayPrefs();
  bindUpdateCenter();
  const t3 = $("#toggle-3d"), tm = $("#toggle-motion");
  if (t3) t3.checked = prefs.threeD;
  if (tm) tm.checked = prefs.motion;
  document.body.classList.toggle("no-motion", !prefs.motion);
  const wrap = $("#office-3d"), labels = $("#office-labels"),
    hint = $("#office-3d-hint"), fallback = $("#office-3d-fallback");
  const show3d = prefs.threeD && !office.sceneFailed;
  const stageWrap = $("#office-3d-wrap");
  if (stageWrap && hint && !stageWrap.dataset.hintBound) {
    stageWrap.dataset.hintBound = "1";
    try {
      if (localStorage.getItem("mla-office-hint-dismissed"))
        hint.classList.add("hint-dismissed");
    } catch (e) { /* 存储不可用时只在本会话淡出 */ }
    stageWrap.addEventListener("pointerdown", () => {
      hint.classList.add("hint-dismissed");
      try { localStorage.setItem("mla-office-hint-dismissed", "1"); }
      catch (e) { /* 忽略 */ }
    }, { passive: true });
  }
  if (wrap) wrap.hidden = !show3d;
  if (labels) labels.hidden = !show3d;
  if (hint) hint.hidden = !show3d;
  if (fallback) fallback.hidden = show3d;
  if (office.scene) {
    office.scene.setEnabled(show3d);
    office.scene.setMotion(prefs.motion);
    if (show3d) office.scene.resize();
  }
  return prefs;
}
function ensureOfficeScene() {
  if (office.scene || office.sceneFailed) return;
  if (!window.MLAOffice) return; // 模块尚未加载完，稍后重试
  try {
    office.scene = window.MLAOffice.create(
      $("#office-3d"), $("#office-labels"),
      () => { office.sceneFailed = true; applyDisplayPrefs(); });
    applyDisplayPrefs();
    applyTheme(state.themeChoice || "ink"); /* 场景新建后同步当前主题 */
    const line = officeLine();
    if (line) office.scene.setRoles(line.roles || [], line.name || "");
    office.scene.setActive(state.view === "office");
  } catch (e) {
    office.sceneFailed = true;
    applyDisplayPrefs();
  }
}
async function loadOffice() {
  if (office.fetching) return;
  office.fetching = true;
  try {
    office.data = await api("GET", "/api/office/status");
    if (!office.lineId && office.data.lines.length) {
      office.lineId = (state.currentLineId &&
        office.data.lines.some((l) => String(l.id) === String(state.currentLineId)))
        ? state.currentLineId : office.data.lines[0].id;
    }
    renderOffice();
    renderGlobalStatus();
  } catch (err) {
    const box = $("#office-line-list");
    if (box) box.innerHTML = '<div class="result-box result-bad">办公室状态加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  } finally { office.fetching = false; }
}
function renderGlobalStatus() {
  const d = office.data;
  if (!d) return;
  let running = 0;
  (d.lines || []).forEach((l) => (l.tasks || []).forEach((t) => {
    if (t.status === "running") running++;
  }));
  const fmtInt = (v) => String(Math.round(Number(v) || 0));
  setGstatNumber("#gstat-running", "执行中 ", running, " 个任务",
    fmtInt, running > 0);
  setGstatNumber("#gstat-approvals", "待审批 ", d.pending_approvals || 0,
    "", fmtInt, (d.pending_approvals || 0) > 0);
  setGstatNumber("#gstat-cost", "今日成本 ", d.spent_today_cny, "",
    fmtMoney, false);
  const sample = $("#gstat-sample");
  if (sample) sample.hidden = !(d.sample && d.sample.running);
  updateApprovalBadge(d.pending_approvals);
  const ov = d.overview || {};
  const readyEl = $("#gstat-ready");
  if (readyEl) {
    readyEl.textContent = ov.ready ? "就绪" :
      "未就绪" + (ov.missing && ov.missing.length ? "·缺" + ov.missing.length + "项" : "");
    readyEl.classList.toggle("is-ready", !!ov.ready);
    readyEl.classList.toggle("is-locked", !ov.ready);
    readyEl.title = ov.ready ? "运行条件就绪" :
      "缺：" + ((ov.missing || []).join("、") || "见首次向导");
  }
  setGstatNumber("#gstat-kb", "知识库 ", ov.knowledge_docs || 0, " 份",
    fmtInt, false);
  const healthEl = $("#gstat-health");
  if (healthEl) healthEl.textContent = "健康度 " +
    (ov.health_avg == null ? "—" : ov.health_avg + " 分");
  const kbBadge = $("#nav-kb-count");
  if (kbBadge) { kbBadge.hidden = !(ov.knowledge_docs > 0);
    kbBadge.textContent = ov.knowledge_docs || ""; }
}
function renderOffice() {
  const d = office.data;
  if (!d) return;
  // 状态签名未变时跳过重建，避免 3 秒轮询冲掉键盘焦点/选中文本
  const sig = JSON.stringify((d.lines || []).map((l) => [
    l.id, l.status, l.spent_today_cny, l.pending_approvals,
    (l.roles || []).map((r) => [r.role_id, r.state, r.label]),
    (l.tasks || []).map((t) => [t.id, t.status, t.updated_at]),
  ])) + "|" + office.lineId + "|" + office.roleId;
  if (sig === office._renderSig) return;
  office._renderSig = sig;
  const active = document.activeElement;
  const focusKey = active && active.dataset
    ? (active.dataset.officeRole ? "role:" + active.dataset.officeRole
      : active.dataset.officeLine ? "line:" + active.dataset.officeLine
      : active.id ? "id:" + active.id : null) : null;
  const list = $("#office-line-list");
  if (!d.lines.length) {
    list.innerHTML = '<p class="empty">还没有业务线。去「线管理」新建第一条线，岗位工位会自动生成。</p>';
    $("#office-line-title").textContent = "办公室（暂无业务线）";
    $("#office-role-cards").innerHTML = "";
    $("#office-inspector-body").innerHTML = '<p class="empty">暂无岗位。</p>';
    $("#office-timeline").innerHTML = '<p class="empty">暂无任务</p>';
    ensureOfficeScene();
    if (office.scene) office.scene.setRoles([], "");
    return;
  }
  list.innerHTML = d.lines.map((l) => {
    const busy = (l.roles || []).filter((r) => r.state === "busy").length;
    const attention = (l.roles || []).filter((r) => r.state === "attention").length;
    return `<button class="office-line-item ${String(l.id) === String(office.lineId) ? "selected" : ""}"
      data-office-line="${esc(l.id)}">
      <span class="oli-name"><span class="line-dot ${l.status === "running" ? "running" : ""}"></span>${esc(l.name || l.id)}</span>
      <span class="oli-meta">${esc(TEMPLATE_NAMES[l.template] || l.template || "")} ·
        ${esc((LINE_STATUS[l.status] || [l.status])[0])} · ${(l.roles || []).length} 个岗位
        ${busy ? "· " + busy + " 忙碌" : ""}${attention ? "· " + attention + " 需处理" : ""}
        · 今日 ${esc(fmtMoney(l.spent_today_cny))}/${esc(fmtMoney(l.budget_daily_cny))}</span>
    </button>`;
  }).join("");
  $$("[data-office-line]", list).forEach((b) => b.addEventListener("click", () => {
    office.lineId = b.dataset.officeLine;
    office.roleId = null;
    renderOffice();
  }));
  const line = officeLine();
  if (!line) return;
  office.lineId = line.id;
  $("#office-line-title").textContent = (line.name || "办公室") + " · 办公室";
  $("#office-line-sub").textContent =
    (line.roles || []).length + "岗 · 今日成本" + fmtMoney(line.spent_today_cny) +
    "/" + fmtMoney(line.budget_daily_cny) +
    " · 待审批" + (line.pending_approvals || 0);
  const labelLayer = $("#office-labels");
  if (labelLayer) labelLayer.classList.toggle(
    "density-compact", (line.roles || []).length > 4);
  ensureOfficeScene();
  if (office.scene && !office.previewing) {
    office.scene.setRoles(line.roles || [], line.name || "");
    office.scene.setActive(state.view === "office");
  }
  renderRoleCards(line);
  renderInspector(line);
  renderTimeline(line);
  renderOfficeInfoPanel(line);
  $("#office-updated").textContent = "更新于 " + fmtTime(d.server_time) +
    "（每 3 秒自动刷新真实状态）";
  if (focusKey) {
    const sel = focusKey.startsWith("role:")
      ? '[data-office-role="' + focusKey.slice(5) + '"]'
      : focusKey.startsWith("line:")
        ? '[data-office-line="' + focusKey.slice(5) + '"]'
        : "#" + focusKey.slice(3);
    const el = $(sel);
    if (el && document.activeElement !== el) el.focus({ preventScroll: true });
  }
}
function renderRoleCards(line) {
  const box = $("#office-role-cards");
  const roles = line.roles || [];
  if (!roles.length) {
    box.innerHTML = '<p class="empty">这条线还没有岗位。进入该线 → 岗位卡 →「制定新岗位」，保存后这里立即生成工位。</p>';
    return;
  }
  box.innerHTML = roles.map((r, i) => `
    <div class="role-state-card ${String(r.role_id) === String(office.roleId) ? "selected" : ""}"
      data-office-role="${esc(r.role_id)}" style="--role-color:${esc(roleColor(r, i))}"
      role="button" tabindex="0" aria-label="岗位 ${esc(r.name)}，状态 ${esc(OFFICE_STATE_TEXT[r.state] || r.state)}">
      <div class="rsc-head">
        <span class="role-avatar">${esc((r.name || "岗").slice(0, 1))}</span>
        <span class="rsc-name">${esc(r.name || r.role || "岗位")}</span>
        <span class="rsc-dot" data-state="${esc(r.state)}" aria-hidden="true"></span>
        <span class="state-pill state-${esc(r.state)}">${esc(OFFICE_STATE_TEXT[r.state] || r.state)}</span>
      </div>
      <div class="rsc-label">${esc(r.label || "")}</div>
      ${r.progress ? taskProgressHtml({ progress: r.progress }, true) : ""}
      <div class="rsc-counts">待处理 ${r.task_counts.pending || 0} · 执行中 ${r.task_counts.running || 0}
        · 待审查 ${r.task_counts.review || 0} · 已完成 ${r.task_counts.done || 0}
        · 打回 ${r.task_counts.rejected || 0}</div>
      <button class="btn btn-small btn-primary rsc-dispatch"
        data-dispatch-role="${esc(r.role || r.name || "")}">＋ 给${esc(r.name || "这个岗位")}派活</button>
    </div>`).join("");
  $$("[data-dispatch-role]", box).forEach((b) =>
    b.addEventListener("click", (ev) => {
      ev.stopPropagation();
      openDispatch(office.lineId, b.dataset.dispatchRole);
    }));
  $$("[data-office-role]", box).forEach((card) => {
    const pick = () => { office.roleId = card.dataset.officeRole; renderOffice(); };
    card.addEventListener("click", pick);
    card.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); pick(); }
    });
  });
}
function renderInspector(line) {
  const box = $("#office-inspector-body");
  const roles = line.roles || [];
  const selected = roles.find((r) => String(r.role_id) === String(office.roleId));
  const countsLine = (c) => "待处理 " + (c.pending || 0) +
    " · 执行中 " + (c.running || 0) + " · 待审查 " + (c.review || 0) +
    " · 已完成 " + (c.done || 0) + " · 打回 " + (c.rejected || 0);
  let bodyHtml;
  if (selected) {
    /* 选中岗位：详情（职责/当前状态/任务计数）；任务明细见下方时间线与线内任务页 */
    const i = roles.indexOf(selected);
    bodyHtml = `
    <div class="inspector-role selected">
      <div class="rsc-head" style="display:flex;align-items:center;gap:9px">
        <span class="role-avatar" style="--role-color:${esc(roleColor(selected, i))};background:${esc(roleColor(selected, i))}">${esc((selected.name || "岗").slice(0, 1))}</span>
        <strong>${esc(selected.name || selected.role)}</strong>
        <span class="state-pill state-${esc(selected.state)}">${esc(OFFICE_STATE_TEXT[selected.state] || selected.state)}</span>
      </div>
      <div class="muted small-note" style="margin-top:6px">${esc(selected.responsibility || "")}</div>
      <div style="margin-top:4px">${esc(selected.label || "")}</div>
      <div class="muted small-note" style="margin-top:6px">${esc(countsLine(selected.task_counts || {}))}</div>
    </div>
    <p class="muted small-note">该岗位的任务明细见下方「任务时间线」，或进入该线在任务页处理。</p>`;
  } else if (roles.length) {
    /* 未选中：本线汇总（岗位状态分布 + 任务计数），不再与时间线重复列最近任务 */
    const byState = {};
    const totals = {};
    roles.forEach((r) => {
      byState[r.state] = (byState[r.state] || 0) + 1;
      Object.entries(r.task_counts || {}).forEach(([k, v]) => {
        totals[k] = (totals[k] || 0) + (v || 0);
      });
    });
    const stat = (num, cap) =>
      `<div class="insp-stat"><div class="insp-num">${num}</div>` +
      `<div class="insp-cap">${esc(cap)}</div></div>`;
    bodyHtml = '<div class="insp-summary">' +
      stat(roles.length, "岗位") +
      stat(byState.busy || 0, "忙碌中") +
      stat((byState.attention || 0) + (byState.failed || 0), "需处理") +
      stat(byState.queued || 0, "排队中") +
      stat(totals.running || 0, "执行中任务") +
      stat(totals.pending || 0, "待处理任务") +
      "</div>" +
      `<p class="muted small-note">${esc(countsLine(totals))}</p>` +
      '<p class="muted small-note">点下方状态卡选中岗位，再点「＋ 给该岗位派活」；或直接点「＋ 派活」选线选岗位。任务明细见下方「任务时间线」。</p>';
  } else {
    bodyHtml = '<p class="empty">暂无岗位。</p>';
  }
  box.innerHTML = (line.unassigned_tasks ?
      `<div class="result-box result-info">有 ${line.unassigned_tasks} 个未分配/岗位已删除的任务` +
      (line.unassigned_running ? `（其中 ${line.unassigned_running} 个执行中，不归任何岗位显示）` : "") +
      "，请到任务页重新分配。</div>" : "") +
    bodyHtml +
    `<div class="form-actions">
       <button class="btn btn-primary" id="btn-inspector-dispatch">${selected
         ? "＋ 给" + esc(selected.name || "这个岗位") + "派活" : "＋ 派活"}</button>
       <button class="btn btn-small" id="btn-inspector-open">进入该线处理</button>
       <button class="btn btn-small" id="btn-inspector-roles">制定 / 调整岗位</button>
     </div>`;
  const dispatchBtn = $("#btn-inspector-dispatch");
  if (dispatchBtn) dispatchBtn.addEventListener("click", () =>
    openDispatch(line.id, selected ? (selected.role || selected.name) : ""));
  const open = $("#btn-inspector-open");
  if (open) open.addEventListener("click", () => openLine(line.id));
  renderRoleInstallStatus(line.id, selected ? selected.name : "");
  const rolesBtn = $("#btn-inspector-roles");
  if (rolesBtn) rolesBtn.addEventListener("click", async () => {
    await openLine(line.id);
    switchTab("roles");
  });
}
function renderTimeline(line) {
  const box = $("#office-timeline");
  const tasks = (line.tasks || []).slice().sort((a, b) =>
    String(b.updated_at).localeCompare(String(a.updated_at))).slice(0, 12);
  if (!tasks.length) {
    box.innerHTML = '<p class="empty">这条线暂无任务。点右上角「＋ 派活」给岗位派第一个任务，时间线与岗位忙碌状态会按真实进度更新。</p>';
    return;
  }
  const dotState = { running: "busy", review: "attention", rejected: "attention",
    done: "celebrate", pending: "queued", cancelled: "idle" };
  box.innerHTML = lineFlowHtml(line) + '<div class="timeline">' + tasks.map((t) => {
    const s = TASK_STATUS[t.status] || [t.status, "tag-gray"];
    const dot = t.error && t.status === "pending" ? "failed" : (dotState[t.status] || "queued");
    return `<div class="timeline-item">
      <span class="timeline-time">${esc(fmtTime(t.updated_at))}</span>
      <span class="timeline-dot ${dot}"></span>
      <span><span class="timeline-title">${esc(t.title)}</span>
        <span class="timeline-meta"> · 负责岗位：${esc(ROLE_NAMES[t.assignee_role] || t.assignee_role || "未分配")}
        ${t.manual ? " · 人工执行" : ""}${t.error ? " · " + esc(t.error) : ""}${
        t.status === "rejected" && t.review_comment
          ? " · 打回理由：" + esc(t.review_comment) : ""}</span>
        ${taskProgressHtml(t, true)}</span>
      <span class="timeline-actions">
        ${t.priority && t.priority !== "normal"
          ? `<span class="tag ${(TASK_PRIORITY[t.priority] || [])[1] || "tag-gray"}">${esc((TASK_PRIORITY[t.priority] || [t.priority])[0])}</span>` : ""}
        <span class="tag ${s[1]}">${esc(s[0])}</span>
        ${["pending", "rejected", "review"].includes(t.status)
          ? `<button class="btn btn-small" data-timeline-cancel="${esc(t.id)}">取消</button>` : ""}
        <button class="btn btn-small" data-timeline-detail="${esc(t.id)}">详情</button>
      </span>
    </div>`;
  }).join("") + "</div>";
  $$("[data-timeline-cancel]", box).forEach((b) =>
    b.addEventListener("click", async () => {
      if (!confirm("取消这个任务？取消后不再执行，记录保留。")) return;
      try {
        await api("POST", "/api/lines/" + encodeURIComponent(line.id) +
          "/tasks/" + encodeURIComponent(b.dataset.timelineCancel) + "/cancel", {});
        toast("任务已取消。");
        office._renderSig = null;
        loadOffice();
      } catch (err) { handleError(err, "取消任务失败"); }
    }));
  $$("[data-timeline-detail]", box).forEach((b) =>
    b.addEventListener("click", async () => {
      await openLine(line.id);
      switchTab("tasks");
      showTaskDetail(b.dataset.timelineDetail);
    }));
}

/* ---------- 派活对话框：目的输入（文字/语音）+ 上传资料 + 模板/草稿 ---------- */
const DISPATCH_TEMPLATES = [
  { key: "ledger", label: "整理台账", title: "整理台账并出异常清单",
    purpose: "把上传的票据/表格资料整理成台账，逐条核对金额与税率，异常行单独列清单并说明原因。",
    deliverable: "台账表格 + 异常清单", format: "表格（Excel/CSV）", role: "production" },
  { key: "copy", label: "写文案", title: "写一批商品文案",
    purpose: "根据上传的商品资料写标题、卖点和详情文案，注意不夸大宣传、不碰敏感词，发布前先给我审查。",
    deliverable: "文案包（标题/卖点/详情）", format: "文档（Word/Markdown）", role: "production" },
  { key: "research", label: "做调研", title: "调研并出带来源的报告",
    purpose: "围绕我写的问题做调研，关键结论必须附可核查来源，区分事实、推断和未知，不要编造数据。",
    deliverable: "研究报告（带引用）+ 来源清单", format: "报告（PDF/Markdown）", role: "research" },
  { key: "review", label: "审查把关", title: "审查交付物并给结论",
    purpose: "独立审查上传的交付物：核对是否满足验收标准、数据是否对得上、有没有合规风险，给出通过或打回理由。",
    deliverable: "审查结论（通过/打回及理由）", format: "文档（Word/Markdown）", role: "review" },
  { key: "plan", label: "总控拆分", title: "拆解目标并派发子任务",
    purpose: "把我写的目标拆成可执行的子任务，排好优先级和验收标准，分别派给合适的岗位，最后汇总回执给我。",
    deliverable: "子任务单 + 汇总报告", format: "报告（PDF/Markdown）", role: "controller" },
];
const DISPATCH_FORMATS = ["文档（Word/Markdown）", "表格（Excel/CSV）",
  "报告（PDF/Markdown）", "图片", "视频", "自定义"];
const DISPATCH_DRAFT_KEY = "mla-dispatch-draft";
function speechRecognitionCtor() {
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}
function dispatchDraftLoad() {
  try { return JSON.parse(localStorage.getItem(DISPATCH_DRAFT_KEY) || "null"); }
  catch (e) { return null; }
}
function dispatchDraftSave(draft) {
  try {
    if (draft) localStorage.setItem(DISPATCH_DRAFT_KEY, JSON.stringify(draft));
    else localStorage.removeItem(DISPATCH_DRAFT_KEY);
  } catch (e) { /* 存储不可用时草稿只在本会话 */ }
}
async function uploadMaterial(lineId, file) {
  const resp = await fetch("/api/lines/" + encodeURIComponent(lineId) +
    "/materials?name=" + encodeURIComponent(file.name), {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream",
               "X-MLA-Token": mlaToken() },
    body: file,
  });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(data.error || ("上传失败（HTTP " + resp.status + "）"));
  return data;
}
async function openDispatch(prefillLineId, prefillRole) {
  if (!office.data || !office.data.lines.length) {
    try { office.data = await api("GET", "/api/office/status"); }
    catch (e) { /* 下面统一提示 */ }
  }
  const lines = (office.data && office.data.lines) || [];
  if (!lines.length) {
    showModal("还不能派活",
      "<p>还没有业务线。先去「线管理」打开一个示例线开关，或新建一条线（填业务内容自动生成岗位），再回来派活。</p>");
    return;
  }
  const draft = dispatchDraftLoad();
  const lineId = lines.some((l) => String(l.id) === String(prefillLineId))
    ? prefillLineId
    : (draft && lines.some((l) => String(l.id) === String(draft.lineId))
      ? draft.lineId : (office.lineId || lines[0].id));
  const lineOptions = lines.map((l) =>
    `<option value="${esc(l.id)}" ${String(l.id) === String(lineId) ? "selected" : ""}>${esc(l.name || l.id)}${l.status === "running" ? "" : "（已停止）"}</option>`).join("");
  const templateChips = DISPATCH_TEMPLATES.map((t) =>
    `<button type="button" class="btn btn-small dispatch-template" data-template="${t.key}">${esc(t.label)}</button>`).join("");
  const formatOptions = DISPATCH_FORMATS.map((f) =>
    `<option value="${esc(f)}">${esc(f)}</option>`).join("");
  const voiceSupported = !!speechRecognitionCtor();
  showModal("＋ 派活：给岗位派任务", `
    <div class="dispatch-note">说清<strong>目的</strong>就行：可以打字、点麦克风<strong>语音转文字</strong>，
    也可以把资料<strong>拖进来上传</strong>。提交后任务进入所选岗位队列，3D 气泡与时间线同步更新。
    ${state.ready ? "" : "<br><strong>当前运行条件未就绪</strong>（缺模型 Key 等）：任务会先排队、不会假装执行，补齐设置后即可运行。"}
    ${draft ? '<br><span class="tag tag-info">已恢复上次未提交的草稿</span>' : ""}</div>
    <form id="form-dispatch">
      <div class="dispatch-templates"><span class="muted small-note">常用模板一键填充：</span>${templateChips}</div>
      <div class="grid-2">
        <label>业务线<select id="dispatch-line">${lineOptions}</select></label>
        <label>派给哪个岗位<select id="dispatch-role"></select></label>
      </div>
      <label class="switch-row"><span>派给总控自动拆分派发（打开后由总控拆子任务再分给各岗位）</span>
        <input type="checkbox" id="dispatch-auto-split"></label>
      <label>任务标题（可留空，自动用目的第一句）<input id="dispatch-title" placeholder="例如 整理本月发票台账"></label>
      <label>任务目的 / 要求 *
        <span class="dispatch-purpose-wrap">
          <textarea id="dispatch-purpose" rows="5" maxlength="5000" required aria-required="true"
            placeholder="写清要达成什么目的、有什么要求。例如：把上传的 30 张发票整理成台账，金额对不上的单独列出来说明原因。"></textarea>
          <button type="button" class="btn btn-small" id="dispatch-voice"
            ${voiceSupported ? "" : "disabled"}>${icon("mic")} 语音输入</button>
        </span>
      </label>
      <div class="dispatch-voice-row">
        <span id="dispatch-voice-status" class="muted small-note">${voiceSupported
          ? "点「语音输入」开始说话，转好的文字会填进上面的目的框，可再修改。"
          : "当前窗口不支持语音识别（WebView2/浏览器能力检测未通过），请打字输入，或用输入法自带的语音输入。"}</span>
        <span id="dispatch-char-count" class="muted small-note">0 / 5000 字</span>
      </div>
      <div id="dispatch-dropzone" class="dispatch-dropzone" tabindex="0">
        <strong>上传资料</strong>：把文件拖到这里，或
        <button type="button" class="btn btn-small" id="dispatch-pick">选择文件</button>
        <span class="muted small-note">可多选；文档/表格/图片/音视频/压缩包，单文件 ≤20MB；资料存入该线「资料文件夹」并与任务关联。</span>
        <input type="file" id="dispatch-files" multiple hidden
          accept=".pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.txt,.md,.csv,.json,.xml,.html,.png,.jpg,.jpeg,.gif,.webp,.bmp,.svg,.mp4,.mov,.webm,.mp3,.wav,.m4a,.ogg,.zip,.rar,.7z">
      </div>
      <div id="dispatch-material-list"></div>
      <details class="advanced-field" id="dispatch-more-options">
        <summary>更多选项（交付物 / 优先级 / 截止 / 预算 / 验收 / 参考链接）</summary>
      <div class="grid-2">
        <label>交付物要求<input id="dispatch-deliverable" placeholder="例如 台账 Excel + 异常清单"></label>
        <label>交付物格式<select id="dispatch-format">${formatOptions}</select></label>
      </div>
      <div class="grid-2">
        <label>优先级
          <select id="dispatch-priority">
            <option value="high">高（优先处理）</option>
            <option value="normal" selected>中（正常排队）</option>
            <option value="low">低（有空再做）</option>
          </select>
        </label>
        <label>截止时间（可选）<input id="dispatch-deadline" type="datetime-local"></label>
      </div>
      <div class="grid-2">
        <label>预算上限（元，可选）<input id="dispatch-budget" type="number" min="0" step="0.01" placeholder="留空不限于此任务"></label>
        <label>验收标准（可选，留空继承该线标准）<input id="dispatch-acceptance" placeholder="什么样算做完"></label>
      </div>
      <label>参考链接（可选，每行一个）<textarea id="dispatch-links" rows="2" placeholder="https://…"></textarea></label>
      <div class="form-actions">
        <button type="button" class="btn btn-small" id="dispatch-estimate">预估成本</button>
        <span id="dispatch-estimate-result" class="muted small-note"></span>
      </div>
      </details>
      <div id="dispatch-result" aria-live="polite"></div>
      <label class="switch-row"><span>敏感任务（含客户/合同/财务资料时打开：只走主力模型，不走免费层；不打开也会按内容自动判定）</span>
        <input type="checkbox" id="dispatch-sensitive"></label>
      <div class="form-actions dispatch-actions-sticky">
        <button type="button" class="btn" id="dispatch-clear-draft">清空草稿</button>
        <button type="button" class="btn" id="dispatch-cancel">先不派了（草稿自动保存）</button>
        <button type="submit" class="btn btn-primary" id="dispatch-submit">派活（进入岗位队列）</button>
      </div>
    </form>`, { hideClose: true, wide: true });

  const materials = []; // {name,path,size,thumb?}
  const $id = (id) => document.getElementById(id);
  const controllerOf = (lid) => {
    const line = lines.find((l) => String(l.id) === String(lid)) || lines[0];
    return (line.roles || []).find(
      (r) => r.role === "controller" || r.name === "总控") || null;
  };
  const fillRoles = (lid, wanted) => {
    const line = lines.find((l) => String(l.id) === String(lid)) || lines[0];
    const roles = line.roles || [];
    $id("dispatch-role").innerHTML = roles.length
      ? roles.map((r) => {
          const value = r.role || r.name || "";
          return `<option value="${esc(value)}">${esc(r.name || value)}${value === "controller" || r.name === "总控" ? "（拆分派发）" : ""}</option>`;
        }).join("")
      : '<option value="">（这条线还没有岗位）</option>';
    /* 只选真实存在的岗位：想要的岗位不在本线时回落第一个岗位 */
    const values = roles.map((r) => r.role || r.name || "");
    $id("dispatch-role").value = values.includes(wanted) ? wanted
      : (values[0] || "");
    const ctrl = controllerOf(lid);
    const autoSplit = $id("dispatch-auto-split");
    autoSplit.disabled = !ctrl;
    if (!ctrl) autoSplit.checked = false;
    autoSplit.closest("label").title = ctrl ? ""
      : "这条线没有「总控」岗位，不能自动拆分；请直接选负责岗位，或先到岗位卡制定总控。";
    $id("dispatch-role").disabled = autoSplit.checked;
  };
  const collectDraft = () => ({
    lineId: $id("dispatch-line").value, role: $id("dispatch-role").value,
    autoSplit: $id("dispatch-auto-split").checked,
    title: $id("dispatch-title").value, purpose: $id("dispatch-purpose").value,
    deliverable: $id("dispatch-deliverable").value,
    format: $id("dispatch-format").value,
    priority: $id("dispatch-priority").value,
    deadline: $id("dispatch-deadline").value,
    budget: $id("dispatch-budget").value,
    acceptance: $id("dispatch-acceptance").value,
    links: $id("dispatch-links").value,
    materials: materials.map((m) => ({ name: m.name, path: m.path, size: m.size })),
  });
  const saveDraft = () => dispatchDraftSave(collectDraft());
  const renderMaterials = () => {
    $id("dispatch-material-list").innerHTML = materials.length
      ? '<div class="dispatch-materials">' + materials.map((m, i) => `
        <span class="dispatch-material">
          ${m.thumb ? `<img src="${m.thumb}" alt="" class="dispatch-thumb">` : ""}
          <span>${esc(m.name)}（${esc(fmtSize(m.size))}）</span>
          <button type="button" class="btn btn-small" data-remove-material="${i}">删除</button>
        </span>`).join("") + "</div>"
      : "";
    $$("[data-remove-material]", $id("dispatch-material-list")).forEach((b) =>
      b.addEventListener("click", async () => {
        const m = materials[Number(b.dataset.removeMaterial)];
        materials.splice(Number(b.dataset.removeMaterial), 1);
        renderMaterials(); saveDraft();
        try {
          await api("DELETE", "/api/lines/" +
            encodeURIComponent($id("dispatch-line").value) + "/materials",
            { path: m.path });
        } catch (e) { /* 已从任务移除；服务端删除失败不阻塞派活 */ }
      }));
  };
  const addFiles = async (fileList) => {
    const lid = $id("dispatch-line").value;
    for (const file of Array.from(fileList || [])) {
      if (materials.length >= 20) { toast("单次派活最多关联 20 份资料。"); break; }
      if (file.size > 20 * 1024 * 1024) {
        toast("「" + file.name + "」超过 20MB，未上传，请压缩或拆分。");
        continue;
      }
      try {
        const info = await uploadMaterial(lid, file);
        const item = { name: info.name, path: info.path, size: info.size };
        if (file.type && file.type.startsWith("image/")) {
          item.thumb = URL.createObjectURL(file);
        }
        materials.push(item);
        renderMaterials(); saveDraft();
        toast("资料已上传：" + info.name);
      } catch (err) {
        toast("资料上传失败：" + err.message);
      }
    }
  };

  fillRoles(lineId, prefillRole || (draft && draft.role) || "");
  if (draft) {
    $id("dispatch-auto-split").checked = !!draft.autoSplit;
    $id("dispatch-title").value = draft.title || "";
    $id("dispatch-purpose").value = draft.purpose || "";
    $id("dispatch-deliverable").value = draft.deliverable || "";
    if (draft.format) $id("dispatch-format").value = draft.format;
    if (draft.priority) $id("dispatch-priority").value = draft.priority;
    $id("dispatch-deadline").value = draft.deadline || "";
    $id("dispatch-budget").value = draft.budget || "";
    $id("dispatch-acceptance").value = draft.acceptance || "";
    $id("dispatch-links").value = draft.links || "";
    (draft.materials || []).forEach((m) => materials.push(m));
    fillRoles(lineId, prefillRole || draft.role || "");
    renderMaterials();
    if (draft.deliverable || draft.deadline || draft.budget ||
        draft.acceptance || draft.links ||
        (draft.priority && draft.priority !== "normal")) {
      $id("dispatch-more-options").open = true;
    }
  }
  const updateCount = () => {
    $id("dispatch-char-count").textContent =
      $id("dispatch-purpose").value.length + " / 5000 字";
  };
  updateCount();
  ["dispatch-title", "dispatch-purpose", "dispatch-deliverable",
   "dispatch-acceptance", "dispatch-links", "dispatch-budget",
   "dispatch-deadline"].forEach((id) =>
    $id(id).addEventListener("input", () => { updateCount(); saveDraft(); }));
  ["dispatch-format", "dispatch-priority"].forEach((id) =>
    $id(id).addEventListener("change", saveDraft));
  $id("dispatch-line").addEventListener("change", (ev) => {
    fillRoles(ev.target.value, ""); saveDraft();
  });
  $id("dispatch-role").addEventListener("change", saveDraft);
  $id("dispatch-auto-split").addEventListener("change", (ev) => {
    $id("dispatch-role").disabled = ev.target.checked;
    if (ev.target.checked) $id("dispatch-role").value = "controller";
    saveDraft();
  });
  $$(".dispatch-template").forEach((b) =>
    b.addEventListener("click", () => {
      const t = DISPATCH_TEMPLATES.find((x) => x.key === b.dataset.template);
      if (!t) return;
      $id("dispatch-title").value = t.title;
      $id("dispatch-purpose").value = t.purpose;
      $id("dispatch-deliverable").value = t.deliverable;
      $id("dispatch-format").value = t.format;
      $id("dispatch-auto-split").checked = t.role === "controller";
      fillRoles($id("dispatch-line").value, t.role);
      $id("dispatch-more-options").open = true;
      updateCount(); saveDraft();
      toast("已填充「" + t.label + "」模板，改一改就能派活。");
    }));
  const dropzone = $id("dispatch-dropzone");
  $id("dispatch-pick").addEventListener("click", () => $id("dispatch-files").click());
  $id("dispatch-files").addEventListener("change", (ev) => {
    addFiles(ev.target.files); ev.target.value = "";
  });
  ["dragenter", "dragover"].forEach((evName) =>
    dropzone.addEventListener(evName, (ev) => {
      ev.preventDefault(); dropzone.classList.add("drag-over");
    }));
  ["dragleave", "drop"].forEach((evName) =>
    dropzone.addEventListener(evName, (ev) => {
      ev.preventDefault(); dropzone.classList.remove("drag-over");
    }));
  dropzone.addEventListener("drop", (ev) => addFiles(ev.dataTransfer.files));

  /* 语音输入：Web Speech API，能力检测 + 如实降级提示 */
  let recognition = null, recording = false;
  const voiceBtn = $id("dispatch-voice");
  const voiceStatus = $id("dispatch-voice-status");
  const stopVoice = () => {
    if (recognition && recording) { try { recognition.stop(); } catch (e) {} }
  };
  if (voiceSupported) {
    voiceBtn.addEventListener("click", () => {
      if (recording) { stopVoice(); return; }
      const Ctor = speechRecognitionCtor();
      recognition = new Ctor();
      recognition.lang = "zh-CN";
      recognition.continuous = true;
      recognition.interimResults = true;
      let baseText = $id("dispatch-purpose").value;
      if (baseText && !/[。！？\n]$/.test(baseText)) baseText += "。";
      recognition.onstart = () => {
        recording = true;
        voiceBtn.innerHTML = icon("stop") + " 停止语音";
        voiceBtn.classList.add("recording");
        voiceStatus.textContent = "正在听…说话即可，文字会实时填入目的框；点「停止语音」结束。";
      };
      recognition.onresult = (ev) => {
        let finalText = "", interim = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const r = ev.results[i];
          if (r.isFinal) finalText += r[0].transcript;
          else interim += r[0].transcript;
        }
        if (finalText) baseText += finalText;
        $id("dispatch-purpose").value = baseText + interim;
        updateCount();
      };
      recognition.onerror = (ev) => {
        const msgs = {
          "not-allowed": "麦克风权限被拒绝：请在系统/浏览器设置里允许麦克风，或改打字输入。",
          "no-speech": "没听到声音，已停止；可再点「语音输入」重试。",
          "audio-capture": "没找到麦克风设备，请检查后重试，或改打字输入。",
          "network": "语音识别服务连不上（部分窗口环境不支持在线识别），请改打字或用输入法语音输入。",
          "service-not-allowed": "当前窗口不允许语音识别服务，请改打字或用输入法语音输入。",
        };
        voiceStatus.textContent = msgs[ev.error] ||
          ("语音识别出错（" + ev.error + "），请重试或打字输入。");
      };
      recognition.onend = () => {
        recording = false;
        voiceBtn.innerHTML = icon("mic") + " 语音输入";
        voiceBtn.classList.remove("recording");
        if (!/权限|没听到|麦克风|连不上|不允许|出错/.test(voiceStatus.textContent)) {
          voiceStatus.textContent = "语音已转成文字填入目的框，可修改；再点可继续说。";
        }
        saveDraft();
      };
      try { recognition.start(); }
      catch (e) {
        voiceStatus.textContent = "语音识别启动失败，请重试或打字输入。";
      }
    });
  }
  const estimateBtn = $id("dispatch-estimate");
  if (estimateBtn) estimateBtn.addEventListener("click", async () => {
    try {
      const data = await api("POST", "/api/cost-estimate", {
        line_id: $id("dispatch-line").value,
        purpose: $id("dispatch-purpose").value,
      });
      $id("dispatch-estimate-result").textContent =
        "预估约 " + data.est_input_tokens + " 输入 + " +
        data.est_output_tokens + " 输出 token" +
        (data.est_cost_cny != null
          ? "，约 ¥" + data.est_cost_cny + "（今日剩余 ¥" +
            data.remaining_cny + "）"
          : "（未配置单价，无法折算金额）") +
        (data.warning ? "。注意：" + data.warning : "") + "。" + data.note;
    } catch (e) { handleError(e, "成本预估失败"); }
  });
  $id("dispatch-clear-draft").addEventListener("click", () => {
    dispatchDraftSave(null);
    closeModal();
    toast("草稿已清空。");
  });
  $id("dispatch-cancel").addEventListener("click", () => {
    stopVoice(); saveDraft(); closeModal();
    toast("草稿已自动保存，下次点「派活」还在。");
  });
  $id("form-dispatch").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    stopVoice();
    const purpose = $id("dispatch-purpose").value.trim();
    let title = $id("dispatch-title").value.trim();
    if (!purpose) {
      const box = $id("dispatch-purpose");
      box.classList.add("field-invalid");
      box.setAttribute("aria-invalid", "true");
      toast("任务目的是必填项：请先写清要做什么（打字或语音都可以）。");
      box.scrollIntoView({ behavior: "smooth", block: "center" });
      box.focus();
      return;
    }
    $id("dispatch-purpose").classList.remove("field-invalid");
    $id("dispatch-purpose").removeAttribute("aria-invalid");
    if (!title) title = purpose.split(/[。\n]/)[0].slice(0, 60);
    const budgetRaw = $id("dispatch-budget").value;
    const budget = budgetRaw === "" ? null : Number(budgetRaw);
    if (budget !== null && (!Number.isFinite(budget) || budget < 0)) {
      toast("预算上限请填不小于 0 的数字，或留空。");
      return;
    }
    const links = $id("dispatch-links").value.split("\n")
      .map((x) => x.trim()).filter(Boolean);
    const badLink = links.find((x) => !/^https?:\/\//i.test(x));
    if (badLink) { toast("参考链接需以 http:// 或 https:// 开头：" + badLink); return; }
    const lid = $id("dispatch-line").value;
    const ctrl = controllerOf(lid);
    const autoSplit = $id("dispatch-auto-split").checked && !!ctrl;
    const roleValue = autoSplit
      ? (ctrl.role || ctrl.name) : $id("dispatch-role").value;
    if (!roleValue) {
      toast("这条线还没有岗位，不能派活。请先到该线「岗位卡」制定岗位。");
      return;
    }
    const btn = $id("dispatch-submit");
    setBusy(btn, true, "派活中…");
    try {
      const task = await api("POST",
        "/api/lines/" + encodeURIComponent(lid) + "/tasks", {
          title,
          goal: purpose,
          assignee_role: roleValue,
          deliverable: $id("dispatch-deliverable").value,
          priority: $id("dispatch-priority").value,
          acceptance: $id("dispatch-acceptance").value,
          input: {
            text: purpose,
            materials: materials.map((m) => m.path),
            links,
            deadline: $id("dispatch-deadline").value || "",
            budget_cny: budget,
            deliverable_format: $id("dispatch-format").value,
            auto_split: autoSplit,
            sensitive: !!($id("dispatch-sensitive") &&
              $id("dispatch-sensitive").checked),
          },
        });
      const line = lines.find((l) => String(l.id) === String(lid));
      const roleName = autoSplit ? "总控（自动拆分派发）"
        : (ROLE_NAMES[roleValue] || roleValue || "所选岗位");
      const note = (task && task.dispatch && task.dispatch.queue_note) ||
        "已派活并进入岗位队列（排队中）。";
      dispatchDraftSave(null);
      closeModal();
      toast("已派给「" + (line ? line.name : "") + " · " + roleName + "」队列。" + note);
      const deviation = task && task.dispatch && task.dispatch.deviation;
      if (deviation && deviation.warning) {
        setTimeout(() => toast(deviation.warning), 600);
      }
      office.lineId = lid;
      office._renderSig = null;
      loadOffice();
      if (String(state.currentLineId) === String(lid)) loadTasks();
    } catch (err) {
      resultBox($id("dispatch-result"), false,
        "派活失败：" + esc(fmtValue(err.message)) + "（草稿已保存，不会丢）");
      saveDraft();
    } finally { setBusy(btn, false); }
  });
}
function startOfficePolling() {
  if (office.timer) return;
  office.timer = setInterval(() => {
    if (document.hidden) return;
    if (state.view === "office") loadOffice();
    else if (state.view === "dashboard") loadOffice(); // 同步顶部全局状态
  }, 3000);
}

/* ---------- 岗位制定：模板库 + 向导 ---------- */
const ROLE_TEMPLATES = [
  { key: "controller", name: "总控", style: "commander", color: "#2f5fd0",
    responsibility: "拆解目标、派单、汇总回执、把控预算与审批",
    scope_out: "不亲自做具体交付物；不绕过审批跨线/外发/删除",
    inputs: "线目标、任务单", outputs: "子任务单、汇总报告",
    tools: "任务单、审批中心、预算与日志", reports_to: "用户（老板）",
    deliverable: "子任务单与汇总报告", acceptance: "子任务齐全且回执可追溯" },
  { key: "research", name: "研究", style: "scholar", color: "#1d9e75",
    responsibility: "调研资料、核查事实与来源",
    scope_out: "不下无来源的结论；不直接对外发布",
    inputs: "研究问题、素材", outputs: "研究笔记（附来源）",
    tools: "网页检索、素材库、引用核查", reports_to: "总控",
    deliverable: "研究笔记（附来源）", acceptance: "关键结论有可核查来源" },
  { key: "production", name: "制作", style: "maker", color: "#f08c2e",
    responsibility: "按任务单产出交付物与中间产物",
    scope_out: "不自验收自己的交付物；不直接发布/付款",
    inputs: "任务单、研究笔记", outputs: "交付物文件、回执",
    tools: "文档/表格处理、本地校验引擎、产物目录", reports_to: "总控",
    deliverable: "交付物文件与回执", acceptance: "产物落盘且满足任务单验收标准" },
  { key: "review", name: "审查", style: "inspector", color: "#d6455b",
    responsibility: "独立审查产物质量、风险与合规",
    scope_out: "不替制作改交付物；不放行样品冒充真实交付",
    inputs: "回执、产物", outputs: "审查结论（通过/打回及理由）",
    tools: "验收标准、异常清单、产物核对", reports_to: "总控",
    deliverable: "审查结论（通过/打回及理由）", acceptance: "审查意见具体、可执行" },
  { key: "operations", name: "运营", style: "headset", color: "#0e9bb5",
    responsibility: "排期、上架准备、数据复盘与节奏把控",
    scope_out: "不直接发布（发布走审批）；不承诺未核实的效果数据",
    inputs: "交付物、平台规则、数据报表", outputs: "排期表、复盘记录",
    tools: "排期表、数据报表、审批中心", reports_to: "总控",
    deliverable: "排期表与复盘记录", acceptance: "排期可执行、复盘有数据依据" },
  { key: "support", name: "客服", style: "bow", color: "#b565a7",
    responsibility: "答疑、收集客户反馈、整理常见问题",
    scope_out: "不承诺退款/赔偿（走审批）；不泄露客户隐私",
    inputs: "客户问题、产品资料", outputs: "答疑记录、问题清单",
    tools: "知识库、答疑模板", reports_to: "总控",
    deliverable: "答疑记录与问题清单", acceptance: "问题有明确答复、未决问题有跟进记录" },
  { key: "finance", name: "财务", style: "visor", color: "#c9a227",
    responsibility: "对账、成本统计、预算提醒",
    scope_out: "不直接付款（付款走审批）；不改原始票据数据",
    inputs: "票据、成本记录、预算", outputs: "对账表、成本报告",
    tools: "台账校验、成本日志", reports_to: "用户（老板）",
    deliverable: "对账表与成本报告", acceptance: "账目可追溯、异常有清单" },
  { key: "accountant", name: "会计", style: "glasses", color: "#8a6d1f",
    responsibility: "记账、发票税务、报表、预算、报销审核与对账",
    scope_out: "不直接付款（付款走审批）；不改原始票据；税务重大事项提示专业复核",
    inputs: "票据、银行流水、报销单", outputs: "凭证、财务报表、对账表、异常清单",
    tools: "记账与报表包、发票税务包、台账校验", reports_to: "用户（老板）",
    deliverable: "财务报表与对账异常清单", acceptance: "借贷平衡、三表勾稽、异常逐项有说明" },
  { key: "purchaser", name: "采购", style: "cap", color: "#1f7a5c",
    responsibility: "供应商管理、询价比价、采购合同、库存与到货验收",
    scope_out: "不直接付款/下单（走审批）；单一来源须说明理由",
    inputs: "采购需求、报价单、合同", outputs: "比价表、采购建议、验收单、库存台账",
    tools: "比价与供应商评估包、库存验收包", reports_to: "总控",
    deliverable: "比价表与采购建议", acceptance: "规格口径一致、价税运费账期齐全" },
  { key: "admin", name: "行政", style: "bun", color: "#5b7fb8",
    responsibility: "公文通知、会议纪要与决议跟踪、日程、档案管理",
    scope_out: "对外发文走审批；涉密档案借阅走审批",
    inputs: "会议记录、发文需求、档案", outputs: "公文、会议纪要、决议跟踪表、档案台账",
    tools: "公文包、会议纪要包、档案台账包", reports_to: "总控",
    deliverable: "公文/纪要与决议跟踪表", acceptance: "要素齐全、决议有责任人期限" },
  { key: "hr", name: "人事", style: "bow", color: "#a85b8a",
    responsibility: "招聘与简历筛选、考勤绩效、培训、劳动合同与入离职",
    scope_out: "不泄露员工隐私；录用/辞退决定由用户确认",
    inputs: "岗位需求、简历、考勤数据", outputs: "JD、筛选评分表、考勤绩效表、合同清单",
    tools: "招聘包、考勤绩效包、劳动合同包", reports_to: "用户（老板）",
    deliverable: "招聘/考勤绩效成果与清单", acceptance: "标准一致、隐私保护、手续留痕" },
  { key: "engineer", name: "工程", style: "visor", color: "#b86a2e",
    responsibility: "项目计划与进度、图纸会审、施工方案、安全质量检查",
    scope_out: "方案须有资质人员审核；重大隐患立即上报不擅自处置",
    inputs: "项目目标、图纸、现场记录", outputs: "项目计划、会审记录、施工方案、检查整改单",
    tools: "项目管理包、图纸会审包、安全质量包", reports_to: "总控",
    deliverable: "项目计划与检查整改闭环记录", acceptance: "里程碑可验收、隐患整改闭环" },
  { key: "legal", name: "法务", style: "scarf", color: "#4a4a72",
    responsibility: "合同审查、法规检索、合规清单与法律风险提示",
    scope_out: "不替代律师；重大合同/诉讼仲裁升级执业律师处理",
    inputs: "合同文本、业务场景", outputs: "审查意见、风险清单、合规清单",
    tools: "合同审查包、合规检索包、风险提示包", reports_to: "用户（老板）",
    deliverable: "合同审查意见与风险清单", acceptance: "风险分级、建议可执行、依据可查" },
  { key: "sales", name: "销售", style: "headset", color: "#1f8a70",
    responsibility: "客户管理与商机推进、报价跟进、销售话术、市场竞品分析、合同回款与渠道管理",
    scope_out: "不虚假宣传不超权限承诺价格/账期；对外报价与合同走审批；不泄露客户数据",
    inputs: "客户线索、产品资料、价格政策、竞品信息", outputs: "客户台账、商机漏斗、报价单、跟进记录、回款计划",
    tools: "CRM 方法包、报价跟进包、话术包、竞品分析包、回款跟踪包", reports_to: "总控",
    deliverable: "商机漏斗与报价跟进/回款计划", acceptance: "跟进留痕、报价价税一致、回款节点无遗漏" },
  { key: "custom", name: "", style: "auto", color: "",
    responsibility: "", scope_out: "", inputs: "", outputs: "",
    tools: "", reports_to: "总控", deliverable: "", acceptance: "" },
];
function avatarSelectHtml(current) {
  return Object.keys(AVATAR_STYLE_NAMES).map((k) =>
    `<option value="${k}" ${k === current ? "selected" : ""}>${esc(AVATAR_STYLE_NAMES[k])}</option>`).join("");
}
function colorSelectHtml(current) {
  const opts = ['<option value="">自动配色</option>'].concat(ROLE_PALETTE.map((c) =>
    `<option value="${c}" ${c === current ? "selected" : ""}>${c}</option>`));
  return opts.join("");
}
function openRoleWizard(prefill) {
  const lines = state.lines.length ? state.lines
    : (office.data ? office.data.lines : []);
  const lineOptions = lines.map((l) =>
    `<option value="${esc(l.id)}" ${String(l.id) === String(state.currentLineId) ? "selected" : ""}>${esc(l.name || l.id)}</option>`).join("");
  const templateOptions = ROLE_TEMPLATES.map((t) =>
    `<option value="${t.key}">${t.key === "custom" ? "完全自定义" : "模板：" + esc(t.name)}</option>`).join("");
  const copyOptions = '<option value="">不复制</option>' + state.roles.map((r, i) =>
    `<option value="${i}">复制已有岗位：${esc(r.name || r.role)}</option>`).join("");
  showModal("制定新岗位", `
    <p class="muted">先选模板一键套用（可改），或复制已有岗位，或完全自定义。
    <strong>没有交付物或验收标准的岗位不能保存为正式岗位。</strong>
    保存后 3D 办公室立即新增对应工位与形象。</p>
    <div class="grid-2">
      <label>岗位模板<select id="wizard-template">${templateOptions}</select></label>
      <label>复制已有岗位<select id="wizard-copy">${copyOptions}</select></label>
    </div>
    <div class="grid-2">
      <label>所属业务线<select id="wizard-line">${lineOptions}</select></label>
      <label>汇报对象<input id="wizard-reports" placeholder="例如 总控 / 用户（老板）"></label>
    </div>
    <div class="grid-2">
      <label>岗位名称 *<input id="wizard-name" placeholder="例如 运营"></label>
      <label>岗位标识 role<input id="wizard-role" placeholder="英文标识，如 operations"></label>
    </div>
    <label>职责（负责什么）<textarea id="wizard-responsibility" rows="2"></textarea></label>
    <label>不负责什么<textarea id="wizard-scope-out" rows="2"></textarea></label>
    <div class="grid-2">
      <label>输入材料<textarea id="wizard-inputs" rows="2"></textarea></label>
      <label>输出（过程产物）<textarea id="wizard-outputs" rows="2"></textarea></label>
    </div>
    <label>可用工具 / 技能<input id="wizard-tools" placeholder="例如 网页检索、表格处理"></label>
    <div class="grid-2">
      <label>输出交付物 *<textarea id="wizard-deliverable" rows="2" placeholder="最终交什么"></textarea></label>
      <label>验收标准 *<textarea id="wizard-acceptance" rows="2" placeholder="什么样算合格、谁验收"></textarea></label>
    </div>
    <fieldset style="border:1px solid var(--border);border-radius:9px;padding:10px 14px;margin-bottom:12px">
      <legend style="font-weight:700;font-size:13px">权限边界（默认需人工审批）</legend>
      <label class="switch-row">发布需审批<input type="checkbox" id="wizard-boundary-publish" checked></label>
      <label class="switch-row">付款需审批<input type="checkbox" id="wizard-boundary-payment" checked></label>
      <label class="switch-row">对外发送需审批<input type="checkbox" id="wizard-boundary-send" checked></label>
      <label class="switch-row">删除需审批<input type="checkbox" id="wizard-boundary-delete" checked></label>
    </fieldset>
    <div class="grid-2">
      <label>形象<select id="wizard-avatar-style">${avatarSelectHtml("auto")}</select></label>
      <label>配色<select id="wizard-avatar-color">${colorSelectHtml("")}</select></label>
    </div>
    <div id="wizard-error" aria-live="polite"></div>
    <div class="form-actions">
      <button class="btn btn-primary" id="wizard-save">保存为正式岗位</button>
      <button class="btn" id="wizard-cancel">取消</button>
    </div>`, { wide: true, hideClose: true });
  const set = (id, v) => { const el = $(id); if (el) el.value = v || ""; };
  const applyTemplate = (key) => {
    const t = ROLE_TEMPLATES.find((x) => x.key === key) || ROLE_TEMPLATES[ROLE_TEMPLATES.length - 1];
    set("#wizard-name", t.name);
    set("#wizard-role", t.key === "custom" ? "" : t.key);
    set("#wizard-responsibility", t.responsibility);
    set("#wizard-scope-out", t.scope_out);
    set("#wizard-inputs", t.inputs);
    set("#wizard-outputs", t.outputs);
    set("#wizard-tools", t.tools);
    set("#wizard-reports", t.reports_to);
    set("#wizard-deliverable", t.deliverable);
    set("#wizard-acceptance", t.acceptance);
    set("#wizard-avatar-style", t.style || "auto");
    set("#wizard-avatar-color", t.color || "");
  };
  $("#wizard-template").addEventListener("change", (ev) => applyTemplate(ev.target.value));
  $("#wizard-copy").addEventListener("change", (ev) => {
    if (ev.target.value === "") return;
    const r = state.roles[Number(ev.target.value)];
    if (!r) return;
    set("#wizard-name", (r.name || "") + "（副本）");
    set("#wizard-role", (r.role || "") + "_copy");
    set("#wizard-responsibility", r.responsibility);
    set("#wizard-scope-out", r.scope_out);
    set("#wizard-inputs", roleFieldText(r.inputs));
    set("#wizard-outputs", roleFieldText(r.outputs));
    set("#wizard-tools", r.tools);
    set("#wizard-reports", r.reports_to);
    set("#wizard-deliverable", r.deliverable);
    set("#wizard-acceptance", r.acceptance);
    set("#wizard-avatar-style", (r.avatar && r.avatar.style) || "auto");
    set("#wizard-avatar-color", (r.avatar && r.avatar.color) || "");
    const b = r.boundary || {};
    $("#wizard-boundary-publish").checked = b.publish !== false;
    $("#wizard-boundary-payment").checked = b.payment !== false;
    $("#wizard-boundary-send").checked = b.send_external !== false;
    $("#wizard-boundary-delete").checked = b.delete !== false;
  });
  applyTemplate(prefill || "operations");
  $("#wizard-template").value = prefill || "operations";
  $("#wizard-cancel").addEventListener("click", closeModal);
  $("#wizard-save").addEventListener("click", async (ev) => {
    const get = (id) => ($(id) ? $(id).value.trim() : "");
    const name = get("#wizard-name");
    const deliverable = get("#wizard-deliverable");
    const acceptance = get("#wizard-acceptance");
    const missing = [];
    if (!name) missing.push("岗位名称");
    if (!deliverable) missing.push("输出交付物");
    if (!acceptance) missing.push("验收标准");
    if (missing.length) {
      $("#wizard-error").innerHTML = '<div class="result-box result-bad">不能保存为正式岗位，缺少：' +
        esc(missing.join("、")) + "。请补齐后再保存。</div>";
      return;
    }
    const lineId = $("#wizard-line").value || state.currentLineId;
    if (!lineId) {
      $("#wizard-error").innerHTML = '<div class="result-box result-bad">请先选择所属业务线（没有线时先去线管理建线）。</div>';
      return;
    }
    const roleKey = get("#wizard-role") ||
      ("custom_" + Math.random().toString(36).slice(2, 8));
    const responsibility = get("#wizard-responsibility");
    const newRole = {
      role: roleKey, name, responsibility,
      scope_out: get("#wizard-scope-out"),
      inputs: get("#wizard-inputs"), outputs: get("#wizard-outputs"),
      tools: get("#wizard-tools"), reports_to: get("#wizard-reports"),
      deliverable, acceptance,
      boundary: {
        publish: $("#wizard-boundary-publish").checked,
        payment: $("#wizard-boundary-payment").checked,
        send_external: $("#wizard-boundary-send").checked,
        delete: $("#wizard-boundary-delete").checked,
      },
      avatar: { style: $("#wizard-avatar-style").value,
                color: $("#wizard-avatar-color").value || undefined },
      prompt: "你是「" + name + "」岗位。" + responsibility +
        (get("#wizard-scope-out") ? "不负责：" + get("#wizard-scope-out") + "。" : "") +
        "交付物：" + deliverable + "。验收标准：" + acceptance + "。",
    };
    setBusy(ev.target, true, "保存中…");
    try {
      const existing = asArray(
        await api("GET", "/api/lines/" + encodeURIComponent(lineId) + "/roles"),
        ["roles"]);
      if (existing.some((r) => r.role === roleKey)) {
        throw new Error("岗位标识「" + roleKey + "」在这条线已存在，请换一个标识。");
      }
      await api("PUT", "/api/lines/" + encodeURIComponent(lineId) + "/roles",
        { roles: existing.concat([newRole]) });
      closeModal();
      toast("岗位「" + name + "」已制定，3D 办公室工位已更新。");
      office.lineId = lineId;
      if (String(lineId) === String(state.currentLineId)) await loadRoles();
      await loadOffice();
      if (state.view !== "office") showView("office");
    } catch (err) {
      $("#wizard-error").innerHTML = '<div class="result-box result-bad">保存失败：' +
        esc(fmtValue(err.message)) + "</div>";
    } finally { setBusy(ev.target, false); }
  });
}

/* ---------- 新建业务线向导：填内容自动生成岗位 ---------- */
const lineWizard = { roles: [], methodLabel: "", mode: "create", lineId: null };
function openLineWizardLegacy(mode, lineId) {
  lineWizard.mode = mode || "create";
  lineWizard.lineId = lineId || null;
  lineWizard.roles = [];
  const supplement = lineWizard.mode === "supplement";
  const line = supplement ? lineById(lineId) : null;
  showModal(supplement ? "根据业务描述自动补充岗位" : "新建业务线：填内容，自动生成岗位", `
    <p class="muted">${supplement
      ? "填写这条线的业务内容，软件自动生成岗位方案。预览确认后只补充新岗位，不覆盖已有岗位、任务与记忆；同名/同标识冲突会在预览中标出。"
      : "只需填写业务内容，点「自动生成岗位」后软件生成完整岗位方案。预览可增删、改名、改职责、调整顺序，确认后一键创建业务线与全部岗位。"}</p>
    <div class="grid-2">
      <label>业务线名称 *<input id="lw-name" placeholder="例如 发票台账线"
        value="${esc(line ? line.name || "" : "")}" ${supplement ? "readonly" : ""}></label>
      <label>每日预算上限（元）<input id="lw-budget" type="number" min="0" step="0.01"
        value="${esc(line ? line.budget_daily_cny : 20)}" ${supplement ? "readonly" : ""}></label>
    </div>
    <label>目标 / 最终交付物<input id="lw-goal" placeholder="例如 交付校验过的发票台账 Excel 与异常清单"
      value="${esc(line ? line.goal || "" : "")}"></label>
    <label>业务描述<textarea id="lw-description" rows="3"
      placeholder="例如：客户把每月票据发来，我们识别字段、校验金额税率、整理成台账，异常单独列清单交付"></textarea></label>
    <label>流程步骤（每行一步，写了就按步骤一步一岗生成）<textarea id="lw-process" rows="4"
      placeholder="收集票据&#10;识别字段&#10;校验金额与税率&#10;整理台账与异常清单"></textarea></label>
    <div class="grid-2">
      <label>输入材料<input id="lw-inputs" placeholder="例如 客户票据图片 / 商品表"></label>
      <label>平台 / 渠道<input id="lw-channel" placeholder="例如 闲鱼 / Upwork / 微信"></label>
    </div>
    <div class="grid-2">
      <label>不能碰的事项<input id="lw-forbidden" placeholder="例如 不改原始金额、不承诺包过"></label>
      <label>验收标准<input id="lw-acceptance" placeholder="例如 异常全部标出、金额可追溯"
        value="${esc(line ? line.acceptance || "" : "")}"></label>
    </div>
    <label>生成方式
      <select id="lw-model-line">
        <option value="">确定性拆分（不调用模型、不联网）</option>
        <option value="__pool__">用模型池生成/优化（免费优先自动切换；业务内容将发送给池中服务商）</option>
        ${(state.lines || []).filter((l) => l.model_verified).map((l) =>
          `<option value="${esc(l.id)}">用已验证模型生成：线「${esc(l.name)}」（业务内容将发送给该线服务商，费用记该线账号）</option>`).join("")}
      </select>
    </label>
    <div class="form-actions">
      <button class="btn btn-primary" id="lw-generate">自动生成岗位</button>
      <button class="btn" id="lw-cancel">取消</button>
    </div>
    <div id="lw-result" aria-live="polite"></div>`, { wide: true, hideClose: true });
  $("#lw-cancel").addEventListener("click", () => { office.previewing = false; closeModal(); loadOffice(); });
  $("#lw-generate").addEventListener("click", async (ev) => {
    const get = (id) => ($(id) ? $(id).value.trim() : "");
    if (!supplement && !get("#lw-name")) {
      $("#lw-result").innerHTML = '<div class="result-box result-bad">请填写业务线名称。</div>';
      return;
    }
    if (!supplement) {
      try { validateBudgetInput($("#lw-budget").value, "每日预算上限"); }
      catch (e) {
        $("#lw-result").innerHTML = '<div class="result-box result-bad">' + esc(e.message) + "</div>";
        return;
      }
    }
    if (!get("#lw-goal") && !get("#lw-description") && !get("#lw-process")) {
      $("#lw-result").innerHTML = '<div class="result-box result-bad">请至少填写目标、业务描述或流程步骤，软件才能自动生成岗位。</div>';
      return;
    }
    setBusy(ev.target, true, "生成中…");
    try {
      const data = await api("POST", "/api/roles/generate", {
        name: get("#lw-name"), goal: get("#lw-goal"),
        description: get("#lw-description"), process: get("#lw-process"),
        inputs: get("#lw-inputs"), channel: get("#lw-channel"),
        forbidden: get("#lw-forbidden"), acceptance: get("#lw-acceptance"),
        line_id: lineWizard.lineId,
        model_line_id: $("#lw-model-line") ? $("#lw-model-line").value || null : null,
      });
      lineWizard.roles = data.roles || [];
      lineWizard.methodLabel = data.method_label || "";
      lineWizard.note = data.note || "";
      renderLineWizardPreview();
      const preview = $("#lw-result");
      if (preview) preview.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (err) {
      $("#lw-result").innerHTML = '<div class="result-box result-bad">生成失败：' +
        esc(fmtValue(err.message)) + "</div>";
    } finally { setBusy(ev.target, false); }
  });
}
function renderLineWizardPreview() {
  const box = $("#lw-result");
  if (!box) return;
  const supplement = lineWizard.mode === "supplement";
  const existing = supplement ? state.roles : [];
  const conflict = (r) => existing.some((e) =>
    e.role === r.role || e.name === r.name);
  const flow = lineWizard.roles.map((r, i) =>
    `<span class="tag ${conflict(r) ? "tag-warn" : "tag-info"}">${esc(r.name)}${conflict(r) ? "（与已有岗位冲突）" : ""}</span>` +
    (i < lineWizard.roles.length - 1 ? ' <span class="muted">→</span> ' : "")).join("");
  box.innerHTML = `
    <hr>
    <p><span class="tag tag-info">${esc(lineWizard.methodLabel)}</span>
    <span class="muted">共 ${lineWizard.roles.length} 个岗位，可增删、改名、改职责、调整顺序；确认后${supplement ? "补充到该线" : "一键创建业务线与全部岗位"}，3D 办公室按实际数量显示。</span></p>
    ${lineWizard.note ? `<p class="warn-text small-note">${esc(lineWizard.note)}</p>` : ""}
    <p><strong>流程关系：</strong>${flow || "暂无岗位"}</p>
    <div id="lw-preview-list">${lineWizard.roles.map((r, i) => `
      <div class="role-card" data-lw-idx="${i}" style="border-top:4px solid ${esc(roleColor(r, i))}">
        <div class="role-head">
          <strong>${i + 1}. ${esc(r.name)}</strong>
          <span class="btn-row">
            <button class="btn btn-small" data-lw-up="${i}" ${i === 0 ? "disabled" : ""}>上移</button>
            <button class="btn btn-small" data-lw-down="${i}" ${i === lineWizard.roles.length - 1 ? "disabled" : ""}>下移</button>
            <button class="btn btn-small btn-danger-outline" data-lw-del="${i}">删除</button>
          </span>
        </div>
        ${conflict(r) ? '<p class="warn-text small-note">与已有岗位同名/同标识：创建时将跳过此岗位（不覆盖已有岗位），或改名后保留。</p>' : ""}
        <div class="grid-2">
          <label>岗位名称<input data-lw-field="name" value="${esc(r.name)}"></label>
          <label>汇报对象<input data-lw-field="reports_to" value="${esc(r.reports_to || "")}"></label>
        </div>
        <label>职责<textarea data-lw-field="responsibility" rows="2">${esc(r.responsibility || "")}</textarea></label>
        <label>不负责什么<textarea data-lw-field="scope_out" rows="1">${esc(r.scope_out || "")}</textarea></label>
        <div class="grid-2">
          <label>输入材料<input data-lw-field="inputs" value="${esc(r.inputs || "")}"></label>
          <label>可用工具<input data-lw-field="tools" value="${esc(r.tools || "")}"></label>
        </div>
        <div class="grid-2">
          <label>交付物 *<textarea data-lw-field="deliverable" rows="2">${esc(r.deliverable || "")}</textarea></label>
          <label>验收标准 *<textarea data-lw-field="acceptance" rows="2">${esc(r.acceptance || "")}</textarea></label>
        </div>
        <p class="muted small-note">形象：${esc(AVATAR_STYLE_NAMES[(r.avatar && r.avatar.style) || "auto"] || "")}
          · 配色 ${esc((r.avatar && r.avatar.color) || "自动")}
          · 权限边界：${["publish", "payment", "send_external", "delete"].map((k) =>
            ({ publish: "发布", payment: "付款", send_external: "外发", delete: "删除" }[k]) +
            (!r.boundary || r.boundary[k] !== false ? "需审批" : "免审批")).join("、")}</p>
        <details><summary class="muted small-note">岗位提示词（保存后注入执行上下文）</summary>
          <p class="muted small-note">${esc(r.prompt || "")}</p></details>
      </div>`).join("")}</div>
    <div class="form-actions wizard-sticky-actions">
      <button class="btn" id="lw-add">再加一个岗位</button>
      <button class="btn btn-primary" id="lw-confirm">${supplement ? "确认补充这些岗位" : "确认创建业务线与全部岗位"}</button>
    </div>
    <div id="lw-confirm-result" aria-live="polite"></div>`;
  const collect = () => {
    $$("#lw-preview-list .role-card").forEach((card) => {
      const i = Number(card.dataset.lwIdx);
      const get = (f) => {
        const el = card.querySelector('[data-lw-field="' + f + '"]');
        return el ? el.value.trim() : "";
      };
      Object.assign(lineWizard.roles[i], {
        name: get("name"), reports_to: get("reports_to"),
        responsibility: get("responsibility"), scope_out: get("scope_out"),
        inputs: get("inputs"), tools: get("tools"),
        deliverable: get("deliverable"), acceptance: get("acceptance"),
      });
    });
  };
  $$("[data-lw-del]", box).forEach((b) => b.addEventListener("click", () => {
    collect(); lineWizard.roles.splice(Number(b.dataset.lwDel), 1);
    renderLineWizardPreview();
  }));
  $$("[data-lw-up]", box).forEach((b) => b.addEventListener("click", () => {
    collect(); const i = Number(b.dataset.lwUp);
    [lineWizard.roles[i - 1], lineWizard.roles[i]] =
      [lineWizard.roles[i], lineWizard.roles[i - 1]];
    renderLineWizardPreview();
  }));
  $$("[data-lw-down]", box).forEach((b) => b.addEventListener("click", () => {
    collect(); const i = Number(b.dataset.lwDown);
    [lineWizard.roles[i + 1], lineWizard.roles[i]] =
      [lineWizard.roles[i], lineWizard.roles[i + 1]];
    renderLineWizardPreview();
  }));
  $("#lw-add").addEventListener("click", () => {
    collect();
    const n = lineWizard.roles.length + 1;
    lineWizard.roles.push({ role: "custom_" + n, name: "新岗位" + n,
      responsibility: "", scope_out: "", inputs: "", outputs: "", tools: "",
      reports_to: "总控", deliverable: "", acceptance: "",
      boundary: { publish: true, payment: true, send_external: true, delete: true },
      avatar: { style: "auto" } });
    renderLineWizardPreview();
  });
  // 3D 工位预览：把预览岗位临时摆进办公室场景（明确标注预览未创建）
  office.previewing = true;
  if (office.scene && state.view === "office") {
    office.scene.setRoles(lineWizard.roles.map((r, i) => ({
      role_id: "preview-" + i, role: r.role, name: r.name, avatar: r.avatar,
      state: "idle", label: "预览：确认后创建工位",
    })), "岗位方案预览（未创建）");
  }
  $("#lw-confirm").addEventListener("click", async (ev) => {
    collect();
    const bad = lineWizard.roles.filter((r) =>
      !r.name || !String(r.deliverable || "").trim() ||
      !String(r.acceptance || "").trim());
    if (!lineWizard.roles.length) {
      $("#lw-confirm-result").innerHTML =
        '<div class="result-box result-bad">至少保留一个岗位。</div>';
      return;
    }
    if (bad.length) {
      $("#lw-confirm-result").innerHTML =
        '<div class="result-box result-bad">以下岗位缺少名称/交付物/验收标准，不能保存为正式岗位：' +
        esc(bad.map((r) => r.name || "（未命名）").join("、")) + "</div>";
      return;
    }
    setBusy(ev.target, true, "创建中…");
    try {
      let lineId = lineWizard.lineId;
      if (!supplement) {
        const budgetRaw = $("#lw-budget").value;
        const budget = validateBudgetInput(budgetRaw, "每日预算上限");
        const created = await api("POST", "/api/lines", {
          name: $("#lw-name").value.trim(), goal: $("#lw-goal").value.trim(),
          template: "blank", budget_daily_cny: budget,
          acceptance: $("#lw-acceptance").value.trim(),
        });
        lineId = created.id;
        await api("PUT", "/api/lines/" + encodeURIComponent(lineId) + "/roles",
          { roles: lineWizard.roles });
      } else {
        const existingRoles = asArray(await api("GET",
          "/api/lines/" + encodeURIComponent(lineId) + "/roles"), ["roles"]);
        const fresh = lineWizard.roles.filter((r) => !existingRoles.some(
          (e) => e.role === r.role || e.name === r.name));
        const skipped = lineWizard.roles.length - fresh.length;
        if (!fresh.length) {
          $("#lw-confirm-result").innerHTML =
            '<div class="result-box result-bad">生成的岗位与已有岗位全部冲突，未补充任何岗位（已有岗位、任务与记忆未受影响）。请改名后重试。</div>';
          return;
        }
        await api("PUT", "/api/lines/" + encodeURIComponent(lineId) + "/roles",
          { roles: existingRoles.concat(fresh) });
        if (skipped) toast("已补充 " + fresh.length + " 个岗位，跳过 " +
          skipped + " 个冲突岗位（未覆盖已有岗位）。");
      }
      office.previewing = false;
      closeModal();
      office.lineId = lineId;
      await loadLines();
      await loadOffice();
      showView("office");
      toast(supplement ? "岗位已补充，3D 办公室工位已更新。"
        : "业务线与岗位已创建，3D 办公室按实际岗位数显示。");
    } catch (err) {
      $("#lw-confirm-result").innerHTML =
        '<div class="result-box result-bad">创建失败：' +
        esc(fmtValue(err.message)) + "</div>";
    } finally { setBusy(ev.target, false); }
  });
}

/* ---------- 新建线向导 v1.1：七步引导 + 线宪章 + 建线质量评分 ----------
   方法论：按交付物定岗、制作者不验收自己、中间结果落盘可核对、
   结论先行（agent_working_system）；目标澄清（goals）。
   评分由后端规则评分返回，如实标注非 AI 判断。 */
const LW_STEPS = ["业务目标", "输入与渠道", "流程步骤", "边界护栏",
  "验收标准", "岗位预览", "试运行确认"];
const lw2 = { step: 0, data: null, roles: [], quality: null,
  validation: null, trial: null, methodLabel: "", note: "",
  files: [], scoreTimer: null, generated: false, restoredDraft: false };
const LW_DRAFT_KEY = "mla-line-wizard-draft";
function lwDraftSave() {
  try {
    if (!lw2.data) return;
    const hasContent = Object.values(lw2.data).some((v) =>
      Array.isArray(v) ? v.some((x) => String(x || "").trim())
        : typeof v === "string" ? v.trim() : false) || lw2.roles.length;
    if (!hasContent) { localStorage.removeItem(LW_DRAFT_KEY); return; }
    localStorage.setItem(LW_DRAFT_KEY, JSON.stringify({
      step: lw2.step, data: lw2.data, roles: lw2.roles,
      generated: lw2.generated, methodLabel: lw2.methodLabel,
      note: lw2.note, savedAt: new Date().toISOString(),
    }));
  } catch (e) { /* 存储不可用时草稿只在本会话 */ }
}
function lwDraftLoad() {
  try {
    const d = JSON.parse(localStorage.getItem(LW_DRAFT_KEY) || "null");
    return d && d.data ? d : null;
  } catch (e) { return null; }
}
function lwDraftClear() {
  try { localStorage.removeItem(LW_DRAFT_KEY); } catch (e) { /* 忽略 */ }
  lw2.restoredDraft = false;
}
function lwBlank() {
  return { name: "", goal: "", deliverable: "", audience: "", success: "",
    description: "", inputs: "", channel: "", process_steps: ["", "", ""],
    forbidden: "", budget_daily_cny: 20,
    approval_boundary: { publish: true, payment: true,
      send_external: true, delete: true, cross_line: true },
    acceptance_checks: ["", "", ""], template_key: "blank",
    quality_tier: "premium", model_line_id: "" };
}
async function openLineWizard(mode, lineId, templateKey) {
  if (mode === "supplement") { openLineWizardLegacy(mode, lineId); return; }
  lw2.step = 0; lw2.roles = []; lw2.quality = null; lw2.validation = null;
  lw2.trial = null; lw2.files = []; lw2.generated = false;
  lw2.restoredDraft = false;
  lw2.data = lwBlank();
  if (!templateKey) {
    const draft = lwDraftLoad();
    if (draft) {
      lw2.data = Object.assign(lwBlank(), draft.data);
      lw2.data.approval_boundary = Object.assign(
        lwBlank().approval_boundary, draft.data.approval_boundary || {});
      lw2.roles = Array.isArray(draft.roles) ? draft.roles : [];
      lw2.generated = !!draft.generated && lw2.roles.length > 0;
      lw2.methodLabel = draft.methodLabel || "";
      lw2.note = draft.note || "";
      lw2.step = Math.min(Math.max(0, draft.step || 0),
        LW_STEPS.length - 1);
      if (lw2.step >= 5 && !lw2.generated) lw2.step = 5;
      lw2.restoredDraft = true;
    }
  }
  if (templateKey && templateKey !== "blank") {
    try {
      const data = await api("GET", "/api/line-wizard/templates");
      const tpl = asArray(data, ["templates"]).find(
        (t) => t.key === templateKey);
      if (tpl && tpl.charter) {
        lw2.data = Object.assign(lwBlank(), tpl.charter);
        lw2.data.process_steps = (tpl.charter.process_steps || []).slice();
        lw2.data.acceptance_checks =
          (tpl.charter.acceptance_checks || []).slice();
        lw2.data.approval_boundary = Object.assign(
          lwBlank().approval_boundary, tpl.charter.approval_boundary || {});
        lw2.data.name = (tpl.charter.name || "") + "（我的）";
      }
    } catch (e) { /* 模板加载失败则空白向导，不假装已套用 */ }
  }
  showModal("新建业务线：七步建好，不跑偏",
    '<div id="lw2-root"></div>', { wide: true, hideClose: true });
  lwRender();
  lwScore();
}
function lwPayload() {
  const d = lw2.data;
  return { name: d.name, goal: d.goal, deliverable: d.deliverable,
    audience: d.audience, success: d.success, description: d.description,
    inputs: d.inputs, channel: d.channel,
    process_steps: d.process_steps.filter((x) => x.trim()),
    process: d.process_steps.filter((x) => x.trim()).join("\n"),
    forbidden: d.forbidden, budget_daily_cny: Number(d.budget_daily_cny),
    approval_boundary: d.approval_boundary,
    acceptance_checks: d.acceptance_checks.filter((x) => x.trim()),
    acceptance: d.acceptance_checks.filter((x) => x.trim()).join("；"),
    quality_tier: normalizeQualityTier(d.quality_tier),
    template_key: d.template_key, roles: lw2.roles.length ? lw2.roles : null };
}
async function lwScore() {
  try {
    const data = await api("POST", "/api/line-wizard/score", lwPayload());
    lw2.quality = data.quality;
    if (data.validation) lw2.validation = data.validation;
    if (data.trial_task) lw2.trial = data.trial_task;
    lwRenderScore();
  } catch (e) { /* 评分失败不阻塞填写 */ }
}
function lwScoreSoon() {
  clearTimeout(lw2.scoreTimer);
  lw2.scoreTimer = setTimeout(lwScore, 450);
}
function lwScoreHtml() {
  const q = lw2.quality;
  if (!q) return '<span class="muted small-note">完整度评分计算中…</span>';
  const dims = q.dimensions.map((d) => {
    const gain = Math.max(0, Math.round((d.max || 0) - (d.score || 0)));
    const fix = (d.suggestions || []).map(
      (x) => x.suggestion || x.issue || "").filter(Boolean).join("；") ||
      (d.findings || []).join("；");
    return '<span class="lw-dim" title="' +
      esc((d.findings || []).join("；") || "无问题") + '">' +
      esc(d.name) + ' <strong>' + d.score + "</strong>/" + d.max +
      (gain ? ' <span class="lw-dim-gain">补齐约涨 ' + gain + " 分</span>"
        : "") + "</span>" +
      (gain && fix ? '<span class="lw-dim-fix">' + esc(d.name) +
        "补什么：" + esc(fix) + "（约涨 " + gain + " 分）</span>" : "");
  }).join("");
  return '<div class="lw-score-head"><strong>建线质量 ' + q.total +
    ' 分 · ' + esc(q.grade) + '</strong><span class="muted small-note">' +
    esc(q.verdict) + "（" + esc(q.source) + "）</span></div>" +
    '<div class="lw-progress"><span style="width:' + q.total +
    '%"></span></div><div class="lw-dims">' + dims + "</div>";
}
function lwRenderScore() {
  const box = $("#lw2-score");
  if (box) box.innerHTML = lwScoreHtml();
}
function lwExample(good, bad) {
  return '<div class="lw-examples"><div class="lw-ex lw-ex-good">' +
    "<strong>" + icon("check") + " 好例子</strong><p>" + esc(good) + "</p></div>" +
    '<div class="lw-ex lw-ex-bad"><strong>' + icon("x") + ' 容易跑偏</strong><p>' +
    esc(bad) + "</p></div></div>";
}
function lwField(label, key, opts) {
  opts = opts || {};
  const v = esc(lw2.data[key] == null ? "" : lw2.data[key]);
  const input = opts.textarea
    ? '<textarea data-lw2="' + key + '" rows="' + (opts.rows || 3) +
      '" placeholder="' + esc(opts.ph || "") + '">' + v + "</textarea>"
    : '<input data-lw2="' + key + '" value="' + v + '" placeholder="' +
      esc(opts.ph || "") + '"' + (opts.type ? ' type="' + opts.type + '"' : "") +
      (opts.min != null ? ' min="' + opts.min + '" step="0.01"' : "") + ">";
  const voice = opts.voice
    ? ' <button type="button" class="btn btn-small" data-lw-voice="' + key +
      '"' + (speechRecognitionCtor() ? "" : " disabled") +
      ">" + icon("mic") + " 语音输入</button>" +
      (speechRecognitionCtor() ? "" :
        ' <span class="muted small-note">当前窗口不支持语音识别，请打字或用输入法语音</span>')
    : "";
  return "<label>" + esc(label) + voice + input + "</label>";
}
function lwStepBody() {
  const d = lw2.data;
  if (lw2.step === 0) return `
    <p class="muted">先定锚：最终交付什么、给谁、什么算成功。岗位按交付物定，
    这步写不清，后面全跑偏。</p>
    ${lwExample("交付校验过的发票台账 Excel 与异常清单给客户财务；异常全部列出、金额可追溯到原票算成功。",
      "把发票相关工作做好，提升一下质量。（没交付物、没对象、没法验收）")}
    <div class="grid-2">
      ${lwField("业务线名称 *", "name", { ph: "例如 发票台账线" })}
      ${lwField("交付给谁", "audience", { ph: "例如 客户财务 / 我自己 / 店铺运营" })}
    </div>
    ${lwField("最终交付物 *", "deliverable", { ph: "例如 发票台账 Excel + 异常清单" })}
    ${lwField("业务目标", "goal", { ph: "例如 把客户每月票据整理成校验过的台账" })}
    ${lwField("什么算成功", "success", { ph: "例如 异常全部列出、金额可追溯" })}
    ${lwField("业务描述（可语音）", "description", { textarea: true, voice: true,
      ph: "说清这条线怎么赚钱/怎么交付：谁把什么发来，我们做什么，最后交什么" })}`;
  if (lw2.step === 1) return `
    <p class="muted">输入材料与渠道决定口径：材料从哪来、在哪个平台交付，
    合规与格式都随之确定。</p>
    ${lwExample("输入：客户票据图片/PDF + 销项清单；渠道：微信接单，Excel 交付。",
      "输入：各种资料；渠道：到处发。（岗位开工反复追问、口径不定）")}
    ${lwField("输入材料", "inputs", { textarea: true, rows: 2,
      ph: "例如 客户票据图片/PDF、商品表、研究主题" })}
    ${lwField("平台 / 渠道", "channel", { ph: "例如 闲鱼 / 微信 / 自用不对外" })}
    <div class="dispatch-dropzone" id="lw2-dropzone">
      <strong>上传说明资料（可选）</strong>：把业务说明、样例文件拖到这里，或
      <button type="button" class="btn btn-small" id="lw2-pick">选择文件</button>
      <span class="muted small-note">建线成功后自动存入该线「资料文件夹」，
      岗位执行时可引用；单文件 ≤20MB。</span>
      <input type="file" id="lw2-files" multiple hidden>
    </div>
    <div id="lw2-file-list">${lw2.files.map((f, i) =>
      '<span class="dispatch-material">' + esc(f.name) + "（" +
      esc(fmtSize(f.size)) + '）<button type="button" class="btn btn-small" ' +
      'data-lw-file-del="' + i + '">删除</button></span>').join("")}</div>`;
  if (lw2.step === 2) return `
    <p class="muted">流程拆到每步能独立交一份阶段产物，一步一岗。
    可增删、上下移排序；也可以点语音把流程说出来再拆行。</p>
    ${lwExample("收集票据并登记 → 识别字段 → 校验金额税率 → 整理台账与异常清单",
      "处理发票。（一步包打天下，没法分工也没法验收中间结果）")}
    <div id="lw2-steps">${d.process_steps.map((s, i) => `
      <div class="lw-step-row"><span class="lw-step-no">${i + 1}</span>
        <input data-lw-step="${i}" value="${esc(s)}"
          placeholder="第 ${i + 1} 步：这步交什么阶段产物">
        <button type="button" class="btn btn-small" data-lw-step-up="${i}"
          ${i === 0 ? "disabled" : ""}>↑</button>
        <button type="button" class="btn btn-small" data-lw-step-down="${i}"
          ${i === d.process_steps.length - 1 ? "disabled" : ""}>↓</button>
        <button type="button" class="btn btn-small btn-danger-outline"
          data-lw-step-del="${i}">删除</button>
      </div>`).join("")}</div>
    <div class="form-actions">
      <button type="button" class="btn" id="lw2-step-add">＋ 加一步</button>
      <button type="button" class="btn" id="lw2-step-voice"
        ${speechRecognitionCtor() ? "" : "disabled"}>${icon("mic")} 语音说流程</button>
      <span class="muted small-note" id="lw2-voice-status"></span>
    </div>`;
  if (lw2.step === 3) return `
    <p class="muted">护栏先立好：不做清单、预算上限、对外动作审批。
    跑偏的代价大多出在这里。</p>
    ${lwExample("不改原始金额、不承诺包过；每日预算 20 元；发布/付款/外发/删除全走审批。",
      "什么都能做，预算不限，直接发布。（一次误发就够受）")}
    ${lwField("不做清单 / 不能碰的事项", "forbidden", { textarea: true, rows: 3,
      ph: "例如 不改原始数据；不夸大宣传；不直接发布上架" })}
    ${lwField("每日预算上限（元）", "budget_daily_cny",
      { type: "number", min: 0 })}
    <div class="grid-2">${[["publish", "发布需审批"], ["payment", "付款需审批"],
      ["send_external", "对外发送需审批"], ["delete", "删除需审批"],
      ["cross_line", "跨线交互需开关授权"]].map(([k, label]) =>
      '<label class="switch-row"><span>' + label + '</span>' +
      '<input type="checkbox" data-lw-boundary="' + k + '"' +
      (d.approval_boundary[k] ? " checked" : "") + "></label>").join("")}
    </div>`;
  if (lw2.step === 4) return `
    <p class="muted">验收拆成可逐条打勾的检查项，审查岗照此放行/打回。
    制作者不验收自己。</p>
    ${lwExample("金额逐笔勾稽一致；重复票号全部列出；每行可追溯原票；异常只标黄不改数。",
      "做得专业一点就行。（审查岗无从下手，等于没验收）")}
    ${qualityTierSelectorHtml(d.quality_tier)}
    <div id="lw2-checks">${d.acceptance_checks.map((s, i) => `
      <div class="lw-step-row"><span class="lw-step-no">${icon("check")}</span>
        <input data-lw-check="${i}" value="${esc(s)}"
          placeholder="检查项 ${i + 1}：可量化、可核对">
        <button type="button" class="btn btn-small btn-danger-outline"
          data-lw-check-del="${i}">删除</button>
      </div>`).join("")}</div>
    <div class="form-actions">
      <button type="button" class="btn" id="lw2-check-add">＋ 加一条检查项</button>
    </div>
    <div id="lw2-suggestions"></div>`;
  if (lw2.step === 5) return `
    <p class="muted">按交付物定岗自动生成：每岗六件事齐全（职责/不负责/输入/
    交付物/验收/汇报对象），含总控与独立审查。生成后可增删改名排序。</p>
    <label>生成方式
      <select id="lw2-model-line">
        <option value="">确定性拆分（不调用模型、不联网）</option>
        ${(state.lines || []).filter((l) => l.model_verified).map((l) =>
          '<option value="' + esc(l.id) + '">用已验证模型生成：线「' +
          esc(l.name) + "」（业务内容将发送给该线服务商，费用记该线账号）</option>"
        ).join("")}
      </select>
    </label>
    <div class="dispatch-note"><strong>白话优化</strong>：你前面填的可能是白话，
    点下面按钮，软件基于你的原意优化成专业、明确、可执行的宪章：
    补齐模糊处、量化验收、明确格式、补护栏，不改变业务方向、不编造渠道。
    优化前后对照展示，逐项可接受或保留原文，确认后才生效。</div>
    <div class="form-actions">
      <button type="button" class="btn" id="lw2-optimize">白话优化（对照确认）</button>
    </div>
    <div id="lw2-optimize-box"></div>
    <div class="form-actions">
      <button type="button" class="btn btn-primary" id="lw2-generate">
        ${lw2.generated ? "重新生成岗位" : "自动生成岗位"}</button>
    </div>
    <div id="lw2-preview">${lw2.generated ? "" :
      '<p class="muted">点「自动生成岗位」后这里显示流程关系图、岗位卡与质量评分。</p>'}</div>`;
  return `
    <p class="muted">最后确认：试运行任务单预览分工与交付物对不对。
    确认后创建线与岗位，宪章落库；启用开关由你决定。</p>
    <div id="lw2-trial"></div>
    <div id="lw2-capabilities"><p class="muted">正在根据你的业务描述自动匹配开源能力包…</p></div>
    <label class="switch-row"><span>创建试运行任务单（排队状态，确认后到任务列表运行；
      未就绪不假装执行）</span>
      <input type="checkbox" id="lw2-create-trial" checked></label>
    <label class="switch-row"><span>创建后立即启用该线（打开运行开关）</span>
      <input type="checkbox" id="lw2-enable"></label>
    <label class="switch-row"><span>我知道质量低（&lt;40 分），仍要创建</span>
      <input type="checkbox" id="lw2-confirm-low"></label>
    <div id="lw2-create-result" aria-live="polite"></div>`;
}
function lwRender() {
  const root = $("#lw2-root");
  if (!root) return;
  lwDraftSave(); /* 步骤位置随草稿一起保存 */
  const stepper = LW_STEPS.map((name, i) =>
    '<button type="button" class="lw-stepper-item' +
    (i === lw2.step ? " current" : i < lw2.step ? " done" : "") +
    '" data-lw-goto="' + i + '"><span class="lw-stepper-no">' +
    (i < lw2.step ? icon("check") : i + 1) + "</span>" + esc(name) + "</button>"
  ).join('<span class="lw-stepper-line"></span>');
  root.innerHTML =
    '<div class="lw-stepper">' + stepper + "</div>" +
    '<div id="lw2-score" class="lw-score">' + lwScoreHtml() + "</div>" +
    '<div class="lw-body">' + lwStepBody() + "</div>" +
    (lw2.restoredDraft
      ? '<p class="lw-draft-note"><span class="tag tag-info">已恢复上次未建完的草稿</span> ' +
        "填写会自动保存，关掉向导也不会丢；上传的说明资料需重新选择。" +
        '<button type="button" class="btn btn-small" id="lw2-draft-clear">' +
        "清空草稿重填</button></p>" : "") +
    '<div class="form-actions lw-footer">' +
    '<button type="button" class="btn" id="lw2-cancel">先不建了（草稿自动保存）</button>' +
    (lw2.step > 0
      ? '<button type="button" class="btn" id="lw2-prev">上一步</button>' : "") +
    (lw2.step < LW_STEPS.length - 1
      ? '<button type="button" class="btn btn-primary" id="lw2-next">下一步：' +
        esc(LW_STEPS[lw2.step + 1]) + "</button>"
      : '<button type="button" class="btn btn-primary" id="lw2-create">' +
        "确认创建业务线与全部岗位</button>") +
    "</div>";
  lwBind();
  if (lw2.step === 4) lwRenderSuggestions();
  if (lw2.step === 5 && lw2.generated) lwRenderPreview();
  if (lw2.step === 6) lwRenderTrial();
}
function lwCollect() {
  $$("[data-lw2]").forEach((el) => {
    const k = el.dataset.lw2;
    lw2.data[k] = k === "budget_daily_cny"
      ? Number(el.value) : el.value.trim();
  });
  $$("[data-lw-step]").forEach((el) => {
    lw2.data.process_steps[Number(el.dataset.lwStep)] = el.value;
  });
  $$("[data-lw-check]").forEach((el) => {
    lw2.data.acceptance_checks[Number(el.dataset.lwCheck)] = el.value;
  });
  $$("[data-lw-boundary]").forEach((el) => {
    lw2.data.approval_boundary[el.dataset.lwBoundary] = el.checked;
  });
  const tierEl = $('input[name="lw2-quality-tier"]:checked');
  if (tierEl) lw2.data.quality_tier = normalizeQualityTier(tierEl.value);
  lwDraftSave();
  if (lw2.data.deliverable && !lw2.data.goal) {
    lw2.data.goal = lw2.data.deliverable;
  }
}
function lwBind() {
  $$("[data-lw-goto]").forEach((b) => b.addEventListener("click", () => {
    lwCollect();
    const target = Number(b.dataset.lwGoto);
    if (target >= 5 && !lw2.generated && target > lw2.step) {
      toast("先完成前面步骤，到「岗位预览」生成岗位。");
      lw2.step = 5;
    } else lw2.step = target;
    lwRender(); lwScore();
  }));
  $$("[data-lw2],[data-lw-step],[data-lw-check]").forEach((el) =>
    el.addEventListener("input", () => { lwCollect(); lwScoreSoon(); }));
  $$("[data-lw-boundary]").forEach((el) =>
    el.addEventListener("change", () => { lwCollect(); lwScoreSoon(); }));
  $$('input[name="lw2-quality-tier"]').forEach((el) =>
    el.addEventListener("change", () => {
      lwCollect();
      $$(".quality-tier-card").forEach((card) => card.classList.toggle(
        "selected",
        !!(card.querySelector('input[name="lw2-quality-tier"]:checked'))));
      lwScoreSoon();
    }));
  const cancel = $("#lw2-cancel");
  if (cancel) cancel.addEventListener("click", () => {
    lwCollect(); lwDraftSave();
    office.previewing = false; closeModal(); loadOffice();
    toast("建线草稿已自动保存，下次打开向导会恢复。");
  });
  const draftClear = $("#lw2-draft-clear");
  if (draftClear) draftClear.addEventListener("click", () => {
    lwDraftClear();
    lw2.data = lwBlank(); lw2.roles = []; lw2.generated = false;
    lw2.step = 0; lw2.quality = null;
    lwRender(); lwScore();
    toast("草稿已清空，从头填写。");
  });
  const prev = $("#lw2-prev");
  if (prev) prev.addEventListener("click", () => {
    lwCollect(); lw2.step -= 1; lwRender(); lwScore();
  });
  const next = $("#lw2-next");
  if (next) next.addEventListener("click", () => {
    lwCollect();
    if (lw2.step === 0 && !lw2.data.name) {
      toast("请先填写业务线名称。"); return;
    }
    if (lw2.step === 0 && !lw2.data.deliverable && !lw2.data.goal) {
      toast("请先写清最终交付物，这是整条线的锚。"); return;
    }
    if (lw2.step === 5 && !lw2.generated) {
      toast("请先点「自动生成岗位」并预览确认。"); return;
    }
    if (lw2.step === 5 && lw2.validation && !lw2.validation.ok) {
      toast("岗位方案未通过防跑偏校验：" +
        lw2.validation.errors.join("；")); return;
    }
    lw2.step += 1; lwRender(); lwScore();
  });
  const create = $("#lw2-create");
  if (create) create.addEventListener("click", lwCreate);
  // 语音
  $$("[data-lw-voice]").forEach((b) => b.addEventListener("click", () =>
    lwVoice(b, (text) => {
      const el = document.querySelector(
        '[data-lw2="' + b.dataset.lwVoice + '"]');
      if (el) { el.value = (el.value ? el.value + " " : "") + text;
        lwCollect(); lwScoreSoon(); }
    })));
  const stepVoice = $("#lw2-step-voice");
  if (stepVoice) stepVoice.addEventListener("click", () =>
    lwVoice(stepVoice, (text) => {
      const parts = text.split(/[，。；、\n]+/).map((x) => x.trim())
        .filter((x) => x.length >= 2);
      if (parts.length) {
        lw2.data.process_steps = parts;
        lwRender(); lwScore();
      }
    }, $("#lw2-voice-status")));
  // 流程步骤增删排序
  const stepAdd = $("#lw2-step-add");
  if (stepAdd) stepAdd.addEventListener("click", () => {
    lwCollect(); lw2.data.process_steps.push(""); lwRender();
  });
  $$("[data-lw-step-del]").forEach((b) => b.addEventListener("click", () => {
    lwCollect();
    lw2.data.process_steps.splice(Number(b.dataset.lwStepDel), 1);
    if (!lw2.data.process_steps.length) lw2.data.process_steps = [""];
    lwRender(); lwScore();
  }));
  $$("[data-lw-step-up],[data-lw-step-down]").forEach((b) =>
    b.addEventListener("click", () => {
      lwCollect();
      const i = Number(b.dataset.lwStepUp != null
        ? b.dataset.lwStepUp : b.dataset.lwStepDown);
      const j = b.dataset.lwStepUp != null ? i - 1 : i + 1;
      [lw2.data.process_steps[i], lw2.data.process_steps[j]] =
        [lw2.data.process_steps[j], lw2.data.process_steps[i]];
      lwRender(); lwScore();
    }));
  const checkAdd = $("#lw2-check-add");
  if (checkAdd) checkAdd.addEventListener("click", () => {
    lwCollect(); lw2.data.acceptance_checks.push(""); lwRender();
  });
  $$("[data-lw-check-del]").forEach((b) => b.addEventListener("click", () => {
    lwCollect();
    lw2.data.acceptance_checks.splice(Number(b.dataset.lwCheckDel), 1);
    if (!lw2.data.acceptance_checks.length) lw2.data.acceptance_checks = [""];
    lwRender(); lwScore();
  }));
  // 上传说明资料
  const pick = $("#lw2-pick"), fileInput = $("#lw2-files"),
    drop = $("#lw2-dropzone");
  const addFiles = (list) => {
    for (const f of Array.from(list || [])) {
      if (f.size > 20 * 1024 * 1024) {
        toast("「" + f.name + "」超过 20MB，未加入。"); continue;
      }
      lw2.files.push(f);
    }
    lwRender();
  };
  if (pick && fileInput) {
    pick.addEventListener("click", () => fileInput.click());
    fileInput.addEventListener("change", () => addFiles(fileInput.files));
  }
  if (drop) {
    drop.addEventListener("dragover", (ev) => ev.preventDefault());
    drop.addEventListener("drop", (ev) => {
      ev.preventDefault(); addFiles(ev.dataTransfer.files);
    });
  }
  $$("[data-lw-file-del]").forEach((b) => b.addEventListener("click", () => {
    lw2.files.splice(Number(b.dataset.lwFileDel), 1); lwRender();
  }));
  const gen = $("#lw2-generate");
  if (gen) gen.addEventListener("click", lwGenerate);
  const opt = $("#lw2-optimize");
  if (opt) opt.addEventListener("click", lwOptimize);
}
function lwVoice(btn, onText, statusEl) {
  const Ctor = speechRecognitionCtor();
  if (!Ctor) { toast("当前窗口不支持语音识别，请打字或用输入法语音。"); return; }
  const rec = new Ctor();
  rec.lang = "zh-CN"; rec.continuous = false; rec.interimResults = true;
  btn.disabled = true;
  const old = btn.innerHTML;
  btn.innerHTML = icon("mic") + " 正在听…";
  if (statusEl) statusEl.textContent = "正在听，请说话…";
  let finalText = "";
  rec.onresult = (ev) => {
    finalText = Array.from(ev.results).map((r) => r[0].transcript).join("");
    if (statusEl) statusEl.textContent = "识别中：" + finalText;
  };
  rec.onerror = (ev) => {
    toast("语音识别失败（" + (ev.error || "未知") + "），请打字输入。");
  };
  rec.onend = () => {
    btn.disabled = false; btn.innerHTML = old;
    if (finalText.trim()) onText(finalText.trim());
    else if (statusEl) statusEl.textContent = "没听清，请再试或打字。";
  };
  try { rec.start(); } catch (e) {
    btn.disabled = false; btn.innerHTML = old;
    toast("语音识别启动失败，请打字输入。");
  }
}
function lwRenderSuggestions() {
  const box = $("#lw2-suggestions");
  if (!box || !lw2.quality) return;
  const sugs = lw2.quality.suggestions || [];
  box.innerHTML = sugs.length
    ? '<h3>改进建议（' + esc(lw2.quality.source) + "）</h3>" + sugs.map((s, i) =>
      '<div class="lw-suggestion"><p><strong>' + esc(s.issue) + "</strong>：" +
      esc(s.suggestion) + "</p>" + (s.apply
        ? '<button type="button" class="btn btn-small" data-lw-apply="' + i +
          '">一键套用</button>' : "") + "</div>").join("")
    : '<p class="muted">暂无改进建议，填写完整。</p>';
  $$("[data-lw-apply]", box).forEach((b) => b.addEventListener("click", () => {
    const s = sugs[Number(b.dataset.lwApply)];
    if (s && s.apply) {
      lw2.data[s.apply.field] = s.apply.value;
      lwRender(); lwScore();
      toast("已套用建议：" + s.issue);
    }
  }));
}
async function lwGenerate(ev) {
  lwCollect();
  setBusy(ev.target, true, "生成中…");
  try {
    const payload = lwPayload();
    const sel = ($("#lw2-model-line") || {}).value || "";
    payload.use_pool = sel === "__pool__";
    payload.model_line_id = sel && sel !== "__pool__" ? sel : null;
    delete payload.roles;
    const data = await api("POST", "/api/roles/generate", payload);
    lw2.roles = data.roles || [];
    lw2.methodLabel = data.method_label || "";
    lw2.note = data.note || "";
    lw2.quality = data.quality || lw2.quality;
    lw2.validation = data.validation || null;
    lw2.trial = data.trial_task || null;
    lw2.generated = true;
    lwDraftSave();
    lwRender();
  } catch (err) {
    toast("生成失败：" + fmtValue(err.message));
  } finally { setBusy(ev.target, false); }
}

function lwWhyHtml(r) {
  const w = r.why || {};
  if (!r.why_text && !w.problem) return '<div class="lw-why lw-why-stale"><strong>为什么这么设置</strong><p>手动新增岗位：请在职责里写清它解决什么问题、缺了会怎样，保存后理由以职责为准。</p></div>';
  return '<div class="lw-why"><strong>为什么这么设置</strong>' +
    '<p>' + esc(r.why_text || w.problem || "") + '</p>' +
    (w.goal_link ? '<p class="muted small-note">' + esc(w.goal_link) + ' · ' + esc(w.source_label || "") + '</p>' : '') +
    '<p class="lw-why-stale-note warn-text small-note" hidden>已手动修改岗位，理由可能不准确，请复核后更新职责/交付物。</p></div>';
}
function lwBuiltinHtml(r) {
  const b = r.builtin_skills || {};
  const cp = r.capability_pack || {};
  const packs = (b.capability_packs || []).concat((cp.open_source_packs || []).map((x) => x.name)).filter(Boolean);
  const rows = [
    ["能力包", packs], ["专业知识", b.professional_knowledge || cp.professional_knowledge],
    ["工具技能", b.tool_skills || cp.tool_skills || cp.tools],
    ["交付模板", b.deliverable_template || (cp.deliverable_template ? [cp.deliverable_template] : [])],
    ["质量清单", b.quality_checklist || cp.quality_checklist],
    ["防坑要点", b.pitfalls || cp.pitfalls],
  ].filter(([, v]) => Array.isArray(v) && v.length);
  if (!rows.length) return "";
  return '<div class="lw-builtin"><strong>内置技能（五部分）</strong>' + rows.map(([k, v]) =>
    '<p><span class="tag tag-info">' + esc(k) + '</span> ' + esc(v.join("；")) + '</p>').join("") + '</div>';
}
function lwRenderPreview() {
  const box = $("#lw2-preview");
  if (!box) return;
  const flow = lw2.roles.map((r, i) =>
    '<span class="tag tag-info">' + esc(r.name) + "</span>" +
    (i < lw2.roles.length - 1 ? ' <span class="muted">→</span> ' : "")
  ).join("");
  const v = lw2.validation;
  box.innerHTML =
    '<p><span class="tag tag-info">' + esc(lw2.methodLabel) + "</span> " +
    '<span class="muted">共 ' + lw2.roles.length +
    " 个岗位，可增删、改名、改职责、调整顺序。</span></p>" +
    (lw2.note ? '<p class="warn-text small-note">' + esc(lw2.note) + "</p>" : "") +
    "<p><strong>流程关系：</strong>" + flow + "</p>" +
    (v ? (v.ok
      ? '<div class="result-box result-ok">防跑偏校验通过：六件事齐全、' +
        "含总控与独立审查、无自验收、汇报不成环。" +
        (v.warnings.length ? "提醒：" + esc(v.warnings.join("；")) : "") + "</div>"
      : '<div class="result-box result-bad">防跑偏校验未通过，不能创建：' +
        esc(v.errors.join("；")) + "</div>") : "") +
    '<div id="lw2-role-list">' + lw2.roles.map((r, i) => `
      <div class="role-card" data-lw2-idx="${i}"
        style="border-top:4px solid ${esc(roleColor(r, i))}">
        <div class="role-head"><strong>${i + 1}. ${esc(r.name)}</strong>
          <span class="btn-row">
            <button type="button" class="btn btn-small" data-lw2-up="${i}"
              ${i === 0 ? "disabled" : ""}>上移</button>
            <button type="button" class="btn btn-small" data-lw2-down="${i}"
              ${i === lw2.roles.length - 1 ? "disabled" : ""}>下移</button>
            <button type="button" class="btn btn-small btn-danger-outline"
              data-lw2-del="${i}">删除</button>
          </span></div>
        ${lwWhyHtml(r)}
        ${lwBuiltinHtml(r)}
        <div class="grid-2">
          <label>岗位名称<input data-lw2-field="name" value="${esc(r.name)}"></label>
          <label>汇报对象<input data-lw2-field="reports_to"
            value="${esc(r.reports_to || "")}"></label>
        </div>
        <label>职责<textarea data-lw2-field="responsibility" rows="2">${esc(r.responsibility || "")}</textarea></label>
        <label>不负责什么<textarea data-lw2-field="scope_out" rows="1">${esc(r.scope_out || "")}</textarea></label>
        <div class="grid-2">
          <label>输入材料<input data-lw2-field="inputs" value="${esc(r.inputs || "")}"></label>
          <label>可用工具<input data-lw2-field="tools" value="${esc(r.tools || "")}"></label>
        </div>
        <div class="grid-2">
          <label>交付物 *<textarea data-lw2-field="deliverable" rows="2">${esc(r.deliverable || "")}</textarea></label>
          <label>验收标准 *<textarea data-lw2-field="acceptance" rows="2">${esc(r.acceptance || "")}</textarea></label>
        </div>
      </div>`).join("") + "</div>" +
    '<div class="form-actions"><button type="button" class="btn" ' +
    'id="lw2-add-role">再加一个岗位</button></div>';
  $$("#lw2-role-list [data-lw2-field]", box).forEach((el) =>
    el.addEventListener("input", () => {
      const card = el.closest(".role-card");
      const note = card && card.querySelector(".lw-why-stale-note");
      if (note) note.hidden = false;
      const i = Number(card && card.dataset.lw2Idx);
      if (lw2.roles[i]) lw2.roles[i].why_stale = true;
      if (lw2._collectRoles) lw2._collectRoles();
      lwDraftSave();
    }));
  const collectRoles = () => {
    $$("#lw2-role-list .role-card").forEach((card) => {
      const i = Number(card.dataset.lw2Idx);
      const get = (f) => {
        const el = card.querySelector('[data-lw2-field="' + f + '"]');
        return el ? el.value.trim() : "";
      };
      Object.assign(lw2.roles[i], { name: get("name"),
        reports_to: get("reports_to"),
        responsibility: get("responsibility"), scope_out: get("scope_out"),
        inputs: get("inputs"), tools: get("tools"),
        deliverable: get("deliverable"), acceptance: get("acceptance") });
    });
  };
  lw2._collectRoles = collectRoles;
  $$("[data-lw2-del]", box).forEach((b) => b.addEventListener("click", () => {
    collectRoles(); lw2.roles.splice(Number(b.dataset.lw2Del), 1);
    lwRender(); lwScore();
  }));
  $$("[data-lw2-up],[data-lw2-down]", box).forEach((b) =>
    b.addEventListener("click", () => {
      collectRoles();
      const i = Number(b.dataset.lw2Up != null
        ? b.dataset.lw2Up : b.dataset.lw2Down);
      const j = b.dataset.lw2Up != null ? i - 1 : i + 1;
      [lw2.roles[i], lw2.roles[j]] = [lw2.roles[j], lw2.roles[i]];
      lwRender(); lwScore();
    }));
  const add = $("#lw2-add-role");
  if (add) add.addEventListener("click", () => {
    collectRoles();
    const n = lw2.roles.length + 1;
    lw2.roles.push({ role: "custom_" + n, name: "新岗位" + n,
      responsibility: "", scope_out: "", inputs: "", outputs: "",
      tools: "", reports_to: "总控", deliverable: "", acceptance: "",
      boundary: { publish: true, payment: true, send_external: true,
        delete: true }, avatar: { style: "auto" },
      why: {}, why_text: "", builtin_skills: {} });
    lwRender(); lwScore();
  });
  office.previewing = true;
  if (office.scene && state.view === "office") {
    office.scene.setRoles(lw2.roles.map((r, i) => ({
      role_id: "preview-" + i, role: r.role, name: r.name, avatar: r.avatar,
      state: "idle", label: "预览：确认后创建工位",
    })), "岗位方案预览（未创建）");
  }
}
async function lwRenderCapabilities() {
  const box = $("#lw2-capabilities");
  if (!box) return;
  const d = lw2.data;
  const text = [d.name, d.goal, d.deliverable, d.description,
    (d.process_steps || []).join(" "), d.inputs].join(" ");
  try {
    const data = await api("POST", "/api/capabilities/recommend",
      { text, roles: lw2.roles });
    const recs = data.recommendations || [];
    box.innerHTML = '<div class="role-card"><h3>自动匹配的开源能力包</h3>' +
      '<p class="muted small-note">' + esc(data.method_label) +
      '。勾选的能力包将赋予对应岗位，注入执行上下文；工具型/重型安装状态如实标注，可到「能力包库」安装。</p>' +
      (recs.length ? recs.map((r) => {
        const realRole = lw2.roles.some((x) => x.name === r.role)
          ? r.role : "";
        return '<label class="switch-row"><span><strong>' + esc(r.name) +
        '</strong> → 赋予「' + esc(realRole || "自动匹配的岗位") +
        '」<br><span class="muted small-note">' +
        esc(r.reason) + ' · ' + esc(r.license) + ' · ' + esc(r.size) +
        ' · ' + esc(r.install_status.label) + '</span></span>' +
        '<input type="checkbox" class="lw-cap-check" value="' + esc(r.pack_id) +
        '" data-role="' + esc(realRole) + '" checked></label>';
      }).join("")
        : '<p class="muted">未匹配到能力包，可到「能力包库」手动挑选赋予岗位。</p>') +
      '<div id="lw2-mcp-recs"><p class="muted small-note">正在匹配 MCP 工具…</p></div>' +
      "</div>";
    api("POST", "/api/mcp/recommend", { text, roles: lw2.roles })
      .then((md) => {
        const mb = $("#lw2-mcp-recs");
        if (!mb) return;
        const mrecs = md.recommendations || [];
        mb.innerHTML = "<h3>自动推荐的 MCP 工具</h3>" +
          '<p class="muted small-note">建线确认后：低风险项自动安装连通测试并赋予岗位；中/高权限项停在「待确认」，你确认权限后才安装。自动安装当前' +
          (md.auto_install ? "已开启" : "已关闭") + "。</p>" +
          (mrecs.length ? mrecs.map((r) =>
            '<div class="switch-row"><span><strong>' + esc(r.name) +
            "</strong> → 赋予「" + esc(r.role) + "」<br>" +
            '<span class="muted small-note">' + esc(r.reason) + " · 风险" +
            esc(r.risk_label) + " · " + esc(r.license) + " · 权限：" +
            esc(r.permissions) + "</span></span>" +
            '<span class="tag ' + (r.auto ? "tag-ok" : "tag-warn") + '">' +
            (r.auto ? "自动安装" : "待你确认") + "</span></div>").join("")
            : '<p class="muted">未匹配到 MCP 工具，可到「MCP 市场」手动挑选。</p>');
      }).catch(() => {});
  } catch (e) {
    box.innerHTML = '<p class="warn-text">能力包匹配失败：' + esc(e.message) + "</p>";
  }
}
function lwRenderTrial() {
  const box = $("#lw2-trial");
  if (!box) return;
  lwRenderCapabilities();
  const t = lw2.trial;
  const q = lw2.quality;
  const tier = qualityTierInfo(normalizeQualityTier(lw2.data.quality_tier));
  box.innerHTML =
    '<div class="result-box result-info"><strong>产出质量档位：' +
    esc(tier.label) + "（" + tier.threshold + " 分门禁 · " +
    esc(tier.cost) + "）</strong>。每份产出按此档位评分，" +
    "未达阈值不能审查通过，须打回重做；可在「验收标准」步骤改档。</div>" +
    (q ? '<div class="result-box ' + (q.total >= 70 ? "result-ok" : "result-bad") +
      '"><strong>建线质量 ' + q.total + " 分 · " + esc(q.grade) + "</strong>：" +
      esc(q.verdict) + "（" + esc(q.source) + "）</div>" : "") +
    (t ? '<div class="role-card"><h3>试运行任务单预览</h3>' +
      "<p><strong>" + esc(t.title) + "</strong></p>" +
      "<p>" + esc(t.goal) + "</p>" +
      '<p class="muted">负责岗位：' + esc(t.assignee_name || t.assignee_role) +
      " · 流程：" + esc((t.flow || []).join(" → ")) + "</p>" +
      "<p>交付物：" + esc(t.deliverable || "") + "</p>" +
      "<p>验收：" + esc(t.acceptance || "") + "</p>" +
      '<p class="muted small-note">' + esc(t.note || "") + "</p></div>"
      : '<p class="muted">试运行预览生成中…</p>');
}
async function lwCreate(ev) {
  lwCollect();
  if (lw2._collectRoles) lw2._collectRoles();
  setBusy(ev.target, true, "创建中…");
  try {
    const payload = lwPayload();
    payload.create_trial_task = !!($("#lw2-create-trial") || {}).checked;
    payload.enable = !!($("#lw2-enable") || {}).checked;
    payload.confirm_low_quality = !!($("#lw2-confirm-low") || {}).checked;
    payload.capability_packs = $$(".lw-cap-check:checked").map((el) => ({
      pack_id: el.value, role: el.dataset.role }));
    const data = await api("POST", "/api/line-wizard/create", payload);
    const lineId = data.line.id;
    let uploaded = 0;
    for (const f of lw2.files) {
      try { await uploadMaterial(lineId, f); uploaded += 1; }
      catch (e) { toast("资料「" + f.name + "」上传失败：" + e.message); }
    }
    lwDraftClear();
    office.previewing = false;
    closeModal();
    office.lineId = lineId;
    await loadLines();
    await loadOffice();
    showView("office");
    toast("业务线已创建（质量 " + data.quality.total + " 分），技能/MCP 自动安装已触发，进度见能力包库" +
      (data.trial_task ? "，试运行任务已排队" : "") +
      (uploaded ? "，已上传 " + uploaded + " 份资料" : "") +
      (data.enabled ? "，该线已启用。" : "。确认无误后打开该线开关启用。"));
  } catch (err) {
    const box = $("#lw2-create-result");
    if (box) box.innerHTML = '<div class="result-box result-bad">创建失败：' +
      esc(fmtValue(err.message)) + "</div>";
  } finally { setBusy(ev.target, false); }
}


async function lwOptimize(ev) {
  lwCollect();
  setBusy(ev.target, true, "优化中…");
  try {
    const payload = lwPayload();
    const sel = ($("#lw2-model-line") || {}).value || "";
    payload.use_pool = sel === "__pool__";
    payload.model_line_id = sel && sel !== "__pool__" ? sel : null;
    const data = await api("POST", "/api/line-wizard/optimize", payload);
    lw2.optimizeResult = data;
    const box = $("#lw2-optimize-box");
    const changed = data.diff.filter((d) => d.changed);
    box.innerHTML =
      '<div class="result-box result-ok"><strong>' + esc(data.method_label) +
      "</strong>：质量 " + data.quality_before.total + " → " +
      data.quality_after.total + " 分。" +
      (data.note ? esc(data.note) : "") +
      "逐项勾选接受优化版，取消勾选保留原文。</div>" +
      (changed.length ? changed.map((d) =>
        '<div class="lw-diff"><label class="switch-row"><span><strong>' +
        esc(d.label) + "</strong>" +
        (d.reason ? ' <span class="muted small-note">' + esc(d.reason) +
          "</span>" : "") + "</span>" +
        '<input type="checkbox" data-lw-opt-accept="' + esc(d.field) +
        '" checked></label>' +
        '<div class="lw-diff-cols"><div class="lw-diff-before">' +
        "<span class=\"muted small-note\">原文</span><p>" +
        esc(d.original || "（空）") + "</p></div>" +
        '<div class="lw-diff-after"><span class="muted small-note">优化版</span><p>' +
        esc(d.optimized) + "</p></div></div></div>").join("")
        : '<p class="muted">填写已较完整，无需优化。</p>') +
      '<div class="form-actions">' +
      '<button type="button" class="btn btn-primary" id="lw2-opt-apply">' +
      "应用勾选的优化</button>" +
      '<button type="button" class="btn" id="lw2-opt-retry">重新优化</button>' +
      "</div>";
    $("#lw2-opt-apply").addEventListener("click", () => {
      const opt = data.optimized;
      $$("[data-lw-opt-accept]", box).forEach((el) => {
        if (!el.checked) return;
        const f = el.dataset.lwOptAccept;
        if (f === "process_steps" || f === "acceptance_checks") {
          lw2.data[f] = Array.isArray(opt[f]) ? opt[f].slice()
            : String(opt[f] || "").split("；").filter(Boolean);
        } else if (f === "budget_daily_cny") {
          lw2.data[f] = Number(opt[f]);
        } else {
          lw2.data[f] = opt[f];
        }
      });
      lw2.generated = false;
      toast("已应用优化，质量评分已更新。点「自动生成岗位」看岗位能力包。");
      lwRender(); lwScore();
    });
    $("#lw2-opt-retry").addEventListener("click", lwOptimize);
    box.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    toast("白话优化失败：" + fmtValue(err.message));
  } finally { setBusy(ev.target, false); }
}

/* ---------- 自学习区 ---------- */
async function loadLearning() {
  const box = $("#learning-box");
  if (!box || !state.currentLineId) return;
  try {
    const data = await api("GET", "/api/lines/" +
      encodeURIComponent(state.currentLineId) + "/learning");
    const m = data.metrics || {};
    const roleRows = (m.roles || []).map((r) =>
      "<tr><td>" + esc(r.role) + "</td><td>" + r.total + "</td><td>" +
      (r.pass_rate == null ? "—" : Math.round(r.pass_rate * 100) + "%") +
      "</td><td>" +
      (r.reject_rate == null ? "—" : Math.round(r.reject_rate * 100) + "%") +
      "</td><td>" + esc(r.sample_note) + "</td></tr>").join("");
    const pending = (data.adjustments || []).filter(
      (a) => a.status === "pending");
    const applied = (data.adjustments || []).filter(
      (a) => a.status !== "pending");
    box.innerHTML =
      '<div class="grid-2"><div>' +
      '<label class="switch-row"><span>自学习开关（记录样本并沉淀规则）</span>' +
      '<input type="checkbox" id="learning-enabled"' +
      (data.settings.enabled ? " checked" : "") + "></label>" +
      '<label class="switch-row"><span>小调整自动应用（补检查清单/防坑要点；' +
      '大调整永远待你确认）</span>' +
      '<input type="checkbox" id="learning-auto"' +
      (data.settings.auto_apply_small ? " checked" : "") + "></label>" +
      "</div><div>" +
      "<p>学习样本 <strong>" + (m.learning_samples || 0) + "</strong> 个 · " +
      "任务总数 <strong>" + (m.task_total || 0) + "</strong> · 平均成本 " +
      "<strong>" + (m.avg_cost_cny == null ? "未知" :
        "¥" + m.avg_cost_cny) + "</strong>（" + (m.cost_samples || 0) +
      " 笔已知成本）</p>" +
      '<p class="muted small-note">样本太少时只记录不下结论；' +
      "通过率/打回率按已审查任务计算。</p></div></div>" +
      "<h3>岗位效果度量</h3>" +
      (roleRows ? '<table class="table"><thead><tr><th>岗位</th><th>任务</th>' +
        "<th>通过率</th><th>打回率</th><th>样本说明</th></tr></thead><tbody>" +
        roleRows + "</tbody></table>"
        : '<p class="empty">还没有任务数据。</p>') +
      "<h3>待确认调整（大调整需你确认）</h3>" +
      (pending.length ? pending.map((a) =>
        '<div class="lw-suggestion"><p><strong>' + esc(a.title) +
        '</strong> <span class="tag ' +
        (a.size === "large" ? "tag-warn" : "tag-info") + '">' +
        (a.size === "large" ? "大调整" : "小调整") + "</span><br>" +
        esc(a.detail) + '</p><span class="btn-row">' +
        '<button class="btn btn-small btn-primary" data-adj-approve="' +
        esc(a.id) + '">确认应用</button>' +
        '<button class="btn btn-small" data-adj-reject="' + esc(a.id) +
        '">不用</button></span></div>').join("")
        : '<p class="muted">暂无待确认调整。</p>') +
      "<h3>规则库（注入后续任务上下文）</h3>" +
      ((data.rules || []).length ? data.rules.map((r) =>
        '<div class="lw-suggestion"><p>' + esc(r.rule) +
        ' <span class="muted small-note">' +
        (r.role ? "岗位：" + esc(r.role) + " · " : "全线 · ") +
        "v" + r.version + "</span></p>" +
        '<span class="btn-row"><label class="switch-row"><span>' +
        (r.enabled ? "启用中" : "已停用") + '</span>' +
        '<input type="checkbox" data-rule-toggle="' + esc(r.id) + '"' +
        (r.enabled ? " checked" : "") + "></label>" +
        '<button class="btn btn-small btn-danger-outline" data-rule-del="' +
        esc(r.id) + '">删除</button></span></div>').join("")
        : '<p class="muted">暂无沉淀规则。任务被打回并写明理由后会自动沉淀。</p>') +
      "<h3>已应用 / 已处理调整历史</h3>" +
      (applied.length ? applied.map((a) =>
        '<p class="muted small-note">' + esc(a.created_at) + " · " +
        esc(a.title) + " · " +
        (a.status === "applied" ? "已应用" : "已拒绝") + "</p>").join("")
        : '<p class="muted">暂无。</p>') +
      "<h3>学习样本（最近）</h3>" +
      ((data.samples || []).length ? data.samples.map((s) =>
        '<p class="muted small-note">' + esc(s.created_at) + " · " +
        esc(s.category) + " · " + esc(s.title) +
        (s.correction ? " · 纠正：" + esc(s.correction) : "") + "</p>").join("")
        : '<p class="muted">暂无样本。打回/取消/改派/失败/超预算会自动记录。</p>');
    const saveSettings = async () => {
      try {
        await api("PUT", "/api/lines/" +
          encodeURIComponent(state.currentLineId) + "/learning/settings", {
          enabled: $("#learning-enabled").checked,
          auto_apply_small: $("#learning-auto").checked,
        });
        toast("自学习设置已保存。");
      } catch (e) { handleError(e, "自学习设置保存失败"); }
    };
    $("#learning-enabled").addEventListener("change", saveSettings);
    $("#learning-auto").addEventListener("change", saveSettings);
    $$("[data-adj-approve],[data-adj-reject]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        const id = b.dataset.adjApprove || b.dataset.adjReject;
        try {
          await api("POST", "/api/lines/" +
            encodeURIComponent(state.currentLineId) +
            "/learning/adjustments/" + encodeURIComponent(id),
            { approve: !!b.dataset.adjApprove });
          toast(b.dataset.adjApprove ? "调整已应用。" : "已拒绝该调整。");
          loadLearning();
        } catch (e) { handleError(e, "调整处理失败"); }
      }));
    $$("[data-rule-toggle]", box).forEach((el) =>
      el.addEventListener("change", async () => {
        try {
          await api("POST", "/api/lines/" +
            encodeURIComponent(state.currentLineId) +
            "/learning/rules/" + encodeURIComponent(el.dataset.ruleToggle) +
            "/toggle", { enabled: el.checked });
          loadLearning();
        } catch (e) { handleError(e, "规则开关失败"); }
      }));
    $$("[data-rule-del]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          await api("POST", "/api/lines/" +
            encodeURIComponent(state.currentLineId) +
            "/learning/rules/x/delete", { rule_id: b.dataset.ruleDel });
          loadLearning();
        } catch (e) { handleError(e, "规则删除失败"); }
      }));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">自学习加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}


/* ---------- 替用户想到的优化：首次清单/通知/搜索/成本预估/快捷键 ---------- */
function renderFirstUseChecklist(data, lines) {
  const box = $("#first-use-checklist");
  if (!box) return;
  const taskTotal = lines.reduce(
    (s, l) => s + (Number(l.task_total) || 0), 0);
  const reviewed = lines.reduce((s, l) => s +
    (Number(l.task_counts && l.task_counts.done) || 0) +
    (Number(l.task_counts && l.task_counts.review) || 0), 0);
  const steps = [
    ["填模型 Key 并检测通过", !!state.ready, "setup",
      "设置向导第 2 步，Key 只填软件里"],
    ["建好第一条线（七步向导/示例开关）", lines.length > 0, "lines",
      "线建得好才不跑偏"],
    ["派第一个活", taskTotal > 0, "office",
      "右上角＋派活，可语音可上传资料"],
    ["验收第一个交付物", reviewed > 0, "dashboard",
      "审查岗独立核对，你最终确认"],
  ];
  const doneCount = steps.filter((s) => s[1]).length;
  box.innerHTML = '<div class="lw-progress"><span style="width:' +
    (doneCount * 25) + '%"></span></div>' +
    '<div class="first-use-steps">' + steps.map(([label, done, view, note], i) =>
      '<button type="button" class="first-use-step' + (done ? " done" : "") +
      '" data-goto="' + view + '"><span class="lw-stepper-no">' +
      (done ? icon("check") : i + 1) + "</span><span><strong>" + esc(label) +
      '</strong><br><span class="muted small-note">' + esc(note) +
      "</span></span></button>").join("") + "</div>" +
    (doneCount === 4
      ? '<p class="muted small-note">四步全部完成，软件已跑通闭环。</p>' : "");
}
async function openNotifications() {
  try {
    const data = await api("GET", "/api/notifications");
    const items = data.items || [];
    const badge = $("#notif-count");
    if (badge) {
      badge.hidden = !data.count;
      badge.textContent = data.count || "";
    }
    showModal("通知中心", items.length ? items.map((n) =>
      '<div class="lw-suggestion"><p><span class="tag tag-' +
      (n.level === "bad" ? "bad" : n.level === "warn" ? "warn" :
        n.level === "ok" ? "ok" : "info") + '">' + esc(n.kind) +
      "</span> <strong>" + esc(n.title) + "</strong>" +
      (n.detail ? '<br><span class="muted small-note">' + esc(n.detail) +
        "</span>" : "") + "</p>" +
      (n.line_id ? '<button class="btn btn-small" data-notif-line="' +
        esc(n.line_id) + '">去处理</button>'
        : '<button class="btn btn-small" data-goto="' + esc(n.view || "dashboard") +
          '">去处理</button>') + "</div>").join("")
      : '<p class="empty">暂无通知：没有待审批、待审查或异常。</p>');
    $$("[data-notif-line]").forEach((b) => b.addEventListener("click", () => {
      closeModal(); openLine(b.dataset.notifLine);
    }));
  } catch (e) { handleError(e, "通知加载失败"); }
}
function openGlobalSearch() {
  showModal("全局搜索", `
    <label>搜索线 / 岗位 / 任务 / 资料
      <input id="global-search-input" placeholder="输入关键词，如 发票、审查、台账">
    </label>
    <div id="global-search-results"><p class="muted">输入后自动搜索。</p></div>`);
  const input = $("#global-search-input");
  input.focus();
  let timer = null;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(async () => {
      const q = input.value.trim();
      const box = $("#global-search-results");
      if (!q) { box.innerHTML = '<p class="muted">输入后自动搜索。</p>'; return; }
      try {
        const data = await api("GET", "/api/search?q=" +
          encodeURIComponent(q));
        box.innerHTML = data.items.length ? data.items.map((it) =>
          '<div class="lw-suggestion"><p><span class="tag tag-info">' +
          esc(it.kind) + "</span> <strong>" + esc(it.title) + "</strong>" +
          (it.detail ? '<br><span class="muted small-note">' +
            esc(it.detail) + "</span>" : "") + "</p>" +
          '<button class="btn btn-small" data-search-line="' +
          esc(it.line_id) + '">打开</button></div>').join("")
          : '<p class="empty">没搜到，换个关键词试试。</p>';
        $$("[data-search-line]", box).forEach((b) =>
          b.addEventListener("click", () => {
            closeModal(); openLine(b.dataset.searchLine);
          }));
      } catch (e) { handleError(e, "搜索失败"); }
    }, 300);
  });
}
function bindExtras() {
  const search = $("#btn-search");
  if (search) search.addEventListener("click", openGlobalSearch);
  const notif = $("#btn-notifications");
  if (notif) notif.addEventListener("click", openNotifications);
  document.addEventListener("keydown", (ev) => {
    const tag = (document.activeElement || {}).tagName;
    const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(tag);
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") {
      ev.preventDefault(); openGlobalSearch(); return;
    }
    if (typing || ev.ctrlKey || ev.metaKey || ev.altKey) return;
    if (ev.key === "d" || ev.key === "D") {
      openDispatch(state.currentLineId || office.lineId, "");
    } else if (ev.key === "n" || ev.key === "N") {
      openLineWizard("create");
    } else if (ev.key === "1") showView("office");
    else if (ev.key === "2") showView("dashboard");
    else if (ev.key === "3") showView("lines");
    else if (ev.key === "4") showView("approvals");
  });
}


function bindEvents() {
  bindExtras();
  $$("#main-nav .nav-item").forEach((el) =>
    el.addEventListener("click", () => showView(el.dataset.view)));
  document.addEventListener("click", (ev) => {
    const goto = ev.target.closest("[data-goto]");
    if (goto) showView(goto.dataset.goto);
    const scrollBtn = ev.target.closest("[data-scroll-to]");
    if (scrollBtn) {
      const target = document.getElementById(scrollBtn.dataset.scrollTo);
      if (target) {
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        target.classList.add("setup-highlight");
        setTimeout(() => target.classList.remove("setup-highlight"), 1800);
      }
    }
    const copyBtn = ev.target.closest("[data-copy-path]");
    if (copyBtn) {
      const path = copyBtn.dataset.copyPath;
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(path)
          .then(() => toast("路径已复制：" + path))
          .catch(() => toast("复制失败，路径：" + path));
      } else {
        toast("路径：" + path);
      }
    }
  });
  $("#modal-close").addEventListener("click", closeModal);
  document.addEventListener("keydown", (ev) => {
    if ($("#modal-backdrop").hidden) return;
    if (ev.key === "Escape") { closeModal(); loadOffice(); return; }
    if (ev.key !== "Tab") return;
    const focusables = $$("#modal button, #modal input, #modal select, #modal textarea, #modal [tabindex]")
      .filter((el) => !el.disabled && el.offsetParent !== null);
    if (!focusables.length) return;
    const first = focusables[0], last = focusables[focusables.length - 1];
    if (ev.shiftKey && document.activeElement === first) {
      ev.preventDefault(); last.focus();
    } else if (!ev.shiftKey && document.activeElement === last) {
      ev.preventDefault(); first.focus();
    }
  });
  $("#modal-backdrop").addEventListener("click", (ev) => {
    if (ev.target.id === "modal-backdrop") closeModal();
  });
  $("#btn-refresh-all").addEventListener("click", async () => {
    await loadSetup(); await loadLines(); loadApprovals();
    if (state.view === "dashboard") loadDashboard();
    toast("状态已刷新。");
  });
  const t3 = $("#toggle-3d"), tm = $("#toggle-motion");
  if (t3) t3.addEventListener("change", () => {
    const prefs = displayPrefs(); prefs.threeD = t3.checked;
    saveDisplayPrefs(prefs); applyDisplayPrefs();
    if (t3.checked) { ensureOfficeScene(); loadOffice(); }
  });
  if (tm) tm.addEventListener("change", () => {
    const prefs = displayPrefs(); prefs.motion = tm.checked;
    saveDisplayPrefs(prefs); applyDisplayPrefs();
  });
  const officeRefresh = $("#btn-office-refresh");
  if (officeRefresh) officeRefresh.addEventListener("click", () => loadOffice());
  const newLineTop = $("#btn-new-line-top");
  if (newLineTop) newLineTop.addEventListener("click", () => openLineWizard("create"));
  const newLineWizard = $("#btn-new-line-wizard");
  if (newLineWizard) newLineWizard.addEventListener("click", () => openLineWizard("create"));
  const autoRoles = $("#btn-auto-roles");
  if (autoRoles) autoRoles.addEventListener("click", () => {
    if (!state.currentLineId) { toast("请先进入一条业务线。"); return; }
    openLineWizard("supplement", state.currentLineId);
  });
  const officeDispatch = $("#btn-office-dispatch");
  if (officeDispatch) officeDispatch.addEventListener("click", () => {
    const line = officeLine();
    const selected = line && (line.roles || []).find(
      (r) => String(r.role_id) === String(office.roleId));
    openDispatch(office.lineId, selected ? (selected.role || selected.name) : "");
  });
  const dispatchTop = $("#btn-dispatch-top");
  if (dispatchTop) dispatchTop.addEventListener("click", () =>
    openDispatch(state.currentLineId, ""));
  const officeOpen = $("#btn-office-open-line");
  if (officeOpen) officeOpen.addEventListener("click", () => {
    if (office.lineId) openLine(office.lineId);
  });
  $("#btn-recheck-setup").addEventListener("click", async (ev) => {
    setBusy(ev.target, true, "检测中…");
    await loadSetup();
    setBusy(ev.target, false);
    toast(state.ready ? "全部检测通过，智能体执行已解锁。"
      : "仍有未通过项，智能体执行锁定；查看与准备工作可用。");
  });
  const keyRecheck = $("#btn-key-recheck");
  if (keyRecheck) keyRecheck.addEventListener("click", (ev) =>
    recheckExpiredKeys(ev.target));
  $("#model-preset").addEventListener("change", (ev) => {
    const f = $("#form-check-model");
    applyPreset(ev.target.value, f.base_url, f.model, $("#model-preset-note"));
    const fold = $("#setup-base-url-fold");
    if (fold) fold.open = ev.target.value === "custom";
    if (f.allow_local && ev.target.value !== "custom") f.allow_local.checked = false;
  });
  // 首次向导默认 AMD 预设：地址/模型/说明一次填好，只需粘贴 Key
  const presetSel = $("#model-preset");
  applyPreset(presetSel ? presetSel.value : "custom",
    $("#form-check-model").base_url, $("#form-check-model").model,
    $("#model-preset-note"));
  $("#form-check-model").addEventListener("submit", wizardCheckAndSave);
  $("#setup-new-line-template").addEventListener("change", updateTemplatePreviews);
  $("#btn-sample-selfcheck").addEventListener("click", (ev) =>
    runSample($("#sample-selfcheck-result"), ev.target));
  $("#btn-run-sample").addEventListener("click", (ev) =>
    runSample($("#sample-result"), ev.target));

  $("#btn-refresh-lines").addEventListener("click", loadLines);
  $('#form-create-line select[name="template"]').addEventListener("change", updateTemplatePreviews);
  $("#form-create-line").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    let budget;
    try { budget = validateBudgetInput(f.budget_daily_cny.value); }
    catch (e) { toast(e.message); return; }
    if (!f.goal.value.trim() &&
        !confirm("目标为空，新线容易变成空壳。仍要新建？")) return;
    try {
      const created = await api("POST", "/api/lines", {
        name: f.elements.name.value.trim(), goal: f.goal.value,
        template: f.template.value, budget_daily_cny: budget,
      });
      toast("线已新建：" + f.elements.name.value.trim() + "（预算 " + fmtMoney(budget) + "/日）");
      const keepTemplate = f.template.value;
      f.reset();
      f.template.value = keepTemplate;
      f.budget_daily_cny.value = DEFAULT_BUDGET_CNY;
      updateTemplatePreviews();
      await loadLines();
      const id = created && (created.id || (created.line && created.line.id));
      if (id) openLine(id);
    } catch (err) { handleError(err, "新建线失败"); }
  });
  $("#import-file").addEventListener("change", (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    file.text().then((text) => { $("#import-text").value = text; })
      .catch(() => toast("文件读取失败，请改用粘贴 JSON。"));
  });
  $("#btn-import-line").addEventListener("click", () => {
    let config;
    try { config = JSON.parse($("#import-text").value); }
    catch (e) { toast("导入内容不是合法 JSON，请检查后重试。"); return; }
    let preview;
    try { preview = previewImportLine(config); }
    catch (e) { toast(e.message); return; }
    const { cfg, roles } = preview;
    showModal("导入预览（确认后才建线）",
      "<dl class=\"kv\">" +
      "<dt>线名称</dt><dd>" + esc(cfg.name) + "</dd>" +
      "<dt>模板</dt><dd>" + esc(TEMPLATE_NAMES[cfg.template] || cfg.template || "空白线") + "</dd>" +
      "<dt>目标</dt><dd>" + esc(fmtValue(cfg.goal)) + "</dd>" +
      "<dt>每日预算</dt><dd>" + esc(cfg.budget_daily_cny != null
        ? fmtMoney(cfg.budget_daily_cny) : "默认 " + fmtMoney(DEFAULT_BUDGET_CNY)) + "</dd>" +
      "<dt>岗位卡</dt><dd>" + (roles ? roles.length + " 个" : "未包含（将用模板默认岗位）") + "</dd>" +
      "</dl><p class=\"warn-text\">导出不含 Key 明文，导入后需重新填写 Key 并检测。</p>" +
      '<div class="form-actions"><button class="btn btn-primary" id="modal-confirm-import">确认导入为新线</button></div>');
    $("#modal-confirm-import").addEventListener("click", async (ev) => {
      setBusy(ev.target, true, "导入中…");
      try {
        await api("POST", "/api/lines/import", { config });
        closeModal();
        toast("已导入为新线。注意：请到线设置重新填写 Key 并检测。");
        $("#import-text").value = "";
        loadLines();
      } catch (err) { closeModal(); handleError(err, "导入失败"); }
      finally { setBusy(ev.target, false); }
    });
  });
  $("#btn-backup-export").addEventListener("click", (ev) => backupExport(ev.target));
  $("#backup-import-file").addEventListener("change", (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    file.text().then((text) => { $("#backup-import-text").value = text; })
      .catch(() => toast("文件读取失败，请改用粘贴 JSON。"));
  });
  $("#btn-backup-import").addEventListener("click", (ev) => backupImport(ev.target));

  $$(".tab").forEach((el) => el.addEventListener("click", () => switchTab(el.dataset.tab)));
  $("#form-line-settings").addEventListener("submit", saveLineSettings);
  $("#line-model-preset").addEventListener("change", (ev) => {
    const f = $("#form-line-settings");
    applyPreset(ev.target.value, f.base_url, f.model, null);
    const fold = $("#line-base-url-fold");
    if (fold) fold.open = ev.target.value === "custom";
    if (f.allow_local && ev.target.value !== "custom") f.allow_local.checked = false;
    toast("已填入预设地址/模型名；保存时需重新输入 Key 并检测。");
  });
  $("#btn-line-check-model").addEventListener("click", (ev) => lineCheckAndSaveModel(ev.target));
  $("#btn-line-start").addEventListener("click", (ev) => lineAction("start", state.currentLineId, ev.target));
  $("#btn-line-stop").addEventListener("click", (ev) => lineAction("stop", state.currentLineId, ev.target));
  $("#btn-line-clone").addEventListener("click", (ev) => lineAction("clone", state.currentLineId, ev.target));
  $("#btn-line-export").addEventListener("click", (ev) => lineAction("export", state.currentLineId, ev.target));
  $("#btn-line-delete").addEventListener("click", (ev) => lineAction("delete", state.currentLineId, ev.target));
  $("#btn-add-role").addEventListener("click", () => openRoleWizard());
  $("#btn-save-roles").addEventListener("click", saveRoles);
  $("#btn-refresh-tasks").addEventListener("click", loadTasks);
  $("#btn-refresh-costs").addEventListener("click", loadCosts);
  const lr = $("#btn-refresh-learning");
  if (lr) lr.addEventListener("click", loadLearning);
  const lrep = $("#btn-learning-report");
  if (lrep) lrep.addEventListener("click", async (ev) => {
    if (!state.currentLineId) { toast("请先进入一条业务线。"); return; }
    setBusy(ev.target, true, "复盘中…");
    try {
      const data = await api("POST", "/api/lines/" +
        encodeURIComponent(state.currentLineId) + "/learning/report", {});
      toast("复盘完成：样本 " + data.samples + " 个，新调整 " +
        (data.new_adjustments || []).length + " 项。" + data.note);
      loadLearning();
    } catch (e) { handleError(e, "复盘失败"); }
    finally { setBusy(ev.target, false); }
  });
  $("#btn-refresh-logs").addEventListener("click", loadLogs);
  $("#btn-refresh-shared").addEventListener("click", loadSharedInbox);
  $("#task-records-file").addEventListener("change", (ev) => {
    const file = ev.target.files[0];
    if (!file) return;
    file.text().then((text) => {
      $("#task-records").value = text;
      try { $("#task-records-preview").textContent = recordsPreviewHtml(parseRecords(text)); }
      catch (e) { $("#task-records-preview").textContent = e.message; }
    }).catch(() => toast("文件读取失败，请改用粘贴。"));
  });
  $("#task-records").addEventListener("input", (ev) => {
    const text = ev.target.value.trim();
    if (!text) { $("#task-records-preview").textContent = ""; return; }
    try { $("#task-records-preview").textContent = recordsPreviewHtml(parseRecords(text)); }
    catch (e) { $("#task-records-preview").textContent = e.message; }
  });
  $("#form-create-task").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    let records = null;
    const recordsText = $("#task-records").value.trim();
    if (recordsText) {
      try { records = parseRecords(recordsText); }
      catch (e) { toast(e.message); return; }
    }
    if (isInvoiceLine(state.currentLine) && !records &&
        !confirm("这是发票线：真实发票任务必须提供真实票据记录，无票据记录时运行会被拒绝（绝不会用样品代替）。" +
          "仍要只建任务单、稍后在任务详情导入票据记录？")) return;
    if (!f.assignee_role.value) {
      toast("这条线还没有岗位，不能派活。请先到「岗位卡」制定岗位。");
      return;
    }
    const payload = {
      title: f.elements.title.value.trim(), goal: f.goal.value,
      assignee_role: f.assignee_role.value,
      input: records ? { text: f.input.value, records } : f.input.value,
      acceptance: f.acceptance.value,
      priority: f.priority ? f.priority.value : "normal",
      deliverable: f.deliverable ? f.deliverable.value : "",
    };
    if (records) payload.records = records;
    try {
      const created = await api("POST", "/api/lines/" + encodeURIComponent(state.currentLineId) + "/tasks", payload);
      toast(records ? "已派活，含真实票据记录 " + records.length + " 条。"
        : (created && created.dispatch && created.dispatch.queue_note) || "已派活，进入岗位队列（排队中）。");
      f.reset();
      $("#task-records").value = "";
      $("#task-records-preview").textContent = "";
      fillAssigneeSelect();
      loadTasks(); loadOffice();
    } catch (err) { handleError(err, "派活失败"); }
  });

  $("#form-transfer").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    if (f.from_line.value === f.to_line.value) { toast("来源线与目标线不能相同。"); return; }
    try {
      const transferResult = await api("POST", "/api/interactions/transfer", {
        from_line: f.from_line.value, to_line: f.to_line.value,
        task_title: f.task_title.value.trim(),
        payload: { content: f.payload.value, goal: f.goal.value, acceptance: f.acceptance.value },
        goal: f.goal.value, acceptance: f.acceptance.value,
      });
      resultBox($("#interactions-result"), true,
        transferResult && transferResult.status === "approved"
          ? "跨线开关已打开，转交已直接生效：任务已建到目标线。"
          : "转交申请已提交并生成审批单（该方向开关未打开）。批准后才会在目标线建任务，请到「审批中心」处理，或打开上方跨线开关后重试。");
      f.task_title.value = ""; f.payload.value = ""; f.goal.value = ""; f.acceptance.value = "";
      loadApprovals();
    } catch (err) { handleError(err, "任务转交提交失败"); }
  });
  $("#share-from-line").addEventListener("change", loadShareArtifacts);
  $("#btn-refresh-share-artifacts").addEventListener("click", loadShareArtifacts);
  $("#form-share").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    if (f.from_line.value === f.to_line.value) { toast("来源线与目标线不能相同。"); return; }
    const picked = $('#share-artifact-list input[name="share-artifact"]:checked');
    if (!picked) {
      toast("请先从来源线产物列表中挑选要共享的素材。");
      return;
    }
    try {
      const shareResult = await api("POST", "/api/interactions/share", {
        from_line: f.from_line.value, to_line: f.to_line.value, path: picked.value,
      });
      resultBox($("#interactions-result"), true,
        shareResult && shareResult.status === "approved"
          ? "跨线开关已打开，共享已直接生效：素材已进入目标线共享收件箱。"
          : "素材共享申请已提交并生成审批单（" + esc(picked.value) +
            "，该方向开关未打开）。批准后素材进入目标线共享收件箱，请到「审批中心」处理，或打开上方跨线开关后重试。");
      loadApprovals();
    } catch (err) { handleError(err, "素材共享申请失败"); }
  });

  $("#form-create-approval").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    const type = f.type.value;
    const amountRaw = f.amount_cny.value;
    if (type === "payment" && (amountRaw === "" || Number(amountRaw) <= 0)) {
      toast("付款审批必须填写大于 0 的金额。");
      return;
    }
    const combinedSummary = f.title.value.trim() + "：" + f.content.value.trim();
    const payload = {
      line_id: f.line_id.value || null,
      title: f.title.value.trim(),
      summary: combinedSummary,
      content: f.content.value.trim(),
      recipient: f.recipient.value.trim(),
    };
    if (amountRaw !== "") payload.amount_cny = Number(amountRaw);
    try {
      await api("POST", "/api/approvals", {
        type, title: payload.title, summary: payload.summary,
        line_id: payload.line_id, payload,
      });
      resultBox($("#create-approval-result"), true,
        "审批申请已提交。批准后状态为「已批准，待人工执行」，系统不会自动" +
        esc(APPROVAL_TYPES[type]) + "，需人工执行。");
      f.reset();
      fillLineSelects();
      loadApprovals();
    } catch (err) {
      resultBox($("#create-approval-result"), false, "提交审批失败：" + esc(fmtValue(err.message)));
    }
  });
  $("#btn-refresh-approvals").addEventListener("click", loadApprovals);
}

document.addEventListener("DOMContentLoaded", async () => {
  initVersion(); /* 版本号填充侧栏/关于/窗口标题（不阻塞启动） */
  await initThemeFromServer(); /* 先读设置应用主题再渲染，避免闪烁 */
  bindEvents();
  applyDisplayPrefs();
  showView("setup"); /* 向导为首屏引导；未就绪也可切到其他页查看/准备 */
  updateTemplatePreviews();
  await loadSetup();
  loadTemplates();
  loadApprovals();
  loadOffice();
  startOfficePolling();
  // 3D 模块是 ES module，可能晚于本脚本就绪：轮询等它出现后初始化
  let tries = 0;
  const waitScene = setInterval(() => {
    tries++;
    if (window.MLAOffice) { ensureOfficeScene(); clearInterval(waitScene); }
    else if (tries > 40) clearInterval(waitScene);
  }, 250);
  if (state.ready) showView("office");
  // 深链接：?view=office&line=<id> 直达指定视图/业务线
  const params = new URLSearchParams(location.search);
  if (params.get("line")) office.lineId = params.get("line");
  const wantView = params.get("view");
  if (wantView && VIEW_TITLES[wantView]) {
    showView(wantView);
    if (wantView === "office") loadOffice();
  }
});

/* ===== 模型池：免费清单 + 条目 + 路由测试 ===== */
let poolData = null;
async function loadModelPool() {
  const box = document.getElementById("model-pool-catalog");
  if (!box) return;
  try {
    poolData = await api("GET", "/api/model-pool");
  } catch (e) {
    box.innerHTML = `<p class="empty">模型池读取失败：${esc(e.message || e)}</p>`;
    return;
  }
  renderModelPool();
  // 已填 Key 但还没拉过模型列表的条目（如旧版已填 AMD）自动补拉一次
  for (const e of (poolData.entries || [])) {
    if (e.has_api_key && !e.models_fetched_at && !e.models_error
        && !poolAutoRefreshTried.has(e.id)) {
      poolAutoRefreshTried.add(e.id);
      await refreshPoolModels(e.id, null);
    }
  }
}
function renderModelPool() {
  const d = poolData; if (!d) return;
  const hint = d.main_hint || {};
  document.getElementById("model-pool-main-hint").innerHTML =
    `<div class="pool-hint"><strong>${esc(hint.name || "")}</strong>
     <span>${esc(hint.note || "")}</span>
     <a class="btn" href="${esc(hint.register_url || "#")}" target="_blank" rel="noopener">打开注册/登录</a>
     <button type="button" class="btn" data-pool-prefill-main="1">填入主力表单</button></div>`;
  document.getElementById("model-pool-catalog").innerHTML =
    (d.catalog || []).map((c, i) => `
    <details class="pool-card pool-card-fold">
      <summary class="pool-card-head">
        <strong>${i + 1}. ${esc(c.name)}</strong>
        <span class="pool-badges">
        <span class="tag ${c.status === "已填 Key" ? "tag-ok" : "tag-gray"}">${esc(c.status)}</span>
        <span class="tag tag-info">${esc(c.region)}</span>
        ${c.verified ? "" : '<span class="tag tag-warn">额度未逐项核实</span>'}
        </span>
        <span class="pool-quota-brief">${esc(c.quota)}</span>
      </summary>
      <p><strong>免费额度：</strong>${esc(c.quota)}</p>
      <p class="muted">有效期：${esc(c.validity)} · 限速：${esc(c.rate_limit)}</p>
      <p class="muted">适合：${esc(c.suitable)} · 核实日期 ${esc(c.verified_date)}，以官网为准</p>
      <p class="warn-text">数据政策：${esc(c.data_policy)}</p>
      <ol class="plain guidance">${(c.steps || []).map(s => `<li>${esc(s)}</li>`).join("")}</ol>
      <p class="muted">拿到 Key 后填到下方「我的模型池」表单（点右边按钮自动填好地址与模型名，你只需粘贴 Key）。</p>
      <div class="form-actions">
        <a class="btn btn-primary" href="${esc(c.register_url)}" target="_blank" rel="noopener">去注册/登录</a>
        <button type="button" class="btn" data-pool-prefill="${esc(c.key)}">我拿到 Key 了，填入表单</button>
      </div>
    </details>`).join("");
  const entries = d.entries || [];
  document.getElementById("model-pool-entries").innerHTML = entries.length
    ? entries.map(e => {
      const models = e.available_models || [];
      const chatModels = models.filter(m => m.chat_capable !== false);
      const nonChatCount = models.length - chatModels.length;
      const lockOptions = ['<option value="">自动调配（不锁定）</option>']
        .concat(models.map(m => m.chat_capable === false
          ? `<option value="" disabled>非对话模型（不参与调配）：${esc(m.id)}</option>`
          : `<option value="${esc(m.id)}"${e.locked_model === m.id ? " selected" : ""}>锁定：${esc(m.id)}</option>`));
      if (e.locked_model && !models.some(m => m.id === e.locked_model)) {
        lockOptions.push(`<option value="${esc(e.locked_model)}" selected>锁定：${esc(e.locked_model)}（不在已拉取列表）</option>`);
      }
      return `<div class="pool-entry-card">
        <div class="pool-entry-head">
          <strong>${esc(e.name)}</strong>${e.enabled ? "" : '<span class="tag tag-gray">停用</span>'}
          <span class="tag ${e.kind === "main" ? "tag-ok" : "tag-info"}">${e.kind === "main" ? "主力" : e.kind === "free" ? "免费" : "备用"}</span>
          <span class="tag tag-gray">优先级 ${e.priority}</span>
          ${e.allow_local ? '<span class="tag tag-info">本地/内网</span>' : ""}
          ${e.locked_model ? `<span class="tag tag-warn">已锁定 ${esc(e.locked_model)}</span>` : '<span class="tag tag-ok">自动调配</span>'}
          <span class="tag ${e.models_count ? "tag-ok" : "tag-gray"}">可用模型 ${e.models_count || 0} 个</span>
          ${nonChatCount ? `<span class="tag tag-warn">非对话 ${nonChatCount} 个已排除</span>` : ""}
          <span class="tag ${e.connectivity_status === "ok" ? "tag-ok" : e.connectivity_status === "failed" ? "tag-bad" : "tag-warn"}">${esc(e.connectivity_label || "已保存，未检测")}</span>
        </div>
        <p class="pool-entry-meta">配置模型 <span class="mono">${esc(e.model)}</span> · Key ${esc(e.api_key_masked || "未填")}
          · 今日 ${e.usage_today.requests} 次 / ${e.usage_today.tokens} token${e.remaining_requests_est != null ? `，剩约 ${e.remaining_requests_est} 次` : ""}
          · 今日成本 ${e.kind === "free" ? "¥0（免费层）" : ("¥" + Number(e.usage_today.cost_cny || 0).toFixed(4))}${e.usage_today.cost_unknown_requests ? `（另有 ${e.usage_today.cost_unknown_requests} 次未填单价，成本未知）` : ""}
          · 敏感任务${e.allow_sensitive ? "可跑（主力）" : "不跑"}
          ${e.models_fetched_at ? `· 模型列表拉取于 ${esc(e.models_fetched_at)}` : "· 尚未拉取模型列表（填 Key 后自动拉取，或点刷新）"}
          ${e.last_error ? `<br><span class="warn-text">${esc(e.last_error)}</span>` : ""}
          ${e.models_error ? `<br><span class="warn-text">模型列表：${esc(e.models_error)}</span>` : ""}
          ${e.connectivity_detail ? `<br><span class="${e.connectivity_status === "ok" ? "ok-text" : "warn-text"}">${esc(e.connectivity_label || "")}：${esc(e.connectivity_detail)}${e.connectivity_checked_at ? "（" + esc(e.connectivity_checked_at) + "）" : ""}</span>` : ""}</p>
        ${models.length ? `<details><summary>可用模型列表（${models.length} 个，自动调配从中选）</summary>
          <div class="pool-model-chips">${models.map(m =>
            `<span class="pool-model-chip${e.locked_model === m.id ? " is-locked" : ""}${m.chat_capable === false ? " is-nonchat" : ""}">${esc(m.id)}${m.chat_capable === false ? " · 非对话" : ""}</span>`).join("")}</div>
          ${nonChatCount ? '<p class="muted small-note">带「非对话」的是文档解析/语音/图像等模型，自动调配不会把对话任务派给它们。</p>' : ""}</details>` : ""}
        <div class="pool-entry-actions">
          <button type="button" class="btn btn-small btn-primary" data-pool-test-conn="${esc(e.id)}">一键检测</button>
          <button type="button" class="btn btn-small" data-pool-refresh="${esc(e.id)}">刷新可用模型</button>
          <label>锁定模型 <select data-pool-lock="${esc(e.id)}">${lockOptions.join("")}</select></label>
          <button type="button" class="btn btn-small" data-pool-edit="${esc(e.id)}">编辑</button>
          <button type="button" class="btn btn-small" data-pool-del="${esc(e.id)}">删除</button>
        </div>
      </div>`;
    }).join("")
    : '<p class="empty">暂无条目：先按上面清单注册一家免费的，或直接填主力 API。填 Key 保存后会自动拉取可用模型并开启自动调配。</p>';
  const autoEl = document.getElementById("pool-auto-dispatch");
  if (autoEl) autoEl.checked = !(d.settings && d.settings.auto_dispatch === false);
  const lastBox = document.getElementById("model-pool-last-dispatch");
  if (lastBox) {
    const ld = d.last_dispatch;
    lastBox.innerHTML = ld
      ? `最近一次调配（${esc(ld.at || "")}）：<strong>${esc(ld.category_label || "任务")} → 「${esc(ld.entry_name || "")}」模型 <span class="mono">${esc(ld.model || "")}</span></strong>${ld.locked ? "（手动锁定）" : ""}${ld.switches && ld.switches.length ? `，中途切换 ${ld.switches.length} 次` : ""}<br>调配理由：${esc(ld.reason || "")}`
      : "最近一次调配：暂无记录（跑一次任务或点下方「测试路由」后这里显示实际模型与理由）";
  }
  document.getElementById("pool-allow-free-business").checked =
    !!(d.settings && d.settings.allow_free_business);
  const aft = document.getElementById("pool-allow-free-tasks");
  if (aft) aft.checked = !!(d.settings && d.settings.allow_free_tasks);
  const ev = d.events || [];
  document.getElementById("model-pool-events").innerHTML = ev.length
    ? ev.map(e => `<p class="muted small-note">${esc(e.at)} · ${esc(e.entry)} · ${e.event === "used" ? "调用成功" : e.event === "models" ? "模型列表/锁定" : e.event === "failed" ? "失败" : "自动切换"}：${esc(e.detail)}</p>`).join("")
    : '<p class="empty">暂无记录</p>';
  document.querySelectorAll("[data-pool-prefill]").forEach(btn =>
    btn.addEventListener("click", () => {
      const c = (poolData.catalog || []).find(x => x.key === btn.dataset.poolPrefill);
      if (!c) return;
      const f = document.getElementById("form-pool-entry");
      f.elements.id.value = ""; f.elements.provider_key.value = c.key;
      f.elements.name.value = c.name; f.elements.kind.value = "free";
      f.elements.base_url.value = c.base_url; f.elements.model.value = c.model || "";
      f.elements.priority.value = 10 + (poolData.entries || []).length * 10;
      if (f.elements.allow_local) f.elements.allow_local.checked = false;
      f.elements.allow_sensitive.checked = false;
      f.scrollIntoView({ behavior: "smooth" });
      f.elements.api_key.focus();
    }));
  document.querySelectorAll("[data-pool-prefill-main]").forEach(btn =>
    btn.addEventListener("click", () => {
      const f = document.getElementById("form-pool-entry");
      f.elements.id.value = ""; f.elements.provider_key.value = "deepseek";
      f.elements.name.value = "DeepSeek 主力"; f.elements.kind.value = "main";
      f.elements.base_url.value = poolData.main_hint.base_url;
      f.elements.model.value = poolData.main_hint.model;
      f.elements.priority.value = 999;
      if (f.elements.allow_local) f.elements.allow_local.checked = false;
      f.elements.allow_sensitive.checked = true;
      f.scrollIntoView({ behavior: "smooth" });
      f.elements.api_key.focus();
    }));
  document.querySelectorAll("[data-pool-edit]").forEach(btn =>
    btn.addEventListener("click", () => {
      const e = (poolData.entries || []).find(x => x.id === btn.dataset.poolEdit);
      if (!e) return;
      const f = document.getElementById("form-pool-entry");
      f.elements.id.value = e.id; f.elements.provider_key.value = e.provider_key || "";
      f.elements.name.value = e.name; f.elements.kind.value = e.kind;
      f.elements.base_url.value = e.base_url; f.elements.model.value = e.model;
      f.elements.priority.value = e.priority;
      f.elements.daily_request_cap.value = e.daily_request_cap;
      f.elements.daily_token_cap.value = e.daily_token_cap;
      if (f.elements.price_input_cny_per_m) f.elements.price_input_cny_per_m.value = e.price_input_cny_per_m || 0;
      if (f.elements.price_output_cny_per_m) f.elements.price_output_cny_per_m.value = e.price_output_cny_per_m || 0;
      f.elements.allow_sensitive.checked = !!e.allow_sensitive;
      if (f.elements.allow_local) {
        f.elements.allow_local.checked = !!e.allow_local;
      }
      const fold = document.getElementById("pool-base-url-fold");
      if (fold) fold.open = !!e.allow_local;
      f.elements.api_key.value = "";
      f.scrollIntoView({ behavior: "smooth" });
    }));
  document.querySelectorAll("[data-pool-del]").forEach(btn =>
    btn.addEventListener("click", async () => {
      if (!confirm("删除这个模型池条目？Key 会一并从本机删除。")) return;
      poolData = await api("DELETE", "/api/model-pool/entries/" + btn.dataset.poolDel);
      renderModelPool();
    }));
  document.querySelectorAll("[data-pool-test-conn]").forEach(btn =>
    btn.addEventListener("click", async () => {
      const box = document.getElementById("pool-test-result");
      btn.disabled = true; btn.textContent = "正在检测…";
      try {
        poolData = await api("POST", "/api/model-pool/entries/" +
          encodeURIComponent(btn.dataset.poolTestConn) + "/test-connectivity",
          {}, { timeoutMs: 60000 });
        const r = poolData.connectivity_result || {};
        renderModelPool();
        if (box) box.innerHTML = r.ok
          ? `<p class="ok-text">检测通过：${esc(r.detail || "")}${r.synced_lines && r.synced_lines.length ? "<br>已自动同步到线：" + esc(r.synced_lines.join("、")) : ""}</p>`
          : `<p class="warn-text">已保存，检测失败：${esc(r.detail || "")}<br>核对 Key/模型名/余额后点一键重新检测，不用重复保存。</p>`;
        loadSetup();
      } catch (e) {
        if (box) box.innerHTML = `<p class="warn-text">检测失败：${esc(e.message || e)}</p>`;
        btn.disabled = false; btn.textContent = "一键检测";
      }
    }));
  document.querySelectorAll("[data-pool-refresh]").forEach(btn =>
    btn.addEventListener("click", () => refreshPoolModels(btn.dataset.poolRefresh, btn)));
  document.querySelectorAll("[data-pool-lock]").forEach(sel =>
    sel.addEventListener("change", async () => {
      try {
        poolData = await api("POST",
          "/api/model-pool/entries/" + sel.dataset.poolLock + "/lock",
          { locked_model: sel.value });
        renderModelPool();
        document.getElementById("pool-test-result").innerHTML =
          sel.value
            ? `<p class="ok-text">已锁定模型 ${esc(sel.value)}：自动调配不再更换它，失败时仍会切换备用并在日志说明。</p>`
            : '<p class="ok-text">已解锁，恢复自动调配。</p>';
      } catch (e) {
        document.getElementById("pool-test-result").innerHTML =
          `<p class="warn-text">锁定失败：${esc(e.message || e)}</p>`;
        loadModelPool();
      }
    }));
}
const poolAutoRefreshTried = new Set();
async function refreshPoolModels(entryId, btn) {
  const box = document.getElementById("pool-test-result");
  if (btn) { btn.disabled = true; btn.textContent = "正在拉取可用模型…"; }
  try {
    poolData = await api("POST",
      "/api/model-pool/entries/" + entryId + "/refresh-models", {},
      { timeoutMs: 60000 });
    renderModelPool();
    if (box) box.innerHTML =
      `<p class="ok-text">已拉取可用模型 ${poolData.fetched_models_count} 个，自动调配会按任务类型从中选（简单便宜快、复杂强模型）。</p>`;
    return true;
  } catch (e) {
    if (box) box.innerHTML =
      `<p class="warn-text">拉取可用模型失败：${esc(e.message || e)}（不编造列表；自动调配暂用配置模型）</p>`;
    await loadModelPool();
    return false;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "刷新可用模型"; }
  }
}
document.addEventListener("DOMContentLoaded", () => {
  const form = document.getElementById("form-pool-entry");
  if (!form) return;
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = form.elements;
    const prevIds = new Set((poolData && poolData.entries || []).map(e => e.id));
    const editingId = f.id.value;
    try {
      poolData = await api("POST", "/api/model-pool/entries", {
        id: f.id.value, provider_key: f.provider_key.value,
        name: f.name.value, kind: f.kind.value, base_url: f.base_url.value,
        model: f.model.value.trim(), api_key: f.api_key.value.trim(),
        priority: Number(f.priority.value || 50),
        daily_request_cap: Number(f.daily_request_cap.value || 0),
        daily_token_cap: Number(f.daily_token_cap.value || 0),
        price_input_cny_per_m: Number((f.price_input_cny_per_m || {}).value || 0),
        price_output_cny_per_m: Number((f.price_output_cny_per_m || {}).value || 0),
        allow_sensitive: f.allow_sensitive.checked,
        allow_local: !!(f.allow_local && f.allow_local.checked),
      });
      f.api_key.value = "";
      renderModelPool();
      const connR = poolData.connectivity_result || {};
      document.getElementById("pool-test-result").innerHTML =
        (connR.ok
          ? `<p class="ok-text">已保存并自动检测通过：${esc(connR.detail || "")}${connR.synced_lines && connR.synced_lines.length ? "<br>已自动同步到线：" + esc(connR.synced_lines.join("、")) : "<br>新建线时会自动带入，向导连通性已通过。"}<br>正在自动拉取可用模型…</p>`
          : `<p class="warn-text">已保存到模型池，但自动检测失败：${esc(connR.detail || "见条目状态")}<br>不用重复保存，核对后点条目上「一键检测」即可。</p>`) +
        fakeIpNoteHtml(poolData);
      loadSetup();
      const saved = (poolData.entries || []).find(e => e.id === editingId)
        || (poolData.entries || []).find(e => !prevIds.has(e.id));
      if (saved && saved.has_api_key) {
        poolAutoRefreshTried.add(saved.id);
        await refreshPoolModels(saved.id, null);
      }
    } catch (e) {
      document.getElementById("pool-test-result").innerHTML =
        `<p class="warn-text">保存失败：${esc(e.message || e)}</p>`;
    }
  });
  const runTest = async (sensitive) => {
    const box = document.getElementById("pool-test-result");
    const btns = [document.getElementById("btn-pool-test"),
      document.getElementById("btn-pool-test-sensitive")].filter(Boolean);
    if (btns.some((b) => b.disabled)) return;
    const oldTexts = btns.map((b) => b.textContent);
    btns.forEach((b) => { b.disabled = true; });
    const started = Date.now();
    const tick = () => {
      const sec = Math.floor((Date.now() - started) / 1000);
      btns.forEach((b, i) => {
        b.textContent = oldTexts[i] + "（已等待 " + sec + " 秒）";
      });
      box.innerHTML = '<p class="muted">正在真实调用（免费优先，失败自动切换）…已等待 ' +
        sec + " 秒" + (sec >= 15
          ? "。等得久通常是某家服务无响应、正在逐家切换；最多等 90 秒，超时会明确报错，不会一直转圈。"
          : "。") + "</p>";
    };
    tick();
    const timer = setInterval(tick, 1000);
    try {
      const catEl = document.getElementById("pool-test-category");
      const r = await api("POST", "/api/model-pool/test",
        { sensitive, category: catEl ? catEl.value : "" },
        { timeoutMs: 90000 });
      const sec = Math.max(1, Math.round((Date.now() - started) / 1000));
      box.innerHTML = `<p class="ok-text">路由成功（用时约 ${sec} 秒）：${esc(r.category_label || "")} 本次使用「${esc(r.entry_name)}」模型 ${esc(r.model || "")}${r.locked ? "（手动锁定）" : ""}<br>调配理由：${esc(r.dispatch_reason || "")}<br>` +
        `${r.switches && r.switches.length ? `，中途切换 ${r.switches.length} 次（${r.switches.map(s => esc(s.from) + "：" + esc(s.reason)).join("；")}）` : "，未切换"}` +
        `，回复：${esc(r.reply)}</p>` + fakeIpNoteHtml(r);
    } catch (e) {
      const sec = Math.round((Date.now() - started) / 1000);
      box.innerHTML = `<p class="warn-text">路由测试失败（已等待 ${sec} 秒）：${esc(e.message || e)}</p>` +
        fakeIpNoteHtml(e.data || {});
    } finally {
      clearInterval(timer);
      btns.forEach((b, i) => { b.disabled = false; b.textContent = oldTexts[i]; });
    }
    loadModelPool();
  };
  document.getElementById("btn-pool-test").addEventListener("click", () => runTest(false));
  document.getElementById("btn-pool-test-sensitive").addEventListener("click", () => runTest(true));
  document.getElementById("pool-allow-free-business").addEventListener("change", async (ev) => {
    poolData = await api("POST", "/api/model-pool/settings",
      { allow_free_business: ev.target.checked });
    renderModelPool();
  });
  const autoDispatchEl = document.getElementById("pool-auto-dispatch");
  if (autoDispatchEl) autoDispatchEl.addEventListener("change", async (ev) => {
    poolData = await api("POST", "/api/model-pool/settings",
      { auto_dispatch: ev.target.checked });
    renderModelPool();
  });
  const aftEl = document.getElementById("pool-allow-free-tasks");
  if (aftEl) aftEl.addEventListener("change", async (ev) => {
    poolData = await api("POST", "/api/model-pool/settings",
      { allow_free_tasks: ev.target.checked });
    renderModelPool();
  });
  loadModelPool();
});

/* ---------- 能力包库 v1.2 ---------- */
const CAP_TIER = { knowledge: "知识型·内置即用", tool: "工具型·一键安装",
  heavy: "重型·官方下载" };
let capCategories = {};
let capLoadSeq = 0;
const capRolesCache = {};
async function capRolesOf(lineId) {
  if (!lineId) return [];
  if (!capRolesCache[lineId]) {
    try {
      capRolesCache[lineId] = asArray(await api("GET",
        "/api/lines/" + encodeURIComponent(lineId) + "/roles"), ["roles"]);
    } catch (e) { capRolesCache[lineId] = []; }
  }
  return capRolesCache[lineId];
}
async function loadCapabilities() {
  loadAutoinstall();
  const seq = ++capLoadSeq;
  const q = ($("#cap-search") || {}).value || "";
  const cat = ($("#cap-category") || {}).value || "";
  try {
    const data = await api("GET", "/api/capabilities?q=" +
      encodeURIComponent(q) + "&category=" + encodeURIComponent(cat));
    if (seq !== capLoadSeq) return; /* 防抖后旧请求晚到不覆盖新结果 */
    capCategories = {};
    (data.categories || []).forEach((c) => { capCategories[c.id] = c.name; });
    const sel = $("#cap-category");
    if (sel && sel.options.length <= 1) {
      (data.categories || []).forEach((c) => {
        const o = document.createElement("option");
        o.value = c.id; o.textContent = c.name; sel.appendChild(o);
      });
      sel.value = cat;
    }
    const lines = state.lines || [];
    const firstRoles = lines.length ? await capRolesOf(lines[0].id) : [];
    if (seq !== capLoadSeq) return;
    const roleOptions = (roles, pack) => roles.map((r) => {
      const value = r.name || r.role || "";
      const fit = (pack.roles || []).some(
        (h) => value.includes(h) || h === r.role);
      return `<option value="${esc(value)}" ${fit ? "selected" : ""}>${esc(value)}${fit ? "（推荐）" : ""}</option>`;
    }).join("");
    $("#cap-list").innerHTML = '<div class="cap-grid">' +
      ((data.packs || []).map((p) => `
      <div class="role-card cap-card">
        <div class="cap-head"><strong>${esc(p.name)}</strong>
          <span class="cap-badges">
          <span class="tag tag-info">${esc(capCategories[p.category] || p.category)}</span>
          <span class="tag">${esc(CAP_TIER[p.tier] || p.tier)}</span>
          <span class="tag ${p.install_status.status === "installed" || p.install_status.status === "ready" ? "tag-ok" : "tag-warn"}">${esc(p.install_status.label)}</span>
          </span>
        </div>
        <p class="cap-solves">${esc(p.solves)}</p>
        <p class="muted small-note cap-meta">适用岗位：${esc((p.roles || []).join("、"))} ·
          许可证：${esc(p.license)} · 体积：${esc(p.size)}</p>
        <details class="cap-five"><summary>详情（安装 / 风险 / 来源 / 岗位技能五部分）</summary>
          <p class="muted small-note">核实：${esc(p.verified_at)}<br>
          安装：${esc(p.install)} · 风险：${esc(p.risk)}<br>
          来源：<a href="${esc(p.source_url)}" target="_blank" rel="noopener">${esc(p.source_url)}</a></p>
          ${[["专业知识","professional_knowledge"],["工具技能","tool_skills"],["交付模板","deliverable_template"],["质量清单","quality_checklist"],["防坑要点","pitfalls"]].map(([k,f]) =>
            '<p class="muted small-note"><strong>' + k + '：</strong>' + esc(((p.skill_five || {})[f] || []).join("；")) + '</p>').join("")}
        </details>
        ${p.assigned && p.assigned.length ? '<p class="small-note">已赋予：' +
          p.assigned.map((a) => esc(a.role)).join("、") + "</p>" : ""}
        <div class="form-actions cap-actions">
          ${p.tier !== "knowledge" ? `<button class="btn btn-small" data-cap-install="${esc(p.id)}">${p.tier === "heavy" ? "查看官方下载引导" : "一键安装（隔离目录）"}</button>` : ""}
          <button class="btn btn-small" data-cap-export="${esc(p.id)}">导出 SKILL.md</button>
          ${lines.length ? `
          <select data-cap-line="${esc(p.id)}" aria-label="选择业务线">${lines.map((l) =>
            `<option value="${esc(l.id)}">${esc(l.name)}</option>`).join("")}</select>
          <select data-cap-role-select="${esc(p.id)}" aria-label="选择真实岗位">${firstRoles.length
            ? roleOptions(firstRoles, p)
            : '<option value="">（该线还没有岗位）</option>'}</select>
          <button class="btn btn-small btn-primary" data-cap-assign="${esc(p.id)}" ${firstRoles.length ? "" : "disabled"}>赋予该岗位</button>`
          : '<span class="muted small-note">还没有业务线：先到「线管理」建线，再把能力包赋予岗位。</span>'}
        </div>
      </div>`).join("") || '<p class="empty">没有匹配的能力包。</p>') + "</div>";
    /* 换线时岗位下拉换成该线真实岗位（不编造通用岗位名） */
    $$("[data-cap-line]").forEach((lineSel) =>
      lineSel.addEventListener("change", async () => {
        const roleSel = document.querySelector(
          '[data-cap-role-select="' + lineSel.dataset.capLine + '"]');
        const btn = document.querySelector(
          '[data-cap-assign="' + lineSel.dataset.capLine + '"]');
        if (!roleSel) return;
        roleSel.innerHTML = '<option value="">正在读取岗位…</option>';
        const roles = await capRolesOf(lineSel.value);
        roleSel.innerHTML = roles.length
          ? roles.map((r) => `<option value="${esc(r.name || r.role)}">${esc(r.name || r.role)}</option>`).join("")
          : '<option value="">（该线还没有岗位）</option>';
        if (btn) btn.disabled = !roles.length;
      }));
    $$("[data-cap-install]").forEach((b) => b.addEventListener("click", async () => {
      let r = await api("POST", "/api/capabilities/" +
        encodeURIComponent(b.dataset.capInstall) + "/install", {});
      if (r.status === "needs_confirm") {
        if (!confirm(r.message + "\n\n确认安装？")) return;
        b.disabled = true; b.textContent = "安装中…";
        r = await api("POST", "/api/capabilities/" +
          encodeURIComponent(b.dataset.capInstall) + "/install",
          { confirm: true });
      }
      $("#cap-result").innerHTML = '<div class="result-box ' +
        (r.ok ? "result-ok" : "result-bad") + '">' + esc(r.message) + "</div>";
      loadCapabilities();
    }));
    $$("[data-cap-assign]").forEach((b) => b.addEventListener("click", async () => {
      const selEl = document.querySelector(
        '[data-cap-line="' + b.dataset.capAssign + '"]');
      const roleSel = document.querySelector(
        '[data-cap-role-select="' + b.dataset.capAssign + '"]');
      if (!selEl || !selEl.value) return;
      if (!roleSel || !roleSel.value) {
        toast("该线还没有岗位，不能赋予。请先到该线「岗位卡」制定岗位。");
        return;
      }
      try {
        const r = await api("POST", "/api/lines/" +
          encodeURIComponent(selEl.value) + "/capabilities",
          { selections: [{ pack_id: b.dataset.capAssign,
                           role: roleSel.value }] });
        toast("已赋予岗位：" + (r.assigned || []).map((a) => a.role).join("、"));
        loadCapabilities();
      } catch (e) { handleError(e, "赋予能力包失败"); }
    }));
  } catch (e) {
    if (seq !== capLoadSeq) return;
    $("#cap-list").innerHTML = '<p class="warn-text">能力包库加载失败：' +
      esc(e.message) + "</p>";
  }
}
document.addEventListener("DOMContentLoaded", () => {
  const s = $("#cap-search"), c = $("#cap-category"), add = $("#cap-custom-add");
  let capSearchTimer = null;
  if (s) s.addEventListener("input", () => {
    clearTimeout(capSearchTimer);
    capSearchTimer = setTimeout(loadCapabilities, 300); /* 搜索防抖 */
  });
  if (c) c.addEventListener("change", () => loadCapabilities());
  if (add) add.addEventListener("click", async () => {
    try {
      const r = await api("POST", "/api/capabilities/custom",
        { url: $("#cap-custom-url").value.trim() });
      $("#cap-result").innerHTML = '<div class="result-box result-ok">已入库：' +
        esc(r.pack.name) + "（" + esc(r.pack.license) + "）。风险：" +
        esc(r.risk) + "</div>";
      loadCapabilities();
    } catch (e) {
      $("#cap-result").innerHTML = '<div class="result-box result-bad">' +
        esc(e.message) + "</div>";
    }
  });
});

/* ---------- v1.3.0 开源集成：SKILL.md / MCP 市场 / 集成设置 ---------- */
document.addEventListener("DOMContentLoaded", () => {
  const imp = $("#cap-skill-import");
  if (imp) imp.addEventListener("click", async () => {
    const content = $("#cap-skill-content").value;
    try {
      let r = await api("POST", "/api/capabilities/import-skill", { content });
      if (r.status === "needs_confirm") {
        if (!confirm(r.message + "\n\n确认导入？")) return;
        r = await api("POST", "/api/capabilities/import-skill",
          { content, confirm: true });
      }
      $("#cap-result").innerHTML = '<div class="result-box ' +
        (r.ok ? "result-ok" : "result-bad") + '">' + esc(r.message) + "</div>";
      if (r.ok) loadCapabilities();
    } catch (e) {
      $("#cap-result").innerHTML = '<div class="result-box result-bad">' +
        esc(e.message) + "</div>";
    }
  });
  document.addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-cap-export]");
    if (!b) return;
    try {
      const r = await api("GET", "/api/capabilities/" +
        encodeURIComponent(b.dataset.capExport) + "/skill-md");
      const blob = new Blob([r.content], { type: "text/markdown" });
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "SKILL.md";
      a.click();
      URL.revokeObjectURL(a.href);
      toast("已导出 " + r.filename + "（Agent Skills 标准格式）");
    } catch (e) { toast("导出失败：" + e.message); }
  });
  const ms = $("#mcp-search-btn"), mo = $("#mcp-offline-btn");
  if (ms) ms.addEventListener("click", () => loadMcp(true));
  if (mo) mo.addEventListener("click", () => loadMcp(false));
  const mc = $("#mcp-category");
  if (mc) mc.addEventListener("change", () => loadMcp(false));
  const lm = $("#btn-local-models");
  if (lm) lm.addEventListener("click", loadLocalModels);
  const ma = $("#btn-mem0-add"), mq = $("#btn-mem0-search");
  if (ma) ma.addEventListener("click", async () => {
    try {
      const r = await api("POST", "/api/integrations/mem0/add",
        { text: $("#mem0-text").value });
      $("#integration-tools-result").innerHTML =
        '<div class="result-box result-ok">' + esc(r.message) + "</div>";
    } catch (e) {
      $("#integration-tools-result").innerHTML =
        '<div class="result-box result-bad">' + esc(e.message) + "</div>";
    }
  });
  if (mq) mq.addEventListener("click", async () => {
    try {
      const r = await api("POST", "/api/integrations/mem0/search",
        { query: $("#mem0-text").value });
      $("#integration-tools-result").innerHTML =
        '<div class="result-box result-ok">召回 ' + r.memories.length +
        " 条：" + esc(r.memories.join("；") || "（无）") + "</div>";
    } catch (e) {
      $("#integration-tools-result").innerHTML =
        '<div class="result-box result-bad">' + esc(e.message) + "</div>";
    }
  });
  const oh = $("#btn-openhands-run");
  if (oh) oh.addEventListener("click", async () => {
    try {
      const r = await api("POST", "/api/integrations/openhands/run", {
        line_id: $("#openhands-line").value,
        task: $("#openhands-task").value });
      $("#integration-tools-result").innerHTML =
        '<div class="result-box ' + (r.ok ? "result-ok" : "result-bad") +
        '">' + esc(r.message || r.output || r.status) + "</div>";
    } catch (e) {
      $("#integration-tools-result").innerHTML =
        '<div class="result-box result-bad">' + esc(e.message) + "</div>";
    }
  });
});

let mcpServersCache = [];
async function loadMcp(online) {
  loadAutoinstall();
  const q = ($("#mcp-search") || {}).value || "";
  $("#mcp-note").textContent = online ? "正在连接官方 MCP Registry…" :
    "精选目录（离线可用）";
  try {
    const data = await api("GET", "/api/mcp/search?q=" +
      encodeURIComponent(q) + "&online=" + (online ? "1" : "0"));
    mcpServersCache = data.servers || [];
    const catSel = $("#mcp-category");
    if (catSel) {
      const cats = [...new Set(mcpServersCache.map((x) => x.category)
        .filter(Boolean))];
      const cur = catSel.value;
      catSel.innerHTML = '<option value="">全部分类（' +
        mcpServersCache.length + '）</option>' + cats.map((c) =>
        `<option value="${esc(c)}">${esc(c)}（${mcpServersCache
          .filter((x) => x.category === c).length}）</option>`).join("");
      catSel.value = cats.includes(cur) ? cur : "";
      if (catSel.value)
        mcpServersCache = mcpServersCache.filter(
          (x) => x.category === catSel.value);
    }
    $("#mcp-note").textContent = data.online_note + " · 共 " +
      data.total + " 个";
    const lines = state.lines || [];
    $("#mcp-list").innerHTML = mcpServersCache.map((srv, i) => `
      <div class="role-card">
        <div class="role-head"><strong>${esc(srv.title || srv.name)}</strong>
          <span class="tag tag-info">${esc(srv.source_label)}</span>
          ${srv.category ? `<span class="tag">${esc(srv.category)}</span>` : ""}
          <span class="tag ${srv.risk_level === "high" ? "tag-warn" : ""}">风险 ${esc(srv.risk_label)}</span>
          <span class="tag ${srv.installed ? "tag-ok" : "tag-warn"}">${esc(srv.install_status)}</span>
        </div>
        <p>${esc(srv.description || "")}</p>
        <p class="muted small-note">${esc(srv.id)}${srv.version ? " · v" + esc(srv.version) : ""}<br>
          许可证：${esc(srv.license || "见仓库")}<br>
          权限：${esc(srv.permissions || "未声明")}<br>
          ${srv.roles && srv.roles.length ? "适用岗位：" +
            esc(srv.roles.join("、")) + "<br>" : ""}
          ${(() => { const env = ((srv.packages || [])[0] || {})
            .environmentVariables || [];
            const req = env.filter((e) => e.isRequired);
            return req.length ? "需自备：" + esc(req.map((e) =>
              e.name).join("、")) + "（在集成设置/安装时填写）<br>" : "";
          })()}
          ${srv.args_hint ? "启动参数提示：" + esc(srv.args_hint) + "<br>" : ""}
          ${srv.repository_url ? '仓库：<a href="' + esc(srv.repository_url) + '" target="_blank" rel="noopener">' + esc(srv.repository_url) + "</a>" : ""}</p>
        ${srv.assigned && srv.assigned.length ? '<p class="small-note">已赋予：' +
          srv.assigned.map((a) => esc(a.role)).join("、") + "</p>" : ""}
        <div class="form-actions">
          <button class="btn btn-small" data-mcp-install="${i}">一键安装（隔离目录）</button>
          ${srv.installed ? `<button class="btn btn-small" data-mcp-probe="${esc(srv.id)}">连通测试</button>
          <select data-mcp-line="${esc(srv.id)}">${lines.map((l) =>
            `<option value="${esc(l.id)}">${esc(l.name)}</option>`).join("")}</select>
          <button class="btn btn-small btn-primary" data-mcp-assign="${esc(srv.id)}" ${lines.length ? "" : "disabled"}>赋予该线岗位</button>` : ""}
        </div>
      </div>`).join("") || '<p class="empty">没有匹配的 MCP 服务器。</p>';
    $$("[data-mcp-install]").forEach((b) => b.addEventListener("click", async () => {
      const srv = mcpServersCache[Number(b.dataset.mcpInstall)];
      try {
        let r = await api("POST", "/api/mcp/install", { server: srv });
        if (r.status === "needs_confirm") {
          if (!confirm(r.message + "\n\n确认安装？")) return;
          b.disabled = true; b.textContent = "安装中…";
          r = await api("POST", "/api/mcp/install",
            { server: srv, confirm: true });
        }
        $("#mcp-result").innerHTML = '<div class="result-box ' +
          (r.ok ? "result-ok" : "result-bad") + '">' + esc(r.message) + "</div>";
        loadMcp(false);
      } catch (e) {
        $("#mcp-result").innerHTML = '<div class="result-box result-bad">' +
          esc(e.message) + "</div>";
      }
    }));
    $$("[data-mcp-probe]").forEach((b) => b.addEventListener("click", async () => {
      b.disabled = true; b.textContent = "握手测试中…";
      try {
        const r = await api("POST", "/api/mcp/probe",
          { server_id: b.dataset.mcpProbe });
        $("#mcp-result").innerHTML = '<div class="result-box ' +
          (r.ok ? "result-ok" : "result-bad") + '">' + esc(r.message) + "</div>";
      } catch (e) {
        $("#mcp-result").innerHTML = '<div class="result-box result-bad">' +
          esc(e.message) + "</div>";
      }
      loadMcp(false);
    }));
    $$("[data-mcp-assign]").forEach((b) => b.addEventListener("click", async () => {
      const sel = document.querySelector(
        '[data-mcp-line="' + CSS.escape(b.dataset.mcpAssign) + '"]');
      if (!sel || !sel.value) return;
      try {
        const r = await api("POST", "/api/mcp/assign", {
          server_id: b.dataset.mcpAssign, line_id: sel.value, role: "" });
        toast(r.message);
        loadMcp(false);
      } catch (e) { toast("赋予失败：" + e.message); }
    }));
  } catch (e) {
    $("#mcp-list").innerHTML = '<p class="warn-text">MCP 市场加载失败：' +
      esc(e.message) + "</p>";
  }
}

const INTEGRATION_TOGGLES = {
  auto_install: "auto_install",
  skill_md: "skill_md", mcp_market: "mcp_market", mem0: "mem0",
  openhands: "openhands", local_models: "local_models",
};
async function loadIntegrations() {
  try {
    const data = await api("GET", "/api/integrations");
    const lines = state.lines || [];
    const ohLine = $("#openhands-line");
    if (ohLine) ohLine.innerHTML = lines.map((l) =>
      `<option value="${esc(l.id)}">${esc(l.name)}</option>`).join("");
    $("#integration-list").innerHTML = (data.modules || []).map((m) => `
      <div class="role-card">
        <div class="role-head"><strong>${esc(m.name)}</strong>
          <span class="tag ${m.installed ? "tag-ok" : "tag-warn"}">${esc(m.status_label)}</span>
          ${m.key === "litellm" ? `<span class="tag tag-info">后端：${esc(m.backend)}</span>` : ""}
        </div>
        <p class="muted small-note">许可证：${esc(m.license || "")}<br>
          ${esc(m.note || "")}
          ${m.risk ? "<br>风险：" + esc(m.risk) : ""}
          ${m.guide && !m.installed ? "<br>官方引导：" + esc(m.guide) : ""}
          ${m.source_url ? '<br>来源：<a href="' + esc(m.source_url) + '" target="_blank" rel="noopener">' + esc(m.source_url) + "</a>" : ""}</p>
        <div class="form-actions">
          ${INTEGRATION_TOGGLES[m.key] ? `<label class="switch-row"><span>启用</span>
            <input type="checkbox" data-integration-toggle="${esc(m.key)}" ${m.enabled ? "checked" : ""}></label>` : ""}
          ${m.key === "litellm" ? `<label>路由后端
            <select id="router-backend">
              <option value="builtin" ${m.backend === "builtin" ? "selected" : ""}>自研路由（零依赖，默认）</option>
              <option value="litellm" ${m.backend === "litellm" ? "selected" : ""} ${m.installed ? "" : "disabled"}>LiteLLM（需先安装）</option>
            </select></label>` : ""}
          ${["litellm", "mem0", "openhands"].includes(m.key) && !m.installed ?
            `<button class="btn btn-small" data-integration-install="${esc(m.key)}">一键安装到隔离目录</button>` : ""}
        </div>
      </div>`).join("");
    $$("[data-integration-toggle]").forEach((el) =>
      el.addEventListener("change", async () => {
        try {
          await api("POST", "/api/integrations/settings",
            { [el.dataset.integrationToggle]: el.checked });
          toast("集成设置已保存");
          loadIntegrations();
        } catch (e) { toast("保存失败：" + e.message); loadIntegrations(); }
      }));
    const rb = $("#router-backend");
    if (rb) rb.addEventListener("change", async () => {
      try {
        await api("POST", "/api/integrations/settings",
          { router_backend: rb.value });
        toast("路由后端已切换为 " + rb.value);
      } catch (e) { toast("切换失败：" + e.message); }
      loadIntegrations();
    });
    $$("[data-integration-install]").forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          let r = await api("POST", "/api/integrations/install",
            { module: b.dataset.integrationInstall });
          if (r.status === "needs_confirm") {
            if (!confirm(r.message + "\n\n确认安装？")) return;
            b.disabled = true; b.textContent = "安装中（可能数分钟）…";
            r = await api("POST", "/api/integrations/install",
              { module: b.dataset.integrationInstall, confirm: true });
          }
          $("#integration-result").innerHTML = '<div class="result-box ' +
            (r.ok ? "result-ok" : "result-bad") + '">' + esc(r.message) + "</div>";
          loadIntegrations();
        } catch (e) {
          $("#integration-result").innerHTML =
            '<div class="result-box result-bad">' + esc(e.message) + "</div>";
        }
      }));
  } catch (e) {
    $("#integration-list").innerHTML =
      '<p class="warn-text">集成设置加载失败：' + esc(e.message) + "</p>";
  }
}

async function loadLocalModels() {
  $("#local-models").innerHTML = '<p class="muted">正在检测 11434 / 1337 端口…</p>';
  try {
    const data = await api("GET", "/api/integrations/local-models");
    $("#local-models").innerHTML = (data.providers || []).map((p) => `
      <div class="role-card">
        <div class="role-head"><strong>${esc(p.name)}</strong>
          <span class="tag ${p.running ? "tag-ok" : "tag-warn"}">${esc(p.status_label)}</span></div>
        <p class="muted small-note">${esc(p.base_url)} · ${esc(p.guide)}</p>
        ${(p.models || []).map((m) => `<div class="form-actions">
          <span>${esc(m.model)}</span>
          ${m.in_pool ? '<span class="tag tag-ok">已在模型池</span>' :
            `<button class="btn btn-small btn-primary" data-local-add="${esc(p.key)}" data-local-model="${esc(m.model)}">加入模型池（免费优先）</button>`}
        </div>`).join("")}
      </div>`).join("") +
      '<p class="muted small-note">' + esc(data.note) + "</p>";
    $$("[data-local-add]").forEach((b) => b.addEventListener("click", async () => {
      try {
        const r = await api("POST", "/api/integrations/local-models/add", {
          provider: b.dataset.localAdd, model: b.dataset.localModel });
        toast(r.message);
        loadLocalModels();
      } catch (e) { toast("加入失败：" + e.message); }
    }));
  } catch (e) {
    $("#local-models").innerHTML = '<p class="warn-text">检测失败：' +
      esc(e.message) + "</p>";
  }
}

/* ---------- v1.3.1 自动安装模式 ---------- */
const AUTOINSTALL_TAG = { installed: "tag-ok", ready: "tag-ok",
  installing: "tag-info", queued: "tag-info", failed: "tag-warn",
  needs_confirm: "tag-warn", guide: "tag-warn", uninstalled: "" };
let autoinstallTimer = null;
async function loadAutoinstall() {
  const boxes = [$("#autoinstall-panel"), $("#autoinstall-panel-mcp")]
    .filter(Boolean);
  if (!boxes.length) return;
  try {
    const data = await api("GET", "/api/autoinstall");
    const jobs = (data.jobs || []).slice().reverse();
    const html = '<div class="role-card"><div class="role-head">' +
      "<strong>自动安装进度</strong>" +
      '<span class="tag ' + (data.auto_install ? "tag-ok" : "tag-warn") +
      '">' + (data.auto_install ? "自动安装已开启（默认）" :
        "自动安装已关闭（手动安装）") + "</span>" +
      (data.active ? '<span class="tag tag-info">进行中 ' + data.active +
        " 项</span>" : "") + "</div>" +
      '<p class="muted small-note">' + esc(data.boundary) +
      "开关在「集成设置」里。</p>" +
      (jobs.length ? jobs.slice(0, 12).map((j) =>
        '<div class="switch-row"><span><strong>' + esc(j.name) +
        "</strong> → " + esc(j.role || "岗位") +
        ' <span class="tag ' + (AUTOINSTALL_TAG[j.status] || "") + '">' +
        esc(j.status_label) + "</span><br>" +
        '<span class="muted small-note">' + esc(j.message || "") +
        (j.manual_command && j.status === "failed" ?
          "<br>手动命令：" + esc(j.manual_command) : "") +
        "</span></span><span>" +
        (j.status === "needs_confirm" ?
          '<button class="btn btn-small btn-primary" data-auto-confirm="' +
          esc(j.id) + '">确认权限并安装</button>' : "") +
        (j.status === "failed" || j.status === "uninstalled" ?
          '<button class="btn btn-small" data-auto-retry="' + esc(j.id) +
          '">重试</button>' : "") +
        (j.status === "installed" ?
          '<button class="btn btn-small" data-auto-uninstall="' +
          esc(j.kind) + "|" + esc(j.item_id) + '">卸载</button>' : "") +
        "</span></div>").join("")
        : '<p class="muted">暂无自动安装任务。新建线确认能力包后，' +
          "工具型技能与低风险 MCP 会自动在这里安装。</p>") + "</div>";
    boxes.forEach((b) => { b.innerHTML = html; });
    $$("[data-auto-confirm]").forEach((b) =>
      b.addEventListener("click", async () => {
        await api("POST", "/api/autoinstall/" + b.dataset.autoConfirm +
          "/confirm", {});
        toast("已确认权限，排队自动安装"); loadAutoinstall();
      }));
    $$("[data-auto-retry]").forEach((b) =>
      b.addEventListener("click", async () => {
        await api("POST", "/api/autoinstall/" + b.dataset.autoRetry +
          "/retry", {});
        toast("已重新排队安装"); loadAutoinstall();
      }));
    $$("[data-auto-uninstall]").forEach((b) =>
      b.addEventListener("click", async () => {
        const [kind, itemId] = b.dataset.autoUninstall.split("|");
        if (!confirm("卸载该技能/MCP 的隔离安装目录？")) return;
        const r = await api("POST", "/api/autoinstall/uninstall",
          { kind, item_id: itemId });
        toast(r.message); loadAutoinstall();
      }));
    clearTimeout(autoinstallTimer);
    if (data.active) autoinstallTimer = setTimeout(loadAutoinstall, 2500);
  } catch (e) { /* 面板加载失败不阻塞主流程 */ }
}
async function renderRoleInstallStatus(lineId, roleName) {
  const box = $("#office-inspector-body");
  if (!box || !lineId) return;
  try {
    const data = await api("GET", "/api/lines/" +
      encodeURIComponent(lineId) + "/install-status");
    const roles = (data.roles || []).filter(
      (r) => !roleName || r.role === roleName);
    const items = roles.flatMap((r) => r.items.map(
      (i) => ({ ...i, role: r.role })));
    if (!items.length) return;
    const div = document.createElement("div");
    div.className = "role-card";
    div.innerHTML = "<strong>岗位技能/MCP 安装状态</strong>" +
      items.map((i) => '<div class="switch-row"><span>' + esc(i.name) +
        ' <span class="muted small-note">（' + esc(i.role) + "）</span></span>" +
        '<span class="tag ' + (AUTOINSTALL_TAG[i.status] || "") + '">' +
        esc(i.label) + "</span></div>").join("") +
      '<p class="muted small-note">自动安装' +
      (data.auto_install ? "已开启" : "已关闭") +
      "；未就绪时任务执行会被拦下并说明，不假装可用。</p>";
    box.appendChild(div);
  } catch (e) { /* 状态加载失败不阻塞详情 */ }
}

/* ---------- 知识库（便携） ---------- */
let kbBound = false;
async function kbImportFiles(files) {
  const list = Array.from(files || []);
  if (!list.length) return;
  const box = $("#kb-import-progress");
  const category = $("#kb-category").value.trim() || "未分类";
  const tags = $("#kb-tags").value.trim();
  const sensitive = $("#kb-sensitive").checked ? "1" : "0";
  let done = 0; const notes = [];
  for (const file of list) {
    box.innerHTML = '<div class="kb-progress"><div class="kb-progress-bar" style="width:' +
      Math.round(done / list.length * 100) + '%"></div></div><p class="muted">正在吸收 ' +
      esc(file.name) + "（" + (done + 1) + "/" + list.length + "）…</p>";
    try {
      const resp = await fetch("/api/knowledge/import?name=" +
        encodeURIComponent(file.name) + "&category=" +
        encodeURIComponent(category) + "&tags=" + encodeURIComponent(tags) +
        "&sensitive=" + sensitive, { method: "POST",
        headers: { "Content-Type": "application/octet-stream",
                   "X-MLA-Token": mlaToken() }, body: file });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.error || ("导入失败 HTTP " + resp.status));
      notes.push(data.message + (data.note ? "（" + data.note + "）" : ""));
    } catch (e) { notes.push(file.name + "：" + e.message); }
    done += 1;
  }
  box.innerHTML = '<div class="kb-progress"><div class="kb-progress-bar" style="width:100%"></div></div>' +
    notes.map((n) => '<p class="muted small-note">' + esc(n) + "</p>").join("");
  loadKnowledge();
}
let kbScanTimer = null;
function kbFmtSecs(sec) {
  if (sec === null || sec === undefined) return "计算中…";
  sec = Math.max(0, Math.round(sec));
  if (sec < 60) return sec + " 秒";
  if (sec < 3600) return Math.floor(sec / 60) + " 分 " + (sec % 60) + " 秒";
  return Math.floor(sec / 3600) + " 小时 " + Math.floor(sec % 3600 / 60) + " 分";
}
function kbRenderScan(scan) {
  const box = $("#kb-scan-progress");
  if (!box) return;
  if (!scan || (!scan.running && !scan.result)) { box.innerHTML = ""; return; }
  const pct = scan.percent || (scan.total ? Math.round(scan.done / scan.total * 100) : 0);
  box.innerHTML = '<div class="kb-progress" role="progressbar" aria-valuenow="' + pct +
    '"><div class="kb-progress-bar" style="width:' + pct + '%"></div></div>' +
    '<p class="muted">' + (scan.running ? (scan.paused ? "已暂停" : "正在吸收") : "吸收结束") +
    " " + pct + "%（" + (scan.done || 0) + "/" + (scan.total || 0) + "）" +
    " · 新增 " + (scan.added || 0) + " · 更新 " + (scan.updated || 0) +
    " · 未变跳过 " + (scan.skipped || 0) + " · 重复跳过 " + (scan.skipped_duplicate || 0) +
    " · 失败 " + (scan.failed || 0) +
    (scan.smart_excluded_dirs ? " · 智能排除目录 " + scan.smart_excluded_dirs : "") +
    (scan.pending_ocr ? " · 图片待 OCR " + scan.pending_ocr : "") +
    (scan.timed_out ? " · 超时跳过 " + scan.timed_out : "") +
    (scan.phase_label ? "<br>阶段：" + esc(scan.phase_label) +
      "（文档 " + (scan.documents_done || 0) + "/" + (scan.documents_total || 0) +
      "，图片 " + (scan.images_done || 0) + "/" + (scan.images_total || 0) + "）" : "") +
    "<br>已用时 " + kbFmtSecs(scan.elapsed_seconds) +
    " · 预计剩余 " + kbFmtSecs(scan.eta_seconds) +
    (scan.current ? "<br>当前文件：" + esc(scan.current) +
      "（已处理 " + kbFmtSecs(scan.current_elapsed_seconds || 0) +
      (scan.current_timeout_seconds ? " / 超时上限 " +
        kbFmtSecs(scan.current_timeout_seconds) : "") + "）" : "") +
    (scan.running && scan.heartbeat_at ? "<br>进度心跳：" +
      esc(scan.heartbeat_at) + "（" +
      kbFmtSecs(scan.heartbeat_age_seconds || 0) + "前）" +
      (scan.watchdog_status ? " · " + esc(scan.watchdog_status) : "") : "") +
    (scan.stalled ? "<br>看门狗提示：进度心跳停滞，可先点「暂停」再点「继续」恢复；卡死文件会自动超时跳过。" : "") +
    (scan.last_timeout_file ? "<br>最近超时跳过：" +
      esc(scan.last_timeout_file) : "") +
    (scan.result && !scan.running ? "<br>" + esc(scan.result) : "") + "</p>" +
    (scan.running ? '<div class="form-actions">' +
      (scan.paused ? '<button class="btn btn-small" data-kb-scan-control="resume">继续</button>'
                   : '<button class="btn btn-small" data-kb-scan-control="pause">暂停</button>') +
      '<button class="btn btn-small" data-kb-scan-control="cancel">取消吸收</button></div>' : "");
  $$("[data-kb-scan-control]").forEach((b) => b.addEventListener("click", async () => {
    try { const r = await api("POST", "/api/knowledge/scan/control", { action: b.dataset.kbScanControl });
      kbRenderScan(r.scan); kbPollScan(); } catch (e) { toast(e.message); }
  }));
}
function kbPollScan() {
  if (kbScanTimer) clearTimeout(kbScanTimer);
  kbScanTimer = setTimeout(async () => {
    try {
      const r = await api("GET", "/api/knowledge/scan");
      kbRenderScan(r.scan);
      if (r.scan && r.scan.running) kbPollScan();
      else loadKnowledge();
    } catch (e) { /* 轮询失败不阻塞 */ }
  }, 800);
}
async function loadKnowledge() {
  if (!kbBound) {
    kbBound = true;
    const drop = $("#kb-drop");
    ["dragover", "dragenter"].forEach((ev) => drop.addEventListener(ev, (e) => {
      e.preventDefault(); drop.classList.add("kb-drop-active"); }));
    ["dragleave", "drop"].forEach((ev) => drop.addEventListener(ev, (e) => {
      e.preventDefault(); drop.classList.remove("kb-drop-active"); }));
    drop.addEventListener("drop", (e) => kbImportFiles(e.dataTransfer.files));
    $("#kb-pick-files").addEventListener("click", () => $("#kb-files").click());
    $("#kb-pick-folder").addEventListener("click", () => $("#kb-folder").click());
    $("#kb-files").addEventListener("change", (e) => kbImportFiles(e.target.files));
    $("#kb-folder").addEventListener("change", (e) => kbImportFiles(e.target.files));
    $("#kb-search-btn").addEventListener("click", kbSearch);
    $("#kb-search").addEventListener("keydown", (e) => { if (e.key === "Enter") kbSearch(); });
    $("#kb-source-add").addEventListener("click", async () => {
      try {
        const r = await api("POST", "/api/knowledge/sources", {
          path: $("#kb-source-path").value.trim(),
          confirm: $("#kb-source-confirm").checked,
          scope: $("#kb-source-scope").value,
          confirm_full_disk: $("#kb-source-confirm-full").checked,
          category: $("#kb-category").value.trim() || "未分类",
          tags: $("#kb-tags").value.trim(),
          sensitive: $("#kb-sensitive").checked });
        toast(r.message); loadKnowledge();
      } catch (e) { toast(e.message); }
    });
    $("#kb-source-scope").addEventListener("change", (e) => {
      $("#kb-fulldisk-line").hidden = e.target.value !== "full_disk";
      $("#kb-source-path").placeholder = e.target.value === "full_disk"
        ? "全盘填盘符根目录，如 D:\\" : "例如 D:\\公司资料\\招投标";
    });
    $("#kb-absorb-auto").addEventListener("change", async (e) => {
      try {
        const r = await api("POST", "/api/knowledge/absorb-mode",
          { mode: e.target.checked ? "auto" : "manual" });
        toast(r.message); kbPollScan(); loadKnowledge();
      } catch (err) { e.target.checked = !e.target.checked; toast(err.message); }
    });
    $("#kb-smart-exclude").addEventListener("change", async (e) => {
      try {
        const r = await api("POST", "/api/knowledge/absorb-mode",
          { smart_exclude: e.target.checked });
        toast(e.target.checked ? "智能排除已开：SDK/缓存/依赖整目录跳过"
                               : "智能排除已关：下次吸收包含 SDK 等目录");
      } catch (err) { e.target.checked = !e.target.checked; toast(err.message); }
    });
    $("#kb-source-preview").addEventListener("click", async () => {
      try {
        const r = await api("POST", "/api/knowledge/sources/preview", {
          path: $("#kb-source-path").value.trim(),
          scope: $("#kb-source-scope").value });
        $("#kb-source-preview-result").innerHTML =
          '<p class="muted">' + esc(r.message) + "<br>" + esc(r.excluded) +
          (r.sample && r.sample.length ? "<br>示例：" + r.sample.slice(0, 5).map(esc).join("<br>") : "") + "</p>";
      } catch (e) { toast(e.message); }
    });
    $("#kb-scan-all").addEventListener("click", async () => {
      try { const r = await api("POST", "/api/knowledge/scan-all", {});
        toast(r.message); kbPollScan(); } catch (e) { toast(e.message); }
    });
    $("#kb-follow-software").addEventListener("change", (e) =>
      kbMigrate(e.target.checked ? "portable" : "appdata"));
  }
  try {
    const settled = await Promise.allSettled([
      api("GET", "/api/knowledge"), api("GET", "/api/knowledge/sources"),
      api("GET", "/api/knowledge/storage")]);
    const value = (i, fallback) => settled[i].status === "fulfilled" ? settled[i].value : fallback;
    const data = value(0, null), sources = value(1, {sources:[], absorb:{}, scan:null}), storage = value(2, {});
    if (!data) throw (settled[0].reason || new Error("知识库暂时无法读取"));
    const st = data.stats || {};
    $("#kb-stats").innerHTML = '<div class="kb-stat-row">' +
      [["资料", st.docs || 0], ["知识段", st.chunks || 0],
       ["敏感资料", st.sensitive || 0], ["待处理", st.no_text || 0]]
        .map(([k, v]) => '<div class="kb-stat"><strong>' + v +
          "</strong><span>" + k + "</span></div>").join("") +
      '</div><p class="muted small-note">' +
      (data.portable ? "数据随软件走：软件文件夹" : "数据存在这台电脑") + "</p>" +
      ((data.absorb && data.absorb.ocr_hint) ? '<p class="warn-text">' + esc(data.absorb.ocr_hint) + "</p>" : "");
    const absorb = sources.absorb || data.absorb || {};
    $("#kb-absorb-auto").checked = !!absorb.auto;
    $("#kb-smart-exclude").checked = absorb.smart_exclude !== false;
    $("#kb-absorb-mode-note").textContent = absorb.auto
      ? "当前：自动（你手动打开的，定时增量搜集）" : "当前：手动（默认，不会自动搜集）";
    kbRenderScan(sources.scan || data.scan);
    if (sources.scan && sources.scan.running) kbPollScan();
    $("#kb-docs").innerHTML = data.docs.length ? data.docs.map((d) =>
      '<div class="switch-row"><span>' + (d.kind === "image"
        ? '<img class="kb-thumb" alt="" src="/api/knowledge/thumb/' + d.id + '"> ' : "") +
      '<strong>' + esc(d.title) + "</strong> " +
      '<span class="tag">' + esc(d.category) + "</span>" +
      (d.sensitive ? ' <span class="tag tag-warn">敏感</span>' : "") +
      ' <span class="muted small-note">' + esc(d.source_name) + " · " +
      d.chunk_count + " 段 · " + esc(d.status) +
      (d.error ? " · " + esc(d.error) : "") + "</span></span>" +
      '<span><button class="btn btn-small" data-kb-preview="' + d.id +
      '">预览</button> <button class="btn btn-small" data-kb-delete="' +
      d.id + '">删除</button></span></div>').join("")
      : '<p class="empty">知识库还是空的：拖拽文件进来，或授权一个资料文件夹自动吸收。</p>';
    $$("[data-kb-preview]").forEach((b) => b.addEventListener("click", async () => {
      const r = await api("GET", "/api/knowledge/docs/" + b.dataset.kbPreview);
      showModal("《" + r.doc.title + "》出处预览",
        "<p class='muted'>来源：" + esc(r.doc.source_path || r.doc.source_name) +
        " · 分类：" + esc(r.doc.category) + "</p>" +
        r.chunks.map((c) => "<p>" + esc(c.slice(0, 600)) + "</p>").join("<hr>"));
    }));
    $$("[data-kb-delete]").forEach((b) => b.addEventListener("click", async () => {
      const r = await api("DELETE", "/api/knowledge/docs/" + b.dataset.kbDelete);
      toast(r.message); loadKnowledge();
    }));
    $("#kb-sources").innerHTML =
      (sources.sources.length ? sources.sources.map((s) =>
        '<div class="switch-row"><span><strong>' + esc(s.path) + "</strong>" +
        ' <span class="tag">' + (s.scope === "full_disk" ? "全盘" : "文件夹") + "</span>" +
        ' <span class="muted small-note">' + esc(s.category) +
        (s.last_scan ? " · 上次吸收 " + esc(s.last_scan) + "：" +
          esc(s.last_result) : " · 尚未吸收") + "</span></span>" +
        '<span><button class="btn btn-small" data-kb-scan="' + s.id +
        '">立即吸收</button> <button class="btn btn-small" data-kb-unsource="' +
        s.id + '">取消授权</button></span></div>').join("")
        : '<p class="empty">尚未授权任何文件夹。</p>');
    $$("[data-kb-scan]").forEach((b) => b.addEventListener("click", async () => {
      b.disabled = true; b.textContent = "吸收中…";
      try {
        const r = await api("POST", "/api/knowledge/sources/" +
          b.dataset.kbScan + "/scan", { async: true });
        toast(r.message || "开始吸收"); kbPollScan(); return;
      } catch (e) { toast(e.message); }
      loadKnowledge();
    }));
    $$("[data-kb-unsource]").forEach((b) => b.addEventListener("click", async () => {
      const r = await api("DELETE", "/api/knowledge/sources/" + b.dataset.kbUnsource);
      toast(r.message); loadKnowledge();
    }));
    $("#kb-storage-summary").textContent = storage.summary || "";
    $("#kb-follow-software").checked = !!storage.follow_software;
  } catch (e) {
    const retry = '<p class="empty load-error">知识库暂时加载失败：' + esc(e.message) +
      '<br>资料没有丢失。先点重新加载；仍不行点一键修复（修复前自动备份）。<br>' +
      '<button class="btn btn-small" id="kb-retry-load">重新加载</button> ' +
      '<button class="btn btn-small btn-primary" id="kb-repair">一键修复知识库</button></p>';
    $("#kb-stats").innerHTML = retry; $("#kb-docs").innerHTML = "";
    const b = $("#kb-retry-load"); if (b) b.addEventListener("click", loadKnowledge);
    const rb = $("#kb-repair"); if (rb) rb.addEventListener("click", async () => {
      rb.disabled = true; rb.textContent = "修复中…";
      try { const r = await api("POST", "/api/knowledge/repair", {});
        toast(r.message); loadKnowledge();
      } catch (err) { toast(err.message); rb.disabled = false;
        rb.textContent = "一键修复知识库"; }
    });
  }
}
async function kbSearch() {
  const q = $("#kb-search").value.trim();
  if (!q) { toast("请输入检索词"); return; }
  const r = await api("GET", "/api/knowledge/search?q=" + encodeURIComponent(q));
  $("#kb-hits").innerHTML = r.hits.length ? r.hits.map((h, i) =>
    '<div class="role-card"><strong>[知识库' + (i + 1) + "《" + esc(h.title) +
    "》·" + esc(h.category) + "]</strong>" +
    (h.sensitive ? ' <span class="tag tag-warn">敏感</span>' : "") +
    "<p>" + esc(h.text.slice(0, 500)) + "</p>" +
    '<p class="muted small-note">出处：' + esc(h.source_name) + "</p></div>").join("")
    : '<p class="empty">' + esc(r.note || "未命中") + "</p>";
}
async function kbMigrate(mode) {
  try {
    const r = await api("POST", "/api/knowledge/storage/migrate", { mode });
    toast(r.message);
    loadKnowledge();
  } catch (e) { toast(e.message); loadKnowledge(); }
}

/* ===== v1.5 运营中心 + 任务总览 + 办公室信息面板 ===== */
let opsTab = "diagnostics";
let opsOverview = null;
let resultsData = [];
let resultsObjectUrl = null;

function healthBarClass(score) {
  return score >= 85 ? "" : score >= 65 ? "warn" : "bad";
}
function renderOfficeInfoPanel(line) {
  const d = office.data || {};
  const active = [];
  (d.lines || []).forEach((l) => (l.tasks || []).forEach((t) => {
    if (["running", "review", "rejected"].includes(t.status) ||
        (t.status === "pending" && t.error)) {
      active.push({ ...t, line_name: l.name });
    }
  }));
  const box = $("#oip-active");
  if (box) {
    box.innerHTML = active.length ? active.slice(0, 4).map((t) =>
      `<div class="oip-task"><div class="oip-task-head"><strong>${esc(t.title)}</strong>` +
      `<span class="muted small-note">${esc(t.line_name)} · ${esc(ROLE_NAMES[t.assignee_role] || t.assignee_role || "未分配")}</span></div>` +
      taskProgressHtml(t, true) + "</div>").join("")
      : '<p class="empty">当前没有进行中的任务。点右侧「＋ 派活」开始。</p>';
  }
  const h = (line && line.health) || {};
  const hb = $("#oip-health");
  if (hb) {
    hb.innerHTML = h.score == null ? '<p class="empty">暂无业务线。</p>' :
      `<div class="health-ring"><div class="health-score">${h.score}</div>` +
      `<div><strong>${esc(h.level || "")}</strong><div class="muted small-note">规则评分 · 非 AI 判断</div></div></div>` +
      `<div class="health-bar ${healthBarClass(h.score)}"><div style="width:${h.score}%"></div></div>` +
      `<div class="muted small-note">${esc((h.reasons || []).join("；"))}</div>`;
  }
  const ob = $("#oip-onboarding");
  const ov = d.overview || {};
  if (ob && ov.onboarding && !ov.onboarding.complete &&
      !ov.onboarding.dismissed) {
    ob.innerHTML = `<div class="onboarding-mini">首次运行向导 ${ov.onboarding.done}/${ov.onboarding.total} 已完成，约 3 分钟走完。` +
      ` <button class="btn btn-small" data-goto="operations">继续向导</button></div>`;
  } else if (ob) ob.innerHTML = "";
  const disp = $("#oip-dispatch");
  if (disp) disp.onclick = () => openDispatch(office.lineId, "");
  const nl = $("#oip-new-line");
  if (nl) nl.onclick = () => openLineWizard("create");
}

async function loadTasksOverview() {
  const box = $("#tasks-overview");
  if (!box) return;
  try {
    const d = await api("GET", "/api/office/status");
    office.data = d;
    renderGlobalStatus();
    const filter = ($("#tasks-filter") || {}).value || "";
    const rows = [];
    (d.lines || []).forEach((l) => (l.tasks || []).forEach((t) => {
      if (!filter || t.status === filter) rows.push({ ...t, line_id: l.id, line_name: l.name });
    }));
    rows.sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)));
    box.innerHTML = rows.length ? rows.map((t) => {
      const s = TASK_STATUS[t.status] || [t.status, "tag-gray"];
      return `<div class="oip-task"><div class="oip-task-head"><strong>${esc(t.title)}</strong>` +
        `<span class="tag ${s[1]}">${esc(s[0])}</span></div>` +
        `<div class="muted small-note">${esc(t.line_name)} · 负责岗位：${esc(ROLE_NAMES[t.assignee_role] || t.assignee_role || "未分配")} · 更新 ${esc(fmtTime(t.updated_at))}</div>` +
        taskProgressHtml(t, true) +
        `<div class="form-actions"><button class="btn btn-small" data-task-open-line="${esc(t.line_id)}">进入该线处理</button></div></div>`;
    }).join("") : '<p class="empty">没有符合条件的任务。点「＋ 派活」新建。</p>';
    $$("[data-task-open-line]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        await openLine(b.dataset.taskOpenLine); switchTab("tasks");
      }));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">任务加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}

function switchOpsTab(tab) {
  opsTab = tab;
  $$("[data-ops-tab]").forEach((b) =>
    b.classList.toggle("active", b.dataset.opsTab === tab));
  $$("[data-ops-panel]").forEach((p) =>
    { p.hidden = p.dataset.opsPanel !== tab; });
  if (tab === "onboarding") loadOnboarding();
  if (tab === "costs") loadCosts();
  if (tab === "preview") loadResults();
  if (tab === "schedules") loadSchedules();
  if (tab === "backup") loadBackup();
  if (tab === "health") loadHealth();
}

async function loadOperations() {
  try {
    opsOverview = await api("GET", "/api/operations/overview");
    const ov = opsOverview;
    $("#ops-hero-stats").innerHTML = [
      [ov.ready ? "就绪" : "未就绪", "运行条件"],
      [ov.running_tasks, "执行中任务"],
      [ov.pending_approvals, "待审批"],
      [fmtMoney(ov.spent_today_cny), "今日成本"],
      [ov.knowledge_docs, "知识库资料"],
      [ov.health_avg == null ? "—" : ov.health_avg, "平均健康度"],
    ].map(([v, label]) =>
      `<div class="ops-hero-stat"><strong>${esc(v)}</strong><span>${esc(label)}</span></div>`).join("");
  } catch (err) { /* hero 失败不阻断各面板 */ }
  switchOpsTab(opsTab);
}

async function runDiagnostics() {
  const box = $("#diagnostics-result");
  const btn = $("#btn-diagnostics-run");
  setBusy(btn, true, "诊断中…");
  box.innerHTML = '<p class="empty">正在逐项真实检测…</p>';
  try {
    const d = await api("POST", "/api/operations/diagnostics", {});
    box.innerHTML =
      `<p><strong>${d.ready ? "运行条件就绪" : "运行条件未就绪"}</strong>` +
      ` · 正常 ${d.ok} 项 · 注意 ${d.warn} 项 · 阻断 ${d.bad} 项` +
      ` <span class="muted small-note">${esc(d.note)} · ${esc(fmtTime(d.checked_at))}</span></p>` +
      d.items.map((i, idx) =>
        `<div class="diag-item" style="animation-delay:${idx * 35}ms">` +
        `<span class="diag-dot ${esc(i.level)}"></span><div class="diag-main">` +
        `<strong>${esc(i.name)}</strong><div>${esc(i.detail)}</div>` +
        (i.fix ? `<div class="muted small-note">修复：${esc(i.fix)}</div>` : "") +
        `</div>` +
        (i.view && i.level !== "ok"
          ? `<button class="btn btn-small" data-diag-goto="${esc(i.view)}" data-diag-tab="${esc(i.ops_tab || "")}">去处理</button>`
          : "") +
        "</div>").join("");
    $$("[data-diag-goto]", box).forEach((b) =>
      b.addEventListener("click", () => {
        showView(b.dataset.diagGoto);
        if (b.dataset.diagTab) switchOpsTab(b.dataset.diagTab);
      }));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">诊断失败：' +
      esc(fmtValue(err.message)) + "</div>";
  } finally { setBusy(btn, false); }
}

async function loadOnboarding() {
  const box = $("#onboarding-result");
  try {
    const d = await api("GET", "/api/operations/onboarding");
    box.innerHTML =
      `<p><strong>${d.complete ? "向导已完成" : "完成 " + d.done + "/" + d.total}</strong>` +
      ` <span class="muted small-note">${esc(d.note)}</span></p>` +
      `<div class="health-bar"><div style="width:${Math.round(d.done / d.total * 100)}%"></div></div>` +
      d.steps.map((s, i) =>
        `<div class="onboard-step ${s.done ? "done" : ""}">` +
        `<span class="onboard-no">${s.done ? "✓" : i + 1}</span>` +
        `<div class="diag-main"><strong>${esc(s.title)}</strong>` +
        ` <span class="muted small-note">约 ${s.minutes} 分钟</span>` +
        `<div class="muted">${esc(s.detail)}</div></div>` +
        (s.done ? '<span class="tag tag-ok">已完成</span>'
          : `<button class="btn btn-small btn-primary" data-onboard-goto="${esc(s.view)}" data-onboard-tab="${esc(s.ops_tab || "")}">去完成</button>`) +
        "</div>").join("");
    $$("[data-onboard-goto]", box).forEach((b) =>
      b.addEventListener("click", () => {
        showView(b.dataset.onboardGoto);
        if (b.dataset.onboardTab) switchOpsTab(b.dataset.onboardTab);
      }));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">向导加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}

async function loadCosts() {
  const box = $("#costs-result");
  const days = ($("#costs-days") || {}).value || "7";
  try {
    const d = await api("GET", "/api/operations/costs?days=" + days);
    const maxDay = Math.max(0.01, ...d.by_date.map((x) => x.cost_cny));
    const table = (head, rows) => rows.length
      ? `<div class="table-wrap"><table><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table></div>`
      : '<p class="empty">暂无记账。</p>';
    box.innerHTML =
      `<div class="stat-grid">
        <div class="stat"><div class="stat-label">区间总成本</div><div class="stat-value">${esc(fmtMoney(d.total_cny))}</div><div class="stat-note">近 ${d.days} 天真实记账</div></div>
        <div class="stat"><div class="stat-label">今日免费层成本</div><div class="stat-value">${esc(fmtMoney(d.pool_today.free_cost_cny))}</div><div class="stat-note">模型池本机记账</div></div>
        <div class="stat"><div class="stat-label">今日主力成本</div><div class="stat-value">${esc(fmtMoney(d.pool_today.main_cost_cny))}</div><div class="stat-note">敏感任务只走主力</div></div>
        <div class="stat"><div class="stat-label">未知成本</div><div class="stat-value">${d.unknown_count}</div><div class="stat-note">无 usage 单独计数，不冒充 0</div></div>
      </div>
      <h3>每日成本</h3>
      <div class="cost-bars">${d.by_date.map((x) =>
        `<div class="cost-bar" title="${esc(x.date)} ${esc(fmtMoney(x.cost_cny))}">` +
        `<div class="cost-bar-fill" style="height:${Math.max(3, x.cost_cny / maxDay * 88)}px"></div>` +
        `<span>${esc(x.date.slice(5))}</span></div>`).join("")}</div>
      <div class="grid-2">
        <div><h3>按业务线</h3>${table(["业务线", "区间成本", "今日/预算"],
          d.by_line.map((l) => `<tr><td>${esc(l.name)}</td><td>${esc(fmtMoney(l.cost_cny))}</td><td>${esc(fmtMoney(l.spent_today_cny))} / ${esc(fmtMoney(l.budget_daily_cny))}</td></tr>`))}</div>
        <div><h3>按岗位</h3>${table(["岗位", "区间成本"],
          d.by_role.map((r) => `<tr><td>${esc(ROLE_NAMES[r.role] || r.role)}</td><td>${esc(fmtMoney(r.cost_cny))}</td></tr>`))}
        <h3>按模型</h3>${table(["模型", "区间成本"],
          d.by_model.map((m) => `<tr><td class="mono">${esc(m.model)}</td><td>${esc(fmtMoney(m.cost_cny))}</td></tr>`))}</div>
      </div>
      <h3>模型池额度（今日）</h3>
      ${d.pool_entries.length ? table(["名称", "类型", "今日用量", "剩余估算"],
        d.pool_entries.map((e) => `<tr><td>${esc(e.name)}${e.enabled ? "" : "（停用）"}</td>` +
          `<td>${e.kind === "main" ? "主力" : e.kind === "free" ? "免费" : "备用"}</td>` +
          `<td>${e.usage_today.requests} 次 / ${e.usage_today.tokens} token / ${esc(fmtMoney(e.usage_today.cost_cny))}</td>` +
          `<td>${e.remaining_requests_est == null ? "以控制台为准" : "约 " + e.remaining_requests_est + " 次"}</td></tr>`))
        : '<p class="empty">模型池暂无条目。去「模型池」按免费清单注册。</p>'}
      <p class="muted small-note">${esc(d.note)}</p>`;
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">成本加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}

const RESULT_KIND_LABEL = { document: "文档", table: "表格", image: "图片",
  video: "视频", audio: "音频", pdf: "PDF", other: "文件" };
async function loadResults() {
  const box = $("#results-list");
  try {
    const d = await api("GET", "/api/operations/results");
    resultsData = d.items || [];
    box.innerHTML = resultsData.length ? resultsData.map((r, i) =>
      `<button class="result-item" data-result-idx="${i}">` +
      `<span class="result-kind">${esc(RESULT_KIND_LABEL[r.kind] || "文件")}</span>` +
      `<span class="diag-main"><strong>${esc(r.name)}</strong>` +
      `<div class="muted small-note">${esc(r.line_name)} · ${esc(r.task_title)} · ${esc(fmtSize(r.size))} · ${esc(fmtTime(r.modified_at))}</div></span></button>`).join("")
      : '<p class="empty">暂无结果文件。任务产出后这里自动出现。</p>';
    $$("[data-result-idx]", box).forEach((b) =>
      b.addEventListener("click", () => previewResult(Number(b.dataset.resultIdx))));
    if (resultsData.length) previewResult(0);
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">结果加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}
async function previewResult(idx) {
  const r = resultsData[idx];
  const box = $("#results-preview");
  if (!r || !box) return;
  $$("[data-result-idx]").forEach((b) =>
    b.classList.toggle("selected", Number(b.dataset.resultIdx) === idx));
  const url = "/api/operations/results/file?line_id=" +
    encodeURIComponent(r.line_id) + "&task_id=" + encodeURIComponent(r.task_id) +
    "&name=" + encodeURIComponent(r.name);
  const head = `<div class="oip-task-head"><strong>${esc(r.name)}</strong>` +
    downloadButtonHtml(url, "下载", r.name) + "</div>" +
    `<p class="muted small-note">${esc(r.line_name)} · ${esc(r.task_title)} · ${esc(fmtSize(r.size))}</p>`;
  if (r.preview_text != null && (r.kind === "document" || r.kind === "table")) {
    if (r.name.toLowerCase().endsWith(".csv") ||
        r.name.toLowerCase().endsWith(".tsv")) {
      const sep = r.name.toLowerCase().endsWith(".tsv") ? "\t" : ",";
      const rows = r.preview_text.trim().split(/\r?\n/).slice(0, 60)
        .map((line) => line.split(sep));
      box.innerHTML = head + '<div class="table-wrap"><table>' +
        rows.map((row, ri) => "<tr>" + row.map((c) =>
          ri === 0 ? `<th>${esc(c)}</th>` : `<td>${esc(c)}</td>`).join("") +
          "</tr>").join("") + "</table></div>" +
        (r.preview_truncated ? '<p class="muted small-note">预览已截断，下载看全文。</p>' : "");
    } else {
      box.innerHTML = head + "<pre>" + esc(r.preview_text) + "</pre>" +
        (r.preview_truncated ? '<p class="muted small-note">预览已截断，下载看全文。</p>' : "");
    }
    return;
  }
  if (["image", "video", "audio", "pdf"].includes(r.kind)) {
    box.innerHTML = head + '<p class="empty">正在加载预览…</p>';
    try {
      const headers = {};
      const token = mlaToken();
      if (token) headers["X-MLA-Token"] = token;
      const resp = await fetch(url, { headers });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      const blob = await resp.blob();
      if (resultsObjectUrl) URL.revokeObjectURL(resultsObjectUrl);
      resultsObjectUrl = URL.createObjectURL(blob);
      const media = r.kind === "image"
        ? `<img src="${resultsObjectUrl}" alt="${esc(r.name)}">`
        : r.kind === "video"
          ? `<video src="${resultsObjectUrl}" controls></video>`
          : r.kind === "audio"
            ? `<audio src="${resultsObjectUrl}" controls></audio>`
            : `<iframe src="${resultsObjectUrl}" title="${esc(r.name)}"></iframe>`;
      box.innerHTML = head + media;
    } catch (err) {
      box.innerHTML = head + '<div class="result-box result-bad">预览加载失败：' +
        esc(fmtValue(err.message)) + "。可点下载打开。</div>";
    }
    return;
  }
  box.innerHTML = head + '<p class="empty">该格式不在软件内预览，点「下载」用本机软件打开。</p>';
}

async function loadSchedules() {
  const box = $("#schedules-result");
  try {
    const d = await api("GET", "/api/operations/schedules");
    const items = d.schedules || [];
    const week = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"];
    box.innerHTML = items.length ? items.map((s) =>
      `<div class="diag-item"><div class="diag-main"><strong>${esc(s.title)}</strong>` +
      ` <span class="tag ${s.enabled ? "tag-ok" : "tag-gray"}">${s.enabled ? "已启用" : "已停用"}</span>` +
      `<div class="muted small-note">${esc(s.line_name)} · ${s.freq === "daily" ? "每日" : "每" + week[s.weekday]} ${esc(s.at_time)}` +
      ` · 岗位 ${esc(ROLE_NAMES[s.assignee_role] || s.assignee_role || "总控分配")}` +
      ` · 下次 ${esc(fmtTime(s.next_run))} · 已派 ${s.run_count || 0} 次</div></div>` +
      `<button class="btn btn-small" data-sched-run="${esc(s.id)}">立即派活</button>` +
      `<button class="btn btn-small" data-sched-toggle="${esc(s.id)}">${s.enabled ? "停用" : "启用"}</button>` +
      `<button class="btn btn-small btn-danger-outline" data-sched-del="${esc(s.id)}">删除</button></div>`).join("")
      : '<p class="empty">暂无定时任务。用上方表单建第一个，如每日 09:00 整理台账。</p>';
    $$("[data-sched-run]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        try {
          const r = await api("POST",
            "/api/operations/schedules/" + encodeURIComponent(b.dataset.schedRun) + "/run", {});
          toast("已派活：" + r.task.title + "。" + r.note);
          loadSchedules();
        } catch (err) { handleError(err, "立即派活失败"); }
      }));
    $$("[data-sched-toggle]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        const s = items.find((x) => x.id === b.dataset.schedToggle);
        if (!s) return;
        try {
          await api("POST", "/api/operations/schedules",
            { ...s, enabled: !s.enabled });
          loadSchedules();
        } catch (err) { handleError(err, "切换定时任务失败"); }
      }));
    $$("[data-sched-del]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm("删除这个定时任务？已派出的任务不受影响。")) return;
        try {
          await api("DELETE", "/api/operations/schedules/" +
            encodeURIComponent(b.dataset.schedDel));
          loadSchedules();
        } catch (err) { handleError(err, "删除定时任务失败"); }
      }));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">定时任务加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}

async function loadBackup() {
  const box = $("#backup-result");
  try {
    const d = await api("GET", "/api/operations/backup");
    const daysEl = $("#backup-reminder-days");
    if (daysEl) daysEl.value = d.reminder_days;
    box.innerHTML =
      `<p>${d.reminder_due ? '<span class="tag tag-warn">该备份了</span> ' : '<span class="tag tag-ok">备份正常</span> '}` +
      `${esc(d.detail)}。${esc(d.note)}。</p>` +
      (d.backups.length ? d.backups.map((b) =>
        `<div class="diag-item"><div class="diag-main"><strong class="mono">${esc(b.name)}</strong>` +
        `<div class="muted small-note">${esc(fmtTime(b.created_at))} · ${esc(fmtSize(b.size))}</div></div>` +
        `<button class="btn btn-small" data-backup-restore="${esc(b.name)}">一键恢复（导入新线）</button></div>`).join("")
        : '<p class="empty">尚无备份。点「立即备份」做第一份。</p>');
    $$("[data-backup-restore]", box).forEach((b) =>
      b.addEventListener("click", async () => {
        if (!confirm("恢复备份 " + b.dataset.backupRestore +
            "？将导入为新线，不覆盖现有数据；不含 Key，恢复后需重新填 Key。")) return;
        try {
          const r = await api("POST", "/api/operations/backup/restore",
            { name: b.dataset.backupRestore, confirm: true });
          toast("恢复完成：导入 " + r.count + " 条线。" + (r.note || ""));
          loadLines(); loadOffice();
        } catch (err) { handleError(err, "恢复备份失败"); }
      }));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">备份状态加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}

async function loadHealth() {
  const box = $("#health-result");
  try {
    const d = await api("GET", "/api/operations/health");
    box.innerHTML = d.lines.length
      ? `<p>平均健康度 <strong>${esc(d.avg_score)}</strong> 分 · 风险线 ${d.risk_count} 条</p>` +
        '<div class="health-grid">' + d.lines.map((h, i) =>
          `<div class="health-card" style="animation-delay:${i * 60}ms">` +
          `<div class="oip-task-head"><strong>${esc(h.name)}</strong>` +
          `<span class="tag ${h.level === "健康" ? "tag-ok" : h.level === "关注" ? "tag-warn" : "tag-bad"}">${esc(h.level)}</span></div>` +
          `<div class="health-ring" style="margin-top:10px"><div class="health-score">${h.score}</div>` +
          `<div class="muted small-note">今日 ${esc(fmtMoney(h.spent_today_cny))} / ${esc(fmtMoney(h.budget_daily_cny))}` +
          `${h.avg_quality != null ? " · 质量均分 " + h.avg_quality : ""}</div></div>` +
          `<div class="health-bar ${healthBarClass(h.score)}"><div style="width:${h.score}%"></div></div>` +
          `<div class="muted small-note">${esc(h.reasons.join("；"))}</div>` +
          `<div class="form-actions"><button class="btn btn-small" data-health-open="${esc(h.line_id)}">进入该线</button></div></div>`).join("") + "</div>"
      : '<p class="empty">尚无业务线。先建线，健康度自动生成。</p>';
    $$("[data-health-open]", box).forEach((b) =>
      b.addEventListener("click", () => openLine(b.dataset.healthOpen)));
  } catch (err) {
    box.innerHTML = '<div class="result-box result-bad">健康度加载失败：' +
      esc(fmtValue(err.message)) + "</div>";
  }
}

document.addEventListener("DOMContentLoaded", () => {
  $$("[data-ops-tab]").forEach((b) =>
    b.addEventListener("click", () => switchOpsTab(b.dataset.opsTab)));
  const diag = $("#btn-diagnostics-run");
  if (diag) diag.addEventListener("click", runDiagnostics);
  const dismiss = $("#btn-onboarding-dismiss");
  if (dismiss) dismiss.addEventListener("click", async () => {
    try {
      await api("POST", "/api/operations/onboarding", { dismissed: true });
      toast("已关闭向导提醒；运营中心里随时可继续。");
      loadOnboarding(); loadOffice();
    } catch (err) { handleError(err, "关闭提醒失败"); }
  });
  const costsDays = $("#costs-days");
  if (costsDays) costsDays.addEventListener("change", loadCosts);
  const costsRefresh = $("#btn-costs-refresh");
  if (costsRefresh) costsRefresh.addEventListener("click", loadCosts);
  const resultsRefresh = $("#btn-results-refresh");
  if (resultsRefresh) resultsRefresh.addEventListener("click", loadResults);
  const healthRefresh = $("#btn-health-refresh");
  if (healthRefresh) healthRefresh.addEventListener("click", loadHealth);
  const tasksRefresh = $("#btn-tasks-refresh");
  if (tasksRefresh) tasksRefresh.addEventListener("click", loadTasksOverview);
  const tasksFilter = $("#tasks-filter");
  if (tasksFilter) tasksFilter.addEventListener("change", loadTasksOverview);
  const tasksDispatch = $("#btn-tasks-dispatch");
  if (tasksDispatch) tasksDispatch.addEventListener("click", () =>
    openDispatch(office.lineId || state.currentLineId, ""));
  const form = $("#form-schedule");
  if (form) form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = form.elements;
    try {
      await api("POST", "/api/operations/schedules", {
        line_id: f.line_id.value, title: f.title.value,
        goal: f.goal.value, assignee_role: f.assignee_role.value,
        freq: f.freq.value, weekday: Number(f.weekday.value),
        at_time: f.at_time.value, deliverable: f.deliverable.value,
        enabled: true,
      });
      toast("定时任务已保存，到点自动派活。");
      form.reset();
      if (f.at_time) f.at_time.value = "09:00";
      loadSchedules(); loadLines();
    } catch (err) { handleError(err, "保存定时任务失败"); }
  });
  const backupCreate = $("#btn-backup-create");
  if (backupCreate) backupCreate.addEventListener("click", async () => {
    setBusy(backupCreate, true, "备份中…");
    try {
      const r = await api("POST", "/api/operations/backup", {});
      toast("备份完成：" + r.created + "（不含 Key）");
      loadBackup();
    } catch (err) { handleError(err, "备份失败"); }
    finally { setBusy(backupCreate, false); }
  });
  const backupSettings = $("#btn-backup-settings");
  if (backupSettings) backupSettings.addEventListener("click", async () => {
    try {
      await api("POST", "/api/operations/backup/settings",
        { reminder_days: Number($("#backup-reminder-days").value) });
      toast("备份提醒周期已保存。");
      loadBackup();
    } catch (err) { handleError(err, "保存提醒周期失败"); }
  });
});

/* ---------- GitHub 全自动更新 ---------- */
let updatePollTimer = null;
function renderUpdateJob(job) {
  const wrap = $("#update-progress-wrap"), bar = $("#update-progress-bar"),
    text = $("#update-progress-text");
  if (!wrap || !job) return;
  const active = ["checking", "downloading", "verifying"].includes(job.status);
  wrap.hidden = !(active || ["restart_required", "hot_ready"].includes(job.status));
  if (bar) bar.style.width = (job.percent || 0) + "%";
  if (text) text.textContent = job.error ? ("更新失败：" + job.error)
    : [job.stage, job.message].filter(Boolean).join(" · ");
  renderAutoUpdateStrip(null, job);
}
let autoUpdateDismissed = "";
function renderAutoUpdateStrip(data, job) {
  const strip = $("#auto-update-strip");
  if (!strip) return;
  const pending = data && data.pending;
  const active = job && ["checking", "downloading", "verifying"].includes(job.status);
  const ready = pending || (job && ["restart_required", "hot_ready"].includes(job.status));
  const tier = (pending && pending.tier) || (job && job.tier) || "B";
  const hotReady = ready && tier === "A";
  const auth = data && data.auto && data.auto.auth_required;
  const failed = !ready && data && data.last_result && !data.last_result.ok
    && data.last_result.message;
  const key = ready ? ("ready:" + ((pending && pending.version) || job.version || ""))
    : failed ? ("failed:" + (data.last_result.at || "")) : auth ? "auth" : active ? "active" : "";
  const topRestart = $("#btn-top-update-restart");
  if (topRestart) {
    topRestart.hidden = !ready;
    topRestart.textContent = hotReady ? "不关窗口热升级" : "立即重启更新";
    topRestart.dataset.hot = hotReady ? "1" : "";
  }
  if (!key || key === autoUpdateDismissed) { strip.hidden = true; return; }
  strip.hidden = false;
  const title = $("#auto-update-title"), msg = $("#auto-update-message");
  const restart = $("#btn-auto-update-restart");
  const wrap = $("#auto-update-progress-wrap"), bar = $("#auto-update-progress-bar");
  if (ready) {
    title.textContent = hotReady
      ? "小更新已准备好，可不关窗口热升级"
      : "新版已准备好，需重开一次完成更新";
    msg.textContent = ((data && data.summary && data.summary.message) ||
      (job && job.message) ||
      (((pending && pending.version) || (job && job.version) || "") +
      " 已自动下载校验完成")) +
      (hotReady
        ? " 点右侧按钮即可：窗口不关，后端短暂重启后界面自动刷新；失败自动回滚，数据与知识库保留。"
        : " 这一版含桌面程序变更，需重开一次：点右侧按钮自动重启完成，或下次打开自动完成；数据与知识库保留。之后的小更新可热升级。");
    if (restart) {
      restart.hidden = false;
      restart.textContent = hotReady ? "不关窗口热升级" : "立即重启更新";
      restart.dataset.hot = hotReady ? "1" : "";
    }
    if (wrap) wrap.hidden = true;
  } else if (failed) {
    title.textContent = "上次更新未完成";
    msg.textContent = data.last_result.message +
      "。资料与知识库保留；也可完整解压新版覆盖软件文件夹（保留 data 与 knowledge）。";
    if (restart) restart.hidden = true;
    if (wrap) wrap.hidden = true;
  } else if (auth) {
    title.textContent = "自动更新需要授权一次";
    msg.textContent = "私有仓库按设置里四步创建只读 Token 保存，之后全自动，不用再手动。";
    if (restart) restart.hidden = true;
    if (wrap) wrap.hidden = true;
  } else {
    title.textContent = "正在自动更新";
    msg.textContent = [job.stage, job.message].filter(Boolean).join(" · ");
    if (restart) restart.hidden = true;
    if (wrap) wrap.hidden = false;
    if (bar) bar.style.width = (job.percent || 0) + "%";
  }
  strip.dataset.key = key;
}
async function loadUpdateStatus() {
  try {
    const data = await api("GET", "/api/update/status");
    const repo = $("#update-repo");
    if (repo && data.config) repo.value = data.config.repo || "";
    const autoBox = $("#update-auto");
    if (autoBox && data.config) autoBox.checked = data.config.auto_update !== false;
    const guide = $("#update-token-guide");
    if (guide) guide.classList.toggle("token-guide-alert",
      !!(data.auto && data.auto.auth_required));
    const statsLine = $("#update-stats-line");
    if (statsLine && data.stats) {
      statsLine.textContent = data.stats.success_rate_label +
        (data.stats.hot_successes
          ? `，其中热升级成功 ${data.stats.hot_successes} 次` : "") +
        (data.stats.last_version
          ? `；最近一次更新到 ${data.stats.last_version}` : "");
    }
    renderUpdateJob(data.job);
    renderAutoUpdateStrip(data, data.job);
    if (data.pending) {
      // 只保留顶部一条横幅（含按钮），设置区不再重复同一提示。
      const rb = $("#update-result"); if (rb) rb.innerHTML = "";
    } else if (data.last_check) {
      renderUpdateCheck(data.last_check);
    }
    return data;
  } catch (e) { return null; }
}
function renderUpdateCheck(d) {
  const btn = $("#btn-update-install");
  if (btn) btn.hidden = !(d.has_update && d.can_install);
  resultBox($("#update-result"), true,
    "<strong>当前 " + esc(d.current_version) + "，最新 " +
    esc(d.latest_version) + "</strong>" +
    (d.has_update ? "，有新版本。" : "，已经是最新。") +
    (d.asset_name ? "<br>更新包：" + esc(d.asset_name) : "") +
    (d.install_blocker ? "<br>" + esc(d.install_blocker) : "") +
    (d.notes ? "<br><span class=\"muted\">" +
      esc(String(d.notes).slice(0, 600)) + "</span>" : ""));
}
let updateCenterBound = false;
function bindUpdateCenter() {
  if (updateCenterBound) return; // 防重复绑定导致多次请求/定时器叠加
  updateCenterBound = true;
  const save = $("#btn-update-save"), check = $("#btn-update-check"),
    install = $("#btn-update-install"), top = $("#btn-check-update");
  if (top) top.addEventListener("click", async () => {
    showView("setup");
    const card = $("#about-settings");
    if (card) { card.open = true; card.scrollIntoView({behavior: "smooth"}); }
    await loadUpdateStatus();
    if ($("#update-repo") && $("#update-repo").value.trim() && check) check.click();
  });
  if (save) save.addEventListener("click", async () => {
    try {
      await api("POST", "/api/update/config", {
        repo: $("#update-repo").value.trim(),
        auto_update: !$("#update-auto") || $("#update-auto").checked,
        token: $("#update-token").value.trim()});
      $("#update-token").value = "";
      toast("GitHub 仓库已保存。");
    } catch (e) { toast("保存失败：" + fmtValue(e.message)); }
  });
  if (check) check.addEventListener("click", async () => {
    check.disabled = true;
    try {
      await api("POST", "/api/update/config", {
        repo: $("#update-repo").value.trim(),
        auto_update: !$("#update-auto") || $("#update-auto").checked,
        token: $("#update-token").value.trim()});
      $("#update-token").value = "";
      renderUpdateCheck(await api("POST", "/api/update/check", {}));
    } catch (e) {
      resultBox($("#update-result"), false,
        "<strong>检查更新失败：</strong>" + esc(fmtValue(e.message)));
    } finally { check.disabled = false; }
  });
  if (install) install.addEventListener("click", async () => {
    if (!confirm("下载新版本并准备更新？小更新可不关窗口热升级，含桌面程序变更的需重开一次，横幅会说明；数据与知识库保留。")) return;
    install.disabled = true;
    try {
      renderUpdateJob(await api("POST", "/api/update/install", {confirm: true}));
      clearInterval(updatePollTimer);
      updatePollTimer = setInterval(async () => {
        const data = await loadUpdateStatus();
        const st = data && data.job && data.job.status;
        if (!["checking", "downloading", "verifying"].includes(st)) {
          clearInterval(updatePollTimer); install.disabled = false;
        }
      }, 800);
    } catch (e) { toast("更新失败：" + fmtValue(e.message)); install.disabled = false; }
  });
  const tokenLink = $("#btn-update-token-link");
  if (tokenLink) tokenLink.addEventListener("click", () => {
    window.open("https://github.com/settings/personal-access-tokens/new?name=smart-office-agent-update", "_blank", "noopener");
  });
  const autoBox = $("#update-auto");
  if (autoBox) autoBox.addEventListener("change", async () => {
    try {
      await api("POST", "/api/update/config", {
        repo: $("#update-repo").value.trim(),
        auto_update: autoBox.checked});
      toast(autoBox.checked ? "自动更新已开：以后不用手动。"
        : "自动更新已关：只在点检查更新时查。");
    } catch (e) { toast("保存失败：" + fmtValue(e.message)); }
  });
  const restartBtns = [$("#btn-auto-update-restart"),
    $("#btn-top-update-restart")].filter(Boolean);
  restartBtns.forEach((restartBtn) => restartBtn.addEventListener("click", async () => {
    const hot = restartBtn.dataset.hot === "1";
    // 即时反馈：按钮变状态文案 + 横幅提示，绝不点了像没反应。
    restartBtns.forEach((b) => {
      b.disabled = true;
      if (!b.dataset.oldText) b.dataset.oldText = b.textContent;
      b.textContent = hot ? "正在热升级…" : "正在重启更新…";
    });
    const stripMsg = $("#auto-update-message");
    if (stripMsg) stripMsg.textContent = hot
      ? "正在热升级：窗口不关，后端短暂重启后界面自动刷新，数据与知识库保留…"
      : "正在重启并自动更新，窗口马上会关掉重开，数据与知识库保留…";
    toast(hot ? "正在热升级（不关窗口）…" : "正在重启并自动更新…");
    try {
      const r = await api("POST",
        hot ? "/api/update/hot-apply" : "/api/update/restart", {},
        {timeoutMs: 10000});
      toast(r.message || "正在重启自动更新…");
      if (stripMsg) stripMsg.textContent = r.message ||
        "正在重启并自动更新…";
      // 10 秒后还没完成：白话兜底并恢复按钮（热升级界面会自动刷新，
      // 若没刷新多半是旧启动器不认热升级，重启一次即可）。
      setTimeout(() => {
        restartBtns.forEach((b) => {
          b.disabled = false;
          b.textContent = hot ? "再试一次热升级" : "再试一次重启更新";
        });
        const m = hot
          ? "界面还没自动刷新：请关闭软件窗口再重新打开，这次更新会在启动时自动完成，数据与知识库保留。"
          : "窗口还没重开：请直接关闭软件窗口再重新打开，" +
            "下次启动会自动完成更新，数据与知识库保留。";
        if (stripMsg) stripMsg.textContent = m;
        showBanner(m, "warn");
        toast(m);
      }, 10000);
    } catch (e) {
      const m = (hot ? "热升级未完成：" : "重启更新失败：") +
        fmtValue(e.message) +
        "。可直接关闭软件窗口再重新打开，下次启动会自动完成更新。";
      toast(m); showBanner(m, "warn");
      if (stripMsg) stripMsg.textContent = m;
      restartBtns.forEach((b) => {
        b.disabled = false;
        b.textContent = b.dataset.oldText || "立即重启更新";
      });
    }
  }));
  const laterBtn = $("#btn-auto-update-later");
  if (laterBtn) laterBtn.addEventListener("click", () => {
    const strip = $("#auto-update-strip");
    autoUpdateDismissed = (strip && strip.dataset.key) || "later";
    if (strip) strip.hidden = true;
    toast("好，下次启动自动完成更新。");
  });
  loadUpdateStatus();
  setInterval(loadUpdateStatus, 30000);
}
