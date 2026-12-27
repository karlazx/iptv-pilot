"use strict";

const watchReviewKeys = {
  pending: "watch.review.pending",
  confirmed: "watch.review.confirmed",
  unconfirmed: "watch.review.unconfirmed",
  unavailable: "watch.review.unavailable",
};
const watchNotificationKeys = {
  pending: "watch.notice.pending",
  queued: "watch.notice.queued",
  sent: "watch.notice.sent",
  skipped: "watch.notice.skipped",
  failed: "watch.notice.failed",
  unknown: "watch.notice.unknown",
};
const watchNotificationReasonKeys = {
  disabled: "watch.reason.disabled",
  quiet_hours: "watch.reason.quiet_hours",
  daily_limit: "watch.reason.daily_limit",
  expired: "watch.reason.expired",
  email_unconfigured: "watch.reason.email_unconfigured",
  email_rejected: "watch.reason.email_rejected",
  delivery_interrupted: "watch.reason.delivery_interrupted",
};
const watchCaptureKeys = {
  offline: "watch.capture.offline",
  idle: "watch.capture.idle",
  starting: "watch.capture.starting",
  independent: "watch.capture.independent",
  reuse_recording: "watch.capture.reuse_recording",
  recording_without_live_asr: "watch.capture.recording_without_live_asr",
  paused_recording_priority: "watch.capture.paused_recording_priority",
  paused_maintenance: "watch.capture.paused_maintenance",
  paused_asr: "watch.capture.paused_asr",
  paused_asr_backlog: "watch.capture.paused_asr_backlog",
  paused_disk: "watch.capture.paused_disk",
  paused_cache_limit: "watch.capture.paused_cache_limit",
  source_retry: "watch.capture.source_retry",
  source_unavailable: "watch.capture.source_unavailable",
  asr_queue_full: "watch.capture.asr_queue_full",
  asr_gap: "watch.capture.asr_gap",
};
const watchEvidenceReasonKeys = {
  evidence_capacity: "watch.evidence.evidence_capacity",
  media_unavailable: "watch.evidence.media_unavailable",
  screenshot_budget: "watch.evidence.screenshot_budget",
  render_failed: "watch.evidence.render_failed",
};
const watchLanguageKeys = {
  auto: "watch.lang.auto",
  zh: "watch.lang.zh",
  en: "watch.lang.en",
  ja: "watch.lang.ja",
  ko: "watch.lang.ko",
};
const watchTriageKeys = {
  done: "watch.triage.done",
  fallback: "watch.triage.fallback",
  disabled: "watch.triage.disabled",
  filtered_noise: "watch.triage.filtered_noise",
};
const watchCatchupKeys = {
  scheduled: "watch.catchup.scheduled",
  unavailable: "watch.catchup.unavailable",
};
const watchTextList = value => value.split(/[\n,，]+/).map(item => item.trim()).filter(Boolean);
const watchFilterState = { q: "", channel: "", review: "" };

function watchCaptureLabel(state) {
  return watchCaptureKeys[state] ? t(watchCaptureKeys[state]) : state;
}

function watchContentKey(event) {
  if (event.triage?.is_relevant === false) return "watch.review.filteredNoise";
  if (event.triage?.state === "done") return "watch.review.verified";
  return watchReviewKeys[event.review_state] || null;
}

function watchContentLabel(event) {
  const key = watchContentKey(event);
  return key ? t(key) : "";
}

async function renderWatch() {
  const token = appState.renderToken;
  const query = hashQuery();
  const rulesView = query.get("tab") === "rules";
  const before = query.get("before");
  const prefillTerm = query.get("prefill_term");
  const deepQ = query.get("q"), deepChannel = query.get("channel"), deepReview = query.get("review");
  const deepEvent = query.get("event"), deepEscalate = query.get("escalate") === "1";
  if (deepQ != null) watchFilterState.q = deepQ;
  if (deepChannel != null) watchFilterState.channel = deepChannel;
  if (deepReview != null) watchFilterState.review = deepReview;
  if (deepQ != null || deepChannel != null || deepReview != null || prefillTerm || deepEvent) {
    consumeHashParams(["q", "channel", "review", "prefill_term", "event", "escalate"]);
  }
  const effectiveRulesView = rulesView || Boolean(prefillTerm);
  let path;
  if (effectiveRulesView) {
    path = "/api/watch/rules";
  } else {
    const params = new URLSearchParams();
    if (before) params.set("before", before);
    if (watchFilterState.q) params.set("q", watchFilterState.q);
    if (watchFilterState.channel) params.set("channel_id", watchFilterState.channel);
    if (watchFilterState.review) params.set("review_state", watchFilterState.review);
    path = "/api/watch/events" + (params.toString() ? `?${params}` : "");
  }
  const [data, channels] = await Promise.all([api(path), loadChannels()]);
  if (token !== appState.renderToken) return;
  const view = await mountPage("watch");
  if (token !== appState.renderToken) return;
  setI18n($("[data-field='intro']", view), effectiveRulesView ? "watch.introRules" : "watch.introEvents");
  $("[data-field='events-link']", view).classList.toggle("secondary", effectiveRulesView);
  $("[data-field='rules-link']", view).classList.toggle("secondary", !effectiveRulesView);
  $("[data-view='rules']", view).hidden = !effectiveRulesView;
  $("[data-view='events']", view).hidden = effectiveRulesView;
  if (effectiveRulesView) {
    const list = $("[data-field='rules']", view);
    if (!data.length) showEmpty(list, "watch.emptyRulesTitle", "watch.emptyRulesDetail", true);
    for (const rule of data) {
      const node = cloneTemplate(view, "watch-rule");
      setCol(node, "name", rule.name);
      setCol(node, "channel", channelName(rule.channel_id));
      setCol(node, "time", `${rule.time_rule.time} · ${rule.time_rule.timezone}`);
      const state = $("[data-col='state']", node);
      setI18n(state, rule.enabled ? "common.enabledBadge" : "common.paused");
      state.classList.toggle("success", Boolean(rule.enabled));
      if (rule.stats) {
        const statsEl = $("[data-col='stats']", node);
        setI18nUpdater(statsEl, () => {
          const parts = [];
          if (rule.stats.live_state) parts.push(t("watch.ruleStatsLive", { state: watchCaptureLabel(rule.stats.live_state) }));
          const covMin = Math.round((rule.stats.coverage_seconds_24h || 0) / 60);
          const gapSec = Number(rule.stats.gap_seconds_24h || 0);
          parts.push(t("watch.ruleStatsCoverage", { cov: covMin, gap: gapSec }));
          const hitCount = Number(rule.stats.recent_hits_24h || 0);
          parts.push(
            rule.stats.last_hit_at
              ? t("watch.ruleStatsHitsLast", { count: hitCount, time: formatDateTime(rule.stats.last_hit_at) })
              : t("watch.ruleStatsHits", { count: hitCount }),
          );
          statsEl.textContent = parts.join(" · ");
        });
        statsEl.hidden = false;
      }
      $("[data-watch-rule]", node).dataset.watchRule = idOf(rule._id);
      list.append(node);
    }
    const open = rule => showWatchRule(channels, rule).catch(error => toast(error.message, "error"));
    $("#watch-new-rule").addEventListener("click", () => open(null));
    $$("[data-watch-rule]").forEach(button => button.addEventListener("click", () =>
      open(data.find(rule => idOf(rule._id) === button.dataset.watchRule))));
    if (prefillTerm) showWatchRule(channels, null, prefillTerm).catch(error => toast(error.message, "error"));
    return;
  }
  const filterForm = $("#watch-event-filter", view);
  if (filterForm) {
    filterForm.elements.q.value = watchFilterState.q;
    filterForm.elements.channel_id.innerHTML = `<option value="" data-i18n="common.allChannels">${esc(t("common.allChannels"))}</option>`
      + channels.map(c => `<option value="${esc(c.channel_id)}" ${c.channel_id === watchFilterState.channel ? "selected" : ""}>${esc(c.name || c.channel_id)}</option>`).join("");
    filterForm.elements.review_state.value = watchFilterState.review;
    filterForm.onsubmit = event => {
      event.preventDefault();
      watchFilterState.q = filterForm.elements.q.value.trim();
      watchFilterState.channel = filterForm.elements.channel_id.value;
      watchFilterState.review = filterForm.elements.review_state.value;
      renderRoute();
    };
    $("[data-watch-filter-reset]", filterForm).onclick = () => {
      watchFilterState.q = ""; watchFilterState.channel = ""; watchFilterState.review = "";
      renderRoute();
    };
  }
  const list = $("[data-field='events']", view);
  if (!data.items.length) showEmpty(list, "watch.emptyEventsTitle", "watch.emptyEventsDetail", true);
  for (const event of data.items) {
    const node = cloneTemplate(view, "watch-event");
    setCol(node, "term", event.term);
    setCol(node, "channel", channelName(event.channel_id));
    setDateNode($("[data-col='time']", node), event.first_at);
    const reviewKey = watchContentKey(event);
    const reviewEl = $("[data-col='review']", node);
    if (reviewKey) setI18n(reviewEl, reviewKey);
    else reviewEl.textContent = "";
    setI18n($("[data-col='source']", node), event.source === "independent" ? "watch.sourceIndependent" : "watch.sourceReuse");
    const noticeKey = watchNotificationKeys[event.notification_state];
    const noticeEl = $("[data-col='notice']", node);
    if (noticeKey) setI18n(noticeEl, noticeKey);
    else noticeEl.textContent = event.notification_state || "";
    setCol(node, "text", shorten(event.triage?.headline || event.text));
    $("[data-watch-event]", node).dataset.watchEvent = idOf(event._id);
    list.append(node);
  }
  const pager = document.createElement("div");
  pager.className = "button-row";
  if (before) {
    const back = document.createElement("a");
    back.className = "button small secondary";
    back.href = "#/watch";
    setI18n(back, "watch.backToLatest");
    pager.append(back);
  }
  if (data.next) {
    const older = document.createElement("a");
    older.className = "button small secondary";
    older.href = `#/watch?before=${encodeURIComponent(idOf(data.next))}`;
    setI18n(older, "watch.olderHits");
    pager.append(older);
  }
  if (pager.childElementCount) list.append(pager);
  $$("[data-watch-event]").forEach(button => button.addEventListener("click", () =>
    showWatchEvent(button.dataset.watchEvent, token).catch(error => toast(error.message, "error"))));
  if (deepEvent) showWatchEvent(deepEvent, token, { autoEscalate: deepEscalate }).catch(error => toast(error.message, "error"));
}

function watchIntelligenceHtml(event) {
  const program = event.epg_program || {};
  const triage = event.triage || {};
  const parts = [];
  if (program.title) {
    const range = program.start_time ? `（${formatTime(program.start_time)}–${program.end_time ? formatTime(program.end_time) : "…"}）` : "";
    parts.push(`<p class="meta-row">${i18nSpan("watch.event.programBadge", null, "span", "badge info")}${esc(program.title)}${esc(range)}</p>`);
  }
  if (triage.headline || (triage.brief_points || []).length) {
    const points = (triage.brief_points || []).map(point => `<li>${esc(point)}</li>`).join("");
    const stateBadge = watchTriageKeys[triage.state]
      ? i18nSpan(watchTriageKeys[triage.state], null, "span", "badge")
      : `<span class="badge">${esc(triage.state || "")}</span>`;
    parts.push(`<section class="detail-section"><h3><span data-i18n="watch.event.flashHeading">${esc(t("watch.event.flashHeading"))}</span>${triage.category ? ` · ${esc(triage.category)}` : ""}</h3>${triage.headline ? `<p><strong>${esc(triage.headline)}</strong></p>` : ""}${points ? `<ol style="margin:8px 0 0;">${points}</ol>` : ""}<p class="meta-row" style="margin-top:8px;">${stateBadge}${triage.is_relevant === false ? i18nSpan("watch.event.noiseRefund", null, "span", "badge danger") : ""}${triage.reason ? ` <span>${esc(triage.reason)}</span>` : ""}</p></section>`);
  } else if (triage.state) {
    const stateBadge = watchTriageKeys[triage.state]
      ? i18nSpan(watchTriageKeys[triage.state], null, "span", "badge")
      : `<span class="badge">${esc(triage.state)}</span>`;
    parts.push(`<p class="meta-row">${stateBadge}${triage.is_relevant === false ? i18nSpan("watch.event.noiseRefundShort", null, "span", "badge danger") : ""}</p>`);
  }
  if (event.context_paragraphs?.length) {
    parts.push(`<details class="detail-section"><summary data-i18n="watch.event.contextSummary">${esc(t("watch.event.contextSummary"))}</summary>`
      + event.context_paragraphs.map(p => `<p><small><span data-i18n-dt="${esc(p.start_time || "")}">${esc(formatDateTime(p.start_time))}</span>–<span data-i18n-time="${esc(p.end_time || "")}">${esc(formatTime(p.end_time))}</span></small><br>${esc(p.text)}</p>`).join("") + "</details>");
  } else if (event.context_text && event.context_text !== event.text) {
    parts.push(`<details class="detail-section"><summary data-i18n="watch.event.rawContextSummary">${esc(t("watch.event.rawContextSummary"))}</summary><p style="white-space:pre-wrap;">${esc(event.context_text)}</p></details>`);
  }
  if (event.catchup_recording_id) {
    const labelKey = watchCatchupKeys[event.catchup_state] || "watch.catchup.done";
    parts.push(`<p class="meta-row">${i18nSpan(labelKey, null, "span", "badge success")}<a class="button small secondary" href="#/recordings?play=${encodeURIComponent(idOf(event.catchup_recording_id))}" data-i18n="watch.event.viewCatchup">${esc(t("watch.event.viewCatchup"))}</a></p>`);
  } else if (event.catchup_state === "unavailable") {
    parts.push(`<p class="meta-row">${i18nSpan("watch.catchup.unavailable", null, "span", "badge warning")}<span>${esc(event.catchup_reason || "")}</span></p>`);
  }
  return parts.join("");
}

async function escalateWatchEvent(id, button) {
  if (button) button.disabled = true;
  try {
    const result = await api(`/api/watch/events/${encodeURIComponent(id)}/escalate-catchup`, { method: "POST" });
    if (result.unavailable) toast(t("watch.event.escalateUnavailable", { reason: result.reason }), "error");
    else toast(t(result.deduplicated ? "watch.event.escalateDedup" : "watch.event.escalateQueued"));
    await showWatchEvent(id, appState.renderToken);
  } catch (error) {
    if (button) button.disabled = false;
    toast(error.message, "error");
  }
}

async function showWatchEvent(id, token, options = {}) {
  const event = await api(`/api/watch/events/${encodeURIComponent(id)}`);
  if (token !== appState.renderToken) return;
  if (options.autoEscalate && !event.catchup_recording_id && event.catchup_state !== "unavailable") {
    return escalateWatchEvent(id).then(() => {});
  }
  const playback = event.media.state === "available";
  const channel = channelName(event.channel_id);
  const evidence = event.evidence || {};
  const screenshots = evidence.screenshots || [];
  const showClip = playback && event.media.url;
  const reasonKey = event.media.state === "expired" ? "watch.evidence.expired"
    : watchEvidenceReasonKeys[evidence.reason] || (event.media.state === "saving" ? "watch.evidence.saving" : "watch.evidence.noVideo");
  const assistant = appState.extensionPages?.assistant
    ? `<a class="button secondary" href="#/assistant?watch_event=${encodeURIComponent(idOf(event._id))}" data-i18n="watch.event.askAssistant">${esc(t("watch.event.askAssistant"))}</a>` : "";
  const reviewKey = watchContentKey(event);
  const noticeKey = watchNotificationKeys[event.notification_state];
  const noticeReasonKey = watchNotificationReasonKeys[event.notification_reason];
  const escalateKey = event.triage?.is_relevant === false ? "watch.event.escalateFilteredBtn" : "watch.event.escalateBtn";
  openModal(event.term, `<div class="detail-stack">
    <p class="meta-row">${esc(channel)} · <span data-i18n-dt="${esc(event.first_at || "")}">${esc(formatDateTime(event.first_at))}</span> · ${reviewKey ? i18nSpan(reviewKey) : ""}</p>
    <p>${esc(event.text)}</p>
    ${watchIntelligenceHtml(event)}
    <p class="meta-row" id="watch-notice-meta"></p>
    ${evidence.start_at ? `<p class="meta-row" id="watch-clip-meta"></p>` : ""}
    ${screenshots.length ? `<div class="watch-screenshots">${screenshots.map((shot, index) =>
      `<button type="button" class="button secondary" data-watch-shot="${index}" data-i18n-title="watch.event.shotTitle" title="${esc(t("watch.event.shotTitle"))}">
      <img src="${esc(shot.url)}" alt="${esc(t("watch.event.shotAlt", { index: index + 1 }))}" loading="lazy"></button>`).join("")}</div>` : ""}
    ${playback ? `<button class="button" id="watch-play" type="button" data-i18n="watch.event.playFromHit">${esc(t("watch.event.playFromHit"))}</button>`
    : `<p class="meta-row" id="watch-no-clip-reason"></p>`}
    ${showClip ? '<div class="video-shell" id="watch-video-shell" hidden><video id="watch-video" controls preload="metadata" playsinline></video></div>' : ""}
    <div class="button-row">${!event.catchup_recording_id && event.catchup_state !== "unavailable" ? `<button class="button" id="watch-escalate" type="button" data-i18n-title="watch.event.escalateTitle" title="${esc(t("watch.event.escalateTitle"))}" data-i18n="${escalateKey}">${esc(t(escalateKey))}</button>` : ""}${assistant}</div>
    </div>`);
  const noticeMeta = $("#watch-notice-meta");
  if (noticeMeta) {
    setI18nUpdater(noticeMeta, () => {
      noticeMeta.textContent = t("watch.event.noticeLine", {
        state: noticeKey ? t(noticeKey) : (event.notification_state || ""),
        reason: noticeReasonKey ? t(noticeReasonKey) : "",
      }).trim();
    });
  }
  const clipMeta = $("#watch-clip-meta");
  if (clipMeta) {
    setI18nUpdater(clipMeta, () => {
      clipMeta.textContent = t("watch.event.clipLine", {
        start: formatTime(evidence.start_at),
        end: formatTime(evidence.end_at),
      }) + (evidence.partial ? t("watch.event.clipPartial") : "");
    });
  }
  const noClipEl = $("#watch-no-clip-reason");
  if (noClipEl) {
    setI18nUpdater(noClipEl, () => {
      noClipEl.textContent = t("watch.event.keepOriginalText", { reason: t(reasonKey) });
    });
  }
  $("#watch-escalate")?.addEventListener("click", event2 => escalateWatchEvent(idOf(event._id), event2.currentTarget));
  let pendingOffset = 0;
  const play = offset => {
    if (!showClip) {
      openPlayer(idOf(event.recording_id), channel, offset, event.media.part_id)
        .catch(error => toast(error.message, "error"));
      return;
    }
    const player = $("#watch-video");
    pendingOffset = offset;
    const seek = () => {
      player.currentTime = Math.max(0, Math.min(pendingOffset, Number.isFinite(player.duration) ? player.duration - 0.1 : pendingOffset));
      player.play().catch(() => {});
    };
    $("#watch-video-shell").hidden = false;
    if (!player.getAttribute("src")) {
      player.addEventListener("loadedmetadata", seek, { once: true });
      player.src = event.media.url;
    } else if (player.readyState) {
      seek();
    }
  };
  $("#watch-play")?.addEventListener("click", () => play(event.media.offset));
  $$("[data-watch-shot]").forEach(button => button.addEventListener("click", () =>
    play(screenshots[Number(button.dataset.watchShot)].offset)));
}

function watchNumberField(labelKey, name, value, min, max) {
  return `<label class="field"><span data-i18n="${esc(labelKey)}">${esc(t(labelKey))}</span><input class="input" name="${esc(name)}" type="number" min="${min}" max="${max}" required value="${esc(String(value))}"></label>`;
}

async function showWatchRule(channels, rule, prefillTerm = "") {
  const token = appState.renderToken;
  const terms = await api("/api/watch/terms");
  if (token !== appState.renderToken) return;
  const initialKeywords = rule?.keywords || (prefillTerm ? [prefillTerm] : []);
  const schedule = rule?.time_rule || {};
  const language = rule?.language || "auto";
  const titleKey = rule ? "watch.rule.editTitle" : "watch.rule.createTitle";
  openModal(t(titleKey), `<form class="form-grid" id="watch-rule-form">
    <label class="field"><span data-i18n="watch.rule.name">${esc(t("watch.rule.name"))}</span><input class="input" name="name" required maxlength="100" value="${esc(rule?.name || "")}"></label>
    <label class="field"><span data-i18n="common.channel">${esc(t("common.channel"))}</span><select class="select" name="channel_id" required>${channelOptions(channels, rule?.channel_id, false)}</select></label>
    <fieldset class="wide"><legend data-i18n="watch.rule.weekdaysLegend">${esc(t("watch.rule.weekdaysLegend"))}</legend><div class="button-row">${[0,1,2,3,4,5,6].map(i =>
      `<label><input name="weekdays" type="checkbox" value="${i}" ${(schedule.weekdays || [0, 1, 2, 3, 4, 5, 6]).includes(i) ? "checked" : ""}> <span ${i18nAttrs("common.weekdayPrefixed", { day: t(`common.weekday.${i}`) })} data-wd-idx="${i}">${esc(t("common.weekdayPrefixed", { day: t(`common.weekday.${i}`) }))}</span></label>`).join("")}</div></fieldset>
    <label class="field"><span data-i18n="watch.rule.startTime">${esc(t("watch.rule.startTime"))}</span><input class="input" name="time" type="time" required value="${esc(schedule.time || "19:00")}"></label>
    ${watchNumberField("watch.rule.duration", "duration_sec", schedule.duration_sec ?? 3600, 60, 86400)}
    <label class="field"><span data-i18n="watch.rule.timezone">${esc(t("watch.rule.timezone"))}</span><input class="input" name="timezone" required value="${esc(schedule.timezone || "Asia/Shanghai")}"></label>
    <label class="field"><span data-i18n="watch.rule.language">${esc(t("watch.rule.language"))}</span><select class="select" name="language">${Object.entries(watchLanguageKeys).map(([value, key]) =>
      `<option value="${value}" data-i18n="${key}" ${value === language ? "selected" : ""}>${esc(t(key))}</option>`).join("")}</select></label>
    <label class="field wide"><span data-i18n="watch.rule.keywords">${esc(t("watch.rule.keywords"))}</span><textarea class="input" name="keywords">${esc(initialKeywords.join("\n"))}</textarea></label>
    <label class="field wide"><span data-i18n="watch.rule.terms">${esc(t("watch.rule.terms"))}</span><select class="select" name="term_ids" multiple></select></label>
    <label class="field wide"><span data-i18n="watch.rule.exclude">${esc(t("watch.rule.exclude"))}</span><textarea class="input" name="exclude">${esc((rule?.exclude || []).join("\n"))}</textarea></label>
    <details class="wide"><summary data-i18n="watch.rule.notifySection">${esc(t("watch.rule.notifySection"))}</summary><div class="form-grid">
      <label><input name="notify" type="checkbox" ${rule?.notify ? "checked" : ""}> <span data-i18n="watch.rule.notifyEmail">${esc(t("watch.rule.notifyEmail"))}</span></label>
      ${watchNumberField("watch.rule.dailyLimit", "daily_limit", rule?.daily_limit ?? 3, 1, 100)}
      <label class="field"><span data-i18n="watch.rule.quietStart">${esc(t("watch.rule.quietStart"))}</span><input class="input" name="quiet_start" type="time" value="${esc(rule?.quiet?.start || "")}"></label>
      <label class="field"><span data-i18n="watch.rule.quietEnd">${esc(t("watch.rule.quietEnd"))}</span><input class="input" name="quiet_end" type="time" value="${esc(rule?.quiet?.end || "")}"></label>
      ${watchNumberField("watch.rule.cooldown", "cooldown_minutes", rule?.cooldown_minutes ?? 15, 1, 1440)}
      ${watchNumberField("watch.rule.preSeconds", "pre_seconds", rule?.pre_seconds ?? 30, 0, 300)}
      ${watchNumberField("watch.rule.postSeconds", "post_seconds", rule?.post_seconds ?? 60, 0, 300)}
      ${watchNumberField("watch.rule.screenshots", "screenshots", rule?.screenshots ?? 2, 0, 5)}
      <label class="check wide"><input name="llm_triage" type="checkbox" ${rule?.llm_triage !== false ? "checked" : ""}> <span data-i18n="watch.rule.llmTriage">${esc(t("watch.rule.llmTriage"))}</span></label>
      <label class="check wide"><input name="filter_noise" type="checkbox" ${rule?.filter_noise !== false ? "checked" : ""}> <span data-i18n="watch.rule.filterNoise">${esc(t("watch.rule.filterNoise"))}</span></label>
      <label class="field wide"><span data-i18n="watch.rule.autoCatchup">${esc(t("watch.rule.autoCatchup"))}</span><select class="select" name="auto_catchup">
        <option value="off" data-i18n="watch.rule.autoCatchupOff" ${(rule?.auto_catchup || "off") === "off" ? "selected" : ""}>${esc(t("watch.rule.autoCatchupOff"))}</option>
        <option value="relevant_only" data-i18n="watch.rule.autoCatchupRelevant" ${rule?.auto_catchup === "relevant_only" ? "selected" : ""}>${esc(t("watch.rule.autoCatchupRelevant"))}</option>
        <option value="always" data-i18n="watch.rule.autoCatchupAlways" ${rule?.auto_catchup === "always" ? "selected" : ""}>${esc(t("watch.rule.autoCatchupAlways"))}</option>
      </select></label>
      <p class="form-hint wide" data-i18n="watch.rule.autoCatchupHint">${esc(t("watch.rule.autoCatchupHint"))}</p>
    </div></details>
    <label><input name="enabled" type="checkbox" ${rule?.enabled ? "checked" : ""}> <span data-i18n="watch.rule.enableToggle">${esc(t("watch.rule.enableToggle"))}</span></label>
    <div class="modal-actions wide"><button class="button" type="submit" data-i18n="watch.rule.saveBtn">${esc(t("watch.rule.saveBtn"))}</button></div>
  </form>`, true, { titleKey });
  const form = $("#watch-rule-form");
  $$("[data-wd-idx]", form).forEach(el => {
    const idx = el.dataset.wdIdx;
    setI18nUpdater(el, () => { el.textContent = t("common.weekdayPrefixed", { day: t(`common.weekday.${idx}`) }); });
  });
  const syncTerms = selected => {
    form.elements.term_ids.innerHTML = terms
      .filter(term => !term.channel_id || term.channel_id === form.elements.channel_id.value)
      .map(term => `<option value="${esc(idOf(term._id))}" ${selected.includes(idOf(term._id)) ? "selected" : ""}>${esc(term.name)}</option>`).join("");
  };
  syncTerms(rule?.term_ids || []);
  form.elements.channel_id.addEventListener("change", () => syncTerms([...form.elements.term_ids.selectedOptions].map(option => option.value)));
  bindWatchForm(form, rule ? `/api/watch/rules/${idOf(rule._id)}` : "/api/watch/rules", rule, formData => {
    const start = formData.get("quiet_start"), end = formData.get("quiet_end");
    if (Boolean(start) !== Boolean(end)) throw new Error(t("watch.rule.errQuietIncomplete"));
    const weekdays = formData.getAll("weekdays").map(Number);
    const keywords = watchTextList(formData.get("keywords"));
    const termIds = formData.getAll("term_ids");
    if (!weekdays.length) throw new Error(t("watch.rule.errWeekdaysRequired"));
    if (!keywords.length && !termIds.length) throw new Error(t("watch.rule.errKeywordsRequired"));
    return {
      name: formData.get("name"), channel_id: formData.get("channel_id"),
      time_rule: {
        time: formData.get("time"), timezone: formData.get("timezone"),
        weekdays, duration_sec: Number(formData.get("duration_sec")),
      },
      keywords, exclude: watchTextList(formData.get("exclude")),
      term_ids: termIds, language: formData.get("language"),
      enabled: formData.has("enabled"), notify: formData.has("notify"),
      quiet: start ? { start, end } : null, daily_limit: Number(formData.get("daily_limit")),
      cooldown_minutes: Number(formData.get("cooldown_minutes")),
      pre_seconds: Number(formData.get("pre_seconds")), post_seconds: Number(formData.get("post_seconds")),
      screenshots: Number(formData.get("screenshots")),
      llm_triage: formData.has("llm_triage"), filter_noise: formData.has("filter_noise"),
      auto_catchup: formData.get("auto_catchup") || "off",
    };
  });
}

async function renderWatchStorage() {
  const renderToken = appState.renderToken;
  const [settings, status] = await Promise.all([api("/api/watch/settings/storage"), api("/api/watch/status")]);
  if (renderToken !== appState.renderToken) return;
  const view = await mountPage("watch-storage");
  if (renderToken !== appState.renderToken) return;
  const capture = status.capture || {};
  const gaps = status.coverage_gaps || [];
  const activeChannels = Array.isArray(capture.channels) && capture.channels.length ? capture.channels : [];
  const captureEl = $("[data-field='capture']", view);
  setI18nUpdater(captureEl, () => {
    const captureText = activeChannels.length
      ? activeChannels.map(item => `${watchCaptureLabel(item.state)} ${item.channel_id || ""}`.trim()).join(" · ")
      : `${watchCaptureLabel(capture.state)} ${capture.channel_id || ""}`.trim();
    const limitText = status.max_concurrent_channels ? t("watchStorage.limitSuffix", { max: status.max_concurrent_channels }) : "";
    captureEl.textContent = `${captureText}${limitText}`;
  });
  setI18n($("[data-field='usage']", view), "watchStorage.usageLine", {
    cache: formatBytes(status.cache_bytes),
    evidence: formatBytes(status.evidence_bytes),
    lag: status.queue_lag_seconds,
  });
  if (status.runtime) {
    const runtime = $("[data-field='runtime']", view);
    runtime.hidden = false;
    setI18n(runtime, "watchStorage.runtimeLine", {
      engine: status.runtime.engine,
      device: status.runtime.device,
      language: status.runtime.language || "",
    });
  }
  if (gaps.length) {
    const box = $("[data-field='gaps']", view);
    const heading = setI18n(document.createElement("h3"), "watchStorage.gapsHeading");
    const list = document.createElement("ul");
    for (const gap of gaps) {
      const item = document.createElement("li");
      setI18nUpdater(item, () => {
        item.textContent = t("watchStorage.gapLine", {
          start: formatDateTime(gap.start_at),
          end: formatDateTime(gap.through),
          state: watchCaptureLabel(gap.state),
        });
      });
      list.append(item);
    }
    box.append(heading, list);
  }
  const form = $("#watch-storage-form");
  const numFields = ["cache_minutes", "cache_gib", "evidence_gib", "retention_days", "max_concurrent_channels"];
  for (const name of numFields) {
    if (form.elements[name]) form.elements[name].value = settings[name] ?? (name === "max_concurrent_channels" ? 2 : "");
  }
  if (form.elements.pause_on_other_recording) {
    form.elements.pause_on_other_recording.checked = settings.pause_on_other_recording !== false;
  }
  bindWatchForm(form, "/api/watch/settings/storage", true, data => {
    const body = Object.fromEntries(numFields.map(name => [name, Number(data.get(name))]));
    body.pause_on_other_recording = Boolean(form.elements.pause_on_other_recording?.checked);
    return body;
  });
}

async function renderWatchTerms() {
  const token = appState.renderToken;
  const [terms, channels] = await Promise.all([api("/api/watch/terms"), loadChannels()]);
  if (token !== appState.renderToken) return;
  const view = await mountPage("watch-terms");
  if (token !== appState.renderToken) return;
  const list = $("[data-field='terms']", view);
  if (!terms.length) showEmpty(list, "watchTerms.emptyTitle", "watchTerms.emptyDetail", true);
  for (const term of terms) {
    const node = cloneTemplate(view, "watch-term");
    setCol(node, "name", term.name);
    const chEl = $("[data-col='channel']", node);
    if (term.channel_id) chEl.textContent = channelName(term.channel_id);
    else setI18n(chEl, "watchTerms.global");
    setCol(node, "aliases", term.aliases.join(" / "));
    $("[data-watch-term]", node).dataset.watchTerm = idOf(term._id);
    list.append(node);
  }
  $("#watch-new-term").addEventListener("click", () => showWatchTerm(channels, null));
  $$("[data-watch-term]").forEach(button => button.addEventListener("click", () =>
    showWatchTerm(channels, terms.find(term => idOf(term._id) === button.dataset.watchTerm))));
}

function showWatchTerm(channels, term) {
  const titleKey = term ? "watchTerms.editTitle" : "watchTerms.createTitle";
  openModal(t(titleKey), `<form id="watch-term-form" class="form-grid">
    <label class="field"><span data-i18n="watchTerms.canonicalName">${esc(t("watchTerms.canonicalName"))}</span><input name="name" class="input" required maxlength="100" value="${esc(term?.name || "")}"></label>
    <label class="field"><span data-i18n="watchTerms.scopeChannel">${esc(t("watchTerms.scopeChannel"))}</span><select name="channel_id" class="select" ${term ? "disabled" : ""}>
      <option value="" data-i18n="watchTerms.global">${esc(t("watchTerms.global"))}</option>${channelOptions(channels, term?.channel_id, false)}</select></label>
    <label class="field wide"><span data-i18n="watchTerms.aliases">${esc(t("watchTerms.aliases"))}</span><textarea name="aliases" class="input">${esc((term?.aliases || []).join("\n"))}</textarea></label>
    <div class="modal-actions wide"><button class="button" type="submit" data-i18n="watchTerms.saveBtn">${esc(t("watchTerms.saveBtn"))}</button></div></form>`, false, { titleKey });
  bindWatchForm($("#watch-term-form"), term ? `/api/watch/terms/${idOf(term._id)}` : "/api/watch/terms", term,
    data => ({
      name: data.get("name"),
      channel_id: (term ? term.channel_id : data.get("channel_id")) || null,
      aliases: watchTextList(data.get("aliases")),
    }));
}

function bindWatchForm(form, path, existing, makeBody) {
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const submit = $("button[type=submit]", form);
    submit.disabled = true;
    try {
      await api(path, { method: existing ? "PUT" : "POST", body: makeBody(new FormData(form)) });
      closeModal();
      toast(t("common.saved"));
      await renderRoute();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      submit.disabled = false;
    }
  });
}
