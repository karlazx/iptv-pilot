"use strict";

const I18N = window.IPTVI18n;
const t = (key, params = null, options = {}) => I18N.t(key, params, options);
const i18nAttrs = (key, params = null) => I18N.i18nAttrs(key, params);
const i18nSpan = (key, params = null, tag = "span", extraClass = "") => I18N.i18nSpan(key, params, tag, extraClass);

function setI18n(el, key, params = null) {
  if (!el) return el;
  el.removeAttribute("data-i18n-dynamic");
  delete el.__iptvI18nUpdate;
  el.setAttribute("data-i18n", key);
  if (params && typeof params === "object") el.setAttribute("data-i18n-params", JSON.stringify(params));
  else el.removeAttribute("data-i18n-params");
  el.textContent = t(key, params);
  return el;
}

function setI18nAttr(el, attr, key, params = null) {
  if (!el) return el;
  el.setAttribute(`data-i18n-${attr}`, key);
  if (params && typeof params === "object") el.setAttribute(`data-i18n-${attr}-params`, JSON.stringify(params));
  else el.removeAttribute(`data-i18n-${attr}-params`);
  el.setAttribute(attr, t(key, params));
  return el;
}

function setI18nUpdater(el, fn) {
  if (!el) return el;
  el.removeAttribute("data-i18n");
  el.removeAttribute("data-i18n-params");
  el.setAttribute("data-i18n-dynamic", "1");
  el.__iptvI18nUpdate = fn;
  fn(I18N.getLocale());
  return el;
}

function setDateNode(el, value, tz = "") {
  if (!el) return el;
  if (!value) {
    el.removeAttribute("data-i18n-dt");
    el.removeAttribute("data-i18n-tz");
    el.textContent = "—";
    return el;
  }
  el.setAttribute("data-i18n-dt", String(value));
  if (tz) el.setAttribute("data-i18n-tz", tz);
  else el.removeAttribute("data-i18n-tz");
  el.textContent = formatDateTime(value, tz ? { timeZone: tz } : {});
  return el;
}

function setTimeNode(el, value, tz = "") {
  if (!el) return el;
  if (!value) {
    el.removeAttribute("data-i18n-time");
    el.removeAttribute("data-i18n-tz");
    el.textContent = "—";
    return el;
  }
  el.setAttribute("data-i18n-time", String(value));
  if (tz) el.setAttribute("data-i18n-tz", tz);
  else el.removeAttribute("data-i18n-tz");
  el.textContent = formatTime(value, tz ? { timeZone: tz } : {});
  return el;
}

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
  currentRoute: "epg",
  healthState: "connecting",
  modalTitleUpdater: null,
  extensionPages: {},
};

const routeMetaKeys = {
  epg: ["route.epg.title", "route.epg.eyebrow"],
  channels: ["route.channels.title", "route.channels.eyebrow"],
  sources: ["route.sources.title", "route.sources.eyebrow"],
  subscriptions: ["route.subscriptions.title", "route.subscriptions.eyebrow"],
  watch: ["route.watch.title", "route.watch.eyebrow"],
  "watch-terms": ["route.watch-terms.title", "route.watch-terms.eyebrow"],
  "watch-storage": ["route.watch-storage.title", "route.watch-storage.eyebrow"],
  recordings: ["route.recordings.title", "route.recordings.eyebrow"],
  summaries: ["route.summaries.title", "route.summaries.eyebrow"],
  bookmarks: ["route.bookmarks.title", "route.bookmarks.eyebrow"],
  status: ["route.status.title", "route.status.eyebrow"],
  system: ["route.system.title", "route.system.eyebrow"],
};

const routeMeta = Object.create(null);

function resolveExtensionText(page, field, locale = I18N.getLocale()) {
  const key = page?.[`${field}_key`];
  if (key && I18N.hasKey(key, locale)) return t(key);
  const localizedMap = page?.[`${field}s`];
  if (localizedMap && typeof localizedMap === "object") {
    if (localizedMap[locale]) return localizedMap[locale];
    const short = locale.split("-")[0];
    if (localizedMap[short]) return localizedMap[short];
  }
  return field === "eyebrow" ? (page?.eyebrow || t("shell.extensionEyebrow")) : (page?.title || "");
}

function getRouteMeta(route) {
  if (routeMetaKeys[route]) {
    const [titleKey, eyebrowKey] = routeMetaKeys[route];
    return [t(titleKey), t(eyebrowKey)];
  }
  const ext = appState.extensionPages?.[route];
  if (ext) return [resolveExtensionText(ext, "title"), resolveExtensionText(ext, "eyebrow")];
  if (routeMeta[route]) return routeMeta[route];
  return null;
}

const statusMeta = {
  queued: ["status.queued", "info"],
  cancelled: ["status.cancelled", ""],
  recording: ["status.recording", "danger"],
  completed: ["status.completed", "success"],
  asr_processing: ["status.asr_processing", "warning"],
  asr_done: ["status.asr_done", "success"],
  summarizing: ["status.summarizing", "warning"],
  summarized: ["status.summarized", "success"],
  failed: ["status.failed", "danger"],
  asr_failed: ["status.asr_failed", "danger"],
  summary_failed: ["status.summary_failed", "danger"],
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
  return I18N.formatDateTime(value, options);
}

function formatTime(value, options = {}) {
  return I18N.formatTime(value, options);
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

// --- Hash deep links --------------------------------------------------------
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

// --- Multi-action entity menu -----------------------------------------------
function closeEntityActionMenu() {
  document.getElementById("entity-action-menu")?.remove();
  appState.entityMenuAnchor = null;
}
function openEntityActionMenu(anchor, entity) {
  closeEntityActionMenu();
  const q = encodeURIComponent(entity);
  const items = [
    ["summaries", "shell.entity.searchSummaries", `#/summaries?q=${q}`],
    ["epg", "shell.entity.searchEpg", `#/epg?q=${q}`],
    ["watch", "shell.entity.addWatch", `#/watch?tab=rules&prefill_term=${q}`],
  ];
  if (appState.extensionPages?.qa) items.push(["qa", "shell.entity.askQa", `#/qa?q=${q}`]);
  const menu = document.createElement("div");
  menu.id = "entity-action-menu";
  menu.className = "entity-action-menu";
  menu.setAttribute("role", "menu");
  menu.innerHTML = `<div class="entity-action-head">${esc(entity)}</div>`
    + items.map(([key, labelKey, target]) =>
      `<button type="button" class="entity-action-item" role="menuitem" data-entity-action="${key}" data-entity-target="${esc(target)}" data-i18n="${labelKey}">${esc(t(labelKey))}</button>`).join("");
  document.body.appendChild(menu);
  const rect = anchor.getBoundingClientRect();
  const mw = menu.offsetWidth, mh = menu.offsetHeight;
  const left = Math.min(rect.left, window.innerWidth - mw - 8);
  let top = rect.bottom + 6;
  if (top + mh > window.innerHeight - 8) top = Math.max(8, rect.top - mh - 6);
  menu.style.left = `${Math.max(8, left)}px`;
  menu.style.top = `${top}px`;
  appState.entityMenuAnchor = anchor;
}

function badge(status) {
  const meta = statusMeta[status];
  if (meta) return i18nSpan(meta[0], null, "span", `badge ${meta[1]}`.trim());
  if (status) return `<span class="badge">${esc(status)}</span>`;
  return i18nSpan("common.unknown", null, "span", "badge");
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
  if (quality.valid === false) return t("quality.unavailable");
  const parts = [];
  const ratio = Number(quality.download_ratio);
  const mbps = Number(quality.required_mbps);
  if (Number.isFinite(ratio)) parts.push(t("quality.ratio", { pct: Math.round(ratio) }));
  if (Number.isFinite(mbps)) parts.push(t("quality.mbps", { mbps: mbps.toFixed(1) }));
  if (quality.sustainable === false) parts.push(t("quality.slow"));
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
  headers.set("Accept-Language", I18N.getLocale());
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
    const rawMessage = typeof payload === "object" ? payload.detail : payload;
    const translated = rawMessage ? I18N.translateApiError(rawMessage) : t("shell.requestFailed", { status: response.status });
    const error = new Error(translated);
    error.status = response.status;
    error.rawMessage = rawMessage;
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

function setModalTitleI18n(updater) {
  appState.modalTitleUpdater = typeof updater === "function" ? updater : null;
  if (appState.modalTitleUpdater) $("#modal-title").textContent = appState.modalTitleUpdater();
}

let modalOpener = null;

function canFocus(el) {
  if (!el?.isConnected || el.matches(":disabled, input[type=hidden]") || el.closest("[hidden], [inert]")) return false;
  if (el.checkVisibility) return el.checkVisibility({ visibilityProperty: true });
  for (let node = el; node; node = node.parentElement) {
    const style = getComputedStyle(node);
    if (style.display === "none" || style.visibility === "hidden") return false;
  }
  return true;
}

function dialogStops(root) {
  return [...root.querySelectorAll("button, input, select, textarea, a[href], summary, video[controls], [tabindex]")]
    .filter(el => el.tabIndex >= 0 && canFocus(el));
}

function containDialogTab(event, root) {
  const stops = dialogStops(root);
  const edge = event.shiftKey ? stops[0] : stops.at(-1);
  if (stops.includes(document.activeElement) && document.activeElement !== edge) return;
  event.preventDefault();
  const target = event.shiftKey ? stops.at(-1) : stops[0];
  (target || root.querySelector('[role="dialog"]')).focus();
}

function openModal(title, html, wide = false, options = {}) {
  closeMobileNavDrawer(true);
  const modal = $("#modal");
  if (modal.hidden) modalOpener = document.activeElement;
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
  if (options.titleKey) {
    setModalTitleI18n(() => t(options.titleKey, options.titleParams || null));
  } else if (typeof options.titleUpdater === "function") {
    setModalTitleI18n(options.titleUpdater);
  } else {
    appState.modalTitleUpdater = null;
    $("#modal-title").textContent = title;
  }
  $("#modal-body").innerHTML = html;
  $(".modal-panel", modal).classList.toggle("wide", wide);
  syncModalBackButton();
  modal.hidden = false;
  document.body.style.overflow = "hidden";
  const close = $("[data-close-modal]", modal);
  const initial = dialogStops($("#modal-body"))[0];
  (initial || (canFocus(close) ? close : $(".modal-panel", modal))).focus({ preventScroll: true });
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
  appState.modalTitleUpdater = null;
  syncModalBackButton();
  $("#modal").hidden = true;
  const opener = modalOpener;
  modalOpener = null;
  if (opener && opener !== document.body) {
    (canFocus(opener) ? opener : $("#view")).focus({ preventScroll: true });
  }
  $("#modal-body").innerHTML = "";
  document.body.style.overflow = "";
}

function loading() {
  $("#view").innerHTML = `<div class="page-loading"><span class="spinner"></span><p data-i18n="shell.loadingData">${esc(t("shell.loadingData"))}</p></div>`;
}

const pageDocuments = new Map();
const PAGE_VERSION = "8";

async function mountPage(name) {
  let parsed = pageDocuments.get(name);
  if (!parsed) {
    const response = await fetch(`/static/pages/${name}.html?v=${PAGE_VERSION}`);
    if (!response.ok) throw new Error(t("shell.pageFragmentFailed", { status: response.status }));
    parsed = new DOMParser().parseFromString(await response.text(), "text/html");
    pageDocuments.set(name, parsed);
  }
  const view = $("#view");
  view.replaceChildren(...[...parsed.body.childNodes].map(node => document.importNode(node, true)));
  I18N.translateTree(view);
  return view;
}

function renderError(error) {
  const authHint = error.status === 401
    ? `<p data-i18n="shell.authHint">${esc(t("shell.authHint"))}</p>`
    : "";
  $("#view").innerHTML = `<div class="error-panel"><h2 data-i18n="shell.errorTitle">${esc(t("shell.errorTitle"))}</h2><p>${esc(error.message)}</p>${authHint}<button class="button secondary" id="retry-page" data-i18n="common.retry">${esc(t("common.retry"))}</button></div>`;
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
  const existing = await api(`/api/bookmarks/lookup?item_type=${encodeURIComponent(type)}&item_id=${encodeURIComponent(itemId)}`);
  appState.bookmarks = (appState.bookmarks || []).filter(m => !(m.item_type === type && idOf(m.item_id) === idOf(itemId)));
  if (existing) {
    await api(`/api/bookmarks/${existing._id}`, { method: "DELETE" });
    toast(t("common.bookmarkRemoved"));
  } else {
    const mark = await api("/api/bookmarks", { method: "POST", body: { user: "default", item_type: type, item_id: itemId, note: "" } });
    appState.bookmarks.push(mark);
    toast(t("common.bookmarkAdded"));
  }
}

function channelOptions(channels, selected = "", allowEmpty = true) {
  const first = allowEmpty ? `<option value="" data-i18n="common.allChannels">${esc(t("common.allChannels"))}</option>` : "";
  return first + channels.map(channel => `<option value="${esc(channel.channel_id)}" ${channel.channel_id === selected ? "selected" : ""}>${esc(channel.name || channel.channel_id)}</option>`).join("");
}

function channelName(channelId) {
  const channel = (appState.channels || []).find(item => item.channel_id === channelId);
  return channel?.name || channelId;
}

function listState(kind) {
  appState.listPages ||= {};
  return appState.listPages[kind] ||= { q: "", channel: "", status: "", group: "", from: "", to: "", order: "desc", cursor: "", history: [] };
}

async function loadLibrary(kind) {
  const state = listState(kind), token = appState.renderToken;
  const params = new URLSearchParams({ limit: 50, order: state.order });
  for (const key of ["q", "channel", "status", "group", "cursor"]) if (state[key]) params.set(key, state[key]);
  for (const key of ["from", "to"]) if (state[key]) {
    const date = new Date(`${state[key]}T00:00:00`);
    if (key === "to") date.setDate(date.getDate() + 1);
    params.set(key, date.toISOString());
  }
  const page = await api(`/api/library/${kind}?${params}`);
  if (token !== appState.renderToken) throw new Error(t("shell.staleListError"));
  if (page.bookmarks) appState.bookmarks = page.bookmarks;
  return page;
}

function bindLibrary(kind, page) {
  const form = $("#library-filter"), state = listState(kind);
  form.onsubmit = event => {
    event.preventDefault();
    const data = new FormData(form);
    for (const key of ["q", "channel", "status", "group", "from", "to", "order"]) if (data.has(key)) state[key] = String(data.get(key)).trim();
    state.cursor = ""; state.history = []; renderRoute();
  };
  $("[data-list-reset]", form).onclick = () => { delete appState.listPages[kind]; renderRoute(); };
  $("[data-list-next]", form).onclick = () => { if (page.next_cursor) { state.history.push(state.cursor); state.cursor = page.next_cursor; renderRoute(); } };
  $("[data-list-prev]", form).onclick = () => { if (state.history.length) { state.cursor = state.history.pop(); renderRoute(); } };
}

function cloneTemplate(root, name) {
  const template = $(`[data-template="${name}"]`, root);
  if (!template) throw new Error(t("shell.templateMissing", { name }));
  const frag = template.content.cloneNode(true);
  I18N.translateTree(frag);
  return frag;
}

function setCol(node, name, value) {
  const element = $(`[data-col="${name}"]`, node);
  if (element && value !== undefined) element.textContent = value ?? "";
  return element;
}

function showEmpty(target, title, detail, isKey = false) {
  target.replaceChildren();
  const box = document.createElement("div");
  box.className = "empty-state compact";
  const heading = document.createElement("strong");
  const paragraph = document.createElement("p");
  if (isKey) {
    setI18n(heading, title);
    setI18n(paragraph, detail);
  } else {
    heading.textContent = title;
    paragraph.textContent = detail;
  }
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
  if (info) setI18n(info, "common.pageInfo", { count: page.items.length, page: state.history.length + 1 });
  const previous = $("[data-list-prev]", form);
  const next = $("[data-list-next]", form);
  if (previous) previous.disabled = state.history.length === 0;
  if (next) next.disabled = !page.has_more;
}

async function openSubscriptionForm(existing = null, preset = {}) {
  const channels = await loadChannels();
  const value = {
    asr_enabled: true,
    live_asr_enabled: true,
    asr_model: "small",
    llm_enabled: true,
    push_enabled: true,
    auto_bookmark: false,
    post_roll_seconds: 180,
    capture_policy: "prefer_catchup",
    enabled: true,
    ...preset,
    ...(existing || {}),
  };
  const type = value.match_type || "keyword";
  const weekdays = value.time_rule?.weekdays
    || (value.time_rule?.weekday === undefined || value.time_rule?.weekday === null ? [] : [value.time_rule.weekday]);
  const titleKey = existing ? "subscriptions.editTitle" : "subscriptions.createTitle";
  const submitKey = existing ? "subscriptions.form.saveBtn" : "subscriptions.form.createBtn";
  openModal(t(titleKey), `
    <form id="subscription-form" class="form-grid">
      <label class="field wide"><span data-i18n="subscriptions.form.name">${esc(t("subscriptions.form.name"))}</span><input class="input" name="name" required maxlength="100" value="${esc(value.name || "")}" data-i18n-placeholder="subscriptions.form.namePlaceholder" placeholder="${esc(t("subscriptions.form.namePlaceholder"))}"></label>
      <label class="field"><span data-i18n="subscriptions.form.matchType">${esc(t("subscriptions.form.matchType"))}</span><select class="select" name="match_type" id="subscription-type"><option value="keyword" data-i18n="subscriptions.typeKeyword" ${type === "keyword" ? "selected" : ""}>${esc(t("subscriptions.typeKeyword"))}</option><option value="channel_time" data-i18n="subscriptions.typeEpgTimeFull" ${type === "channel_time" ? "selected" : ""}>${esc(t("subscriptions.typeEpgTimeFull"))}</option><option value="channel_schedule" data-i18n="subscriptions.typeSchedule" ${type === "channel_schedule" ? "selected" : ""}>${esc(t("subscriptions.typeSchedule"))}</option></select></label>
      <label class="field"><span data-i18n="common.channel">${esc(t("common.channel"))}</span><select class="select" name="channel_id" id="subscription-channel">${channelOptions(channels, value.channel_id || "", type === "keyword")}</select></label>
      <label class="field wide keyword-field"><span data-i18n="subscriptions.form.keyword">${esc(t("subscriptions.form.keyword"))}</span><input class="input" name="keyword" value="${esc(value.keyword || "")}" data-i18n-placeholder="subscriptions.form.keywordPlaceholder" placeholder="${esc(t("subscriptions.form.keywordPlaceholder"))}"></label>
      <div class="wide time-fields">
        <div class="form-grid">
          <label class="field"><span data-i18n="subscriptions.form.airTime">${esc(t("subscriptions.form.airTime"))}</span><input class="input" type="time" name="rule_time" value="${esc(value.time_rule?.time || "20:00")}"></label>
          <label class="field" data-epg-only><span data-i18n="subscriptions.form.tolerance">${esc(t("subscriptions.form.tolerance"))}</span><input class="input" type="number" name="tolerance_min" min="0" max="180" value="${esc(value.time_rule?.tolerance_min ?? 5)}"></label>
          <label class="field"><span data-i18n="subscriptions.form.timezone">${esc(t("subscriptions.form.timezone"))}</span><input class="input" name="rule_timezone" value="${esc(value.time_rule?.timezone || "Asia/Shanghai")}" data-i18n-placeholder="subscriptions.form.timezonePlaceholder" placeholder="${esc(t("subscriptions.form.timezonePlaceholder"))}"></label>
          <label class="field" data-schedule-only><span data-i18n="subscriptions.form.duration">${esc(t("subscriptions.form.duration"))}</span><input class="input" type="number" name="duration_min" min="1" max="720" value="${Number(value.time_rule?.duration_sec || 3600) / 60}"></label>
          <div class="field wide"><span data-i18n="subscriptions.form.weekdays">${esc(t("subscriptions.form.weekdays"))}</span><div class="checks">${[0, 1, 2, 3, 4, 5, 6].map(day => `<label class="check"><input type="checkbox" name="weekday" value="${day}" ${weekdays.includes(day) ? "checked" : ""}><span data-sub-wd="${day}">${esc(t("common.weekdayPrefixed", { day: t(`common.weekday.${day}`) }))}</span></label>`).join("")}</div></div>
        </div>
      </div>
      <label class="field"><span data-i18n="subscriptions.form.asrModel">${esc(t("subscriptions.form.asrModel"))}</span><select class="select" name="asr_model">${["tiny", "base", "small", "medium"].map(model => `<option ${value.asr_model === model ? "selected" : ""}>${model}</option>`).join("")}</select></label>
      <label class="field"><span data-i18n="subscriptions.form.postRoll">${esc(t("subscriptions.form.postRoll"))}</span><select class="select" name="post_roll_seconds">${[["60", "common.minutes", 1], ["180", "common.minutesDefault", 3], ["300", "common.minutes", 5], ["600", "common.minutes", 10]].map(([sec, key, n]) => `<option value="${sec}" ${i18nAttrs(key, { n })} ${Number(value.post_roll_seconds || 180) === Number(sec) ? "selected" : ""}>${esc(t(key, { n }))}</option>`).join("")}</select></label>
      <label class="field"><span data-i18n="subscriptions.form.capturePolicy">${esc(t("subscriptions.form.capturePolicy"))}</span><select class="select" name="capture_policy"><option value="prefer_catchup" data-i18n="subscriptions.form.policyCatchupOption" ${(value.capture_policy || "prefer_catchup") === "prefer_catchup" ? "selected" : ""}>${esc(t("subscriptions.form.policyCatchupOption"))}</option><option value="live_only" data-i18n="subscriptions.form.policyLiveOption" ${value.capture_policy === "live_only" ? "selected" : ""}>${esc(t("subscriptions.form.policyLiveOption"))}</option></select></label>
      <div class="field"><span data-i18n="subscriptions.form.autoProcess">${esc(t("subscriptions.form.autoProcess"))}</span><div class="checks"><label class="check"><input type="checkbox" name="asr_enabled" ${value.asr_enabled ? "checked" : ""}><span data-i18n="subscriptions.form.procAsr">${esc(t("subscriptions.form.procAsr"))}</span></label><label class="check"><input type="checkbox" name="live_asr_enabled" ${value.live_asr_enabled ? "checked" : ""}><span data-i18n="subscriptions.form.procLiveAsr">${esc(t("subscriptions.form.procLiveAsr"))}</span></label><label class="check"><input type="checkbox" name="llm_enabled" ${value.llm_enabled ? "checked" : ""}><span data-i18n="subscriptions.form.procLlm">${esc(t("subscriptions.form.procLlm"))}</span></label><label class="check"><input type="checkbox" name="push_enabled" ${value.push_enabled ? "checked" : ""}><span data-i18n="subscriptions.form.procPush">${esc(t("subscriptions.form.procPush"))}</span></label><label class="check"><input type="checkbox" name="auto_bookmark" ${value.auto_bookmark ? "checked" : ""}><span data-i18n="subscriptions.form.procBookmark">${esc(t("subscriptions.form.procBookmark"))}</span></label></div></div>
      <div class="wide" id="subscription-preview"></div><div class="modal-actions wide"><button class="button secondary" type="button" id="preview-subscription" data-i18n="subscriptions.form.previewBtn">${esc(t("subscriptions.form.previewBtn"))}</button><button class="button secondary" data-close-modal type="button" data-i18n="common.cancel">${esc(t("common.cancel"))}</button><button class="button" type="submit" data-i18n="${submitKey}">${esc(t(submitKey))}</button></div>
    </form>`, false, { titleKey });
  const form = $("#subscription-form");
  $$("[data-sub-wd]", form).forEach(el => {
    const day = el.dataset.subWd;
    setI18nUpdater(el, () => { el.textContent = t("common.weekdayPrefixed", { day: t(`common.weekday.${day}`) }); });
  });
  const syncFields = () => {
    const keyword = $("#subscription-type").value === "keyword";
    $$(".keyword-field", form).forEach(node => node.hidden = !keyword);
    $$(".time-fields", form).forEach(node => node.hidden = keyword);
    $("#subscription-channel").required = !keyword;
    $("[name=rule_time]", form).required = !keyword;
    $("[data-epg-only]", form).hidden = $("#subscription-type").value !== "channel_time";
    $("[data-schedule-only]", form).hidden = $("#subscription-type").value !== "channel_schedule";
    $("[name=duration_min]", form).disabled = $("#subscription-type").value !== "channel_schedule";
  };
  $("#subscription-type").addEventListener("change", syncFields);
  syncFields();
  const buildBody = () => {
    const data = new FormData(form);
    const matchType = data.get("match_type");
    return {
      name: data.get("name").trim(),
      match_type: matchType,
      keyword: matchType === "keyword" ? data.get("keyword").trim() : null,
      channel_id: data.get("channel_id") || null,
      time_rule: matchType !== "keyword" ? {
        weekdays: data.getAll("weekday").map(Number),
        time: data.get("rule_time"),
        tolerance_min: Number(data.get("tolerance_min")),
        timezone: data.get("rule_timezone").trim(),
        ...(matchType === "channel_schedule" ? { duration_sec: Math.round(Number(data.get("duration_min")) * 60) } : {}),
      } : null,
      asr_enabled: data.has("asr_enabled"),
      live_asr_enabled: data.has("live_asr_enabled"),
      asr_model: data.get("asr_model"),
      llm_enabled: data.has("llm_enabled"),
      push_enabled: data.has("push_enabled"),
      auto_bookmark: data.has("auto_bookmark"),
      post_roll_seconds: Number(data.get("post_roll_seconds")),
      capture_policy: data.get("capture_policy") || "prefer_catchup",
      enabled: existing ? Boolean(existing.enabled) : true,
    };
  };
  $("#preview-subscription").onclick = async () => {
    if (!form.reportValidity()) return;
    try {
      const result = await api("/api/subscriptions/preview", { method: "POST", body: buildBody() });
      const previewEl = $("#subscription-preview");
      setI18nUpdater(previewEl, () => {
        const zone = new Intl.DateTimeFormat(I18N.getLocale(), { timeZone: result.timezone, dateStyle: "medium", timeStyle: "short" });
        const note = I18N.translateApiError(result.note || "");
        previewEl.innerHTML = `<p>${esc(note)}</p><p>${esc(t("subscriptions.form.previewMeta", { tz: result.timezone }))}</p>${result.items.map(r => `<p>${esc(r.title)} · ${esc(zone.format(new Date(r.start_time)))} — ${esc(zone.format(new Date(r.end_time)))} <small>${esc(t("subscriptions.form.localTime", { time: formatDateTime(r.start_time) }))}</small></p>`).join("") || `<p>${esc(t("subscriptions.form.previewEmpty"))}</p>`}`;
      });
    } catch (error) { toast(error.message, "error"); }
  };
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const body = buildBody();
    if (body.match_type !== "keyword" && !body.time_rule.weekdays.length) return toast(t("subscriptions.form.weekdayRequired"), "error");
    try {
      await api(existing ? `/api/subscriptions/${existing._id}` : "/api/subscriptions", { method: existing ? "PATCH" : "POST", body });
      toast(t(existing ? "subscriptions.form.updatedToast" : "subscriptions.form.createdToast"));
      closeModal();
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

function openManualRecording(channels) {
  openModal(t("recordings.manual.title"), `<form id="manual-form" class="form-grid">
    <label class="field wide"><span data-i18n="recordings.manual.programName">${esc(t("recordings.manual.programName"))}</span><input class="input" name="program_title" required value="${esc(t("recordings.manual.defaultName"))}"></label>
    <label class="field"><span data-i18n="common.channel">${esc(t("common.channel"))}</span><select class="select" name="channel_id" required>${channelOptions(channels, "", false)}</select></label>
    <label class="field"><span data-i18n="recordings.manual.duration">${esc(t("recordings.manual.duration"))}</span><input class="input" name="duration_sec" type="number" min="10" max="600" value="30" required></label>
    <label class="field"><span data-i18n="subscriptions.form.asrModel">${esc(t("subscriptions.form.asrModel"))}</span><select class="select" name="asr_model"><option>tiny</option><option selected>base</option><option>small</option><option>medium</option></select></label>
    <div class="field"><span data-i18n="recordings.manual.postProcess">${esc(t("recordings.manual.postProcess"))}</span><div class="checks"><label class="check"><input type="checkbox" name="asr_enabled" checked><span data-i18n="subscriptions.form.procAsr">${esc(t("subscriptions.form.procAsr"))}</span></label><label class="check"><input type="checkbox" name="live_asr_enabled" checked><span data-i18n="subscriptions.form.procLiveAsr">${esc(t("subscriptions.form.procLiveAsr"))}</span></label><label class="check"><input type="checkbox" name="llm_enabled" checked><span data-i18n="subscriptions.form.procLlm">${esc(t("subscriptions.form.procLlm"))}</span></label><label class="check"><input type="checkbox" name="push_enabled"><span data-i18n="subscriptions.form.procPush">${esc(t("subscriptions.form.procPush"))}</span></label></div></div>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button" data-i18n="common.cancel">${esc(t("common.cancel"))}</button><button class="button" type="submit" data-i18n="recordings.manual.startBtn">${esc(t("recordings.manual.startBtn"))}</button></div>
  </form>`, false, { titleKey: "recordings.manual.title" });
  $("#manual-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      await api("/api/recordings/manual", { method: "POST", body: {
        channel_id: data.get("channel_id"),
        duration_sec: Number(data.get("duration_sec")),
        program_title: data.get("program_title").trim(),
        asr_enabled: data.has("asr_enabled"),
        live_asr_enabled: data.has("live_asr_enabled"),
        asr_model: data.get("asr_model"),
        llm_enabled: data.has("llm_enabled"),
        push_enabled: data.has("push_enabled"),
      }});
      toast(t("recordings.manual.createdToast"));
      closeModal();
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

function analysisClock(value) {
  const n = Math.max(0, Math.floor(Number(value) || 0));
  return [Math.floor(n / 3600), Math.floor((n % 3600) / 60), n % 60].map(v => String(v).padStart(2, "0")).join(":");
}

function transcriptSegmentText(segment, editable) {
  const field = `<label class="field"><span data-i18n="transcript.fieldText">${esc(t("transcript.fieldText"))}</span><textarea class="input" name="text" rows="3" maxlength="4000" required ${editable ? "" : "readonly"}>${esc(editable ? segment.edit_text ?? segment.text : segment.text)}</textarea></label>`;
  if (editable && segment.edit_text !== undefined) {
    return `<p style="white-space:pre-wrap">${esc(segment.text)}</p><details><summary data-i18n="transcript.editScriptDetails">${esc(t("transcript.editScriptDetails"))}</summary>${field}</details>`;
  }
  return field;
}

async function openTranscriptEditor(recordingId, focus = null, offset = 0, search = "", preserveParent = false) {
  openModal(t("transcript.modalTitle"), `<div class="page-loading" data-i18n="transcript.loading">${esc(t("transcript.loading"))}</div>`, true, {
    preserveParent,
    titleKey: "transcript.modalTitle",
    context: { restore: () => openTranscriptEditor(recordingId, focus, offset, search, false) },
  });
  const token = Symbol("transcript-editor");
  appState.liveDetailToken = token;
  try {
    const query = new URLSearchParams({ offset, limit: 50, q: search });
    if (focus) query.set("focus", focus);
    const page = await api(`/api/recordings/${encodeURIComponent(recordingId)}/transcript?${query}`);
    if (appState.liveDetailToken !== token) return;
    $("#modal-body").innerHTML = `<div class="detail-stack"><form data-transcript-search class="button-row"><input class="input" name="query" maxlength="200" data-i18n-placeholder="transcript.searchPlaceholder" placeholder="${esc(t("transcript.searchPlaceholder"))}" value="${esc(search)}"><button class="button secondary" type="submit" data-i18n="transcript.searchBtn">${esc(t("transcript.searchBtn"))}</button></form><p ${i18nAttrs("transcript.versionMeta", { rev: page.revision, total: page.total })}>${esc(t("transcript.versionMeta", { rev: page.revision, total: page.total }))}</p>${!page.editable ? `<div class="notice" data-i18n="transcript.notEditableNotice">${esc(t("transcript.notEditableNotice"))}</div>` : ""}${page.segments.map(s => `<section class="detail-section"><h4>${analysisClock(s.start)}–${analysisClock(s.end)} ${s.edited_at ? i18nSpan("transcript.editedMark") : ""}</h4><div class="button-row"><button class="button small secondary" data-evidence-play="${esc(recordingId)}" data-part-id="${esc(s.part_id === "main" ? "" : s.part_id || "")}" data-start="${Number(s.media_start ?? s.start) || 0}" data-preroll="1" data-i18n="transcript.replaySegment">${esc(t("transcript.replaySegment"))}</button></div><form data-segment-form="${esc(s.id)}">${transcriptSegmentText(s, page.editable)}${s.original_text ? `<details><summary data-i18n="transcript.originalText">${esc(t("transcript.originalText"))}</summary><p>${esc(s.original_text)}</p></details>` : ""}${page.editable ? `<label class="check"><input type="checkbox" name="notify"><span data-i18n="transcript.notifyOnRegen">${esc(t("transcript.notifyOnRegen"))}</span></label><button class="button small" type="submit" data-i18n="transcript.saveAndRegen">${esc(t("transcript.saveAndRegen"))}</button>` : ""}</form></section>`).join("")}<div class="button-row"><button class="button secondary" data-transcript-prev ${page.offset === 0 ? "disabled" : ""} data-i18n="common.prevPage">${esc(t("common.prevPage"))}</button><button class="button secondary" data-transcript-next ${page.offset + page.segments.length >= page.total ? "disabled" : ""} data-i18n="common.nextPage">${esc(t("common.nextPage"))}</button><button class="button secondary" data-transcript-history data-i18n="transcript.historyBtn">${esc(t("transcript.historyBtn"))}</button></div><div data-edit-history></div></div>`;
    $("[data-transcript-search]").onsubmit = event => {
      event.preventDefault();
      openTranscriptEditor(recordingId, null, 0, new FormData(event.currentTarget).get("query"), false);
    };
    $("[data-transcript-prev]").onclick = () => openTranscriptEditor(recordingId, null, Math.max(0, page.offset - 50), search, false);
    $("[data-transcript-next]").onclick = () => openTranscriptEditor(recordingId, null, page.offset + 50, search, false);
    $("[data-transcript-history]").onclick = async () => {
      try {
        const rows = await api(`/api/recordings/${encodeURIComponent(recordingId)}/transcript/edits`);
        if (appState.liveDetailToken !== token) return;
        const host = $("[data-edit-history]");
        setI18nUpdater(host, () => {
          host.innerHTML = rows.map(e => `<p>${esc(formatDateTime(e.created_at))} · ${e.kind === "regenerate" ? esc(t("transcript.historyRegen")) : esc(t("transcript.historyRev", { from: e.from_revision, to: e.to_revision }))} · ${esc(e.state)}${e.after ? `<br>${esc(e.before)} → ${esc(e.after)}` : ""}</p>`).join("") || `<p>${esc(t("transcript.historyEmpty"))}</p>`;
        });
      } catch (error) { toast(error.message, "error"); }
    };
    document.querySelectorAll("[data-segment-form]").forEach(form => form.addEventListener("submit", async event => {
      event.preventDefault();
      const data = new FormData(form), button = form.querySelector("button[type=submit]");
      button.disabled = true;
      try {
        const result = await api(`/api/recordings/${encodeURIComponent(recordingId)}/transcript/segments/${encodeURIComponent(form.dataset.segmentForm)}`, { method: "PATCH", body: { text: data.get("text"), expected_revision: page.revision, notify: data.has("notify") } });
        toast(t(result.changed ? "transcript.savedToast" : "transcript.unchangedToast"));
        if (appState.liveDetailToken === token) {
          if (result.changed) openRecordingDetail(recordingId);
          else button.disabled = false;
        }
      } catch (error) { if (appState.liveDetailToken === token) button.disabled = false; toast(error.message, "error"); }
    }));
  } catch (error) { if (appState.liveDetailToken === token) $("#modal-body").innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
}

document.addEventListener("click", async event => {
  const actionItem = event.target.closest("[data-entity-action]");
  if (actionItem) {
    const target = actionItem.dataset.entityTarget;
    closeEntityActionMenu();
    if (target) navigateHash(target);
    return;
  }
  const entityBtn = event.target.closest("[data-entity-search]");
  if (entityBtn) {
    const q = (entityBtn.dataset.entitySearch || "").trim();
    if (q) openEntityActionMenu(entityBtn, q);
    return;
  }
  if (appState.entityMenuAnchor && !event.target.closest("#entity-action-menu")) closeEntityActionMenu();
  const toggleInline = event.target.closest("[data-inline-player-toggle]");
  if (toggleInline) {
    const host = $("#inline-player-mount");
    if (host && !host.hidden && appState.inlinePlayer) {
      appState.inlinePlayer.destroy?.();
      appState.inlinePlayer = null;
      host.innerHTML = "";
      host.hidden = true;
      setI18n(toggleInline, "player.inlineExpand");
    } else {
      const recId = toggleInline.dataset.inlinePlayerToggle;
      playInModalOrInline(recId, toggleInline.dataset.title || t("player.defaultProgramTitle"), 0, null, false);
    }
    return;
  }
  const play = event.target.closest("[data-evidence-play]");
  if (play) {
    const rawStart = Number(play.dataset.start) || 0;
    const preRoll = play.dataset.preroll === "1" ? 1.5 : 0;
    const targetStart = Math.max(0, rawStart - preRoll);
    const partId = play.dataset.partId || null;
    return playInModalOrInline(play.dataset.evidencePlay, t("player.evidenceTitle"), targetStart, partId, true);
  }
  const archived = event.target.closest("[data-partial-transcripts]");
  if (archived) {
    try {
      const rows = await api(`/api/recordings/${encodeURIComponent(archived.dataset.partialTranscripts)}/partial-transcripts`);
      openModal(t("recordings.detail.partialModalTitle"), rows.map(r => `<section class="detail-section"><h3 ${i18nAttrs("recordings.detail.partialOffset", { offset: analysisClock(r.offset) })}>${esc(t("recordings.detail.partialOffset", { offset: analysisClock(r.offset) }))}</h3><p style="white-space:pre-wrap">${esc(r.text)}</p></section>`).join("") || `<p data-i18n="recordings.detail.partialEmpty">${esc(t("recordings.detail.partialEmpty"))}</p>`, true, { preserveParent: true, titleKey: "recordings.detail.partialModalTitle" });
    } catch (error) { toast(error.message, "error"); }
    return;
  }
  const edit = event.target.closest("[data-evidence-edit]");
  if (edit) return openTranscriptEditor(edit.dataset.evidenceEdit, edit.dataset.segmentId || null, 0, "", true);
  const regenerate = event.target.closest("[data-analysis-regenerate]");
  if (regenerate) {
    regenerate.disabled = true;
    try {
      await api(`/api/recordings/${encodeURIComponent(regenerate.dataset.analysisRegenerate)}/analysis/regenerate`, { method: "POST" });
      toast(t("recordings.detail.regenerateToast"));
      openRecordingDetail(regenerate.dataset.analysisRegenerate);
    } catch (error) { regenerate.disabled = false; toast(error.message, "error"); }
  }
});

function formatLlmUsageNote(usage) {
  if (!usage || !usage.calls) return "";
  const fmt = n => I18N.formatNumber(n || 0);
  const params = {
    calls: fmt(usage.calls),
    prompt: fmt(usage.prompt_tokens),
    cached: fmt(usage.cached_prompt_tokens),
    completion: fmt(usage.completion_tokens),
    reasoning: fmt(usage.reasoning_tokens),
    total: fmt(usage.total_tokens),
  };
  return `<p class="llm-usage-note" ${i18nAttrs("summaries.llmUsage", params)}>${esc(t("summaries.llmUsage", params))}</p>`;
}

function renderChapterListHtml(chapters, recordingId) {
  if (!chapters || !chapters.length) return "";
  return `<div class="chapter-list" data-chapter-list>${chapters.map((c, idx) => `
    <button class="chapter-item" type="button" data-chapter-index="${idx}" data-evidence-play="${esc(recordingId)}" data-part-id="${esc(c.part_id === "main" ? "" : c.part_id || "")}" data-start="${Number(c.media_start ?? c.start) || 0}">
      <span class="chapter-clock">${analysisClock(c.start)}</span>
      <span class="chapter-meta">
        <span class="chapter-title">${esc(c.title)}</span>
        ${c.summary ? `<span class="chapter-desc">${esc(c.summary)}</span>` : ""}
      </span>
    </button>`).join("")}</div>`;
}

function summarySections(summary, transcript, options = {}) {
  if (!summary && !transcript) return `<div class="notice" data-i18n="summaries.emptySections">${esc(t("summaries.emptySections"))}</div>`;
  const recId = summary ? idOf(summary.recording_id) : (options.recordingId || "");
  const chapters = summary?.chapters || [];
  const playable = Boolean(recId) && options.playable !== false;
  const followUp = String(summary?.follow_up || "").trim();
  const entities = summary?.entities || [];
  const playerTitleHtml = chapters.length
    ? `<h3 ${i18nAttrs("summaries.playerChaptersHeading", { count: chapters.length })}>${esc(t("summaries.playerChaptersHeading", { count: chapters.length }))}</h3>`
    : `<h3 data-i18n="summaries.playerHeading">${esc(t("summaries.playerHeading"))}</h3>`;
  return `<div class="detail-stack">
    ${summary ? `<section class="detail-section"><h3 data-i18n="summaries.contentHeading">${esc(t("summaries.contentHeading"))}</h3><p>${esc(summary.summary_text)}</p></section>
      <section class="detail-section"><h3 data-i18n="summaries.keyPointsHeading">${esc(t("summaries.keyPointsHeading"))}</h3><ol class="key-points">${(summary.key_points || []).map((point, index) => `<li><p>${esc(point)}</p>${(summary.evidence || []).filter(e => e.point_index === index).map(e => `<blockquote><p>${esc(e.quote)}</p><button class="button small secondary" data-evidence-play="${esc(recId)}" data-part-id="${esc(e.part_id === "main" ? "" : e.part_id || "")}" data-start="${Number(e.media_start ?? e.start) || 0}" data-preroll="1">▶ ${analysisClock(e.start)}–${analysisClock(e.end)}</button> <button class="button small secondary" data-evidence-edit="${esc(recId)}" data-segment-id="${esc(e.segment_id)}" data-i18n="summaries.editQuoteBtn">${esc(t("summaries.editQuoteBtn"))}</button></blockquote>`).join("") || `<small data-i18n="summaries.unlocatedQuote">${esc(t("summaries.unlocatedQuote"))}</small>`}</li>`).join("") || `<li data-i18n="summaries.noKeyPoints">${esc(t("summaries.noKeyPoints"))}</li>`}</ol></section>
      ${playable || chapters.length ? `<section class="detail-section chapter-player-section" id="chapter-player-section" data-player-recording-id="${esc(recId)}" data-player-title="${esc(summary.program_title || options.title || "")}" data-player-duration="${Number(summary.recording_duration_sec || options.durationSec || 0)}">
        <div class="section-head-row">
          ${playerTitleHtml}
          ${playable ? `<button class="button small secondary" type="button" data-inline-player-toggle="${esc(recId)}" data-title="${esc(summary.program_title || options.title || "")}" data-i18n="player.inlineExpand">${esc(t("player.inlineExpand"))}</button>` : ""}
        </div>
        ${playable ? '<div class="inline-player-mount" id="inline-player-mount" hidden></div>' : ""}
        ${chapters.length ? renderChapterListHtml(chapters, recId) : `<p style="font-size:13px;color:var(--muted)" data-i18n="summaries.playerHint">${esc(t("summaries.playerHint"))}</p>`}
      </section>` : ""}
      ${entities.length || followUp ? `<section class="detail-section"><h3 data-i18n="${followUp ? "summaries.entitiesFollowupHeading" : "summaries.entitiesHeading"}">${esc(t(followUp ? "summaries.entitiesFollowupHeading" : "summaries.entitiesHeading"))}</h3>${entities.length ? `<div class="tag-list">${entities.map(entity => { const label = typeof entity === "string" ? entity : JSON.stringify(entity); return `<button class="tag entity-link" type="button" data-entity-search="${esc(label)}" title="${esc(t("shell.entity.menuTitle", { entity: label }))}" data-i18n-title="shell.entity.menuTitle" data-i18n-title-params="${esc(JSON.stringify({ entity: label }))}">${esc(label)}</button>`; }).join("")}</div>` : ""}${followUp ? `<p style="margin-top:${entities.length ? "12px" : "0"}">${esc(followUp)}</p>` : ""}</section>` : ""}
      <div class="summary-agent-followup-slot" data-summary-agent-followup="${esc(idOf(summary._id))}" hidden></div>
      ${formatLlmUsageNote(summary.llm_usage)}` : ""}
    ${transcript ? `<section class="detail-section"><h3 data-i18n="summaries.transcriptHeading">${esc(t("summaries.transcriptHeading"))}</h3>${!(transcript.has_parts || transcript.segments?.some(s => s.part_id && s.part_id !== "main")) ? `<div class="button-row"><a class="button small secondary" href="/api/recordings/${encodeURIComponent(idOf(transcript.recording_id))}/transcript/subtitles?format=srt" data-i18n="summaries.exportSrt">${esc(t("summaries.exportSrt"))}</a><a class="button small secondary" href="/api/recordings/${encodeURIComponent(idOf(transcript.recording_id))}/transcript/subtitles?format=vtt" data-i18n="summaries.exportVtt">${esc(t("summaries.exportVtt"))}</a></div>` : `<p data-i18n="summaries.splitSubtitleNote">${esc(t("summaries.splitSubtitleNote"))}</p>`}<p>${esc(transcript.full_text || t("summaries.noTranscript"))}</p></section>` : ""}
  </div>`;
}

async function playInModalOrInline(recordingId, title, startSeconds = 0, partId = null, scrollIntoView = true) {
  const section = $("#chapter-player-section");
  const mount = $("#inline-player-mount");
  if (section && mount && section.dataset.playerRecordingId === recordingId) {
    const toggleBtn = $("[data-inline-player-toggle]", section);
    if (toggleBtn) setI18n(toggleBtn, "player.inlineCollapse");
    mount.hidden = false;
    if (scrollIntoView) section.scrollIntoView({ behavior: "smooth", block: "nearest" });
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
      externalChapterList: $("[data-chapter-list]", section),
    });
    if (controller) {
      appState.inlinePlayer = controller;
    } else {
      mount.hidden = true;
      if (toggleBtn) setI18n(toggleBtn, "player.inlineExpand");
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
  openModal(t("recordings.detail.title"), '<div class="page-loading"><span class="spinner"></span></div>', true, {
    fromStack,
    titleKey: "recordings.detail.title",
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
      const liveStageLabel = key => (I18N.hasKey(`recordings.liveLabel.${key}`) ? t(`recordings.liveLabel.${key}`) : key);
      const scroll = firstPaint ? initialScroll : $("#modal-body").scrollTop;
      firstPaint = false;
      if (row.program_title) {
        appState.modalTitleUpdater = null;
        $("#modal-title").textContent = row.program_title;
      } else {
        setModalTitleI18n(() => t("recordings.detail.title"));
      }
      const conflictDetails = (row.window_conflicts || [])
        .map(c => `${esc(c.title)} · ${c.reason === "programme_overlap" ? esc(t("recordings.detail.reasonOverlap")) : esc(t("recordings.detail.reasonRunning"))}`)
        .join("; ");
      const missingIntervals = detail.coverage?.missing_intervals?.map(g => `${analysisClock(g.start)}–${analysisClock(g.end)}`).join(", ") || t("recordings.detail.noMissingGaps");
      $("#modal-body").innerHTML = `<div class="detail-stack">
        ${row.padding_trimmed ? `<div class="notice" data-i18n="recordings.detail.paddingTrimmed">${esc(t("recordings.detail.paddingTrimmed"))}</div>` : ""}${row.window_conflicts?.length ? `<div class="notice warning">${esc(t("recordings.detail.windowConflict", { details: conflictDetails }))}</div>` : ""}${row.schedule_late_seconds ? `<p ${i18nAttrs("recordings.detail.lateSummary", { late: row.schedule_late_seconds, head: row.missing_head_seconds ?? t("common.unknown") })}>${esc(t("recordings.detail.lateSummary", { late: row.schedule_late_seconds, head: row.missing_head_seconds ?? t("common.unknown") }))}</p>` : ""}
        ${row.partial ? `<div class="notice warning">${row.recording_parts?.length ? i18nSpan("recordings.detail.partialParts") : i18nSpan("recordings.detail.partialSingle", { head: row.missing_head_seconds ?? t("common.unknown") })}</div>` : ""}
        ${row.epg_time_suspect ? `<div class="notice warning" data-i18n="recordings.detail.epgSuspect">${esc(t("recordings.detail.epgSuspect"))}</div>` : ""}
        <dl class="definition-grid"><div><dt data-i18n="common.channel">${esc(t("common.channel"))}</dt><dd>${esc(row.channel_id)}</dd></div><div><dt data-i18n="common.status">${esc(t("common.status"))}</dt><dd>${badge(row.status)}</dd></div><div><dt data-i18n="recordings.detail.startTime">${esc(t("recordings.detail.startTime"))}</dt><dd data-i18n-dt="${esc(row.start_time || "")}">${esc(formatDateTime(row.start_time))}</dd></div><div><dt data-i18n="recordings.detail.durationSize">${esc(t("recordings.detail.durationSize"))}</dt><dd>${esc(t("common.seconds", { n: row.duration_sec || "—" }))} · ${esc(formatBytes(row.size_bytes))}</dd></div>${row.encode_status === "done" ? `<div><dt data-i18n="recordings.detail.encode">${esc(t("recordings.detail.encode"))}</dt><dd>${i18nSpan("recordings.badgeEncoded", null, "span", "badge success")} ${esc(formatBytes(row.original_size_bytes))} → ${esc(formatBytes(row.encoded_size_bytes))}${row.encode_settings?.height ? ` · ${esc(row.encode_settings.height)}p` : ""}</dd></div>` : row.encode_status === "pending" || row.encode_status === "encoding" ? `<div><dt data-i18n="recordings.detail.encode">${esc(t("recordings.detail.encode"))}</dt><dd>${i18nSpan(row.encode_status === "encoding" ? "recordings.badgeEncoding" : "recordings.detail.encodePending", null, "span", "badge")}</dd></div>` : row.encode_status === "failed" ? `<div><dt data-i18n="recordings.detail.encode">${esc(t("recordings.detail.encode"))}</dt><dd>${i18nSpan("recordings.detail.encodeFailed", null, "span", "badge danger")}${row.encode_error ? `<small class="danger">${esc(shorten(row.encode_error, 80))}</small>` : ""}</dd></div>` : ""}</dl>
        <div class="button-row">${row.file_path ? `<button class="button" data-detail-play type="button" data-i18n="recordings.detail.playBtn">${esc(t("recordings.detail.playBtn"))}</button>${row.media_state === "purged" ? i18nSpan("recordings.detail.purgedPermanent", null, "span", "badge warning") : `<a class="button secondary" href="/api/recordings/${encodeURIComponent(recordingId)}/download" data-i18n="recordings.detail.downloadOriginal">${esc(t("recordings.detail.downloadOriginal"))}</a>`}` : ""}</div>
        ${live.epoch ? `<section class="detail-section"><h3 data-i18n="recordings.detail.liveAnalysis">${esc(t("recordings.detail.liveAnalysis"))}</h3><p>${esc(t("recordings.detail.liveStages", { capture: liveStageLabel(live.capture), asr: liveStageLabel(live.asr), summary: liveStageLabel(live.summary) }))}</p><p>${esc(t("recordings.detail.liveProgress", { min: Math.floor((live.through_seconds || 0) / 60), sec: Math.floor((live.through_seconds || 0) % 60), lag: Math.round(live.lag_seconds || 0), pending: live.pending_chunks || 0, eta: live.estimated_catchup_seconds == null ? "" : t("recordings.detail.liveEta", { sec: Math.round(live.estimated_catchup_seconds) }) }))}</p><p>${esc(t("recordings.detail.verifiedProgress", { min: Math.floor((live.verified_through_seconds || 0) / 60), sec: Math.floor((live.verified_through_seconds || 0) % 60), pending: live.verified_pending_chunks || 0 }))}</p><p>${esc(t("recordings.detail.runtimeDevice", { device: live.runtime?.device || t("recordings.detail.awaitingDevice"), fallback: live.runtime?.fallback_reason ? t("recordings.detail.fallbackSuffix") : "" }))}</p>${live.state === "fallback" ? `<div class="notice" data-i18n="recordings.detail.liveFallbackNotice">${esc(t("recordings.detail.liveFallbackNotice"))}</div>` : ""}${live.preview && !detail.summary ? `<h4 data-i18n="recordings.detail.previewSummaryHeading">${esc(t("recordings.detail.previewSummaryHeading"))}</h4><p style="white-space:pre-wrap">${esc(live.preview.summary_text)}</p><small>${esc(t("recordings.detail.previewSummaryNote", { time: formatDateTime(live.updated_at) }))}</small>` : ""}${live.text && !detail.transcript ? `<h4 data-i18n="recordings.detail.liveTextHeading">${esc(t("recordings.detail.liveTextHeading"))}</h4><small data-i18n="recordings.detail.liveTextNote">${esc(t("recordings.detail.liveTextNote"))}</small><p style="white-space:pre-wrap">${esc(live.text)}</p>` : ""}</section>` : ""}
        ${detail.summary || detail.transcript || !live.epoch ? summarySections(detail.summary, detail.transcript, { recordingId, title: row.program_title, durationSec: row.duration_sec, playable }) : `<div class="notice" data-i18n="recordings.detail.pendingFinalSummary">${esc(t("recordings.detail.pendingFinalSummary"))}</div>`}
        ${detail.transcript ? `<div class="button-row"><button class="button secondary" data-evidence-edit="${esc(recordingId)}" data-i18n="recordings.detail.editTranscriptBtn">${esc(t("recordings.detail.editTranscriptBtn"))}</button><button class="button secondary" data-analysis-regenerate="${esc(recordingId)}" data-i18n="recordings.detail.regenerateBtn">${esc(t("recordings.detail.regenerateBtn"))}</button></div>` : ""}
        ${detail.coverage ? `<section class="detail-section"><h3 data-i18n="recordings.detail.partsHeading">${esc(t("recordings.detail.partsHeading"))}</h3><button class="button small secondary" data-partial-transcripts="${esc(recordingId)}" data-i18n="recordings.detail.partialTranscriptsBtn">${esc(t("recordings.detail.partialTranscriptsBtn"))}</button><p data-i18n="recordings.detail.partsHint">${esc(t("recordings.detail.partsHint"))}</p>${detail.coverage.parts.map((p, i) => `<p>${i18nSpan("recordings.detail.partLine", { index: i + 1, offset: analysisClock(p.offset), duration: Math.round(p.duration) })} <button class="button small secondary" data-evidence-play="${esc(recordingId)}" data-part-id="${esc(p.id)}" data-start="0" data-i18n="common.play">${esc(t("common.play"))}</button> ${row.media_state === "purged" ? "" : `<a class="button small secondary" href="/api/recordings/${encodeURIComponent(recordingId)}/parts/${encodeURIComponent(p.id)}/download" data-i18n="common.download">${esc(t("common.download"))}</a>`} <a class="button small secondary" href="/api/recordings/${encodeURIComponent(recordingId)}/transcript/subtitles?format=srt&part_id=${encodeURIComponent(p.id)}" data-i18n="summaries.srtShort">${esc(t("summaries.srtShort"))}</a> <a class="button small secondary" href="/api/recordings/${encodeURIComponent(recordingId)}/transcript/subtitles?format=vtt&part_id=${encodeURIComponent(p.id)}" data-i18n="summaries.vttShort">${esc(t("summaries.vttShort"))}</a></p>`).join("")}<p>${esc(t("recordings.detail.missingIntervals", { intervals: missingIntervals }))}</p></section>` : ""}
        <section class="detail-section"><h3 data-i18n="recordings.detail.pushEventsHeading">${esc(t("recordings.detail.pushEventsHeading"))}</h3>${detail.push_events?.length ? detail.push_events.map(item => `<p>${esc(item.provider)} · ${esc(item.status)} · <span data-i18n-dt="${esc(item.updated_at || "")}">${esc(formatDateTime(item.updated_at))}</span></p>`).join("") : `<p data-i18n="recordings.detail.noPushEvents">${esc(t("recordings.detail.noPushEvents"))}</p>`}</section>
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
      toast(t("player.stillRecording"));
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
  let purgedFallback = false;
  let catchupProxyUrl = null;
  const recRow = detail?.recording || {};
  if (recRow.media_state === "purged") {
    const stub = { recordingId, partId, seekTo: () => false, destroy() {} };
    const purgedNotice = (key, params = null) => { host.innerHTML = `<div class="notice" ${i18nAttrs(key, params)}>${esc(t(key, params))}</div>`; return stub; };
    if (partId) return purgedNotice("player.purgedPartNotice");
    if (!recRow.catchup_fallback_available) return purgedNotice("player.purgedExpiredNotice");
    const startIso = recRow.start_time;
    let endIso = recRow.end_time;
    if (!endIso && startIso && Number(recRow.duration_sec) > 0) {
      endIso = new Date(new Date(startIso).getTime() + Number(recRow.duration_sec) * 1000).toISOString();
    }
    if (!startIso || !endIso) return purgedNotice("player.purgedNoRangeNotice");
    try {
      const query = new URLSearchParams({ channel_id: recRow.channel_id, start_time: startIso, end_time: endIso });
      const play = await api(`/api/catchup/play?${query}`);
      catchupProxyUrl = play.proxy_url;
      purgedFallback = true;
      hlsVod = true;
    } catch (error) {
      return purgedNotice("player.purgedCatchupFailed", { error: error.message });
    }
  }
  if (appState.recordingHls) { appState.recordingHls.destroy(); appState.recordingHls = null; }
  if (appState.catchupHls) { appState.catchupHls.destroy(); appState.catchupHls = null; }
  const mediaBase = `/api/recordings/${encodeURIComponent(recordingId)}${partId ? `/parts/${encodeURIComponent(partId)}` : ""}`;
  const preparingHintKey = purgedFallback ? "player.hintPurgedCatchup" : hlsVod ? "player.hintHlsVod" : "player.hintMp4";
  const purgedNotice = purgedFallback ? `<div class="notice" style="margin-bottom:10px;" data-i18n="player.purgedActiveBanner">${esc(t("player.purgedActiveBanner"))}</div>` : "";
  const downloadKey = partId ? "player.downloadPart" : "player.downloadOriginal";
  const downloadAction = purgedFallback ? "" : `<a class="button secondary" href="${mediaBase}/download" data-i18n="${downloadKey}">${esc(t(downloadKey))}</a>`;
  host.innerHTML = `${purgedNotice}<div class="video-shell">
    <video data-rec-video controls preload="metadata" playsinline></video>
    <div class="video-preparing" data-rec-preparing><span class="spinner"></span><strong data-i18n="player.preparing">${esc(t("player.preparing"))}</strong><small data-i18n="${preparingHintKey}">${esc(t(preparingHintKey))}</small></div>
  </div>${chapters.length ? '<div class="chapter-scrubber" data-chapter-scrubber></div>' : ""}<div class="playback-toolbar"><button class="button small secondary" data-seek-back type="button" data-i18n="player.seekBack">${esc(t("player.seekBack"))}</button><label class="speed-control"><span data-i18n="player.speed">${esc(t("player.speed"))}</span><select class="select" data-playback-rate><option value="0.5">0.5×</option><option value="0.75">0.75×</option><option value="1" selected>1×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option></select></label><button class="button small secondary" data-seek-forward type="button" data-i18n="player.seekForward">${esc(t("player.seekForward"))}</button>${chapters.length ? '<span class="chapter-now-badge" data-chapter-now></span>' : ""}<span class="playback-time" data-playback-time>00:00 / --:--</span></div>${showChapterList && chapters.length ? renderChapterListHtml(chapters, recordingId) : ""}${showActions ? `<div class="modal-actions">${downloadAction}<button class="button secondary" data-close-modal type="button" data-i18n="common.close">${esc(t("common.close"))}</button></div>` : ""}`;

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
  let activeChapterIdx = -1;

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
      scrubberSegments.push({ idx: -1, start: 0, end: sorted[0].start, titleKey: "player.introChapter", intro: true });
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

  if (nowBadge) {
    setI18nUpdater(nowBadge, () => {
      nowBadge.textContent = activeChapterIdx >= 0 && chapters[activeChapterIdx]
        ? t("player.nowPlaying", { title: chapters[activeChapterIdx].title })
        : "";
    });
  }

  const syncChapterUi = () => {
    if (!chapters.length) return;
    buildScrubber();
    const cur = Number.isFinite(video.currentTime) ? video.currentTime : 0;
    activeChapterIdx = -1;
    for (let i = chapters.length - 1; i >= 0; i -= 1) {
      if (cur + 0.5 >= (Number(chapters[i].media_start ?? chapters[i].start) || 0)) {
        activeChapterIdx = i;
        break;
      }
    }
    if (nowBadge) {
      nowBadge.textContent = activeChapterIdx >= 0 ? t("player.nowPlaying", { title: chapters[activeChapterIdx].title }) : "";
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
    if (hint) setI18n(hint, "player.seekingTo", { time: clock(pendingSeek) });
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
      tip.textContent = `${clock(hoverSec)} · ${seg.titleKey ? t(seg.titleKey) : seg.title}`;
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
      seekTo(seg.start + ratio * (seg.end - seg.start), true);
    });
  }

  if (showChapterList && chapterListEl && chapterListEl !== externalChapterList) {
    chapterListEl.addEventListener("click", event => {
      const btn = event.target.closest("[data-chapter-index]");
      if (!btn) return;
      event.stopPropagation();
      const ch = chapters[Number(btn.dataset.chapterIndex)];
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
    if (hint) setI18n(hint, "player.streamingSeek", { time: clock(pendingSeek), ready: clock(video.duration) });
    return false;
  };

  const loadMp4Fallback = () => {
    if (purgedFallback) {
      preparing.hidden = false;
      preparing.innerHTML = `<strong data-i18n="player.purgedStreamInterrupted">${esc(t("player.purgedStreamInterrupted"))}</strong><small data-i18n="player.purgedStreamInterruptedDetail">${esc(t("player.purgedStreamInterruptedDetail"))}</small>`;
      return;
    }
    if (fellBackToMp4) return;
    fellBackToMp4 = true;
    vodComplete = true;
    if (appState.recordingHls) { appState.recordingHls.destroy(); appState.recordingHls = null; }
    const hint = $("small", preparing);
    if (hint) setI18n(hint, "player.mp4FallbackHint");
    video.src = `${mediaBase}/play`;
    video.load();
  };

  video.addEventListener("loadedmetadata", () => {
    updateTime();
    if (pendingSeek > 0) { if (tryPendingSeek()) video.play().catch(() => {}); }
    else preparing.hidden = true;
  });
  video.addEventListener("canplay", () => { if (pendingSeek <= 0) preparing.hidden = true; });
  video.addEventListener("seeking", () => {
    if (programmaticSeek) { programmaticSeek = false; return; }
    pendingSeek = 0;
  });
  video.addEventListener("error", () => {
    if (hlsVod && !fellBackToMp4) { loadMp4Fallback(); return; }
    preparing.hidden = false;
    preparing.innerHTML = `<strong data-i18n="player.cannotPlay">${esc(t("player.cannotPlay"))}</strong><small data-i18n="player.cannotPlayDetail">${esc(t("player.cannotPlayDetail"))}</small>`;
  });
  video.addEventListener("timeupdate", updateTime);
  video.addEventListener("durationchange", () => { updateTime(); if (tryPendingSeek()) video.play().catch(() => {}); });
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
      manifestLoadPolicy: { default: { maxTimeToFirstByteMs: 20000, maxLoadTimeMs: 30000, timeoutRetry: { maxNumRetry: 2, retryDelayMs: 1000, maxRetryDelayMs: 4000 }, errorRetry: { maxNumRetry: 2, retryDelayMs: 1000, maxRetryDelayMs: 4000 } } },
      playlistLoadPolicy: { default: { maxTimeToFirstByteMs: 15000, maxLoadTimeMs: 25000, timeoutRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 4000 }, errorRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 4000 } } },
      xhrSetup(xhr) {
        const token = sessionStorage.getItem("iptv_api_token");
        if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      },
    });
    appState.recordingHls = hls;
    hls.on(window.Hls.Events.MANIFEST_PARSED, () => {
      startedPlayback = true;
      if (pendingSeek <= 0) { preparing.hidden = true; video.play().catch(() => {}); }
    });
    hls.on(window.Hls.Events.LEVEL_UPDATED, (_event, data) => {
      if (data?.details && !data.details.live) vodComplete = true;
      updateTime();
      if (tryPendingSeek()) video.play().catch(() => {});
    });
    hls.on(window.Hls.Events.FRAG_BUFFERED, () => {
      startedPlayback = true;
      if (pendingSeek <= 0) preparing.hidden = true;
    });
    hls.on(window.Hls.Events.ERROR, (_event, data) => {
      if (!data.fatal) return;
      if (!startedPlayback) { loadMp4Fallback(); return; }
      if (data.type === window.Hls.ErrorTypes.NETWORK_ERROR) hls.startLoad();
      else if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR) hls.recoverMediaError();
      else loadMp4Fallback();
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
      if (appState.recordingHls) { appState.recordingHls.destroy(); appState.recordingHls = null; }
      video.pause();
      video.removeAttribute("src");
      video.load();
    },
  };
}

async function openPlayer(recordingId, title, startSeconds = 0, partId = null, options = {}) {
  openModal(t("player.modalTitle", { title: title || t("recordings.defaultTitle") }), '<div id="standalone-player-host"><div class="page-loading"><span class="spinner"></span></div></div>', true, {
    preserveParent: Boolean(options.preserveParent),
    titleUpdater: () => t("player.modalTitle", { title: title || t("recordings.defaultTitle") }),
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
  if (!channelId) return toast(t("player.liveNoChannel"), "error");
  openModal(t("player.liveModalTitle", { title: title || channelId }), `<div class="video-shell">
    <video id="live-player" controls autoplay playsinline></video>
    <div class="video-preparing" id="live-preparing"><span class="spinner"></span><strong data-i18n="player.liveConnecting">${esc(t("player.liveConnecting"))}</strong><small data-i18n="player.liveConnectingHint">${esc(t("player.liveConnectingHint"))}</small></div>
  </div><div class="stream-picker" id="stream-picker" hidden style="display:flex;align-items:flex-end;gap:12px;padding:0 4px 10px;">
    <label class="field grow"><span data-i18n="player.liveLineLabel">${esc(t("player.liveLineLabel"))}</span><select class="select" id="stream-select" disabled><option data-i18n="common.loadingEllipsis">${esc(t("common.loadingEllipsis"))}</option></select></label>
    <span class="badge info" id="stream-badge" data-i18n="common.auto">${esc(t("common.auto"))}</span>
  </div><div class="live-note" data-i18n="player.liveNote">${esc(t("player.liveNote"))}</div><div class="modal-actions"><button class="button secondary" id="reload-live" type="button" data-i18n="player.liveReconnect">${esc(t("player.liveReconnect"))}</button><button class="button secondary" data-close-modal type="button" data-i18n="common.close">${esc(t("common.close"))}</button></div>`, true, {
    titleUpdater: () => t("player.liveModalTitle", { title: title || channelId }),
  });
  const video = $("#live-player");
  const preparing = $("#live-preparing");
  const source = `/api/channels/${encodeURIComponent(channelId)}/live`;
  let reconnectAttempts = 0;
  const connect = async (automatic = false) => {
    if (!automatic) reconnectAttempts = 0;
    if (appState.liveConnectTimer) { clearTimeout(appState.liveConnectTimer); appState.liveConnectTimer = null; }
    if (appState.liveHls) appState.liveHls.destroy();
    video.removeAttribute("src");
    video.load();
    preparing.hidden = false;
    preparing.innerHTML = `<span class="spinner"></span><strong data-i18n="player.liveConnecting">${esc(t("player.liveConnecting"))}</strong><small data-i18n="player.liveConnectingHint">${esc(t("player.liveConnectingHint"))}</small>`;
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
        fragLoadPolicy: { default: { maxTimeToFirstByteMs: 10000, maxLoadTimeMs: 20000, timeoutRetry: { maxNumRetry: 6, retryDelayMs: 1000, maxRetryDelayMs: 8000 }, errorRetry: { maxNumRetry: 6, retryDelayMs: 1000, maxRetryDelayMs: 8000 } } },
        manifestLoadPolicy: { default: { maxTimeToFirstByteMs: 10000, maxLoadTimeMs: 20000, timeoutRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 }, errorRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 } } },
        playlistLoadPolicy: { default: { maxTimeToFirstByteMs: 10000, maxLoadTimeMs: 20000, timeoutRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 }, errorRetry: { maxNumRetry: 4, retryDelayMs: 1000, maxRetryDelayMs: 8000 } } },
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
        if (data.type === window.Hls.ErrorTypes.NETWORK_ERROR) { hls.startLoad(); return; }
        if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR) { hls.recoverMediaError(); return; }
        if (video.videoWidth && !video.paused) return;
        preparing.hidden = false;
        preparing.innerHTML = `<strong data-i18n="player.liveFailed">${esc(t("player.liveFailed"))}</strong><small>${esc(data.reason || data.details || t("player.liveRetryHint"))}</small>`;
      });
      hls.loadSource(source);
      hls.attachMedia(video);
      appState.liveConnectTimer = setTimeout(() => {
        if (appState.liveHls !== hls || video.buffered.length) return;
        if (reconnectAttempts < 1) {
          reconnectAttempts += 1;
          preparing.hidden = false;
          preparing.innerHTML = `<span class="spinner"></span><strong data-i18n="player.liveAutoReconnect">${esc(t("player.liveAutoReconnect"))}</strong><small data-i18n="player.liveAutoReconnectHint">${esc(t("player.liveAutoReconnectHint"))}</small>`;
          connect(true);
          return;
        }
        preparing.hidden = false;
        preparing.innerHTML = `<strong data-i18n="player.liveNoBuffer">${esc(t("player.liveNoBuffer"))}</strong><small data-i18n="player.liveNoBufferHint">${esc(t("player.liveNoBufferHint"))}</small>`;
      }, 15000);
    } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
      video.src = source;
      video.play().catch(() => {});
    } else {
      preparing.innerHTML = `<strong data-i18n="player.liveUnsupported">${esc(t("player.liveUnsupported"))}</strong><small data-i18n="player.liveUnsupportedHint">${esc(t("player.liveUnsupportedHint"))}</small>`;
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
  video.addEventListener("timeupdate", () => { if (video.videoWidth && video.currentTime > 0) preparing.hidden = true; });
  video.addEventListener("error", () => {
    preparing.hidden = false;
    preparing.innerHTML = `<strong data-i18n="player.livePlayFailed">${esc(t("player.livePlayFailed"))}</strong><small data-i18n="player.livePlayFailedHint">${esc(t("player.livePlayFailedHint"))}</small>`;
  });
  $("#reload-live").addEventListener("click", () => connect(false));
  const loadStreams = async () => {
    const picker = $("#stream-picker");
    const select = $("#stream-select");
    const badgeEl = $("#stream-badge");
    try {
      const data = await api(`/api/channels/${encodeURIComponent(channelId)}/streams`);
      const sources = data.sources || [];
      if (!sources.length) {
        setI18n(badgeEl, "player.singleStream");
        select.innerHTML = `<option value="" selected data-i18n="player.singleStreamOption">${esc(t("player.singleStreamOption"))}</option>`;
        picker.hidden = false;
        return;
      }
      const activeId = data.active_source_id;
      const fillOptions = () => {
        const selected = select.value || activeId;
        select.innerHTML = sources.map(item => {
          const marks = [];
          if (item.preferred) marks.push(t("sources.rolePreferred"));
          if (item.locked) marks.push(t("sources.roleLocked"));
          const suffix = marks.length ? ` · ${marks.join(" / ")}` : "";
          const kind = t(SOURCE_KIND_KEYS[item.kind] || "sourceKind.fallback");
          return `<option value="${esc(item.source_id)}" ${item.source_id === selected ? "selected" : ""}>${esc(kind)} ${esc(item.label || item.host || t("sourceKind.fallback"))}${suffix}${streamQualityLabel(item.quality)}</option>`;
        }).join("");
      };
      setI18nUpdater(select, fillOptions);
      select.disabled = false;
      const fallback = data.active_state === "fallback";
      setI18n(badgeEl, data.policy === "manual" ? "common.manual" : fallback ? "channels.fallbackBadge" : "sources.rolePreferred");
      badgeEl.className = fallback ? "badge warning" : "badge info";
      picker.hidden = false;
      select.addEventListener("change", async () => {
        const sourceId = select.value;
        if (!sourceId || sourceId === activeId) return;
        select.disabled = true;
        try {
          await api(`/api/channels/${encodeURIComponent(channelId)}/source`, { method: "POST", body: { source_id: sourceId, mode: "temporary" } });
          toast(t("player.streamSwitched"));
          connect(false);
        } catch (error) { toast(error.message, "error"); }
        finally { select.disabled = false; }
      });
    } catch {
      setI18n(badgeEl, "player.streamInfoUnavailable");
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
    toast(t(res.deduplicated ? "player.catchupDedup" : "player.catchupQueued"));
    return res;
  } catch (error) {
    toast(error.message, "error");
    return null;
  } finally {
    if (triggerButton) triggerButton.disabled = false;
  }
}

async function openCatchupPlayer(channelId, startTime, endTime, title = "") {
  if (!channelId || !startTime || !endTime) return toast(t("player.catchupMissingRange"), "error");
  if (appState.catchupHls) { appState.catchupHls.destroy(); appState.catchupHls = null; }
  const sessionId = (appState.catchupSessionId || 0) + 1;
  appState.catchupSessionId = sessionId;
  const displayTitle = () => title || t("player.catchupDefaultTitle", { channel: channelName(channelId) });
  openModal(t("player.catchupModalTitle", { title: displayTitle() }), `<div class="video-shell">
    <video id="catchup-player" controls preload="metadata" playsinline></video>
    <div class="video-preparing" id="catchup-preparing"><span class="spinner"></span><strong data-i18n="player.catchupConnecting">${esc(t("player.catchupConnecting"))}</strong><small data-i18n="player.catchupConnectingHint">${esc(t("player.catchupConnectingHint"))}</small></div>
  </div>
  <div class="playback-toolbar">
    <button class="button small secondary" id="catchup-seek-back" type="button" data-i18n="player.seekBack">${esc(t("player.seekBack"))}</button>
    <label class="speed-control"><span data-i18n="player.speed">${esc(t("player.speed"))}</span><select class="select" id="catchup-playback-rate"><option value="0.5">0.5×</option><option value="0.75">0.75×</option><option value="1" selected>1×</option><option value="1.25">1.25×</option><option value="1.5">1.5×</option><option value="2">2×</option></select></label>
    <button class="button small secondary" id="catchup-seek-forward" type="button" data-i18n="player.seekForward">${esc(t("player.seekForward"))}</button>
    <button class="button small secondary" id="catchup-retry" type="button" data-i18n-title="player.catchupRetryTitle" title="${esc(t("player.catchupRetryTitle"))}" data-i18n="player.catchupRetryBtn">${esc(t("player.catchupRetryBtn"))}</button>
    <span class="playback-time" id="catchup-time">00:00 / --:--</span>
  </div>
  <div class="live-note" id="catchup-range-note"></div>
  <div class="modal-actions">
    <button class="button" id="catchup-download-summary" type="button" data-i18n="player.catchupDownloadBtn">${esc(t("player.catchupDownloadBtn"))}</button>
    <button class="button secondary" data-close-modal type="button" data-i18n="common.close">${esc(t("common.close"))}</button>
  </div>`, true, {
    titleUpdater: () => t("player.catchupModalTitle", { title: displayTitle() }),
  });

  const rangeNote = $("#catchup-range-note");
  if (rangeNote) {
    setI18nUpdater(rangeNote, () => {
      rangeNote.textContent = t("player.catchupRangeNote", { start: formatDateTime(startTime), end: formatTime(endTime) });
    });
  }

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
    const resumeLabel = lastGoodTime > 1 ? t("player.catchupResumeSuffix", { time: clock(lastGoodTime) }) : "";
    preparing.innerHTML = `<strong>${esc(heading)}</strong><small>${esc(detail)}</small>
      <div style="margin-top:10px;"><button class="button small" id="catchup-overlay-retry" type="button">${esc(t("player.catchupRetryBtn"))}${esc(resumeLabel)}</button></div>`;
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
    preparing.innerHTML = `<span class="spinner"></span><strong>${esc(statusText || (safeResume > 0 ? t("player.catchupReconnecting", { time: clock(safeResume) }) : t("player.catchupConnecting")))}</strong><small data-i18n="player.catchupConnectingHint">${esc(t("player.catchupConnectingHint"))}</small>`;
    if (appState.catchupHls) { appState.catchupHls.destroy(); appState.catchupHls = null; }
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
          if (info.type === window.Hls.ErrorTypes.MEDIA_ERROR) { hls.recoverMediaError(); return; }
          if (info.type === window.Hls.ErrorTypes.NETWORK_ERROR) {
            const statusCode = info.response?.code || 0;
            const nowMs = Date.now();
            if (statusCode !== 403 && !localReloadUsed) { localReloadUsed = true; hls.startLoad(); return; }
            if (autoRecoverAttempts < MAX_AUTO_RECOVER && (nowMs - lastRecoverAt) >= 4000) {
              autoRecoverAttempts += 1;
              lastRecoverAt = nowMs;
              const reason = statusCode === 403
                ? t("player.catchupTokenRefreshed")
                : t("player.catchupAutoReconnect", { attempt: autoRecoverAttempts, max: MAX_AUTO_RECOVER });
              connectCatchupStream(lastGoodTime, { statusText: reason });
              return;
            }
            const detail = t(statusCode === 403 ? "player.catchupAuthExpired" : "player.catchupStreamBroken");
            showCatchupError(t("player.catchupLoadFailed"), detail);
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
        preparing.innerHTML = `<strong data-i18n="player.catchupUnsupported">${esc(t("player.catchupUnsupported"))}</strong><small data-i18n="player.catchupUnsupportedHint">${esc(t("player.catchupUnsupportedHint"))}</small>`;
      }
      if (isManual) toast(safeResume > 0 ? t("player.catchupManualResume", { time: clock(safeResume) }) : t("player.catchupManualReload"));
    } catch (error) {
      if (!isAlive()) return;
      showCatchupError(t("player.catchupOpenFailed"), error.message || t("shell.requestFailed", { status: "?" }));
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

  openModal(t("player.customCatchupTitle"), `<form id="custom-catchup-form" class="form-grid">
    ${!catchupChannels.length ? `<div class="notice warning wide" data-i18n="player.customCatchupNoSource">${esc(t("player.customCatchupNoSource"))}</div>` : ""}
    <label class="field wide"><span data-i18n="common.channel">${esc(t("common.channel"))}</span><select class="select" name="channel_id" required>${channelOptions(options, selectedId, false)}</select></label>
    <label class="field"><span data-i18n="common.date">${esc(t("common.date"))}</span><input class="input" type="date" name="date" required value="${localDateValue(startDefault)}"></label>
    <label class="field"><span data-i18n="common.startTime">${esc(t("common.startTime"))}</span><input class="input" type="time" name="start_hm" required value="${fmtTime(startDefault)}"></label>
    <label class="field"><span data-i18n="common.endTime">${esc(t("common.endTime"))}</span><input class="input" type="time" name="end_hm" required value="${fmtTime(endDefault)}"></label>
    <label class="field wide"><span data-i18n="player.customCatchupTitleLabel">${esc(t("player.customCatchupTitleLabel"))}</span><input class="input" name="program_title" maxlength="200" data-i18n-placeholder="player.customCatchupTitlePlaceholder" placeholder="${esc(t("player.customCatchupTitlePlaceholder"))}"></label>
    <p class="form-hint wide" data-i18n="player.customCatchupHint">${esc(t("player.customCatchupHint"))}</p>
    <div class="modal-actions wide">
      <button class="button secondary" data-close-modal type="button" data-i18n="common.cancel">${esc(t("common.cancel"))}</button>
      <button class="button secondary" type="button" id="custom-catchup-play" data-i18n="epg.catchupPlay">${esc(t("epg.catchupPlay"))}</button>
      <button class="button" type="submit" data-i18n="player.catchupDownloadBtn">${esc(t("player.catchupDownloadBtn"))}</button>
    </div>
  </form>`, false, { titleKey: "player.customCatchupTitle" });

  const resolveRange = () => {
    const data = new FormData($("#custom-catchup-form"));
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
    openCatchupPlayer(chId, startIso, endIso, title || t("player.customCatchupDefaultName", { channel: channelName(chId) }));
  });

  $("#custom-catchup-form").addEventListener("submit", async event => {
    event.preventDefault();
    const { chId, startIso, endIso, title } = resolveRange();
    const res = await enqueueCatchupRecording(chId, startIso, endIso, title);
    if (res) { closeModal(); renderRoute(); }
  });
}

async function openSummaryDetail(summaryId, initialScroll = 0, fromStack = false) {
  const ctx = {
    restore: scrollTop => openSummaryDetail(summaryId, scrollTop, true),
    chapters: [],
  };
  openModal(t("summaries.detailTitle"), '<div class="page-loading"><span class="spinner"></span></div>', true, {
    fromStack,
    titleKey: "summaries.detailTitle",
    context: ctx,
  });
  try {
    const row = await api(`/api/summaries/${summaryId}`);
    ctx.chapters = row.chapters || [];
    const recId = idOf(row.recording_id);
    const playable = Boolean(recId) && row.recording_playable !== false;
    if (row.program_title) {
      appState.modalTitleUpdater = null;
      $("#modal-title").textContent = row.program_title;
    } else {
      setModalTitleI18n(() => t("summaries.detailTitle"));
    }
    $("#modal-body").innerHTML = `<div class="detail-stack"><div class="meta-row"><span class="badge info">${esc(row.channel_id)}</span><span data-i18n-dt="${esc(row.start_time || row.created_at || "")}">${esc(formatDateTime(row.start_time || row.created_at))}</span></div>${summarySections(row, row.transcript, { recordingId: recId, title: row.program_title, durationSec: row.recording_duration_sec, playable })}<div class="button-row">${recId ? `<button class="button" data-summary-play data-i18n="summaries.playLinked">${esc(t("summaries.playLinked"))}</button><button class="button secondary" data-analysis-regenerate="${esc(recId)}" data-i18n="recordings.detail.regenerateShortBtn">${esc(t("recordings.detail.regenerateShortBtn"))}</button>` : ""}</div></div>`;
    $("[data-summary-play]")?.addEventListener("click", () => playInModalOrInline(recId, row.program_title, 0, null, true));
    if (initialScroll > 0) $("#modal-body").scrollTop = initialScroll;
  } catch (error) { $("#modal-body").innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
}

const CANONICAL_CATEGORIES = ["央视频道", "卫视频道", "国际频道", "地方与其他"];
const CATEGORY_KEYS = {
  "央视频道": "category.national",
  "卫视频道": "category.satellite",
  "国际频道": "category.international",
  "地方与其他": "category.regionalOther",
};

function openChannelCreateForm() {
  const rowHtml = (index, value = {}) => `
    <div class="source-input-row" data-source-row>
      <input class="input" name="source_url" required data-i18n-placeholder="channels.form.sourceUrlPlaceholder" placeholder="${esc(t("channels.form.sourceUrlPlaceholder"))}" value="${esc(value.url || "")}">
      <input class="input" name="source_name" maxlength="100" data-i18n-placeholder="channels.form.sourceNamePlaceholder" placeholder="${esc(t("channels.form.sourceNamePlaceholder"))}" value="${esc(value.name || "")}">
      <label class="inline-check"><input type="radio" name="primary_index" value="${index}" ${index === 0 ? "checked" : ""}> <span data-i18n="channels.form.primary">${esc(t("channels.form.primary"))}</span></label>
      <button class="button small ghost" type="button" data-remove-source ${index === 0 ? "hidden" : ""} data-i18n="common.remove">${esc(t("common.remove"))}</button>
    </div>`;
  openModal(t("channels.createTitle"), `<form id="channel-create-form" class="form-grid">
    <label class="field wide"><span data-i18n="channels.form.id">${esc(t("channels.form.id"))}</span><input class="input" name="channel_id" required maxlength="100" data-i18n-placeholder="channels.form.idPlaceholder" placeholder="${esc(t("channels.form.idPlaceholder"))}"></label>
    <label class="field wide"><span data-i18n="channels.form.name">${esc(t("channels.form.name"))}</span><input class="input" name="name" required maxlength="100" data-i18n-placeholder="channels.form.namePlaceholder" placeholder="${esc(t("channels.form.namePlaceholder"))}"></label>
    <div class="field wide"><span data-i18n="channels.form.sources">${esc(t("channels.form.sources"))}</span>
      <div id="source-inputs" class="source-input-list">${rowHtml(0)}</div>
      <button class="button small secondary" type="button" id="add-source-row" data-i18n="channels.form.addSourceRow">${esc(t("channels.form.addSourceRow"))}</button>
      <p class="form-hint" data-i18n="channels.form.sourceHint">${esc(t("channels.form.sourceHint"))}</p>
    </div>
    <label class="field"><span data-i18n="channels.form.category">${esc(t("channels.form.category"))}</span><select class="select" name="category">${CANONICAL_CATEGORIES.map(c => `<option value="${esc(c)}" data-i18n="${CATEGORY_KEYS[c]}">${esc(t(CATEGORY_KEYS[c]))}</option>`).join("")}</select></label>
    <label class="field"><span data-i18n="common.status">${esc(t("common.status"))}</span><select class="select" name="enabled"><option value="true" selected data-i18n="common.enabled">${esc(t("common.enabled"))}</option><option value="false" data-i18n="common.disable">${esc(t("common.disable"))}</option></select></label>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button" data-i18n="common.cancel">${esc(t("common.cancel"))}</button><button class="button" type="submit" data-i18n="common.add">${esc(t("common.add"))}</button></div>
  </form>`, false, { titleKey: "channels.createTitle" });
  const container = $("#source-inputs");
  const renumber = () => {
    $$("[data-source-row]", container).forEach((row, index) => {
      row.querySelector("[name=primary_index]").value = String(index);
      row.querySelector("[data-remove-source]").hidden = index === 0;
    });
  };
  $("#add-source-row").addEventListener("click", () => {
    if ($$("[data-source-row]", container).length >= 20) return toast(t("channels.form.maxSources"), "error");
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
    if (!sources.length) return toast(t("channels.form.urlRequired"), "error");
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
      toast(t("channels.form.createdToast"));
      closeModal();
      appState.channels = null;
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

function openChannelAdminForm(channel) {
  openModal(t("channels.editTitle", { id: channel.channel_id }), `<form id="channel-admin-form" class="form-grid">
    <label class="field wide"><span data-i18n="channels.form.displayName">${esc(t("channels.form.displayName"))}</span><input class="input" name="name_override" maxlength="100" value="${esc(channel.name_override || "")}" data-i18n-placeholder="channels.form.displayNamePlaceholder" data-i18n-placeholder-params="${esc(JSON.stringify({ name: channel.name }))}" placeholder="${esc(t("channels.form.displayNamePlaceholder", { name: channel.name }))}"></label>
    <label class="field"><span data-i18n="channels.form.category">${esc(t("channels.form.category"))}</span><select class="select" name="category_override"><option value="" id="default-cat-opt">${esc(t("channels.form.defaultCategory", { category: I18N.translateCategory(channel.category) }))}</option>${CANONICAL_CATEGORIES.map(c => `<option value="${esc(c)}" data-i18n="${CATEGORY_KEYS[c]}" ${channel.category_override === c ? "selected" : ""}>${esc(t(CATEGORY_KEYS[c]))}</option>`).join("")}</select></label>
    <label class="field"><span data-i18n="channels.col.weight">${esc(t("channels.col.weight"))}</span><input class="input" name="sort_weight" type="number" value="${channel.sort_weight ?? ""}" data-i18n-placeholder="channels.form.weightPlaceholder" placeholder="${esc(t("channels.form.weightPlaceholder"))}"></label>
    <div class="field"><span data-i18n="channels.form.currentState">${esc(t("channels.form.currentState"))}</span><p class="meta-row">${channel.disabled === true ? i18nSpan("common.disabledPast", null, "span", "badge") : i18nSpan("common.enabled", null, "span", "badge success")}</p></div>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button" data-i18n="common.cancel">${esc(t("common.cancel"))}</button><button class="button" type="submit" data-i18n="common.save">${esc(t("common.save"))}</button></div>
  </form>`, false, { titleKey: "channels.editTitle", titleParams: { id: channel.channel_id } });
  setI18nUpdater($("#default-cat-opt"), () => {
    $("#default-cat-opt").textContent = t("channels.form.defaultCategory", { category: I18N.translateCategory(channel.category) });
  });
  $("#channel-admin-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const nameOverride = data.get("name_override").trim();
    const categoryOverride = data.get("category_override");
    const sortWeight = data.get("sort_weight").trim();
    const body = {
      name_override: nameOverride || null,
      category_override: categoryOverride || null,
      sort_weight: sortWeight === "" ? null : Number(sortWeight),
    };
    try {
      await api(`/api/channels/${encodeURIComponent(channel.channel_id)}`, { method: "PATCH", body });
      toast(t("channels.form.updatedToast"));
      closeModal();
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

async function openChannelDetail(channelId) {
  openModal(t("channels.detailTitle"), '<div class="page-loading"><span class="spinner"></span></div>', true, { titleKey: "channels.detailTitle" });
  try {
    const detail = await api(`/api/channels/${encodeURIComponent(channelId)}/detail`);
    const row = detail.channel;
    appState.modalTitleUpdater = null;
    $("#modal-title").textContent = `${row.name} · ${channelId}`;
    const streams = detail.streams?.sources || [];
    const renderSources = () => streams.map(s => `<tr>
        <td>${s.preferred ? i18nSpan("sources.rolePreferred", null, "span", "badge success") : ""}${s.locked && !s.preferred ? i18nSpan("sources.roleLocked", null, "span", "badge info") : ""}${s.current && !s.preferred ? i18nSpan("sources.roleCurrent", null, "span", "badge warning") : ""}${!s.enabled ? i18nSpan("common.disabledPast", null, "span", "badge") : ""}<br><small>${esc(s.label || "")}</small></td>
        <td><span title="${esc(s.url)}">${esc((() => { try { return new URL(s.url).host; } catch { return s.url; } })())}</span>${s.quality?.valid === false ? `<small class="danger">${esc(shorten(s.quality?.error || t("sources.test.bad"), 40))}</small>` : ""}</td>
        <td>${i18nSpan(SOURCE_KIND_KEYS[s.kind] || "sourceKind.fallback", null, "span", "badge")}</td>
        <td><div class="table-actions">${!s.preferred && s.origin !== "seed" ? `<button class="button small secondary" data-detail-preferred="${esc(s.source_id)}" data-i18n="channels.detail.setPreferred">${esc(t("channels.detail.setPreferred"))}</button>` : ""}${s.origin !== "seed" ? `<button class="button small danger" data-detail-delete="${esc(s.source_id)}" data-i18n="common.delete">${esc(t("common.delete"))}</button>` : ""}</div></td>
      </tr>`).join("");
    $("#modal-body").innerHTML = `<div class="detail-stack">
      <dl class="definition-grid">
        <div><dt data-i18n="channels.detail.channel">${esc(t("channels.detail.channel"))}</dt><dd>${esc(row.name)}</dd></div>
        <div><dt data-i18n="channels.form.category">${esc(t("channels.form.category"))}</dt><dd id="detail-channel-cat">${esc(I18N.translateCategory(row.category))}</dd></div>
        <div><dt data-i18n="channels.detail.epgMatch">${esc(t("channels.detail.epgMatch"))}</dt><dd>${detail.epg?.matched ? i18nSpan("channels.detail.epgMatched", { count: detail.epg.program_count }, "span", "badge success") : i18nSpan("channels.detail.epgUnmatched", null, "span", "badge")}</dd></div>
        <div><dt data-i18n="channels.detail.streamCount">${esc(t("channels.detail.streamCount"))}</dt><dd ${i18nAttrs("common.countStreams", { count: streams.length })}>${esc(t("common.countStreams", { count: streams.length }))}</dd></div>
        <div><dt data-i18n="channels.detail.catchup">${esc(t("channels.detail.catchup"))}</dt><dd>${row.catchup?.enabled ? (row.catchup.health === "auth_expired" ? i18nSpan("channels.detail.catchupExpired", null, "span", "badge danger") : i18nSpan("channels.detail.catchupDays", { days: row.catchup.days || 7, mode: row.catchup.mode || "default" }, "span", "badge success")) : i18nSpan("channels.detail.catchupUnconfigured", null, "span", "badge")}</dd></div>
      </dl>
      <section class="detail-section"><h3 data-i18n="channels.form.sources">${esc(t("channels.form.sources"))}</h3>
        <div class="button-row" style="margin-bottom:8px"><button class="button small secondary" type="button" data-detail-add-source data-i18n="channels.detail.addSource">${esc(t("channels.detail.addSource"))}</button></div>
        ${streams.length ? `<div class="data-table-wrap"><table class="data-table"><thead><tr><th data-i18n="channels.detail.colLine">${esc(t("channels.detail.colLine"))}</th><th data-i18n="channels.detail.colHost">${esc(t("channels.detail.colHost"))}</th><th data-i18n="channels.detail.colType">${esc(t("channels.detail.colType"))}</th><th></th></tr></thead><tbody>${renderSources()}</tbody></table></div>` : `<p data-i18n="channels.detail.noStreams">${esc(t("channels.detail.noStreams"))}</p>`}
      </section>
      <section class="detail-section"><h3 data-i18n="channels.detail.recentRecordings">${esc(t("channels.detail.recentRecordings"))}</h3>${detail.recent_recordings?.length ? detail.recent_recordings.map(r => `<p class="meta-row">${badge(r.status)}<span>${esc(r.program_title || "—")}</span><span data-i18n-dt="${esc(r.start_time || "")}">${esc(formatDateTime(r.start_time))}</span></p>`).join("") : `<p data-i18n="channels.detail.noRecordings">${esc(t("channels.detail.noRecordings"))}</p>`}</section>
    </div>`;
    setI18nUpdater($("#detail-channel-cat"), () => { $("#detail-channel-cat").textContent = I18N.translateCategory(row.category); });
    $("#modal-body").addEventListener("click", async event => {
      const preferred = event.target.closest("[data-detail-preferred]");
      const del = event.target.closest("[data-detail-delete]");
      const add = event.target.closest("[data-detail-add-source]");
      if (preferred) {
        try {
          await api(`/api/sources/${encodeURIComponent(preferred.dataset.detailPreferred)}/preferred`, { method: "POST" });
          toast(t("channels.detail.preferredToast"));
          await openChannelDetail(channelId);
        } catch (error) { toast(error.message, "error"); }
        return;
      }
      if (del) {
        const source = streams.find(item => item.source_id === del.dataset.detailDelete);
        if (!confirm(t("channels.detail.confirmDeleteSource", { label: source?.label || source?.url || "" }))) return;
        try {
          await api(`/api/sources/${encodeURIComponent(source.source_id)}`, { method: "DELETE" });
          toast(t("channels.detail.sourceDeletedToast"));
          await openChannelDetail(channelId);
        } catch (error) { toast(error.message, "error"); }
        return;
      }
      if (add) {
        const url = prompt(t("channels.detail.promptSourceUrl"));
        if (!url) return;
        try {
          await api("/api/sources", { method: "POST", body: { name: t("channels.detail.defaultSourceName", { name: row.name }), url: url.trim(), channel_id: channelId } });
          toast(t("channels.detail.sourceAddedToast"));
          await openChannelDetail(channelId);
        } catch (error) { toast(error.message, "error"); }
      }
    });
  } catch (error) { $("#modal-body").innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
}

const SOURCE_KIND_KEYS = {
  udpxy: "sourceKind.udpxy",
  m3u: "sourceKind.m3u",
  custom: "sourceKind.custom",
  backup_m3u: "sourceKind.backup_m3u",
  legacy: "sourceKind.legacy",
};

const SOURCE_ORIGIN_KEYS = {
  seed: "sourceOrigin.seed",
  custom: "sourceOrigin.custom",
  import: "sourceOrigin.import",
  migration: "sourceOrigin.migration",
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
      .then(() => { toast(t("sources.boundToast")); renderRoute(); })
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
    if (!confirm(t("sources.confirmPreferred"))) return;
    try {
      await api(`/api/sources/${encodeURIComponent(preferred.dataset.sourcePreferred)}/preferred`, { method: "POST" });
      toast(t("sources.preferredToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
    return;
  }
  if (use) {
    try {
      await api(`/api/sources/${encodeURIComponent(use.dataset.sourceUse)}/activate`, { method: "POST", body: { mode: "temporary" } });
      toast(t("sources.tempUsedToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
    return;
  }
  if (toggle) {
    try {
      await api(`/api/sources/${encodeURIComponent(toggle.dataset.sourceToggle)}`, { method: "PATCH", body: { enabled: toggle.dataset.sourceEnabled === "true" } });
      toast(t("sources.statusUpdatedToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
    return;
  }
  if (edit) {
    const row = rows.find(item => item.source_id === edit.dataset.sourceEdit);
    return openSourceForm(channels, row);
  }
  if (del) {
    const row = rows.find(item => item.source_id === del.dataset.sourceDelete);
    if (!confirm(t("sources.confirmDelete", { label: row?.label || row?.url || "" }))) return;
    try {
      await api(`/api/sources/${encodeURIComponent(row.source_id)}`, { method: "DELETE" });
      toast(t("sources.deletedToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  }
}

function openSourceForm(channels, existing = null) {
  const titleKey = existing ? "sources.form.editTitle" : "sources.form.createTitle";
  const hintKey = existing ? "sources.form.editHint" : "sources.form.createHint";
  const submitKey = existing ? "common.save" : "common.add";
  openModal(t(titleKey), `<form id="source-form" class="form-grid">
    <label class="field wide"><span data-i18n="sources.form.name">${esc(t("sources.form.name"))}</span><input class="input" name="name" required maxlength="100" value="${esc(existing?.label || "")}" data-i18n-placeholder="sources.form.namePlaceholder" placeholder="${esc(t("sources.form.namePlaceholder"))}"></label>
    <label class="field wide"><span data-i18n="sources.form.url">${esc(t("sources.form.url"))}</span><input class="input" name="url" required value="${esc(existing?.url || "")}" placeholder="http://... / https://..."></label>
    <label class="field wide"><span data-i18n="sources.form.bindChannel">${esc(t("sources.form.bindChannel"))}</span><select class="select" name="channel_id"><option value="" data-i18n="sources.form.unbound">${esc(t("sources.form.unbound"))}</option>${channels.map(c => `<option value="${esc(c.channel_id)}" ${c.channel_id === (existing?.channel_id || "") ? "selected" : ""}>${esc(c.name || c.channel_id)}</option>`).join("")}</select></label>
    <label class="field wide"><span data-i18n="sources.form.note">${esc(t("sources.form.note"))}</span><input class="input" name="note" maxlength="200" value="${esc(existing?.note || "")}" data-i18n-placeholder="sources.form.notePlaceholder" placeholder="${esc(t("sources.form.notePlaceholder"))}"></label>
    <label class="field"><span data-i18n="common.status">${esc(t("common.status"))}</span><select class="select" name="enabled"><option value="true" data-i18n="common.enabled" ${existing?.enabled !== false ? "selected" : ""}>${esc(t("common.enabled"))}</option><option value="false" data-i18n="common.disable" ${existing?.enabled === false ? "selected" : ""}>${esc(t("common.disable"))}</option></select></label>
    ${!existing ? `<label class="field"><span data-i18n="sources.form.priority">${esc(t("sources.form.priority"))}</span><label class="check" style="margin-top:8px"><input type="checkbox" name="set_preferred"><span data-i18n="sources.form.setPreferred">${esc(t("sources.form.setPreferred"))}</span></label></label>` : ""}
    <p class="form-hint wide" data-i18n="${hintKey}">${esc(t(hintKey))}</p>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button" data-i18n="common.cancel">${esc(t("common.cancel"))}</button><button class="button" type="submit" data-i18n="${submitKey}">${esc(t(submitKey))}</button></div>
  </form>`, false, { titleKey });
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
      toast(t(existing ? "sources.form.updatedToast" : (body.set_preferred && body.channel_id ? "sources.form.addedPreferredToast" : "sources.form.addedToast")));
      closeModal();
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

function openImportForm(options = {}) {
  const existingChannelCount = Number(options.channelCount ?? (appState.channels || []).length);
  const defaultMode = options.defaultMode || (existingChannelCount === 0 ? "preferred_live" : "catchup_only");
  const defaultCreateMissing = existingChannelCount === 0;
  openModal(t("import.title"), `<form id="import-form" class="form-grid">
    <div class="field wide">
      <span data-i18n="import.methodLabel">${esc(t("import.methodLabel"))}</span>
      <div class="button-row" id="import-input-tabs">
        <button class="button small" type="button" data-import-tab="file" data-i18n="import.tabFile">${esc(t("import.tabFile"))}</button>
        <button class="button small secondary" type="button" data-import-tab="paste" data-i18n="import.tabPaste">${esc(t("import.tabPaste"))}</button>
        <button class="button small secondary" type="button" data-import-tab="url" data-i18n="import.tabUrl">${esc(t("import.tabUrl"))}</button>
      </div>
    </div>
    <div class="field wide" data-import-pane="file">
      <span data-i18n="import.fileLabel">${esc(t("import.fileLabel"))}</span>
      <label class="file-dropzone" id="import-dropzone">
        <input type="file" id="import-file-input" accept=".m3u,.m3u8,.txt,text/plain,audio/x-mpegurl,application/vnd.apple.mpegurl" hidden>
        <strong id="import-file-label" data-i18n="import.dropLabel">${esc(t("import.dropLabel"))}</strong>
        <small id="import-file-meta" data-i18n="import.dropMeta">${esc(t("import.dropMeta"))}</small>
      </label>
    </div>
    <label class="field wide" data-import-pane="paste" hidden>
      <span data-i18n="import.pasteLabel">${esc(t("import.pasteLabel"))}</span>
      <textarea class="input" name="paste_content" rows="5" placeholder="#EXTM3U&#10;#EXTINF:-1 tvg-id=&quot;DEMO-TECH&quot; ...,Demo Tech Live&#10;http://..."></textarea>
    </label>
    <label class="field wide" data-import-pane="url" hidden>
      <span data-i18n="import.urlLabel">${esc(t("import.urlLabel"))}</span>
      <input class="input" name="source" placeholder="https://example.com/channels.m3u">
    </label>
    <label class="field"><span data-i18n="import.modeLabel">${esc(t("import.modeLabel"))}</span>
      <select class="select" name="import_mode" id="import-mode-select">
        <option value="catchup_only" data-i18n="import.modeCatchupOnly" ${defaultMode === "catchup_only" ? "selected" : ""}>${esc(t("import.modeCatchupOnly"))}</option>
        <option value="backup_live" data-i18n="import.modeBackup" ${defaultMode === "backup_live" ? "selected" : ""}>${esc(t("import.modeBackup"))}</option>
        <option value="preferred_live" data-i18n="import.modePreferred" ${defaultMode === "preferred_live" ? "selected" : ""}>${esc(t("import.modePreferred"))}</option>
      </select>
    </label>
    <label class="field"><span data-i18n="import.batchLabel">${esc(t("import.batchLabel"))}</span>
      <input class="input" name="batch_name" maxlength="60" data-i18n-placeholder="import.batchPlaceholder" placeholder="${esc(t("import.batchPlaceholder"))}">
    </label>
    <label class="field wide" id="import-create-missing-wrap" ${defaultMode === "catchup_only" ? "hidden" : ""}>
      <label class="check"><input type="checkbox" name="create_missing_channels" ${defaultCreateMissing ? "checked" : ""}><span data-i18n="import.createMissing">${esc(t("import.createMissing"))}</span></label>
    </label>
    <label class="field wide"><span data-i18n="import.matchMethod">${esc(t("import.matchMethod"))}</span>
      <div class="inline-checks">
        <label><input type="checkbox" name="match" value="tvg_id" checked> tvg-id</label>
        <label><input type="checkbox" name="match" value="name" checked> <span data-i18n="import.matchName">${esc(t("import.matchName"))}</span></label>
        <label><input type="checkbox" name="match" value="normalized_name" checked> <span data-i18n="import.matchNormalized">${esc(t("import.matchNormalized"))}</span></label>
      </div>
    </label>
    <p class="form-hint wide" id="import-mode-hint"></p>
    <div id="import-preview" class="wide"></div>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button" data-i18n="common.cancel">${esc(t("common.cancel"))}</button><button class="button" type="button" id="import-preview-btn" data-i18n="import.previewBtn">${esc(t("import.previewBtn"))}</button><button class="button secondary" type="button" id="import-apply-btn" disabled data-i18n="import.applyBtn">${esc(t("import.applyBtn"))}</button></div>
  </form>`, true, { titleKey: "import.title" });

  let activeTab = "file";
  let uploadedText = "";
  let uploadedFilename = "";
  let lastPayload = null;

  const updateHint = () => {
    const mode = $("#import-mode-select").value;
    $("#import-create-missing-wrap").hidden = mode === "catchup_only";
    const hintKeys = {
      catchup_only: "import.hintCatchupOnly",
      backup_live: "import.hintBackup",
      preferred_live: "import.hintPreferred",
    };
    if (hintKeys[mode]) setI18n($("#import-mode-hint"), hintKeys[mode]);
    else $("#import-mode-hint").textContent = "";
  };
  updateHint();
  $("#import-mode-select").addEventListener("change", updateHint);

  const switchTab = tab => {
    activeTab = tab;
    $$("[data-import-tab]").forEach(btn => btn.classList.toggle("secondary", btn.dataset.importTab !== tab));
    $$("[data-import-pane]").forEach(pane => { pane.hidden = pane.dataset.importPane !== tab; });
  };
  $("#import-input-tabs").addEventListener("click", event => {
    const btn = event.target.closest("[data-import-tab]");
    if (btn) switchTab(btn.dataset.importTab);
  });

  const handleFile = async file => {
    if (!file) return;
    if (file.size > 10 * 1024 * 1024) return toast(t("import.fileTooLarge"), "error");
    uploadedText = await file.text();
    uploadedFilename = file.name || "upload.m3u";
    setI18n($("#import-file-label"), "import.fileSelected", { name: uploadedFilename });
    setI18n($("#import-file-meta"), "import.fileMeta", { size: formatBytes(file.size) });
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
    if (activeTab === "file") return { ...base, content: uploadedText, filename: uploadedFilename || null, source: null };
    if (activeTab === "paste") return { ...base, content: $("#import-form [name=paste_content]").value, filename: null, source: null };
    return { ...base, source: $("#import-form [name=source]").value.trim(), content: null, filename: null };
  };

  const actionBadge = row => {
    if (row.action === "create_channel") return i18nSpan("import.actionCreateChannel", null, "span", "badge success");
    if (row.action === "create") return i18nSpan("import.actionCreate", null, "span", "badge success");
    if (row.action === "promote") return i18nSpan("import.actionPromote", null, "span", "badge info");
    if (row.action === "update_catchup") return i18nSpan("import.actionUpdateCatchup", { days: row.catchup_days || 7 }, "span", "badge success");
    if (row.action === "exists") return i18nSpan("import.actionExists", null, "span", "badge");
    if (row.action === "no_catchup") return i18nSpan("import.actionNoCatchup", null, "span", "badge");
    return i18nSpan("import.actionUnmatched", null, "span", "badge warning");
  };

  $("#import-preview-btn").addEventListener("click", async () => {
    const body = collect();
    if (!body.source && !(body.content || "").trim()) {
      return toast(t(activeTab === "file" ? "import.needFile" : activeTab === "paste" ? "import.needPaste" : "import.needUrl"), "error");
    }
    $("#import-preview").innerHTML = `<div class="page-loading"><span class="spinner"></span><p data-i18n="import.parsing">${esc(t("import.parsing"))}</p></div>`;
    try {
      const result = await api("/api/sources/import", { method: "POST", body: { ...body, dry_run: true } });
      lastPayload = body;
      const counts = result.counts || {};
      const batchLabel = result.batch_name || t("import.defaultBatchName");
      const badges = body.import_mode === "catchup_only"
        ? i18nSpan("import.badgeBatch", { name: batchLabel }, "span", "badge info")
          + i18nSpan("import.badgeBindCatchup", { count: counts.update_catchup || 0 }, "span", "badge success")
          + i18nSpan("import.badgeAlreadyMatch", { count: counts.exists || 0 }, "span", "badge")
          + i18nSpan("import.badgeNoCatchup", { count: counts.no_catchup || 0 }, "span", "badge")
          + i18nSpan("import.badgeUnmatched", { count: counts.unbound || 0 }, "span", "badge warning")
        : i18nSpan("import.badgeBatch", { name: batchLabel }, "span", "badge info")
          + (counts.create_channel ? i18nSpan("import.badgeCreateChannel", { count: counts.create_channel }, "span", "badge success") : "")
          + i18nSpan("import.badgeCreate", { count: counts.create || 0 }, "span", "badge success")
          + (counts.promote ? i18nSpan("import.badgePromote", { count: counts.promote }, "span", "badge info") : "")
          + i18nSpan("import.badgeExists", { count: counts.exists || 0 }, "span", "badge")
          + i18nSpan("import.badgeUnmatched", { count: counts.unbound || 0 }, "span", "badge warning");
      $("#import-preview").innerHTML = `<div class="meta-row">${badges}</div>
        <div class="data-table-wrap" style="max-height:260px;overflow:auto"><table class="data-table"><thead><tr><th data-i18n="import.colLine">${esc(t("import.colLine"))}</th><th data-i18n="import.colTarget">${esc(t("import.colTarget"))}</th><th data-i18n="import.colMatch">${esc(t("import.colMatch"))}</th><th data-i18n="import.colResult">${esc(t("import.colResult"))}</th></tr></thead><tbody>${(result.rows || []).slice(0, 80).map(row => `<tr><td>${esc(shorten(row.name, 40))}</td><td>${esc(row.channel_name || row.channel_id || "—")}</td><td>${row.matched_by ? esc(row.matched_by) : i18nSpan("import.actionUnmatched")}</td><td>${actionBadge(row)}</td></tr>`).join("")}</tbody></table></div>`;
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
        toast(t("import.catchupDoneToast", { count: result.catchup_updated || 0, batch: result.batch_name || "" }));
      } else {
        const parts = [];
        if (result.channels_created) parts.push(t("import.partCreatedChannels", { count: result.channels_created }));
        if (result.created) parts.push(t("import.partCreatedLines", { count: result.created }));
        if (result.promoted) parts.push(t("import.partPromoted", { count: result.promoted }));
        if (result.catchup_updated) parts.push(t("import.partCatchup", { count: result.catchup_updated }));
        toast(parts.length ? t("import.doneToast", { summary: parts.join(", ") }) : t("import.noChangeToast"));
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
  openModal(t("sources.auth.title"), `<form id="catchup-refresh-form" class="form-grid">
    <label class="field wide"><span data-i18n="sources.auth.sampleUrl">${esc(t("sources.auth.sampleUrl"))}</span><input class="input" name="sample_url" placeholder="http://.../index.m3u8?accountinfo=...&token=..."></label>
    <label class="field"><span data-i18n="sources.auth.paramName">${esc(t("sources.auth.paramName"))}</span><input class="input" name="param_name" data-i18n-placeholder="sources.auth.paramNamePlaceholder" placeholder="${esc(t("sources.auth.paramNamePlaceholder"))}"></label>
    <label class="field"><span data-i18n="sources.auth.paramValue">${esc(t("sources.auth.paramValue"))}</span><input class="input" name="param_value" type="password" autocomplete="new-password" data-i18n-placeholder="sources.auth.paramValuePlaceholder" placeholder="${esc(t("sources.auth.paramValuePlaceholder"))}"></label>
    <p class="form-hint wide" data-i18n-html="sources.auth.hintHtml">${t("sources.auth.hintHtml")}</p>
    <div class="modal-actions wide"><button class="button secondary" data-close-modal type="button" data-i18n="common.cancel">${esc(t("common.cancel"))}</button><button class="button" type="submit" data-i18n="sources.auth.submitBtn">${esc(t("sources.auth.submitBtn"))}</button></div>
  </form>`, false, { titleKey: "sources.auth.title" });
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
      toast(t("sources.auth.updatedToast", { count: result.updated || 0, params: (result.param_names || []).join(", ") }));
      appState.channels = null;
      closeModal();
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
}

async function testSourceUrl(url, channelId, sourceId = null) {
  openModal(t("sources.test.title"), `<div class="page-loading"><span class="spinner"></span><p data-i18n="sources.test.probing">${esc(t("sources.test.probing"))}</p></div>`, true, {
    titleKey: "sources.test.titleNamed",
    titleParams: { name: channelId },
  });
  try {
    const body = sourceId ? { source_id: sourceId } : { url };
    const result = await api("/api/sources/test", { method: "POST", body });
    const seg = result.first_segment;
    $("#modal-body").innerHTML = `<div class="detail-stack">
      <dl class="definition-grid">
        <div><dt data-i18n="sources.test.result">${esc(t("sources.test.result"))}</dt><dd>${result.ok ? i18nSpan("sources.test.ok", null, "span", "badge success") : i18nSpan("sources.test.bad", null, "span", "badge danger")}</dd></div>
        <div><dt data-i18n="sources.test.httpStatus">${esc(t("sources.test.httpStatus"))}</dt><dd>${esc(result.status ?? "—")}</dd></div>
        <div><dt data-i18n="sources.test.elapsed">${esc(t("sources.test.elapsed"))}</dt><dd>${esc(result.elapsed_ms)} ms</dd></div>
        <div><dt data-i18n="sources.test.firstSegment">${esc(t("sources.test.firstSegment"))}</dt><dd>${seg ? `${esc(seg.status)} · ${esc(seg.size_bytes)} B · ${esc(seg.elapsed_ms)} ms` : (seg?.error ? esc(t("sources.test.segmentFailed", { error: seg.error })) : esc(t("common.none")))}</dd></div>
      </dl>
      ${result.error ? `<div class="notice warning">${esc(result.error)}</div>` : ""}
      <div class="button-row"><button class="button secondary" data-close-modal type="button" data-i18n="common.close">${esc(t("common.close"))}</button></div>
    </div>`;
    $("[data-close-modal]")?.addEventListener("click", closeModal);
  } catch (error) { $("#modal-body").innerHTML = `<div class="error-panel">${esc(error.message)}</div>`; }
}

function fieldTip(tipKey) {
  if (!tipKey) return "";
  if (I18N.hasKey(tipKey)) return `<small class="field-tip" data-i18n="${esc(tipKey)}">${esc(t(tipKey))}</small>`;
  return `<small class="field-tip">${esc(tipKey)}</small>`;
}
function managedLabelHtml(keyOrLabel) {
  const fullKey = keyOrLabel.startsWith("managed.") ? keyOrLabel : `managed.${keyOrLabel}`;
  if (I18N.hasKey(fullKey)) return `<span data-i18n="${esc(fullKey)}">${esc(t(fullKey))}</span>`;
  return `<span>${esc(keyOrLabel)}</span>`;
}
function managedInput(labelKey, name, value, type = "text", extra = "", tipKey = "") {
  return `<label class="field">${managedLabelHtml(labelKey)}<input class="input" name="${esc(name)}" type="${esc(type)}" value="${esc(value ?? "")}" ${extra}>${fieldTip(tipKey)}</label>`;
}
function managedSelect(labelKey, name, value, options, tipKey = "", optionsAreKeys = false) {
  const opts = options.map(([v, text]) => {
    const isKey = optionsAreKeys && I18N.hasKey(text);
    return `<option value="${esc(v)}" ${isKey ? `data-i18n="${esc(text)}"` : ""} ${String(value ?? "") === String(v) ? "selected" : ""}>${esc(isKey ? t(text) : text)}</option>`;
  }).join("");
  return `<label class="field">${managedLabelHtml(labelKey)}<select class="select" name="${esc(name)}">${opts}</select>${fieldTip(tipKey)}</label>`;
}
function managedSecret(labelKey, name, hasValue, tipKey = "") {
  const phKey = hasValue ? "system.secretSaved" : "system.secretUnset";
  return `<label class="field">${managedLabelHtml(labelKey)}<input class="input" name="${esc(name)}" type="password" autocomplete="new-password" data-i18n-placeholder="${phKey}" placeholder="${esc(t(phKey))}">${fieldTip(tipKey)}</label>`;
}
function managedPanel(section, fields) {
  const titleKey = `managed.${section}.title`;
  const hintKey = `managed.${section}.hint`;
  const titleText = t(titleKey);
  const saveParams = { title: titleText };
  return `<section class="panel"><div class="panel-header"><h2 data-i18n="${esc(titleKey)}">${esc(titleText)}</h2></div><div class="panel-body">
    <form class="form-grid managed-settings-form" data-section="${esc(section)}">${fields}
      <div class="button-row wide"><button class="button" type="submit" data-managed-save="${esc(section)}">${esc(t("managed.saveBtn", saveParams))}</button></div>
      <p class="form-hint wide" data-i18n="${esc(hintKey)}">${esc(t(hintKey))}</p>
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
    const section = form.dataset.section;
    const saveBtn = $("[data-managed-save]", form);
    if (saveBtn) {
      setI18nUpdater(saveBtn, () => {
        saveBtn.textContent = t("managed.saveBtn", { title: t(`managed.${section}.title`) });
      });
    }
    form.addEventListener("submit", async event => {
      event.preventDefault();
      const button = form.querySelector('button[type="submit"]');
      button.disabled = true;
      try {
        await api(`/api/settings/managed/${section}`, { method: "PATCH", body: managedPayload(form) });
        toast(t("managed.savedToast"));
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
      finally { button.disabled = false; }
    });
  });
}

function syncLangSwitcherUi() {
  const active = I18N.getLocale();
  $$(".lang-switch [data-set-locale]").forEach(btn => {
    const isCurrent = btn.dataset.setLocale === active;
    btn.classList.toggle("active", isCurrent);
    btn.setAttribute("aria-pressed", String(isCurrent));
  });
}

function syncRouteHeader(route) {
  const meta = getRouteMeta(route) || getRouteMeta("epg");
  if (!meta) return;
  const [title, eyebrow] = meta;
  $("#page-title").textContent = title;
  $("#page-eyebrow").textContent = eyebrow;
  document.title = t("shell.documentTitle");
}

function syncHealthPillUi() {
  const pill = $("#health-pill");
  if (!pill) return;
  const map = {
    connecting: ["health-pill", "shell.healthConnecting"],
    ok: ["health-pill ok", "shell.healthOk"],
    bad: ["health-pill bad", "shell.healthBad"],
  };
  const [cls, key] = map[appState.healthState] || map.connecting;
  pill.className = cls;
  const span = $("span", pill);
  if (span) setI18n(span, key);
}

function syncExtensionNavLabels() {
  for (const [route, page] of Object.entries(appState.extensionPages || {})) {
    const title = resolveExtensionText(page, "title");
    const eyebrow = resolveExtensionText(page, "eyebrow");
    routeMeta[route] = [title, eyebrow];
    $$(`[data-route="${route}"]`).forEach(link => {
      const label = link.querySelector(".nav-text");
      if (label) label.textContent = title;
    });
  }
}

function isWatchEnabled() {
  return Boolean(document.body?.classList.contains("watch-enabled"));
}

function getMobilePrimaryRoutes() {
  return isWatchEnabled()
    ? ["epg", "recordings", "summaries", "watch"]
    : ["epg", "recordings", "summaries", "subscriptions"];
}

function syncMobileNavSlots() {
  const watchOn = isWatchEnabled();
  $$(".mobile-nav [data-watch-nav]").forEach(el => { el.hidden = !watchOn; });
  $$(".mobile-nav [data-watch-fallback]").forEach(el => { el.hidden = watchOn; });
  $$("#mobile-nav-drawer [data-mobile-drawer-sub]").forEach(el => { el.hidden = !watchOn; });
}

function syncMobileNavActive(route = appState.currentRoute) {
  syncMobileNavSlots();
  const moreBtn = $("#mobile-nav-more");
  if (!moreBtn) return;
  const inPrimary = getMobilePrimaryRoutes().includes(route);
  moreBtn.classList.toggle("active", !inPrimary);
}

function openMobileNavDrawer() {
  const drawer = $("#mobile-nav-drawer");
  const moreBtn = $("#mobile-nav-more");
  if (!drawer) return;
  drawer.hidden = false;
  if (moreBtn) moreBtn.setAttribute("aria-expanded", "true");
  document.body.classList.add("mobile-drawer-open");
  (dialogStops(drawer)[0] || $(".mobile-drawer-panel", drawer)).focus();
}

function closeMobileNavDrawer(restoreFocus = false) {
  const drawer = $("#mobile-nav-drawer");
  const moreBtn = $("#mobile-nav-more");
  if (!drawer) return;
  const wasOpen = !drawer.hidden;
  drawer.hidden = true;
  if (moreBtn) moreBtn.setAttribute("aria-expanded", "false");
  document.body.classList.remove("mobile-drawer-open");
  if (restoreFocus && wasOpen) moreBtn?.focus();
}

function applyLocaleInPlace() {
  syncLangSwitcherUi();
  syncExtensionNavLabels();
  I18N.translateTree(document);
  syncRouteHeader(appState.currentRoute);
  syncHealthPillUi();
  syncMobileNavActive(appState.currentRoute);
  if (!$("#modal").hidden && appState.modalTitleUpdater) {
    $("#modal-title").textContent = appState.modalTitleUpdater();
  }
}

async function renderRoute() {
  closeMobileNavDrawer(false);
  closeModal(true);
  const token = ++appState.renderToken;
  const route = (location.hash.replace(/^#\//, "") || "epg").split("?")[0];
  const current = getRouteMeta(route) ? route : "epg";
  appState.currentRoute = current;
  syncRouteHeader(current);
  $$(`[data-route]`).forEach(link => link.classList.toggle("active", link.dataset.route === current));
  syncMobileNavActive(current);
  clearTimeout(appState.recordingRefreshTimer);
  const previousView = $("#view");
  previousView.replaceWith(previousView.cloneNode(false));
  loading();
  const renderers = {
    epg: renderEpg,
    channels: renderChannelsAdmin,
    sources: renderSources,
    subscriptions: renderSubscriptions,
    recordings: renderRecordings,
    summaries: renderSummaries,
    bookmarks: renderBookmarks,
    status: renderStatus,
    system: renderSystem,
    watch: () => renderWatch(),
    "watch-terms": () => renderWatchTerms(),
    "watch-storage": () => renderWatchStorage(),
  };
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
  try {
    await api("/health");
    appState.healthState = "ok";
  } catch {
    appState.healthState = "bad";
  }
  syncHealthPillUi();
}

$("#modal").addEventListener("click", event => {
  if (event.target.closest("#modal-back") || event.target.closest("[data-close-modal]")) {
    closeModal(false);
  } else if (event.target === $("#modal")) {
    closeModal(true);
  }
});
$("#mobile-nav-more")?.addEventListener("click", () => {
  const drawer = $("#mobile-nav-drawer");
  if (!drawer) return;
  if (drawer.hidden) openMobileNavDrawer();
  else closeMobileNavDrawer(false);
});
$("#mobile-nav-drawer")?.addEventListener("click", event => {
  const drawer = $("#mobile-nav-drawer");
  if (!drawer) return;
  if (event.target === drawer || event.target.closest("[data-close-mobile-drawer]")) {
    closeMobileNavDrawer(true);
    return;
  }
  if (event.target.closest("[data-mobile-drawer-item]")) {
    closeMobileNavDrawer(false);
  }
});
document.addEventListener("keydown", event => {
  if (event.key === "Tab" && !event.defaultPrevented) {
    const root = document.querySelector("#modal:not([hidden]), #mobile-nav-drawer:not([hidden])");
    if (root) containDialogTab(event, root);
    return;
  }
  if (event.key !== "Escape") return;
  if (document.getElementById("entity-action-menu")) { closeEntityActionMenu(); return; }
  if (!$("#modal").hidden) { closeModal(false); return; }
  const drawer = $("#mobile-nav-drawer");
  if (drawer && !drawer.hidden) closeMobileNavDrawer(true);
});
$("#refresh-button").addEventListener("click", () => { appState.channels = null; appState.bookmarks = null; renderRoute(); checkHealth(); });
document.addEventListener("click", event => {
  const btn = event.target.closest(".lang-switch [data-set-locale]");
  if (!btn) return;
  I18N.setLocale(btn.dataset.setLocale);
});
I18N.onChange(() => applyLocaleInPlace());
document.querySelectorAll(".nav-group-toggle").forEach(toggle => {
  toggle.addEventListener("click", () => {
    const group = toggle.closest(".nav-group");
    const collapsed = group.classList.toggle("collapsed");
    toggle.setAttribute("aria-expanded", String(!collapsed));
  });
});

async function loadExtensionNav() {
  appState.extensionPages = {};
  const desktop = document.querySelector(".nav-list");
  const drawerExt = document.getElementById("mobile-nav-drawer-extensions");
  const drawerExtSection = document.getElementById("mobile-nav-drawer-ext-section");
  const settings = document.getElementById("nav-group-settings");
  $$("[data-extension-nav]", desktop || document).forEach(el => el.remove());
  if (drawerExt) drawerExt.replaceChildren();
  if (drawerExtSection) drawerExtSection.hidden = true;
  let pages = [];
  try { pages = await api("/api/extensions/pages"); } catch { syncMobileNavActive(appState.currentRoute); return; }
  if (!Array.isArray(pages)) { syncMobileNavActive(appState.currentRoute); return; }
  let injectedCount = 0;
  for (const page of pages) {
    if (!page?.route || !page.title) continue;
    appState.extensionPages[page.route] = page;
    const title = resolveExtensionText(page, "title");
    const eyebrow = resolveExtensionText(page, "eyebrow");
    routeMeta[page.route] = [title, eyebrow];
    const link = document.createElement("a");
    link.href = `#/${page.route}`;
    link.dataset.route = page.route;
    link.dataset.extensionNav = "1";
    const icon = document.createElement("span");
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = page.icon || "✦";
    const label = document.createElement("b");
    label.className = "nav-text";
    label.textContent = title;
    link.append(icon, label);
    if (settings) settings.before(link);
    else desktop?.append(link);
    if (drawerExt) {
      const drawerLink = link.cloneNode(true);
      drawerLink.setAttribute("data-mobile-drawer-item", "");
      drawerExt.append(drawerLink);
    }
    injectedCount += 1;
  }
  if (drawerExtSection) drawerExtSection.hidden = injectedCount === 0;
  syncMobileNavActive(appState.currentRoute);
}

const extensionScripts = new Set();

function ensureExtensionScript(page) {
  if (!page.script || extensionScripts.has(page.id)) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = `/extensions/${encodeURIComponent(page.id)}/${page.script}?v=${page.version || 1}`;
    script.onload = () => { extensionScripts.add(page.id); resolve(); };
    script.onerror = () => reject(new Error(t("shell.extensionScriptFailed")));
    document.body.appendChild(script);
  });
}

async function renderExtension(page) {
  const response = await fetch(`/extensions/${encodeURIComponent(page.id)}/${page.html || "page.html"}?v=${page.version || 1}`);
  if (!response.ok) throw new Error(t("shell.extensionPageFailed", { status: response.status }));
  const parsed = new DOMParser().parseFromString(await response.text(), "text/html");
  const view = $("#view");
  view.replaceChildren(...[...parsed.body.childNodes].map(node => document.importNode(node, true)));
  I18N.translateTree(view);
  await ensureExtensionScript(page);
  const render = window[page.render];
  if (typeof render === "function") await render();
}

applyLocaleInPlace();
window.addEventListener("hashchange", renderRoute);
if (!location.hash) location.hash = "#/epg";
loadExtensionNav().finally(() => { renderRoute(); checkHealth(); });
setInterval(checkHealth, 60000);
