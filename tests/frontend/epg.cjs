const assert = require("node:assert/strict");
const fs = require("node:fs");
const { JSDOM } = require("jsdom");

const staticRoot = "iptv_pilot/web/static";
const dom = new JSDOM(fs.readFileSync(`${staticRoot}/index.html`, "utf8"), {
  url: "http://127.0.0.1:8080/#/epg",
  runScripts: "dangerously",
  pretendToBeVisual: true,
});
const w = dom.window;
const $ = selector => w.document.querySelector(selector);
const $$ = selector => Array.from(w.document.querySelectorAll(selector));

const requests = [];
const now = Date.now();
const iso = deltaMs => new Date(now + deltaMs).toISOString();

const channels = [
  {
    channel_id: "CH-1",
    name: "Synthetic One",
    category: "央视频道",
    catchup: { enabled: true, days: 7, health: "ok" },
  },
  {
    channel_id: "CH-2",
    name: "Synthetic Two",
    category: "央视频道",
    catchup: { enabled: true, days: 3, health: "ok" },
  },
];

const dailyRows = [
  {
    _id: "live-1",
    channel_id: "CH-1",
    title: "Live Tech Briefing",
    description: "Currently airing",
    start_time: iso(-10 * 60 * 1000),
    end_time: iso(20 * 60 * 1000),
    epg_status: "live",
    catchup_available: true,
    catchup_ended: false,
  },
  {
    _id: "ended-1",
    channel_id: "CH-1",
    title: "Ended Morning Tech",
    description: "Ended 2h ago",
    start_time: iso(-150 * 60 * 1000),
    end_time: iso(-120 * 60 * 1000),
    epg_status: "catchup",
    catchup_available: true,
    catchup_ended: true,
  },
  {
    _id: "future-1",
    channel_id: "CH-1",
    title: "Future Evening Tech",
    description: "Starts later",
    start_time: iso(120 * 60 * 1000),
    end_time: iso(180 * 60 * 1000),
    epg_status: "upcoming",
    catchup_available: false,
    catchup_ended: false,
  },
];

w.fetch = async (url, options = {}) => {
  requests.push({ url, options });
  if (url.startsWith("/static/pages/")) {
    const path = `iptv_pilot/web/static/pages/${url.split("?")[0].split("/").pop()}`;
    if (fs.existsSync(path)) {
      return new Response(fs.readFileSync(path, "utf8"), {
        headers: { "Content-Type": "text/html" },
      });
    }
  }
  if (url.startsWith("/api/epg/search")) {
    const parsed = new URL(url, "http://127.0.0.1:8080");
    const q = parsed.searchParams.get("q");
    const win = parsed.searchParams.get("window") || "recent";
    const cursor = parsed.searchParams.get("cursor");
    const ch = parsed.searchParams.get("channel");
    if (q === "EMPTY") {
      return Response.json({ items: [], next_cursor: null, has_more: false, window: win });
    }
    if (win === "history") {
      return Response.json({
        items: [
          {
            _id: "hist-1",
            channel_id: ch || "CH-1",
            title: `${q} Archive`,
            start_time: iso(-10 * 86400 * 1000),
            end_time: iso(-10 * 86400 * 1000 + 1800000),
            epg_status: "history",
            catchup_available: false,
            catchup_ended: true,
          },
        ],
        next_cursor: null,
        has_more: false,
        window: "history",
      });
    }
    if (cursor === "page-2") {
      return Response.json({
        items: [
          {
            _id: "recent-p2",
            channel_id: ch || "CH-1",
            title: `${q} Page 2`,
            start_time: iso(-3600000),
            end_time: iso(-1800000),
            epg_status: "catchup",
            catchup_available: true,
            catchup_ended: true,
          },
        ],
        next_cursor: null,
        has_more: false,
        window: "recent",
      });
    }
    return Response.json({
      items: [dailyRows[0], dailyRows[1], dailyRows[2]],
      next_cursor: "page-2",
      has_more: true,
      window: "recent",
    });
  }
  if (url.startsWith("/api/epg?")) {
    return Response.json(dailyRows);
  }
  const fixed = {
    "/api/channels": channels,
    "/api/library/push-events?limit=50&order=desc": { items: [] },
    "/health": { status: "ok" },
    "/api/settings/buffer": { profile: "balanced", profiles: {} },
    "/api/settings/push": { provider: "none" },
    "/api/settings/recording": {},
    "/api/settings/transcript": { script: "simplified" },
  }[url];
  assert.ok(fixed, `unexpected request: ${url}`);
  return Response.json(fixed);
};

function waitUntil(predicate) {
  return new Promise((resolve, reject) => {
    let attempts = 0;
    const poll = setInterval(() => {
      if (predicate() || ++attempts >= 50) {
        clearInterval(poll);
        if (attempts >= 50) reject(new Error("EPG UI condition timed out"));
        else resolve();
      }
    }, 20);
  });
}

function executeScript(source) {
  const script = w.document.createElement("script");
  script.textContent = source;
  w.document.head.append(script);
}

(async () => {
  try {
    w.localStorage.setItem("iptv_pilot_locale", "zh-CN");
    for (const rel of ["locales/zh-CN.js", "locales/en.js", "i18n.js"]) {
      executeScript(fs.readFileSync(`${staticRoot}/${rel}`, "utf8"));
    }
    for (const name of [
      "watch", "status", "epg", "subscriptions", "recordings",
      "summaries", "bookmarks", "channels", "sources", "system",
    ]) {
      executeScript(fs.readFileSync(`${staticRoot}/pages/${name}.js`, "utf8"));
    }
    executeScript(
      fs.readFileSync(`${staticRoot}/app.js`, "utf8")
        .split('window.addEventListener("hashchange", renderRoute);')[0]
    );

    await w.renderRoute();
    await waitUntil(() => $$("#epg-results .program-row").length === 3);

    // 1. Live show must NOT have 秒下摘要; future show has neither; ended show HAS 秒下摘要
    const rows = $$("#epg-results .program-row");
    assert.match(rows[0].textContent, /正在播/);
    assert.equal(rows[0].querySelector("[data-catchup-record]"), null);
    assert.ok(rows[0].querySelector("[data-catchup-play]"));

    assert.ok(rows[1].querySelector("[data-catchup-record]"));
    assert.ok(rows[1].querySelector("[data-catchup-play]"));

    assert.match(rows[2].textContent, /即将播出/);
    assert.equal(rows[2].querySelector("[data-catchup-record]"), null);
    assert.equal(rows[2].querySelector("[data-catchup-play]"), null);

    // 2. Search uses paged=1&window=recent and enables Next button
    $("#epg-search").value = "Tech";
    $("#epg-search-button").click();
    await waitUntil(() => !$("#epg-search-controls").hidden && !$("#epg-next-page").disabled);
    assert.match(requests.at(-1).url, /paged=1/);
    assert.match(requests.at(-1).url, /window=recent/);
    assert.equal($("#epg-prev-page").disabled, true);

    // 3. Advance to page 2 and return to page 1 via 上一页
    $("#epg-next-page").click();
    await waitUntil(() => $("#epg-page-label").textContent === "第 2 页");
    assert.match($("#epg-results").textContent, /Tech Page 2/);
    assert.equal($("#epg-prev-page").disabled, false);

    $("#epg-prev-page").click();
    await waitUntil(() => $("#epg-page-label").textContent === "第 1 页");

    // 4. Switch to 更早历史 resets cursor & requests window=history
    $("[data-search-window='history']").click();
    await waitUntil(() => /Tech Archive/.test($("#epg-results").textContent));
    assert.match(requests.at(-1).url, /window=history/);
    assert.doesNotMatch(requests.at(-1).url, /cursor=/);

    // 5. Switch channel while search query present scopes channel and resets cursor
    $("[data-channel='CH-2']").click();
    await waitUntil(() => requests.some(r => /channel=CH-2/.test(r.url)));
    const scopedUrl = requests.at(-1).url;
    assert.match(scopedUrl, /channel=CH-2/);
    assert.doesNotMatch(scopedUrl, /cursor=/);

    // 6. Zero-result empty state renders clean message
    $("#epg-search").value = "EMPTY";
    $("#epg-search-button").click();
    await waitUntil(() => /暂无匹配节目/.test($("#epg-results").textContent));

    // 7. Clearing search restores normal EPG date view & hides search controls/pager
    $("#epg-search").value = "";
    $("#epg-search").dispatchEvent(new w.Event("input"));
    await waitUntil(() => $("#epg-search-controls").hidden && $$("#epg-results .program-row").length === 3);

    console.log("EPG UI passed: live/future backfill gate, recent/history window switch, cursor paging, channel scope, empty/restore.");
  } catch (error) {
    console.error(error);
    process.exitCode = 1;
  } finally {
    w.close();
  }
})();
