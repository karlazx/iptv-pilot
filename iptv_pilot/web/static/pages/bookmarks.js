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
  const hydrated = bookmarks.map(mark => ({
    mark,
    error: !mark.saved_item ? true : false,
    item: mark.item_type === "recording" ? { recording: mark.saved_item } : mark.saved_item,
  }));
  if (!hydrated.length) showEmpty(grid, "bookmarks.emptyTitle", "bookmarks.emptyDetail", true);
  else {
    grid.replaceChildren();
    for (const { mark, item, error } of hydrated) {
      if (error) {
        const node = cloneTemplate(view, "bookmark-missing");
        setI18n($("[data-col='text']", node), "bookmarks.missingError");
        $("[data-remove-bookmark]", node).dataset.removeBookmark = mark._id;
        grid.append(node);
        continue;
      }
      const recording = mark.item_type === "recording" ? item.recording : null;
      const summary = mark.item_type === "summary" ? item : item.summary;
      const title = recording?.program_title || summary?.program_title || null;
      const recordingId = recording?._id || idOf(summary?.recording_id);
      const node = cloneTemplate(view, "bookmark-card");
      setI18n($("[data-col='kind']", node), mark.item_type === "recording" ? "bookmarks.kindRecording" : "bookmarks.kindSummary");
      setDateNode($("[data-col='time']", node), mark.created_at);
      const titleEl = $("[data-col='title']", node);
      if (title) titleEl.textContent = title;
      else setI18n(titleEl, "bookmarks.defaultTitle");
      const textEl = $("[data-col='text']", node);
      if (summary?.summary_text) {
        textEl.textContent = shorten(summary.summary_text, 140);
      } else {
        setI18nUpdater(textEl, () => {
          textEl.textContent = shorten(`${recording?.channel_id || ""} · ${formatDateTime(recording?.start_time)}`, 140);
        });
      }
      const play = $("[data-play]", node);
      if (recordingId) {
        play.hidden = false;
        play.dataset.play = recordingId;
        play.dataset.title = title || "";
      }
      $("[data-remove-bookmark]", node).dataset.removeBookmark = mark._id;
      grid.append(node);
    }
  }
  bindLibrary("bookmarks", page);
  $("#bookmark-grid").addEventListener("click", async event => {
    const play = event.target.closest("[data-play]");
    const remove = event.target.closest("[data-remove-bookmark]");
    if (play) return openPlayer(play.dataset.play, play.dataset.title || t("bookmarks.defaultTitle"));
    if (remove) {
      try {
        await api(`/api/bookmarks/${remove.dataset.removeBookmark}`, { method: "DELETE" });
        appState.bookmarks = null;
        toast(t("common.bookmarkRemoved"));
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
    }
  });
}
