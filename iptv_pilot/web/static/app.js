"use strict";

const appState = {
  channels: null,
  bookmarks: null,
  selectedChannel: null,
  channelSelectionInitialized: false,
  renderToken: 0,
  liveHls: null,
  liveVisibilityHandler: null,
  liveResumeOnVisible: false,
  liveConnectTimer: null,
  catchupHls: null,
  bufferProfileCache: null,
  modalStack: [],
  currentModalContext: null,
  inlinePlayer: null,
};

const routeMeta = {
  epg: ["节目单", "频道与节目单"],
  channels: ["频道管理", "管理频道"],
  sources: ["直播源", "管理直播线路"],
  subscriptions: ["我的订阅", "订阅规则"],
  watch: ["关注", "实时内容关注"],
  "watch-terms": ["专名词表", "系统设置"],
  "watch-storage": ["关注存储与状态", "系统设置"],
  recordings: ["录制与处理", "录制任务"],
  summaries: ["节目摘要", "智能摘要"],
  bookmarks: ["我的收藏", "收藏内容"],
  status: ["运行状态", "系统设置"],
  system: ["通用设置", "系统设置"],
};

const statusMeta = {
  queued: ["等待录制", "info"],
  cancelled: ["已取消", ""],
  recording: ["录制中", "danger"],
  completed: ["录制完成", "success"],
  asr_processing: ["转写中", "warning"],
  asr_done: ["转写完成", "success"],
  summarizing: ["摘要中", "warning"],
  summarized: ["处理完成", "success"],
  failed: ["录制失败", "danger"],
  asr_failed: ["转写失败", "danger"],
  summary_failed: ["摘要失败", "danger"],
};

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const esc = (value = "") => String(value)
  .replaceAll("&", "&amp;")
  .replaceAll("<", "&lt;")
  .replaceAll(">", "&gt;")
  .replaceAll('"', "&quot;")
  .replaceAll("'", "&#039;");

function localDateValue(date = new Date()) {
  const shifted = new Date(date.getTime() - date.getTimezoneOffset() * 60000);
  return shifted.toISOString().slice(0, 10);
}

function formatDateTime(value, options = {}) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
    hour12: false, ...options,
  }).format(date);
}

function formatTime(value) {
  return formatDateTime(value, { month: undefined, day: undefined });
}

function formatBytes(value) {
  if (!Number.isFinite(Number(value))) return "—";
  const bytes = Number(value);
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 ** 3) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
}

function shorten(value, length = 120) {
  const text = String(value || "").trim();
  return text.length > length ? `${text.slice(0, length)}…` : text;
}

function idOf(value) {
  return typeof value === "string" ? value : value?.$oid || "";
}

// ---全站 Hash 行动深链-------------------------------------------------------
function hashQuery() {
  return new URLSearchParams(location.hash.split("?")[1] || "");
}
function consumeHashParams(keys) {
  const raw = location.hash.replace(/^#/, "");
  const [path, qs] = raw.split("?");
  const params = new URLSearchParams(qs || "");
  let changed = false;
  for (const key of keys) if (params.has(key)) { params.delete(key); changed = true; }
  if (!changed) return;
  const rest = params.toString();
  history.replaceState(null, "", "#" + path + (rest ? "?" + rest : ""));
}
function navigateHash(target) {
  closeModal(true);
  if (location.hash === target) renderRoute();
  else location.hash = target;
}

// ---多动作实体行动芯片气泡菜单----------------------------------------------
function closeEntityActionMenu() {
  document.getElementById("entity-action-menu")?.remove();
  appState.entityMenuAnchor = null;
}
function openEntityActionMenu(anchor, entity) {
  closeEntityActionMenu();
  const q = encodeURIComponent(entity);
  const items = [
    ["summaries", "🔍 搜已录摘要", `#/summaries?q=${q}`],
    ["epg", "📺 搜 7 天节目单与回放", `#/epg?q=${q}`],
    ["watch", "👁 加入实时关注词", `#/watch?tab=rules&prefill_term=${q}`],
  ];
  if (appState.extensionPages?.qa) items.push(["qa", "💬 去知识库问答查证", `#/qa?q=${q}`]);
  const menu = document.createElement("div");
  menu.id = "entity-action-menu";
  menu.className = "entity-action-menu";
  menu.setAttribute("role", "menu");
  menu.innerHTML = `<div class="entity-action-head">${esc(entity)}</div>`
    + items.map(([key, label, target]) =>
      `<button type="button" class="entity-action-item" role="menuitem" data-entity-action="${key}" data-entity-target="${esc(target)}">${label}</button>`).join("");
  document.body.appendChild(menu);
  const rect = anchor.getBoundingClientRect();
  const mw = menu.offsetWidth, mh = menu.offsetHeight;
  let left = Math.min(rect.left, window.innerWidth - mw - 8);
  let top = rect.bottom + 6;
  if (top + mh > window.innerHeight - 8) top = Math.max(8, rect.top - mh - 6);
  menu.style.left = `${Math.max(8, left)}px`;
  menu.style.top = `${top}px`;
  appState.entityMenuAnchor = anchor;
}

function badge(status) {
  const [label, tone] = statusMeta[status] || [status || "未知", ""];
  return `<span class="badge ${tone}">${esc(label)}</span>`;
}

function channelCategory(channel) {
  if (channel.category) return channel.category;
  const name = `${channel.name || ""} ${channel.channel_id || ""}`.toLowerCase();
  if (/^(cctv|cgtn)/i.test(channel.channel_id || "")) return "央视频道";
  if (/(nhk|bbc|cna|al jazeera|france 24|arirang|cgtn)/i.test(name)) return "国际频道";
  if (name.includes("卫视")) return "卫视频道";
  return "地方与其他";
}

function channelMonogram(channel) {
  const value = channel.name || channel.channel_id || "TV";
  if (/^CCTV-/i.test(value)) return value.replace(/^CCTV-/i, "C");
  return value.slice(0, 2).toUpperCase();
}

function streamQualityLabel(quality) {
  if (!quality) return "";
  if (quality.valid === false) return " · 不可用";
  const parts = [];
  const ratio = Number(quality.download_ratio);
  const mbps = Number(quality.required_mbps);
  if (Number.isFinite(ratio)) parts.push(`占用 ${Math.round(ratio)}%`);
  if (Number.isFinite(mbps)) parts.push(`${mbps.toFixed(1)}Mbps`);
  if (quality.sustainable === false) parts.push("偏慢");
  return parts.length ? ` · ${parts.join(" · ")}` : "";
}

async function loadBufferProfile(force = false) {
  if (!appState.bufferProfileCache || force) {
    const data = await api("/api/settings/buffer");
    appState.bufferProfileCache = data.profiles[data.profile];
  }
  return appState.bufferProfileCache;
}

async function api(path, options = {}) {
  const headers = new Headers(options.headers || {});
  headers.set("Accept", "application/json");
  const token = sessionStorage.getItem("iptv_api_token");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  let body = options.body;
  if (body && typeof body !== "string") {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(body);
  }
  const response = await fetch(path, { ...options, headers, body });
  if (response.status === 204) return null;
  const type = response.headers.get("content-type") || "";
  const payload = type.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) {
    const message = typeof payload === "object" ? payload.detail : payload;
    const error = new Error(message || `请求失败 (${response.status})`);
    error.status = response.status;
    throw error;
  }
  return payload;
}

function toast(message, tone = "") {
  const node = document.createElement("div");
  node.className = `toast ${tone}`;
  node.textContent = message;
  $("#toast-region").append(node);
  setTimeout(() => node.remove(), 3600);
}

function cleanupModalMedia() {
  appState.liveDetailToken = null;
  if (appState.liveConnectTimer) {
    clearTimeout(appState.liveConnectTimer);
    appState.liveConnectTimer = null;
  }
  if (appState.liveVisibilityHandler) {
    document.removeEventListener("visibilitychange", appState.liveVisibilityHandler);
    appState.liveVisibilityHandler = null;
  }
  if (appState.liveHls) {
    appState.liveHls.destroy();
    appState.liveHls = null;
  }
  if (appState.recordingHls) {
    appState.recordingHls.destroy();
    appState.recordingHls = null;
  }
  if (appState.catchupHls) {
    appState.catchupHls.destroy();
    appState.catchupHls = null;
  }
  if (appState.inlinePlayer) {
    try { appState.inlinePlayer.destroy?.(); } catch {}
    appState.inlinePlayer = null;
  }
  appState.liveResumeOnVisible = false;
  const video = $("#modal video");
  if (video) {
    video.pause();
    video.removeAttribute("src");
    video.load();
  }
}

function syncModalBackButton() {
  const backBtn = $("#modal-back");
  if (backBtn) backBtn.hidden = !appState.modalStack.length;
}

function openModal(title, html, wide = false, options = {}) {
  const modal = $("#modal");
  if (options.preserveParent && !modal.hidden && appState.currentModalContext?.restore) {
    appState.modalStack.push({
      restore: appState.currentModalContext.restore,
      scrollTop: $("#modal-body").scrollTop || 0,
    });
  } else if (!options.preserveParent && !options.fromStack) {
    appState.modalStack = [];
  }
  cleanupModalMedia();
  appState.currentModalContext = options.context || null;
  $("#modal-title").textContent = title;
  $("#modal-body").innerHTML = html;
  $(".modal-panel", modal).classList.toggle("wide", wide);
  syncModalBackButton();
  modal.hidden = false;
  document.body.style.overflow = "hidden";
  requestAnimationFrame(() => $("button, input, select, textarea", $("#modal-body"))?.focus());
}

function closeModal(forceAll = false) {
  cleanupModalMedia();
  if (!forceAll && appState.modalStack.length > 0) {
    const previous = appState.modalStack.pop();
    appState.currentModalContext = null;
    syncModalBackButton();
    if (previous?.restore) {
      previous.restore(previous.scrollTop || 0);
      return;
    }
  }
  appState.modalStack = [];
  appState.currentModalContext = null;
  syncModalBackButton();
  $("#modal").hidden = true;
  $("#modal-body").innerHTML = "";
  document.body.style.overflow = "";
}

function loading() {
  $("#view").innerHTML = '<div class="page-loading"><span class="spinner"></span><p>正在读取 NAS 数据…</p></div>';
}

const pageDocuments = new Map();
const PAGE_VERSION = "7";

async function mountPage(name) {
  let parsed = pageDocuments.get(name);
  if (!parsed) {
    const response = await fetch(`/static/pages/${name}.html?v=${PAGE_VERSION}`);
    if (!response.ok) throw new Error(`页面片段加载失败 (${response.status})`);
    parsed = new DOMParser().parseFromString(await response.text(), "text/html");
    pageDocuments.set(name, parsed);
  }
  const view = $("#view");
  view.replaceChildren(...[...parsed.body.childNodes].map(node => document.importNode(node, true)));
  return view;
}

function renderError(error) {
  const authHint = error.status === 401
    ? '<p>API 已启用访问令牌。可在“通用设置”页保存本次浏览器会话令牌。</p>'
    : "";
  $("#view").innerHTML = `<div class="error-panel"><h2>页面加载失败</h2><p>${esc(error.message)}</p>${authHint}<button class="button secondary" id="retry-page">重试</button></div>`;
  $("#retry-page")?.addEventListener("click", () => renderRoute());
}

async function loadChannels(force = false) {
  if (!appState.channels || force) appState.channels = await api("/api/channels");
  return appState.channels;
}

async function loadBookmarks(force = false) {
  if (!appState.bookmarks || force) appState.bookmarks = await api("/api/bookmarks");
  return appState.bookmarks;
}

function bookmarkFor(type, itemId) {
  return (appState.bookmarks || []).find(item => item.item_type === type && idOf(item.item_id) === idOf(itemId));
}

async function toggleBookmark(type, itemId) {
  const existing=await api(`/api/bookmarks/lookup?item_type=${encodeURIComponent(type)}&item_id=${encodeURIComponent(itemId)}`);
  appState.bookmarks=(appState.bookmarks||[]).filter(m=>!(m.item_type===type&&idOf(m.item_id)===idOf(itemId)));
  if(existing){await api(`/api/bookmarks/${existing._id}`,{method:'DELETE'});toast('已取消收藏');}
  else{const mark=await api('/api/bookmarks',{method:'POST',body:{user:'default',item_type:type,item_id:itemId,note:''}});appState.bookmarks.push(mark);toast('已加入收藏');}
}

function channelOptions(channels, selected = "", allowEmpty = true) {
  const first = allowEmpty ? '<option value="">全部频道</option>' : "";
  return first + channels.map(channel => `<option value="${esc(channel.channel_id)}" ${channel.channel_id === selected ? "selected" : ""}>${esc(channel.name || channel.channel_id)}</option>`).join("");
}

function channelName(channelId) {
  const channel = (appState.channels || []).find(item => item.channel_id === channelId);
  return channel?.name || channelId;
}

function listState(kind) {
  appState.listPages ||= {};
  return appState.listPages[kind] ||= { q: '', channel: '', status: '', group: '', from: '', to: '', order: 'desc', cursor: '', history: [] };
}
async function loadLibrary(kind) {
  const state = listState(kind), token = appState.renderToken;
  const params = new URLSearchParams({ limit: 50, order: state.order });
  for (const key of ['q', 'channel', 'status', 'group', 'cursor']) if (state[key]) params.set(key, state[key]);
  for (const key of ['from', 'to']) if (state[key]) {
    const date = new Date(`${state[key]}T00:00:00`);
    if (key === 'to') date.setDate(date.getDate() + 1);
    params.set(key, date.toISOString());
  }
  const page = await api(`/api/library/${kind}?${params}`);
  if (token !== appState.renderToken) throw new Error('列表请求已过期');
  if (page.bookmarks) appState.bookmarks = page.bookmarks;
  return page;
}
function bindLibrary(kind, page) {
  const form = $('#library-filter'), state = listState(kind);
  form.onsubmit = event => {
    event.preventDefault(); const data = new FormData(form);
    for (const key of ['q','channel','status','group','from','to','order']) if (data.has(key)) state[key] = String(data.get(key)).trim();
    state.cursor=''; state.history=[]; renderRoute();
  };
  $('[data-list-reset]',form).onclick=()=>{ delete appState.listPages[kind]; renderRoute(); };
  $('[data-list-next]',form).onclick=()=>{ if(page.next_cursor){state.history.push(state.cursor);state.cursor=page.next_cursor;renderRoute();} };
  $('[data-list-prev]',form).onclick=()=>{ if(state.history.length){state.cursor=state.history.pop();renderRoute();} };
}

function cloneTemplate(root, name) {
  const template = $(`[data-template="${name}"]`, root);
  if (!template) throw new Error(`缺少页面模板 ${name}`);
  return template.content.cloneNode(true);
}

function setCol(node, name, value) {
  const element = $(`[data-col="${name}"]`, node);
  if (element && value !== undefined) element.textContent = value ?? "";
  return element;
}

function showEmpty(target, title, detail) {
  target.replaceChildren();
  const box = document.createElement("div");
  box.className = "empty-state compact";
  const heading = document.createElement("strong");
  heading.textContent = title;
  const paragraph = document.createElement("p");
  paragraph.textContent = detail;
  box.append(heading, paragraph);
  target.append(box);
}

function fillLibraryForm(kind, page) {
  const form = $("#library-filter");
  const state = listState(kind);
  for (const key of ["q", "channel", "status", "group", "from", "to", "order"]) {
    const field = form.elements.namedItem(key);
    if (field) field.value = state[key] || "";
  }
  const info = $("[data-field='page-info']", form);
  if (info) info.textContent = `本页 ${page.items.length} 项 · 第 ${state.history.length + 1} 页`;
  const previous = $("[data-list-prev]", form);
  const next = $("[data-list-next]", form);
  if (previous) previous.disabled = state.history.length === 0;
  if (next) next.disabled = !page.has_more;
}

async function openSubscriptionForm(existing = null, preset = {}) {
  const channels = await loadChannels();
  const value = { asr_enabled: true, live_asr_enabled: true, asr_model: "small", llm_enabled: true, push_enabled: true, auto_bookmark: false, post_roll_seconds: 180, capture_policy: "prefer_catchup", enabled: true, ...preset, ...(existing || {}) };
  const type = value.match_type || "keyword";
  const weekdays = value.time_rule?.weekdays
    || (value.time_rule?.weekday === undefined || value.time_rule?.weekday === null ? [] : [value.time_rule.weekday]);
  openModal(existing ? "编辑订阅" : "新建订阅", `
    <form id="subscription-form" class="form-grid">
      <label class="field wide"><span>订阅名称</span><input class="input" name="name" required maxlength="100" value="${esc(value.name || "")}" placeholder="例如：新闻联播"></label>
      <label class="field"><span>匹配方式</span><select class="select" name="match_type" id="subscription-type"><option value="keyword" ${type === "keyword" ? "selected" : ""}>关键词</option><option value="channel_time" ${type === "channel_time" ? "selected" : ""}>EPG 时刻匹配（依赖节目单）</option><option value="channel_schedule" ${type === "channel_schedule" ? "selected" : ""}>独立时段（无需节目单）</option></select></label>
      <label class="field"><span>频道</span><select class="select" name="channel_id" id="subscription-channel">${channelOptions(channels, value.channel_id || "", type === "keyword")}</select></label>
      <label class="field wide keyword-field"><span>节目关键词</span><input class="input" name="keyword" value="${esc(value.keyword || "")}" placeholder="节目标题或简介中的关键词"></label>
      <div class="wide time-fields">
        <div class="form-grid">
          <label class="field"><span>播出时间</span><input class="input" type="time" name="rule_time" value="${esc(value.time_rule?.time || "20:00")}"></label>
          <label class="field" data-epg-only><span>容差（分钟）</span><input class="input" type="number" name="tolerance_min" min="0" max="180" value="${esc(value.time_rule?.tolerance_min ?? 5)}"></label>
          <label class="field"><span>规则时区（IANA）</span><input class="input" name="rule_timezone" value="${esc(value.time_rule?.timezone || 'Asia/Shanghai')}" placeholder="例如 Europe/London"></label>
          <label class="field" data-schedule-only><span>录制时长（分钟，含节目本身）</span><input class="input" type="number" name="duration_min" min="1" max="720" value="${Number(value.time_rule?.duration_sec || 3600)/60}"></label>
          <div class="field wide"><span>星期</span><div class="checks">${["一","二","三","四","五","六","日"].map((label, day) => `<label class="check"><input type="checkbox" name="weekday" value="${day}" ${weekdays.includes(day) ? "checked" : ""}>周${label}</label>`).join("")}</div></div>
        </div>
      </div>
      <label class="field"><span>ASR 模型</span><select class="select" name="asr_model">${["tiny","base","small","medium"].map(model => `<option ${value.asr_model === model ? "selected" : ""}>${model}</option>`).join("")}</select></label>
      <label class="field"><span>录制缓冲（片尾）</span><select class="select" name="post_roll_seconds">${[["60","1 分钟"],["180","3 分钟（默认）"],["300","5 分钟"],["600","10 分钟"]].map(([sec, label]) => `<option value="${sec}" ${Number(value.post_roll_seconds || 180) === Number(sec) ? "selected" : ""}>${label}</option>`).join("")}</select></label>
      <label class="field"><span>采集策略</span><select class="select" name="capture_policy"><option value="prefer_catchup" ${(value.capture_policy || "prefer_catchup") === "prefer_catchup" ? "selected" : ""}>优先回放极速采集（默认）</option><option value="live_only" ${value.capture_policy === "live_only" ? "selected" : ""}>仅实时直播录制</option></select></label>
      <div class="field"><span>自动处理</span><div class="checks"><label class="check"><input type="checkbox" name="asr_enabled" ${value.asr_enabled ? "checked" : ""}>转写</label><label class="check"><input type="checkbox" name="live_asr_enabled" ${value.live_asr_enabled ? "checked" : ""}>录制时转写</label><label class="check"><input type="checkbox" name="llm_enabled" ${value.llm_enabled ? "checked" : ""}>摘要</label><label class="check"><input type="checkbox" name="push_enabled" ${value.push_enabled ? "checked" : ""}>邮件</label><label class="check"><input type="checkbox" name="auto_bookmark" ${value.auto_bookmark ? "checked" : ""}>自动收藏摘要</label></div></div>
      <div class="wide" id="subscription-preview"></div><div class="modal-actions wide"><button class="button secondary" type="button" id="preview-subscription">预览未来 7 天</button><button class="button secondary" data-close-modal type="button">取消</button><button class="button" type="submit">${existing ? "保存修改" : "创建订阅"}</button></div>
    </form>`);
  const form = $("#subscription-form");
  const syncFields = () => {
    const keyword = $("#subscription-type").value === "keyword";
    $$(".keyword-field", form).forEach(node => node.hidden = !keyword);
    $$(".time-fields", form).forEach(node => node.hidden = keyword);
    $('#subscription-channel').required = !keyword;
    $('[name=rule_time]',form).required = !keyword;
    $('[data-epg-only]',form).hidden = $('#subscription-type').value !== 'channel_time';
    $('[data-schedule-only]',form).hidden = $('#subscription-type').value !== 'channel_schedule';
    $('[name=duration_min]',form).disabled = $('#subscription-type').value !== 'channel_schedule';
  };
  $("#subscription-type").addEventListener("change", syncFields);
  syncFields();
  const buildBody = () => {
    const data = new FormData(form);
    const matchType = data.get("match_type");
    const body = {
      name: data.get("name").trim(), match_type: matchType,
      keyword: matchType === "keyword" ? data.get("keyword").trim() : null,
      channel_id: data.get("channel_id") || null,
      time_rule: matchType !== "keyword" ? {
        weekdays: data.getAll("weekday").map(Number), time: data.get("rule_time"),
        tolerance_min: Number(data.get("tolerance_min")), timezone: data.get("rule_timezone").trim(),
        ...(matchType === "channel_schedule" ? {duration_sec: Math.round(Number(data.get("duration_min"))*60)} : {}),
      } : null,
      asr_enabled: data.has("asr_enabled"), live_asr_enabled: data.has("live_asr_enabled"), asr_model: data.get("asr_model"),
      llm_enabled: data.has("llm_enabled"), push_enabled: data.has("push_enabled"),
      auto_bookmark: data.has("auto_bookmark"), post_roll_seconds: Number(data.get("post_roll_seconds")),
      capture_policy: data.get("capture_policy") || "prefer_catchup",
      enabled: existing ? Boolean(existing.enabled) : true,
    };
    return body;
  };
  $('#preview-subscription').onclick = async () => {
    if (!form.reportValidity()) return;
    try {
      const result=await api('/api/subscriptions/preview',{method:'POST',body:buildBody()});
      const zone=new Intl.DateTimeFormat('zh-CN',{timeZone:result.timezone,dateStyle:'medium',timeStyle:'short'});
      $('#subscription-preview').innerHTML=`<p>${esc(result.note)}</p><p>规则时区 ${esc(result.timezone)} · 最多显示 10 次</p>${result.items.map(r=>`<p>${esc(r.title)} · ${esc(zone.format(new Date(r.start_time)))} — ${esc(zone.format(new Date(r.end_time)))}<small>本机时间 ${esc(formatDateTime(r.start_time))}</small></p>`).join('')||'<p>未来 7 天没有匹配；独立时段不需要节目单。</p>'}`;
    } catch(error){toast(error.message,'error');}
  };
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const body=buildBody();
    if(body.match_type !== 'keyword' && !body.time_rule.weekdays.length) return toast('请至少选择一个星期','error');
    try {
      await api(existing ? `/api/subscriptions/${existing._id}` : "/api/subscriptions", { method: existing ? "PATCH" : "POST", body });
      toast(existing ? "订阅已更新" : "订阅已创建"); closeModal(); renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

function openManualRecording(channels) {
  openModal("手工录制", `<form id="manual-form" class="form-grid">
    <label class="field wide"><span>节目名称</span><input class="input" name="program_title" required value="手工录制"></label>
    <label class="field"><span>频道</span><select class="select" name="channel_id" required>${channelOptions(channels, "", false)}</select></label>
    <label class="field"><span>时长（秒）</span><input class="input" name="duration_sec" type="number" min="10" max="600" value="30" required></label>
    <label class="field"><span>ASR 模型</span><select class="select" name="asr_model"><option>tiny</option><option selected>base</option><option>small</option><option>medium</option></select></label>
    <div class="field"><span>后续处理</span><div class="checks"><label class="check"><input type="checkbox" name="asr_enabled" checked>转写</label><label class="check"><input type="checkbox" name="live_asr_enabled" checked>录制时转写</label><label class="check"><input type="checkbox" name="llm_enabled" checked>摘要</label><label class="check"><input type="checkbox" name="push_enabled">邮件</label></div></div>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button">取消</button><button class="button" type="submit">开始录制</button></div>
  </form>`);
  $("#manual-form").addEventListener("submit", async event => {
    event.preventDefault(); const data = new FormData(event.currentTarget);
    try {
      await api("/api/recordings/manual", { method: "POST", body: {
        channel_id: data.get("channel_id"), duration_sec: Number(data.get("duration_sec")),
        program_title: data.get("program_title").trim(), asr_enabled: data.has("asr_enabled"), live_asr_enabled: data.has("live_asr_enabled"),
        asr_model: data.get("asr_model"), llm_enabled: data.has("llm_enabled"), push_enabled: data.has("push_enabled"),
      }});
      toast("录制任务已创建"); closeModal(); renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

function analysisClock(value) {
  const n = Math.max(0, Math.floor(Number(value) || 0));
  return [Math.floor(n / 3600), Math.floor(n % 3600 / 60), n % 60].map(v => String(v).padStart(2, '0')).join(':');
}

function transcriptSegmentText(segment, editable) {
  const field = `<label class="field"><span>转写文字</span><textarea class="input" name="text" rows="3" maxlength="4000" required ${editable ? '' : 'readonly'}>${esc(editable ? segment.edit_text ?? segment.text : segment.text)}</textarea></label>`;
  if (editable && segment.edit_text !== undefined) {
    return `<p style="white-space:pre-wrap">${esc(segment.text)}</p><details><summary>校正原文字形</summary>${field}</details>`;
  }
  return field;
}

async function openTranscriptEditor(recordingId, focus = null, offset = 0, search = "", preserveParent = false) {
  openModal('转写时间轴与人工校正', '<div class="page-loading">加载原文…</div>', true, {
    preserveParent,
    context: { restore: () => openTranscriptEditor(recordingId, focus, offset, search, false) },
  });
  const token = Symbol('transcript-editor');
  appState.liveDetailToken = token;
  try {
    const query = new URLSearchParams({ offset, limit: 50, q: search });
    if (focus) query.set('focus', focus);
    const page = await api(`/api/recordings/${encodeURIComponent(recordingId)}/transcript?${query}`);
    if (appState.liveDetailToken !== token) return;
    $('#modal-body').innerHTML = `<div class="detail-stack"><form data-transcript-search class="button-row"><input class="input" name="query" maxlength="200" placeholder="检索转写文字" value="${esc(search)}"><button class="button secondary" type="submit">检索</button></form><p>文本版本 ${page.revision} · 共 ${page.total} 段。校正后将重新生成正式可追溯摘要；录像保持原样。</p>${!page.editable ? '<div class="notice">录制或分析尚未完成，当前可查看文字，完成后可校正。</div>' : ''}${page.segments.map(s => `<section class="detail-section"><h4>${analysisClock(s.start)}–${analysisClock(s.end)} ${s.edited_at ? '· 已人工校正' : ''}</h4><div class="button-row"><button class="button small secondary" data-evidence-play="${esc(recordingId)}" data-part-id="${esc(s.part_id === 'main' ? '' : s.part_id || '')}" data-start="${Number(s.media_start ?? s.start) || 0}" data-preroll="1">▶ 回看此段</button></div><form data-segment-form="${esc(s.id)}">${transcriptSegmentText(s, page.editable)}${s.original_text ? `<details><summary>识别原文</summary><p>${esc(s.original_text)}</p></details>` : ''}${page.editable ? '<label class="check"><input type="checkbox" name="notify">完成后重新推送（默认关闭）</label><button class="button small" type="submit">保存并重新生成受影响摘要</button>' : ''}</form></section>`).join('')}<div class="button-row"><button class="button secondary" data-transcript-prev ${page.offset === 0 ? 'disabled' : ''}>上一页</button><button class="button secondary" data-transcript-next ${page.offset + page.segments.length >= page.total ? 'disabled' : ''}>下一页</button><button class="button secondary" data-transcript-history>修订记录</button></div><div data-edit-history></div></div>`;
    $('[data-transcript-search]').onsubmit = event => {
      event.preventDefault();
      openTranscriptEditor(recordingId, null, 0, new FormData(event.currentTarget).get('query'), false);
    };
    $('[data-transcript-prev]').onclick = () => openTranscriptEditor(recordingId, null, Math.max(0, page.offset - 50), search, false);
    $('[data-transcript-next]').onclick = () => openTranscriptEditor(recordingId, null, page.offset + 50, search, false);
    $('[data-transcript-history]').onclick = async () => {
      try {
        const rows = await api(`/api/recordings/${encodeURIComponent(recordingId)}/transcript/edits`);
        if (appState.liveDetailToken !== token) return;
        $('[data-edit-history]').innerHTML = rows.map(e => `<p>${esc(formatDateTime(e.created_at))} · ${e.kind === 'regenerate' ? '重新生成摘要' : `文字版本 ${e.from_revision} → ${e.to_revision}`} · ${esc(e.state)}${e.after ? `<br>${esc(e.before)} → ${esc(e.after)}` : ''}</p>`).join('') || '<p>暂无修订记录。</p>';
      } catch (error) { toast(error.message, 'error'); }
    };
    document.querySelectorAll('[data-segment-form]').forEach(form => form.addEventListener('submit', async event => {
      event.preventDefault();
      const data = new FormData(form), button = form.querySelector('button[type=submit]');
      button.disabled = true;
      try {
        const result = await api(`/api/recordings/${encodeURIComponent(recordingId)}/transcript/segments/${encodeURIComponent(form.dataset.segmentForm)}`, { method: 'PATCH', body: { text: data.get('text'), expected_revision: page.revision, notify: data.has('notify') } });
        toast(result.changed ? '校正已保存，正在重新生成摘要。' : '文字没有变化。');
        if (appState.liveDetailToken === token) {
          if (result.changed) openRecordingDetail(recordingId);
          else button.disabled = false;
        }
      } catch (error) { if (appState.liveDetailToken === token) button.disabled = false; toast(error.message, 'error'); }
    }));
  } catch (error) { if (appState.liveDetailToken === token) $('#modal-body').innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
}

document.addEventListener('click', async event => {
  const actionItem = event.target.closest('[data-entity-action]');
  if (actionItem) {
    const target = actionItem.dataset.entityTarget;
    closeEntityActionMenu();
    if (target) navigateHash(target);
    return;
  }
  const entityBtn = event.target.closest('[data-entity-search]');
  if (entityBtn) {
    const q = (entityBtn.dataset.entitySearch || '').trim();
    if (q) openEntityActionMenu(entityBtn, q);
    return;
  }
  if (appState.entityMenuAnchor && !event.target.closest('#entity-action-menu')) closeEntityActionMenu();
  const toggleInline = event.target.closest('[data-inline-player-toggle]');
  if (toggleInline) {
    const host = $('#inline-player-mount');
    if (host && !host.hidden && appState.inlinePlayer) {
      appState.inlinePlayer.destroy?.();
      appState.inlinePlayer = null;
      host.innerHTML = '';
      host.hidden = true;
      toggleInline.textContent = '▶ 展开播放器';
    } else {
      const recId = toggleInline.dataset.inlinePlayerToggle;
      playInModalOrInline(recId, toggleInline.dataset.title || '节目录像', 0, null, false);
    }
    return;
  }
  const play = event.target.closest('[data-evidence-play]');
  if (play) {
    const rawStart = Number(play.dataset.start) || 0;
    const preRoll = play.dataset.preroll === '1' ? 1.5 : 0;
    const targetStart = Math.max(0, rawStart - preRoll);
    const partId = play.dataset.partId || null;
    return playInModalOrInline(play.dataset.evidencePlay, '原文对应录像', targetStart, partId, true);
  }
  const archived = event.target.closest('[data-partial-transcripts]');
  if (archived) {
    try {
      const rows = await api(`/api/recordings/${encodeURIComponent(archived.dataset.partialTranscripts)}/partial-transcripts`);
      openModal('中断前保留的转写草稿', rows.map(r => `<section class="detail-section"><h3>${analysisClock(r.offset)} 起</h3><p style="white-space:pre-wrap">${esc(r.text)}</p></section>`).join('') || '<p>中断前尚无已完成的实时转写；保留片段会在采集结束后统一补转写。</p>', true, { preserveParent: true });
    } catch (error) { toast(error.message, 'error'); }
    return;
  }
  const edit = event.target.closest('[data-evidence-edit]');
  if (edit) return openTranscriptEditor(edit.dataset.evidenceEdit, edit.dataset.segmentId || null, 0, '', true);
  const regenerate = event.target.closest('[data-analysis-regenerate]');
  if (regenerate) {
    regenerate.disabled = true;
    try {
      await api(`/api/recordings/${encodeURIComponent(regenerate.dataset.analysisRegenerate)}/analysis/regenerate`, { method: 'POST' });
      toast('正在生成可追溯摘要，不会自动重新推送。');
      openRecordingDetail(regenerate.dataset.analysisRegenerate);
    } catch (error) { regenerate.disabled = false; toast(error.message, 'error'); }
  }
});

function formatLlmUsageNote(usage) {
  if (!usage || !usage.calls) return '';
  const fmt = n => Number(n || 0).toLocaleString('zh-CN');
  return `<p class="llm-usage-note">本次摘要：${fmt(usage.calls)} 次调用 · 输入 ${fmt(usage.prompt_tokens)}（缓存 ${fmt(usage.cached_prompt_tokens)}）· 输出 ${fmt(usage.completion_tokens)} · 思考 ${fmt(usage.reasoning_tokens)} · 合计 ${fmt(usage.total_tokens)} tokens</p>`;
}

function renderChapterListHtml(chapters, recordingId) {
  if (!chapters || !chapters.length) return '';
  return `<div class="chapter-list" data-chapter-list>${chapters.map((c, idx) => `
    <button class="chapter-item" type="button" data-chapter-index="${idx}" data-evidence-play="${esc(recordingId)}" data-part-id="${esc(c.part_id === 'main' ? '' : c.part_id || '')}" data-start="${Number(c.media_start ?? c.start) || 0}">
      <span class="chapter-clock">${analysisClock(c.start)}</span>
      <span class="chapter-meta">
        <span class="chapter-title">${esc(c.title)}</span>
        ${c.summary ? `<span class="chapter-desc">${esc(c.summary)}</span>` : ''}
      </span>
    </button>`).join('')}</div>`;
}

function summarySections(summary, transcript, options = {}) {
  if (!summary && !transcript) return '<div class="notice">当前还没有转写或摘要。</div>';
  const recId = summary ? idOf(summary.recording_id) : (options.recordingId || '');
  const chapters = summary?.chapters || [];
  const playable = Boolean(recId) && options.playable !== false;
  const followUp = String(summary?.follow_up || '').trim();
  const entities = summary?.entities || [];
  return `<div class="detail-stack">
    ${summary ? `<section class="detail-section"><h3>内容摘要</h3><p>${esc(summary.summary_text)}</p></section>
      <section class="detail-section"><h3>核心要点与原文依据</h3><ol class="key-points">${(summary.key_points || []).map((point, index) => `<li><p>${esc(point)}</p>${(summary.evidence || []).filter(e => e.point_index === index).map(e => `<blockquote><p>${esc(e.quote)}</p><button class="button small secondary" data-evidence-play="${esc(recId)}" data-part-id="${esc(e.part_id === 'main' ? '' : e.part_id || '')}" data-start="${Number(e.media_start ?? e.start) || 0}" data-preroll="1">▶ ${analysisClock(e.start)}–${analysisClock(e.end)}</button> <button class="button small secondary" data-evidence-edit="${esc(recId)}" data-segment-id="${esc(e.segment_id)}">查看 / 校正原文</button></blockquote>`).join("") || '<small>未定位到可核对的原文，不提供推测时间点。</small>'}</li>`).join("") || "<li>暂无</li>"}</ol></section>
      ${playable || chapters.length ? `<section class="detail-section chapter-player-section" id="chapter-player-section" data-player-recording-id="${esc(recId)}" data-player-title="${esc(summary.program_title || options.title || '')}" data-player-duration="${Number(summary.recording_duration_sec || options.durationSec || 0)}">
        <div class="section-head-row">
          <h3>${chapters.length ? `视频播放器与节目章节（${chapters.length} 章）` : '视频播放器'}</h3>
          ${playable ? `<button class="button small secondary" type="button" data-inline-player-toggle="${esc(recId)}" data-title="${esc(summary.program_title || options.title || '')}">▶ 展开播放器</button>` : ''}
        </div>
        ${playable ? '<div class="inline-player-mount" id="inline-player-mount" hidden></div>' : ''}
        ${chapters.length ? renderChapterListHtml(chapters, recId) : '<p style="font-size:13px;color:var(--muted)">点击上方“展开播放器”或任意原文依据时间戳，即可在此处原位播放对应片段。</p>'}
      </section>` : ''}
      ${entities.length || followUp ? `<section class="detail-section"><h3>${followUp ? '关键实体与后续节点' : '关键实体'}</h3>${entities.length ? `<div class="tag-list">${entities.map(entity => { const label = typeof entity === "string" ? entity : JSON.stringify(entity); return `<button class="tag entity-link" type="button" data-entity-search="${esc(label)}" title="点击展开「${esc(label)}」的多动作行动菜单">${esc(label)}</button>`; }).join("")}</div>` : ''}${followUp ? `<p style="margin-top:${entities.length ? '12px' : '0'}">${esc(followUp)}</p>` : ""}</section>` : ""}
      <div class="summary-agent-followup-slot" data-summary-agent-followup="${esc(idOf(summary._id))}" hidden></div>
      ${formatLlmUsageNote(summary.llm_usage)}` : ""}
    ${transcript ? `<section class="detail-section"><h3>转写全文</h3>${!(transcript.has_parts || transcript.segments?.some(s => s.part_id && s.part_id !== 'main')) ? `<div class="button-row"><a class="button small secondary" href="/api/recordings/${encodeURIComponent(idOf(transcript.recording_id))}/transcript/subtitles?format=srt">导出 SRT 字幕</a><a class="button small secondary" href="/api/recordings/${encodeURIComponent(idOf(transcript.recording_id))}/transcript/subtitles?format=vtt">导出 WebVTT 字幕</a></div>` : '<p>断流录像请在片段列表导出字幕。</p>'}<p>${esc(transcript.full_text || "暂无转写文本")}</p></section>` : ""}
  </div>`;
}

async function playInModalOrInline(recordingId, title, startSeconds = 0, partId = null, scrollIntoView = true) {
  const section = $('#chapter-player-section');
  const mount = $('#inline-player-mount');
  if (section && mount && section.dataset.playerRecordingId === recordingId) {
    const toggleBtn = $('[data-inline-player-toggle]', section);
    if (toggleBtn) toggleBtn.textContent = '▴ 收起播放器';
    mount.hidden = false;
    if (scrollIntoView) {
      section.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
    if (appState.inlinePlayer && appState.inlinePlayer.recordingId === recordingId && (appState.inlinePlayer.partId || null) === (partId || null)) {
      appState.inlinePlayer.seekTo(startSeconds, true);
      return;
    }
    const chapters = appState.currentModalContext?.chapters || [];
    const durationHint = Number(section.dataset.playerDuration) || 0;
    const controller = await mountRecordingPlayer(mount, {
      recordingId,
      title: section.dataset.playerTitle || title,
      startSeconds,
      partId,
      chapters,
      durationHint,
      showActions: false,
      showChapterList: false,
      externalChapterList: $('[data-chapter-list]', section),
    });
    if (controller) {
      appState.inlinePlayer = controller;
    } else {
      mount.hidden = true;
      if (toggleBtn) toggleBtn.textContent = '▶ 展开播放器';
    }
    return;
  }
  return openPlayer(recordingId, title, startSeconds, partId, { preserveParent: true });
}

async function openRecordingDetail(recordingId, initialScroll = 0, fromStack = false) {
  const ctx = {
    restore: scrollTop => openRecordingDetail(recordingId, scrollTop, true),
    chapters: [],
  };
  openModal("录制详情", '<div class="page-loading"><span class="spinner"></span></div>', true, {
    fromStack,
    context: ctx,
  });
  const token = Symbol("recording-detail");
  appState.liveDetailToken = token;
  let firstPaint = true;
  const refresh = async () => {
  if (appState.liveDetailToken !== token) return;
  try {
    const detail = await api(`/api/recordings/${recordingId}`);
    if (appState.liveDetailToken !== token) return;
    if (appState.inlinePlayer && !firstPaint) {
      setTimeout(refresh, 5000);
      return;
    }
    const selection = window.getSelection();
    if (selection?.toString() && $("#modal-body").contains(selection.anchorNode)) {
      setTimeout(refresh, 5000);
      return;
    }
    const row = detail.recording;
    const live = detail.live || {};
    ctx.chapters = detail.summary?.chapters || [];
    const playable = Boolean(row.file_path || row.recording_parts?.length) && !["queued", "recording"].includes(row.status);
    const labels = { recording: "录制中", completed: "录制完成", streaming: "持续转写中", done: "已完成", waiting: "等待处理", preview: "预览已更新", finalizing: "生成终版中", fallback: "转为录后处理", failed: "处理失败", disabled: "未启用" };
    const scroll = firstPaint ? initialScroll : $("#modal-body").scrollTop;
    firstPaint = false;
    $("#modal-title").textContent = row.program_title || "录制详情";
    $("#modal-body").innerHTML = `<div class="detail-stack">
      ${row.padding_trimmed ? '<div class="notice">已裁剪与相邻订阅重叠的缓冲，保留节目本身的窗口。</div>' : ""}${row.window_conflicts?.length ? `<div class="notice warning">采集窗口冲突：${row.window_conflicts.map(c => `${esc(c.title)} · ${c.reason === 'programme_overlap' ? '节目内容时间重叠' : '前一采集仍在运行'}`).join('；')}。可能排队或缺失。</div>` : ""}${row.schedule_late_seconds ? `<p>相对计划窗口迟开始 ${esc(row.schedule_late_seconds)} 秒；节目头部缺失估算 ${esc(row.missing_head_seconds ?? '未知')} 秒。</p>` : ""}
      ${row.partial ? `<div class="notice warning">${row.recording_parts?.length ? '本次录制出现中断，已保留可用片段，摘要仅覆盖保留内容。' : `本次录制不完整。节目头部缺失估算 ${esc(row.missing_head_seconds ?? "未知")} 秒；历史计划迟到值不等于实际节目缺失。`}</div>` : ""}
      ${row.epg_time_suspect ? `<div class="notice warning">EPG 时间可能不准，建议加大录制缓冲。</div>` : ""}
      <dl class="definition-grid"><div><dt>频道</dt><dd>${esc(row.channel_id)}</dd></div><div><dt>状态</dt><dd>${badge(row.status)}</dd></div><div><dt>开始时间</dt><dd>${esc(formatDateTime(row.start_time))}</dd></div><div><dt>时长 / 大小</dt><dd>${esc(row.duration_sec || "—")} 秒 · ${esc(formatBytes(row.size_bytes))}</dd></div>${row.encode_status === "done" ? `<div><dt>压缩</dt><dd><span class="badge success">已压缩</span> ${esc(formatBytes(row.original_size_bytes))} → ${esc(formatBytes(row.encoded_size_bytes))}${row.encode_settings?.height ? ` · ${esc(row.encode_settings.height)}p` : ""}</dd></div>` : row.encode_status === "pending" || row.encode_status === "encoding" ? `<div><dt>压缩</dt><dd><span class="badge">${row.encode_status === "encoding" ? "转码中" : "等待转码"}</span></dd></div>` : row.encode_status === "failed" ? `<div><dt>压缩</dt><dd><span class="badge danger">转码失败</span>${row.encode_error ? `<small class="danger">${esc(shorten(row.encode_error, 80))}</small>` : ""}</dd></div>` : ""}</dl>
      <div class="button-row">${row.file_path ? `<button class="button" data-detail-play type="button">▶ 播放</button>${row.media_state === "purged" ? '<span class="badge warning">视频已回收 · 转写与摘要永久保留</span>' : `<a class="button secondary" href="/api/recordings/${encodeURIComponent(recordingId)}/download">下载原文件</a>`}` : ""}</div>
      ${live.epoch ? `<section class="detail-section"><h3>实时分析</h3><p>录制：${esc(labels[live.capture] || live.capture)} · 转写：${esc(labels[live.asr] || live.asr)} · 摘要：${esc(labels[live.summary] || live.summary)}</p><p>文字已处理至 ${Math.floor((live.through_seconds || 0) / 60)} 分 ${Math.floor((live.through_seconds || 0) % 60)} 秒 · 落后采集约 ${Math.round(live.lag_seconds || 0)} 秒 · 待处理 ${live.pending_chunks || 0} 段${live.estimated_catchup_seconds == null ? "" : ` · 预计处理当前积压约 ${Math.round(live.estimated_catchup_seconds)} 秒`}</p><p>正式文字已处理至 ${Math.floor((live.verified_through_seconds || 0) / 60)} 分 ${Math.floor((live.verified_through_seconds || 0) % 60)} 秒 · 正式通道待处理 ${live.verified_pending_chunks || 0} 段</p><p>运行设备：${esc(live.runtime?.device || "等待识别")}${live.runtime?.fallback_reason ? "（已降级）" : ""}</p>${live.state === "fallback" ? '<div class="notice">实时分析暂不可用，录像继续保存，录后自动补转写。</div>' : ""}${live.preview && !detail.summary ? `<h4>预览摘要 · 非终版</h4><p style="white-space:pre-wrap">${esc(live.preview.summary_text)}</p><small>更新于 ${esc(formatDateTime(live.updated_at))}；预览不推送。</small>` : ""}${live.text && !detail.transcript ? `<h4>实时文字 · 草稿</h4><small>短窗识别可能有错字，正式文字由长窗结果生成。</small><p style="white-space:pre-wrap">${esc(live.text)}</p>` : ""}</section>` : ""}
      ${detail.summary || detail.transcript || !live.epoch ? summarySections(detail.summary, detail.transcript, { recordingId, title: row.program_title, durationSec: row.duration_sec, playable }) : '<div class="notice">节目分析完成后将显示终版摘要。</div>'}
      ${detail.transcript ? `<div class="button-row"><button class="button secondary" data-evidence-edit="${esc(recordingId)}">转写时间轴 / 人工校正</button><button class="button secondary" data-analysis-regenerate="${esc(recordingId)}">重新生成可追溯摘要</button></div>` : ""}
      ${detail.coverage ? `<section class="detail-section"><h3>已保留录制片段</h3><button class="button small secondary" data-partial-transcripts="${esc(recordingId)}">查看中断前已完成的转写</button><p>片段独立保存。换源可能有延迟或重复，回看时按片段选择。</p>${detail.coverage.parts.map((p, i) => `<p>片段 ${i+1} · ${analysisClock(p.offset)} 起 · ${Math.round(p.duration)} 秒 <button class="button small secondary" data-evidence-play="${esc(recordingId)}" data-part-id="${esc(p.id)}" data-start="0">播放</button> ${row.media_state === "purged" ? "" : `<a class="button small secondary" href="/api/recordings/${encodeURIComponent(recordingId)}/parts/${encodeURIComponent(p.id)}/download">下载</a>`} <a class="button small secondary" href="/api/recordings/${encodeURIComponent(recordingId)}/transcript/subtitles?format=srt&part_id=${encodeURIComponent(p.id)}">SRT 字幕</a> <a class="button small secondary" href="/api/recordings/${encodeURIComponent(recordingId)}/transcript/subtitles?format=vtt&part_id=${encodeURIComponent(p.id)}">WebVTT 字幕</a></p>`).join('')}<p>估算缺失时段：${detail.coverage.missing_intervals.map(g => `${analysisClock(g.start)}–${analysisClock(g.end)}`).join('、') || '未检测到明显缺口'}</p></section>` : ""}
      <section class="detail-section"><h3>推送事件</h3>${detail.push_events?.length ? detail.push_events.map(item => `<p>${esc(item.provider)} · ${esc(item.status)} · ${esc(formatDateTime(item.updated_at))}</p>`).join("") : "<p>暂无推送事件</p>"}</section>
    </div>`;
    $("[data-detail-play]")?.addEventListener("click", () => playInModalOrInline(recordingId, row.program_title, 0, null, true));
    $("#modal-body").scrollTop = scroll;
    const isTerminal = ["summarized", "failed", "asr_failed", "summary_failed", "cancelled"].includes(row.status) && row.encode_status !== "encoding";
    if (!isTerminal && appState.liveDetailToken === token) setTimeout(refresh, 5000);
  } catch (error) { if (appState.liveDetailToken === token) $("#modal-body").innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
  };
  await refresh();
}

async function mountRecordingPlayer(host, options) {
  const {
    recordingId,
    title = "录像",
    startSeconds = 0,
    partId = null,
    chapters: initialChapters = [],
    durationHint: initialDurationHint = 0,
    showActions = false,
    showChapterList = true,
    externalChapterList = null,
  } = options;
  let hlsVod = false;
  let chapters = Array.isArray(initialChapters) ? initialChapters : [];
  let durationHint = Number(initialDurationHint) || 0;
  let detail = null;
  try {
    detail = await api(`/api/recordings/${encodeURIComponent(recordingId)}`);
    if (!partId && ["queued", "recording"].includes(detail.recording.status)) {
      toast("录像仍在录制或收尾，完成后即可播放。");
      return null;
    }
    if (partId) {
      const matchedPart = (detail.coverage?.parts || []).find(p => p.id === partId);
      hlsVod = Boolean(matchedPart?.hls_vod);
      durationHint = Number(matchedPart?.duration) || durationHint;
    } else {
      hlsVod = Boolean(detail.recording?.hls_vod);
      durationHint = Number(detail.recording?.duration_sec) || durationHint;
    }
    if (!chapters.length && Array.isArray(detail.summary?.chapters) && detail.summary.chapters.length) {
      chapters = detail.summary.chapters;
    }
  } catch (error) {
    toast(error.message, "error");
    return null;
  }
  // Knowledge-preserving purge fallback: local video reclaimed, but the program
  // is still inside the channel's online catchup window -> play the catchup
  // stream seamlessly (chapters + seek preserved). Outside the window -> notice.
  let purgedFallback = false;
  let catchupProxyUrl = null;
  const recRow = detail?.recording || {};
  if (recRow.media_state === "purged") {
    const stub = { recordingId, partId, seekTo: () => false, destroy() {} };
    const purgedNotice = message => { host.innerHTML = `<div class="notice">${message}</div>`; return stub; };
    if (partId) {
      // Catchup covers the whole program; part-relative offsets cannot be mapped
      // safely onto it, so invite the user to play the full program instead.
      return purgedNotice("该录像片段已按保留策略回收。在线回放以整档节目为单位，请关闭后播放完整节目；转写与摘要仍永久可查。");
    }
    if (!recRow.catchup_fallback_available) {
      return purgedNotice("本地视频文件已按保留策略回收，转写与摘要仍永久可查。该节目已超出频道在线回放窗口，无法再播放视频。");
    }
    const startIso = recRow.start_time;
    let endIso = recRow.end_time;
    if (!endIso && startIso && Number(recRow.duration_sec) > 0) {
      endIso = new Date(new Date(startIso).getTime() + Number(recRow.duration_sec) * 1000).toISOString();
    }
    if (!startIso || !endIso) {
      return purgedNotice("本地录像已瘦身回收，且缺少可回放的时间区间，无法切换在线回放。转写与摘要仍永久可查。");
    }
    try {
      const query = new URLSearchParams({ channel_id: recRow.channel_id, start_time: startIso, end_time: endIso });
      const play = await api(`/api/catchup/play?${query}`);
      catchupProxyUrl = play.proxy_url;
      purgedFallback = true;
      hlsVod = true;
    } catch (error) {
      return purgedNotice(`本地录像已瘦身回收，在线回放暂时不可用：${esc(error.message)}。转写与摘要仍永久可查。`);
    }
  }
  if (appState.recordingHls) {
    appState.recordingHls.destroy();
    appState.recordingHls = null;
  }
  if (appState.catchupHls) {
    appState.catchupHls.destroy();
    appState.catchupHls = null;
  }
  const mediaBase = `/api/recordings/${encodeURIComponent(recordingId)}${partId ? `/parts/${encodeURIComponent(partId)}` : ""}`;
  const preparingHint = purgedFallback
    ? "本地录像已瘦身回收，正在连接在线回放流（不占用 NAS 磁盘）。"
    : hlsVod
      ? "未压缩录像将边切边播，通常 1–3 秒起播（切完后支持全片任意跳转）。"
      : "首次播放需要准备浏览器视频，通常等待数秒。";
  const purgedNotice = purgedFallback ? '<div class="notice" style="margin-bottom:10px;">本地录像已瘦身回收，已自动切换至在线回放流；转写、摘要与章节定位永久可用。</div>' : '';
  const downloadAction = purgedFallback ? '' : `<a class="button secondary" href="${mediaBase}/download">${partId ? "下载此片段" : "下载原始录像"}</a>`;
  host.innerHTML = `${purgedNotice}<div class="video-shell">
    <video data-rec-video controls preload="metadata" playsinline></video>
    <div class="video-preparing" data-rec-preparing><span class="spinner"></span><strong>正在准备浏览器视频</strong><small>${preparingHint}</small></div>
  </div>${chapters.length ? '<div class="chapter-scrubber" data-chapter-scrubber></div>' : ''}<div class="playback-toolbar"><button class="button small secondary" data-seek-back type="button">−10 秒</button><label class="speed-control"><span>播放速度</span><select class="select" data-playback-rate><option value="0.5">0.5×</option><option value="0.75">0.75×</option><option value="1" selected>1×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option></select></label><button class="button small secondary" data-seek-forward type="button">+10 秒</button>${chapters.length ? '<span class="chapter-now-badge" data-chapter-now></span>' : ''}<span class="playback-time" data-playback-time>00:00 / --:--</span></div>${showChapterList && chapters.length ? renderChapterListHtml(chapters, recordingId) : ''}${showActions ? `<div class="modal-actions">${downloadAction}<button class="button secondary" data-close-modal type="button">关闭</button></div>` : ''}`;

  const video = $("[data-rec-video]", host);
  const preparing = $("[data-rec-preparing]", host);
  const timeLabel = $("[data-playback-time]", host);
  const scrubber = $("[data-chapter-scrubber]", host);
  const nowBadge = $("[data-chapter-now]", host);
  const chapterListEl = externalChapterList || $("[data-chapter-list]", host);

  const clock = value => {
    if (!Number.isFinite(value)) return "--:--";
    const seconds = Math.max(0, Math.floor(value));
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = seconds % 60;
    return h > 0
      ? `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
      : `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  };

  let pendingSeek = Math.max(0, Number(startSeconds) || 0);
  let vodComplete = !hlsVod;
  let programmaticSeek = false;
  let fellBackToMp4 = false;
  let lastBuiltDuration = 0;

  const getTotalDuration = () => {
    if (Number.isFinite(video.duration) && video.duration > 0) return video.duration;
    const maxCh = chapters.length ? Math.max(...chapters.map(c => Number(c.media_start ?? c.start) || 0)) + 60 : 0;
    return Math.max(durationHint, maxCh, 1);
  };

  let scrubberSegments = [];
  const buildScrubber = () => {
    if (!scrubber || !chapters.length) return;
    const total = getTotalDuration();
    if (Math.abs(total - lastBuiltDuration) < 1 && scrubberSegments.length) return;
    lastBuiltDuration = total;
    const sorted = chapters.map((c, idx) => ({
      idx,
      start: Math.max(0, Number(c.media_start ?? c.start) || 0),
      title: c.title || "",
    }));
    scrubberSegments = [];
    if (sorted[0].start > 5) {
      scrubberSegments.push({ idx: -1, start: 0, end: sorted[0].start, title: "开场", intro: true });
    }
    for (let i = 0; i < sorted.length; i += 1) {
      const segStart = sorted[i].start;
      const segEnd = i + 1 < sorted.length ? Math.max(segStart + 1, sorted[i + 1].start) : Math.max(segStart + 1, total);
      scrubberSegments.push({ idx: sorted[i].idx, start: segStart, end: segEnd, title: sorted[i].title, intro: false });
    }
    scrubber.innerHTML = scrubberSegments.map((seg, i) => {
      const weight = Math.max(0.5, seg.end - seg.start);
      return `<div class="chapter-seg${seg.intro ? " is-intro" : ""}" data-seg-i="${i}" style="flex:${weight} 1 0%"><div class="chapter-seg-fill"></div></div>`;
    }).join("") + '<div class="chapter-scrubber-tip" data-scrubber-tip hidden></div>';
  };

  const syncChapterUi = () => {
    if (!chapters.length) return;
    buildScrubber();
    const cur = Number.isFinite(video.currentTime) ? video.currentTime : 0;
    let activeChapterIdx = -1;
    for (let i = chapters.length - 1; i >= 0; i -= 1) {
      if (cur + 0.5 >= (Number(chapters[i].media_start ?? chapters[i].start) || 0)) {
        activeChapterIdx = i;
        break;
      }
    }
    if (nowBadge) {
      nowBadge.textContent = activeChapterIdx >= 0 ? `正在播放 · ${chapters[activeChapterIdx].title}` : "";
    }
    if (chapterListEl) {
      $$("[data-chapter-index]", chapterListEl).forEach(btn => {
        btn.classList.toggle("is-active", Number(btn.dataset.chapterIndex) === activeChapterIdx);
      });
    }
    if (scrubber) {
      $$("[data-seg-i]", scrubber).forEach(segEl => {
        const seg = scrubberSegments[Number(segEl.dataset.segI)];
        if (!seg) return;
        const fill = $(".chapter-seg-fill", segEl);
        const span = Math.max(0.1, seg.end - seg.start);
        const pct = cur <= seg.start ? 0 : cur >= seg.end ? 100 : ((cur - seg.start) / span) * 100;
        if (fill) fill.style.width = `${pct.toFixed(1)}%`;
        segEl.classList.toggle("is-active", seg.idx === activeChapterIdx && activeChapterIdx >= 0);
      });
    }
  };

  const seekTo = (targetSec, autoPlay = true) => {
    const clean = Math.max(0, Number(targetSec) || 0);
    if (Number.isFinite(video.duration) && video.duration > 0 && (video.duration >= clean + 1 || vodComplete)) {
      pendingSeek = 0;
      programmaticSeek = true;
      video.currentTime = Math.min(clean, Math.max(0, video.duration - 0.1));
      preparing.hidden = true;
      syncChapterUi();
      if (autoPlay) video.play().catch(() => {});
      return true;
    }
    pendingSeek = clean;
    preparing.hidden = false;
    const hint = $("small", preparing);
    if (hint) hint.textContent = `正在定位至 ${clock(pendingSeek)}…`;
    return false;
  };

  if (scrubber) {
    buildScrubber();
    scrubber.addEventListener("mousemove", event => {
      const segEl = event.target.closest("[data-seg-i]");
      const tip = $("[data-scrubber-tip]", scrubber);
      if (!segEl || !tip) return;
      const seg = scrubberSegments[Number(segEl.dataset.segI)];
      if (!seg) return;
      const rect = scrubber.getBoundingClientRect();
      const segRect = segEl.getBoundingClientRect();
      const ratio = Math.min(1, Math.max(0, (event.clientX - segRect.left) / Math.max(1, segRect.width)));
      const hoverSec = seg.start + ratio * (seg.end - seg.start);
      tip.textContent = `${clock(hoverSec)} · ${seg.title}`;
      tip.hidden = false;
      const x = Math.min(rect.width - 70, Math.max(70, event.clientX - rect.left));
      tip.style.left = `${x}px`;
    });
    scrubber.addEventListener("mouseleave", () => {
      const tip = $("[data-scrubber-tip]", scrubber);
      if (tip) tip.hidden = true;
    });
    scrubber.addEventListener("click", event => {
      const segEl = event.target.closest("[data-seg-i]");
      if (!segEl) return;
      const seg = scrubberSegments[Number(segEl.dataset.segI)];
      if (!seg) return;
      const segRect = segEl.getBoundingClientRect();
      const ratio = Math.min(1, Math.max(0, (event.clientX - segRect.left) / Math.max(1, segRect.width)));
      const target = seg.start + ratio * (seg.end - seg.start);
      seekTo(target, true);
    });
  }

  if (showChapterList && chapterListEl && chapterListEl !== externalChapterList) {
    chapterListEl.addEventListener("click", event => {
      const btn = event.target.closest("[data-chapter-index]");
      if (!btn) return;
      event.stopPropagation();
      const idx = Number(btn.dataset.chapterIndex);
      const ch = chapters[idx];
      if (ch) seekTo(Number(ch.media_start ?? ch.start) || 0, true);
    });
  }

  const updateTime = () => {
    timeLabel.textContent = `${clock(video.currentTime)} / ${clock(video.duration)}`;
    syncChapterUi();
  };

  const tryPendingSeek = () => {
    if (pendingSeek <= 0) return false;
    if (!Number.isFinite(video.duration) || video.duration <= 0) return false;
    if (video.duration >= pendingSeek + 1 || vodComplete) {
      const target = Math.min(pendingSeek, Math.max(0, video.duration - 0.1));
      pendingSeek = 0;
      programmaticSeek = true;
      video.currentTime = target;
      preparing.hidden = true;
      syncChapterUi();
      return true;
    }
    const hint = $("small", preparing);
    if (hint) hint.textContent = `正在流式切片定位至 ${clock(pendingSeek)}（已就绪 ${clock(video.duration)}）…`;
    return false;
  };

  const loadMp4Fallback = () => {
    if (purgedFallback) {
      preparing.hidden = false;
      preparing.innerHTML = '<strong>在线回放流中断</strong><small>本地录像已回收，请关闭后重新打开以重连在线回放，或稍后再试。</small>';
      return;
    }
    if (fellBackToMp4) return;
    fellBackToMp4 = true;
    vodComplete = true;
    if (appState.recordingHls) {
      appState.recordingHls.destroy();
      appState.recordingHls = null;
    }
    const hint = $("small", preparing);
    if (hint) hint.textContent = "流式切片不可用，正在切换兼容 MP4 播放…";
    video.src = `${mediaBase}/play`;
    video.load();
  };

  video.addEventListener("loadedmetadata", () => {
    updateTime();
    if (pendingSeek > 0) {
      if (tryPendingSeek()) video.play().catch(() => {});
    } else {
      preparing.hidden = true;
    }
  });
  video.addEventListener("canplay", () => {
    if (pendingSeek <= 0) preparing.hidden = true;
  });
  video.addEventListener("seeking", () => {
    if (programmaticSeek) {
      programmaticSeek = false;
      return;
    }
    pendingSeek = 0;
  });
  video.addEventListener("error", () => {
    if (hlsVod && !fellBackToMp4) {
      loadMp4Fallback();
      return;
    }
    preparing.hidden = false;
    preparing.innerHTML = '<strong>浏览器无法播放该录像</strong><small>可使用“下载原始录像”在本地播放器中打开。</small>';
  });
  video.addEventListener("timeupdate", updateTime);
  video.addEventListener("durationchange", () => {
    updateTime();
    if (tryPendingSeek()) video.play().catch(() => {});
  });
  $("[data-seek-back]", host).addEventListener("click", () => { pendingSeek = 0; video.currentTime = Math.max(0, video.currentTime - 10); });
  $("[data-seek-forward]", host).addEventListener("click", () => {
    pendingSeek = 0;
    video.currentTime = Math.min(Number.isFinite(video.duration) ? video.duration : video.currentTime + 10, video.currentTime + 10);
  });
  $("[data-playback-rate]", host).addEventListener("change", event => { video.playbackRate = Number(event.currentTarget.value); });

  const hlsUrl = purgedFallback ? catchupProxyUrl : `${mediaBase}/hls/index.m3u8`;
  if (hlsVod && window.Hls?.isSupported()) {
    let startedPlayback = false;
    const hls = new window.Hls({
      enableWorker: true,
      lowLatencyMode: false,
      startPosition: purgedFallback ? Math.max(0, Number(startSeconds) || 0) : 0,
      maxBufferLength: 30,
      maxMaxBufferLength: 60,
      backBufferLength: 30,
      manifestLoadPolicy: {
        default: {
          maxTimeToFirstByteMs: 20000,
          maxLoadTimeMs: 30000,
          timeoutRetry: { maxNumRetry: 2, retryDelayMs: 1000, maxRetryDelayMs: 4000 },
          errorRetry: { maxNumRetry: 2, retryDelayMs: 1000, maxRetryDelayMs: 4000 },
        },
      },
      playlistLoadPolicy: {
        default: {
          maxTimeToFirstByteMs: 15000,
          maxLoadTimeMs: 25000,
          timeoutRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 4000 },
          errorRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 4000 },
        },
      },
      xhrSetup(xhr) {
        const token = sessionStorage.getItem("iptv_api_token");
        if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      },
    });
    appState.recordingHls = hls;
    hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
      startedPlayback = true;
      if (pendingSeek <= 0) {
        preparing.hidden = true;
        video.play().catch(() => {});
      }
    });
    hls.on(window.Hls.Events.LEVEL_UPDATED, (_event, data) => {
      if (data?.details && !data.details.live) vodComplete = true;
      updateTime();
      if (tryPendingSeek()) {
        video.play().catch(() => {});
      }
    });
    hls.on(window.Hls.Events.FRAG_BUFFERED, () => {
      startedPlayback = true;
      if (pendingSeek <= 0) preparing.hidden = true;
    });
    hls.on(window.Hls.Events.ERROR, (_event, data) => {
      if (!data.fatal) return;
      if (!startedPlayback) {
        loadMp4Fallback();
        return;
      }
      if (data.type === window.Hls.ErrorTypes.NETWORK_ERROR) {
        hls.startLoad();
      } else if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR) {
        hls.recoverMediaError();
      } else {
        loadMp4Fallback();
      }
    });
    hls.loadSource(hlsUrl);
    hls.attachMedia(video);
  } else if (hlsVod && video.canPlayType("application/vnd.apple.mpegurl")) {
    video.src = hlsUrl;
    video.load();
  } else {
    video.src = `${mediaBase}/play`;
    video.load();
  }

  return {
    recordingId,
    partId,
    seekTo,
    destroy() {
      if (appState.recordingHls) {
        appState.recordingHls.destroy();
        appState.recordingHls = null;
      }
      video.pause();
      video.removeAttribute("src");
      video.load();
    },
  };
}

async function openPlayer(recordingId, title, startSeconds = 0, partId = null, options = {}) {
  openModal(`播放 · ${title || "录像"}`, '<div id="standalone-player-host"><div class="page-loading"><span class="spinner"></span></div></div>', true, {
    preserveParent: Boolean(options.preserveParent),
  });
  const host = $("#standalone-player-host");
  if (!host) return;
  const controller = await mountRecordingPlayer(host, {
    recordingId,
    title,
    startSeconds,
    partId,
    showActions: true,
    showChapterList: true,
  });
  if (!controller) closeModal();
}

function openLivePlayer(channelId, title) {
  if (!channelId) return toast("该订阅没有指定频道，无法直接观看直播", "error");
  openModal(`直播 · ${title || channelId}`, `<div class="video-shell">
    <video id="live-player" controls autoplay playsinline></video>
    <div class="video-preparing" id="live-preparing"><span class="spinner"></span><strong>正在连接直播</strong><small>首次连接通常需要数秒。</small></div>
  </div><div class="stream-picker" id="stream-picker" hidden style="display:flex;align-items:flex-end;gap:12px;padding:0 4px 10px;">
    <label class="field grow"><span>播放线路</span><select class="select" id="stream-select" disabled><option>加载中…</option></select></label>
    <span class="badge info" id="stream-badge">自动</span>
  </div><div class="live-note">稳定播放模式使用 NAS 内部预缓冲和浏览器缓冲，整体延迟通常约 30–50 秒；切换线路会立即重新连接。</div><div class="modal-actions"><button class="button secondary" id="reload-live" type="button">重新连接</button><button class="button secondary" data-close-modal type="button">关闭</button></div>`, true);
  const video = $("#live-player");
  const preparing = $("#live-preparing");
  const source = `/api/channels/${encodeURIComponent(channelId)}/live`;
  let reconnectAttempts = 0;
  const connect = async (automatic = false) => {
    if (!automatic) reconnectAttempts = 0;
    if (appState.liveConnectTimer) {
      clearTimeout(appState.liveConnectTimer);
      appState.liveConnectTimer = null;
    }
    if (appState.liveHls) appState.liveHls.destroy();
    video.removeAttribute("src");
    video.load();
    preparing.hidden = false;
    preparing.innerHTML = '<span class="spinner"></span><strong>正在连接直播</strong><small>首次连接通常需要数秒。</small>';
    const buffer = await loadBufferProfile();
    const maxBufferLength = buffer.buffer_duration;
    const liveSyncDurationCount = buffer.live_sync;
    if (window.Hls?.isSupported()) {
      const hls = new window.Hls({
        enableWorker: true,
        lowLatencyMode: false,
        maxBufferLength,
        maxMaxBufferLength: Math.max(maxBufferLength * 2, 120),
        backBufferLength: maxBufferLength,
        liveSyncDurationCount,
        liveMaxLatencyDurationCount: Math.max(liveSyncDurationCount * 2, 20),
        maxLiveSyncPlaybackRate: 1.0,
        maxBufferHole: 1,
        highBufferWatchdogPeriod: 2,
        nudgeOffset: 0.3,
        nudgeMaxRetry: 5,
        startLevel: -1,
        capLevelToPlayerSize: true,
        fragLoadPolicy: {
          default: {
            maxTimeToFirstByteMs: 10000,
            maxLoadTimeMs: 20000,
            timeoutRetry: { maxNumRetry: 6, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
            errorRetry: { maxNumRetry: 6, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
          },
        },
        manifestLoadPolicy: {
          default: {
            maxTimeToFirstByteMs: 10000,
            maxLoadTimeMs: 20000,
            timeoutRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
            errorRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
          },
        },
        playlistLoadPolicy: {
          default: {
            maxTimeToFirstByteMs: 10000,
            maxLoadTimeMs: 20000,
            timeoutRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
            errorRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 },
          },
        },
        xhrSetup(xhr) {
          const token = sessionStorage.getItem("iptv_api_token");
          if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
        },
      });
      appState.liveHls = hls;
      hls.on(window.Hls.Events.MANIFEST_PARSED, () => video.play().catch(() => {}));
      hls.on(window.Hls.Events.FRAG_BUFFERED, () => {
        if (appState.liveConnectTimer) clearTimeout(appState.liveConnectTimer);
        appState.liveConnectTimer = null;
        preparing.hidden = true;
      });
      hls.on(window.Hls.Events.ERROR, (_event, data) => {
        if (!data.fatal) return;
        if (data.type === window.Hls.ErrorTypes.NETWORK_ERROR) {
          hls.startLoad();
          return;
        }
        if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR) {
          hls.recoverMediaError();
          return;
        }
        if (video.videoWidth && !video.paused) return;
        preparing.hidden = false;
        preparing.innerHTML = `<strong>直播连接失败</strong><small>${esc(data.reason || data.details || "请稍后重试")}</small>`;
      });
      hls.loadSource(source);
      hls.attachMedia(video);
      appState.liveConnectTimer = setTimeout(() => {
        if (appState.liveHls !== hls || video.buffered.length) return;
        if (reconnectAttempts < 1) {
          reconnectAttempts += 1;
          preparing.hidden = false;
          preparing.innerHTML = '<span class="spinner"></span><strong>直播缓冲异常，正在自动重连</strong><small>正在避开不可播放的旧分片。</small>';
          connect(true);
          return;
        }
        preparing.hidden = false;
        preparing.innerHTML = '<strong>直播暂时无法形成可播放缓冲</strong><small>线路时间轴异常，请稍后点击“重新连接”。</small>';
      }, 15000);
    } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = source;
      video.play().catch(() => {});
    } else {
      preparing.innerHTML = '<strong>当前浏览器不支持 HLS 直播</strong><small>请使用最新版 Chrome、Edge 或 Safari。</small>';
    }
  };
  appState.liveVisibilityHandler = () => {
    const hls = appState.liveHls;
    if (!hls) return;
    if (document.hidden) {
      appState.liveResumeOnVisible = !video.paused;
      video.pause();
      hls.stopLoad();
      return;
    }
    hls.startLoad(-1);
    if (appState.liveResumeOnVisible) video.play().catch(() => {});
    appState.liveResumeOnVisible = false;
  };
  document.addEventListener("visibilitychange", appState.liveVisibilityHandler);
  const markPlayable = () => {
    if (appState.liveConnectTimer) clearTimeout(appState.liveConnectTimer);
    appState.liveConnectTimer = null;
    preparing.hidden = true;
  };
  video.addEventListener("playing", markPlayable);
  video.addEventListener("canplay", markPlayable);
  video.addEventListener("timeupdate", () => {
    if (video.videoWidth && video.currentTime > 0) preparing.hidden = true;
  });
  video.addEventListener("error", () => {
    preparing.hidden = false;
    preparing.innerHTML = '<strong>直播播放失败</strong><small>可能是线路临时不可用，请重新连接。</small>';
  });
  $("#reload-live").addEventListener("click", () => connect(false));
  const loadStreams = async () => {
    const picker = $("#stream-picker");
    const select = $("#stream-select");
    const badge = $("#stream-badge");
    try {
      const data = await api(`/api/channels/${encodeURIComponent(channelId)}/streams`);
      const sources = data.sources || [];
      if (!sources.length) {
        badge.textContent = "单线路";
        select.innerHTML = '<option value="" selected>仅有一条线路</option>';
        picker.hidden = false;
        return;
      }
      const activeId = data.active_source_id;
      const kindLabel = item => SOURCE_KIND_LABELS[item.kind] || "线路";
      select.innerHTML = sources.map(item => {
        const marks = [];
        if (item.preferred) marks.push("首选");
        if (item.locked) marks.push("已锁定");
        const suffix = marks.length ? ` · ${marks.join(" / ")}` : "";
        return `<option value="${esc(item.source_id)}" ${item.source_id === activeId ? "selected" : ""}>${esc(kindLabel(item))} ${esc(item.label || item.host || "线路")}${suffix}${streamQualityLabel(item.quality)}</option>`;
      }).join("");
      select.disabled = false;
      const fallback = data.active_state === "fallback";
      badge.textContent = data.policy === "manual" ? "手动" : fallback ? "已回退" : "首选";
      badge.className = fallback ? "badge warning" : "badge info";
      picker.hidden = false;
      select.addEventListener("change", async () => {
        const sourceId = select.value;
        if (!sourceId || sourceId === activeId) return;
        select.disabled = true;
        try {
          await api(`/api/channels/${encodeURIComponent(channelId)}/source`, {
            method: "POST",
            body: { source_id: sourceId, mode: "temporary" },
          });
          toast("已临时切换线路，正在重连；首选源不会被替换");
          connect(false);
        } catch (error) {
          toast(error.message, "error");
        } finally {
          select.disabled = false;
        }
      });
    } catch (error) {
      badge.textContent = "线路信息不可用";
      picker.hidden = false;
    }
  };
  loadStreams();
  connect();
}

async function enqueueCatchupRecording(channelId, startTime, endTime, title, triggerButton = null) {
  if (triggerButton) triggerButton.disabled = true;
  try {
    const res = await api("/api/catchup/recordings", {
      method: "POST",
      body: {
        channel_id: channelId,
        start_time: startTime,
        end_time: endTime,
        program_title: title || "",
        asr_enabled: true,
        llm_enabled: true,
        push_enabled: false,
      },
    });
    if (res.deduplicated) {
      toast("该时段已存在录制任务，可直接查看进度");
    } else {
      toast("已加入回放极速采集队列，完成后将自动转写与摘要");
    }
    return res;
  } catch (error) {
    toast(error.message, "error");
    return null;
  } finally {
    if (triggerButton) triggerButton.disabled = false;
  }
}

async function openCatchupPlayer(channelId, startTime, endTime, title = "") {
  if (!channelId || !startTime || !endTime) return toast("缺少回放时间段信息", "error");
  if (appState.catchupHls) {
    appState.catchupHls.destroy();
    appState.catchupHls = null;
  }
  const sessionId = (appState.catchupSessionId || 0) + 1;
  appState.catchupSessionId = sessionId;
  const displayTitle = title || `${channelName(channelId)} 回放`;
  openModal(`在线回看 · ${displayTitle}`, `<div class="video-shell">
    <video id="catchup-player" controls preload="metadata" playsinline></video>
    <div class="video-preparing" id="catchup-preparing"><span class="spinner"></span><strong>正在连接回放流</strong><small>免落盘在线回看，通过同源签名代理播放。</small></div>
  </div>
  <div class="playback-toolbar">
    <button class="button small secondary" id="catchup-seek-back" type="button">−10 秒</button>
    <label class="speed-control"><span>播放速度</span><select class="select" id="catchup-playback-rate"><option value="0.5">0.5×</option><option value="0.75">0.75×</option><option value="1" selected>1×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option></select></label>
    <button class="button small secondary" id="catchup-seek-forward" type="button">+10 秒</button>
    <button class="button small secondary" id="catchup-retry" type="button" title="重新连接回放流并从当前进度续播">↻ 重试续播</button>
    <span class="playback-time" id="catchup-time">00:00 / --:--</span>
  </div>
  <div class="live-note">时段：${esc(formatDateTime(startTime))} — ${esc(formatTime(endTime))} · 拖动进度条可直接跳转，不占用 NAS 磁盘。</div>
  <div class="modal-actions">
    <button class="button" id="catchup-download-summary" type="button">⚡ 秒下转写摘要</button>
    <button class="button secondary" data-close-modal type="button">关闭</button>
  </div>`, true);

  const video = $("#catchup-player");
  const preparing = $("#catchup-preparing");
  const timeLabel = $("#catchup-time");
  const rateSelect = $("#catchup-playback-rate");
  const retryButton = $("#catchup-retry");
  const clock = value => {
    if (!Number.isFinite(value)) return "--:--";
    const s = Math.max(0, Math.floor(value));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = s % 60;
    return h > 0
      ? `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`
      : `${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}`;
  };
  let lastGoodTime = 0;
  let lastRecoverAt = 0;
  let autoRecoverAttempts = 0;
  let reconnecting = false;
  let recoveredBaselineTime = null;
  const MAX_AUTO_RECOVER = 2;
  const isAlive = () => appState.catchupSessionId === sessionId && video.isConnected;

  const updateTime = () => {
    if (Number.isFinite(video.currentTime) && video.currentTime > 0) {
      lastGoodTime = video.currentTime;
      if (recoveredBaselineTime !== null && video.currentTime - recoveredBaselineTime >= 10) {
        autoRecoverAttempts = 0;
        recoveredBaselineTime = null;
      }
    }
    timeLabel.textContent = `${clock(video.currentTime)} / ${clock(video.duration)}`;
  };
  video.addEventListener("timeupdate", updateTime);
  video.addEventListener("loadedmetadata", () => { updateTime(); preparing.hidden = true; });
  video.addEventListener("canplay", () => { preparing.hidden = true; });
  $("#catchup-seek-back").addEventListener("click", () => { video.currentTime = Math.max(0, video.currentTime - 10); });
  $("#catchup-seek-forward").addEventListener("click", () => {
    video.currentTime = Math.min(Number.isFinite(video.duration) ? video.duration : video.currentTime + 10, video.currentTime + 10);
  });
  rateSelect.addEventListener("change", event => { video.playbackRate = Number(event.currentTarget.value); });
  $("#catchup-download-summary").addEventListener("click", async event => {
    await enqueueCatchupRecording(channelId, startTime, endTime, title, event.currentTarget);
  });

  function showCatchupError(heading, detail) {
    preparing.hidden = false;
    const resumeLabel = lastGoodTime > 1 ? `（从 ${clock(lastGoodTime)} 续播）` : "";
    preparing.innerHTML = `<strong>${esc(heading)}</strong><small>${esc(detail)}</small>
      <div style="margin-top:10px;"><button class="button small" id="catchup-overlay-retry" type="button">↻ 重试续播${esc(resumeLabel)}</button></div>`;
    $("#catchup-overlay-retry")?.addEventListener("click", () => {
      autoRecoverAttempts = 0;
      connectCatchupStream(lastGoodTime, { isManual: true });
    });
  }

  async function connectCatchupStream(resumeSeconds = 0, { isManual = false, statusText = "" } = {}) {
    if (!isAlive() || reconnecting) return;
    reconnecting = true;
    const targetRate = Number(rateSelect.value || 1) || 1;
    const safeResume = Number.isFinite(resumeSeconds) && resumeSeconds > 0.5 ? resumeSeconds : 0;
    preparing.hidden = false;
    preparing.innerHTML = `<span class="spinner"></span><strong>${esc(statusText || (safeResume > 0 ? `正在重连并恢复至 ${clock(safeResume)}` : "正在连接回放流"))}</strong><small>免落盘在线回看，通过同源签名代理播放。</small>`;
    if (appState.catchupHls) {
      appState.catchupHls.destroy();
      appState.catchupHls = null;
    }
    let localReloadUsed = false;
    try {
      const query = new URLSearchParams({ channel_id: channelId, start_time: startTime, end_time: endTime });
      const data = await api(`/api/catchup/play?${query}`);
      if (!isAlive()) return;
      const proxyUrl = data.proxy_url;
      if (window.Hls?.isSupported()) {
        const hls = new window.Hls({
          enableWorker: true,
          lowLatencyMode: false,
          startPosition: safeResume,
          maxBufferLength: 30,
          maxMaxBufferLength: 60,
          backBufferLength: 30,
          xhrSetup(xhr) {
            const token = sessionStorage.getItem("iptv_api_token");
            if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
          },
        });
        appState.catchupHls = hls;
        hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
          if (!isAlive()) return;
          preparing.hidden = true;
          video.playbackRate = targetRate;
          if (safeResume > 0 && Math.abs((video.currentTime || 0) - safeResume) > 2) {
            try { video.currentTime = safeResume; } catch {}
          }
          if (safeResume > 0) recoveredBaselineTime = safeResume;
          video.play().catch(() => {});
        });
        hls.on(window.Hls.Events.ERROR, (_event, info) => {
          if (!isAlive() || !info.fatal) return;
          if (info.type === window.Hls.ErrorTypes.MEDIA_ERROR) {
            hls.recoverMediaError();
            return;
          }
          if (info.type === window.Hls.ErrorTypes.NETWORK_ERROR) {
            const statusCode = info.response?.code || 0;
            const nowMs = Date.now();
            // Transient non-403 hiccup: try in-place reload once before re-signing.
            if (statusCode !== 403 && !localReloadUsed) {
              localReloadUsed = true;
              hls.startLoad();
              return;
            }
            if (autoRecoverAttempts < MAX_AUTO_RECOVER && (nowMs - lastRecoverAt) >= 4000) {
              autoRecoverAttempts += 1;
              lastRecoverAt = nowMs;
              const reason = statusCode === 403 ? "令牌已刷新，正在自动续播" : `网络波动，正在自动重连 (${autoRecoverAttempts}/${MAX_AUTO_RECOVER})`;
              connectCatchupStream(lastGoodTime, { statusText: reason });
              return;
            }
            const detail = statusCode === 403
              ? "回放访问令牌已过期或上游鉴权失效，可点击重试续播，若持续失败请刷新直播源回放签名。"
              : "回放流加载中断（可能是网络抖动或上游分片不可用），可点击重试从当前位置续播。";
            showCatchupError("回放流加载失败", detail);
          }
        });
        hls.loadSource(proxyUrl);
        hls.attachMedia(video);
      } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
        video.src = proxyUrl;
        video.load();
        if (safeResume > 0) {
          video.addEventListener("loadedmetadata", () => {
            try { video.currentTime = safeResume; } catch {}
            video.playbackRate = targetRate;
            video.play().catch(() => {});
          }, { once: true });
        }
      } else {
        preparing.hidden = false;
        preparing.innerHTML = '<strong>浏览器不支持 HLS 回看</strong><small>可使用“⚡ 秒下转写摘要”落盘后再播。</small>';
      }
      if (isManual) toast(safeResume > 0 ? `正在从 ${clock(safeResume)} 重新连接回放` : "正在重新连接回放");
    } catch (error) {
      if (!isAlive()) return;
      showCatchupError("无法打开在线回看", error.message || "请求失败");
    } finally {
      reconnecting = false;
    }
  }

  retryButton.addEventListener("click", () => {
    autoRecoverAttempts = 0;
    connectCatchupStream(lastGoodTime, { isManual: true });
  });

  await connectCatchupStream(0);
}

function openCustomCatchupModal(channels, defaultChannelId = null) {
  const catchupChannels = channels.filter(c => c.catchup?.enabled);
  const options = catchupChannels.length ? catchupChannels : channels;
  const now = new Date();
  const endDefault = new Date(now.getTime() - 10 * 60000);
  const startDefault = new Date(endDefault.getTime() - 30 * 60000);
  const fmtTime = d => `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  const selectedId = (defaultChannelId && options.some(c => c.channel_id === defaultChannelId))
    ? defaultChannelId
    : (options[0]?.channel_id || "");

  openModal("自定义历史回放 / 提取", `<form id="custom-catchup-form" class="form-grid">
    ${!catchupChannels.length ? '<div class="notice warning wide">当前尚未有频道绑定回放源，请先到「直播源管理 → 导入 M3U / 回放源」绑定。</div>' : ""}
    <label class="field wide"><span>频道</span><select class="select" name="channel_id" required>${channelOptions(options, selectedId, false)}</select></label>
    <label class="field"><span>日期</span><input class="input" type="date" name="date" required value="${localDateValue(startDefault)}"></label>
    <label class="field"><span>开始时间</span><input class="input" type="time" name="start_hm" required value="${fmtTime(startDefault)}"></label>
    <label class="field"><span>结束时间</span><input class="input" type="time" name="end_hm" required value="${fmtTime(endDefault)}"></label>
    <label class="field wide"><span>自定义标题（可选）</span><input class="input" name="program_title" maxlength="200" placeholder="留空自动生成，如：CCTV-1 回放 19:00–19:30"></label>
    <p class="form-hint wide">无 EPG 或跨节目边界时可直接指定历史时段（单次最长 6 小时，须在频道回放天数窗口内）。</p>
    <div class="modal-actions wide">
      <button class="button secondary" data-close-modal type="button">取消</button>
      <button class="button secondary" type="button" id="custom-catchup-play">▶ 在线回看</button>
      <button class="button" type="submit">⚡ 秒下转写摘要</button>
    </div>
  </form>`);

  const resolveRange = () => {
    const form = $("#custom-catchup-form");
    const data = new FormData(form);
    const chId = data.get("channel_id");
    const day = data.get("date");
    const startHm = data.get("start_hm");
    const endHm = data.get("end_hm");
    const title = (data.get("program_title") || "").trim();
    const start = new Date(`${day}T${startHm}:00`);
    let end = new Date(`${day}T${endHm}:00`);
    if (end <= start) end = new Date(end.getTime() + 24 * 3600 * 1000);
    return { chId, startIso: start.toISOString(), endIso: end.toISOString(), title };
  };

  $("#custom-catchup-play").addEventListener("click", () => {
    const { chId, startIso, endIso, title } = resolveRange();
    closeModal();
    openCatchupPlayer(chId, startIso, endIso, title || `${channelName(chId)} 自定义回放`);
  });

  $("#custom-catchup-form").addEventListener("submit", async event => {
    event.preventDefault();
    const { chId, startIso, endIso, title } = resolveRange();
    const res = await enqueueCatchupRecording(chId, startIso, endIso, title);
    if (res) {
      closeModal();
      renderRoute();
    }
  });
}

async function openSummaryDetail(summaryId, initialScroll = 0, fromStack = false) {
  const ctx = {
    restore: scrollTop => openSummaryDetail(summaryId, scrollTop, true),
    chapters: [],
  };
  openModal("摘要详情", '<div class="page-loading"><span class="spinner"></span></div>', true, {
    fromStack,
    context: ctx,
  });
  try {
    const row = await api(`/api/summaries/${summaryId}`);
    ctx.chapters = row.chapters || [];
    const recId = idOf(row.recording_id);
    const playable = Boolean(recId) && row.recording_playable !== false;
    $("#modal-title").textContent = row.program_title || "摘要详情";
    $("#modal-body").innerHTML = `<div class="detail-stack"><div class="meta-row"><span class="badge info">${esc(row.channel_id)}</span><span>${esc(formatDateTime(row.start_time || row.created_at))}</span></div>${summarySections(row, row.transcript, { recordingId: recId, title: row.program_title, durationSec: row.recording_duration_sec, playable })}<div class="button-row">${recId ? `<button class="button" data-summary-play>▶ 播放关联录像</button><button class="button secondary" data-analysis-regenerate="${esc(recId)}">重新生成摘要</button>` : ""}</div></div>`;
    $("[data-summary-play]")?.addEventListener("click", () => playInModalOrInline(recId, row.program_title, 0, null, true));
    if (initialScroll > 0) $("#modal-body").scrollTop = initialScroll;
  } catch (error) { $("#modal-body").innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
}

function openChannelCreateForm() {
  const rowHtml = (index, value = {}) => `
    <div class="source-input-row" data-source-row>
      <input class="input" name="source_url" required placeholder="http://... 或 https://..." value="${esc(value.url || "")}">
      <input class="input" name="source_name" maxlength="100" placeholder="线路名称（可选，如：官方组播）" value="${esc(value.name || "")}">
      <label class="inline-check"><input type="radio" name="primary_index" value="${index}" ${index === 0 ? "checked" : ""}> 首选</label>
      <button class="button small ghost" type="button" data-remove-source ${index === 0 ? "hidden" : ""}>移除</button>
    </div>`;
  openModal("添加频道", `<form id="channel-create-form" class="form-grid">
    <label class="field wide"><span>频道 ID</span><input class="input" name="channel_id" required maxlength="100" placeholder="自定义 ID，避免与内置频道冲突（如 MY-TV-1）"></label>
    <label class="field wide"><span>频道名称</span><input class="input" name="name" required maxlength="100" placeholder="例如：我的频道"></label>
    <div class="field wide"><span>直播线路</span>
      <div id="source-inputs" class="source-input-list">${rowHtml(0)}</div>
      <button class="button small secondary" type="button" id="add-source-row">＋ 添加备用线路</button>
      <p class="form-hint">第一条选中的线路会锁定为首选源；其他线路作为备用，首选不可用时自动回退。内置频道同步不会修改这里的地址。</p>
    </div>
    <label class="field"><span>分类</span><select class="select" name="category">${["央视频道","卫视频道","国际频道","地方与其他"].map(c => `<option value="${esc(c)}">${esc(c)}</option>`).join("")}</select></label>
    <label class="field"><span>状态</span><select class="select" name="enabled"><option value="true" selected>启用</option><option value="false">禁用</option></select></label>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button">取消</button><button class="button" type="submit">添加</button></div>
  </form>`);
  const container = $("#source-inputs");
  const renumber = () => {
    $$("[data-source-row]", container).forEach((row, index) => {
      row.querySelector("[name=primary_index]").value = String(index);
      row.querySelector("[data-remove-source]").hidden = index === 0;
    });
  };
  $("#add-source-row").addEventListener("click", () => {
    if ($$("[data-source-row]", container).length >= 20) return toast("最多添加 20 条线路", "error");
    container.insertAdjacentHTML("beforeend", rowHtml($$("[data-source-row]", container).length));
    renumber();
  });
  container.addEventListener("click", event => {
    const remove = event.target.closest("[data-remove-source]");
    if (!remove) return;
    remove.closest("[data-source-row]").remove();
    renumber();
  });
  $("#channel-create-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const sources = [];
    $$("[data-source-row]", container).forEach(row => {
      const url = row.querySelector("[name=source_url]").value.trim();
      if (!url) return;
      sources.push({ url, name: row.querySelector("[name=source_name]").value.trim() });
    });
    if (!sources.length) return toast("请至少填写一条直播源 URL", "error");
    const primaryIndex = Number(data.get("primary_index") || 0);
    if (primaryIndex > 0) {
      const [primary] = sources.splice(primaryIndex, 1);
      sources.unshift(primary);
    }
    try {
      await api("/api/channels", { method: "POST", body: {
        channel_id: data.get("channel_id").trim(),
        name: data.get("name").trim(),
        sources,
        category: data.get("category"),
        enabled: data.get("enabled") === "true",
      }});
      toast("频道已添加"); closeModal(); appState.channels = null; renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

function openChannelAdminForm(channel) {
  openModal(`编辑频道 · ${esc(channel.channel_id)}`, `<form id="channel-admin-form" class="form-grid">
    <label class="field wide"><span>显示名称</span><input class="input" name="name_override" maxlength="100" value="${esc(channel.name_override || "")}" placeholder="${esc(channel.name)}（留空则用原始名称）"></label>
    <label class="field"><span>分类</span><select class="select" name="category_override"><option value="">（默认：${esc(channel.category)}）</option>${["央视频道","卫视频道","国际频道","地方与其他"].map(c => `<option value="${esc(c)}" ${channel.category_override === c ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></label>
    <label class="field"><span>排序权重</span><input class="input" name="sort_weight" type="number" value="${channel.sort_weight ?? ""}" placeholder="留空=默认按名称，数字大排前"></label>
    <div class="field"><span>当前状态</span><p class="meta-row">${channel.disabled === true ? '<span class="badge">已禁用</span>' : '<span class="badge success">启用</span>'}</p></div>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button">取消</button><button class="button" type="submit">保存</button></div>
  </form>`);
  $("#channel-admin-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const body = {};
    const nameOverride = data.get("name_override").trim();
    const categoryOverride = data.get("category_override");
    const sortWeight = data.get("sort_weight").trim();
    body.name_override = nameOverride || null;
    body.category_override = categoryOverride || null;
    body.sort_weight = sortWeight === "" ? null : Number(sortWeight);
    try {
      await api(`/api/channels/${encodeURIComponent(channel.channel_id)}`, { method: "PATCH", body });
      toast("频道已更新"); closeModal(); renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

async function openChannelDetail(channelId) {
  openModal("频道详情", '<div class="page-loading"><span class="spinner"></span></div>', true);
  try {
    const detail = await api(`/api/channels/${encodeURIComponent(channelId)}/detail`);
    const row = detail.channel;
    $("#modal-title").textContent = `${row.name} · ${channelId}`;
    const streams = detail.streams?.sources || [];
    const renderSources = () => streams.map((s, i) => `<tr>
        <td>${s.preferred ? '<span class="badge success">首选</span>' : ""}${s.locked && !s.preferred ? '<span class="badge info">已锁定</span>' : ""}${s.current && !s.preferred ? '<span class="badge warning">当前</span>' : ""}${!s.enabled ? '<span class="badge">已禁用</span>' : ""}<br><small>${esc(s.label || "")}</small></td>
        <td><span title="${esc(s.url)}">${esc((() => { try { return new URL(s.url).host; } catch { return s.url; } })())}</span>${s.quality?.valid === false ? `<small class="danger">${esc(shorten(s.quality?.error || "不可用", 40))}</small>` : ""}</td>
        <td><span class="badge">${esc(SOURCE_KIND_LABELS[s.kind] || "线路")}</span></td>
        <td><div class="table-actions">${!s.preferred && s.origin !== "seed" ? `<button class="button small secondary" data-detail-preferred="${esc(s.source_id)}">设为首选</button>` : ""}${s.origin !== "seed" ? `<button class="button small danger" data-detail-delete="${esc(s.source_id)}">删除</button>` : ""}</div></td>
      </tr>`).join("");
    $("#modal-body").innerHTML = `<div class="detail-stack">
      <dl class="definition-grid">
        <div><dt>频道</dt><dd>${esc(row.name)}</dd></div>
        <div><dt>分类</dt><dd>${esc(row.category)}</dd></div>
        <div><dt>EPG 匹配</dt><dd>${detail.epg?.matched ? `<span class="badge success">已匹配 · ${detail.epg.program_count} 条节目</span>` : '<span class="badge">未匹配</span>'}</dd></div>
        <div><dt>线路数</dt><dd>${streams.length} 条</dd></div>
        <div><dt>回放能力</dt><dd>${row.catchup?.enabled ? (row.catchup.health === "auth_expired" ? '<span class="badge danger">鉴权失效</span>' : `<span class="badge success">${esc(row.catchup.days || 7)} 天 (${esc(row.catchup.mode || "default")})</span>`) : '<span class="badge">未配置</span>'}</dd></div>
      </dl>
      <section class="detail-section"><h3>直播线路</h3>
        <div class="button-row" style="margin-bottom:8px"><button class="button small secondary" type="button" data-detail-add-source>＋ 新增线路</button></div>
        ${streams.length ? `<table class="data-table"><thead><tr><th>线路</th><th>域名</th><th>类型</th><th></th></tr></thead><tbody>${renderSources()}</tbody></table>` : "<p>暂无线路</p>"}
      </section>
      <section class="detail-section"><h3>近 10 条录制</h3>${detail.recent_recordings?.length ? detail.recent_recordings.map(r => `<p class="meta-row"><span class="badge ${r.status === "completed" || r.status === "summarized" ? "success" : ""}">${esc(r.status)}</span><span>${esc(r.program_title || "—")}</span><span>${esc(formatDateTime(r.start_time))}</span></p>`).join("") : "<p>暂无录制</p>"}</section>
    </div>`;
    $("#modal-body").addEventListener("click", async event => {
      const preferred = event.target.closest("[data-detail-preferred]");
      const del = event.target.closest("[data-detail-delete]");
      const add = event.target.closest("[data-detail-add-source]");
      if (preferred) {
        try {
          await api(`/api/sources/${encodeURIComponent(preferred.dataset.detailPreferred)}/preferred`, { method: "POST" });
          toast("已设为首选并锁定"); await openChannelDetail(channelId);
        } catch (error) { toast(error.message, "error"); }
        return;
      }
      if (del) {
        const source = streams.find(item => item.source_id === del.dataset.detailDelete);
        if (!confirm(`确定删除线路「${source?.label || source?.url}」？`)) return;
        try {
          await api(`/api/sources/${encodeURIComponent(source.source_id)}`, { method: "DELETE" });
          toast("线路已删除"); await openChannelDetail(channelId);
        } catch (error) { toast(error.message, "error"); }
        return;
      }
      if (add) {
        const url = prompt("新的直播源 URL（http/https）：");
        if (!url) return;
        try {
          await api("/api/sources", { method: "POST", body: { name: `${row.name} 线路`, url: url.trim(), channel_id: channelId } });
          toast("线路已添加"); await openChannelDetail(channelId);
        } catch (error) { toast(error.message, "error"); }
      }
    });
  } catch (error) { $("#modal-body").innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
}

const SOURCE_KIND_LABELS = {
  udpxy: "组播",
  m3u: "HLS",
  custom: "自定义",
  backup_m3u: "备用M3U",
  legacy: "旧线路",
};

const SOURCE_ORIGIN_LABELS = {
  seed: "IPTV-API 同步",
  custom: "用户自定义",
  import: "M3U 导入",
  migration: "历史迁移",
};

function bindSourceDelegation(rows, channels) {
  const view = $("#view");
  if (view._sourceClick) view.removeEventListener("click", view._sourceClick);
  if (view._sourceChange) view.removeEventListener("change", view._sourceChange);
  view._sourceClick = event => handleSourceActions(event, rows, channels);
  view._sourceChange = event => {
    const bind = event.target.closest("[data-bind-source]");
    if (!bind || !bind.value) return;
    api(`/api/sources/${encodeURIComponent(bind.dataset.bindSource)}`, { method: "PATCH", body: { channel_id: bind.value } })
      .then(() => { toast("线路已绑定到频道"); renderRoute(); })
      .catch(error => toast(error.message, "error"));
  };
  view.addEventListener("click", view._sourceClick);
  view.addEventListener("change", view._sourceChange);
}

async function handleSourceActions(event, rows, channels) {
  const test = event.target.closest("[data-source-test]");
  const preferred = event.target.closest("[data-source-preferred]");
  const use = event.target.closest("[data-source-use]");
  const toggle = event.target.closest("[data-source-toggle]");
  const edit = event.target.closest("[data-source-edit]");
  const del = event.target.closest("[data-source-delete]");
  if (test) return testSourceUrl(test.dataset.sourceTest, test.dataset.sourceName, test.dataset.sourceId || null);
  if (preferred) {
    if (!confirm("设为该频道的首选源后，它会锁定并排在第一位。确定继续？")) return;
    try {
      await api(`/api/sources/${encodeURIComponent(preferred.dataset.sourcePreferred)}/preferred`, { method: "POST" });
      toast("已设为首选并锁定"); renderRoute();
    } catch (error) { toast(error.message, "error"); }
    return;
  }
  if (use) {
    try {
      await api(`/api/sources/${encodeURIComponent(use.dataset.sourceUse)}/activate`, { method: "POST", body: { mode: "temporary" } });
      toast("已临时切换；首选源保持不变"); renderRoute();
    } catch (error) { toast(error.message, "error"); }
    return;
  }
  if (toggle) {
    try {
      await api(`/api/sources/${encodeURIComponent(toggle.dataset.sourceToggle)}`, { method: "PATCH", body: { enabled: toggle.dataset.sourceEnabled === "true" } });
      toast("线路状态已更新"); renderRoute();
    } catch (error) { toast(error.message, "error"); }
    return;
  }
  if (edit) {
    const row = rows.find(item => item.source_id === edit.dataset.sourceEdit);
    return openSourceForm(channels, row);
  }
  if (del) {
    const row = rows.find(item => item.source_id === del.dataset.sourceDelete);
    if (!confirm(`确定删除线路「${row?.label || row?.url}」？`)) return;
    try {
      await api(`/api/sources/${encodeURIComponent(row.source_id)}`, { method: "DELETE" });
      toast("线路已删除"); renderRoute();
    } catch (error) { toast(error.message, "error"); }
  }
}

function openSourceForm(channels, existing = null) {
  openModal(existing ? "编辑直播线路" : "添加单条直播线路", `<form id="source-form" class="form-grid">
    <label class="field wide"><span>线路名称</span><input class="input" name="name" required maxlength="100" value="${esc(existing?.label || "")}" placeholder="例如：CCTV-1 备用线路"></label>
    <label class="field wide"><span>线路 URL</span><input class="input" name="url" required value="${esc(existing?.url || "")}" placeholder="http://... 或 https://..."></label>
    <label class="field wide"><span>绑定频道（可选）</span><select class="select" name="channel_id"><option value="">暂不绑定</option>${channels.map(c => `<option value="${esc(c.channel_id)}" ${c.channel_id === (existing?.channel_id || "") ? "selected" : ""}>${esc(c.name || c.channel_id)}</option>`).join("")}</select></label>
    <label class="field wide"><span>备注</span><input class="input" name="note" maxlength="200" value="${esc(existing?.note || "")}" placeholder="可选，例如：主用线路、1080p"></label>
    <label class="field"><span>状态</span><select class="select" name="enabled"><option value="true" ${existing?.enabled !== false ? "selected" : ""}>启用</option><option value="false" ${existing?.enabled === false ? "selected" : ""}>禁用</option></select></label>
    ${!existing ? '<label class="field"><span>优先级</span><label class="check" style="margin-top:8px"><input type="checkbox" name="set_preferred"> 同时设为该频道首选源</label></label>' : ""}
    <p class="form-hint wide">${existing ? "编辑仅修改当前线路，不会影响其他线路。" : "未勾选「设为首选」时将作为备用线路加入；勾选后会立即锁定为该频道首选源。"}</p>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button">取消</button><button class="button" type="submit">${existing ? "保存" : "添加"}</button></div>
  </form>`);
  $("#source-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const body = {
      name: data.get("name").trim(),
      url: data.get("url").trim(),
      note: data.get("note").trim(),
      enabled: data.get("enabled") === "true",
      channel_id: data.get("channel_id") || null,
      ...(!existing ? { set_preferred: data.has("set_preferred") } : {}),
    };
    try {
      await api(existing ? `/api/sources/${encodeURIComponent(existing.source_id)}` : "/api/sources", { method: existing ? "PATCH" : "POST", body });
      toast(existing ? "线路已更新" : (body.set_preferred && body.channel_id ? "线路已添加并设为首选" : "线路已添加")); closeModal(); renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

function openImportForm(options = {}) {
  const existingChannelCount = Number(options.channelCount ?? (appState.channels || []).length);
  const defaultMode = options.defaultMode || (existingChannelCount === 0 ? "preferred_live" : "catchup_only");
  const defaultCreateMissing = existingChannelCount === 0;
  openModal("导入 M3U / TXT 直播源与回放源", `<form id="import-form" class="form-grid">
    <div class="field wide">
      <span>来源方式</span>
      <div class="button-row" id="import-input-tabs">
        <button class="button small" type="button" data-import-tab="file">📁 上传本地文件</button>
        <button class="button small secondary" type="button" data-import-tab="paste">📋 粘贴文本</button>
        <button class="button small secondary" type="button" data-import-tab="url">🔗 订阅地址 / URL</button>
      </div>
    </div>
    <div class="field wide" data-import-pane="file">
      <span>选择本地 .m3u / .m3u8 / .txt 文件</span>
      <label class="file-dropzone" id="import-dropzone">
        <input type="file" id="import-file-input" accept=".m3u,.m3u8,.txt,text/plain,audio/x-mpegurl,application/vnd.apple.mpegurl" hidden>
        <strong id="import-file-label">点击选择文件，或将 M3U / TXT 拖放到此处</strong>
        <small id="import-file-meta">支持标准 M3U（含 catchup-source 回放属性）及 IPTV TXT 分组格式，最大 10 MB</small>
      </label>
    </div>
    <label class="field wide" data-import-pane="paste" hidden>
      <span>直接粘贴 M3U 或 TXT 列表内容</span>
      <textarea class="input" name="paste_content" rows="5" placeholder="#EXTM3U&#10;#EXTINF:-1 tvg-id=&quot;CCTV-1&quot; ...,CCTV-1&#10;http://..."></textarea>
    </label>
    <label class="field wide" data-import-pane="url" hidden>
      <span>HTTP(S) 订阅地址（也兼容容器内路径）</span>
      <input class="input" name="source" placeholder="https://example.com/channels.m3u">
    </label>
    <label class="field"><span>导入用途</span>
      <select class="select" name="import_mode" id="import-mode-select">
        <option value="catchup_only" ${defaultMode === "catchup_only" ? "selected" : ""}>仅绑定回放源模板（零侵入直播源）</option>
        <option value="backup_live" ${defaultMode === "backup_live" ? "selected" : ""}>导入为备用直播源（保留现有首选）</option>
        <option value="preferred_live" ${defaultMode === "preferred_live" ? "selected" : ""}>导入并设为首选直播源（批量切换/首次建库）</option>
      </select>
    </label>
    <label class="field"><span>批次名称（便于后续整批管理/删除）</span>
      <input class="input" name="batch_name" maxlength="60" placeholder="留空自动使用文件名，如：家庭回放源">
    </label>
    <label class="field wide" id="import-create-missing-wrap" ${defaultMode === "catchup_only" ? "hidden" : ""}>
      <label class="check"><input type="checkbox" name="create_missing_channels" ${defaultCreateMissing ? "checked" : ""}> 若列表中频道尚未创建，则自动新建频道（新用户首次导入勾选此项）</label>
    </label>
    <label class="field wide"><span>频道匹配方式</span>
      <div class="inline-checks">
        <label><input type="checkbox" name="match" value="tvg_id" checked> tvg-id</label>
        <label><input type="checkbox" name="match" value="name" checked> 名称</label>
        <label><input type="checkbox" name="match" value="normalized_name" checked> 归一化名称</label>
      </div>
    </label>
    <p class="form-hint wide" id="import-mode-hint"></p>
    <div id="import-preview" class="wide"></div>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button">取消</button><button class="button" type="button" id="import-preview-btn">预览匹配结果</button><button class="button secondary" type="button" id="import-apply-btn" disabled>确认导入</button></div>
  </form>`, true);

  let activeTab = "file";
  let uploadedText = "";
  let uploadedFilename = "";
  let lastPayload = null;

  const updateHint = () => {
    const mode = $("#import-mode-select").value;
    $("#import-create-missing-wrap").hidden = mode === "catchup_only";
    const hints = {
      catchup_only: "只提取 M3U 中的 catchup / catchup-source 属性绑定到已有频道，绝不改动任何直播线路或首选源；敏感鉴权参数自动脱敏。",
      backup_live: "新增为独立来源批次的备用直播线路，不会替换现有锁定首选；若含回放属性且频道尚未绑定回放，会顺带绑定。",
      preferred_live: "新增/复用该批次线路并将其锁定为匹配频道的首选源（适合新用户首次建库或整批切换主线路）；随时可在批次列表中回切或整批删除。",
    };
    $("#import-mode-hint").textContent = hints[mode] || "";
  };
  updateHint();
  $("#import-mode-select").addEventListener("change", updateHint);

  const switchTab = tab => {
    activeTab = tab;
    $$("[data-import-tab]").forEach(btn => {
      const isCurrent = btn.dataset.importTab === tab;
      btn.classList.toggle("secondary", !isCurrent);
    });
    $$("[data-import-pane]").forEach(pane => {
      pane.hidden = pane.dataset.importPane !== tab;
    });
  };
  $("#import-input-tabs").addEventListener("click", event => {
    const btn = event.target.closest("[data-import-tab]");
    if (btn) switchTab(btn.dataset.importTab);
  });

  const handleFile = async file => {
    if (!file) return;
    if (file.size > 10 * 1024 * 1024) return toast("文件超过 10 MB 上限", "error");
    uploadedText = await file.text();
    uploadedFilename = file.name || "upload.m3u";
    $("#import-file-label").textContent = `已选择：${uploadedFilename}`;
    $("#import-file-meta").textContent = `大小 ${formatBytes(file.size)} · 点击可重新选择`;
    const batchInput = $("#import-form [name=batch_name]");
    if (batchInput && !batchInput.value.trim()) {
      batchInput.value = uploadedFilename.replace(/\.[^.]+$/, "").slice(0, 60);
    }
  };
  const fileInput = $("#import-file-input");
  const dropzone = $("#import-dropzone");
  fileInput.addEventListener("change", () => handleFile(fileInput.files?.[0]).catch(err => toast(err.message, "error")));
  dropzone.addEventListener("dragover", event => { event.preventDefault(); dropzone.classList.add("dragover"); });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
  dropzone.addEventListener("drop", event => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
    handleFile(event.dataTransfer?.files?.[0]).catch(err => toast(err.message, "error"));
  });

  const collect = () => {
    const mode = $("#import-mode-select").value;
    const match = [...document.querySelectorAll("#import-form [name=match]:checked")].map(item => item.value);
    const batch_name = $("#import-form [name=batch_name]").value.trim() || null;
    const create_missing_channels = mode !== "catchup_only" && $("#import-form [name=create_missing_channels]").checked;
    const base = { import_mode: mode, match, batch_name, create_missing_channels };
    if (activeTab === "file") {
      return { ...base, content: uploadedText, filename: uploadedFilename || null, source: null };
    }
    if (activeTab === "paste") {
      return { ...base, content: $("#import-form [name=paste_content]").value, filename: null, source: null };
    }
    return { ...base, source: $("#import-form [name=source]").value.trim(), content: null, filename: null };
  };

  const actionBadge = row => {
    if (row.action === "create_channel") return '<span class="badge success">新建频道 + 首选</span>';
    if (row.action === "create") return '<span class="badge success">新增线路</span>';
    if (row.action === "promote") return '<span class="badge info">升级为首选</span>';
    if (row.action === "update_catchup") return `<span class="badge success">绑定回放 (${esc(row.catchup_days || 7)}天)</span>`;
    if (row.action === "exists") return '<span class="badge">已存在</span>';
    if (row.action === "no_catchup") return '<span class="badge">无回放属性</span>';
    return '<span class="badge warning">未匹配</span>';
  };

  $("#import-preview-btn").addEventListener("click", async () => {
    const body = collect();
    if (!body.source && !(body.content || "").trim()) {
      return toast(activeTab === "file" ? "请先选择本地 M3U / TXT 文件" : activeTab === "paste" ? "请先粘贴列表内容" : "请填写订阅地址", "error");
    }
    $("#import-preview").innerHTML = '<div class="page-loading"><span class="spinner"></span><p>正在解析并匹配频道…</p></div>';
    try {
      const result = await api("/api/sources/import", { method: "POST", body: { ...body, dry_run: true } });
      lastPayload = body;
      const counts = result.counts || {};
      const batchLabel = result.batch_name || "M3U 导入";
      const badges = body.import_mode === "catchup_only"
        ? `<span class="badge info">批次：${esc(batchLabel)}</span><span class="badge success">可绑定回放 ${counts.update_catchup || 0}</span><span class="badge">已一致 ${counts.exists || 0}</span><span class="badge">无回放属性 ${counts.no_catchup || 0}</span><span class="badge warning">未匹配 ${counts.unbound || 0}</span>`
        : `<span class="badge info">批次：${esc(batchLabel)}</span>${counts.create_channel ? `<span class="badge success">新建频道 ${counts.create_channel}</span>` : ""}<span class="badge success">新增线路 ${counts.create || 0}</span>${counts.promote ? `<span class="badge info">升级首选 ${counts.promote}</span>` : ""}<span class="badge">已存在 ${counts.exists || 0}</span><span class="badge warning">未匹配 ${counts.unbound || 0}</span>`;
      $("#import-preview").innerHTML = `<div class="meta-row">${badges}</div>
        <div class="data-table-wrap" style="max-height:260px;overflow:auto"><table class="data-table"><thead><tr><th>线路名称</th><th>目标频道</th><th>匹配方式</th><th>结果</th></tr></thead><tbody>${(result.rows || []).slice(0, 80).map(row => `<tr><td>${esc(shorten(row.name, 40))}</td><td>${esc(row.channel_name || row.channel_id || "—")}</td><td>${esc(row.matched_by || "未匹配")}</td><td>${actionBadge(row)}</td></tr>`).join("")}</tbody></table></div>`;
      const actionable = (counts.create || 0) + (counts.create_channel || 0) + (counts.promote || 0) + (counts.update_catchup || 0);
      $("#import-apply-btn").disabled = actionable <= 0;
    } catch (error) {
      $("#import-preview").innerHTML = `<p class="danger">${esc(error.message)}</p>`;
      $("#import-apply-btn").disabled = true;
    }
  });

  $("#import-apply-btn").addEventListener("click", async () => {
    if (!lastPayload) return;
    const btn = $("#import-apply-btn");
    btn.disabled = true;
    try {
      const result = await api("/api/sources/import", { method: "POST", body: { ...lastPayload, dry_run: false } });
      if (lastPayload.import_mode === "catchup_only") {
        toast(`已为 ${result.catchup_updated || 0} 个频道绑定回放模板（批次：${result.batch_name || ""}）`);
      } else {
        const parts = [];
        if (result.channels_created) parts.push(`新建 ${result.channels_created} 个频道`);
        if (result.created) parts.push(`新增 ${result.created} 条线路`);
        if (result.promoted) parts.push(`设为首选 ${result.promoted} 个频道`);
        if (result.catchup_updated) parts.push(`顺带绑定 ${result.catchup_updated} 个回放源`);
        toast(parts.length ? `导入完成：${parts.join("，")}` : "没有可变更的线路");
      }
      appState.channels = null;
      closeModal();
      renderRoute();
    } catch (error) {
      toast(error.message, "error");
      btn.disabled = false;
    }
  });
}

function openCatchupAuthRefreshForm() {
  openModal("批量刷新回放鉴权参数", `<form id="catchup-refresh-form" class="form-grid">
    <label class="field wide"><span>方式一：粘贴一条新的示例回放 URL（推荐，自动提取敏感参数）</span><input class="input" name="sample_url" placeholder="http://.../index.m3u8?accountinfo=...&token=..."></label>
    <label class="field"><span>方式二：参数名（可选覆盖）</span><input class="input" name="param_name" placeholder="例如：accountinfo 或 token"></label>
    <label class="field"><span>参数新值</span><input class="input" name="param_value" type="password" autocomplete="new-password" placeholder="粘贴新的签名值"></label>
    <p class="form-hint wide">系统将批量替换所有已绑定回放模板中的对应查询参数（保留时间占位符原样），并自动清除 <code>auth_expired</code> 失效状态。</p>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button">取消</button><button class="button" type="submit">立即批量刷新</button></div>
  </form>`);
  $("#catchup-refresh-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const body = {
      sample_url: (data.get("sample_url") || "").trim() || null,
      param_name: (data.get("param_name") || "").trim() || null,
      param_value: (data.get("param_value") || "").trim() || null,
    };
    try {
      const result = await api("/api/sources/catchup/refresh-auth", { method: "POST", body });
      toast(`已刷新 ${result.updated || 0} 个频道的回放参数（${(result.param_names || []).join(", ")}）`);
      appState.channels = null;
      closeModal();
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

async function testSourceUrl(url, channelId, sourceId = null) {
  openModal("线路测试", '<div class="page-loading"><span class="spinner"></span><p>正在探测线路…</p></div>', true);
  $("#modal-title").textContent = `测试 · ${channelId}`;
  try {
    const body = sourceId ? { source_id: sourceId } : { url };
    const result = await api("/api/sources/test", { method: "POST", body });
    const seg = result.first_segment;
    $("#modal-body").innerHTML = `<div class="detail-stack">
      <dl class="definition-grid">
        <div><dt>结果</dt><dd>${result.ok ? '<span class="badge success">可用</span>' : '<span class="badge danger">不可用</span>'}</dd></div>
        <div><dt>HTTP 状态</dt><dd>${esc(result.status ?? "—")}</dd></div>
        <div><dt>耗时</dt><dd>${esc(result.elapsed_ms)} ms</dd></div>
        <div><dt>首分片</dt><dd>${seg ? `${esc(seg.status)} · ${esc(seg.size_bytes)} B · ${esc(seg.elapsed_ms)} ms` : (seg?.error ? `失败：${esc(seg.error)}` : "无")}</dd></div>
      </dl>
      ${result.error ? `<div class="notice warning">${esc(result.error)}</div>` : ""}
      <div class="button-row"><button class="button secondary" data-close-modal type="button">关闭</button></div>
    </div>`;
    $("[data-close-modal]")?.addEventListener("click", closeModal);
  } catch (error) { $("#modal-body").innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
}

function fieldTip(tip) {
  return tip ? `<small class="field-tip">${esc(tip)}</small>` : "";
}
function managedInput(label, name, value, type="text", extra="", tip="") {
  return `<label class="field"><span>${esc(label)}</span><input class="input" name="${esc(name)}" type="${esc(type)}" value="${esc(value ?? "")}" ${extra}>${fieldTip(tip)}</label>`;
}
function managedSelect(label, name, value, options, tip="") {
  const opts = options.map(([v, text]) => `<option value="${esc(v)}" ${String(value ?? "") === String(v) ? "selected" : ""}>${esc(text)}</option>`).join("");
  return `<label class="field"><span>${esc(label)}</span><select class="select" name="${esc(name)}">${opts}</select>${fieldTip(tip)}</label>`;
}
function managedSecret(label, name, hasValue, tip="") {
  return `<label class="field"><span>${esc(label)}</span><input class="input" name="${esc(name)}" type="password" autocomplete="new-password" placeholder="${hasValue ? "已保存，留空则不修改" : "未设置"}">${fieldTip(tip)}</label>`;
}
function managedPanel(section, title, hint, fields) {
  return `<section class="panel"><div class="panel-header"><h2>${esc(title)}</h2></div><div class="panel-body">
    <form class="form-grid managed-settings-form" data-section="${esc(section)}">${fields}
      <div class="button-row wide"><button class="button" type="submit">保存${esc(title)}</button></div>
      <p class="form-hint wide">${esc(hint)}</p>
    </form></div></section>`;
}
function managedPayload(form) {
  const payload = {};
  for (const element of form.elements) {
    if (!element.name || element.disabled || element.type === "submit") continue;
    if (element.type === "checkbox") { payload[element.name] = element.checked; continue; }
    if (element.type === "number") {
      const raw = element.value.trim();
      if (raw !== "") payload[element.name] = Number(raw);
      continue;
    }
    if (element.type === "password" && !element.value) continue;
    if (element.tagName === "SELECT" && (element.value === "true" || element.value === "false") && element.dataset.bool === "1") {
      payload[element.name] = element.value === "true";
      continue;
    }
    payload[element.name] = element.value;
  }
  return payload;
}
function bindManagedForms() {
  $$(".managed-settings-form").forEach(form => {
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const button = form.querySelector('button[type="submit"]');
      button.disabled = true;
      try {
        await api(`/api/settings/managed/${form.dataset.section}`, { method: "PATCH", body: managedPayload(form) });
        toast("配置已保存。多数项下一轮任务生效，详见页面说明");
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
      finally { button.disabled = false; }
    });
  });
}

async function renderRoute() {
  closeModal(true);
  const token = ++appState.renderToken;
  const route = (location.hash.replace(/^#\//, "") || "epg").split("?")[0];
  const current = routeMeta[route] ? route : "epg";
  const [title, eyebrow] = routeMeta[current];
  $("#page-title").textContent = title;
  $("#page-eyebrow").textContent = eyebrow;
  $$(`[data-route]`).forEach(link => link.classList.toggle("active", link.dataset.route === current));
  clearTimeout(appState.recordingRefreshTimer);
  const previousView=$("#view"); previousView.replaceWith(previousView.cloneNode(false));
  loading();
  const renderers = { epg: renderEpg, channels: renderChannelsAdmin, sources: renderSources, subscriptions: renderSubscriptions, recordings: renderRecordings, summaries: renderSummaries, bookmarks: renderBookmarks, status: renderStatus, system: renderSystem,
    watch: () => renderWatch(), "watch-terms": () => renderWatchTerms(), "watch-storage": () => renderWatchStorage() };
  try {
    const extension = appState.extensionPages?.[current];
    if (extension) await renderExtension(extension);
    else await renderers[current]();
    if (token === appState.renderToken) $("#view").focus({ preventScroll: true });
  } catch (error) {
    if (token === appState.renderToken) renderError(error);
  }
}

async function checkHealth() {
  const pill = $("#health-pill");
  try {
    await api("/health");
    pill.className = "health-pill ok";
    $("span", pill).textContent = "服务正常";
  } catch {
    pill.className = "health-pill bad";
    $("span", pill).textContent = "连接异常";
  }
}

$("#modal").addEventListener("click", event => {
  if (event.target.closest("#modal-back") || event.target.closest("[data-close-modal]")) {
    closeModal(false);
  } else if (event.target === $("#modal")) {
    closeModal(true);
  }
});
document.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  if (document.getElementById("entity-action-menu")) { closeEntityActionMenu(); return; }
  if (!$("#modal").hidden) closeModal(false);
});
$("#refresh-button").addEventListener("click", () => { appState.channels = null; appState.bookmarks = null; renderRoute(); checkHealth(); });
document.querySelectorAll(".nav-group-toggle").forEach(toggle => {
  toggle.addEventListener("click", () => {
    const group = toggle.closest(".nav-group");
    const collapsed = group.classList.toggle("collapsed");
    toggle.setAttribute("aria-expanded", String(!collapsed));
  });
});
async function loadExtensionNav() {
  appState.extensionPages = {};
  let pages = [];
  try { pages = await api("/api/extensions/pages"); } catch { return; }
  if (!Array.isArray(pages)) return;
  const desktop = document.querySelector(".nav-list");
  const mobile = document.querySelector(".mobile-nav");
  const settings = document.getElementById("nav-group-settings");
  const mobileStatus = mobile?.querySelector('[data-route="status"]');
  for (const page of pages) {
    if (!page?.route || !page.title) continue;
    routeMeta[page.route] = [page.title, page.eyebrow || "扩展"];
    appState.extensionPages[page.route] = page;
    const link = document.createElement("a");
    link.href = `#/${page.route}`;
    link.dataset.route = page.route;
    const icon = document.createElement("span");
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = page.icon || "✦";
    link.append(icon, document.createTextNode(String(page.title)));
    if (settings) settings.before(link);
    else desktop?.append(link);
    const mobileLink = link.cloneNode(true);
    if (mobileStatus) mobileStatus.before(mobileLink);
    else mobile?.append(mobileLink);
  }
}

const extensionScripts = new Set();

function ensureExtensionScript(page) {
  if (!page.script || extensionScripts.has(page.id)) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = `/extensions/${encodeURIComponent(page.id)}/${page.script}?v=${page.version || 1}`;
    script.onload = () => { extensionScripts.add(page.id); resolve(); };
    script.onerror = () => reject(new Error("扩展页面脚本加载失败"));
    document.body.appendChild(script);
  });
}

async function renderExtension(page) {
  const response = await fetch(`/extensions/${encodeURIComponent(page.id)}/${page.html || "page.html"}?v=${page.version || 1}`);
  if (!response.ok) throw new Error(`扩展页面加载失败 (${response.status})`);
  const parsed = new DOMParser().parseFromString(await response.text(), "text/html");
  const view = $("#view");
  view.replaceChildren(...[...parsed.body.childNodes].map(node => document.importNode(node, true)));
  await ensureExtensionScript(page);
  const render = window[page.render];
  if (typeof render === "function") await render();
}

window.addEventListener("hashchange", renderRoute);
if (!location.hash) location.hash = "#/epg";
loadExtensionNav().finally(() => { renderRoute(); checkHealth(); });
setInterval(checkHealth, 60000);
