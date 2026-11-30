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
    $("#admin-count").textContent = `${rows.length} 个频道`;
    const body = $("#admin-body");
    body.replaceChildren();
    if (!rows.length) {
      const holder = document.createElement("tr");
      const cell = document.createElement("td");
      cell.colSpan = 7;
      holder.append(cell);
      body.append(holder);
      showEmpty(cell, "没有频道", channels.length ? "当前筛选条件下没有频道。" : "首次使用可点击上方“添加频道”；批量导入请查看部署文档。");
      return;
    }
    for (const row of rows) {
      const disabled = row.disabled === true;
      const node = cloneTemplate(view, "channel-row");
      $("[data-channel-id]", node).dataset.channelId = row.channel_id;
      setCol(node, "name", row.name);
      setCol(node, "meta", `${row.channel_id}${row.name_override ? " · 已改名" : ""}${row.category_override ? " · 已改分类" : ""}`);
      setCol(node, "category", row.category);
      const streams = setCol(node, "streams", String(row.stream_count || 0));
      if (row.active_state === "fallback") streams.append(document.createTextNode(" "), Object.assign(document.createElement("span"), { className: "badge warning", textContent: "回退中" }));
      else if (row.source_locked) streams.append(document.createTextNode(" "), Object.assign(document.createElement("span"), { className: "badge info", textContent: "首选锁定" }));
      setCol(node, "weight", row.sort_weight ?? "—");
      const state = setCol(node, "state", disabled ? "已禁用" : "启用");
      state.classList.toggle("success", !disabled);
      $("[data-admin-edit]", node).dataset.adminEdit = row.channel_id;
      $("[data-admin-detail]", node).dataset.adminDetail = row.channel_id;
      const toggle = $("[data-admin-toggle]", node);
      toggle.dataset.adminToggle = row.channel_id;
      toggle.textContent = disabled ? "启用" : "禁用";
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
    if (!ids.length) return toast("请先勾选频道", "error");
    try {
      await api("/api/channels/batch", { method: "POST", body: { channel_ids: ids, disabled } });
      toast(disabled ? "已批量禁用" : "已批量启用");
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
        toast(row.disabled ? "频道已启用" : "频道已禁用");
        appState.channels = null;
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
    }
    if (del) {
      const row = channels.find(item => item.channel_id === del.dataset.adminDelete);
      if (!confirm(`确定删除频道「${row?.name}」（${row?.channel_id}）？此操作不可撤销。`)) return;
      try {
        await api(`/api/channels/${encodeURIComponent(row.channel_id)}`, { method: "DELETE" });
        toast("频道已删除"); appState.channels = null; renderRoute();
      } catch (error) { toast(error.message, "error"); }
    }
  });
}
