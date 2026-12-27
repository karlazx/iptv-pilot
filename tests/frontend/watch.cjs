const assert = require("node:assert/strict");
const fs = require("node:fs");
const { JSDOM } = require("jsdom");

const staticRoot = "iptv_pilot/web/static";
const dom = new JSDOM(fs.readFileSync(`${staticRoot}/index.html`, "utf8"), {
  url: "http://127.0.0.1:8080/#/watch", runScripts: "dangerously", pretendToBeVisual: true,
});
const w = dom.window;
const $ = selector => w.document.querySelector(selector);
const synthetic = {
  _id: "1", channel_id: "test", term: "合成词条", recording_id: null, source: "independent",
  text: "<img src=x onerror=alert(1)> 合成转写", first_at: "2026-11-21T02:03:00Z",
  review_state: "pending", notification_state: "skipped", notification_reason: "daily_limit",
};
const requests = [];
let saved;
let storage = { cache_minutes: 30, cache_gib: 8, evidence_gib: 100, retention_days: 30 };
let transcriptDisplay = { script: "simplified" };
w.fetch = async (url, options) => {
  requests.push({ url, options });
  if (url.startsWith("/static/pages/")) {
    const path = `iptv_pilot/web/static/pages/${url.split("?")[0].split("/").pop()}`;
    if (fs.existsSync(path)) return new Response(fs.readFileSync(path, "utf8"), {
      headers: { "Content-Type": "text/html" },
    });
  }
  if (url === "/api/watch/rules" && options.method === "POST") {
    saved = JSON.parse(options.body);
    return Response.json({ ...saved, _id: "2" });
  }
  if (url === "/api/watch/settings/storage" && options.method === "PUT") {
    storage = JSON.parse(options.body);
    return Response.json(storage);
  }
  if (url === "/api/settings/transcript" && options.method === "PATCH") {
    transcriptDisplay = JSON.parse(options.body);
    return Response.json(transcriptDisplay);
  }
  const data = {
    "/api/channels": [{ channel_id: "test", name: "合成频道" }],
    "/api/watch/terms": [{ _id: "507f1f77bcf86cd799439011", name: "合成词条", aliases: ["别名"] }],
    "/api/watch/rules": saved ? [{ ...saved, _id: "2" }] : [],
    "/api/watch/events": { items: [synthetic] },
    "/api/watch/events/1": { ...synthetic, media: { state: "available", url: "/watch/assets/1/clip?token=signed", offset: 17 },
      evidence: { screenshots: [{ url: "/watch/assets/1/shot-0?token=signed", offset: 18 }] },
      epg_program: { title: "合成节目", start_time: synthetic.first_at, end_time: synthetic.first_at },
      context_text: "[19:00:00] 合成完整语境提到人工智能",
      triage: { state: "done", is_relevant: true, headline: "合成快讯标题", brief_points: ["要点一"] } },
    "/api/watch/events/1/escalate-catchup": { recording_id: "r9", deduplicated: false },
    "/api/watch/settings/storage": storage,
    "/api/watch/status": { capture: { state: "independent", channel_id: "test" },
      cache_bytes: 1200, evidence_bytes: 2200, queue_lag_seconds: 3, coverage_gaps: [] },
    "/api/system/status": { channels: 0, epg_programs: 0, subscriptions: 0 },
    "/api/library/push-events?limit=50&order=desc": { items: [] },
    "/health": { status: "ok" },
    "/api/settings/buffer": { profile: "balanced", profiles: {} },
    "/api/settings/push": { provider: "none" },
    "/api/settings/recording": {},
    "/api/settings/transcript": transcriptDisplay,
  }[url];
  assert.ok(data, `unexpected request: ${url}`);
  return Response.json(data);
};

function waitUntil(predicate) {
  return new Promise((resolve, reject) => {
    let attempts = 0;
    const poll = setInterval(() => {
      if (predicate() || ++attempts >= 50) {
        clearInterval(poll);
        if (attempts >= 50) reject(new Error("watch UI condition timed out"));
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
    for (const name of ["watch", "status", "epg", "subscriptions", "recordings", "summaries",
                        "bookmarks", "channels", "sources", "system"]) {
      executeScript(fs.readFileSync(`${staticRoot}/pages/${name}.js`, "utf8"));
    }
    executeScript(fs.readFileSync(`${staticRoot}/app.js`, "utf8")
      .split('window.addEventListener("hashchange", renderRoute);')[0]);
    await w.renderRoute();
    assert.match($("#view").textContent, /待确认/);
    assert.equal($("#view img"), null);
    $("[data-watch-event]").click();
    await waitUntil(() => $("#watch-play"));
    assert.match($("#modal-body").textContent, /已达到规则的每日额度/);
    assert.equal($("#modal-body img[src='x']"), null);
    assert.ok($("#modal-body img[src^='/watch/assets/1/shot-0']"));
    $("[data-watch-shot]").click();
    assert.equal($("#watch-video").getAttribute("src"), "/watch/assets/1/clip?token=signed");
    w.HTMLMediaElement.prototype.pause = () => {};
    w.HTMLMediaElement.prototype.load = () => {};
    $("#modal [data-close-modal]").click();

    w.location.hash = "#/watch?tab=rules";
    await w.renderRoute();
    $("#watch-new-rule").click();
    await waitUntil(() => $("#watch-rule-form"));
    const form = $("#watch-rule-form");
    form.elements.name.value = "定时关注";
    form.elements.term_ids.options[0].selected = true;
    form.elements.enabled.checked = true;
    form.dispatchEvent(new w.Event("submit", { bubbles: true, cancelable: true }));
    await waitUntil(() => $("#view").textContent.includes("定时关注"));
    assert.deepEqual(saved.term_ids, ["507f1f77bcf86cd799439011"]);
    assert.equal(saved.enabled, true);
    assert.equal(saved.daily_limit, 3);
    assert.equal(saved.time_rule.timezone, "Asia/Shanghai");
    assert.equal(saved.llm_triage, true);
    assert.equal(saved.auto_catchup, "off");
    assert.equal(requests.filter(request => request.url === "/api/watch/rules"
      && request.options.method === "POST").length, 1);

    // rc.38: intelligence blocks render and one-click escalation posts idempotently.
    w.location.hash = "#/watch";
    await w.renderRoute();
    $("[data-watch-event]").click();
    await waitUntil(() => $("#watch-escalate"));
    assert.match($("#modal-body").textContent, /合成快讯标题|要点一/);
    assert.match($("#modal-body").textContent, /合成节目/);
    assert.match($("#modal-body").textContent, /合成完整语境/);
    $("#watch-escalate").click();
    await waitUntil(() => requests.some(request => request.url === "/api/watch/events/1/escalate-catchup"
      && request.options.method === "POST"));
    $("#modal [data-close-modal]").click();

    w.location.hash = "#/watch-storage";
    await w.renderRoute();
    assert.match($("#view").textContent, /独立监测中/);
    const storageForm = $("#watch-storage-form");
    storageForm.elements.cache_gib.value = "16";
    storageForm.dispatchEvent(new w.Event("submit", { bubbles: true, cancelable: true }));
    await waitUntil(() => storage.cache_gib === 16);
    assert.equal(storage.evidence_gib, 100);

    w.location.hash = "#/system";
    await w.renderRoute();
    const transcriptForm = $("#transcript-display-form");
    assert.equal(transcriptForm.elements.script.value, "simplified");
    transcriptForm.elements.script.value = "original";
    transcriptForm.dispatchEvent(new w.Event("submit", { bubbles: true, cancelable: true }));
    await waitUntil(() => transcriptDisplay.script === "original" &&
      $("#transcript-display-form") !== transcriptForm);
    assert.equal($("#transcript-display-form").elements.script.value, "original");
    const editor = w.document.createElement("div");
    editor.innerHTML = w.transcriptSegmentText({ text: "美国", edit_text: "美國" }, true);
    assert.equal(editor.querySelector("p").textContent, "美国");
    assert.equal(editor.querySelector("textarea").value, "美國");
    console.log("Watch UI passed: evidence, escaped transcript, rule creation, and storage settings.");
  } finally {
    w.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });


assert.equal(w.watchContentLabel({review_state:"confirmed",triage:{state:"done",is_relevant:false}}), "内容已过滤（噪声）");
assert.equal(w.watchContentLabel({review_state:"pending",triage:{state:"done",is_relevant:true}}), "内容已核验");
const structuredContext=w.watchIntelligenceHtml({context_paragraphs:[
  {start_time:"2026-11-21T02:03:00Z",end_time:"2026-11-21T02:03:05Z",text:"合成段落<img>"}
]});
assert.ok(structuredContext.includes("合成段落&lt;img&gt;"));
assert.ok(!structuredContext.includes("[02:03:00]"));
