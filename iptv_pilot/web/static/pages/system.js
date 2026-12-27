"use strict";

function setFormValue(form, name, value) {
  const field = form.elements.namedItem(name);
  if (field) field.value = value ?? "";
}

function mLabel(section, field, fallback) {
  const key = `managed.${section}.${field}`;
  return window.IPTVI18n?.hasKey(key) ? t(key) : fallback;
}

function mTip(section, field, fallback = "") {
  const key = `managed.${section}.${field}_tip`;
  return window.IPTVI18n?.hasKey(key) ? key : fallback;
}

function managedPanelsHtml(managed) {
  if (!managed) return "";
  const llm = managed.llm || {};
  const asr = managed.asr || {};
  const epg = managed.epg || {};
  const recordingRuntime = managed.recording_runtime || {};
  const catchup = managed.catchup || {};
  const liveAnalysis = managed.live_analysis || {};
  const streamQuality = managed.stream_quality || {};
  const embedding = managed.embedding || {};
  const media = managed.media || {};
  const mediaLifecycle = managed.media_lifecycle || {};
  const liveNormalize = managed.live_normalize || {};
  const pushRuntime = managed.push_runtime || {};
  const proxy = managed.outbound_proxy || {};
  const yesNo = [["true", "common.yes"], ["false", "common.no"]];
  const boolSelect = (sec, name, val) => managedSelect(
    `${sec}.${name}`,
    name,
    val ? "true" : "false",
    yesNo,
    mTip(sec, name),
    true,
  ).replace('<select class="select"', '<select class="select" data-bool="1"');

  return [
    managedPanel("outbound_proxy", [
      managedInput("outbound_proxy.http_proxy", "http_proxy", proxy.http_proxy, "text", 'placeholder="http://host:port"', mTip("outbound_proxy", "http_proxy")),
      managedInput("outbound_proxy.https_proxy", "https_proxy", proxy.https_proxy, "text", 'placeholder="http://host:port"', mTip("outbound_proxy", "https_proxy")),
      managedInput("outbound_proxy.no_proxy", "no_proxy", proxy.no_proxy, "text", 'placeholder="localhost,mongodb"', mTip("outbound_proxy", "no_proxy")),
    ].join("")),
    managedPanel("llm", [
      managedSelect("llm.provider", "provider", llm.provider, (llm.supported_providers || ["mock", "ark", "openai", "custom"]).map(v => [v, v]), mTip("llm", "provider")),
      managedInput("llm.model", "model", llm.model),
      managedSelect("llm.reasoning_effort", "reasoning_effort", llm.reasoning_effort, (llm.supported_efforts || [""]).map(v => [v, v || "managed.llm.reasoning_effort_default"]), mTip("llm", "reasoning_effort"), true),
      managedSecret("llm.api_key", "api_key", llm.has_api_key, mTip("llm", "api_key")),
      managedInput("llm.base_url", "base_url", llm.base_url, "text", "", mTip("llm", "base_url")),
      managedSecret("llm.ark_api_key", "ark_api_key", llm.has_ark_api_key),
      managedInput("llm.ark_base_url", "ark_base_url", llm.ark_base_url),
      managedSecret("llm.openai_api_key", "openai_api_key", llm.has_openai_api_key),
      managedInput("llm.openai_base_url", "openai_base_url", llm.openai_base_url),
      managedInput("llm.timeout_seconds", "timeout_seconds", llm.timeout_seconds, "number", 'min="5"', mTip("llm", "timeout_seconds")),
      managedInput("llm.max_input_chars", "max_input_chars", llm.max_input_chars, "number", 'min="2000"', mTip("llm", "max_input_chars")),
      managedInput("llm.max_retries", "max_retries", llm.max_retries, "number", 'min="0"'),
      managedInput("llm.poll_seconds", "poll_seconds", llm.poll_seconds, "number", 'min="1" step="0.1"', mTip("llm", "poll_seconds")),
      managedInput("llm.stale_seconds", "stale_seconds", llm.stale_seconds, "number", 'min="30"', mTip("llm", "stale_seconds")),
    ].join("")),
    managedPanel("asr", [
      managedSelect("asr.backend", "backend", asr.backend, (asr.supported_backends || []).map(v => [v, v]), mTip("asr", "backend")),
      managedSelect("asr.device", "device", asr.device, (asr.supported_devices || []).map(v => [v, v]), mTip("asr", "device")),
      managedInput("asr.model", "model", asr.model, "text", "", mTip("asr", "model")),
      managedInput("asr.language", "language", asr.language, "text", `data-i18n-placeholder="managed.asr.language_placeholder" placeholder="${esc(t("managed.asr.language_placeholder"))}"`, mTip("asr", "language")),
      managedInput("asr.chunk_seconds", "chunk_seconds", asr.chunk_seconds, "number", "", mTip("asr", "chunk_seconds")),
      managedInput("asr.poll_seconds", "poll_seconds", asr.poll_seconds, "number", 'step="0.1"'),
      managedInput("asr.max_retries", "max_retries", asr.max_retries, "number"),
      managedInput("asr.stale_seconds", "stale_seconds", asr.stale_seconds, "number", "", mTip("asr", "stale_seconds")),
      managedInput("asr.job_timeout_seconds", "job_timeout_seconds", asr.job_timeout_seconds, "number", "", mTip("asr", "job_timeout_seconds")),
      managedInput("asr.cpu_threads", "cpu_threads", asr.cpu_threads, "number", "", mTip("asr", "cpu_threads")),
      managedInput("asr.compute_type", "compute_type", asr.compute_type, "text", "", mTip("asr", "compute_type")),
      managedInput("asr.gpu_compute_type", "gpu_compute_type", asr.gpu_compute_type, "text", "", mTip("asr", "gpu_compute_type")),
    ].join("")),
    managedPanel("epg", [
      managedInput("epg.urls", "urls", epg.urls),
      managedInput("epg.refresh_minutes", "refresh_minutes", epg.refresh_minutes, "number"),
      managedInput("epg.request_timeout", "request_timeout", epg.request_timeout, "number", 'step="0.1"'),
    ].join("")),
    managedPanel("recording_runtime", [
      managedInput("recording_runtime.scheduler_interval_seconds", "scheduler_interval_seconds", recordingRuntime.scheduler_interval_seconds, "number", "", mTip("recording_runtime", "scheduler_interval_seconds")),
      managedInput("recording_runtime.scheduler_horizon_minutes", "scheduler_horizon_minutes", recordingRuntime.scheduler_horizon_minutes, "number", "", mTip("recording_runtime", "scheduler_horizon_minutes")),
      managedInput("recording_runtime.pre_roll_seconds", "pre_roll_seconds", recordingRuntime.pre_roll_seconds, "number", "", mTip("recording_runtime", "pre_roll_seconds")),
      managedInput("recording_runtime.post_roll_seconds", "post_roll_seconds", recordingRuntime.post_roll_seconds, "number", "", mTip("recording_runtime", "post_roll_seconds")),
      managedInput("recording_runtime.poll_seconds", "poll_seconds", recordingRuntime.poll_seconds, "number", 'step="0.1"'),
      managedInput("recording_runtime.concurrency", "concurrency", recordingRuntime.concurrency, "number", "", mTip("recording_runtime", "concurrency")),
      managedInput("recording_runtime.max_per_channel", "max_per_channel", recordingRuntime.max_per_channel, "number", "", mTip("recording_runtime", "max_per_channel")),
      managedInput("recording_runtime.lease_seconds", "lease_seconds", recordingRuntime.lease_seconds, "number", "", mTip("recording_runtime", "lease_seconds")),
      managedInput("recording_runtime.heartbeat_seconds", "heartbeat_seconds", recordingRuntime.heartbeat_seconds, "number"),
      managedInput("recording_runtime.late_grace_seconds", "late_grace_seconds", recordingRuntime.late_grace_seconds, "number", "", mTip("recording_runtime", "late_grace_seconds")),
      managedInput("recording_runtime.min_window_seconds", "min_window_seconds", recordingRuntime.min_window_seconds, "number", "", mTip("recording_runtime", "min_window_seconds")),
      managedInput("recording_runtime.min_bytes", "min_bytes", recordingRuntime.min_bytes, "number", "", mTip("recording_runtime", "min_bytes")),
      managedInput("recording_runtime.max_retries", "max_retries", recordingRuntime.max_retries, "number"),
      managedInput("recording_runtime.retry_min_fraction", "retry_min_fraction", recordingRuntime.retry_min_fraction, "number", 'step="0.01"', mTip("recording_runtime", "retry_min_fraction")),
      managedInput("recording_runtime.retry_delay_seconds", "retry_delay_seconds", recordingRuntime.retry_delay_seconds, "number", 'step="0.1"'),
      managedInput("recording_runtime.retry_upstream_delay_seconds", "retry_upstream_delay_seconds", recordingRuntime.retry_upstream_delay_seconds, "number", 'step="0.1"', mTip("recording_runtime", "retry_upstream_delay_seconds")),
      managedInput("recording_runtime.source_retries", "source_retries", recordingRuntime.source_retries, "number"),
      managedInput("recording_runtime.max_source_switches", "max_source_switches", recordingRuntime.max_source_switches, "number", "", mTip("recording_runtime", "max_source_switches")),
      managedInput("recording_runtime.retry_switch_delay_seconds", "retry_switch_delay_seconds", recordingRuntime.retry_switch_delay_seconds, "number", 'step="0.1"'),
      managedInput("recording_runtime.min_duration_ratio", "min_duration_ratio", recordingRuntime.min_duration_ratio, "number", 'step="0.01"', mTip("recording_runtime", "min_duration_ratio")),
      managedInput("recording_runtime.source_primary_retry_seconds", "source_primary_retry_seconds", recordingRuntime.source_primary_retry_seconds, "number", 'step="0.1"', mTip("recording_runtime", "source_primary_retry_seconds")),
      managedInput("recording_runtime.source_primary_fail_threshold", "source_primary_fail_threshold", recordingRuntime.source_primary_fail_threshold, "number", "", mTip("recording_runtime", "source_primary_fail_threshold")),
      managedInput("recording_runtime.source_early_exit_cooldown_minutes", "source_early_exit_cooldown_minutes", recordingRuntime.source_early_exit_cooldown_minutes, "number", "", mTip("recording_runtime", "source_early_exit_cooldown_minutes")),
      managedInput("recording_runtime.source_cooldown_clear_min_seconds", "source_cooldown_clear_min_seconds", recordingRuntime.source_cooldown_clear_min_seconds, "number", "", mTip("recording_runtime", "source_cooldown_clear_min_seconds")),
      managedInput("recording_runtime.source_min_health_score", "source_min_health_score", recordingRuntime.source_min_health_score, "number", "", mTip("recording_runtime", "source_min_health_score")),
      managedInput("recording_runtime.capture_stall_timeout_seconds", "capture_stall_timeout_seconds", recordingRuntime.capture_stall_timeout_seconds, "number", "", mTip("recording_runtime", "capture_stall_timeout_seconds")),
      managedInput("recording_runtime.encode_concurrency", "encode_concurrency", recordingRuntime.encode_concurrency, "number", "", mTip("recording_runtime", "encode_concurrency")),
      managedInput("recording_runtime.encode_poll_seconds", "encode_poll_seconds", recordingRuntime.encode_poll_seconds, "number", 'step="0.1"', mTip("recording_runtime", "encode_poll_seconds")),
      managedInput("recording_runtime.encode_lease_seconds", "encode_lease_seconds", recordingRuntime.encode_lease_seconds, "number", "", mTip("recording_runtime", "encode_lease_seconds")),
      managedInput("recording_runtime.encode_max_retries", "encode_max_retries", recordingRuntime.encode_max_retries, "number", "", mTip("recording_runtime", "encode_max_retries")),
      managedInput("recording_runtime.encode_min_duration_ratio", "encode_min_duration_ratio", recordingRuntime.encode_min_duration_ratio, "number", 'step="0.01"', mTip("recording_runtime", "encode_min_duration_ratio")),
      boolSelect("recording_runtime", "encode_backlog", recordingRuntime.encode_backlog),
    ].join("")),
    managedPanel("catchup", [
      boolSelect("catchup", "enabled", catchup.enabled !== false),
      managedInput("catchup.settle_seconds", "settle_seconds", catchup.settle_seconds, "number", 'min="0" max="1800"', mTip("catchup", "settle_seconds")),
      managedInput("catchup.job_concurrency", "job_concurrency", catchup.job_concurrency, "number", 'min="1" max="2"', mTip("catchup", "job_concurrency")),
      managedInput("catchup.segment_concurrency", "segment_concurrency", catchup.segment_concurrency, "number", 'min="4" max="32"', mTip("catchup", "segment_concurrency")),
      managedInput("catchup.default_timezone", "default_timezone", catchup.default_timezone, "text", 'placeholder="Asia/Shanghai"', mTip("catchup", "default_timezone")),
      managedInput("catchup.segment_timeout_seconds", "segment_timeout_seconds", catchup.segment_timeout_seconds, "number", 'min="5" max="120" step="1"'),
      managedInput("catchup.max_retries", "max_retries", catchup.max_retries, "number", 'min="0" max="10"'),
      managedInput("catchup.min_coverage_ratio", "min_coverage_ratio", catchup.min_coverage_ratio, "number", 'min="0.5" max="1" step="0.01"', mTip("catchup", "min_coverage_ratio")),
      managedInput("catchup.auth_alert_cooldown_hours", "auth_alert_cooldown_hours", catchup.auth_alert_cooldown_hours, "number", 'min="1" max="72"', mTip("catchup", "auth_alert_cooldown_hours")),
    ].join("")),
    managedPanel("live_analysis", [
      boolSelect("live_analysis", "live_asr_enabled", liveAnalysis.live_asr_enabled),
      managedInput("live_analysis.live_asr_chunk_seconds", "live_asr_chunk_seconds", liveAnalysis.live_asr_chunk_seconds, "number", "", mTip("live_analysis", "live_asr_chunk_seconds")),
      managedInput("live_analysis.live_summary_interval_seconds", "live_summary_interval_seconds", liveAnalysis.live_summary_interval_seconds, "number", "", mTip("live_analysis", "live_summary_interval_seconds")),
      managedInput("live_analysis.live_audio_min_free_bytes", "live_audio_min_free_bytes", liveAnalysis.live_audio_min_free_bytes, "number", "", mTip("live_analysis", "live_audio_min_free_bytes")),
    ].join("")),
    managedPanel("stream_quality", [
      boolSelect("stream_quality", "enabled", streamQuality.enabled),
      boolSelect("stream_quality", "pause_during_recording", streamQuality.pause_during_recording),
      boolSelect("stream_quality", "only_auto_channels", streamQuality.only_auto_channels),
      boolSelect("stream_quality", "skip_udpxy", streamQuality.skip_udpxy),
      managedInput("stream_quality.per_host_delay_seconds", "per_host_delay_seconds", streamQuality.per_host_delay_seconds, "number", 'step="0.5"', mTip("stream_quality", "per_host_delay_seconds")),
      managedInput("stream_quality.sample_count", "sample_count", streamQuality.sample_count, "number"),
      managedInput("stream_quality.timeout_seconds", "timeout_seconds", streamQuality.timeout_seconds, "number", 'step="0.1"'),
      managedInput("stream_quality.workers", "workers", streamQuality.workers, "number"),
      managedInput("stream_quality.interval_seconds", "interval_seconds", streamQuality.interval_seconds, "number", 'step="1"'),
    ].join("")),
    managedPanel("embedding", [
      managedSelect("embedding.backend", "backend", embedding.backend, (embedding.supported_backends || ["none", "sentence_transformers"]).map(v => [v, v]), mTip("embedding", "backend")),
      managedInput("embedding.model", "model", embedding.model),
      managedInput("embedding.dimensions", "dimensions", embedding.dimensions, "number", "", mTip("embedding", "dimensions")),
    ].join("")),
    managedPanel("media", [
      managedInput("media.cache_max_bytes", "cache_max_bytes", media.cache_max_bytes, "number", "", mTip("media", "cache_max_bytes")),
      managedInput("media.remux_timeout_seconds", "remux_timeout_seconds", media.remux_timeout_seconds, "number", "", mTip("media", "remux_timeout_seconds")),
      managedInput("media.live_token_ttl_seconds", "live_token_ttl_seconds", media.live_token_ttl_seconds, "number", "", mTip("media", "live_token_ttl_seconds")),
      managedInput("media.live_proxy_timeout_seconds", "live_proxy_timeout_seconds", media.live_proxy_timeout_seconds, "number", 'step="0.1"', mTip("media", "live_proxy_timeout_seconds")),
      managedInput("media.queue_wait_warning_seconds", "queue_wait_warning_seconds", media.queue_wait_warning_seconds, "number", "", mTip("media", "queue_wait_warning_seconds")),
      managedInput("media.queue_progress_warning_seconds", "queue_progress_warning_seconds", media.queue_progress_warning_seconds, "number", "", mTip("media", "queue_progress_warning_seconds")),
    ].join("")),
    managedPanel("media_lifecycle", [
      boolSelect("media_lifecycle", "enabled", mediaLifecycle.enabled),
      managedInput("media_lifecycle.interval_seconds", "interval_seconds", mediaLifecycle.interval_seconds, "number", 'min="3600" max="604800"', mTip("media_lifecycle", "interval_seconds")),
      managedInput("media_lifecycle.retention_days", "retention_days", mediaLifecycle.retention_days, "number", 'min="0" max="3650"', mTip("media_lifecycle", "retention_days")),
      managedInput("media_lifecycle.min_free_gib", "min_free_gib", mediaLifecycle.min_free_gib, "number", 'min="0" step="0.5"', mTip("media_lifecycle", "min_free_gib")),
      managedInput("media_lifecycle.batch_limit", "batch_limit", mediaLifecycle.batch_limit, "number", 'min="1" max="500"', mTip("media_lifecycle", "batch_limit")),
    ].join("")),
    managedPanel("live_normalize", [
      managedInput("live_normalize.channels", "channels", liveNormalize.channels, "text", `data-i18n-placeholder="managed.live_normalize.channels_placeholder" placeholder="${esc(t("managed.live_normalize.channels_placeholder"))}"`),
      managedInput("live_normalize.max_channels", "max_channels", liveNormalize.max_channels, "number"),
      managedInput("live_normalize.stale_seconds", "stale_seconds", liveNormalize.stale_seconds, "number"),
      managedInput("live_normalize.fps", "fps", liveNormalize.fps, "number"),
      managedInput("live_normalize.width", "width", liveNormalize.width, "number"),
      managedInput("live_normalize.height", "height", liveNormalize.height, "number"),
      managedInput("live_normalize.video_bitrate", "video_bitrate", liveNormalize.video_bitrate, "text", "", mTip("live_normalize", "video_bitrate")),
      managedInput("live_normalize.video_maxrate", "video_maxrate", liveNormalize.video_maxrate, "text", "", mTip("live_normalize", "video_maxrate")),
      managedInput("live_normalize.video_bufsize", "video_bufsize", liveNormalize.video_bufsize, "text", "", mTip("live_normalize", "video_bufsize")),
      managedInput("live_normalize.hls_list_size", "hls_list_size", liveNormalize.hls_list_size, "number", "", mTip("live_normalize", "hls_list_size")),
      managedInput("live_normalize.hls_delete_threshold", "hls_delete_threshold", liveNormalize.hls_delete_threshold, "number", "", mTip("live_normalize", "hls_delete_threshold")),
      managedInput("live_normalize.max_track_duration_seconds", "max_track_duration_seconds", liveNormalize.max_track_duration_seconds, "number", 'step="0.1"', mTip("live_normalize", "max_track_duration_seconds")),
      managedInput("live_normalize.max_av_drift_seconds", "max_av_drift_seconds", liveNormalize.max_av_drift_seconds, "number", 'step="0.1"', mTip("live_normalize", "max_av_drift_seconds")),
      managedInput("live_normalize.publish_interval", "publish_interval", liveNormalize.publish_interval, "number", 'step="0.1"', mTip("live_normalize", "publish_interval")),
      managedInput("live_normalize.publish_prebuffer", "publish_prebuffer", liveNormalize.publish_prebuffer, "number", "", mTip("live_normalize", "publish_prebuffer")),
      managedInput("live_normalize.max_invalid_segments", "max_invalid_segments", liveNormalize.max_invalid_segments, "number", "", mTip("live_normalize", "max_invalid_segments")),
    ].join("")),
    managedPanel("push_runtime", [
      managedInput("push_runtime.poll_seconds", "poll_seconds", pushRuntime.poll_seconds, "number", 'step="0.1"', mTip("push_runtime", "poll_seconds")),
      managedInput("push_runtime.max_retries", "max_retries", pushRuntime.max_retries, "number", "", mTip("push_runtime", "max_retries")),
    ].join("")),
  ].join("");
}

async function renderSystem() {
  const viewToken = appState.renderToken;
  const [buffer, push, encoding, transcriptDisplay, managed] = await Promise.all([
    api("/api/settings/buffer"),
    api("/api/settings/push").catch(() => null),
    api("/api/settings/recording").catch(() => null),
    api("/api/settings/transcript").catch(() => null),
    api("/api/settings/managed").catch(() => null),
  ]);
  if (viewToken !== appState.renderToken) return;
  await mountPage("system");
  if (viewToken !== appState.renderToken) return;
  $("#watch-settings-links").hidden = !document.body.classList.contains("watch-enabled");
  if (transcriptDisplay) {
    $("#transcript-panel").hidden = false;
    setFormValue($("#transcript-display-form"), "script", transcriptDisplay.script || "simplified");
  }
  const profileSelect = $("#buffer-profile-select");
  profileSelect.replaceChildren();
  for (const row of Object.values(buffer.profiles || {})) {
    const option = document.createElement("option");
    option.value = row.key;
    const labelKey = `system.buffer.${row.key}`;
    setI18nUpdater(option, () => {
      const label = window.IPTVI18n.hasKey(labelKey) ? t(labelKey) : row.label;
      option.textContent = t("system.bufferOption", { label, duration: row.buffer_duration, sync: row.live_sync });
    });
    option.selected = row.key === buffer.profile;
    profileSelect.append(option);
  }
  $("#buffer-profile-badge").textContent = buffer.profile || "";
  const pushEmail = push?.email || {};
  const pushForm = $("#push-form");
  setFormValue(pushForm, "provider", push?.provider || "none");
  setFormValue(pushForm, "recipient", pushEmail.recipient || "");
  setFormValue(pushForm, "host", pushEmail.host || "");
  setFormValue(pushForm, "port", pushEmail.port ?? 465);
  setFormValue(pushForm, "username", pushEmail.username || "");
  setFormValue(pushForm, "sender", pushEmail.sender || "");
  setFormValue(pushForm, "use_ssl", pushEmail.use_ssl === false ? "false" : "true");
  setFormValue(pushForm, "web_base_url", push?.web_base_url || "");
  setI18nAttr(pushForm.elements.password, "placeholder", pushEmail.has_password ? "system.secretSaved" : "system.secretUnset");
  setI18n($("#push-provider-badge"), push?.provider === "email" ? "system.pushBadgeEmail" : "common.off");
  const encodingForm = $("#encoding-form");
  setFormValue(encodingForm, "enabled", encoding?.enabled === false ? "false" : "true");
  setFormValue(encodingForm, "backend", encoding?.backend || "auto");
  setFormValue(encodingForm, "height", String(encoding?.height ?? 720));
  setFormValue(encodingForm, "crf", encoding?.crf ?? 26);
  setFormValue(encodingForm, "preset", encoding?.preset || "veryfast");
  setFormValue(encodingForm, "cpu_threads", encoding?.cpu_threads ?? 2);
  setFormValue(encodingForm, "schedule_enabled", encoding?.schedule_enabled === true ? "true" : "false");
  setFormValue(encodingForm, "schedule_start", encoding?.schedule_start || "01:00");
  setFormValue(encodingForm, "schedule_end", encoding?.schedule_end || "06:30");
  setFormValue(encodingForm, "keep_original", encoding?.keep_original === true ? "true" : "false");
  setFormValue(encodingForm, "skip_if_larger", encoding?.skip_if_larger === false ? "false" : "true");
  const encBadge = $("#encoding-badge");
  setI18nUpdater(encBadge, () => {
    if (encoding?.enabled === false) {
      encBadge.textContent = t("common.off");
    } else {
      const backendText = encoding?.backend === "vaapi" ? "VAAPI" : encoding?.backend === "cpu" ? "CPU" : t("system.encBackendAutoShort");
      const windowText = encoding?.schedule_enabled ? ` · ${encoding.schedule_start || "01:00"}–${encoding.schedule_end || "06:30"}` : "";
      encBadge.textContent = t("system.encBadgeOn", { backend: backendText, window: windowText });
    }
  });
  $("#managed-panels").innerHTML = managedPanelsHtml(managed);
  $("#api-token").value = sessionStorage.getItem("iptv_api_token") || "";
  $("#buffer-profile-select").addEventListener("change", async event => {
    try {
      await api("/api/settings/buffer", { method: "PATCH", body: { profile: event.target.value } });
      appState.bufferProfileCache = null;
      toast(t("system.bufferChangedToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
  $("#transcript-display-form")?.addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = form.querySelector('button[type="submit"]');
    button.disabled = true;
    try {
      await api("/api/settings/transcript", { method: "PATCH", body: { script: form.elements.script.value } });
      toast(t("system.transcriptSavedToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
    finally { button.disabled = false; }
  });
  $("#push-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      await api("/api/settings/push", { method: "PATCH", body: {
        provider: data.get("provider"),
        web_base_url: (data.get("web_base_url") || "").trim(),
        email: {
          recipient: data.get("recipient").trim(),
          host: data.get("host").trim(),
          port: Number(data.get("port") || 465),
          username: data.get("username").trim(),
          password: data.get("password"),
          sender: data.get("sender").trim(),
          use_ssl: data.get("use_ssl") === "true",
        },
      }});
      toast(t("system.pushSavedToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
  $("#push-test").addEventListener("click", async () => {
    try {
      const result = await api("/api/settings/push/test", { method: "POST" });
      toast(t("system.pushTestSent", { recipient: result.recipient }));
    } catch (error) { toast(error.message, "error"); }
  });
  $("#encoding-form").addEventListener("submit", async event => {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      await api("/api/settings/recording", { method: "PATCH", body: {
        enabled: data.get("enabled") === "true",
        backend: data.get("backend") || "auto",
        height: Number(data.get("height")),
        crf: Number(data.get("crf")),
        preset: data.get("preset"),
        cpu_threads: Number(data.get("cpu_threads") || 0),
        schedule_enabled: data.get("schedule_enabled") === "true",
        schedule_start: (data.get("schedule_start") || "01:00").trim(),
        schedule_end: (data.get("schedule_end") || "06:30").trim(),
        keep_original: data.get("keep_original") === "true",
        skip_if_larger: data.get("skip_if_larger") === "true",
      }});
      toast(t("system.encodingSavedToast"));
      renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
  $("#save-token").addEventListener("click", () => { sessionStorage.setItem("iptv_api_token", $("#api-token").value.trim()); toast(t("system.tokenSavedToast")); });
  $("#clear-token").addEventListener("click", () => { sessionStorage.removeItem("iptv_api_token"); $("#api-token").value = ""; toast(t("system.tokenClearedToast")); });
  bindManagedForms();
}
