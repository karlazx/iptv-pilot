"use strict";

function markBadge(text, tone, title) {
  const badge = document.createElement("span");
  badge.className = `badge ${tone}`.trim();
  badge.textContent = text;
  if (title) badge.title = title;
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
    $("#recording-count").textContent = `${rows.length} 条`;
    const liveBadge = $("#recording-live");
    liveBadge.textContent = running ? `录制中 ${running}` : "";
    liveBadge.style.display = running ? "" : "none";
    const body = $("#recording-body");
    body.replaceChildren();
    if (!rows.length) {
      const holder = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 5;
      holder.append(cell);
      body.append(holder);
      showEmpty(cell, "暂无记录", "当前筛选条件下没有录制。");
      return;
    }
    for (const row of rows) {
      const saved = Boolean(bookmarkFor("recording", row._id));
      const playable = Boolean(row.file_path) && !["queued", "recording", "failed"].includes(row.status);
      const node = cloneTemplate(view, "recording-row");
      setCol(node, "title", row.program_title);
      setCol(node, "meta", `${row.channel_id}${row.capture_mode === "catchup" ? " · 回放极速采集" : ""}${row.manual ? " · 手工" : ""}${row.epg_time_suspect ? " · EPG时间存疑" : ""}`);
      setCol(node, "time", formatDateTime(row.start_time));
      const status = $("[data-col='status']", node);
      if (row.capture_mode === "catchup") {
        const stats = row.catchup_stats;
        const prog = row.catchup_progress;
        const tip = stats
          ? `回放采集完成：${stats.segments_ok}/${stats.segments_total} 片 · ${stats.speed_mbps} MB/s · ${stats.realtime_x}x`
          : (prog ? `回放下载进度：${prog.downloaded_segments}/${prog.total_segments} 片` : "回放极速采集模式");
        status.append(markBadge("回放", "info", tip), " ");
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
        const reasons = [];
        if (headMiss > 5) reasons.push(`开录晚约 ${headMiss} 秒`);
        if (partsCount > 1) reasons.push(`中途断流分段（共 ${partsCount} 段）`);
        else if (row.capture_state === "partial" && !reasons.length) reasons.push("中途断流，仅保留部分片段");
        if (covRatio != null) reasons.push(`内容覆盖约 ${Math.round(covRatio * 100)}%`);
        if (missSec != null && missSec > 0) reasons.push(`估算缺口 ${Math.round(missSec)} 秒`);
        const label = minorSplit ? "有切段" : "不完整";
        const tone = minorSplit ? "warning" : "danger";
        const tip = reasons.length ? `录制${label}：${reasons.join("；")}，请查看详情` : `录制${label}，请查看详情`;
        status.append(markBadge(label, tone, tip), " ");
      }
      if (row.media_state === "purged") status.append(markBadge("视频已回收", "warning", "本地视频已按保留策略回收，转写与摘要永久保留；7 天内可在线回放"), " ");
      if (row.encode_status === "done") status.append(markBadge("已压缩", "success", `${formatBytes(row.original_size_bytes)} → ${formatBytes(row.encoded_size_bytes)}`), " ");
      else if (row.encode_status === "failed") status.append(markBadge("压缩失败", "danger", "转码失败，仍保留原始 TS"), " ");
      else if (row.encode_status === "encoding") status.append(markBadge("转码中", ""), " ");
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
    openPlayer(deepPlay, row?.program_title || "录像", deepT);
  }
}

function badgeNode(status) {
  const [label, tone] = statusMeta[status] || [status || "未知", ""];
  const node = document.createElement("span");
  node.className = `badge ${tone}`.trim();
  node.textContent = label;
  return node;
}
