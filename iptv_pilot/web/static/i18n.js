/* Reusable browser & Node i18n runtime for IPTVPilot Web UI. */
(function (root, factory) {
  "use strict";
  const api = factory(root);
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
  root.IPTVI18n = api;
})(typeof globalThis !== "undefined" ? globalThis : window, function (root) {
  "use strict";

  const SUPPORTED_LOCALES = ["zh-CN", "en"];
  const DEFAULT_LOCALE = "zh-CN";
  const FALLBACK_LOCALE = "zh-CN";
  const STORAGE_KEY = "iptv_pilot_locale";
  const LOCALE_EVENT = "iptv:locale-change";
  const PLACEHOLDER_RE = /\{([a-zA-Z0-9_]+)\}/g;

  const catalogs = Object.create(null);
  const listeners = new Set();
  const missingKeys = new Set();
  let onMissingKeyCallback = null;

  function ensureCatalogBucket(locale) {
    if (!catalogs[locale]) catalogs[locale] = Object.create(null);
    return catalogs[locale];
  }

  // Hydrate preloaded locale bundles registered before i18n.js executed.
  if (root.__IPTV_I18N_CATALOGS__ && typeof root.__IPTV_I18N_CATALOGS__ === "object") {
    for (const [loc, messages] of Object.entries(root.__IPTV_I18N_CATALOGS__)) {
      if (messages && typeof messages === "object") {
        Object.assign(ensureCatalogBucket(loc), messages);
      }
    }
  }

  function normalizeLocale(raw) {
    if (!raw || typeof raw !== "string") return null;
    const lower = raw.trim().toLowerCase().replaceAll("_", "-");
    if (!lower) return null;
    if (lower === "zh" || lower.startsWith("zh-")) return "zh-CN";
    if (lower === "en" || lower.startsWith("en-")) return "en";
    return SUPPORTED_LOCALES.find(loc => loc.toLowerCase() === lower) || null;
  }

  function detectBrowserLocale(nav) {
    const navigatorObj = nav || root.navigator;
    if (!navigatorObj) return DEFAULT_LOCALE;
    const candidates = [];
    if (Array.isArray(navigatorObj.languages)) candidates.push(...navigatorObj.languages);
    if (typeof navigatorObj.language === "string") candidates.push(navigatorObj.language);
    if (typeof navigatorObj.userLanguage === "string") candidates.push(navigatorObj.userLanguage);
    const nonEmpty = candidates.filter(item => typeof item === "string" && item.trim().length > 0);
    for (const item of nonEmpty) {
      const normalized = normalizeLocale(item);
      if (normalized) return normalized;
    }
    return nonEmpty.length ? "en" : DEFAULT_LOCALE;
  }

  function readStoredLocale() {
    try {
      const storage = root.localStorage;
      if (!storage) return null;
      return normalizeLocale(storage.getItem(STORAGE_KEY));
    } catch {
      return null;
    }
  }

  function writeStoredLocale(locale) {
    try {
      const storage = root.localStorage;
      if (!storage) return false;
      storage.setItem(STORAGE_KEY, locale);
      return true;
    } catch {
      return false;
    }
  }

  let currentLocale = DEFAULT_LOCALE;
  let currentSource = "default";

  function applyDocumentLang(locale) {
    try {
      if (root.document?.documentElement) {
        root.document.documentElement.lang = locale;
      }
    } catch {
      // Ignore in non-DOM contexts.
    }
  }

  function initLocale(options = {}) {
    const stored = options.ignoreStorage ? null : readStoredLocale();
    if (stored) {
      currentLocale = stored;
      currentSource = "storage";
    } else {
      currentLocale = detectBrowserLocale(options.navigator);
      currentSource = "browser";
    }
    applyDocumentLang(currentLocale);
    return currentLocale;
  }

  function getLocale() {
    return currentLocale;
  }

  function getLocaleSource() {
    return currentSource;
  }

  function hasKey(key, locale = currentLocale) {
    const target = normalizeLocale(locale) || locale;
    return Boolean(catalogs[target] && Object.prototype.hasOwnProperty.call(catalogs[target], key));
  }

  function interpolate(template, params) {
    if (!params || typeof template !== "string") return template;
    return template.replace(PLACEHOLDER_RE, (match, name) => {
      if (Object.prototype.hasOwnProperty.call(params, name) && params[name] !== undefined && params[name] !== null) {
        return String(params[name]);
      }
      return match;
    });
  }

  function recordMissing(key, locale) {
    const token = `${locale}:${key}`;
    if (!missingKeys.has(token)) {
      missingKeys.add(token);
      if (typeof onMissingKeyCallback === "function") {
        try { onMissingKeyCallback(key, locale); } catch {}
      }
    }
  }

  function t(key, params = null, options = {}) {
    const locale = normalizeLocale(options.locale) || currentLocale;
    const order = [locale, FALLBACK_LOCALE, "en", "zh-CN"];
    let template;
    for (const candidate of order) {
      const bucket = catalogs[candidate];
      if (bucket && Object.prototype.hasOwnProperty.call(bucket, key) && typeof bucket[key] === "string") {
        template = bucket[key];
        if (candidate !== locale) recordMissing(key, locale);
        break;
      }
    }
    if (template === undefined) {
      recordMissing(key, locale);
      template = options.defaultValue !== undefined ? String(options.defaultValue) : String(key);
    }
    return interpolate(template, params);
  }

  function getMissingKeys() {
    return [...missingKeys];
  }

  function clearMissingKeys() {
    missingKeys.clear();
  }

  function setMissingKeyHandler(fn) {
    onMissingKeyCallback = typeof fn === "function" ? fn : null;
  }

  function formatDateTime(value, options = {}, locale = currentLocale) {
    if (!value) return "—";
    const date = value instanceof Date ? value : new Date(value);
    if (Number.isNaN(date.getTime())) return "—";
    const base = {
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    };
    const merged = { ...base, ...options };
    for (const k of Object.keys(merged)) {
      if (merged[k] === undefined) delete merged[k];
    }
    try {
      return new Intl.DateTimeFormat(locale, merged).format(date);
    } catch {
      return new Intl.DateTimeFormat(DEFAULT_LOCALE, merged).format(date);
    }
  }

  function formatDate(value, options = {}, locale = currentLocale) {
    return formatDateTime(value, { year: "numeric", month: "2-digit", day: "2-digit", hour: undefined, minute: undefined, ...options }, locale);
  }

  function formatTime(value, options = {}, locale = currentLocale) {
    return formatDateTime(value, { month: undefined, day: undefined, ...options }, locale);
  }

  function formatNumber(value, options = {}, locale = currentLocale) {
    const num = Number(value);
    if (!Number.isFinite(num)) return "—";
    try {
      return new Intl.NumberFormat(locale, options).format(num);
    } catch {
      return String(num);
    }
  }

  function parseParamsAttr(raw) {
    if (!raw) return null;
    try {
      const parsed = JSON.parse(raw);
      return parsed && typeof parsed === "object" ? parsed : null;
    } catch {
      return null;
    }
  }

  function escapeAttr(value) {
    return String(value)
      .replaceAll("&", "&amp;")
      .replaceAll('"', "&quot;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;");
  }

  function i18nAttrs(key, params = null) {
    let out = `data-i18n="${escapeAttr(key)}"`;
    if (params && typeof params === "object") {
      out += ` data-i18n-params="${escapeAttr(JSON.stringify(params))}"`;
    }
    return out;
  }

  function i18nSpan(key, params = null, tag = "span", extraClass = "") {
    const cls = extraClass ? ` class="${escapeAttr(extraClass)}"` : "";
    return `<${tag}${cls} ${i18nAttrs(key, params)}>${escapeAttr(t(key, params))}</${tag}>`;
  }

  function applyElementTranslation(el) {
    if (!el || el.nodeType !== 1) return;
    const params = parseParamsAttr(el.getAttribute("data-i18n-params"));
    const textKey = el.getAttribute("data-i18n");
    if (textKey) el.textContent = t(textKey, params);
    const htmlKey = el.getAttribute("data-i18n-html");
    if (htmlKey) el.innerHTML = t(htmlKey, params);
    const placeholderKey = el.getAttribute("data-i18n-placeholder");
    if (placeholderKey) {
      el.setAttribute("placeholder", t(placeholderKey, parseParamsAttr(el.getAttribute("data-i18n-placeholder-params")) || params));
    }
    const titleKey = el.getAttribute("data-i18n-title");
    if (titleKey) {
      el.setAttribute("title", t(titleKey, parseParamsAttr(el.getAttribute("data-i18n-title-params")) || params));
    }
    const ariaKey = el.getAttribute("data-i18n-aria-label");
    if (ariaKey) {
      el.setAttribute("aria-label", t(ariaKey, parseParamsAttr(el.getAttribute("data-i18n-aria-label-params")) || params));
    }
    const dtVal = el.getAttribute("data-i18n-dt");
    if (dtVal) {
      const tz = el.getAttribute("data-i18n-tz") || undefined;
      el.textContent = formatDateTime(dtVal, tz ? { timeZone: tz } : {});
    }
    const dateVal = el.getAttribute("data-i18n-date");
    if (dateVal) {
      const tz = el.getAttribute("data-i18n-tz") || undefined;
      el.textContent = formatDate(dateVal, tz ? { timeZone: tz } : {});
    }
    const timeVal = el.getAttribute("data-i18n-time");
    if (timeVal) {
      const tz = el.getAttribute("data-i18n-tz") || undefined;
      el.textContent = formatTime(timeVal, tz ? { timeZone: tz } : {});
    }
    const dynamicHandler = el.__iptvI18nUpdate;
    if (typeof dynamicHandler === "function") {
      try { dynamicHandler(currentLocale); } catch {}
    }
  }

  function translateTree(target) {
    const doc = root.document;
    const node = target || doc;
    if (!node) return;
    if (node.nodeType === 1) applyElementTranslation(node);
    if (typeof node.querySelectorAll !== "function") return;
    const selector = [
      "[data-i18n]",
      "[data-i18n-html]",
      "[data-i18n-placeholder]",
      "[data-i18n-title]",
      "[data-i18n-aria-label]",
      "[data-i18n-dt]",
      "[data-i18n-date]",
      "[data-i18n-time]",
      "[data-i18n-dynamic]",
    ].join(",");
    node.querySelectorAll(selector).forEach(applyElementTranslation);
  }

  function extractPlaceholders(str) {
    const set = new Set();
    if (typeof str !== "string") return set;
    str.replace(PLACEHOLDER_RE, (_match, name) => {
      set.add(name);
      return "";
    });
    return set;
  }

  function validateCatalogs(inputCatalogs) {
    const source = inputCatalogs || catalogs;
    const locales = Object.keys(source);
    const refLocale = source[FALLBACK_LOCALE] ? FALLBACK_LOCALE : locales[0];
    const refMap = source[refLocale] || {};
    const refKeys = Object.keys(refMap);
    const missingByLocale = {};
    const extraByLocale = {};
    const placeholderMismatches = [];
    const emptyValues = [];

    for (const loc of locales) {
      const map = source[loc] || {};
      const missing = [];
      const extra = [];
      for (const key of refKeys) {
        if (!Object.prototype.hasOwnProperty.call(map, key)) {
          missing.push(key);
        } else {
          const val = map[key];
          if (typeof val !== "string" || val.trim() === "") {
            emptyValues.push({ locale: loc, key });
          } else if (loc !== refLocale) {
            const refTokens = [...extractPlaceholders(refMap[key])].sort();
            const locTokens = [...extractPlaceholders(val)].sort();
            if (refTokens.join(",") !== locTokens.join(",")) {
              placeholderMismatches.push({
                locale: loc,
                key,
                expected: refTokens,
                actual: locTokens,
              });
            }
          }
        }
      }
      for (const key of Object.keys(map)) {
        if (!Object.prototype.hasOwnProperty.call(refMap, key)) {
          extra.push(key);
        } else if (loc === refLocale) {
          const val = map[key];
          if (typeof val !== "string" || val.trim() === "") {
            emptyValues.push({ locale: loc, key });
          }
        }
      }
      if (missing.length) missingByLocale[loc] = missing;
      if (extra.length) extraByLocale[loc] = extra;
    }

    const ok =
      Object.keys(missingByLocale).length === 0 &&
      Object.keys(extraByLocale).length === 0 &&
      placeholderMismatches.length === 0 &&
      emptyValues.length === 0;
    return {
      ok,
      referenceLocale: refLocale,
      locales,
      keyCount: refKeys.length,
      missingByLocale,
      extraByLocale,
      placeholderMismatches,
      emptyValues,
    };
  }

  function emitChange(detail) {
    for (const listener of [...listeners]) {
      try { listener(detail); } catch {}
    }
    try {
      if (typeof root.dispatchEvent === "function" && typeof root.CustomEvent === "function") {
        root.dispatchEvent(new root.CustomEvent(LOCALE_EVENT, { detail }));
      }
    } catch {
      // Ignore if CustomEvent is unavailable.
    }
  }

  function registerMessages(locale, messages, options = {}) {
    const normalized = normalizeLocale(locale) || locale;
    if (!normalized || !messages || typeof messages !== "object") return 0;
    const bucket = ensureCatalogBucket(normalized);
    const overwrite = options.overwrite !== false;
    let count = 0;
    for (const [key, value] of Object.entries(messages)) {
      if (typeof value !== "string") continue;
      if (overwrite || !Object.prototype.hasOwnProperty.call(bucket, key)) {
        bucket[key] = value;
        count += 1;
      }
    }
    if (normalized === currentLocale && options.retranslate !== false) {
      translateTree();
    }
    return count;
  }

  function setLocale(next, options = {}) {
    const normalized = normalizeLocale(next);
    if (!normalized || !SUPPORTED_LOCALES.includes(normalized)) {
      return currentLocale;
    }
    const previousLocale = currentLocale;
    const persist = options.persist !== false;
    currentLocale = normalized;
    currentSource = options.source || (persist ? "manual" : "runtime");
    if (persist) writeStoredLocale(normalized);
    applyDocumentLang(normalized);
    if (!options.silent && (previousLocale !== normalized || options.force)) {
      emitChange({ locale: normalized, previousLocale, source: currentSource });
    }
    return currentLocale;
  }

  function toggleLocale() {
    return setLocale(currentLocale === "zh-CN" ? "en" : "zh-CN");
  }

  function onChange(listener) {
    if (typeof listener !== "function") return () => {};
    listeners.add(listener);
    return () => listeners.delete(listener);
  }

  const CATEGORY_KEYS = {
    "央视频道": "category.national",
    "卫视频道": "category.satellite",
    "国际频道": "category.international",
    "地方与其他": "category.regionalOther",
  };

  function translateCategory(canonical) {
    const key = CATEGORY_KEYS[canonical];
    return key ? t(key) : (canonical || t("category.regionalOther"));
  }

  const API_ERROR_EXACT = {
    "对象 ID 无效": "apiError.invalidObjectId",
    "该频道当前无法观看直播": "apiError.channelLiveUnavailable",
    "频道不存在": "apiError.channelNotFound",
    "频道 ID 已存在，并会在下次直播源同步时被覆盖": "apiError.channelIdConflictSync",
    "default 模式必须填写有效的 HTTP(S) 回放模板 URL": "apiError.catchupDefaultUrlRequired",
    "append 模式必须填写 catchup-source 参数模板": "apiError.catchupAppendTemplateRequired",
    "直播源同步的频道不可删除，只能禁用": "apiError.syncedChannelDeleteForbidden",
    "该频道存在未结束的订阅，无法删除；请先停用或删除相关订阅": "apiError.channelHasActiveSubscriptions",
    "该频道已存在相同地址的直播源": "apiError.duplicateSourceUrl",
    "未找到该来源批次": "apiError.batchNotFound",
    "内置同步（IPTV-API）批次不可整批删除，请改用整批禁用": "apiError.builtinBatchDeleteForbidden",
    "没有提供可更新的直播源字段": "apiError.noSourceFields",
    "直播源不存在": "apiError.sourceNotFound",
    "直播源未绑定频道": "apiError.sourceUnbound",
    "直播代理尚未就绪": "apiError.liveProxyNotReady",
    "待测线路地址为空": "apiError.testUrlEmpty",
    "直播线路序号超出范围": "apiError.streamIndexOutOfRange",
    "上游直播源返回了无效的 HLS 播放列表": "apiError.invalidUpstreamHls",
    "该频道没有启用的直播源": "apiError.noEnabledSource",
    "规范化直播分片不存在": "apiError.normalizedSegmentNotFound",
    "节目摘要不存在": "apiError.summaryNotFound",
    "所选频道不是已启用的直播频道": "apiError.channelNotEnabled",
    "日期范围须包含时区，且结束时间晚于开始时间": "apiError.invalidDateRange",
    "订阅不存在": "apiError.subscriptionNotFound",
    "没有提供可更新的订阅字段": "apiError.noSubscriptionFields",
    "录制任务不存在": "apiError.recordingNotFound",
    "分析尚未完成，请稍后重试": "apiError.analysisNotComplete",
    "转写尚未完成": "apiError.transcriptNotReady",
    "转写尚未完成或不存在": "apiError.transcriptNotFound",
    "片段转写不存在": "apiError.partTranscriptNotFound",
    "夏令时跳过的当地时刻不执行，重复时刻仅执行第一次。": "apiError.dstScheduleNote",
    "EPG 时刻匹配可能匹配多档相邻节目；无节目单请使用独立时段。": "apiError.epgMatchNote",
  };

  const API_ERROR_PATTERNS = [
    [/^无法读取 M3U：(.+)$/, (m) => t("apiError.m3uReadFailed", { reason: m[1] })],
    [/^与已有启用订阅「(.+)」重复或时段高度重叠$/, (m) => t("apiError.subscriptionOverlap", { name: m[1] })],
  ];

  function translateApiError(detail) {
    if (!detail) return "";
    const text = String(detail);
    if (currentLocale === "zh-CN") return text;
    const exactKey = API_ERROR_EXACT[text];
    if (exactKey) return t(exactKey);
    for (const [pattern, formatter] of API_ERROR_PATTERNS) {
      const match = text.match(pattern);
      if (match) return formatter(match);
    }
    return text;
  }

  initLocale();

  return {
    SUPPORTED_LOCALES,
    DEFAULT_LOCALE,
    FALLBACK_LOCALE,
    STORAGE_KEY,
    LOCALE_EVENT,
    normalizeLocale,
    detectBrowserLocale,
    initLocale,
    getLocale,
    getLocaleSource,
    setLocale,
    toggleLocale,
    hasKey,
    t,
    getMissingKeys,
    clearMissingKeys,
    setMissingKeyHandler,
    formatDateTime,
    formatDate,
    formatTime,
    formatNumber,
    i18nAttrs,
    i18nSpan,
    translateTree,
    validateCatalogs,
    registerMessages,
    onChange,
    translateCategory,
    translateApiError,
    getCatalog(locale) {
      const normalized = normalizeLocale(locale) || locale;
      return catalogs[normalized] ? { ...catalogs[normalized] } : {};
    },
  };
});
