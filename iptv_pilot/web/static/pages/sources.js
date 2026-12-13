"use strict";

function sourceHost(url) {
  try { return new URL(url).host; } catch { return url; }
}

function actionButton(className, label, dataset) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  Object.assign(button.dataset, dataset);
  return button;
}

async function renderSources() {
  const viewToken = appState.renderToken;
  const [page, channels] = await Promise.all([loadLibrary("sources"), loadChannels()]);
  if (viewToken !== appState.renderToken) return;
  const data = { sources: page.items, unbound: page.items.filter(row => !row.channel_id) };
  const summary = data.m3u_summary || {};
  const groups = data.groups || [];
  const grouped = new Map();
  for (const row of data.sources || []) {
    if (!row.channel_id) continue;
    if (!grouped.has(row.channel_id)) grouped.set(row.channel_id, []);
    grouped.get(row.channel_id).push(row);
  }
  for (const rows of grouped.values()) rows.sort((a, b) => (a.priority || 0) - (b.priority || 0));
  const view = await mountPage("sources");
  if (viewToken !== appState.renderToken) return;
  fillLibraryForm("sources", page);
  $("#source-summary").textContent = `${summary.source || "M3U"} · 最后同步 ${formatDateTime(summary.last_sync_at)} · 内置线路 ${summary.seed_stream_count ?? 0} 条`;
  const renderGroups = () => {
    const query = ($("#source-filter")?.value || "").trim().toLowerCase();
    const matches = (channelId, rows) => {
      if (!query) return true;
      const name = (rows[0]?.channel_name || channelId || "").toLowerCase();
      const label = (rows[0]?.group?.label || "").toLowerCase();
      return name.includes(query) || String(channelId).toLowerCase().includes(query) || label.includes(query);
    };
    const byGroup = new Map();
    for (const [channelId, rows] of grouped.entries()) {
      if (!matches(channelId, rows)) continue;
      const key = rows[0]?.group?.key || "custom";
      if (!byGroup.has(key)) byGroup.set(key, { label: rows[0]?.group?.label || "其他来源", channels: [] });
      byGroup.get(key).channels.push([channelId, rows]);
    }
    const channelCount = [...byGroup.values()].reduce((total, group) => total + group.channels.length, 0);
    const lineCount = [...byGroup.values()].reduce((total, group) => total + group.channels.reduce((sum, [, rows]) => sum + rows.length, 0), 0);
    $("#source-count").textContent = `本页 ${lineCount} 条线路 · ${channelCount} 个频道 · ${byGroup.size} 个来源`;
    const container = $("#source-groups");
    container.replaceChildren();
    if (!byGroup.size) {
      showEmpty(container, "没有匹配的线路", "调整筛选或新增备用源。");
      return;
    }
    for (const [key, group] of byGroup.entries()) {
      const known = groups.find(item => item.key === key);
      const section = cloneTemplate(view, "source-group");
      setCol(section, "label", group.label);
      setCol(section, "key", key);
      setCol(section, "channels", `${group.channels.length} 个频道`);
      setCol(section, "lines", `${group.channels.reduce((sum, [, rows]) => sum + rows.length, 0)} 条线路`);
      if (known?.origin) {
        const origin = setCol(section, "origin", SOURCE_ORIGIN_LABELS[known.origin] || known.origin);
        origin.hidden = false;
      }
      const body = $("[data-field='rows']", section);
      for (const [channelId, rows] of group.channels) {
        rows.forEach((row, index) => {
          const node = cloneTemplate(view, "source-row");
          if (index === 0) {
            const cell = setCol(node, "channel", "");
            const strong = document.createElement("strong");
            strong.textContent = row.channel_name || channelId;
            const small = document.createElement("small");
            small.textContent = channelId;
            cell.append(strong, small);
          }
          const marks = $("[data-col='marks']", node);
          const flags = [];
          if (row.preferred) flags.push(["首选", "badge success"]);
          if (row.locked) flags.push(["已锁定", "badge info"]);
          if (row.current && !row.preferred) flags.push(["当前", "badge warning"]);
          if (!row.enabled) flags.push(["已禁用", "badge"]);
          if (row.origin === "seed") flags.push(["内置", "badge"]);
          if (row.origin === "import") flags.push(["导入", "badge warning"]);
          for (const [text, className] of flags) {
            const badge = document.createElement("span");
            badge.className = className;
            badge.textContent = text;
            marks.append(badge, document.createTextNode(" "));
          }
          marks.append(document.createElement("br"));
          const label = document.createElement("small");
          label.textContent = row.label || "";
          marks.append(label);
          const address = setCol(node, "address", "");
          const host = document.createElement("span");
          host.title = row.url || "";
          host.textContent = sourceHost(row.url);
          address.append(host);
          if (row.last_error) {
            const error = document.createElement("small");
            error.className = "danger";
            error.textContent = shorten(row.last_error, 60);
            address.append(error);
          }
          if (row.recording_health) {
            const health = document.createElement("small");
            health.textContent = `录制稳定性 ${row.recording_health.score}% · 最近 ${row.recording_health.attempts} 次`;
            address.append(health);
          }
          if (row.early_exit_cooldown_until) {
            const untilMs = Date.parse(row.early_exit_cooldown_until);
            if (Number.isFinite(untilMs) && untilMs > Date.now()) {
              const cool = document.createElement("small");
              cool.className = "warning";
              cool.textContent = `录制冷却中（至 ${formatDateTime(row.early_exit_cooldown_until)}）`;
              address.append(cool);
            }
          }
          setCol(node, "kind", SOURCE_KIND_LABELS[row.kind] || "线路");
          setCol(node, "enabled", row.enabled ? "启用" : "禁用");
          setCol(node, "quality", (streamQualityLabel(row.quality) || "").replace(/^ · /, "") || "—");
          const actions = $("[data-col='actions']", node);
          actions.append(actionButton("button small ghost", "测试", { sourceTest: row.url, sourceName: row.label || row.channel_id, sourceId: row.source_id }));
          if (!row.preferred) {
            actions.append(actionButton("button small secondary", "设为首选", { sourcePreferred: row.source_id }));
            actions.append(actionButton("button small ghost", "临时使用", { sourceUse: row.source_id }));
          }
          actions.append(actionButton("button small ghost", row.enabled ? "禁用" : "启用", { sourceToggle: row.source_id, sourceEnabled: row.enabled ? "false" : "true" }));
          if (row.origin !== "seed") {
            actions.append(actionButton("button small secondary", "编辑", { sourceEdit: row.source_id }));
            actions.append(actionButton("button small danger", "删除", { sourceDelete: row.source_id }));
          }
          body.append(node);
        });
      }
      container.append(section);
    }
  };
  renderGroups();
  const unbound = data.unbound || [];
  if (unbound.length) {
    $("#unbound-sources").hidden = false;
    const body = $("#unbound-body");
    for (const row of unbound) {
      const host = sourceHost(row.url);
      const node = cloneTemplate(view, "unbound-row");
      setCol(node, "name", row.label || host);
      const note = setCol(node, "note", row.note || "");
      note.hidden = !row.note;
      const hostCell = setCol(node, "host", "");
      const hostNode = document.createElement("span");
      hostNode.title = row.url || "";
      hostNode.textContent = host;
      hostCell.append(hostNode);
      setCol(node, "kind", SOURCE_KIND_LABELS[row.kind] || "线路");
      const select = $("[data-bind-source]", node);
      select.dataset.bindSource = row.source_id;
      for (const channel of channels) {
        const option = document.createElement("option");
        option.value = channel.channel_id;
        option.textContent = channel.name || channel.channel_id;
        select.append(option);
      }
      const test = $("[data-source-test]", node);
      test.dataset.sourceTest = row.url;
      test.dataset.sourceName = row.label || row.channel_id || host;
      test.dataset.sourceId = row.source_id;
      $("[data-source-delete]", node).dataset.sourceDelete = row.source_id;
      body.append(node);
    }
  }
  bindLibrary("sources", page);
  $("#source-new").addEventListener("click", () => openSourceForm(channels));
  $("#source-import").addEventListener("click", () => openImportForm());
  $("#catchup-refresh-auth")?.addEventListener("click", () => openCatchupAuthRefreshForm());
  bindSourceDelegation(data.sources || [], channels);
}
