"use strict";

function markBadge(key, params, tone, tipKey, tipParams) {
  const badge = document.createElement("span");
  badge.className = `badge ${tone}`.trim();
  setI18n(badge, key, params);
  if (tipKey) setI18nAttr(badge, "title", tipKey, tipParams);
  return badge;
}

async function renderRecordings() {
  const viewToken = appState.renderToken;
  const params = hashQuery();
  const deepPlay = params.get("play");
  const deepT = Number(params.get("t")) || 0;
  if (deepPlay) consumeHashParams(["play", "t"]);
  const [page, channels] = await Promise.all([loadLibrary("recordings"), loadChannels()]);
  if (viewToken !== appState.renderToken) return;
  const recordings = page.items;
  const renderToken = appState.renderToken;
  const view = await mountPage("recordings");
  if (viewToken !== appState.renderToken) return;
  fillLibraryForm("recordings", page);
  const renderRows = () => {
    const filter = listState("recordings").status;
    const rows = recordings.filter(row => !filter || row.status === filter);
    const running = recordings.filter(row => row.status === "recording").length;
    setI18n($("#recording-count"), "common.countItems", { count: rows.length });
    const liveBadge = $("#recording-live");
    if (running) setI18n(liveBadge, "recordings.liveCount", { count: running });
    else { liveBadge.removeAttribute("data-i18n"); liveBadge.textContent = ""; }
    liveBadge.style.display = running ? "" : "none";
    const body = $("#recording-body");
    body.replaceChildren();
    if (!rows.length) {
      const holder = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 5;
      holder.append(cell);
      body.append(holder);
      showEmpty(cell, "recordings.emptyTitle", "recordings.emptyDetail", true);
      return;
    }
    for (const row of rows) {
      const saved = Boolean(bookmarkFor("recording", row._id));
      const playable = Boolean(row.file_path) && !["queued", "recording", "failed"].includes(row.status);
      const node = cloneTemplate(view, "recording-row");
      setCol(node, "title", row.program_title);
      const metaEl = $("[data-col='meta']", node);
      setI18nUpdater(metaEl, () => {
        metaEl.textContent = `${row.channel_id}${row.capture_mode === "catchup" ? t("recordings.metaCatchup") : ""}${row.manual ? t("recordings.metaManual") : ""}${row.epg_time_suspect ? t("recordings.metaEpgSuspect") : ""}`;
      });
      setDateNode($("[data-col='time']", node), row.start_time);
      const status = $("[data-col='status']", node);
      if (row.capture_mode === "catchup") {
        const stats = row.catchup_stats;
        const prog = row.catchup_progress;
        const tipKey = stats ? "recordings.tipCatchupDone" : (prog ? "recordings.tipCatchupProgress" : "recordings.tipCatchupMode");
        const tipParams = stats
          ? { ok: stats.segments_ok, total: stats.segments_total, speed: stats.speed_mbps, ratio: stats.realtime_x }
          : (prog ? { done: prog.downloaded_segments, total: prog.total_segments } : null);
        status.append(markBadge("recordings.badgeCatchup", null, "info", tipKey, tipParams), " ");
      }
      if (row.partial) {
        const partsCount = Number(row.parts_count || (Array.isArray(row.recording_parts) ? row.recording_parts.length : 0));
        const headMiss = Number(row.missing_head_seconds || 0);
        const covRatio = row.coverage_ratio == null ? null : Number(row.coverage_ratio);
        const missSec = row.missing_seconds == null ? null : Number(row.missing_seconds);
        const minorSplit = (
          partsCount > 1
          && headMiss <= 5
          && covRatio != null
          && covRatio >= 0.95
          && (missSec == null || missSec <= 60)
        );
        const labelKey = minorSplit ? "recordings.labelSplit" : "recordings.labelPartial";
        const tone = minorSplit ? "warning" : "danger";
        const b = markBadge(labelKey, null, tone);
        setI18nUpdater(b, () => {
          const reasons = [];
          if (headMiss > 5) reasons.push(t("recordings.reasonLateHead", { sec: headMiss }));
          if (partsCount > 1) reasons.push(t("recordings.reasonSplitParts", { count: partsCount }));
          else if (row.capture_state === "partial" && !reasons.length) reasons.push(t("recordings.reasonPartialGeneric"));
          if (covRatio != null) reasons.push(t("recordings.reasonCoverage", { pct: Math.round(covRatio * 100) }));
          if (missSec != null && missSec > 0) reasons.push(t("recordings.reasonGap", { sec: Math.round(missSec) }));
          const label = t(labelKey);
          b.title = reasons.length
            ? t("recordings.tipPartialReasons", { label, reasons: reasons.join("; ") })
            : t("recordings.tipPartialPlain", { label });
        });
        status.append(b, " ");
      }
      if (row.media_state === "purged") {
        status.append(markBadge("recordings.badgePurged", null, "warning", "recordings.tipPurged"), " ");
      }
      if (row.encode_status === "done") {
        const b = markBadge("recordings.badgeEncoded", null, "success");
        b.title = `${formatBytes(row.original_size_bytes)} → ${formatBytes(row.encoded_size_bytes)}`;
        status.append(b, " ");
      } else if (row.encode_status === "failed") {
        status.append(markBadge("recordings.badgeEncodeFailed", null, "danger", "recordings.tipEncodeFailed"), " ");
      } else if (row.encode_status === "encoding") {
        status.append(markBadge("recordings.badgeEncoding", null, ""), " ");
      }
      status.append(badgeNode(row.status));
      setCol(node, "size", formatBytes(row.size_bytes));
      const watch = $("[data-watch-channel]", node);
      watch.dataset.watchChannel = row.channel_id;
      $("[data-recording-detail]", node).dataset.recordingDetail = row._id;
      const play = $("[data-play]", node);
      if (playable) {
        play.hidden = false;
        play.dataset.play = row._id;
        play.dataset.title = row.program_title || "";
      }
      const bookmark = $("[data-bookmark-recording]", node);
      bookmark.dataset.bookmarkRecording = row._id;
      bookmark.textContent = saved ? "♥" : "♡";
      body.append(node);
    }
  };
  const scheduleRefresh = () => {
    clearTimeout(appState.recordingRefreshTimer);
    const active = recordings.some(row => ["recording", "queued", "completed", "asr_processing", "asr_done", "summarizing"].includes(row.status));
    if (!active) return;
    appState.recordingRefreshTimer = setTimeout(async () => {
      if (appState.renderToken !== renderToken) return;
      try {
        const ids = recordings.filter(row => ["queued", "recording", "completed", "asr_processing", "asr_done", "summarizing"].includes(row.status) || ["pending", "encoding"].includes(row.encode_status)).map(row => row._id);
        const latest = await api("/api/recordings/status", { method: "POST", body: { ids } });
        if (appState.renderToken !== renderToken) return;
        const updates = new Map(latest.map(row => [row._id, row]));
        for (let index = 0; index < recordings.length; index += 1) if (updates.has(recordings[index]._id)) recordings[index] = { ...recordings[index], ...updates.get(recordings[index]._id) };
        renderRows();
        scheduleRefresh();
      } catch (_error) {
        scheduleRefresh();
      }
    }, 10000);
  };
  renderRows();
  scheduleRefresh();
  bindLibrary("recordings", page);
  $("#manual-recording").addEventListener("click", () => openManualRecording(channels));
  $("#recording-body").addEventListener("click", async event => {
    const watch = event.target.closest("[data-watch-channel]");
    const detail = event.target.closest("[data-recording-detail]");
    const play = event.target.closest("[data-play]");
    const bookmark = event.target.closest("[data-bookmark-recording]");
    if (watch) return openLivePlayer(watch.dataset.watchChannel, channelName(watch.dataset.watchChannel));
    if (detail) return openRecordingDetail(detail.dataset.recordingDetail);
    if (play) return openPlayer(play.dataset.play, play.dataset.title);
    if (bookmark) {
      try { await toggleBookmark("recording", bookmark.dataset.bookmarkRecording); renderRoute(); }
      catch (error) { toast(error.message, "error"); }
    }
  });
  if (deepPlay) {
    const row = recordings.find(item => item._id === deepPlay);
    openPlayer(deepPlay, row?.program_title || t("recordings.defaultTitle"), deepT);
  }
}

function badgeNode(status) {
  const meta = statusMeta[status];
  const node = document.createElement("span");
  node.className = `badge ${meta?.[1] || ""}`.trim();
  if (meta) setI18n(node, meta[0]);
  else if (status) node.textContent = status;
  else setI18n(node, "common.unknown");
  return node;
}
