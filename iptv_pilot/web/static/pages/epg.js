"use strict";

function buildQuickDates(selectedDate) {
  const today = new Date();
  const labels = ["今天", "昨天", "前天"];
  const items = [];
  for (let offset = 0; offset < 7; offset += 1) {
    const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() - offset);
    const value = localDateValue(d);
    const label = labels[offset] || `${d.getMonth() + 1}/${d.getDate()}`;
    items.push({ value, label, active: value === selectedDate });
  }
  return items;
}

async function renderEpg() {
  const params = hashQuery();
  const deepQ = params.get("q");
  const deepChannel = params.get("channel");
  const deepDate = params.get("date");
  if (deepQ || deepChannel || deepDate) consumeHashParams(["q", "channel", "date"]);
  const channels = await loadChannels();
  const preferredChannel = channels.find(item => item.channel_id === "CCTV-1")?.channel_id || channels[0]?.channel_id;
  if (!appState.channelSelectionInitialized) {
    appState.selectedChannel = preferredChannel;
    appState.channelSelectionInitialized = true;
  } else if (appState.selectedChannel && !channels.some(item => item.channel_id === appState.selectedChannel)) {
    appState.selectedChannel = null;
  }
  if (deepChannel && channels.some(item => item.channel_id === deepChannel)) {
    appState.selectedChannel = deepChannel;
    appState.channelSelectionInitialized = true;
  } else if (deepQ) {
    appState.selectedChannel = null;
    appState.channelSelectionInitialized = true;
  }
  const selected = appState.selectedChannel;
  const groups = Object.groupBy ? Object.groupBy(channels, channelCategory) : channels.reduce((all, item) => {
    const key = channelCategory(item); (all[key] ||= []).push(item); return all;
  }, {});
  const orderedGroups = ["央视频道", "卫视频道", "国际频道", "地方与其他"]
    .concat(Object.keys(groups).filter(group => !["央视频道", "卫视频道", "国际频道", "地方与其他"].includes(group)))
    .filter(group => groups[group])
    .map(group => [group, groups[group]]);
  const view = await mountPage("epg");
  const initialDate = /^\d{4}-\d{2}-\d{2}$/.test(deepDate || "") ? deepDate : localDateValue();
  $("#epg-date").value = initialDate;
  const syncDatePills = currentDate => {
    const container = $("#epg-date-pills");
    if (!container) return;
    container.replaceChildren();
    for (const item of buildQuickDates(currentDate)) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `button small ${item.active ? "" : "ghost"}`.trim();
      btn.dataset.quickDate = item.value;
      btn.textContent = item.label;
      container.append(btn);
    }
  };
  syncDatePills(initialDate);
  fillText(view, "channel-count", `${channels.length} 个`);
  const list = $("#channel-list");
  $("[data-all-channels]", list).classList.toggle("active", selected === null);
  for (const [group, rows] of orderedGroups) {
    const label = cloneTemplate(view, "channel-label");
    setCol(label, "label", group);
    list.append(label);
    for (const channel of rows) {
      const item = cloneTemplate(view, "channel-item");
      const button = $("[data-channel]", item);
      button.dataset.channel = channel.channel_id;
      button.classList.toggle("active", channel.channel_id === selected);
      setCol(item, "logo", channelMonogram(channel));
      setCol(item, "name", channel.name || channel.channel_id);
      const catchup = channel.catchup;
      const catchupTag = catchup?.enabled
        ? (catchup.health === "auth_expired" ? " · 回放失效" : ` · ${catchup.days || 7}天回放`)
        : "";
      setCol(item, "source", `${channel.source || "聚合线路"}${catchupTag}`);
      list.append(item);
    }
  }
  const loadProgramme = async () => {
    const channel = appState.selectedChannel;
    const date = $("#epg-date").value;
    syncDatePills(date);
    const watchButton = $("#watch-selected-channel");
    watchButton.hidden = !channel;
    if (!channel) {
      $("#epg-panel-title").textContent = "全部频道";
      $("#epg-count").textContent = "搜索模式";
      showEmpty($("#epg-results"), "已选择全部频道", "输入关键词可搜索全部频道；选择左侧频道则只查看或搜索该频道。");
      return;
    }
    $("#epg-results").replaceChildren();
    const loadingNode = document.createElement("div");
    loadingNode.className = "page-loading";
    loadingNode.innerHTML = '<span class="spinner"></span>';
    $("#epg-results").append(loadingNode);
    const rows = await api(`/api/epg?channel=${encodeURIComponent(channel)}&date=${encodeURIComponent(date)}`);
    renderProgramRows(rows, $("#epg-results"), false, loadProgramme);
    $("#epg-count").textContent = `${rows.length} 条`;
    $("#epg-panel-title").textContent = channels.find(item => item.channel_id === channel)?.name || channel;
  };
  const refreshProgramme = () => $("#epg-search").value.trim() ? searchEpg(loadProgramme) : loadProgramme();
  $("#channel-list").addEventListener("click", event => {
    const button = event.target.closest("[data-channel], [data-all-channels]");
    if (!button) return;
    appState.selectedChannel = button.hasAttribute("data-all-channels") ? null : button.dataset.channel;
    $$(".channel-item").forEach(item => item.classList.toggle("active", item === button));
    refreshProgramme().catch(renderError);
  });
  $("#epg-date").addEventListener("change", () => refreshProgramme().catch(renderError));
  $("#epg-date-pills").addEventListener("click", event => {
    const pill = event.target.closest("[data-quick-date]");
    if (!pill) return;
    $("#epg-date").value = pill.dataset.quickDate;
    $("#epg-search").value = "";
    loadProgramme().catch(renderError);
  });
  $("#custom-catchup-btn").addEventListener("click", () => openCustomCatchupModal(channels, appState.selectedChannel));
  $("#watch-selected-channel").addEventListener("click", () => openLivePlayer(appState.selectedChannel, channelName(appState.selectedChannel)));
  $("#epg-search-button").addEventListener("click", () => searchEpg(loadProgramme));
  $("#epg-search").addEventListener("keydown", event => { if (event.key === "Enter") searchEpg(loadProgramme); });
  $("#epg-search").addEventListener("input", event => {
    if (!event.currentTarget.value.trim()) loadProgramme().catch(renderError);
  });
  if (deepQ) {
    $("#epg-search").value = deepQ;
    await searchEpg(loadProgramme);
  } else {
    await loadProgramme();
  }
}

function makeEpgActionButton(className, label, attrs = {}) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  btn.textContent = label;
  for (const [k, v] of Object.entries(attrs)) btn.dataset[k] = String(v);
  return btn;
}

function renderProgramRows(rows, target, searchMode, reloadFn = null) {
  if (!rows.length) {
    showEmpty(target, "暂无节目", searchMode ? "没有找到匹配的节目。" : "该频道当天暂无 EPG 数据。");
    return;
  }
  const now = Date.now();
  const view = $("#view");
  target.replaceChildren();
  rows.forEach((row, index) => {
    const startMs = new Date(row.start_time).getTime();
    const endMs = new Date(row.end_time).getTime();
    const current = startMs <= now && endMs > now;
    const node = cloneTemplate(view, "program-row");
    node.querySelector(".program-row").classList.toggle("now", current);
    setCol(node, "time", formatTime(row.start_time));
    setCol(node, "title", row.title);
    setCol(node, "detail", searchMode ? `${row.channel_id} · ${formatDateTime(row.start_time)}` : shorten(row.description, 110));
    const actions = $("[data-col='actions']", node);
    const subBtn = $("[data-subscribe-program]", actions);
    subBtn.dataset.subscribeProgram = String(index);

    if (row.has_summary && row.summary_id) {
      actions.prepend(makeEpgActionButton("button small", "查看摘要", { openSummary: row.summary_id }));
    } else if (row.recording_id && row.recording_status !== "failed") {
      const statusText = (statusMeta[row.recording_status]?.[0]) || "已入队";
      actions.prepend(makeEpgActionButton("button small secondary", `查看录制 (${statusText})`, { openRecording: row.recording_id }));
    }

    if (row.catchup_available) {
      if (!row.recording_id || row.recording_status === "failed") {
        actions.prepend(makeEpgActionButton("button small", "⚡ 秒下摘要", { catchupRecord: index }));
      }
      actions.prepend(makeEpgActionButton("button small secondary", "▶ 在线回看", { catchupPlay: index }));
    }

    target.append(node);
  });
  target.onclick = async event => {
    const playBtn = event.target.closest("[data-catchup-play]");
    if (playBtn) {
      const row = rows[Number(playBtn.dataset.catchupPlay)];
      return openCatchupPlayer(row.channel_id || appState.selectedChannel, row.start_time, row.end_time, row.title);
    }
    const recBtn = event.target.closest("[data-catchup-record]");
    if (recBtn) {
      const row = rows[Number(recBtn.dataset.catchupRecord)];
      const created = await enqueueCatchupRecording(
        row.channel_id || appState.selectedChannel,
        row.start_time,
        row.end_time,
        row.title,
        recBtn,
      );
      if (created && reloadFn) reloadFn().catch(() => {});
      return;
    }
    const summaryBtn = event.target.closest("[data-open-summary]");
    if (summaryBtn) return openSummaryDetail(summaryBtn.dataset.openSummary);
    const openRecBtn = event.target.closest("[data-open-recording]");
    if (openRecBtn) return openRecordingDetail(openRecBtn.dataset.openRecording);
    const button = event.target.closest("[data-subscribe-program]");
    if (!button) return;
    const row = rows[Number(button.dataset.subscribeProgram)];
    openSubscriptionForm(null, { name: row.title, keyword: row.title, channel_id: row.channel_id || appState.selectedChannel });
  };
}

async function searchEpg(restore) {
  const query = $("#epg-search").value.trim();
  if (!query) return restore();
  $("#epg-results").replaceChildren();
  const channel = appState.selectedChannel;
  const scope = channel ? `&channel=${encodeURIComponent(channel)}` : "";
  const rows = await api(`/api/epg/search?q=${encodeURIComponent(query)}${scope}&limit=100`);
  $("#watch-selected-channel").hidden = !channel;
  $("#epg-panel-title").textContent = `${channel ? channelName(channel) : "全部频道"} · 搜索：${query}`;
  $("#epg-count").textContent = `${rows.length} 条`;
  renderProgramRows(rows, $("#epg-results"), true, () => searchEpg(restore));
}
