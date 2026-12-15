"""Managed runtime setting sections exposed by the system settings page."""

from __future__ import annotations

import os
from typing import Any, Callable
from zoneinfo import ZoneInfo

from iptv_pilot.settings import store

Section = dict[str, Any]

LLM_KEY = "llm_config"
ASR_KEY = "asr_config"
EPG_KEY = "epg_config"
RECORDING_RUNTIME_KEY = "recording_runtime"
LIVE_ANALYSIS_KEY = "live_analysis"
STREAM_QUALITY_KEY = "stream_quality"
EMBEDDING_KEY = "embedding_config"
MEDIA_KEY = "media_config"
LIVE_NORMALIZE_KEY = "live_normalize"
PUSH_RUNTIME_KEY = "push_runtime"
CATCHUP_KEY = "catchup_config"
MEDIA_LIFECYCLE_KEY = "media_lifecycle"

LLM_PROVIDERS = {"mock", "ark", "openai", "custom"}
LLM_EFFORTS = {"", "none", "minimal", "low", "medium", "high", "xhigh", "max"}
ASR_BACKENDS = {"auto", "faster_whisper", "openvino", "sherpa_sensevoice", "mock"}
ASR_DEVICES = {"auto", "cpu", "gpu", "cuda"}
EMBEDDING_BACKENDS = {"none", "sentence_transformers"}


def _choice(value: Any, allowed: set[str], default: str) -> str:
    text = store.clean(value).lower()
    return text if text in allowed else default


def _llm_defaults() -> dict[str, Any]:
    return {
        "provider": store.env_str("LLM_PROVIDER", "mock").lower() or "mock",
        "model": store.env_str("LLM_MODEL", "doubao-seed-1-6-250615"),
        "reasoning_effort": store.env_str("LLM_REASONING_EFFORT", "").strip().lower(),
        "api_key": store.env_str("LLM_API_KEY", ""),
        "base_url": store.env_str("LLM_BASE_URL", ""),
        "ark_api_key": store.env_str("ARK_API_KEY", ""),
        "ark_base_url": store.env_str("ARK_BASE_URL", "https://ark.cn-beijing.volces.com/api/v3"),
        "openai_api_key": store.env_str("OPENAI_API_KEY", ""),
        "openai_base_url": store.env_str("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        "timeout_seconds": store.env_float("LLM_TIMEOUT_SECONDS", 90),
        "max_input_chars": store.env_int("LLM_MAX_INPUT_CHARS", 60000),
        "max_retries": store.env_int("LLM_MAX_RETRIES", 2),
        "poll_seconds": store.env_float("LLM_POLL_SECONDS", 3),
        "stale_seconds": store.env_int("LLM_STALE_SECONDS", 300),
    }


def _llm_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    provider = _choice(value.get("provider", base["provider"]), LLM_PROVIDERS, base["provider"])
    effort = store.clean(value.get("reasoning_effort", base["reasoning_effort"])).lower()
    if effort not in LLM_EFFORTS:
        raise ValueError("LLM_REASONING_EFFORT must be empty, none, minimal, low, medium, high, xhigh or max")
    return {
        "provider": provider,
        "model": store.clean(value.get("model", base["model"])) or base["model"],
        "reasoning_effort": effort,
        "api_key": store.clean(value.get("api_key", base["api_key"])),
        "base_url": store.clean(value.get("base_url", base["base_url"])),
        "ark_api_key": store.clean(value.get("ark_api_key", base["ark_api_key"])),
        "ark_base_url": store.clean(value.get("ark_base_url", base["ark_base_url"])) or base["ark_base_url"],
        "openai_api_key": store.clean(value.get("openai_api_key", base["openai_api_key"])),
        "openai_base_url": store.clean(value.get("openai_base_url", base["openai_base_url"])) or base["openai_base_url"],
        "timeout_seconds": store.clamp_float(value.get("timeout_seconds", base["timeout_seconds"]), base["timeout_seconds"], 5, 3600),
        "max_input_chars": store.clamp_int(value.get("max_input_chars", base["max_input_chars"]), base["max_input_chars"], 2000, 500000),
        "max_retries": store.clamp_int(value.get("max_retries", base["max_retries"]), base["max_retries"], 0, 20),
        "poll_seconds": store.clamp_float(value.get("poll_seconds", base["poll_seconds"]), base["poll_seconds"], 1, 3600),
        "stale_seconds": store.clamp_int(value.get("stale_seconds", base["stale_seconds"]), base["stale_seconds"], 30, 86400),
    }


LLM_SECRETS = {"api_key", "ark_api_key", "openai_api_key"}


def load_llm(database) -> dict[str, Any]:
    return store.load_section(database, LLM_KEY, _llm_defaults, _llm_normalize)


def save_llm(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, LLM_KEY, payload, _llm_defaults, _llm_normalize, LLM_SECRETS)


def public_llm(database) -> dict[str, Any]:
    payload = store.publicize(load_llm(database), LLM_SECRETS)
    payload["supported_providers"] = sorted(LLM_PROVIDERS)
    payload["supported_efforts"] = ["", "none", "minimal", "low", "medium", "high", "xhigh", "max"]
    return payload


def _asr_defaults() -> dict[str, Any]:
    return {
        "backend": store.env_str("ASR_BACKEND", "auto").lower() or "auto",
        "device": store.env_str("ASR_DEVICE", "auto").lower() or "auto",
        "model": store.env_str("ASR_MODEL", "small"),
        "language": store.env_str("ASR_LANGUAGE", "").strip(),
        "chunk_seconds": store.env_int("ASR_CHUNK_SECONDS", 300),
        "poll_seconds": store.env_float("ASR_POLL_SECONDS", 3),
        "max_retries": store.env_int("ASR_MAX_RETRIES", 2),
        "stale_seconds": store.env_int("ASR_STALE_SECONDS", 600),
        "job_timeout_seconds": store.env_int("ASR_JOB_TIMEOUT_SECONDS", 14400),
        "cpu_threads": store.env_int("ASR_CPU_THREADS", 4),
        "compute_type": store.env_str("ASR_COMPUTE_TYPE", "int8"),
        "gpu_compute_type": store.env_str("ASR_GPU_COMPUTE_TYPE", "float16"),
    }


def _asr_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    backend = _choice(value.get("backend", base["backend"]), ASR_BACKENDS, base["backend"])
    device = _choice(value.get("device", base["device"]), ASR_DEVICES, base["device"])
    return {
        "backend": backend,
        "device": device,
        "model": store.clean(value.get("model", base["model"])) or base["model"],
        "language": store.clean(value.get("language", base["language"])),
        "chunk_seconds": store.clamp_int(value.get("chunk_seconds", base["chunk_seconds"]), base["chunk_seconds"], 30, 600),
        "poll_seconds": store.clamp_float(value.get("poll_seconds", base["poll_seconds"]), base["poll_seconds"], 1, 3600),
        "max_retries": store.clamp_int(value.get("max_retries", base["max_retries"]), base["max_retries"], 0, 20),
        "stale_seconds": store.clamp_int(value.get("stale_seconds", base["stale_seconds"]), base["stale_seconds"], 30, 86400),
        "job_timeout_seconds": store.clamp_int(value.get("job_timeout_seconds", base["job_timeout_seconds"]), base["job_timeout_seconds"], 60, 86400),
        "cpu_threads": store.clamp_int(value.get("cpu_threads", base["cpu_threads"]), base["cpu_threads"], 1, 64),
        "compute_type": store.clean(value.get("compute_type", base["compute_type"])) or base["compute_type"],
        "gpu_compute_type": store.clean(value.get("gpu_compute_type", base["gpu_compute_type"])) or base["gpu_compute_type"],
    }


def load_asr(database) -> dict[str, Any]:
    return store.load_section(database, ASR_KEY, _asr_defaults, _asr_normalize)


def save_asr(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, ASR_KEY, payload, _asr_defaults, _asr_normalize)


def public_asr(database) -> dict[str, Any]:
    payload = load_asr(database)
    payload["supported_backends"] = sorted(ASR_BACKENDS)
    payload["supported_devices"] = sorted(ASR_DEVICES)
    payload["backend_device_note"] = "切换 backend/device 后对后续任务生效；若会话仍占用旧模型，建议重建 asr 容器。"
    return payload


def _epg_defaults() -> dict[str, Any]:
    return {
        "urls": store.env_str("EPG_URLS", ""),
        "refresh_minutes": store.env_int("EPG_REFRESH_MINUTES", 30),
        "request_timeout": store.env_float("EPG_REQUEST_TIMEOUT", 90),
    }


def _epg_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "urls": store.clean(value.get("urls", base["urls"])),
        "refresh_minutes": store.clamp_int(value.get("refresh_minutes", base["refresh_minutes"]), base["refresh_minutes"], 1, 24 * 60),
        "request_timeout": store.clamp_float(value.get("request_timeout", base["request_timeout"]), base["request_timeout"], 5, 600),
    }


def load_epg(database) -> dict[str, Any]:
    return store.load_section(database, EPG_KEY, _epg_defaults, _epg_normalize)


def save_epg(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, EPG_KEY, payload, _epg_defaults, _epg_normalize)


def public_epg(database) -> dict[str, Any]:
    return load_epg(database)


def _recording_defaults() -> dict[str, Any]:
    return {
        "scheduler_interval_seconds": store.env_int("SCHEDULER_INTERVAL_SECONDS", 60),
        "scheduler_horizon_minutes": store.env_int("SCHEDULER_HORIZON_MINUTES", 15),
        "pre_roll_seconds": store.env_int("RECORDING_PRE_ROLL_SECONDS", 60),
        "post_roll_seconds": store.env_int("RECORDING_POST_ROLL_SECONDS", 180),
        "poll_seconds": store.env_float("RECORDING_POLL_SECONDS", 5),
        "concurrency": store.env_int("RECORDING_CONCURRENCY", 2),
        "max_per_channel": store.env_int("RECORDING_MAX_PER_CHANNEL", 2),
        "lease_seconds": store.env_int("RECORDING_LEASE_SECONDS", 120),
        "heartbeat_seconds": store.env_int("RECORDING_HEARTBEAT_SECONDS", 30),
        "late_grace_seconds": store.env_int("RECORDING_LATE_GRACE_SECONDS", 300),
        "min_window_seconds": store.env_int("RECORDING_MIN_WINDOW_SECONDS", 60),
        "min_bytes": store.env_int("RECORDING_MIN_BYTES", 1048576),
        "max_retries": store.env_int("RECORDING_MAX_RETRIES", 2),
        "retry_min_fraction": store.env_float("RECORDING_RETRY_MIN_FRACTION", 0.2),
        "retry_delay_seconds": store.env_float("RECORDING_RETRY_DELAY_SECONDS", 30),
        "retry_upstream_delay_seconds": store.env_float("RECORDING_RETRY_UPSTREAM_DELAY_SECONDS", 120),
        "source_retries": store.env_int("RECORDING_SOURCE_RETRIES", 1),
        "max_source_switches": store.env_int("RECORDING_MAX_SOURCE_SWITCHES", 2),
        "retry_switch_delay_seconds": store.env_float("RECORDING_RETRY_SWITCH_DELAY_SECONDS", 15),
        "min_duration_ratio": store.env_float("RECORDING_MIN_DURATION_RATIO", 0.8),
        "partial_min_bytes": store.env_int("RECORDING_PARTIAL_MIN_BYTES", 262144),
        "partial_min_seconds": store.env_float("RECORDING_PARTIAL_MIN_SECONDS", 5),
        "source_primary_retry_seconds": store.env_float("SOURCE_PRIMARY_RETRY_SECONDS", 60),
        "source_primary_fail_threshold": store.env_int("SOURCE_PRIMARY_FAIL_THRESHOLD", 3),
        "source_early_exit_cooldown_minutes": store.env_int("SOURCE_EARLY_EXIT_COOLDOWN_MINUTES", 120),
        "source_cooldown_clear_min_seconds": store.env_int("SOURCE_COOLDOWN_CLEAR_MIN_SECONDS", 300),
        "source_min_health_score": store.env_int("SOURCE_MIN_HEALTH_SCORE", 70),
        "capture_stall_timeout_seconds": store.env_int("RECORDING_CAPTURE_STALL_TIMEOUT_SECONDS", 45),
        "encode_concurrency": store.env_int("RECORDING_ENCODE_CONCURRENCY", 1),
        "encode_poll_seconds": store.env_float("RECORDING_ENCODE_POLL_SECONDS", 15),
        "encode_lease_seconds": store.env_int("RECORDING_ENCODE_LEASE_SECONDS", 3600),
        "encode_max_retries": store.env_int("RECORDING_ENCODE_MAX_RETRIES", 2),
        "encode_min_duration_ratio": store.env_float("RECORDING_ENCODE_MIN_DURATION_RATIO", 0.95),
        "encode_backlog": store.env_bool("RECORDING_ENCODE_BACKLOG", True),
    }


def _recording_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "scheduler_interval_seconds": store.clamp_int(value.get("scheduler_interval_seconds", base["scheduler_interval_seconds"]), base["scheduler_interval_seconds"], 10, 3600),
        "scheduler_horizon_minutes": store.clamp_int(value.get("scheduler_horizon_minutes", base["scheduler_horizon_minutes"]), base["scheduler_horizon_minutes"], 1, 24 * 60),
        "pre_roll_seconds": store.clamp_int(value.get("pre_roll_seconds", base["pre_roll_seconds"]), base["pre_roll_seconds"], 0, 3600),
        "post_roll_seconds": store.clamp_int(value.get("post_roll_seconds", base["post_roll_seconds"]), base["post_roll_seconds"], 0, 7200),
        "poll_seconds": store.clamp_float(value.get("poll_seconds", base["poll_seconds"]), base["poll_seconds"], 1, 300),
        "concurrency": store.clamp_int(value.get("concurrency", base["concurrency"]), base["concurrency"], 1, 32),
        "max_per_channel": store.clamp_int(value.get("max_per_channel", base["max_per_channel"]), base["max_per_channel"], 1, 16),
        "lease_seconds": store.clamp_int(value.get("lease_seconds", base["lease_seconds"]), base["lease_seconds"], 30, 3600),
        "heartbeat_seconds": store.clamp_int(value.get("heartbeat_seconds", base["heartbeat_seconds"]), base["heartbeat_seconds"], 5, 600),
        "late_grace_seconds": store.clamp_int(value.get("late_grace_seconds", base["late_grace_seconds"]), base["late_grace_seconds"], 0, 7200),
        "min_window_seconds": store.clamp_int(value.get("min_window_seconds", base["min_window_seconds"]), base["min_window_seconds"], 1, 3600),
        "min_bytes": store.clamp_int(value.get("min_bytes", base["min_bytes"]), base["min_bytes"], 0, 10**9),
        "max_retries": store.clamp_int(value.get("max_retries", base["max_retries"]), base["max_retries"], 0, 50),
        "retry_min_fraction": store.clamp_float(value.get("retry_min_fraction", base["retry_min_fraction"]), base["retry_min_fraction"], 0.0, 1.0),
        "retry_delay_seconds": store.clamp_float(value.get("retry_delay_seconds", base["retry_delay_seconds"]), base["retry_delay_seconds"], 0, 3600),
        "retry_upstream_delay_seconds": store.clamp_float(value.get("retry_upstream_delay_seconds", base["retry_upstream_delay_seconds"]), base["retry_upstream_delay_seconds"], 0, 7200),
        "source_retries": store.clamp_int(value.get("source_retries", base["source_retries"]), base["source_retries"], 0, 20),
        "max_source_switches": store.clamp_int(value.get("max_source_switches", base["max_source_switches"]), base["max_source_switches"], 0, 20),
        "retry_switch_delay_seconds": store.clamp_float(value.get("retry_switch_delay_seconds", base["retry_switch_delay_seconds"]), base["retry_switch_delay_seconds"], 0, 3600),
        "min_duration_ratio": store.clamp_float(value.get("min_duration_ratio", base["min_duration_ratio"]), base["min_duration_ratio"], 0.0, 1.0),
        "partial_min_bytes": store.clamp_int(value.get("partial_min_bytes", base["partial_min_bytes"]), base["partial_min_bytes"], 0, 10**9),
        "partial_min_seconds": store.clamp_float(value.get("partial_min_seconds", base["partial_min_seconds"]), base["partial_min_seconds"], 0, 600),
        "source_primary_retry_seconds": store.clamp_float(value.get("source_primary_retry_seconds", base["source_primary_retry_seconds"]), base["source_primary_retry_seconds"], 10, 3600),
        "source_primary_fail_threshold": store.clamp_int(value.get("source_primary_fail_threshold", base["source_primary_fail_threshold"]), base["source_primary_fail_threshold"], 1, 50),
        "source_early_exit_cooldown_minutes": store.clamp_int(value.get("source_early_exit_cooldown_minutes", base["source_early_exit_cooldown_minutes"]), base["source_early_exit_cooldown_minutes"], 5, 1440),
        "source_cooldown_clear_min_seconds": store.clamp_int(value.get("source_cooldown_clear_min_seconds", base["source_cooldown_clear_min_seconds"]), base["source_cooldown_clear_min_seconds"], 0, 3600),
        "source_min_health_score": store.clamp_int(value.get("source_min_health_score", base["source_min_health_score"]), base["source_min_health_score"], 0, 100),
        "capture_stall_timeout_seconds": store.clamp_int(value.get("capture_stall_timeout_seconds", base["capture_stall_timeout_seconds"]), base["capture_stall_timeout_seconds"], 15, 300),
        "encode_concurrency": store.clamp_int(value.get("encode_concurrency", base["encode_concurrency"]), base["encode_concurrency"], 1, 16),
        "encode_poll_seconds": store.clamp_float(value.get("encode_poll_seconds", base["encode_poll_seconds"]), base["encode_poll_seconds"], 1, 600),
        "encode_lease_seconds": store.clamp_int(value.get("encode_lease_seconds", base["encode_lease_seconds"]), base["encode_lease_seconds"], 60, 86400),
        "encode_max_retries": store.clamp_int(value.get("encode_max_retries", base["encode_max_retries"]), base["encode_max_retries"], 0, 50),
        "encode_min_duration_ratio": store.clamp_float(value.get("encode_min_duration_ratio", base["encode_min_duration_ratio"]), base["encode_min_duration_ratio"], 0.5, 1.0),
        "encode_backlog": bool(value.get("encode_backlog", base["encode_backlog"])),
    }


def load_recording_runtime(database) -> dict[str, Any]:
    return store.load_section(database, RECORDING_RUNTIME_KEY, _recording_defaults, _recording_normalize)


def save_recording_runtime(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, RECORDING_RUNTIME_KEY, payload, _recording_defaults, _recording_normalize)


def public_recording_runtime(database) -> dict[str, Any]:
    return load_recording_runtime(database)


def _live_analysis_defaults() -> dict[str, Any]:
    return {
        "live_asr_enabled": store.env_bool("LIVE_ASR_ENABLED", False),
        "live_asr_chunk_seconds": store.env_int("LIVE_ASR_CHUNK_SECONDS", 30),
        "live_summary_interval_seconds": store.env_int("LIVE_SUMMARY_INTERVAL_SECONDS", 180),
        "live_audio_min_free_bytes": store.env_int("LIVE_AUDIO_MIN_FREE_BYTES", 1073741824),
    }


def _live_analysis_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "live_asr_enabled": bool(value.get("live_asr_enabled", base["live_asr_enabled"])),
        "live_asr_chunk_seconds": store.clamp_int(value.get("live_asr_chunk_seconds", base["live_asr_chunk_seconds"]), base["live_asr_chunk_seconds"], 10, 60),
        "live_summary_interval_seconds": store.clamp_int(value.get("live_summary_interval_seconds", base["live_summary_interval_seconds"]), base["live_summary_interval_seconds"], 60, 7200),
        "live_audio_min_free_bytes": store.clamp_int(value.get("live_audio_min_free_bytes", base["live_audio_min_free_bytes"]), base["live_audio_min_free_bytes"], 0, 10**12),
    }


def load_live_analysis(database) -> dict[str, Any]:
    return store.load_section(database, LIVE_ANALYSIS_KEY, _live_analysis_defaults, _live_analysis_normalize)


def save_live_analysis(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, LIVE_ANALYSIS_KEY, payload, _live_analysis_defaults, _live_analysis_normalize)


def public_live_analysis(database) -> dict[str, Any]:
    return load_live_analysis(database)


def _stream_defaults() -> dict[str, Any]:
    return {
        "enabled": store.env_bool("STREAM_QUALITY_ENABLED", True),
        "pause_during_recording": store.env_bool("STREAM_QUALITY_PAUSE_DURING_RECORDING", True),
        "only_auto_channels": store.env_bool("STREAM_QUALITY_ONLY_AUTO_CHANNELS", True),
        "skip_udpxy": store.env_bool("STREAM_QUALITY_SKIP_UDPXY", True),
        "per_host_delay_seconds": store.env_float("STREAM_QUALITY_PER_HOST_DELAY_SECONDS", 2.0),
        "sample_count": store.env_int("STREAM_QUALITY_SAMPLE_COUNT", 2),
        "timeout_seconds": store.env_float("STREAM_QUALITY_TIMEOUT_SECONDS", 20),
        "workers": store.env_int("STREAM_QUALITY_WORKERS", 3),
        "interval_seconds": store.env_float("STREAM_QUALITY_INTERVAL_SECONDS", 3600),
    }


def _stream_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "enabled": bool(value.get("enabled", base["enabled"])),
        "pause_during_recording": bool(value.get("pause_during_recording", base["pause_during_recording"])),
        "only_auto_channels": bool(value.get("only_auto_channels", base["only_auto_channels"])),
        "skip_udpxy": bool(value.get("skip_udpxy", base["skip_udpxy"])),
        "per_host_delay_seconds": store.clamp_float(value.get("per_host_delay_seconds", base["per_host_delay_seconds"]), base["per_host_delay_seconds"], 0, 60),
        "sample_count": store.clamp_int(value.get("sample_count", base["sample_count"]), base["sample_count"], 1, 20),
        "timeout_seconds": store.clamp_float(value.get("timeout_seconds", base["timeout_seconds"]), base["timeout_seconds"], 1, 300),
        "workers": store.clamp_int(value.get("workers", base["workers"]), base["workers"], 1, 32),
        "interval_seconds": store.clamp_float(value.get("interval_seconds", base["interval_seconds"]), base["interval_seconds"], 900, 86400),
    }


def load_stream_quality(database) -> dict[str, Any]:
    return store.load_section(database, STREAM_QUALITY_KEY, _stream_defaults, _stream_normalize)


def save_stream_quality(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, STREAM_QUALITY_KEY, payload, _stream_defaults, _stream_normalize)


def public_stream_quality(database) -> dict[str, Any]:
    return load_stream_quality(database)


def _embedding_defaults() -> dict[str, Any]:
    return {
        "backend": store.env_str("EMBEDDING_BACKEND", "none").lower() or "none",
        "model": store.env_str("EMBEDDING_MODEL", "BAAI/bge-m3"),
        "dimensions": store.env_int("EMBEDDING_DIMENSIONS", 1024),
    }


def _embedding_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "backend": _choice(value.get("backend", base["backend"]), EMBEDDING_BACKENDS, base["backend"]),
        "model": store.clean(value.get("model", base["model"])) or base["model"],
        "dimensions": store.clamp_int(value.get("dimensions", base["dimensions"]), base["dimensions"], 8, 8192),
    }


def load_embedding(database) -> dict[str, Any]:
    return store.load_section(database, EMBEDDING_KEY, _embedding_defaults, _embedding_normalize)


def save_embedding(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, EMBEDDING_KEY, payload, _embedding_defaults, _embedding_normalize)


def public_embedding(database) -> dict[str, Any]:
    payload = load_embedding(database)
    payload["supported_backends"] = sorted(EMBEDDING_BACKENDS)
    return payload


def _media_defaults() -> dict[str, Any]:
    return {
        "cache_max_bytes": store.env_int("MEDIA_CACHE_MAX_BYTES", 20 * 1024**3),
        "remux_timeout_seconds": store.env_int("MEDIA_REMUX_TIMEOUT_SECONDS", 300),
        "live_token_ttl_seconds": store.env_int("LIVE_TOKEN_TTL_SECONDS", 900),
        "live_proxy_timeout_seconds": store.env_float("LIVE_PROXY_TIMEOUT_SECONDS", 20),
        "queue_wait_warning_seconds": store.env_int("QUEUE_WAIT_WARNING_SECONDS", 1800),
        "queue_progress_warning_seconds": store.env_int("QUEUE_PROGRESS_WARNING_SECONDS", 1200),
    }


def _media_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "cache_max_bytes": store.clamp_int(value.get("cache_max_bytes", base["cache_max_bytes"]), base["cache_max_bytes"], 0, 10**14),
        "remux_timeout_seconds": store.clamp_int(value.get("remux_timeout_seconds", base["remux_timeout_seconds"]), base["remux_timeout_seconds"], 30, 7200),
        "live_token_ttl_seconds": store.clamp_int(value.get("live_token_ttl_seconds", base["live_token_ttl_seconds"]), base["live_token_ttl_seconds"], 30, 86400),
        "live_proxy_timeout_seconds": store.clamp_float(value.get("live_proxy_timeout_seconds", base["live_proxy_timeout_seconds"]), base["live_proxy_timeout_seconds"], 1, 300),
        "queue_wait_warning_seconds": store.clamp_int(value.get("queue_wait_warning_seconds", base["queue_wait_warning_seconds"]), base["queue_wait_warning_seconds"], 60, 86400),
        "queue_progress_warning_seconds": store.clamp_int(value.get("queue_progress_warning_seconds", base["queue_progress_warning_seconds"]), base["queue_progress_warning_seconds"], 60, 86400),
    }


def load_media(database) -> dict[str, Any]:
    return store.load_section(database, MEDIA_KEY, _media_defaults, _media_normalize)


def save_media(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, MEDIA_KEY, payload, _media_defaults, _media_normalize)


def public_media(database) -> dict[str, Any]:
    return load_media(database)


def _live_normalize_defaults() -> dict[str, Any]:
    return {
        "channels": store.env_str("LIVE_NORMALIZE_CHANNELS", ""),
        "max_channels": store.env_int("LIVE_NORMALIZE_MAX_CHANNELS", 2),
        "stale_seconds": store.env_int("LIVE_NORMALIZE_STALE_SECONDS", 60),
        "fps": store.env_int("LIVE_NORMALIZE_FPS", 25),
        "width": store.env_int("LIVE_NORMALIZE_WIDTH", 1280),
        "height": store.env_int("LIVE_NORMALIZE_HEIGHT", 720),
        "video_bitrate": store.env_str("LIVE_NORMALIZE_VIDEO_BITRATE", "3500k"),
        "video_maxrate": store.env_str("LIVE_NORMALIZE_VIDEO_MAXRATE", "4000k"),
        "video_bufsize": store.env_str("LIVE_NORMALIZE_VIDEO_BUFSIZE", "8000k"),
        "hls_list_size": store.env_int("LIVE_NORMALIZE_HLS_LIST_SIZE", 30),
        "hls_delete_threshold": store.env_int("LIVE_NORMALIZE_HLS_DELETE_THRESHOLD", 10),
        "max_track_duration_seconds": store.env_float("LIVE_NORMALIZE_MAX_TRACK_DURATION_SECONDS", 4.5),
        "max_av_drift_seconds": store.env_float("LIVE_NORMALIZE_MAX_AV_DRIFT_SECONDS", 3),
        "publish_interval": store.env_float("LIVE_NORMALIZE_PUBLISH_INTERVAL", 2),
        "publish_prebuffer": store.env_int("LIVE_NORMALIZE_PUBLISH_PREBUFFER", 10),
        "max_invalid_segments": store.env_int("LIVE_NORMALIZE_MAX_INVALID_SEGMENTS", 5),
    }


def _live_normalize_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "channels": store.clean(value.get("channels", base["channels"])),
        "max_channels": store.clamp_int(value.get("max_channels", base["max_channels"]), base["max_channels"], 1, 32),
        "stale_seconds": store.clamp_int(value.get("stale_seconds", base["stale_seconds"]), base["stale_seconds"], 30, 3600),
        "fps": store.clamp_int(value.get("fps", base["fps"]), base["fps"], 1, 60),
        "width": store.clamp_int(value.get("width", base["width"]), base["width"], 320, 3840),
        "height": store.clamp_int(value.get("height", base["height"]), base["height"], 180, 2160),
        "video_bitrate": store.clean(value.get("video_bitrate", base["video_bitrate"])) or base["video_bitrate"],
        "video_maxrate": store.clean(value.get("video_maxrate", base["video_maxrate"])) or base["video_maxrate"],
        "video_bufsize": store.clean(value.get("video_bufsize", base["video_bufsize"])) or base["video_bufsize"],
        "hls_list_size": store.clamp_int(value.get("hls_list_size", base["hls_list_size"]), base["hls_list_size"], 15, 120),
        "hls_delete_threshold": store.clamp_int(value.get("hls_delete_threshold", base["hls_delete_threshold"]), base["hls_delete_threshold"], 5, 60),
        "max_track_duration_seconds": store.clamp_float(value.get("max_track_duration_seconds", base["max_track_duration_seconds"]), base["max_track_duration_seconds"], 0.5, 30),
        "max_av_drift_seconds": store.clamp_float(value.get("max_av_drift_seconds", base["max_av_drift_seconds"]), base["max_av_drift_seconds"], 0.5, 30),
        "publish_interval": store.clamp_float(value.get("publish_interval", base["publish_interval"]), base["publish_interval"], 1, 30),
        "publish_prebuffer": store.clamp_int(value.get("publish_prebuffer", base["publish_prebuffer"]), base["publish_prebuffer"], 2, 60),
        "max_invalid_segments": store.clamp_int(value.get("max_invalid_segments", base["max_invalid_segments"]), base["max_invalid_segments"], 2, 50),
    }


def load_live_normalize(database) -> dict[str, Any]:
    return store.load_section(database, LIVE_NORMALIZE_KEY, _live_normalize_defaults, _live_normalize_normalize)


def save_live_normalize(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, LIVE_NORMALIZE_KEY, payload, _live_normalize_defaults, _live_normalize_normalize)


def public_live_normalize(database) -> dict[str, Any]:
    return load_live_normalize(database)


def _push_runtime_defaults() -> dict[str, Any]:
    return {
        "poll_seconds": store.env_float("PUSH_POLL_SECONDS", 10),
        "max_retries": store.env_int("PUSH_MAX_RETRIES", 3),
    }


def _push_runtime_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "poll_seconds": store.clamp_float(value.get("poll_seconds", base["poll_seconds"]), base["poll_seconds"], 1, 3600),
        "max_retries": store.clamp_int(value.get("max_retries", base["max_retries"]), base["max_retries"], 0, 50),
    }


OUTBOUND_PROXY_KEY = "outbound_proxy"


def _proxy_defaults() -> dict[str, Any]:
    shared = store.env_str("HTTP_PROXY", "") or store.env_str("MODEL_HTTP_PROXY", "")
    https = store.env_str("HTTPS_PROXY", "") or shared
    no_proxy = store.env_str("NO_PROXY", "") or store.env_str("MODEL_NO_PROXY", "localhost,127.0.0.1,mongodb")
    return {"http_proxy": shared, "https_proxy": https, "no_proxy": no_proxy}


def _proxy_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "http_proxy": store.clean(value.get("http_proxy", base["http_proxy"])),
        "https_proxy": store.clean(value.get("https_proxy", base["https_proxy"])),
        "no_proxy": store.clean(value.get("no_proxy", base["no_proxy"])),
    }


def load_outbound_proxy(database) -> dict[str, Any]:
    return store.load_section(database, OUTBOUND_PROXY_KEY, _proxy_defaults, _proxy_normalize)


def save_outbound_proxy(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, OUTBOUND_PROXY_KEY, payload, _proxy_defaults, _proxy_normalize)


def public_outbound_proxy(database) -> dict[str, Any]:
    return load_outbound_proxy(database)


def apply_outbound_proxy(database=None) -> dict[str, Any]:
    """Publish the effective proxy to the process so HTTP clients pick it up."""
    config = load_outbound_proxy(database)
    mapping = {
        "HTTP_PROXY": config["http_proxy"],
        "HTTPS_PROXY": config["https_proxy"],
        "NO_PROXY": config["no_proxy"],
        "http_proxy": config["http_proxy"],
        "https_proxy": config["https_proxy"],
        "no_proxy": config["no_proxy"],
    }
    for name, value in mapping.items():
        if value:
            os.environ[name] = value
        else:
            os.environ.pop(name, None)
    return config


PUSH_RUNTIME_SECRETS: set[str] = set()


def load_push_runtime(database) -> dict[str, Any]:
    return store.load_section(database, PUSH_RUNTIME_KEY, _push_runtime_defaults, _push_runtime_normalize)


def save_push_runtime(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, PUSH_RUNTIME_KEY, payload, _push_runtime_defaults, _push_runtime_normalize, PUSH_RUNTIME_SECRETS)


def public_push_runtime(database) -> dict[str, Any]:
    return store.publicize(load_push_runtime(database), PUSH_RUNTIME_SECRETS)


def _catchup_defaults() -> dict[str, Any]:
    return {
        "enabled": store.env_bool("CATCHUP_ENABLED", True),
        "settle_seconds": store.env_int("CATCHUP_SETTLE_SECONDS", 120),
        "job_concurrency": store.env_int("CATCHUP_JOB_CONCURRENCY", 1),
        "segment_concurrency": store.env_int("CATCHUP_SEGMENT_CONCURRENCY", 16),
        "default_timezone": store.env_str("CATCHUP_DEFAULT_TIMEZONE", "Asia/Shanghai") or "Asia/Shanghai",
        "segment_timeout_seconds": store.env_float("CATCHUP_SEGMENT_TIMEOUT_SECONDS", 20.0),
        "max_retries": store.env_int("CATCHUP_MAX_RETRIES", 3),
        "min_coverage_ratio": store.env_float("CATCHUP_MIN_COVERAGE_RATIO", 0.98),
        "auth_alert_cooldown_hours": store.env_int("CATCHUP_AUTH_ALERT_COOLDOWN_HOURS", 6),
    }


def _catchup_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    tz = store.clean(value.get("default_timezone", base["default_timezone"])) or base["default_timezone"]
    try:
        ZoneInfo(tz)
    except Exception:
        tz = base["default_timezone"]
    return {
        "enabled": bool(value.get("enabled", base["enabled"])),
        "settle_seconds": store.clamp_int(value.get("settle_seconds", base["settle_seconds"]), base["settle_seconds"], 0, 1800),
        "job_concurrency": store.clamp_int(value.get("job_concurrency", base["job_concurrency"]), base["job_concurrency"], 1, 2),
        "segment_concurrency": store.clamp_int(value.get("segment_concurrency", base["segment_concurrency"]), base["segment_concurrency"], 4, 32),
        "default_timezone": tz,
        "segment_timeout_seconds": store.clamp_float(value.get("segment_timeout_seconds", base["segment_timeout_seconds"]), base["segment_timeout_seconds"], 5.0, 120.0),
        "max_retries": store.clamp_int(value.get("max_retries", base["max_retries"]), base["max_retries"], 0, 10),
        "min_coverage_ratio": store.clamp_float(value.get("min_coverage_ratio", base["min_coverage_ratio"]), base["min_coverage_ratio"], 0.5, 1.0),
        "auth_alert_cooldown_hours": store.clamp_int(value.get("auth_alert_cooldown_hours", base["auth_alert_cooldown_hours"]), base["auth_alert_cooldown_hours"], 1, 72),
    }


def load_catchup(database) -> dict[str, Any]:
    return store.load_section(database, CATCHUP_KEY, _catchup_defaults, _catchup_normalize)


def save_catchup(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, CATCHUP_KEY, payload, _catchup_defaults, _catchup_normalize)


def public_catchup_settings(database) -> dict[str, Any]:
    return load_catchup(database)


def _media_lifecycle_defaults() -> dict[str, Any]:
    return {
        "enabled": store.env_bool("MEDIA_LIFECYCLE_ENABLED", False),
        "interval_seconds": store.env_int("MEDIA_LIFECYCLE_INTERVAL_SECONDS", 86400),
        "retention_days": store.env_int("MEDIA_LIFECYCLE_RETENTION_DAYS", 0),
        "min_free_gib": store.env_float("MEDIA_LIFECYCLE_MIN_FREE_GIB", 20.0),
        "batch_limit": store.env_int("MEDIA_LIFECYCLE_BATCH_LIMIT", 20),
    }


def _media_lifecycle_normalize(value: dict[str, Any], base: dict[str, Any]) -> dict[str, Any]:
    return {
        "enabled": bool(value.get("enabled", base["enabled"])),
        "interval_seconds": store.clamp_int(value.get("interval_seconds", base["interval_seconds"]), base["interval_seconds"], 3600, 604800),
        "retention_days": store.clamp_int(value.get("retention_days", base["retention_days"]), base["retention_days"], 0, 3650),
        "min_free_gib": store.clamp_float(value.get("min_free_gib", base["min_free_gib"]), base["min_free_gib"], 0.0, 100000.0),
        "batch_limit": store.clamp_int(value.get("batch_limit", base["batch_limit"]), base["batch_limit"], 1, 500),
    }


def load_media_lifecycle(database) -> dict[str, Any]:
    return store.load_section(database, MEDIA_LIFECYCLE_KEY, _media_lifecycle_defaults, _media_lifecycle_normalize)


def save_media_lifecycle(database, payload: dict[str, Any]) -> dict[str, Any]:
    return store.save_section(database, MEDIA_LIFECYCLE_KEY, payload, _media_lifecycle_defaults, _media_lifecycle_normalize)


def public_media_lifecycle(database) -> dict[str, Any]:
    return load_media_lifecycle(database)


SECTIONS: dict[str, tuple[Callable, Callable, Callable]] = {
    "outbound_proxy": (load_outbound_proxy, save_outbound_proxy, public_outbound_proxy),
    "llm": (load_llm, save_llm, public_llm),
    "asr": (load_asr, save_asr, public_asr),
    "epg": (load_epg, save_epg, public_epg),
    "recording_runtime": (load_recording_runtime, save_recording_runtime, public_recording_runtime),
    "catchup": (load_catchup, save_catchup, public_catchup_settings),
    "live_analysis": (load_live_analysis, save_live_analysis, public_live_analysis),
    "stream_quality": (load_stream_quality, save_stream_quality, public_stream_quality),
    "embedding": (load_embedding, save_embedding, public_embedding),
    "media": (load_media, save_media, public_media),
    "media_lifecycle": (load_media_lifecycle, save_media_lifecycle, public_media_lifecycle),
    "live_normalize": (load_live_normalize, save_live_normalize, public_live_normalize),
    "push_runtime": (load_push_runtime, save_push_runtime, public_push_runtime),
}


def public_all(database) -> dict[str, Any]:
    return {name: public(database) for name, (_load, _save, public) in SECTIONS.items()}
