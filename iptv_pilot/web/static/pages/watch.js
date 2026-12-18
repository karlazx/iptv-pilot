"use strict";

const watchReviewLabels = {
  pending: "待确认", confirmed: "已确认", unconfirmed: "未确认", unavailable: "暂无可用复核",
};
const watchNotificationLabels = {
  pending: "待处理", queued: "待发送", sent: "已发送", skipped: "未发送", failed: "发送失败", unknown: "发送结果未知",
};
const watchNotificationReasons = {
  disabled: "规则未开启提醒", quiet_hours: "静默时段", daily_limit: "已达到规则的每日额度",
  expired: "提醒已过期", email_unconfigured: "系统邮件未配置",
  email_rejected: "邮件服务器拒绝", delivery_interrupted: "邮件连接中断",
};
const watchCaptureLabels = {
  offline: "采集服务离线", idle: "无启用时段", starting: "正在接入直播",
  independent: "独立监测中", reuse_recording: "复用预约录制",
  recording_without_live_asr: "录像没有可用的实时转写",
  paused_recording_priority: "为录制让出资源", paused_maintenance: "维护暂停",
  paused_asr: "转写维护暂停", paused_asr_backlog: "转写积压暂停",
  paused_disk: "磁盘达到录制预留线", paused_cache_limit: "缓存已满",
  source_retry: "等待重连", source_unavailable: "当前无可用直播源",
  asr_queue_full: "关注转写队列已满", asr_gap: "关注转写失败或失效",
};
const watchEvidenceReasons = {
  evidence_capacity: "证据空间已满", media_unavailable: "没有可用媒体",
  screenshot_budget: "截图已达此时段额度", render_failed: "证据生成失败",
};
const watchWeekdays = ["一", "二", "三", "四", "五", "六", "日"];
const watchLanguages = { auto: "自动", zh: "中文", en: "英语", ja: "日语", ko: "韩语" };
const watchTextList = value => value.split(/[\n,，]+/).map(item => item.trim()).filter(Boolean);

const watchFilterState = { q: "", channel: "", review: "" };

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
  fillText(view, "intro", effectiveRulesView ? "设定关注频道和时段，进入时段后自动监测。" : "查看命中原文、提醒结果和可回看的证据。");
  $("[data-field='events-link']", view).classList.toggle("secondary", effectiveRulesView);
  $("[data-field='rules-link']", view).classList.toggle("secondary", !effectiveRulesView);
  $("[data-view='rules']", view).hidden = !effectiveRulesView;
  $("[data-view='events']", view).hidden = effectiveRulesView;
  if (effectiveRulesView) {
    const list = $("[data-field='rules']", view);
    if (!data.length) showEmpty(list, "暂无关注规则", "选择一个频道和时段，配置要查找的词。");
    for (const rule of data) {
      const node = cloneTemplate(view, "watch-rule");
      setCol(node, "name", rule.name);
      setCol(node, "channel", channelName(rule.channel_id));
      setCol(node, "time", `${rule.time_rule.time} · ${rule.time_rule.timezone}`);
      const state = setCol(node, "state", rule.enabled ? "已启用" : "已停用");
      state.classList.toggle("success", Boolean(rule.enabled));
      if (rule.stats) {
        const statsEl = $("[data-col='stats']", node);
        const parts = [];
        if (rule.stats.live_state) parts.push(`当前：${watchCaptureLabels[rule.stats.live_state] || rule.stats.live_state}`);
        const covMin = Math.round((rule.stats.coverage_seconds_24h || 0) / 60);
        const gapSec = Number(rule.stats.gap_seconds_24h || 0);
        parts.push(`近 24h 覆盖 ${covMin} 分钟 / 缺口 ${gapSec} 秒`);
        const hitCount = Number(rule.stats.recent_hits_24h || 0);
        parts.push(rule.stats.last_hit_at ? `命中 ${hitCount} 条（最近 ${formatDateTime(rule.stats.last_hit_at)}）` : `命中 ${hitCount} 条`);
        statsEl.textContent = parts.join(" · ");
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
    filterForm.elements.channel_id.innerHTML = '<option value="">全部频道</option>'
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
  if (!data.items.length) showEmpty(list, "暂无命中", "有符合规则的实时转写时会在这里显示。");
  for (const event of data.items) {
    const node = cloneTemplate(view, "watch-event");
    setCol(node, "term", event.term);
    setCol(node, "channel", channelName(event.channel_id));
    setCol(node, "time", formatDateTime(event.first_at));
    setCol(node, "review", watchContentLabel(event));
    setCol(node, "source", event.source === "independent" ? "独立监测" : "复用录制");
    setCol(node, "notice", watchNotificationLabels[event.notification_state]);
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
    back.textContent = "返回最新";
    pager.append(back);
  }
  if (data.next) {
    const older = document.createElement("a");
    older.className = "button small secondary";
    older.href = `#/watch?before=${encodeURIComponent(idOf(data.next))}`;
    older.textContent = "更早的命中";
    pager.append(older);
  }
  if (pager.childElementCount) list.append(pager);
  $$("[data-watch-event]").forEach(button => button.addEventListener("click", () =>
    showWatchEvent(button.dataset.watchEvent, token).catch(error => toast(error.message, "error"))));
  if (deepEvent) showWatchEvent(deepEvent, token, { autoEscalate: deepEscalate }).catch(error => toast(error.message, "error"));
}

function watchContentLabel(event) {
  return event.triage?.is_relevant === false ? "内容已过滤（噪声）"
    : event.triage?.state === "done" ? "内容已核验" : watchReviewLabels[event.review_state];
}
const watchTriageLabels = { done: "LLM 已核验", fallback: "语境摘录（LLM 降级）", disabled: "未启用核验", filtered_noise: "已过滤噪声" };
const watchCatchupLabels = { scheduled: "已预约整档回放追录", unavailable: "追录不可用" };

function watchIntelligenceHtml(event) {
  const program = event.epg_program || {};
  const triage = event.triage || {};
  const parts = [];
  if (program.title) {
    const range = program.start_time ? `（${formatTime(program.start_time)}–${program.end_time ? formatTime(program.end_time) : "…"}）` : "";
    parts.push(`<p class="meta-row"><span class="badge info">📺 所属节目</span>${esc(program.title)}${esc(range)}</p>`);
  }
  if (triage.headline || (triage.brief_points || []).length) {
    const points = (triage.brief_points || []).map(point => `<li>${esc(point)}</li>`).join("");
    parts.push(`<section class="detail-section"><h3>⚡ 快讯提炼${triage.category ? ` · ${esc(triage.category)}` : ""}</h3>${triage.headline ? `<p><strong>${esc(triage.headline)}</strong></p>` : ""}${points ? `<ol style="margin:8px 0 0;">${points}</ol>` : ""}<p class="meta-row" style="margin-top:8px;"><span class="badge">${esc(watchTriageLabels[triage.state] || triage.state || "")}</span>${triage.is_relevant === false ? '<span class="badge danger">LLM 判定为噪声，已过滤邮件并返还额度</span>' : ""}${triage.reason ? ` <span>${esc(triage.reason)}</span>` : ""}</p></section>`);
  } else if (triage.state) {
    parts.push(`<p class="meta-row"><span class="badge">${esc(watchTriageLabels[triage.state] || triage.state)}</span>${triage.is_relevant === false ? '<span class="badge danger">已过滤噪声并返还额度</span>' : ""}</p>`);
  }
  if(event.context_paragraphs?.length) {
    parts.push('<details class="detail-section"><summary>📖 前后报道语境</summary>' +
      event.context_paragraphs.map(p=>`<p><small>${esc(formatDateTime(p.start_time))}–${esc(formatTime(p.end_time))}</small><br>${esc(p.text)}</p>`).join("") + '</details>');
  } else if (event.context_text && event.context_text !== event.text) {
    parts.push(`<details class="detail-section"><summary>📖 原始语境（旧时间标记为 UTC）</summary><p style="white-space:pre-wrap;">${esc(event.context_text)}</p></details>`);
  }
  if (event.catchup_recording_id) {
    parts.push(`<p class="meta-row"><span class="badge success">${esc(watchCatchupLabels[event.catchup_state] || "已追录")}</span><a class="button small secondary" href="#/recordings?play=${encodeURIComponent(idOf(event.catchup_recording_id))}">查看追录任务</a></p>`);
  } else if (event.catchup_state === "unavailable") {
    parts.push(`<p class="meta-row"><span class="badge warning">${esc(watchCatchupLabels.unavailable)}</span><span>${esc(event.catchup_reason || "")}</span></p>`);
  }
  return parts.join("");
}

async function escalateWatchEvent(id, button) {
  if (button) button.disabled = true;
  try {
    const result = await api(`/api/watch/events/${encodeURIComponent(id)}/escalate-catchup`, { method: "POST" });
    if (result.unavailable) toast(`追录不可用：${result.reason}`, "error");
    else toast(result.deduplicated ? "该节目已在追录队列（幂等复用）" : "已预约播完后 30× 极速追录整档节目");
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
  const reason = event.media.state === "expired" ? "证据已过期"
    : watchEvidenceReasons[evidence.reason] || (event.media.state === "saving" ? "证据正在生成" : "暂无可用录像");
  const assistant = appState.extensionPages?.assistant
    ? `<a class="button secondary" href="#/assistant?watch_event=${encodeURIComponent(idOf(event._id))}">✦ 带着此语境问智能助手</a>` : "";
  openModal(event.term, `<div class="detail-stack">
    <p class="meta-row">${esc(channel)} · ${esc(formatDateTime(event.first_at))} · ${esc(watchContentLabel(event))}</p>
    <p>${esc(event.text)}</p>
    ${watchIntelligenceHtml(event)}
    <p class="meta-row">提醒 ${esc(watchNotificationLabels[event.notification_state])}
      ${esc(watchNotificationReasons[event.notification_reason] || "")}</p>
    ${evidence.start_at ? `<p class="meta-row">片段 ${esc(formatTime(evidence.start_at))} 至 ${esc(formatTime(evidence.end_at))}
      ${evidence.partial ? " · 部分时段缺失" : ""}</p>` : ""}
    ${screenshots.length ? `<div class="watch-screenshots">${screenshots.map((shot, index) =>
      `<button type="button" class="button secondary" data-watch-shot="${index}" title="定位到截图">
      <img src="${esc(shot.url)}" alt="关键截图 ${index + 1}" loading="lazy"></button>`).join("")}</div>` : ""}
    ${playback ? '<button class="button" id="watch-play" type="button">从命中位置回看</button>'
    : `<p class="meta-row">${esc(reason)} · 此处保留命中原文</p>`}
    ${showClip ? '<div class="video-shell" id="watch-video-shell" hidden><video id="watch-video" controls preload="metadata" playsinline></video></div>' : ""}
    <div class="button-row">${!event.catchup_recording_id && event.catchup_state !== "unavailable" ? `<button class="button" id="watch-escalate" type="button" title="播完后由 Catchup 30× 极速拉回整期节目并转写摘要">${event.triage?.is_relevant===false?"手动追录此已过滤片段所在节目":"⚡ 追录当期完整节目并摘要"}</button>` : ""}${assistant}</div>
    </div>`);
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
      player.addEventListener("loadedmetadata", seek, {once: true});
      player.src = event.media.url;
    } else if (player.readyState) {
      seek();
    }
  };
  $("#watch-play")?.addEventListener("click", () => play(event.media.offset));
  $$("[data-watch-shot]").forEach(button => button.addEventListener("click", () =>
    play(screenshots[Number(button.dataset.watchShot)].offset)));
}

function watchNumberField(label, name, value, min, max) {
  return `<label class="field"><span>${esc(label)}</span><input class="input" name="${esc(name)}" type="number" min="${min}" max="${max}" required value="${esc(String(value))}"></label>`;
}

async function showWatchRule(channels, rule, prefillTerm = "") {
  const token = appState.renderToken;
  const terms = await api("/api/watch/terms");
  if (token !== appState.renderToken) return;
  const initialKeywords = rule?.keywords || (prefillTerm ? [prefillTerm] : []);
  const schedule = rule?.time_rule || {};
  const language = rule?.language || "auto";
  openModal(rule ? "编辑关注规则" : "新建关注规则", `<form class="form-grid" id="watch-rule-form">
    <label class="field"><span>名称</span><input class="input" name="name" required maxlength="100" value="${esc(rule?.name || "")}"></label>
    <label class="field"><span>频道</span><select class="select" name="channel_id" required>${channelOptions(channels, rule?.channel_id, false)}</select></label>
    <fieldset class="wide"><legend>监测星期</legend><div class="button-row">${watchWeekdays.map((label, i) =>
      `<label><input name="weekdays" type="checkbox" value="${i}" ${(schedule.weekdays || [0, 1, 2, 3, 4, 5, 6]).includes(i) ? "checked" : ""}> 周${label}</label>`).join("")}</div></fieldset>
    <label class="field"><span>开始时间</span><input class="input" name="time" type="time" required value="${esc(schedule.time || "19:00")}"></label>
    ${watchNumberField("持续时长（秒）", "duration_sec", schedule.duration_sec ?? 3600, 60, 86400)}
    <label class="field"><span>时区</span><input class="input" name="timezone" required value="${esc(schedule.timezone || "Asia/Shanghai")}"></label>
    <label class="field"><span>独立监测识别语言</span><select class="select" name="language">${Object.entries(watchLanguages).map(([value, text]) =>
      `<option value="${value}" ${value === language ? "selected" : ""}>${text}</option>`).join("")}</select></label>
    <label class="field wide"><span>命中词（逗号或换行分隔）</span><textarea class="input" name="keywords">${esc(initialKeywords.join("\n"))}</textarea></label>
    <label class="field wide"><span>词表词条（可多选）</span><select class="select" name="term_ids" multiple></select></label>
    <label class="field wide"><span>排除词（逗号或换行分隔）</span><textarea class="input" name="exclude">${esc((rule?.exclude || []).join("\n"))}</textarea></label>
    <details class="wide"><summary>提醒与证据</summary><div class="form-grid">
      <label><input name="notify" type="checkbox" ${rule?.notify ? "checked" : ""}> 邮件提醒</label>
      ${watchNumberField("每日提醒额度", "daily_limit", rule?.daily_limit ?? 3, 1, 100)}
      <label class="field"><span>静默开始</span><input class="input" name="quiet_start" type="time" value="${esc(rule?.quiet?.start || "")}"></label>
      <label class="field"><span>静默结束</span><input class="input" name="quiet_end" type="time" value="${esc(rule?.quiet?.end || "")}"></label>
      ${watchNumberField("合并窗口（分钟）", "cooldown_minutes", rule?.cooldown_minutes ?? 15, 1, 1440)}
      ${watchNumberField("命中前留存（秒）", "pre_seconds", rule?.pre_seconds ?? 30, 0, 300)}
      ${watchNumberField("命中后留存（秒）", "post_seconds", rule?.post_seconds ?? 60, 0, 300)}
      ${watchNumberField("每条命中的截图上限", "screenshots", rule?.screenshots ?? 2, 0, 5)}
      <label class="check wide"><input name="llm_triage" type="checkbox" ${rule?.llm_triage !== false ? "checked" : ""}> LLM 误报过滤与快讯提炼（异常时自动降级为语境摘录，绝不漏报）</label>
      <label class="check wide"><input name="filter_noise" type="checkbox" ${rule?.filter_noise !== false ? "checked" : ""}> 判定为广告/同音误报时不发邮件并返还当日额度（事件仍保留可复查）</label>
      <label class="field wide"><span>整档节目自动追录</span><select class="select" name="auto_catchup">
        <option value="off" ${(rule?.auto_catchup || "off") === "off" ? "selected" : ""}>关闭</option>
        <option value="relevant_only" ${rule?.auto_catchup === "relevant_only" ? "selected" : ""}>仅 LLM 成功判定相关时（模型未启或异常时仅手动追录）</option>
        <option value="always" ${rule?.auto_catchup === "always" ? "selected" : ""}>每次命中都追录当期节目（不受邮件过滤影响）</option>
      </select></label>
      <p class="form-hint wide">「仅 LLM 成功判定相关时」须开启 LLM 判定且判定明确相关；「每次命中都追录」独立于邮件过滤。播完约 2 分钟由 Catchup 30× 拉回整期节目，同档仅拉一次，需频道已配置可用回放源。</p>
    </div></details>
    <label><input name="enabled" type="checkbox" ${rule?.enabled ? "checked" : ""}> 启用关注</label>
    <div class="modal-actions wide"><button class="button" type="submit">保存规则</button></div>
  </form>`, true);
  const form = $("#watch-rule-form");
  const syncTerms = selected => {
    form.elements.term_ids.innerHTML = terms
      .filter(term => !term.channel_id || term.channel_id === form.elements.channel_id.value)
      .map(term => `<option value="${esc(idOf(term._id))}" ${selected.includes(idOf(term._id)) ? "selected" : ""}>${esc(term.name)}</option>`).join("");
  };
  syncTerms(rule?.term_ids || []);
  form.elements.channel_id.addEventListener("change", () => syncTerms([...form.elements.term_ids.selectedOptions].map(option => option.value)));
  bindWatchForm(form, rule ? `/api/watch/rules/${idOf(rule._id)}` : "/api/watch/rules", rule, formData => {
    const start = formData.get("quiet_start"), end = formData.get("quiet_end");
    if (Boolean(start) !== Boolean(end)) throw new Error("请填写完整静默时段");
    const weekdays = formData.getAll("weekdays").map(Number);
    const keywords = watchTextList(formData.get("keywords"));
    const termIds = formData.getAll("term_ids");
    if (!weekdays.length) throw new Error("请至少选择一个监测星期");
    if (!keywords.length && !termIds.length) throw new Error("请填写命中词或选择词条");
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
  const captureText = activeChannels.length
    ? activeChannels.map(item => `${watchCaptureLabels[item.state] || item.state} ${item.channel_id || ""}`.trim()).join(" · ")
    : `${watchCaptureLabels[capture.state] || capture.state} ${capture.channel_id || ""}`.trim();
  const limitText = status.max_concurrent_channels ? `（上限 ${status.max_concurrent_channels} 路）` : "";
  fillText(view, "capture", `${captureText}${limitText}`);
  fillText(view, "usage", `缓存 ${formatBytes(status.cache_bytes)} · 证据 ${formatBytes(status.evidence_bytes)} · 转写积压 ${status.queue_lag_seconds} 秒`);
  if (status.runtime) {
    const runtime = $("[data-field='runtime']", view);
    runtime.hidden = false;
    runtime.textContent = `转写 ${status.runtime.engine} · ${status.runtime.device} · ${status.runtime.language || ""}`;
  }
  if (gaps.length) {
    const box = $("[data-field='gaps']", view);
    const heading = document.createElement("h3");
    heading.textContent = "最近覆盖缺口";
    const list = document.createElement("ul");
    for (const gap of gaps) {
      const item = document.createElement("li");
      item.textContent = `${formatDateTime(gap.start_at)} 至 ${formatDateTime(gap.through)} · ${watchCaptureLabels[gap.state] || gap.state}`;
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
  if (!terms.length) showEmpty(list, "暂无词条", "添加名称和常用别名，再到关注规则选择词条。");
  for (const term of terms) {
    const node = cloneTemplate(view, "watch-term");
    setCol(node, "name", term.name);
    setCol(node, "channel", term.channel_id ? channelName(term.channel_id) : "全局");
    setCol(node, "aliases", term.aliases.join("、"));
    $("[data-watch-term]", node).dataset.watchTerm = idOf(term._id);
    list.append(node);
  }
  $("#watch-new-term").addEventListener("click", () => showWatchTerm(channels, null));
  $$("[data-watch-term]").forEach(button => button.addEventListener("click", () =>
    showWatchTerm(channels, terms.find(term => idOf(term._id) === button.dataset.watchTerm))));
}

function showWatchTerm(channels, term) {
  openModal(term ? "编辑词条" : "新增词条", `<form id="watch-term-form" class="form-grid">
    <label class="field"><span>规范词</span><input name="name" class="input" required maxlength="100" value="${esc(term?.name || "")}"></label>
    <label class="field"><span>适用频道</span><select name="channel_id" class="select" ${term ? "disabled" : ""}>
      <option value="">全局</option>${channelOptions(channels, term?.channel_id, false)}</select></label>
    <label class="field wide"><span>别名（逗号或换行分隔）</span><textarea name="aliases" class="input">${esc((term?.aliases || []).join("\n"))}</textarea></label>
    <div class="modal-actions wide"><button class="button" type="submit">保存词条</button></div></form>`);
  bindWatchForm($("#watch-term-form"), term ? `/api/watch/terms/${idOf(term._id)}` : "/api/watch/terms", term,
    data => ({name: data.get("name"), channel_id: (term ? term.channel_id : data.get("channel_id")) || null,
      aliases: watchTextList(data.get("aliases"))}));
}

function bindWatchForm(form, path, existing, makeBody) {
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const submit = $("button[type=submit]", form);
    submit.disabled = true;
    try {
      await api(path, {method: existing ? "PUT" : "POST", body: makeBody(new FormData(form))});
      closeModal();
      toast("已保存");
      await renderRoute();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      submit.disabled = false;
    }
  });
}
