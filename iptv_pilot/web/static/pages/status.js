"use strict";

const pipelineLabels = {
  asr: "录后转写",
  live_asr: "实时转写",
  encoder: "录像压缩",
  llm: "节目摘要",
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
    $("[data-col='stage']", node).textContent = pipelineLabels[name] || name;
    const pending = String(row.pending ?? 0);
    $("[data-col='pending']", node).textContent = row.retrying ? `${pending}（退避 ${row.retrying}）` : pending;
    $("[data-col='active']", node).textContent = String(row.active ?? 0);
    $("[data-col='blocked']", node).textContent = String(row.blocked || 0);
    $("[data-col='failed']", node).textContent = String(row.failed ?? 0);
    const badge = $("[data-col='state-badge']", node);
    if (row.stalled) {
      badge.classList.add("danger");
      badge.textContent = "进度异常";
    } else if (row.draining) {
      badge.classList.add("success");
      badge.textContent = "等待维护";
    } else if (row.disabled) {
      badge.textContent = "已关闭";
    } else if (row.window_deferred) {
      badge.textContent = row.window_label ? `等待时段（${row.window_label}）` : "等待时段";
    } else {
      badge.classList.add("success");
      badge.textContent = "正常";
    }
    $("[data-col='last']", node).textContent = formatDateTime(row.last_success_at);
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
    $("[data-col='updated']", node).textContent = formatDateTime(row.updated_at);
    body.append(node);
  }
}

function fillNormalizer(view, pool) {
  const channels = pool?.channels || [];
  const max = pool?.max_concurrency ?? 2;
  fillText(view, "normalizer-count", `${channels.length}/${max} 路`);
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
      badge.textContent = "健康";
    } else if (row.healthy === false) {
      badge.classList.add("danger");
      badge.textContent = "异常";
    } else {
      badge.textContent = "未知";
    }
    $("[data-col='measured']", node).textContent = formatDateTime(row.measured_at);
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
  fillText(view, "event-count", `${eventPage.items.length} 条`);
  fillEvents(view, eventPage.items);
  bindLibrary("push-events", eventPage);
  fillNormalizer(view, status.normalizer_pool);
  const cu = status.catchup || {};
  const cuBadge = $("[data-field='catchup-badge']", view);
  if (cuBadge) {
    if (!cu.enabled) {
      cuBadge.textContent = "已关闭";
    } else if ((cu.channels_auth_expired || 0) > 0) {
      cuBadge.classList.add("danger");
      cuBadge.textContent = `鉴权失效 ${cu.channels_auth_expired} 个`;
    } else {
      cuBadge.classList.add("success");
      cuBadge.textContent = "正常";
    }
  }
  fillText(
    view,
    "catchup-channels",
    `${cu.channels_enabled ?? 0} 个${(cu.channels_auth_expired || 0) > 0 ? `（失效 ${cu.channels_auth_expired} 个）` : ""}`,
  );
  fillText(
    view,
    "catchup-queue",
    `排队 ${cu.queued ?? 0} · 下载中 ${cu.running ?? 0} · 失败 ${cu.failed ?? 0}`,
  );
  const speedInfo = cu.last_speed_mbps != null
    ? ` · ${cu.last_speed_mbps} MB/s${cu.last_realtime_x ? ` (${cu.last_realtime_x}×)` : ""}`
    : "";
  fillText(
    view,
    "catchup-last",
    cu.last_completed_at ? `${formatDateTime(cu.last_completed_at)}${speedInfo}` : "暂无",
  );
  const lc = status.media_lifecycle || {};
  const lcBadge = $("[data-field='lifecycle-badge']", view);
  if (lcBadge) {
    if (lc.enabled) { lcBadge.classList.add("success"); lcBadge.textContent = "已开启"; }
    else { lcBadge.textContent = "已关闭"; }
  }
  fillText(view, "lifecycle-policy", lc.enabled
    ? `每 ${Math.round((lc.interval_seconds || 86400) / 3600)}h 巡检 · 保留 ${lc.retention_days || 0} 天 · 水位 ${lc.min_free_gib ?? 20} GiB · 单轮 ≤${lc.batch_limit ?? 20}`
    : "默认关闭，仅手动开启后生效");
  fillText(view, "lifecycle-total", `${lc.total_purged ?? 0} 条 · 释放 ${formatBytes(lc.total_freed_bytes ?? 0)} · 现存 purged ${lc.purged_recordings ?? 0} 条`);
  fillText(view, "lifecycle-last", lc.last_run_at ? `${formatDateTime(lc.last_run_at)}（回收 ${lc.last_purged ?? 0} 条 / ${formatBytes(lc.last_freed_bytes ?? 0)}）` : "尚未巡检");
  fillText(view, "lifecycle-disk", lc.free_bytes != null ? `${formatBytes(lc.free_bytes)} / ${formatBytes(lc.total_bytes)}` : "—");
  fillText(view, "health-time", formatDateTime(health.time));
  fillText(view, "latest-summary", formatDateTime(status.latest_summary_at));
}
