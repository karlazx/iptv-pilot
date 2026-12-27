"use strict";

const pipelineLabelKeys = {
  asr: "statusPage.stage.asr",
  live_asr: "statusPage.stage.live_asr",
  encoder: "statusPage.stage.encoder",
  llm: "statusPage.stage.llm",
};

function fillText(root, field, value) {
  const node = $(`[data-field="${field}"]`, root);
  if (node) node.textContent = value ?? "—";
}

function fillPipeline(view, pipeline) {
  const body = $("[data-field='pipeline']", view);
  const template = $("[data-template='pipeline-row']", view);
  for (const [name, row] of Object.entries(pipeline || {})) {
    const node = template.content.cloneNode(true);
    const stageEl = $("[data-col='stage']", node);
    if (pipelineLabelKeys[name]) setI18n(stageEl, pipelineLabelKeys[name]);
    else stageEl.textContent = name;
    const pendingEl = $("[data-col='pending']", node);
    const pending = String(row.pending ?? 0);
    if (row.retrying) setI18n(pendingEl, "statusPage.pendingRetrying", { pending, retrying: row.retrying });
    else pendingEl.textContent = pending;
    $("[data-col='active']", node).textContent = String(row.active ?? 0);
    $("[data-col='blocked']", node).textContent = String(row.blocked || 0);
    $("[data-col='failed']", node).textContent = String(row.failed ?? 0);
    const badge = $("[data-col='state-badge']", node);
    if (row.stalled) {
      badge.classList.add("danger");
      setI18n(badge, "statusPage.stateStalled");
    } else if (row.draining) {
      badge.classList.add("success");
      setI18n(badge, "statusPage.stateDraining");
    } else if (row.disabled) {
      setI18n(badge, "common.off");
    } else if (row.window_deferred) {
      if (row.window_label) setI18n(badge, "statusPage.stateWindowDeferredLabel", { label: row.window_label });
      else setI18n(badge, "statusPage.stateWindowDeferred");
    } else {
      badge.classList.add("success");
      setI18n(badge, "common.ok");
    }
    setDateNode($("[data-col='last']", node), row.last_success_at);
    body.append(node);
  }
}

function fillEvents(view, items) {
  const body = $("[data-field='events']", view);
  if (!items.length) return;
  $("[data-empty='events']", body).remove();
  const template = $("[data-template='event-row']", view);
  for (const row of items) {
    const node = template.content.cloneNode(true);
    $("[data-col='provider']", node).textContent = row.provider || "";
    const badge = $("[data-col='status']", node);
    badge.textContent = row.status || "";
    if (row.status === "delivered") badge.classList.add("success");
    if (row.status === "failed") badge.classList.add("danger");
    setDateNode($("[data-col='updated']", node), row.updated_at);
    body.append(node);
  }
}

function fillNormalizer(view, pool) {
  const channels = pool?.channels || [];
  const max = pool?.max_concurrency ?? 2;
  setI18n($("[data-field='normalizer-count']", view), "statusPage.normalizerCount", { used: channels.length, max });
  if (!channels.length) return;
  const container = $("[data-field='normalizer']", view);
  $("[data-empty='normalizer']", container).hidden = true;
  const template = $("[data-template='normalizer-row']", view);
  for (const row of channels) {
    const node = template.content.cloneNode(true);
    $("[data-col='name']", node).textContent = row.name || "";
    const badge = $("[data-col='health']", node);
    if (row.healthy === true) {
      badge.classList.add("success");
      setI18n(badge, "statusPage.normalizerHealthy");
    } else if (row.healthy === false) {
      badge.classList.add("danger");
      setI18n(badge, "statusPage.normalizerUnhealthy");
    } else {
      setI18n(badge, "common.unknown");
    }
    setDateNode($("[data-col='measured']", node), row.measured_at);
    container.append(node);
  }
}

async function renderStatus() {
  const viewToken = appState.renderToken;
  const [status, eventPage, health] = await Promise.all([
    api("/api/system/status"),
    loadLibrary("push-events"),
    api("/health"),
  ]);
  if (viewToken !== appState.renderToken) return;
  const view = await mountPage("status");
  if (viewToken !== appState.renderToken) return;
  const recordingTotal = Object.values(status.recordings_by_status || {}).reduce((sum, value) => sum + value, 0);
  fillText(view, "channels", status.channels);
  fillText(view, "epg", status.epg_programs);
  fillText(view, "subscriptions", status.subscriptions);
  fillText(view, "recordings", recordingTotal);
  fillPipeline(view, status.pipeline);
  fillLibraryForm("push-events", eventPage);
  setI18n($("[data-field='event-count']", view), "common.countItems", { count: eventPage.items.length });
  fillEvents(view, eventPage.items);
  bindLibrary("push-events", eventPage);
  fillNormalizer(view, status.normalizer_pool);
  const cu = status.catchup || {};
  const cuBadge = $("[data-field='catchup-badge']", view);
  if (cuBadge) {
    if (!cu.enabled) {
      setI18n(cuBadge, "common.off");
    } else if ((cu.channels_auth_expired || 0) > 0) {
      cuBadge.classList.add("danger");
      setI18n(cuBadge, "statusPage.catchupAuthExpiredBadge", { count: cu.channels_auth_expired });
    } else {
      cuBadge.classList.add("success");
      setI18n(cuBadge, "common.ok");
    }
  }
  const cuChannelsEl = $("[data-field='catchup-channels']", view);
  setI18nUpdater(cuChannelsEl, () => {
    const suffix = (cu.channels_auth_expired || 0) > 0
      ? t("statusPage.catchupExpiredSuffix", { count: cu.channels_auth_expired })
      : "";
    cuChannelsEl.textContent = `${t("common.countChannels", { count: cu.channels_enabled ?? 0 })}${suffix}`;
  });
  setI18n($("[data-field='catchup-queue']", view), "statusPage.catchupQueue", {
    queued: cu.queued ?? 0,
    running: cu.running ?? 0,
    failed: cu.failed ?? 0,
  });
  const cuLastEl = $("[data-field='catchup-last']", view);
  if (cu.last_completed_at) {
    setI18nUpdater(cuLastEl, () => {
      const speedInfo = cu.last_speed_mbps != null
        ? ` · ${cu.last_speed_mbps} MB/s${cu.last_realtime_x ? ` (${cu.last_realtime_x}×)` : ""}`
        : "";
      cuLastEl.textContent = `${formatDateTime(cu.last_completed_at)}${speedInfo}`;
    });
  } else {
    setI18n(cuLastEl, "statusPage.noneYet");
  }
  const lc = status.media_lifecycle || {};
  const lcBadge = $("[data-field='lifecycle-badge']", view);
  if (lcBadge) {
    if (lc.enabled) {
      lcBadge.classList.add("success");
      setI18n(lcBadge, "common.on");
    } else {
      setI18n(lcBadge, "common.off");
    }
  }
  const lcPolicyEl = $("[data-field='lifecycle-policy']", view);
  if (lc.enabled) {
    setI18n(lcPolicyEl, "statusPage.lifecyclePolicyOn", {
      hours: Math.round((lc.interval_seconds || 86400) / 3600),
      days: lc.retention_days || 0,
      gib: lc.min_free_gib ?? 20,
      limit: lc.batch_limit ?? 20,
    });
  } else {
    setI18n(lcPolicyEl, "statusPage.lifecyclePolicyOff");
  }
  setI18n($("[data-field='lifecycle-total']", view), "statusPage.lifecycleTotal", {
    purged: lc.total_purged ?? 0,
    freed: formatBytes(lc.total_freed_bytes ?? 0),
    existing: lc.purged_recordings ?? 0,
  });
  const lcLastEl = $("[data-field='lifecycle-last']", view);
  if (lc.last_run_at) {
    setI18nUpdater(lcLastEl, () => {
      lcLastEl.textContent = t("statusPage.lifecycleLastRun", {
        time: formatDateTime(lc.last_run_at),
        count: lc.last_purged ?? 0,
        freed: formatBytes(lc.last_freed_bytes ?? 0),
      });
    });
  } else {
    setI18n(lcLastEl, "statusPage.lifecycleNever");
  }
  fillText(view, "lifecycle-disk", lc.free_bytes != null ? `${formatBytes(lc.free_bytes)} / ${formatBytes(lc.total_bytes)}` : "—");
  setDateNode($("[data-field='health-time']", view), health.time);
  setDateNode($("[data-field='latest-summary']", view), status.latest_summary_at);
}
