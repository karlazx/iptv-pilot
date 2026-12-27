"use strict";

const SOURCE_BATCH_I18N_KEYS = {
  "iptv-api": "sourceBatch.iptvApi",
  "IPTV-API 同步": "sourceBatch.iptvApi",
  seed: "sourceBatch.iptvApi",
  bridge: "sourceBatch.officialMulticastBridge",
  "官方组播桥接": "sourceBatch.officialMulticastBridge",
  "官方组播": "sourceBatch.officialMulticast",
  "第三方": "sourceBatch.thirdParty",
  import: "sourceBatch.m3uImport",
  "M3U 导入": "sourceBatch.m3uImport",
  "手动添加": "sourceBatch.manualAdd",
  "legacy-m3u": "sourceBatch.legacyM3u",
  "历史 M3U 源": "sourceBatch.legacyM3u",
  migration: "sourceBatch.legacyM3u",
  custom: "sourceBatch.custom",
  "用户自定义": "sourceBatch.custom",
};
const UNNAMED_CATCHUP_BATCH_RAW = "手动/未命名回放源";

function lookupSourceBatchKey(value) {
  if (!value) return null;
  const raw = String(value).trim();
  if (!raw) return null;
  if (Object.prototype.hasOwnProperty.call(SOURCE_BATCH_I18N_KEYS, raw)) {
    return SOURCE_BATCH_I18N_KEYS[raw];
  }
  const lower = raw.toLowerCase();
  if (Object.prototype.hasOwnProperty.call(SOURCE_BATCH_I18N_KEYS, lower)) {
    return SOURCE_BATCH_I18N_KEYS[lower];
  }
  return null;
}

function resolveSourceBatchLabelKey(batch) {
  if (!batch) return null;
  const rawKey = String(batch.key || "").trim();
  const rawLabel = String(batch.label || "").trim();
  const rawOrigin = String(batch.origin || "").trim();
  if (rawKey) return lookupSourceBatchKey(rawKey);
  if (rawLabel) return lookupSourceBatchKey(rawLabel);
  return lookupSourceBatchKey(rawOrigin);
}

function formatSourceBatchLabel(batch) {
  const key = resolveSourceBatchLabelKey(batch);
  if (key) return t(key);
  const label = String(batch?.label || "").trim();
  const rawKey = String(batch?.key || "").trim();
  return label || rawKey || t("sources.otherOrigin");
}

function formatCatchupBatchLabel(name) {
  return name === UNNAMED_CATCHUP_BATCH_RAW ? t("sourceBatch.unnamedCatchup") : (name || "");
}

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

function actionButton(className, labelKey, dataset, params = null) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  setI18n(button, labelKey, params);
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

  const groupSelect = $("#source-group-select");
  if (groupSelect) {
    const allOpt = document.createElement("option");
    allOpt.value = "";
    setI18n(allOpt, "sources.allBatches");
    groupSelect.replaceChildren(allOpt);
    for (const b of batches) {
      const opt = document.createElement("option");
      opt.value = b.key;
      setI18nUpdater(opt, () => {
        opt.textContent = `${formatSourceBatchLabel(b)} (${b.source_count})`;
      });
      groupSelect.append(opt);
    }
  }
  fillLibraryForm("sources", page);

  const totalSources = batchInfo?.total_sources ?? page.items.length;
  const totalChannels = batchInfo?.total_channels ?? channels.length;
  const summaryEl = $("#source-summary");
  setI18nUpdater(summaryEl, () => {
    summaryEl.textContent = t("sources.summaryStrip", {
      batches: batches.length,
      sources: totalSources,
      channels: totalChannels,
      catchup: cuSummary.channels_enabled || 0,
      sync: formatDateTime(batchInfo?.last_sync_at),
    });
  });
  setI18n($("#batch-count"), "sources.batchCount", { count: batches.length });

  const batchesBody = $("#source-batches-body");
  batchesBody.replaceChildren();
  if (!batches.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    tr.append(td);
    batchesBody.append(tr);
    showEmpty(td, "sources.emptyBatchesTitle", "sources.emptyBatchesDetail", true);
  } else {
    for (const b of batches) {
      const node = cloneTemplate(view, "batch-row");
      const tr = node.querySelector("tr");
      const isSelected = state.group === b.key;
      if (isSelected) tr.classList.add("batch-row-active");
      const labelEl = $("[data-col='label']", node);
      const batchLabelKey = resolveSourceBatchLabelKey(b);
      if (batchLabelKey) setI18n(labelEl, batchLabelKey);
      else labelEl.textContent = b.label || b.key || "";
      const metaEl = $("[data-col='meta']", node);
      if (b.latest_created_at) {
        setI18nUpdater(metaEl, () => {
          metaEl.textContent = t("sources.latestUpdated", { time: formatDateTime(b.latest_created_at) });
        });
      }
      const originEl = $("[data-col='origin']", node);
      const originKey = SOURCE_ORIGIN_KEYS[b.origin];
      if (originKey) setI18n(originEl, originKey);
      else if (b.origin) originEl.textContent = b.origin;
      else setI18n(originEl, "sourceKind.custom");
      if (b.origin === "import") originEl.classList.add("info");
      setCol(node, "lines", `${b.enabled_count} / ${b.source_count}`);
      setI18n($("[data-col='channels']", node), "common.countChannels", { count: b.channel_count });
      const prefCell = setCol(node, "preferred", "");
      const prefBadge = document.createElement("span");
      prefBadge.className = b.preferred_count > 0 ? "badge success" : "badge";
      if (b.preferred_count > 0) setI18n(prefBadge, "sources.preferredCount", { count: b.preferred_count });
      else setI18n(prefBadge, "sources.allBackup");
      prefCell.append(prefBadge);

      const actions = $("[data-col='actions']", node);
      actions.append(
        actionButton(
          isSelected ? "button small" : "button small secondary",
          isSelected ? "sources.clearFilter" : "sources.viewLines",
          { batchFilter: isSelected ? "" : b.key },
        ),
      );
      if (b.enabled_count > 0 && b.channel_count > 0) {
        actions.append(
          actionButton("button small secondary", "sources.batchSetPreferred", {
            batchPreferred: b.key,
            batchLabel: b.label,
            batchOrigin: b.origin || "",
            batchChannels: String(b.channel_count),
          }),
        );
      }
      const nextEnable = b.enabled_count === 0;
      actions.append(
        actionButton("button small ghost", nextEnable ? "sources.batchEnable" : "sources.batchDisable", {
          batchToggle: b.key,
          batchEnable: nextEnable ? "true" : "false",
          batchLabel: b.label,
          batchOrigin: b.origin || "",
        }),
      );
      if (b.deletable) {
        actions.append(
          actionButton("button small danger", "sources.batchDelete", {
            batchDelete: b.key,
            batchLabel: b.label,
            batchOrigin: b.origin || "",
            batchCount: String(b.source_count),
          }),
        );
      }
      batchesBody.append(node);
    }
  }

  const cuBadge = $("#catchup-summary-badge");
  if ((cuSummary.channels_auth_expired || 0) > 0) {
    cuBadge.className = "badge danger";
    setI18n(cuBadge, "sources.catchupExpiredBadge", { enabled: cuSummary.channels_enabled, expired: cuSummary.channels_auth_expired });
  } else if ((cuSummary.channels_enabled || 0) > 0) {
    cuBadge.className = "badge success";
    setI18n(cuBadge, "sources.catchupBoundBadge", { enabled: cuSummary.channels_enabled });
  } else {
    cuBadge.className = "badge";
    setI18n(cuBadge, "sources.catchupUnboundBadge");
  }
  const cuBody = $("#catchup-batches-body");
  cuBody.replaceChildren();
  const cuBatches = cuSummary.batches || [];
  if (!cuBatches.length) {
    cuBody.innerHTML = `<p class="meta-row" data-i18n-html="sources.catchupEmptyHtml">${t("sources.catchupEmptyHtml")}</p>`;
  } else {
    const wrap = document.createElement("div");
    wrap.className = "data-table-wrap";
    wrap.innerHTML = `<table class="data-table">
      <thead><tr>
        <th data-i18n="sources.cuCol.batch">${esc(t("sources.cuCol.batch"))}</th>
        <th data-i18n="sources.cuCol.channels">${esc(t("sources.cuCol.channels"))}</th>
        <th data-i18n="sources.cuCol.window">${esc(t("sources.cuCol.window"))}</th>
        <th data-i18n="sources.cuCol.health">${esc(t("sources.cuCol.health"))}</th>
        <th data-i18n="sources.cuCol.updated">${esc(t("sources.cuCol.updated"))}</th>
        <th data-i18n="sources.cuCol.actions">${esc(t("sources.cuCol.actions"))}</th>
      </tr></thead>
      <tbody>${cuBatches.map(cb => `<tr>
        <td>${cb.batch_name === UNNAMED_CATCHUP_BATCH_RAW ? i18nSpan("sourceBatch.unnamedCatchup", null, "strong") : `<strong>${esc(cb.batch_name)}</strong>`}</td>
        <td ${i18nAttrs("common.countChannelsFull", { count: cb.channel_count })}>${esc(t("common.countChannelsFull", { count: cb.channel_count }))}</td>
        <td ${i18nAttrs("sources.cuDaysMode", { days: cb.days, mode: cb.mode })}>${esc(t("sources.cuDaysMode", { days: cb.days, mode: cb.mode }))}</td>
        <td>${cb.expired_count > 0 ? i18nSpan("sources.cuExpiredCount", { count: cb.expired_count }, "span", "badge danger") : i18nSpan("common.ok", null, "span", "badge success")}</td>
        <td data-i18n-dt="${esc(cb.auth_updated_at || "")}">${esc(formatDateTime(cb.auth_updated_at))}</td>
        <td><div class="table-actions">
          <button class="button small secondary" type="button" data-cu-refresh data-i18n="sources.cuRefreshBtn">${esc(t("sources.cuRefreshBtn"))}</button>
          <button class="button small danger" type="button" data-cu-clear="${esc(cb.batch_name)}" data-cu-count="${esc(cb.channel_count)}" data-i18n="sources.cuClearBtn">${esc(t("sources.cuClearBtn"))}</button>
        </div></td>
      </tr>`).join("")}</tbody></table>`;
    cuBody.append(wrap);
  }

  const boundRows = (page.items || []).filter(row => row.channel_id);
  const unbound = (page.items || []).filter(row => !row.channel_id);
  const activeBatch = batches.find(b => b.key === state.group) || (state.group ? { key: state.group, label: state.group } : null);
  const linesTitle = $("#source-lines-title");
  if (state.group) {
    setI18nUpdater(linesTitle, () => {
      linesTitle.textContent = t("sources.linesTitleBatch", { batch: formatSourceBatchLabel(activeBatch) });
    });
  } else {
    setI18n(linesTitle, "sources.linesTitle");
  }
  setI18n($("#source-count"), "sources.linesCount", { count: boundRows.length });

  const linesBody = $("#source-lines-body");
  linesBody.replaceChildren();
  if (!boundRows.length) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    tr.append(td);
    linesBody.append(tr);
    showEmpty(td, "sources.emptyLinesTitle", "sources.emptyLinesDetail", true);
  } else {
    for (const row of boundRows) {
      const node = cloneTemplate(view, "source-line-row");

      const ep = setCol(node, "endpoint", "");
      const topLine = document.createElement("div");
      topLine.className = "line-primary";
      const kindBadge = document.createElement("span");
      kindBadge.className = row.kind === "udpxy" ? "badge info" : "badge";
      setI18n(kindBadge, SOURCE_KIND_KEYS[row.kind] || "sourceKind.fallback");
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
          setI18nUpdater(cool, () => {
            cool.textContent = t("sources.cooldownUntil", { time: formatDateTime(row.early_exit_cooldown_until) });
          });
          ep.append(cool);
        }
      }

      const batchCell = setCol(node, "batch", "");
      const batchBtn = document.createElement("button");
      batchBtn.type = "button";
      batchBtn.className = "badge badge-button";
      batchBtn.dataset.batchFilter = row.group?.key || "";
      setI18nAttr(batchBtn, "title", "sources.clickFilterBatch");
      if (row.group && (row.group.key || row.group.label)) {
        const rowBatchKey = resolveSourceBatchLabelKey(row.group);
        if (rowBatchKey) setI18n(batchBtn, rowBatchKey);
        else batchBtn.textContent = row.group.label || row.group.key;
      } else {
        setI18n(batchBtn, "sources.otherOrigin");
      }
      batchCell.append(batchBtn);

      const chCell = setCol(node, "channel", "");
      const chTag = document.createElement("span");
      chTag.className = "channel-tag";
      chTag.textContent = row.channel_name || row.channel_id;
      const chIdSmall = document.createElement("small");
      chIdSmall.textContent = row.channel_id;
      chCell.append(chTag, chIdSmall);

      const roleCell = setCol(node, "role", "");
      const roleBadges = [];
      if (row.preferred) roleBadges.push(["sources.rolePreferred", "badge success"]);
      else if (row.current) roleBadges.push(["sources.roleCurrent", "badge warning"]);
      else roleBadges.push(["sources.roleBackup", "badge"]);
      if (row.locked && !row.preferred) roleBadges.push(["sources.roleLocked", "badge info"]);
      roleBadges.push([row.enabled ? "common.enabled" : "common.disabledPast", row.enabled ? "badge success" : "badge"]);
      for (const [key, cls] of roleBadges) {
        const b = setI18n(document.createElement("span"), key);
        b.className = cls;
        roleCell.append(b, " ");
      }

      const qCell = setCol(node, "quality", "");
      const qSpan = document.createElement("div");
      setI18nUpdater(qSpan, () => {
        const qLabel = (streamQualityLabel(row.quality) || "").replace(/^ · /, "");
        qSpan.textContent = qLabel;
        qSpan.hidden = !qLabel;
      });
      qCell.append(qSpan);
      if (row.recording_health) {
        const health = document.createElement("small");
        setI18n(health, "sources.stability", { score: row.recording_health.score, attempts: row.recording_health.attempts });
        qCell.append(health);
      }
      if (!row.quality && !row.recording_health) qCell.textContent = "—";

      const actions = $("[data-col='actions']", node);
      actions.append(actionButton("button small ghost", "sources.testBtn", { sourceTest: row.url, sourceName: row.label || row.channel_id, sourceId: row.source_id }));
      if (!row.preferred) {
        actions.append(actionButton("button small secondary", "sources.setPreferred", { sourcePreferred: row.source_id }));
        actions.append(actionButton("button small ghost", "sources.useTemp", { sourceUse: row.source_id }));
      }
      actions.append(actionButton("button small ghost", row.enabled ? "common.disable" : "common.enable", { sourceToggle: row.source_id, sourceEnabled: row.enabled ? "false" : "true" }));
      if (row.origin !== "seed") {
        actions.append(actionButton("button small secondary", "common.edit", { sourceEdit: row.source_id }));
        actions.append(actionButton("button small danger", "common.delete", { sourceDelete: row.source_id }));
      }
      linesBody.append(node);
    }
  }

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
      setI18n($("[data-col='kind']", node), SOURCE_KIND_KEYS[row.kind] || "sourceKind.fallback");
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
      const label = formatSourceBatchLabel({ key, label: prefBtn.dataset.batchLabel, origin: prefBtn.dataset.batchOrigin });
      const count = prefBtn.dataset.batchChannels || "";
      if (!confirm(t("sources.confirmBatchPreferred", { label, count }))) return;
      try {
        const res = await api("/api/sources/batches/preferred", { method: "POST", body: { batch_key: key } });
        toast(t("sources.batchPreferredToast", { count: res.updated_channels || 0, label }));
        appState.channels = null;
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
      return;
    }
    const toggleBtn = event.target.closest("[data-batch-toggle]");
    if (toggleBtn) {
      const key = toggleBtn.dataset.batchToggle;
      const label = formatSourceBatchLabel({ key, label: toggleBtn.dataset.batchLabel, origin: toggleBtn.dataset.batchOrigin });
      const enable = toggleBtn.dataset.batchEnable === "true";
      const action = t(enable ? "sources.batchEnable" : "sources.batchDisable");
      if (!confirm(t("sources.confirmBatchToggle", { action, label }))) return;
      try {
        const res = await api("/api/sources/batches/toggle", { method: "POST", body: { batch_key: key, enabled: enable } });
        toast(t("sources.batchToggledToast", { action: t(enable ? "common.enable" : "common.disable"), count: res.modified || 0 }));
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
      return;
    }
    const delBtn = event.target.closest("[data-batch-delete]");
    if (delBtn) {
      const key = delBtn.dataset.batchDelete;
      const label = formatSourceBatchLabel({ key, label: delBtn.dataset.batchLabel, origin: delBtn.dataset.batchOrigin });
      const count = delBtn.dataset.batchCount || "";
      if (!confirm(t("sources.confirmBatchDelete", { label, count }))) return;
      try {
        const res = await api("/api/sources/batches/delete", { method: "POST", body: { batch_key: key } });
        if (state.group === key) state.group = "";
        toast(t("sources.batchDeletedToast", { deleted: res.deleted || 0, channels: res.affected_channels || 0 }));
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
      const displayName = formatCatchupBatchLabel(bname);
      const count = cuClear.dataset.cuCount || "";
      if (!confirm(t("sources.confirmClearCatchup", { name: displayName, count }))) return;
      try {
        const res = await api("/api/sources/catchup/clear", { method: "POST", body: { batch_name: bname } });
        toast(t("sources.clearedCatchupToast", { count: res.cleared || 0 }));
        appState.channels = null;
        renderRoute();
      } catch (error) { toast(error.message, "error"); }
    }
  });

  bindSourceDelegation(page.items || [], channels);
}
