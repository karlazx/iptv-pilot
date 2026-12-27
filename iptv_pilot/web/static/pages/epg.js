"use strict";

function buildQuickDates(selectedDate) {
  const today = new Date();
  const labelKeys = ["epg.today", "epg.yesterday", "epg.twoDaysAgo"];
  const items = [];
  for (let offset = 0; offset < 7; offset += 1) {
    const d = new Date(today.getFullYear(), today.getMonth(), today.getDate() - offset);
    const value = localDateValue(d);
    const labelKey = labelKeys[offset] || null;
    const label = labelKey ? t(labelKey) : `${d.getMonth() + 1}/${d.getDate()}`;
    items.push({ value, label, labelKey, active: value === selectedDate });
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
  const orderedKeys = ["央视频道", "卫视频道", "国际频道", "地方与其他"];
  const orderedGroups = orderedKeys
    .concat(Object.keys(groups).filter(group => !orderedKeys.includes(group)))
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
      if (item.labelKey) setI18n(btn, item.labelKey);
      else btn.textContent = item.label;
      container.append(btn);
    }
  };
  syncDatePills(initialDate);
  setI18n($("[data-field='channel-count']", view), "common.countChannels", { count: channels.length });
  const list = $("#channel-list");
  $("[data-all-channels]", list).classList.toggle("active", selected === null);
  for (const [group, rows] of orderedGroups) {
    const label = cloneTemplate(view, "channel-label");
    const labelEl = $("[data-col='label']", label);
    setI18nUpdater(labelEl, () => { labelEl.textContent = window.IPTVI18n.translateCategory(group); });
    list.append(label);
    for (const channel of rows) {
      const item = cloneTemplate(view, "channel-item");
      const button = $("[data-channel]", item);
      button.dataset.channel = channel.channel_id;
      button.classList.toggle("active", channel.channel_id === selected);
      setCol(item, "logo", channelMonogram(channel));
      setCol(item, "name", channel.name || channel.channel_id);
      const sourceEl = $("[data-col='source']", item);
      setI18nUpdater(sourceEl, () => {
        const catchup = channel.catchup;
        const catchupTag = catchup?.enabled
          ? (catchup.health === "auth_expired" ? t("epg.catchupExpired") : t("epg.catchupDays", { days: catchup.days || 7 }))
          : "";
        sourceEl.textContent = `${channel.source || t("epg.aggregatedSource")}${catchupTag}`;
      });
      list.append(item);
    }
  }
  const searchState = {
    window: "recent",
    cursor: null,
    prevCursors: [],
    nextCursor: null,
    hasMore: false,
    page: 1,
    activeQuery: "",
  };
  const resetSearchPagination = () => {
    searchState.cursor = null;
    searchState.prevCursors = [];
    searchState.nextCursor = null;
    searchState.hasMore = false;
    searchState.page = 1;
  };
  const syncSearchControls = visible => {
    const controls = $("#epg-search-controls");
    if (controls) {
      controls.hidden = !visible;
      $$("[data-search-window]", controls).forEach(btn => {
        const active = btn.dataset.searchWindow === searchState.window;
        btn.className = `button small ${active ? "" : "ghost"}`.trim();
        btn.setAttribute("aria-pressed", active ? "true" : "false");
      });
    }
    const pager = $("#epg-pagination");
    if (pager) {
      const showPager = Boolean(visible && (searchState.hasMore || searchState.prevCursors.length > 0));
      pager.hidden = !showPager;
      $("#epg-prev-page").disabled = searchState.prevCursors.length === 0;
      $("#epg-next-page").disabled = !searchState.hasMore || !searchState.nextCursor;
      setI18n($("#epg-page-label"), "common.pageLabel", { page: searchState.page });
    }
  };
  const loadProgramme = async () => {
    syncSearchControls(false);
    const channel = appState.selectedChannel;
    const date = $("#epg-date").value;
    syncDatePills(date);
    const watchButton = $("#watch-selected-channel");
    watchButton.hidden = !channel;
    if (!channel) {
      setI18n($("#epg-panel-title"), "common.allChannels");
      setI18n($("#epg-count"), "epg.searchMode");
      showEmpty($("#epg-results"), "epg.allSelectedTitle", "epg.allSelectedDetail", true);
      return;
    }
    $("#epg-results").replaceChildren();
    const loadingNode = document.createElement("div");
    loadingNode.className = "page-loading";
    loadingNode.innerHTML = '<span class="spinner"></span>';
    $("#epg-results").append(loadingNode);
    const rows = await api(`/api/epg?channel=${encodeURIComponent(channel)}&date=${encodeURIComponent(date)}`);
    renderProgramRows(rows, $("#epg-results"), false, loadProgramme);
    setI18n($("#epg-count"), "common.countItems", { count: rows.length });
    const titleEl = $("#epg-panel-title");
    titleEl.removeAttribute("data-i18n");
    delete titleEl.__iptvI18nUpdate;
    titleEl.textContent = channels.find(item => item.channel_id === channel)?.name || channel;
  };
  const runSearch = async ({ reset = true } = {}) => {
    const query = $("#epg-search").value.trim();
    if (!query) {
      resetSearchPagination();
      searchState.activeQuery = "";
      return loadProgramme();
    }
    if (reset || searchState.activeQuery !== query) resetSearchPagination();
    searchState.activeQuery = query;
    await searchEpg(loadProgramme, searchState, syncSearchControls);
  };
  const refreshProgramme = () => ($("#epg-search").value.trim() ? runSearch({ reset: true }) : loadProgramme());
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
    resetSearchPagination();
    loadProgramme().catch(renderError);
  });
  $("#epg-search-controls").addEventListener("click", event => {
    const btn = event.target.closest("[data-search-window]");
    if (!btn) return;
    const nextWindow = btn.dataset.searchWindow;
    if (nextWindow === searchState.window) return;
    searchState.window = nextWindow;
    runSearch({ reset: true }).catch(renderError);
  });
  $("#epg-next-page").addEventListener("click", () => {
    if (!searchState.hasMore || !searchState.nextCursor) return;
    searchState.prevCursors.push(searchState.cursor);
    searchState.cursor = searchState.nextCursor;
    searchState.page += 1;
    runSearch({ reset: false }).catch(renderError);
  });
  $("#epg-prev-page").addEventListener("click", () => {
    if (!searchState.prevCursors.length) return;
    searchState.cursor = searchState.prevCursors.pop();
    searchState.page = Math.max(1, searchState.page - 1);
    runSearch({ reset: false }).catch(renderError);
  });
  $("#custom-catchup-btn").addEventListener("click", () => openCustomCatchupModal(channels, appState.selectedChannel));
  $("#watch-selected-channel").addEventListener("click", () => openLivePlayer(appState.selectedChannel, channelName(appState.selectedChannel)));
  $("#epg-search-button").addEventListener("click", () => runSearch({ reset: true }).catch(renderError));
  $("#epg-search").addEventListener("keydown", event => {
    if (event.key === "Enter") runSearch({ reset: true }).catch(renderError);
  });
  $("#epg-search").addEventListener("input", event => {
    resetSearchPagination();
    if (!event.currentTarget.value.trim()) loadProgramme().catch(renderError);
  });
  if (deepQ) {
    $("#epg-search").value = deepQ;
    await runSearch({ reset: true });
  } else {
    await loadProgramme();
  }
}

function makeEpgActionButton(className, key, params = null, attrs = {}) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = className;
  setI18n(btn, key, params);
  for (const [k, v] of Object.entries(attrs)) btn.dataset[k] = String(v);
  return btn;
}

function renderProgramRows(rows, target, searchMode, reloadFn = null, searchWindow = "recent") {
  if (!rows.length) {
    if (searchMode) {
      showEmpty(target, "epg.noMatchTitle", searchWindow === "recent" ? "epg.noMatchRecent" : "epg.noMatchHistory", true);
    } else {
      showEmpty(target, "epg.emptyTitle", "epg.emptyDetail", true);
    }
    return;
  }
  const now = Date.now();
  const view = $("#view");
  target.replaceChildren();
  rows.forEach((row, index) => {
    const startMs = new Date(row.start_time).getTime();
    const endMs = new Date(row.end_time).getTime();
    const current = row.epg_status === "live" || (startMs <= now && endMs > now);
    const upcoming = row.epg_status === "upcoming" || startMs > now;
    const node = cloneTemplate(view, "program-row");
    node.querySelector(".program-row").classList.toggle("now", current);
    setTimeNode($("[data-col='time']", node), row.start_time);
    setCol(node, "title", row.title);
    const statusKey = current ? "epg.liveNow" : upcoming ? "epg.upcoming" : "";
    if (statusKey) {
      const badge = document.createElement("span");
      badge.className = current ? "badge info" : "badge";
      setI18n(badge, statusKey);
      node.querySelector("[data-col='title']")?.after(" ", badge);
    }
    const detailEl = $("[data-col='detail']", node);
    if (searchMode) {
      setI18nUpdater(detailEl, () => {
        detailEl.textContent = `${row.channel_id} · ${formatDateTime(row.start_time)}`;
      });
    } else {
      detailEl.textContent = shorten(row.description, 110);
    }
    const actions = $("[data-col='actions']", node);
    const subBtn = $("[data-subscribe-program]", actions);
    subBtn.dataset.subscribeProgram = String(index);

    if (row.has_summary && row.summary_id) {
      actions.prepend(makeEpgActionButton("button small", "epg.viewSummary", null, { openSummary: row.summary_id }));
    } else if (row.recording_id && row.recording_status !== "failed") {
      const btn = makeEpgActionButton("button small secondary", "epg.viewRecording", null, { openRecording: row.recording_id });
      setI18nUpdater(btn, () => {
        const statusLabel = row.recording_status && statusMeta[row.recording_status]
          ? t(statusMeta[row.recording_status][0])
          : t("epg.queuedFallback");
        btn.textContent = t("epg.viewRecording", { status: statusLabel });
      });
      actions.prepend(btn);
    }

    if (row.catchup_available) {
      if (row.catchup_ended && (!row.recording_id || row.recording_status === "failed")) {
        actions.prepend(makeEpgActionButton("button small", "epg.catchupRecord", null, { catchupRecord: index }));
      }
      actions.prepend(makeEpgActionButton("button small secondary", "epg.catchupPlay", null, { catchupPlay: index }));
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

async function searchEpg(restore, searchState = null, syncControls = null) {
  const query = $("#epg-search").value.trim();
  if (!query) return restore();
  $("#epg-results").replaceChildren();
  const channel = appState.selectedChannel;
  const scope = channel ? `&channel=${encodeURIComponent(channel)}` : "";
  const win = searchState?.window || "recent";
  const cur = searchState?.cursor ? `&cursor=${encodeURIComponent(searchState.cursor)}` : "";
  const payload = await api(`/api/epg/search?q=${encodeURIComponent(query)}${scope}&window=${encodeURIComponent(win)}${cur}&limit=50&paged=1`);
  const rows = Array.isArray(payload) ? payload : (payload.items || []);
  if (searchState && !Array.isArray(payload)) {
    searchState.nextCursor = payload.next_cursor || null;
    searchState.hasMore = Boolean(payload.has_more);
  }
  if (syncControls) syncControls(true);
  $("#watch-selected-channel").hidden = !channel;
  const titleEl = $("#epg-panel-title");
  setI18nUpdater(titleEl, () => {
    const winLabel = t(win === "history" ? "epg.windowHistoryShort" : "epg.windowRecentShort");
    titleEl.textContent = t("epg.searchPanelTitle", {
      channel: channel ? channelName(channel) : t("common.allChannels"),
      window: winLabel,
      query,
    });
  });
  setI18n($("#epg-count"), searchState?.hasMore ? "common.countMoreItems" : "common.countItems", { count: rows.length });
  renderProgramRows(rows, $("#epg-results"), true, () => searchEpg(restore, searchState, syncControls), win);
}
