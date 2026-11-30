"use strict";

async function renderBookmarks() {
  const viewToken = appState.renderToken;
  const page = await loadLibrary("bookmarks");
  if (viewToken !== appState.renderToken) return;
  const bookmarks = page.items;
  const view = await mountPage("bookmarks");
  if (viewToken !== appState.renderToken) return;
  fillLibraryForm("bookmarks", page);
  const grid = $("#bookmark-grid");
  const hydrated = bookmarks.map(mark => ({ mark, error: !mark.saved_item ? new Error("收藏内容已不存在") : null, item: mark.item_type === "recording" ? { recording: mark.saved_item } : mark.saved_item }));
  if (!hydrated.length) showEmpty(grid, "收藏夹还是空的", "可在录制或摘要页面点击收藏按钮。");
  else {
    grid.replaceChildren();
    for (const { mark, item, error } of hydrated) {
      if (error) {
        const node = cloneTemplate(view, "bookmark-missing");
        setCol(node, "text", error.message);
        $("[data-remove-bookmark]", node).dataset.removeBookmark = mark._id;
        grid.append(node);
        continue;
      }
      const recording = mark.item_type === "recording" ? item.recording : null;
      const summary = mark.item_type === "summary" ? item : item.summary;
      const title = recording?.program_title || summary?.program_title || "收藏项目";
      const recordingId = recording?._id || idOf(summary?.recording_id);
      const node = cloneTemplate(view, "bookmark-card");
      setCol(node, "kind", mark.item_type === "recording" ? "录像" : "摘要");
      setCol(node, "time", formatDateTime(mark.created_at));
      setCol(node, "title", title);
      setCol(node, "text", shorten(summary?.summary_text || `${recording?.channel_id || ""} · ${formatDateTime(recording?.start_time)}`, 140));
      const play = $("[data-play]", node);
      if (recordingId) {
        play.hidden = false;
        play.dataset.play = recordingId;
        play.dataset.title = title;
      }
      $("[data-remove-bookmark]", node).dataset.removeBookmark = mark._id;
      grid.append(node);
    }
  }
  bindLibrary("bookmarks", page);
  $("#bookmark-grid").addEventListener("click", async event => {
    const play = event.target.closest("[data-play]");
    const remove = event.target.closest("[data-remove-bookmark]");
    if (play) return openPlayer(play.dataset.play, play.dataset.title);
    if (remove) {
      try { await api(`/api/bookmarks/${remove.dataset.removeBookmark}`, { method: "DELETE" }); appState.bookmarks = null; toast("已取消收藏"); renderRoute(); }
      catch (error) { toast(error.message, "error"); }
    }
  });
}
