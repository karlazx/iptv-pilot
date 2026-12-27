"use strict";

async function renderSummaries() {
  const viewToken = appState.renderToken;
  const params = hashQuery();
  const deepQ = params.get("q");
  const deepDetail = params.get("detail");
  if (deepQ != null) {
    const state = listState("summaries");
    state.q = deepQ; state.cursor = ""; state.history = [];
  }
  if (deepQ != null || deepDetail) consumeHashParams(["q", "detail"]);
  const page = await loadLibrary("summaries");
  if (viewToken !== appState.renderToken) return;
  const view = await mountPage("summaries");
  if (viewToken !== appState.renderToken) return;
  fillLibraryForm("summaries", page);
  const rows = page.items;
  setI18n($("#summary-count"), "common.countItems", { count: rows.length });
  const grid = $("#summary-grid");
  if (!rows.length) {
    showEmpty(grid, "summaries.emptyTitle", "summaries.emptyDetail", true);
  } else {
    grid.replaceChildren();
    for (const row of rows) {
      const saved = Boolean(bookmarkFor("summary", row._id));
      const node = cloneTemplate(view, "summary-card");
      setCol(node, "channel", row.channel_id);
      setDateNode($("[data-col='time']", node), row.start_time || row.created_at);
      setCol(node, "title", row.program_title);
      setCol(node, "text", shorten(row.summary_text, 150));
      $("[data-summary-detail]", node).dataset.summaryDetail = row._id;
      const play = $("[data-play]", node);
      if (row.recording_id) {
        play.hidden = false;
        play.dataset.play = idOf(row.recording_id);
        play.dataset.title = row.program_title || "";
      }
      const bookmark = $("[data-bookmark-summary]", node);
      bookmark.dataset.bookmarkSummary = row._id;
      setI18n(bookmark, saved ? "summaries.bookmarked" : "summaries.bookmark");
      grid.append(node);
    }
  }
  bindLibrary("summaries", page);
  $("#summary-grid").addEventListener("click", async event => {
    const detail = event.target.closest("[data-summary-detail]");
    const play = event.target.closest("[data-play]");
    const bookmark = event.target.closest("[data-bookmark-summary]");
    if (detail) return openSummaryDetail(detail.dataset.summaryDetail);
    if (play) return openPlayer(play.dataset.play, play.dataset.title);
    if (bookmark) {
      try { await toggleBookmark("summary", bookmark.dataset.bookmarkSummary); renderRoute(); }
      catch (error) { toast(error.message, "error"); }
    }
  });
  if (deepDetail) openSummaryDetail(deepDetail);
}
