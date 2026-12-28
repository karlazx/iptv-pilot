const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { JSDOM } = require("jsdom");

const staticRoot = "iptv_pilot/web/static";
const viewportMod = require(path.resolve(`${staticRoot}/viewport.js`));

function executeScript(w, source) {
  const script = w.document.createElement("script");
  script.textContent = source;
  w.document.head.append(script);
}

function makeMediaMatcher(queries) {
  return query => ({
    matches: Boolean(queries[query]),
    media: query,
    addEventListener() {},
    removeEventListener() {},
    addListener() {},
    removeListener() {},
  });
}

function createAppDom({
  url = "http://127.0.0.1:8080/#/epg",
  locale = "zh-CN",
  watchEnabled = false,
  extensions = [],
  fetchHandler = null,
} = {}) {
  let html = fs.readFileSync(`${staticRoot}/index.html`, "utf8");
  if (watchEnabled) {
    html = html.replace("<body>", '<body class="watch-enabled">', 1);
  }
  const dom = new JSDOM(html, {
    url,
    runScripts: "dangerously",
    pretendToBeVisual: true,
  });
  const w = dom.window;
  w.localStorage.setItem("iptv_pilot_locale", locale);
  w.confirm = () => true;
  w.fetch = async (reqUrl, options = {}) => {
    const raw = String(reqUrl);
    if (raw.startsWith("/static/pages/")) {
      const f = raw.split("?")[0].split("/").pop();
      return new Response(fs.readFileSync(`${staticRoot}/pages/${f}`, "utf8"), {
        headers: { "Content-Type": "text/html" },
      });
    }
    if (raw === "/api/extensions/pages") return Response.json(extensions);
    if (raw === "/health") return Response.json({ status: "ok", time: new Date().toISOString() });
    if (fetchHandler) {
      const handled = await fetchHandler(raw, options);
      if (handled !== undefined) return handled;
    }
    if (raw === "/api/channels") return Response.json([]);
    if (raw.startsWith("/api/epg?")) return Response.json([]);
    if (raw.startsWith("/api/library/")) return Response.json({ items: [], has_more: false, next_cursor: null, bookmarks: [] });
    return Response.json({});
  };

  for (const rel of ["locales/zh-CN.js", "locales/en.js", "i18n.js"]) {
    executeScript(w, fs.readFileSync(`${staticRoot}/${rel}`, "utf8"));
  }
  for (const name of ["watch", "status", "epg", "subscriptions", "recordings", "summaries", "bookmarks", "channels", "sources", "system"]) {
    executeScript(w, fs.readFileSync(`${staticRoot}/pages/${name}.js`, "utf8"));
  }
  executeScript(
    w,
    fs.readFileSync(`${staticRoot}/app.js`, "utf8")
      .split('window.addEventListener("hashchange", renderRoute);')[0],
  );
  return { dom, w };
}

function visibleMobileSlots(w) {
  const nav = w.document.querySelector(".mobile-nav");
  return [...nav.children].filter(el => !el.hidden);
}

function testViewportMatrix() {
  const {
    DEFAULT_VIEWPORT_CONTENT,
    DESKTOP_MODE_VIEWPORT_CONTENT,
    shouldUseDesktopModeViewport,
    resolveViewportContent,
    applyDesktopModeViewport,
  } = viewportMod;

  const cases = [
    // 1. Normal phones (mobile UA) -> keep default
    {
      name: "iPhone Safari mobile UA",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1", maxTouchPoints: 5 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 390, height: 844 },
      },
    },
    {
      name: "Android Chrome mobile UA",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/130.0.0.0 Mobile Safari/537.36", maxTouchPoints: 5, userAgentData: { mobile: true } },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 412, height: 915 },
      },
    },
    {
      name: "HarmonyOS phone UA",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (Phone; OpenHarmony 5.0) AppleWebKit/537.36 ArkWeb/4.1.6.1", maxTouchPoints: 5 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 360, height: 780 },
      },
    },
    {
      name: "HarmonyOS literal UA token",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (Linux; HarmonyOS 4.2) AppleWebKit/537.36 Chrome/114.0.0.0 Safari/537.36", maxTouchPoints: 5 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 390, height: 844 },
      },
    },
    {
      name: "Empty UA string stays default",
      expected: false,
      env: {
        navigator: { userAgent: "", maxTouchPoints: 5 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 390, height: 844 },
      },
    },
    {
      name: "Desktop-like UA but userAgentData.mobile is true",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36", maxTouchPoints: 5, userAgentData: { mobile: true } },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 390, height: 844 },
      },
    },

    // 2. Phones with "Request Desktop Site" -> width=1280, viewport-fit=cover
    {
      name: "iPhone Safari Request Desktop Site",
      expected: true,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15", maxTouchPoints: 5 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 390, height: 844 },
      },
    },
    {
      name: "Android Chrome Desktop Site portrait",
      expected: true,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36", maxTouchPoints: 5, userAgentData: { mobile: false } },
        matchMedia: makeMediaMatcher({ "(pointer: coarse)": true }),
        screen: { width: 360, height: 780 },
      },
    },
    {
      name: "Android Chrome Desktop Site landscape",
      expected: true,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36", maxTouchPoints: 5, userAgentData: { mobile: false } },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 780, height: 360 },
      },
    },

    // 3. iPad / large tablet -> keep default
    {
      name: "iPad Air desktop UA",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15", maxTouchPoints: 5 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 820, height: 1180 },
      },
    },
    {
      name: "iPad mini desktop UA",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15", maxTouchPoints: 5 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 744, height: 1133 },
      },
    },
    {
      name: "Android tablet desktop UA",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36", maxTouchPoints: 10, userAgentData: { mobile: false } },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true }),
        screen: { width: 800, height: 1280 },
      },
    },

    // 4. Desktop PC narrow window / touch laptop -> keep default
    {
      name: "Windows desktop fine pointer narrow screen",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36", maxTouchPoints: 0 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": false, "(pointer: coarse)": false }),
        screen: { width: 480, height: 800 },
      },
    },
    {
      name: "Touch laptop fine primary pointer",
      expected: false,
      env: {
        navigator: { userAgent: "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36", maxTouchPoints: 10 },
        matchMedia: makeMediaMatcher({ "(pointer: coarse) and (hover: none)": false, "(pointer: coarse)": false }),
        screen: { width: 1920, height: 1080 },
      },
    },
  ];

  for (const tc of cases) {
    assert.equal(shouldUseDesktopModeViewport(tc.env), tc.expected, `Failed detection for: ${tc.name}`);
    assert.equal(
      resolveViewportContent(tc.env),
      tc.expected ? DESKTOP_MODE_VIEWPORT_CONTENT : DEFAULT_VIEWPORT_CONTENT,
      `Failed resolved content for: ${tc.name}`,
    );
  }
  assert.doesNotMatch(DESKTOP_MODE_VIEWPORT_CONTENT, /initial-scale/i);

  // JSDOM mutation test via synchronous viewport.js execution
  const html = fs.readFileSync(`${staticRoot}/index.html`, "utf8");
  const scriptSrc = fs.readFileSync(`${staticRoot}/viewport.js`, "utf8");
  assert.doesNotMatch(html, /桌面版|移动版|Desktop view|Mobile view/i);

  const phoneDesktopDom = new JSDOM(html, { url: "http://127.0.0.1:8080/#/epg", runScripts: "outside-only" });
  Object.defineProperty(phoneDesktopDom.window.navigator, "userAgent", {
    value: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/18.0 Safari/605.1.15",
    configurable: true,
  });
  Object.defineProperty(phoneDesktopDom.window.navigator, "maxTouchPoints", { value: 5, configurable: true });
  phoneDesktopDom.window.matchMedia = makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true });
  Object.defineProperty(phoneDesktopDom.window, "screen", { value: { width: 390, height: 844 }, configurable: true });
  const resultDesktop = applyDesktopModeViewport(phoneDesktopDom.window);
  assert.equal(resultDesktop, DESKTOP_MODE_VIEWPORT_CONTENT);
  assert.equal(phoneDesktopDom.window.document.querySelector('meta[name="viewport"]').getAttribute("content"), DESKTOP_MODE_VIEWPORT_CONTENT);
  phoneDesktopDom.window.close();

  const normalPhoneDom = new JSDOM(html, { url: "http://127.0.0.1:8080/#/epg", runScripts: "outside-only" });
  Object.defineProperty(normalPhoneDom.window.navigator, "userAgent", {
    value: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1",
    configurable: true,
  });
  normalPhoneDom.window.matchMedia = makeMediaMatcher({ "(pointer: coarse) and (hover: none)": true, "(pointer: coarse)": true });
  Object.defineProperty(normalPhoneDom.window, "screen", { value: { width: 390, height: 844 }, configurable: true });
  normalPhoneDom.window.eval(scriptSrc);
  assert.equal(normalPhoneDom.window.document.querySelector('meta[name="viewport"]').getAttribute("content"), DEFAULT_VIEWPORT_CONTENT);
  normalPhoneDom.window.close();
}

async function testMobileNavWithWatchOnAndThreeExtensions() {
  const extensions = [
    { id: "ext-alpha", route: "alpha", title: "Alpha", titles: { "zh-CN": "阿尔法", en: "Alpha" }, eyebrows: { "zh-CN": "扩展A", en: "Ext A" }, icon: "◇" },
    { id: "ext-beta", route: "beta", title: "Beta", titles: { "zh-CN": "贝塔", en: "Beta" }, eyebrows: { "zh-CN": "扩展B", en: "Ext B" }, icon: "△" },
    { id: "ext-gamma", route: "gamma", title: "Gamma", titles: { "zh-CN": "伽马", en: "Gamma" }, eyebrows: { "zh-CN": "扩展C", en: "Ext C" }, icon: "☆" },
  ];
  const { w } = createAppDom({ watchEnabled: true, extensions, locale: "zh-CN" });
  try {
    await w.loadExtensionNav();
    await w.renderRoute();

    const slots = visibleMobileSlots(w);
    assert.equal(slots.length, 5);
    assert.deepEqual(slots.map(el => el.dataset.route || el.id), ["epg", "recordings", "summaries", "watch", "mobile-nav-more"]);
    assert.equal(w.document.querySelectorAll(".mobile-nav [data-extension-nav]").length, 0);

    const extLinks = w.document.querySelectorAll("#mobile-nav-drawer-extensions a[data-extension-nav]");
    assert.equal(extLinks.length, 3);
    assert.equal(w.document.querySelector("#mobile-nav-drawer-ext-section").hidden, false);
    assert.equal(w.document.querySelector("#mobile-nav-drawer [data-mobile-drawer-sub]").hidden, false);

    const moreBtn = w.document.querySelector("#mobile-nav-more");
    const drawer = w.document.querySelector("#mobile-nav-drawer");
    assert.equal(moreBtn.classList.contains("active"), false);
    assert.equal(drawer.hidden, true);

    // Open via More button & close via Escape
    moreBtn.click();
    assert.equal(drawer.hidden, false);
    assert.equal(moreBtn.getAttribute("aria-expanded"), "true");
    assert.equal(w.document.body.classList.contains("mobile-drawer-open"), true);
    w.document.dispatchEvent(new w.KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    assert.equal(drawer.hidden, true);
    assert.equal(moreBtn.getAttribute("aria-expanded"), "false");

    // Open & close via backdrop click
    moreBtn.click();
    assert.equal(drawer.hidden, false);
    drawer.dispatchEvent(new w.MouseEvent("click", { bubbles: true }));
    assert.equal(drawer.hidden, true);

    // Click drawer extension item closes drawer & highlights both drawer item and More button
    moreBtn.click();
    const betaLink = w.document.querySelector('#mobile-nav-drawer-extensions a[data-route="beta"]');
    betaLink.click();
    assert.equal(drawer.hidden, true);
    w.location.hash = "#/beta";
    await w.renderRoute();
    assert.equal(moreBtn.classList.contains("active"), true);
    assert.equal(betaLink.classList.contains("active"), true);

    // Hot switch zh-CN <-> en updates primary bar, drawer chrome, core labels & extensions
    assert.equal(moreBtn.querySelector(".nav-text").textContent, "更多");
    assert.equal(w.document.querySelector("#mobile-nav-drawer-title").textContent, "更多页面");
    assert.equal(betaLink.querySelector(".nav-text").textContent, "贝塔");

    w.IPTVI18n.setLocale("en");
    assert.equal(moreBtn.querySelector(".nav-text").textContent, "More");
    assert.equal(w.document.querySelector("#mobile-nav-drawer-title").textContent, "More pages");
    assert.equal(w.document.querySelector("#mobile-nav-drawer-core .mobile-drawer-section-title").textContent, "Navigation");
    assert.equal(w.document.querySelector("#mobile-nav-drawer-ext-section .mobile-drawer-section-title").textContent, "Extensions");
    assert.equal(betaLink.querySelector(".nav-text").textContent, "Beta");
    assert.equal(w.document.querySelector('#mobile-nav-drawer [data-route="sources"] .nav-text').textContent, "Sources");
    assert.equal(w.document.querySelector(".mobile-nav [data-route='epg'] .nav-text").textContent, "Guide");

    w.IPTVI18n.setLocale("zh-CN");
    assert.equal(betaLink.querySelector(".nav-text").textContent, "贝塔");
    assert.equal(moreBtn.querySelector(".nav-text").textContent, "更多");
  } finally {
    w.close();
  }
}

async function testMobileNavWithWatchOffAndFourExtensions() {
  const extensions = [
    { id: "ext-1", route: "ext1", title: "Ext One", titles: { "zh-CN": "扩展一", en: "Ext One" } },
    { id: "ext-2", route: "ext2", title: "Ext Two", titles: { "zh-CN": "扩展二", en: "Ext Two" } },
    { id: "ext-3", route: "ext3", title: "Ext Three", titles: { "zh-CN": "扩展三", en: "Ext Three" } },
    { id: "ext-4", route: "ext4", title: "Ext Four", titles: { "zh-CN": "扩展四", en: "Ext Four" } },
  ];
  const { w } = createAppDom({ watchEnabled: false, extensions, locale: "en" });
  try {
    await w.loadExtensionNav();
    await w.renderRoute();

    const slots = visibleMobileSlots(w);
    assert.equal(slots.length, 5);
    assert.deepEqual(slots.map(el => el.dataset.route || el.id), ["epg", "recordings", "summaries", "subscriptions", "mobile-nav-more"]);
    assert.equal(w.document.querySelector(".mobile-nav [data-watch-nav]").hidden, true);
    assert.equal(w.document.querySelector("#mobile-nav-drawer [data-mobile-drawer-sub]").hidden, true);
    assert.equal(w.document.querySelectorAll(".mobile-nav [data-extension-nav]").length, 0);
    assert.equal(w.document.querySelectorAll("#mobile-nav-drawer-extensions a[data-extension-nav]").length, 4);

    // Subscriptions is a primary slot when watch is off -> More button stays inactive
    w.location.hash = "#/subscriptions";
    await w.renderRoute();
    assert.equal(w.document.querySelector("#mobile-nav-more").classList.contains("active"), false);
    assert.equal(w.document.querySelector('.mobile-nav [data-route="subscriptions"]').classList.contains("active"), true);

    // Status sits inside drawer -> More button becomes active
    w.location.hash = "#/status";
    await w.renderRoute();
    assert.equal(w.document.querySelector("#mobile-nav-more").classList.contains("active"), true);
  } finally {
    w.close();
  }
}

async function testZeroExtensionsHidesDrawerSection() {
  const { w } = createAppDom({ watchEnabled: false, extensions: [], locale: "en" });
  try {
    await w.loadExtensionNav();
    await w.renderRoute();
    assert.equal(w.document.querySelector("#mobile-nav-drawer-ext-section").hidden, true);
    assert.equal(w.document.querySelectorAll("#mobile-nav-drawer-extensions a").length, 0);
  } finally {
    w.close();
  }
}

async function testSourcesBatchI18n() {
  const batches = [
    { key: "iptv-api", label: "IPTV-API 同步", origin: "seed", source_count: 2, enabled_count: 2, channel_count: 2, preferred_count: 1, deletable: false },
    { key: "官方组播", label: "官方组播", origin: "custom", source_count: 3, enabled_count: 3, channel_count: 2, preferred_count: 1, deletable: true },
    { key: "bridge", label: "官方组播桥接", origin: "migration", source_count: 1, enabled_count: 1, channel_count: 1, preferred_count: 0, deletable: true },
    { key: "第三方", label: "第三方", origin: "custom", source_count: 1, enabled_count: 1, channel_count: 1, preferred_count: 0, deletable: true },
    { key: "import", label: "M3U 导入", origin: "import", source_count: 2, enabled_count: 2, channel_count: 2, preferred_count: 0, deletable: true },
    { key: "手动添加", label: "手动添加", origin: "custom", source_count: 1, enabled_count: 1, channel_count: 1, preferred_count: 0, deletable: true },
    { key: "legacy-m3u", label: "历史 M3U 源", origin: "migration", source_count: 1, enabled_count: 1, channel_count: 1, preferred_count: 0, deletable: true },
    { key: "custom", label: "用户自定义", origin: "custom", source_count: 1, enabled_count: 1, channel_count: 1, preferred_count: 0, deletable: true },
    { key: "My Home Playlist", label: "My Home Playlist", origin: "import", source_count: 4, enabled_count: 4, channel_count: 2, preferred_count: 0, deletable: true },
    { key: "客厅自建源", label: "客厅自建源", origin: "custom", source_count: 2, enabled_count: 2, channel_count: 1, preferred_count: 0, deletable: true },
  ];
  const lines = batches.map((b, idx) => ({
    source_id: `s-${idx}`,
    channel_id: "DEMO-1",
    channel_name: "Demo One",
    url: `http://stream-${idx}.example.invalid/live.m3u8`,
    label: `Line ${idx}`,
    kind: "m3u",
    origin: b.origin,
    group: { key: b.key, label: b.label, origin: b.origin },
    enabled: true,
    preferred: idx === 0,
    current: idx === 0,
  }));

  const { w } = createAppDom({
    url: "http://127.0.0.1:8080/#/sources",
    locale: "en",
    fetchHandler: async raw => {
      if (raw === "/api/channels") return Response.json([{ channel_id: "DEMO-1", name: "Demo One" }]);
      if (raw === "/api/sources/batches") {
        return Response.json({
          batches,
          total_sources: lines.length,
          total_channels: 1,
          last_sync_at: "2026-12-27T10:00:00Z",
          catchup_summary: {
            channels_enabled: 2,
            channels_auth_expired: 0,
            batches: [
              { batch_name: "手动/未命名回放源", channel_count: 1, days: 7, mode: "default", expired_count: 0, auth_updated_at: "2026-12-27T10:00:00Z" },
              { batch_name: "Family Catchup", channel_count: 1, days: 7, mode: "append", expired_count: 0, auth_updated_at: "2026-12-27T10:00:00Z" },
            ],
          },
        });
      }
      if (raw.startsWith("/api/library/sources")) {
        return Response.json({ items: lines, has_more: false, next_cursor: null, bookmarks: [] });
      }
      return undefined;
    },
  });
  try {
    w.IPTVI18n.clearMissingKeys();
    await w.loadExtensionNav();
    w.listState("sources").group = "官方组播";
    await w.renderRoute();

    const optByVal = Object.fromEntries(
      [...w.document.querySelectorAll("#source-group-select option")].map(o => [o.value, o.textContent]),
    );
    assert.equal(optByVal["iptv-api"], "IPTV-API sync (2)");
    assert.equal(optByVal["官方组播"], "Official multicast (3)");
    assert.equal(optByVal["bridge"], "Official multicast bridge (1)");
    assert.equal(optByVal["第三方"], "Third-party (1)");
    assert.equal(optByVal["import"], "M3U import (2)");
    assert.equal(optByVal["手动添加"], "Manual (1)");
    assert.equal(optByVal["legacy-m3u"], "Legacy M3U (1)");
    assert.equal(optByVal["custom"], "Custom (1)");
    assert.equal(optByVal["My Home Playlist"], "My Home Playlist (4)");
    assert.equal(optByVal["客厅自建源"], "客厅自建源 (2)");

    const batchLabelsEn = [...w.document.querySelectorAll("#source-batches-body [data-col='label']")].map(el => el.textContent);
    assert.ok(batchLabelsEn.includes("Official multicast"));
    assert.ok(batchLabelsEn.includes("Third-party"));
    assert.ok(batchLabelsEn.includes("Manual"));
    assert.ok(batchLabelsEn.includes("My Home Playlist"));
    assert.ok(batchLabelsEn.includes("客厅自建源"));
    assert.ok(!batchLabelsEn.includes("官方组播"));
    assert.ok(!batchLabelsEn.includes("第三方"));
    assert.ok(!batchLabelsEn.includes("手动添加"));
    assert.ok(!batchLabelsEn.includes("M3U 导入"));
    assert.ok(!batchLabelsEn.includes("历史 M3U 源"));
    assert.ok(!batchLabelsEn.includes("用户自定义"));

    assert.equal(w.document.querySelector("#source-lines-title").textContent, "Stream lines · Official multicast");
    const lineBatchButtonsEn = [...w.document.querySelectorAll("#source-lines-body [data-batch-filter]")].map(el => el.textContent);
    assert.ok(lineBatchButtonsEn.includes("Official multicast bridge"));
    assert.ok(lineBatchButtonsEn.includes("My Home Playlist"));
    assert.ok(lineBatchButtonsEn.includes("客厅自建源"));
    assert.ok(!lineBatchButtonsEn.includes("官方组播桥接"));
    assert.ok(!lineBatchButtonsEn.includes("IPTV-API 同步"));

    const cuLabelsEn = [...w.document.querySelectorAll("#catchup-batches-body tbody tr td:first-child strong")].map(el => el.textContent);
    assert.deepEqual(cuLabelsEn, ["Manual / unnamed catchup", "Family Catchup"]);
    assert.equal(w.document.querySelector("#catchup-batches-body [data-cu-clear]").dataset.cuClear, "手动/未命名回放源");

    // Hot switch to zh-CN
    w.IPTVI18n.setLocale("zh-CN");
    assert.equal(w.document.querySelector("#source-lines-title").textContent, "线路明细 · 官方组播");
    assert.equal(w.document.querySelector('#source-group-select option[value="官方组播"]').textContent, "官方组播 (3)");
    assert.equal(w.document.querySelector('#source-group-select option[value="iptv-api"]').textContent, "IPTV-API 同步 (2)");
    assert.equal(w.document.querySelector('#source-group-select option[value="My Home Playlist"]').textContent, "My Home Playlist (4)");
    assert.equal(w.document.querySelector('#source-group-select option[value="客厅自建源"]').textContent, "客厅自建源 (2)");
    const cuLabelsZh = [...w.document.querySelectorAll("#catchup-batches-body tbody tr td:first-child strong")].map(el => el.textContent);
    assert.deepEqual(cuLabelsZh, ["手动/未命名回放源", "Family Catchup"]);

    // Hot switch back to en
    w.IPTVI18n.setLocale("en");
    assert.equal(w.document.querySelector("#source-lines-title").textContent, "Stream lines · Official multicast");
    assert.equal(w.document.querySelector('#source-group-select option[value="第三方"]').textContent, "Third-party (1)");
    assert.equal(w.IPTVI18n.getMissingKeys().length, 0, `Unexpected missing keys: ${w.IPTVI18n.getMissingKeys().join(", ")}`);
  } finally {
    w.close();
  }
}

async function testDialogFocus() {
  const { w } = createAppDom();
  const d = w.document;
  const get = selector => d.querySelector(selector);
  const key = (key, shiftKey = false) => d.activeElement.dispatchEvent(
    new w.KeyboardEvent("keydown", { key, shiftKey, bubbles: true, cancelable: true }));
  const focused = selector => assert.ok(d.activeElement === get(selector), selector);
  try {
    const style = d.createElement("style");
    style.textContent = fs.readFileSync(staticRoot + "/app.css", "utf8");
    d.head.append(style);
    const css = selector => w.getComputedStyle(get(selector));
    assert.equal(css(".modal-panel").flexDirection, "column");
    assert.equal(css("#modal-body").overflow, "auto");
    get("#refresh-button").focus();
    const parent = () => w.openModal("Parent",
      '<div hidden><button></button></div><input disabled><input id="first"><button id="last"></button>',
      false, { context: { restore: parent } });
    parent();
    await new Promise(resolve => w.requestAnimationFrame(resolve));
    focused("#first");
    get("#last").focus();
    key("Tab");
    focused("#modal .lang-switch-btn");
    key("Tab", true);
    focused("#last");
    w.openModal("Child", "Loading", false, { preserveParent: true });
    focused("[data-close-modal]");
    await Promise.resolve();
    get("#modal-body").innerHTML = '<label class="field"><input type="date" class="input"><select class="select"><option>Sample</option></select></label><button class="badge badge-button" id="late"></button>';
    assert.equal(css("#late").fontSize, "10px");
    for (const selector of ["#modal-body .input", "#modal-body .select"]) {
      assert.equal(css(selector).minWidth, "0px");
    }
    get("#late").focus();
    key("Tab");
    focused("#modal-back");
    key("Escape");
    focused("#first");
    key("Escape");
    focused("#refresh-button");
    w.openMobileNavDrawer();
    const drawer = get("#mobile-nav-drawer");
    const links = [...drawer.querySelectorAll("a[href]")].filter(a => !a.closest("[hidden]"));
    key("Tab", true);
    assert.ok(d.activeElement === links.at(-1));
    key("Tab");
    focused("[data-close-mobile-drawer]");
    drawer.querySelectorAll("a,button").forEach(el => { el.hidden = true; });
    key("Tab");
    focused(".mobile-drawer-panel");
    key("Escape");
    focused("#mobile-nav-more");
  } finally {
    w.close();
  }
}

(async () => {
  await testDialogFocus();
  testViewportMatrix();
  await testMobileNavWithWatchOnAndThreeExtensions();
  await testMobileNavWithWatchOffAndFourExtensions();
  await testZeroExtensionsHidesDrawerSection();
  await testSourcesBatchI18n();
  console.log("Dialog focus and mobile layout checks passed: 5-slot nav, More drawer, 2-4 fictional extensions, Esc/backdrop close, live i18n switch, viewport matrix, and sources batch i18n.");
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
