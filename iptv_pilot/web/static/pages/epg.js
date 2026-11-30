"use strict";

async function renderEpg() {
  const channels = await loadChannels();
  const preferredChannel = channels.find(item => item.channel_id === "CCTV-1")?.channel_id || channels[0]?.channel_id;
  if (!appState.channelSelectionInitialized) {
    appState.selectedChannel = preferredChannel;
    appState.channelSelectionInitialized = true;
  } else if (appState.selectedChannel && !channels.some(item => item.channel_id === appState.selectedChannel)) {
    appState.selectedChannel = null;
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
  $("#epg-date").value = localDateValue();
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
      setCol(item, "source", `当前优选 · ${channel.source || "聚合线路"}`);
      list.append(item);
    }
  }
  const loadProgramme = async () => {
    const channel = appState.selectedChannel;
    const date = $("#epg-date").value;
    const watchButton = $("#watch-selected-channel");
    watchButton.hidden = !channel;
    if (!channel) {
      $("#epg-panel-title").textContent = "全部频道";
      $("#epg-count").textContent = "搜索模式";
      showEmpty($("#epg-results"), "已选择全部频道", "输入关键词可搜索全部频道；选择左侧频道则只查看或搜索该频道。");
      return;
    }
    $("#epg-results").replaceChildren();
    const loading = document.createElement("div");
    loading.className = "page-loading";
    loading.innerHTML = '<span class="spinner"></span>';
    $("#epg-results").append(loading);
    const rows = await api(`/api/epg?channel=${encodeURIComponent(channel)}&date=${encodeURIComponent(date)}`);
    renderProgramRows(rows, $("#epg-results"), false);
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
  $("#watch-selected-channel").addEventListener("click", () => openLivePlayer(appState.selectedChannel, channelName(appState.selectedChannel)));
  $("#epg-search-button").addEventListener("click", () => searchEpg(loadProgramme));
  $("#epg-search").addEventListener("keydown", event => { if (event.key === "Enter") searchEpg(loadProgramme); });
  $("#epg-search").addEventListener("input", event => {
    if (!event.currentTarget.value.trim()) loadProgramme().catch(renderError);
  });
  await loadProgramme();
}

function renderProgramRows(rows, target, searchMode) {
  if (!rows.length) {
    showEmpty(target, "暂无节目", searchMode ? "没有找到匹配的节目。" : "该频道当天暂无 EPG 数据。");
    return;
  }
  const now = Date.now();
  const view = $("#view");
  target.replaceChildren();
  rows.forEach((row, index) => {
    const current = new Date(row.start_time).getTime() <= now && new Date(row.end_time).getTime() > now;
    const node = cloneTemplate(view, "program-row");
    node.querySelector(".program-row").classList.toggle("now", current);
    setCol(node, "time", formatTime(row.start_time));
    setCol(node, "title", row.title);
    setCol(node, "detail", searchMode ? `${row.channel_id} · ${formatDateTime(row.start_time)}` : shorten(row.description, 110));
    $("[data-subscribe-program]", node).dataset.subscribeProgram = String(index);
    target.append(node);
  });
  target.onclick = event => {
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
  renderProgramRows(rows, $("#epg-results"), true);
}
