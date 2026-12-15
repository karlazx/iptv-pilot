"use strict";

function setFormValue(form, name, value) {
  const field = form.elements.namedItem(name);
  if (field) field.value = value ?? "";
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
  return [
    managedPanel("outbound_proxy", "出站代理", "留空表示关闭该项。下一轮后台任务写入进程环境。", [
      managedInput("HTTP 代理", "http_proxy", proxy.http_proxy, "text", 'placeholder="http://host:port"', "摘要、EPG、推送和拉模型走这条代理。"),
      managedInput("HTTPS 代理", "https_proxy", proxy.https_proxy, "text", 'placeholder="http://host:port"', "未单独填写时，默认跟随 HTTP 代理。"),
      managedInput("不走代理", "no_proxy", proxy.no_proxy, "text", 'placeholder="localhost,mongodb"', "这些主机直连，避免把数据库和本机请求送进代理。"),
    ].join("")),
    managedPanel("llm", "节目摘要 / LLM", "下次摘要任务读取，不用重建容器。", [
      managedSelect("Provider", "provider", llm.provider, (llm.supported_providers || ["mock", "ark", "openai", "custom"]).map(value => [value, value]), "mock 不调用外部模型。custom 使用下面的 Base URL 和 Key。"),
      managedInput("模型", "model", llm.model),
      managedSelect("推理强度", "reasoning_effort", llm.reasoning_effort, (llm.supported_efforts || [""]).map(value => [value, value || "（默认/不传）"]), "传给模型的思考深度。空表示请求里不带这个参数。"),
      managedSecret("LLM API Key", "api_key", llm.has_api_key, "custom provider 使用。留空不改已保存的密钥。"),
      managedInput("LLM Base URL", "base_url", llm.base_url, "text", "", "custom provider 的接口根地址，通常以 /v1 结尾。"),
      managedSecret("ARK API Key", "ark_api_key", llm.has_ark_api_key),
      managedInput("ARK Base URL", "ark_base_url", llm.ark_base_url),
      managedSecret("OpenAI API Key", "openai_api_key", llm.has_openai_api_key),
      managedInput("OpenAI Base URL", "openai_base_url", llm.openai_base_url),
      managedInput("超时秒", "timeout_seconds", llm.timeout_seconds, "number", 'min="5"', "单次模型请求的最长等待。"),
      managedInput("最大输入字符", "max_input_chars", llm.max_input_chars, "number", 'min="2000"', "送进模型前，转写文本超过这个长度会被截断。"),
      managedInput("最大重试", "max_retries", llm.max_retries, "number", 'min="0"'),
      managedInput("轮询秒", "poll_seconds", llm.poll_seconds, "number", 'min="1" step="0.1"', "后台多久检查一次待摘要任务。当前这一轮结束后生效。"),
      managedInput("过期秒", "stale_seconds", llm.stale_seconds, "number", 'min="30"', "任务这么久没有进展，就视为卡住并可以重新领取。"),
    ].join("")),
    managedPanel("asr", "转写引擎 / ASR", asr.backend_device_note || "下一轮转写读取。切换 backend 或 device 会重新加载模型。", [
      managedSelect("Backend", "backend", asr.backend, (asr.supported_backends || []).map(value => [value, value]), "auto 按环境选择。切换后下一轮重新加载，失败再重建 asr。"),
      managedSelect("Device", "device", asr.device, (asr.supported_devices || []).map(value => [value, value]), "cpu / gpu / cuda。显卡会话卡住时重建 asr。"),
      managedInput("模型", "model", asr.model, "text", "", "模型名称。OpenVINO / SenseVoice 权重目录通过 .env 的 ASR_OPENVINO_MODEL / ASR_SENSEVOICE_MODEL 指定。"),
      managedInput("语言", "language", asr.language, "text", 'placeholder="空=auto"', "留空由模型自动判断语言。"),
      managedInput("分片秒", "chunk_seconds", asr.chunk_seconds, "number", "", "每段送进识别器的音频长度。"),
      managedInput("轮询秒", "poll_seconds", asr.poll_seconds, "number", 'step="0.1"'),
      managedInput("最大重试", "max_retries", asr.max_retries, "number"),
      managedInput("过期秒", "stale_seconds", asr.stale_seconds, "number", "", "任务无进展超过这个时间后可以重新领取。"),
      managedInput("任务超时秒", "job_timeout_seconds", asr.job_timeout_seconds, "number", "", "单条转写允许运行的最长时间。"),
      managedInput("CPU 线程", "cpu_threads", asr.cpu_threads, "number", "", "faster-whisper 在 CPU 上使用的线程数。"),
      managedInput("CPU compute", "compute_type", asr.compute_type, "text", "", "CPU 量化方式，例如 int8。越小越省内存，精度可能下降。"),
      managedInput("GPU compute", "gpu_compute_type", asr.gpu_compute_type, "text", "", "GPU 量化方式，例如 float16。"),
    ].join("")),
    managedPanel("epg", "EPG", "URL 可逗号分隔多个源。", [
      managedInput("EPG URLs", "urls", epg.urls),
      managedInput("刷新分钟", "refresh_minutes", epg.refresh_minutes, "number"),
      managedInput("请求超时秒", "request_timeout", epg.request_timeout, "number", 'step="0.1"'),
    ].join("")),
    managedPanel("recording_runtime", "调度与录制行为", "窗口和重试对下一档录制生效。录制并发和转码并发需重建对应容器。", [
      managedInput("调度间隔秒", "scheduler_interval_seconds", recordingRuntime.scheduler_interval_seconds, "number", "", "多久扫描一次节目表并生成预约。当前这一轮结束后生效。"),
      managedInput("调度前瞻分钟", "scheduler_horizon_minutes", recordingRuntime.scheduler_horizon_minutes, "number", "", "提前多久把节目放进录制队列。"),
      managedInput("前置缓冲秒", "pre_roll_seconds", recordingRuntime.pre_roll_seconds, "number", "", "节目开始前多录的秒数。"),
      managedInput("后置缓冲秒", "post_roll_seconds", recordingRuntime.post_roll_seconds, "number", "", "节目结束后多录的秒数。"),
      managedInput("录制轮询秒", "poll_seconds", recordingRuntime.poll_seconds, "number", 'step="0.1"'),
      managedInput("录制并发", "concurrency", recordingRuntime.concurrency, "number", "", "同时录几路。改完要重建 recorder 才会改变线程数。"),
      managedInput("每频道上限", "max_per_channel", recordingRuntime.max_per_channel, "number", "", "同一个频道同时允许的录制数。"),
      managedInput("租约秒", "lease_seconds", recordingRuntime.lease_seconds, "number", "", "录制进程多久不报心跳，任务就可以被别人接管。"),
      managedInput("心跳秒", "heartbeat_seconds", recordingRuntime.heartbeat_seconds, "number"),
      managedInput("迟到宽限秒", "late_grace_seconds", recordingRuntime.late_grace_seconds, "number", "", "节目已经开始多久内仍允许补录。"),
      managedInput("最小窗口秒", "min_window_seconds", recordingRuntime.min_window_seconds, "number", "", "短于这个时长的预约不录。"),
      managedInput("最小字节", "min_bytes", recordingRuntime.min_bytes, "number", "", "文件小于这个大小视为录制失败。"),
      managedInput("最大重试", "max_retries", recordingRuntime.max_retries, "number"),
      managedInput("重试最小比例", "retry_min_fraction", recordingRuntime.retry_min_fraction, "number", 'step="0.01"', "已录时长低于节目时长的这个比例时才重试。"),
      managedInput("重试延迟秒", "retry_delay_seconds", recordingRuntime.retry_delay_seconds, "number", 'step="0.1"'),
      managedInput("上游重试延迟", "retry_upstream_delay_seconds", recordingRuntime.retry_upstream_delay_seconds, "number", 'step="0.1"', "上游断流后，隔多久再试同一个源。"),
      managedInput("源重试次数", "source_retries", recordingRuntime.source_retries, "number"),
      managedInput("最大切源次数", "max_source_switches", recordingRuntime.max_source_switches, "number", "", "主源失败后最多换几次备用源。"),
      managedInput("切源延迟秒", "retry_switch_delay_seconds", recordingRuntime.retry_switch_delay_seconds, "number", 'step="0.1"'),
      managedInput("最小时长比例", "min_duration_ratio", recordingRuntime.min_duration_ratio, "number", 'step="0.01"', "成品短于节目时长的这个比例时，记为不完整。"),
      managedInput("主源重试秒", "source_primary_retry_seconds", recordingRuntime.source_primary_retry_seconds, "number", 'step="0.1"', "切到备用源后，隔多久再试回主源。"),
      managedInput("主源失败阈值", "source_primary_fail_threshold", recordingRuntime.source_primary_fail_threshold, "number", "", "主源连续失败这么多次后才切备用源。"),
      managedInput("断流冷却分钟", "source_early_exit_cooldown_minutes", recordingRuntime.source_early_exit_cooldown_minutes, "number", "", "源中途反复断流后的基础冷却分钟数，连败时自动阶梯加倍。"),
      managedInput("清冷却最小时长秒", "source_cooldown_clear_min_seconds", recordingRuntime.source_cooldown_clear_min_seconds, "number", "", "成功录制达到该时长后才解除源冷却，避免短节目误清冷却。"),
      managedInput("源健康分阈值", "source_min_health_score", recordingRuntime.source_min_health_score, "number", "", "近 20 次录制稳定性低于该分值且有更优备源时自动避让。"),
      managedInput("拉流停滞超时秒", "capture_stall_timeout_seconds", recordingRuntime.capture_stall_timeout_seconds, "number", "", "录制文件连续这么多秒无增长时判定上游卡死并快速切源。"),
      managedInput("转码并发", "encode_concurrency", recordingRuntime.encode_concurrency, "number", "", "同时转码的任务数，改完需重建 encoder 容器。"),
      managedInput("转码轮询秒", "encode_poll_seconds", recordingRuntime.encode_poll_seconds, "number", 'step="0.1"', "encoder 多久检查一次待转码队列，下一轮生效。"),
      managedInput("转码租约秒", "encode_lease_seconds", recordingRuntime.encode_lease_seconds, "number", "", "转码任务心跳超时后允许重新领取。"),
      managedInput("转码重试", "encode_max_retries", recordingRuntime.encode_max_retries, "number", "", "单条录像转码失败后的最大重试次数。"),
      managedInput("转码时长比例", "encode_min_duration_ratio", recordingRuntime.encode_min_duration_ratio, "number", 'step="0.01"', "压缩结果短于原片的这个比例时视为失败。"),
      managedSelect("处理积压转码", "encode_backlog", recordingRuntime.encode_backlog ? "true" : "false", [["true", "是"], ["false", "否"]], "打开后在 encoder 启动时补齐历史未标记的录像。").replace('<select class="select"', '<select class="select" data-bool="1"'),
    ].join("")),
    managedPanel("catchup", "回放极速采集 / Catchup", "控制 7 天历史在线回看与回放极速下载参数。并发任务数改动需重启 recorder 生效。", [
      managedSelect("启用回放功能", "enabled", catchup.enabled !== false ? "true" : "false", [["true", "是"], ["false", "否"]], "关闭后新订阅退回实时直播录制，历史在线回看暂停。").replace('<select class="select"', '<select class="select" data-bool="1"'),
      managedInput("节目落盘等待秒", "settle_seconds", catchup.settle_seconds, "number", 'min="0" max="1800"', "预约节目播完后再等待这么多秒启动回放下载，避免尾片未落盘。"),
      managedInput("同时下载节目数", "job_concurrency", catchup.job_concurrency, "number", 'min="1" max="2"', "同时拉取几档回放节目（默认 1，独立于实时录制并发池）。"),
      managedInput("单片并发连接数", "segment_concurrency", catchup.segment_concurrency, "number", 'min="4" max="32"', "单档节目并发下载的分片数（默认 16，建议 8–20）。"),
      managedInput("默认回放时区", "default_timezone", catchup.default_timezone, "text", 'placeholder="Asia/Shanghai"', "用于渲染本地时间占位符，避免 8 小时时差。"),
      managedInput("单分片超时秒", "segment_timeout_seconds", catchup.segment_timeout_seconds, "number", 'min="5" max="120" step="1"'),
      managedInput("最大重试次数", "max_retries", catchup.max_retries, "number", 'min="0" max="10"'),
      managedInput("最低分片完整率", "min_coverage_ratio", catchup.min_coverage_ratio, "number", 'min="0.5" max="1" step="0.01"', "低于该比例视为下载失败，防止残缺片进入转写。"),
      managedInput("鉴权失效告警冷却小时", "auth_alert_cooldown_hours", catchup.auth_alert_cooldown_hours, "number", 'min="1" max="72"', "同一频道 401/403 告警冷却窗口，防止邮件轰炸。"),
    ].join("")),
    managedPanel("live_analysis", "直播分析", "下一轮直播分析读取。", [
      managedSelect("启用实时转写", "live_asr_enabled", liveAnalysis.live_asr_enabled ? "true" : "false", [["true", "是"], ["false", "否"]], "关闭后不再为正在看的直播做实时转写。").replace('<select class="select"', '<select class="select" data-bool="1"'),
      managedInput("实时分片秒", "live_asr_chunk_seconds", liveAnalysis.live_asr_chunk_seconds, "number", "", "直播音频每累计这么久送一次识别。"),
      managedInput("直播摘要间隔秒", "live_summary_interval_seconds", liveAnalysis.live_summary_interval_seconds, "number", "", "同一路直播多久生成一次滚动摘要。"),
      managedInput("音频最低剩余字节", "live_audio_min_free_bytes", liveAnalysis.live_audio_min_free_bytes, "number", "", "磁盘剩余低于这个字节数时，停止继续写直播音频。"),
    ].join("")),
    managedPanel("stream_quality", "源流质量探测", "后台周期性测速采样。默认避让在途录制、跳过本地组播代理，并对同一宿主严格串行探测。", [
      managedSelect("启用定时探测", "enabled", streamQuality.enabled ? "true" : "false", [["true", "是"], ["false", "否"]], "关闭后后台不再周期性测速，仍可在直播源页手动单条测试。").replace('<select class="select"', '<select class="select" data-bool="1"'),
      managedSelect("录制时自动避让", "pause_during_recording", streamQuality.pause_during_recording ? "true" : "false", [["true", "是"], ["false", "否"]], "存在正在录制或即将开录的任务时跳过探测，避免抢占通道或打爆并发上限。").replace('<select class="select"', '<select class="select" data-bool="1"'),
      managedSelect("仅探测自动切源频道", "only_auto_channels", streamQuality.only_auto_channels ? "true" : "false", [["true", "是"], ["false", "否"]], "开启后跳过锁定主源与手动策略频道，减少无效探测。").replace('<select class="select"', '<select class="select" data-bool="1"'),
      managedSelect("跳过组播代理源", "skip_udpxy", streamQuality.skip_udpxy ? "true" : "false", [["true", "是"], ["false", "否"]], "跳过 udpxy/组播代理源，避免周期探测占满光猫或局端并发组播配额。").replace('<select class="select"', '<select class="select" data-bool="1"'),
      managedInput("同宿主间隔秒", "per_host_delay_seconds", streamQuality.per_host_delay_seconds, "number", 'step="0.5"', "同一 host:port 严格串行探测，并在两次探测间保留该冷却间隔。"),
      managedInput("采样数", "sample_count", streamQuality.sample_count, "number"),
      managedInput("超时秒", "timeout_seconds", streamQuality.timeout_seconds, "number", 'step="0.1"'),
      managedInput("并发 worker", "workers", streamQuality.workers, "number"),
      managedInput("间隔秒", "interval_seconds", streamQuality.interval_seconds, "number", 'step="1"'),
    ].join("")),
    managedPanel("embedding", "向量嵌入", "公开核心的关键词搜索不读取这里。转写服务仍可按此配置写入整档向量。", [
      managedSelect("Backend", "backend", embedding.backend, (embedding.supported_backends || ["none", "sentence_transformers"]).map(value => [value, value]), "none 不写入整档向量。"),
      managedInput("模型", "model", embedding.model),
      managedInput("维度", "dimensions", embedding.dimensions, "number", "", "向量长度，必须和所选模型一致。"),
    ].join("")),
    managedPanel("media", "播放与队列告警", "下一次播放请求生效，已经打开的播放器不变。", [
      managedInput("媒体缓存上限字节", "cache_max_bytes", media.cache_max_bytes, "number", "", "Web 为播放临时缓存的上限。"),
      managedInput("Remux 超时秒", "remux_timeout_seconds", media.remux_timeout_seconds, "number", "", "把录像封装成可播放格式时的最长等待。"),
      managedInput("直播 Token TTL 秒", "live_token_ttl_seconds", media.live_token_ttl_seconds, "number", "", "播放地址签名的有效期。过期后需要重新打开直播。"),
      managedInput("直播代理超时秒", "live_proxy_timeout_seconds", media.live_proxy_timeout_seconds, "number", 'step="0.1"', "Web 向上游拉直播时，单次请求的最长等待。"),
      managedInput("队列等待告警秒", "queue_wait_warning_seconds", media.queue_wait_warning_seconds, "number", "", "任务排队超过这个时间，状态页标为等待过久。"),
      managedInput("队列进度告警秒", "queue_progress_warning_seconds", media.queue_progress_warning_seconds, "number", "", "任务处理中这么久没有新进度，状态页标为进度异常。"),
    ].join("")),
    managedPanel("media_lifecycle", "媒体瘦身（每日巡检）", "默认关闭。开启后仅回收已处理完成、未收藏录像的大体积视频文件，转写/OCR/摘要与知识库向量永久保留；7 天内点播放自动切在线回放。由 encoder 每日巡检一次。", [
      managedSelect("启用自动瘦身", "enabled", mediaLifecycle.enabled ? "true" : "false", [["true", "是"], ["false", "否"]], "默认关闭。开启前请确认保留天数与最低剩余空间，收藏与在途任务始终豁免。").replace('<select class="select"', '<select class="select" data-bool="1"'),
      managedInput("巡检间隔秒", "interval_seconds", mediaLifecycle.interval_seconds, "number", 'min="3600" max="604800"', "默认 86400（每天一次）。低频巡检，几乎零常驻开销。"),
      managedInput("保留天数", "retention_days", mediaLifecycle.retention_days, "number", 'min="0" max="3650"', "默认 0＝不按天数清理。设为 30/90 等才会回收超期录像；0 时仅在磁盘低于水位时回收。"),
      managedInput("最低剩余 GiB", "min_free_gib", mediaLifecycle.min_free_gib, "number", 'min="0" step="0.5"', "录制卷剩余空间低于该水位时，按最老未收藏录像回收，直到回到水位之上。"),
      managedInput("单次回收上限", "batch_limit", mediaLifecycle.batch_limit, "number", 'min="1" max="500"', "每轮最多回收条数，避免瞬时 I/O 尖峰。"),
    ].join("")),
    managedPanel("live_normalize", "直播规范化", "对后续新开规范化路生效。", [
      managedInput("频道列表", "channels", liveNormalize.channels, "text", 'placeholder="逗号分隔 channel_id"'),
      managedInput("最大路数", "max_channels", liveNormalize.max_channels, "number"),
      managedInput("过期秒", "stale_seconds", liveNormalize.stale_seconds, "number"),
      managedInput("FPS", "fps", liveNormalize.fps, "number"),
      managedInput("宽", "width", liveNormalize.width, "number"),
      managedInput("高", "height", liveNormalize.height, "number"),
      managedInput("码率", "video_bitrate", liveNormalize.video_bitrate, "text", "", "例如 1200k。只影响之后新开的规范化路。"),
      managedInput("Maxrate", "video_maxrate", liveNormalize.video_maxrate, "text", "", "短时允许的最高码率。"),
      managedInput("Bufsize", "video_bufsize", liveNormalize.video_bufsize, "text", "", "码率控制的缓冲区大小。"),
      managedInput("HLS list", "hls_list_size", liveNormalize.hls_list_size, "number", "", "播放列表里保留的分片数。"),
      managedInput("HLS delete", "hls_delete_threshold", liveNormalize.hls_delete_threshold, "number", "", "分片超过列表这么多段后删除旧文件。"),
      managedInput("轨时长上限", "max_track_duration_seconds", liveNormalize.max_track_duration_seconds, "number", 'step="0.1"', "单条音视频轨允许的最长时长，超出后重新开路。"),
      managedInput("音视频漂移", "max_av_drift_seconds", liveNormalize.max_av_drift_seconds, "number", 'step="0.1"', "音画时间差超过这个值就判定不同步。"),
      managedInput("发布间隔", "publish_interval", liveNormalize.publish_interval, "number", 'step="0.1"', "向播放列表发布新分片的间隔。"),
      managedInput("预缓冲段", "publish_prebuffer", liveNormalize.publish_prebuffer, "number", "", "先攒够这么多分片再给播放器。"),
      managedInput("最大无效段", "max_invalid_segments", liveNormalize.max_invalid_segments, "number", "", "连续出现这么多坏分片后放弃当前路。"),
    ].join("")),
    managedPanel("push_runtime", "推送轮询", "只控制多久发送、失败后试几次。收件邮箱和 SMTP 仍在上方推送配置。", [
      managedInput("轮询秒", "poll_seconds", pushRuntime.poll_seconds, "number", 'step="0.1"', "多久检查一次待发送的摘要。当前这一轮结束后生效。"),
      managedInput("最大重试", "max_retries", pushRuntime.max_retries, "number", "", "发送失败后最多再试几次。超过后标记为已处理，不再发送。"),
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
    option.textContent = `${row.label}（缓冲 ${row.buffer_duration}s · 同步 ${row.live_sync} 段）`;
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
  pushForm.elements.password.placeholder = pushEmail.has_password ? "已保存，留空则不修改" : "未设置";
  $("#push-provider-badge").textContent = push?.provider === "email" ? "邮件" : "已关闭";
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
  const backendText = encoding?.backend === "vaapi" ? "VAAPI" : encoding?.backend === "cpu" ? "CPU" : "自动";
  const windowText = encoding?.schedule_enabled ? ` · ${encoding.schedule_start || "01:00"}–${encoding.schedule_end || "06:30"}` : "";
  $("#encoding-badge").textContent = encoding?.enabled === false ? "已关闭" : `已开启 · ${backendText}${windowText}`;
  $("#managed-panels").innerHTML = managedPanelsHtml(managed);
  $("#api-token").value = sessionStorage.getItem("iptv_api_token") || "";
  $("#buffer-profile-select").addEventListener("change", async event => {
    try {
      await api("/api/settings/buffer", { method: "PATCH", body: { profile: event.target.value } });
      appState.bufferProfileCache = null;
      toast("缓冲档位已切换，新打开的直播立即生效");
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
      toast("转写显示设置已保存");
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
      toast("推送配置已保存，即时生效"); renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
  $("#push-test").addEventListener("click", async () => {
    try {
      const result = await api("/api/settings/push/test", { method: "POST" });
      toast(`测试邮件已发送至 ${result.recipient}`);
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
      toast("压缩配置已保存"); renderRoute();
    } catch (error) { toast(error.message, "error"); }
  });
  $("#save-token").addEventListener("click", () => { sessionStorage.setItem("iptv_api_token", $("#api-token").value.trim()); toast("令牌已保存到当前会话"); });
  $("#clear-token").addEventListener("click", () => { sessionStorage.removeItem("iptv_api_token"); $("#api-token").value = ""; toast("会话令牌已清除"); });
  bindManagedForms();
}
