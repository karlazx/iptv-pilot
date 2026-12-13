"use strict";

function sourceHost(url) {
  try { return new URL(url).host; } catch { return url || "—"; }
}

function sourcePathSummary(url) {
  try {
    const parsed = new URL(url);
    const tail = `${parsed.pathname}${parsed.search ? "?" + parsed.search.slice(1, 36) : ""}`;
    return tail.length > 46 ? `${tail.slice(0, 46)}…` : tail;
  } catch {
    return "";
  }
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
  const [page, channels, batchInfo] = await Promise.all([
    loadLibrary("sources"),
    loadChannels(),
    api("/api/sources/batches").catch(() => null),
  ]);
  if (viewToken !== appState.renderToken) return;

  const view = await mountPage("sources");
  if (viewToken !== appState.renderToken) return;

  const batches = batchInfo?.batches || [];
  const cuSummary = batchInfo?.catchup_summary || { channels_enabled: 0, channels_auth_expired: 0, batches: [] };
  const state = listState("sources");

  // Populate batch selector in toolbar before fillLibraryForm sets its value
  const groupSelect = $("#source-group-select");
  if (groupSelect) {
    groupSelect.replaceChildren(Object.assign(document.createElement("option"), { value: "", textContent: "全部批次" }));
    for (const b of batches) {
      const opt = document.createElement("option");
      opt.value = b.key;
      opt.textContent = `${b.label} (${b.source_count})`;
      groupSelect.append(opt);
    }
  }
  fillLibraryForm("sources", page);

  // Global summary strip
  const totalSources = batchInfo?.total_sources ?? page.items.length;
  const totalChannels = batchInfo?.total_channels ?? channels.length;
  $("#source-summary").textContent = `共 ${batches.length} 个来源批次 · ${totalSources} 条直播线路 · ${totalChannels} 个频道 · 已绑定回放 ${cuSummary.channels_enabled || 0} 个频道 · 最后同步 ${formatDateTime(batchInfo?.last_sync_at)}`;
  $("#batch-count").textContent = `${batches.length} 个批次`;

  // 1. Render batch overview table
  const batchesBody = $("#source-batches-body");
  batchesBody.replaceChildren();
  if (!batches.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    tr.append(td);
    batchesBody.append(tr);
    showEmpty(td, "还没有直播源批次", "点击上方「⬆ 导入 M3U / 回放源」上传本地文件即可开始。");
  } else {
    for (const b of batches) {
      const node = cloneTemplate(view, "batch-row");
      const tr = node.querySelector("tr");
      const isSelected = state.group === b.key;
      if (isSelected) tr.classList.add("batch-row-active");
      setCol(node, "label", b.label);
      setCol(node, "meta", b.latest_created_at ? `最近更新 ${formatDateTime(b.latest_created_at)}` : "");
      const originEl = setCol(node, "origin", SOURCE_ORIGIN_LABELS[b.origin] || b.origin || "自定义");
      if (b.origin === "import") originEl.classList.add("info");
      setCol(node, "lines", `${b.enabled_count} / ${b.source_count}`);
      setCol(node, "channels", `${b.channel_count} 个`);
      const prefCell = setCol(node, "preferred", "");
      const prefBadge = document.createElement("span");
      prefBadge.className = b.preferred_count > 0 ? "badge success" : "badge";
      prefBadge.textContent = b.preferred_count > 0 ? `${b.preferred_count} 频道首选` : "全备用";
      prefCell.append(prefBadge);

      const actions = $("[data-col='actions']", node);
      actions.append(
        actionButton(
          isSelected ? "button small" : "button small secondary",
          isSelected ? "取消筛选" : "查看线路",
          { batchFilter: isSelected ? "" : b.key },
        ),
      );
      if (b.enabled_count > 0 && b.channel_count > 0) {
        actions.append(
          actionButton("button small secondary", "整批设为首选", {
            batchPreferred: b.key,
            batchLabel: b.label,
            batchChannels: String(b.channel_count),
          }),
        );
      }
      const nextEnable = b.enabled_count === 0;
      actions.append(
        actionButton("button small ghost", nextEnable ? "整批启用" : "整批禁用", {
          batchToggle: b.key,
          batchEnable: nextEnable ? "true" : "false",
          batchLabel: b.label,
        }),
      );
      if (b.deletable) {
        actions.append(
          actionButton("button small danger", "整批删除", {
            batchDelete: b.key,
            batchLabel: b.label,
            batchCount: String(b.source_count),
          }),
        );
      }
      batchesBody.append(node);
    }
  }

  // 2. Render Catchup bindings panel
  const cuBadge = $("#catchup-summary-badge");
  if ((cuSummary.channels_auth_expired || 0) > 0) {
    cuBadge.className = "badge danger";
    cuBadge.textContent = `已绑定 ${cuSummary.channels_enabled} 个 · 失效 ${cuSummary.channels_auth_expired} 个`;
  } else if ((cuSummary.channels_enabled || 0) > 0) {
    cuBadge.className = "badge success";
    cuBadge.textContent = `已绑定 ${cuSummary.channels_enabled} 个频道`;
  } else {
    cuBadge.className = "badge";
    cuBadge.textContent = "未绑定";
  }
  const cuBody = $("#catchup-batches-body");
  cuBody.replaceChildren();
  const cuBatches = cuSummary.batches || [];
  if (!cuBatches.length) {
    cuBody.innerHTML = '<p class="meta-row">当前尚未绑定回放源模板。点击右上角「⬆ 上传回放 M3U」上传本地含 <code>catchup-source</code> 的 M3U（采用 <code>catchup_only</code> 零侵入模式，不影响既有直播源），即可解锁 7 天历史在线回看与极速下载。</p>';
  } else {
    const wrap = document.createElement("div");
    wrap.className = "data-table-wrap";
    wrap.innerHTML = `<table class="data-table">
      <thead><tr><th>回放批次</th><th>绑定频道</th><th>回放窗口 / 模式</th><th>健康状态</th><th>最近刷新</th><th>操作</th></tr></thead>
      <tbody>${cuBatches.map(cb => `<tr>
        <td><strong>${esc(cb.batch_name)}</strong></td>
        <td>${esc(cb.channel_count)} 个频道</td>
        <td>${esc(cb.days)} 天 · ${esc(cb.mode)}</td>
        <td>${cb.expired_count > 0 ? `<span class="badge danger">鉴权失效 ${esc(cb.expired_count)} 个</span>` : '<span class="badge success">正常</span>'}</td>
        <td>${esc(formatDateTime(cb.auth_updated_at))}</td>
        <td><div class="table-actions">
          <button class="button small secondary" type="button" data-cu-refresh>刷新签名</button>
          <button class="button small danger" type="button" data-cu-clear="${esc(cb.batch_name)}" data-cu-count="${esc(cb.channel_count)}">清空此批回放</button>
        </div></td>
      </tr>`).join("")}</tbody></table>`;
    cuBody.append(wrap);
  }

  // 3. Render Line-First table (distinguishes Sources from Channels clearly)
  const boundRows = (page.items || []).filter(row => row.channel_id);
  const unbound = (page.items || []).filter(row => !row.channel_id);
  const activeBatchLabel = batches.find(b => b.key === state.group)?.label || state.group;
  $("#source-lines-title").textContent = state.group ? `线路明细 · ${activeBatchLabel}` : "线路明细（全部批次）";
  $("#source-count").textContent = `本页 ${boundRows.length} 条线路`;

  const linesBody = $("#source-lines-body");
  linesBody.replaceChildren();
  if (!boundRows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    tr.append(td);
    linesBody.append(tr);
    showEmpty(td, "没有匹配的线路", "调整上方筛选条件，或上传 M3U / 添加单条线路。");
  } else {
    for (const row of boundRows) {
      const node = cloneTemplate(view, "source-line-row");

      // Col 1: Line endpoint, protocol badge, label, redacted path & errors
      const ep = setCol(node, "endpoint", "");
      const topLine = document.createElement("div");
      topLine.className = "line-primary";
      const kindBadge = document.createElement("span");
      kindBadge.className = row.kind === "udpxy" ? "badge info" : "badge";
      kindBadge.textContent = SOURCE_KIND_LABELS[row.kind] || "线路";
      const hostStrong = document.createElement("strong");
      hostStrong.title = row.url || "";
      hostStrong.textContent = sourceHost(row.url);
      topLine.append(kindBadge, " ", hostStrong);
      ep.append(topLine);

      const subParts = [];
      if (row.label) subParts.push(row.label);
      const pathText = sourcePathSummary(row.url);
      if (pathText && pathText !== "/") subParts.push(pathText);
      if (subParts.length) {
        const sub = document.createElement("small");
        sub.title = row.url || "";
        sub.textContent = subParts.join(" · ");
        ep.append(sub);
      }
      if (row.last_error) {
        const error = document.createElement("small");
        error.className = "danger";
        error.textContent = shorten(row.last_error, 60);
        ep.append(error);
      }
      if (row.early_exit_cooldown_until) {
        const untilMs = Date.parse(row.early_exit_cooldown_until);
        if (Number.isFinite(untilMs) && untilMs > Date.now()) {
          const cool = document.createElement("small");
          cool.className = "warning";
          cool.textContent = `录制冷却中（至 ${formatDateTime(row.early_exit_cooldown_until)}）`;
          ep.append(cool);
        }
      }

      // Col 2: Source batch (clickable to filter)
      const batchCell = setCol(node, "batch", "");
      const batchBtn = document.createElement("button");
      batchBtn.type = "button";
      batchBtn.className = "badge badge-button";
      batchBtn.dataset.batchFilter = row.group?.key || "";
      batchBtn.title = "点击按此来源批次筛选";
      batchBtn.textContent = row.group?.label || "其他来源";
      batchCell.append(batchBtn);

      // Col 3: Bound channel tag
      const chCell = setCol(node, "channel", "");
      const chTag = document.createElement("span");
      chTag.className = "channel-tag";
      chTag.textContent = row.channel_name || row.channel_id;
      const chIdSmall = document.createElement("small");
      chIdSmall.textContent = row.channel_id;
      chCell.append(chTag, chIdSmall);

      // Col 4: Role & enabled status
      const roleCell = setCol(node, "role", "");
      const roleBadges = [];
      if (row.preferred) roleBadges.push(["首选", "badge success"]);
      else if (row.current) roleBadges.push(["当前", "badge warning"]);
      else roleBadges.push(["备用", "badge"]);
      if (row.locked && !row.preferred) roleBadges.push(["已锁定", "badge info"]);
      roleBadges.push([row.enabled ? "启用" : "已禁用", row.enabled ? "badge success" : "badge"]);
      for (const [text, cls] of roleBadges) {
        const b = document.createElement("span");
        b.className = cls;
        b.textContent = text;
        roleCell.append(b, " ");
      }

      // Col 5: Quality & stability
      const qCell = setCol(node, "quality", "");
      const qLabel = (streamQualityLabel(row.quality) || "").replace(/^ · /, "");
      if (qLabel) {
        const qSpan = document.createElement("div");
        qSpan.textContent = qLabel;
        qCell.append(qSpan);
      }
      if (row.recording_health) {
        const health = document.createElement("small");
        health.textContent = `稳定性 ${row.recording_health.score}%（近 ${row.recording_health.attempts} 次）`;
        qCell.append(health);
      }
      if (!qLabel && !row.recording_health) qCell.textContent = "—";

      // Col 6: Actions (preserves data-source-toggle for library.cjs!)
      const actions = $("[data-col='actions']", node);
      actions.append(actionButton("button small ghost", "测试", { sourceTest: row.url, sourceName: row.label || row.channel_id, sourceId: row.source_id }));
      if (!row.preferred) {
        actions.append(actionButton("button small secondary", "设为首选", { sourcePreferred: row.source_id }));
        actions.append(actionButton("button small ghost", "临时用", { sourceUse: row.source_id }));
      }
      actions.append(actionButton("button small ghost", row.enabled ? "禁用" : "启用", { sourceToggle: row.source_id, sourceEnabled: row.enabled ? "false" : "true" }));
      if (row.origin !== "seed") {
        actions.append(actionButton("button small secondary", "编辑", { sourceEdit: row.source_id }));
        actions.append(actionButton("button small danger", "删除", { sourceDelete: row.source_id }));
      }
      linesBody.append(node);
    }
  }

  // 4. Render unbound sources (if any)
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
  $("#source-import").addEventListener("click", () => openImportForm({ channelCount: totalChannels }));
  $("#catchup-import-btn")?.addEventListener("click", () => openImportForm({ defaultMode: "catchup_only", channelCount: totalChannels }));
  $("#catchup-refresh-auth")?.addEventListener("click", () => openCatchupAuthRefreshForm());

  // Batch & catchup actions delegation
  view.addEventListener("click", async event => {
    const filterBtn = event.target.closest("[data-batch-filter]");
    if (filterBtn) {
      state.group = filterBtn.dataset.batchFilter || "";
      state.cursor = "";
      state.history = [];
      renderRoute();
      return;
    }
    const prefBtn = event.target.closest("[data-batch-preferred]");
    if (prefBtn) {
      const key = prefBtn.dataset.batchPreferred;
      const label = prefBtn.dataset.batchLabel || key;
      const count = prefBtn.dataset.batchChannels || "";
      if (!confirm(`确定将来源批次「${label}」整批设为首选？\n这将把覆盖的约 ${count} 个频道的锁定首选源切换为本批次线路（原首选退为备用，随时可切回）。`)) return;
      try {
        const res = await api("/api/sources/batches/preferred", { method: "POST", body: { batch_key: key } });
        toast(`已将 ${res.updated_channels || 0} 个频道的首选源切换至「${label}」`);
        appState.channels = null;
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
      return;
    }
    const toggleBtn = event.target.closest("[data-batch-toggle]");
    if (toggleBtn) {
      const key = toggleBtn.dataset.batchToggle;
      const label = toggleBtn.dataset.batchLabel || key;
      const enable = toggleBtn.dataset.batchEnable === "true";
      if (!confirm(`确定要${enable ? "整批启用" : "整批禁用"}来源批次「${label}」下的所有线路？`)) return;
      try {
        const res = await api("/api/sources/batches/toggle", { method: "POST", body: { batch_key: key, enabled: enable } });
        toast(`已${enable ? "启用" : "禁用"} ${res.modified || 0} 条线路`);
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
      return;
    }
    const delBtn = event.target.closest("[data-batch-delete]");
    if (delBtn) {
      const key = delBtn.dataset.batchDelete;
      const label = delBtn.dataset.batchLabel || key;
      const count = delBtn.dataset.batchCount || "";
      if (!confirm(`确定整批删除来源批次「${label}」中的全部 ${count} 条线路？\n若某频道当前首选属于本批次，系统会自动将其余可用备用线路升为首选。此操作不可撤销。`)) return;
      try {
        const res = await api("/api/sources/batches/delete", { method: "POST", body: { batch_key: key } });
        if (state.group === key) state.group = "";
        toast(`已整批删除 ${res.deleted || 0} 条线路（影响 ${res.affected_channels || 0} 个频道）`);
        appState.channels = null;
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
      return;
    }
    const cuRefresh = event.target.closest("[data-cu-refresh]");
    if (cuRefresh) {
      openCatchupAuthRefreshForm();
      return;
    }
    const cuClear = event.target.closest("[data-cu-clear]");
    if (cuClear) {
      const bname = cuClear.dataset.cuClear;
      const count = cuClear.dataset.cuCount || "";
      if (!confirm(`确定清空回放批次「${bname}」绑定的 ${count} 个频道回放配置？\n不会影响任何实时直播线路。`)) return;
      try {
        const res = await api("/api/sources/catchup/clear", { method: "POST", body: { batch_name: bname } });
        toast(`已清空 ${res.cleared || 0} 个频道的回放配置`);
        appState.channels = null;
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
    }
  });

  bindSourceDelegation(page.items || [], channels);
}
