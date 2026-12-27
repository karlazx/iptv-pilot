const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

const staticRoot = "iptv_pilot/web/static";

function executeScript(w, source) {
  const script = w.document.createElement("script");
  script.textContent = source;
  w.document.head.append(script);
}

function loadI18nInDom({ url = "http://127.0.0.1:8080/#/epg", languages = ["en-US"], storedLocale = null, html = null } = {}) {
  const dom = new JSDOM(html ?? fs.readFileSync(`${staticRoot}/index.html`, "utf8"), {
    url,
    runScripts: "dangerously",
    pretendToBeVisual: true,
  });
  const w = dom.window;
  Object.defineProperty(w.navigator, "languages", { value: languages, configurable: true });
  Object.defineProperty(w.navigator, "language", { value: languages[0] || "", configurable: true });
  if (storedLocale) w.localStorage.setItem("iptv_pilot_locale", storedLocale);
  for (const rel of ["locales/zh-CN.js", "locales/en.js", "i18n.js"]) {
    executeScript(w, fs.readFileSync(`${staticRoot}/${rel}`, "utf8"));
  }
  return { dom, w };
}

// 1. Catalog parity & placeholder validation
{
  const zh = require(path.resolve(`${staticRoot}/locales/zh-CN.js`));
  const en = require(path.resolve(`${staticRoot}/locales/en.js`));
  const i18n = require(path.resolve(`${staticRoot}/i18n.js`));
  const report = i18n.validateCatalogs({ "zh-CN": zh, en });
  assert.equal(report.ok, true, `Catalog validation failed: ${JSON.stringify(report, null, 2)}`);
  assert.ok(report.keyCount >= 400, `Expected comprehensive catalogs, got ${report.keyCount} keys`);

  // 2. Scan all HTML & JS files for data-i18n* attribute keys and t("...") literals
  const htmlFiles = [
    `${staticRoot}/index.html`,
    ...fs.readdirSync(`${staticRoot}/pages`).filter(f => f.endsWith(".html")).map(f => `${staticRoot}/pages/${f}`),
  ];
  const jsFiles = [
    `${staticRoot}/app.js`,
    ...fs.readdirSync(`${staticRoot}/pages`).filter(f => f.endsWith(".js")).map(f => `${staticRoot}/pages/${f}`),
  ];
  const missingRefs = [];
  const attrRe = /data-i18n(?:-(?:html|placeholder|title|aria-label))?="([a-zA-Z0-9_.-]+)"/g;
  const callRe = /\b(?:t|setI18n|i18nAttrs|i18nSpan)\(\s*["']([a-zA-Z0-9_.-]+)["']/g;
  for (const file of [...htmlFiles, ...jsFiles]) {
    const content = fs.readFileSync(file, "utf8");
    for (const re of [attrRe, callRe]) {
      let match;
      while ((match = re.exec(content)) !== null) {
        const key = match[1];
        if (!key.includes(".") || key.endsWith(".")) continue;
        if (!Object.prototype.hasOwnProperty.call(zh, key) || !Object.prototype.hasOwnProperty.call(en, key)) {
          missingRefs.push({ file, key, inZh: key in zh, inEn: key in en });
        }
      }
    }
  }
  assert.deepEqual(missingRefs, [], `Missing referenced i18n keys: ${JSON.stringify(missingRefs, null, 2)}`);
}

// 3. First-visit auto-detection & localStorage persistence
{
  const enDom = loadI18nInDom({ languages: ["en-US", "en"] });
  assert.equal(enDom.w.IPTVI18n.getLocale(), "en");
  assert.equal(enDom.w.document.documentElement.lang, "en");
  enDom.w.close();

  const zhDom = loadI18nInDom({ languages: ["zh-Hans-CN", "en"] });
  assert.equal(zhDom.w.IPTVI18n.getLocale(), "zh-CN");
  zhDom.w.close();

  const frDom = loadI18nInDom({ languages: ["fr-FR"] });
  assert.equal(frDom.w.IPTVI18n.getLocale(), "en");
  frDom.w.close();

  const overrideDom = loadI18nInDom({ languages: ["en-US"], storedLocale: "zh-CN" });
  assert.equal(overrideDom.w.IPTVI18n.getLocale(), "zh-CN");
  assert.equal(overrideDom.w.IPTVI18n.getLocaleSource(), "storage");
  overrideDom.w.IPTVI18n.setLocale("en");
  assert.equal(overrideDom.w.localStorage.getItem("iptv_pilot_locale"), "en");
  overrideDom.w.close();
}

// 4. Fallback, missing-key tracking, extension registerMessages, events
{
  const { w } = loadI18nInDom({ languages: ["en-US"] });
  w.IPTVI18n.clearMissingKeys();
  assert.equal(w.IPTVI18n.t("nonexistent.sample.key"), "nonexistent.sample.key");
  assert.ok(w.IPTVI18n.getMissingKeys().includes("en:nonexistent.sample.key"));

  const events = [];
  const off = w.IPTVI18n.onChange(detail => events.push({ via: "onChange", ...detail }));
  w.addEventListener(w.IPTVI18n.LOCALE_EVENT, ev => events.push({ via: "event", ...ev.detail }));

  w.IPTVI18n.registerMessages("en", { "ext.demo.greeting": "Hello {name}" });
  w.IPTVI18n.registerMessages("zh-CN", { "ext.demo.greeting": "你好 {name}" });
  assert.equal(w.IPTVI18n.t("ext.demo.greeting", { name: "Pilot" }), "Hello Pilot");
  w.IPTVI18n.setLocale("zh-CN");
  assert.equal(w.IPTVI18n.t("ext.demo.greeting", { name: "Pilot" }), "你好 Pilot");
  assert.equal(events.length, 2);
  assert.equal(events[0].locale, "zh-CN");
  assert.equal(events[0].previousLocale, "en");
  off();
  w.IPTVI18n.setLocale("en");
  assert.equal(events.filter(e => e.via === "onChange").length, 1);
  assert.equal(events.filter(e => e.via === "event").length, 2);
  w.close();
}

// 5. Non-destructive live switch preserves route, filters, form drafts, timezone, video element & verbatim content
(async () => {
  const { w } = loadI18nInDom({ url: "http://127.0.0.1:8080/#/subscriptions", languages: ["zh-CN"] });
  const channels = [{ channel_id: "DEMO-TECH", name: "Demo Tech Live", category: "地方与其他", catchup: { enabled: true, days: 7 } }];
  w.fetch = async url => {
    if (url.startsWith("/static/pages/")) {
      const f = url.split("?")[0].split("/").pop();
      return new Response(fs.readFileSync(`${staticRoot}/pages/${f}`, "utf8"), { headers: { "Content-Type": "text/html" } });
    }
    if (url === "/health") return Response.json({ status: "ok", time: new Date().toISOString() });
    if (url === "/api/extensions/pages") return Response.json([]);
    if (url === "/api/channels") return Response.json(channels);
    if (url.startsWith("/api/library/subscriptions")) return Response.json({ items: [], has_more: false, next_cursor: null, bookmarks: [] });
    return Response.json({});
  };
  for (const name of ["watch", "status", "epg", "subscriptions", "recordings", "summaries", "bookmarks", "channels", "sources", "system"]) {
    executeScript(w, fs.readFileSync(`${staticRoot}/pages/${name}.js`, "utf8"));
  }
  executeScript(w, fs.readFileSync(`${staticRoot}/app.js`, "utf8"));
  await new Promise(r => setTimeout(r, 80));

  const filterInput = w.document.querySelector('#library-filter [name="q"]');
  filterInput.value = "Draft Filter Query";
  await w.openSubscriptionForm();
  const form = w.document.querySelector("#subscription-form");
  form.elements.name.value = "Unsaved Morning Tech";
  form.elements.match_type.value = "channel_schedule";
  form.elements.match_type.dispatchEvent(new w.Event("change"));
  form.elements.rule_timezone.value = "America/New_York";

  // Inject synthetic active video + verbatim original text into modal body
  const holder = w.document.createElement("div");
  holder.innerHTML = `<video id="keep-video"></video><p id="verbatim-quote">原文引文：保留一字不改</p>`;
  w.document.querySelector("#modal-body").append(holder);
  const videoBefore = w.document.querySelector("#keep-video");
  Object.defineProperty(videoBefore, "currentTime", { value: 42.5, writable: true, configurable: true });

  // Switch live from zh-CN -> en
  w.IPTVI18n.setLocale("en");
  assert.equal(w.location.hash, "#/subscriptions");
  assert.equal(w.document.querySelector("#page-title").textContent, "Subscriptions");
  assert.equal(w.document.querySelector('#library-filter [name="q"]').value, "Draft Filter Query");
  assert.equal(w.document.querySelector("#modal").hidden, false);
  assert.equal(w.document.querySelector("#modal-title").textContent, "New subscription");
  assert.equal(w.document.querySelector('#subscription-form [name="name"]').value, "Unsaved Morning Tech");
  assert.equal(w.document.querySelector('#subscription-form [name="rule_timezone"]').value, "America/New_York");
  assert.equal(w.document.querySelector("#keep-video"), videoBefore);
  assert.equal(videoBefore.currentTime, 42.5);
  assert.equal(w.document.querySelector("#verbatim-quote").textContent, "原文引文：保留一字不改");
  assert.equal(w.IPTVI18n.getMissingKeys().length, 0, `Unexpected missing keys: ${w.IPTVI18n.getMissingKeys().join(", ")}`);

  // Verify API error translation helper
  assert.equal(w.IPTVI18n.translateApiError("频道不存在"), "Channel not found");
  assert.match(w.IPTVI18n.translateApiError("与已有启用订阅「Morning」重复或时段高度重叠"), /Morning/);
  w.IPTVI18n.setLocale("zh-CN");
  assert.equal(w.document.querySelector("#page-title").textContent, "我的订阅");
  assert.equal(w.document.querySelector("#modal-title").textContent, "新建订阅");
  assert.equal(w.document.querySelector('#subscription-form [name="rule_timezone"]').value, "America/New_York");
  assert.equal(w.IPTVI18n.translateApiError("频道不存在"), "频道不存在");

  console.log("i18n checks passed: catalog parity, key coverage scan, auto-detect, persistence, fallback, extensions API, and non-destructive live switching.");
  w.close();
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
