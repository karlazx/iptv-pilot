"use strict";

async function renderChannelsAdmin() {
  const viewToken = appState.renderToken;
  const page = await loadLibrary("channels");
  if (viewToken !== appState.renderToken) return;
  const channels = page.items;
  const view = await mountPage("channels");
  if (viewToken !== appState.renderToken) return;
  fillLibraryForm("channels", page);
  const renderRows = () => {
    const filter = $("#admin-category-filter").value;
    const rows = channels.filter(row => !filter || row.category === filter);
    setI18n($("#admin-count"), "channels.count", { count: rows.length });
    const body = $("#admin-body");
    body.replaceChildren();
    if (!rows.length) {
      const holder = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 7;
      holder.append(cell);
      body.append(holder);
      showEmpty(cell, "channels.emptyTitle", channels.length ? "channels.emptyFiltered" : "channels.emptyFirstUse", true);
      return;
    }
    for (const row of rows) {
      const disabled = row.disabled === true;
      const node = cloneTemplate(view, "channel-row");
      $("[data-channel-id]", node).dataset.channelId = row.channel_id;
      setCol(node, "name", row.name);
      const metaEl = $("[data-col='meta']", node);
      setI18nUpdater(metaEl, () => {
        metaEl.textContent = `${row.channel_id}${row.name_override ? t("channels.renamedTag") : ""}${row.category_override ? t("channels.recategorizedTag") : ""}`;
      });
      const catEl = $("[data-col='category']", node);
      setI18nUpdater(catEl, () => { catEl.textContent = window.IPTVI18n.translateCategory(row.category); });
      const streams = setCol(node, "streams", String(row.stream_count || 0));
      if (row.active_state === "fallback") {
        const b = setI18n(document.createElement("span"), "channels.fallbackBadge");
        b.className = "badge warning";
        streams.append(document.createTextNode(" "), b);
      } else if (row.source_locked) {
        const b = setI18n(document.createElement("span"), "channels.lockedBadge");
        b.className = "badge info";
        streams.append(document.createTextNode(" "), b);
      }
      setCol(node, "weight", row.sort_weight ?? "—");
      const state = $("[data-col='state']", node);
      setI18n(state, disabled ? "common.disabledPast" : "common.enabled");
      state.classList.toggle("success", !disabled);
      $("[data-admin-edit]", node).dataset.adminEdit = row.channel_id;
      $("[data-admin-detail]", node).dataset.adminDetail = row.channel_id;
      const toggle = $("[data-admin-toggle]", node);
      toggle.dataset.adminToggle = row.channel_id;
      setI18n(toggle, disabled ? "common.enable" : "common.disable");
      toggle.classList.add(disabled ? "secondary" : "danger");
      if (row.source !== "iptv-api") {
        const remove = $("[data-admin-delete]", node);
        remove.hidden = false;
        remove.dataset.adminDelete = row.channel_id;
      }
      body.append(node);
    }
  };
  renderRows();
  bindLibrary("channels", page);
  $("#admin-category-filter").addEventListener("change", renderRows);
  $("#admin-check-all").addEventListener("change", event => {
    $$(".admin-check").forEach(check => { check.checked = event.target.checked; });
  });
  const batch = async disabled => {
    const ids = $$(".admin-check:checked").map(check => check.dataset.channelId);
    if (!ids.length) return toast(t("channels.selectFirst"), "error");
    try {
      await api("/api/channels/batch", { method: "POST", body: { channel_ids: ids, disabled } });
      toast(t(disabled ? "channels.batchDisabledToast" : "channels.batchEnabledToast"));
      appState.channels = null;
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  };
  $("#admin-batch-enable").addEventListener("click", () => batch(false));
  $("#admin-batch-disable").addEventListener("click", () => batch(true));
  $("#admin-new-channel").addEventListener("click", () => openChannelCreateForm());
  $("#admin-body").addEventListener("click", async event => {
    const edit = event.target.closest("[data-admin-edit]");
    const detail = event.target.closest("[data-admin-detail]");
    const toggle = event.target.closest("[data-admin-toggle]");
    const del = event.target.closest("[data-admin-delete]");
    if (edit) return openChannelAdminForm(channels.find(row => row.channel_id === edit.dataset.adminEdit));
    if (detail) return openChannelDetail(detail.dataset.adminDetail);
    if (toggle) {
      const row = channels.find(item => item.channel_id === toggle.dataset.adminToggle);
      try {
        await api(`/api/channels/${encodeURIComponent(row.channel_id)}`, { method: "PATCH", body: { disabled: row.disabled !== true } });
        toast(t(row.disabled ? "channels.enabledToast" : "channels.disabledToast"));
        appState.channels = null;
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
    }
    if (del) {
      const row = channels.find(item => item.channel_id === del.dataset.adminDelete);
      if (!confirm(t("channels.confirmDelete", { name: row?.name || "", id: row?.channel_id || "" }))) return;
      try {
        await api(`/api/channels/${encodeURIComponent(row.channel_id)}`, { method: "DELETE" });
        toast(t("channels.deletedToast"));
        appState.channels = null;
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
    }
  });
}
