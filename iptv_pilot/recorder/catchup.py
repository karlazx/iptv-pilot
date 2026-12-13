"""Bounded concurrent HTTP HLS downloader for catchup / TVOD recordings.

Downloads HLS catchup playlists directly via Python ``httpx`` using a bounded
sliding window (default 16 concurrent segments, < 64 MiB in-flight memory cap)
and streams decrypted MPEG-TS segments sequentially into ``.ts.part`` before
atomically publishing standard ``.ts`` files.

Avoids invoking ``ffmpeg`` against long query URLs (which can segfault in some
builds) and never buffers whole programmes in RAM or ``/dev/shm``.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin

import httpx
from pymongo import ReturnDocument

from iptv_pilot.common.runtime import is_draining
from iptv_pilot.push import settings as push_settings
from iptv_pilot.push.providers import EmailProvider
from iptv_pilot.recorder.encoding import load_settings as load_encode_settings
from iptv_pilot.settings import load_catchup, load_recording_runtime
from iptv_pilot.sources.catchup import (
    redact_stream_url,
    redact_urls_in_text,
    render_catchup_url,
)

logger = logging.getLogger(__name__)

MAX_READY_BUFFER_BYTES = 64 * 1024 * 1024  # 64 MiB hard cap for out-of-order segments
DEFAULT_HEADERS = {
    "User-Agent": "IPTVPilot/1.0",
    "Accept": "application/vnd.apple.mpegurl, application/x-mpegURL, video/mp2t, */*",
}

_BANDWIDTH_RE = re.compile(r"BANDWIDTH=(\d+)", re.IGNORECASE)
_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]+)')


class CatchupDownloadError(RuntimeError):
    """Raised when a catchup HLS download fails integrity or network checks."""


class CatchupAuthExpiredError(CatchupDownloadError):
    """Raised on HTTP 401/403 from the upstream catchup server."""

    def __init__(self, status_code: int, message: str = "") -> None:
        self.status_code = status_code
        super().__init__(message or f"上游回放鉴权失效（HTTP {status_code}）")


@dataclass(frozen=True)
class KeySpec:
    method: str
    uri: str | None = None
    iv: bytes | None = None


@dataclass(frozen=True)
class SegmentSpec:
    index: int
    media_sequence: int
    url: str
    duration: float
    key: KeySpec | None = None


@dataclass(frozen=True)
class ParsedPlaylist:
    is_master: bool
    variant_url: str | None = None
    segments: tuple[SegmentSpec, ...] = ()
    total_duration: float = 0.0


@dataclass(frozen=True)
class DownloadResult:
    output_path: Path
    size_bytes: int
    segments_total: int
    segments_ok: int
    segments_failed: int
    coverage_ratio: float
    playlist_duration_sec: float
    elapsed_sec: float
    speed_mbps: float
    realtime_x: float


def _parse_attrs(raw: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _ATTR_RE.finditer(raw):
        key = match.group(1).upper()
        value = match.group(2).strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        attrs[key] = value
    return attrs


def _parse_iv(raw: str | None) -> bytes | None:
    if not raw:
        return None
    cleaned = raw.strip()
    if cleaned.lower().startswith("0x"):
        cleaned = cleaned[2:]
    cleaned = cleaned.zfill(32)
    try:
        return bytes.fromhex(cleaned)[-16:]
    except ValueError:
        return None


def parse_hls_playlist(text: str, base_url: str) -> ParsedPlaylist:
    """Parse an HLS Master or Media playlist into structured segment specs."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or not lines[0].startswith("#EXTM3U"):
        raise CatchupDownloadError("上游回放返回的不是有效的 HLS 播放列表（缺少 #EXTM3U）")

    # Master playlist detection
    variants: list[tuple[int, str]] = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        if line.startswith("#EXT-X-STREAM-INF:"):
            bw_match = _BANDWIDTH_RE.search(line)
            bandwidth = int(bw_match.group(1)) if bw_match else 0
            nxt = idx + 1
            while nxt < len(lines) and lines[nxt].startswith("#"):
                nxt += 1
            if nxt < len(lines):
                variants.append((bandwidth, urljoin(base_url, lines[nxt])))
            idx = nxt + 1
            continue
        idx += 1
    if variants:
        variants.sort(key=lambda item: item[0], reverse=True)
        return ParsedPlaylist(is_master=True, variant_url=variants[0][1])

    # Media playlist
    media_sequence = 0
    current_key: KeySpec | None = None
    pending_duration = 0.0
    segments: list[SegmentSpec] = []
    seg_index = 0

    for line in lines:
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                media_sequence = int(line.split(":", 1)[1].strip())
            except ValueError:
                media_sequence = 0
        elif line.startswith("#EXT-X-KEY:"):
            attrs = _parse_attrs(line.split(":", 1)[1])
            method = attrs.get("METHOD", "NONE").upper()
            if method == "NONE":
                current_key = None
            elif method == "AES-128":
                uri = attrs.get("URI")
                if not uri:
                    raise CatchupDownloadError("AES-128 加密播放列表缺少密钥 URI")
                current_key = KeySpec(
                    method="AES-128",
                    uri=urljoin(base_url, uri),
                    iv=_parse_iv(attrs.get("IV")),
                )
            else:
                raise CatchupDownloadError(f"暂不支持的 HLS 加密方式：{method}")
        elif line.startswith("#EXTINF:"):
            raw_dur = line.split(":", 1)[1].split(",", 1)[0].strip()
            try:
                pending_duration = max(0.0, float(raw_dur))
            except ValueError:
                pending_duration = 0.0
        elif line.startswith("#"):
            continue
        else:
            segments.append(
                SegmentSpec(
                    index=seg_index,
                    media_sequence=media_sequence + seg_index,
                    url=urljoin(base_url, line),
                    duration=pending_duration,
                    key=current_key,
                )
            )
            seg_index += 1
            pending_duration = 0.0

    if not segments:
        raise CatchupDownloadError("上游回放播放列表不包含任何媒体分片")

    total_duration = sum(seg.duration for seg in segments)
    return ParsedPlaylist(
        is_master=False,
        segments=tuple(segments),
        total_duration=total_duration,
    )


def _decrypt_aes128_cbc(data: bytes, key: bytes, iv: bytes) -> bytes:
    """Decrypt AES-128-CBC with PKCS7 unpadding."""
    if len(key) != 16 or len(iv) != 16:
        raise CatchupDownloadError("AES-128 密钥或 IV 长度无效")
    try:
        from cryptography.hazmat.primitives import padding as sym_padding
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
        decryptor = cipher.decryptor()
        padded = decryptor.update(data) + decryptor.finalize()
        unpadder = sym_padding.PKCS7(128).unpadder()
        return unpadder.update(padded) + unpadder.finalize()
    except ImportError:
        pass

    try:
        proc = subprocess.run(
            ["openssl", "enc", "-d", "-aes-128-cbc", "-K", key.hex(), "-iv", iv.hex()],
            input=data,
            capture_output=True,
            check=True,
            timeout=15,
        )
        return proc.stdout
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        raise CatchupDownloadError("运行环境缺少 AES-128 解密支持") from exc


def _is_valid_ts_payload(payload: bytes) -> bool:
    """Verify MPEG-TS sync byte (0x47), allowing optional leading ID3 header."""
    if not payload:
        return False
    if payload[0] == 0x47:
        return True
    if payload[:3] == b"ID3" and len(payload) >= 10:
        # Synchsafe 28-bit ID3v2 tag size
        size = (
            ((payload[6] & 0x7F) << 21)
            | ((payload[7] & 0x7F) << 14)
            | ((payload[8] & 0x7F) << 7)
            | (payload[9] & 0x7F)
        )
        offset = 10 + size
        if offset < len(payload) and payload[offset] == 0x47:
            return True
    return False


def _fetch_text_or_raise(client: httpx.Client, url: str) -> tuple[str, str]:
    try:
        response = client.get(url)
    except httpx.HTTPError as exc:
        raise CatchupDownloadError(f"请求回放播放列表失败：{redact_urls_in_text(str(exc))}") from exc
    if response.status_code in {401, 403}:
        raise CatchupAuthExpiredError(response.status_code)
    if response.status_code != 200:
        raise CatchupDownloadError(f"回放播放列表返回 HTTP {response.status_code}")
    return response.text, str(response.url)


def _download_segment(
    client: httpx.Client,
    seg: SegmentSpec,
    key_bytes: bytes | None,
    *,
    max_retries: int,
    retry_base_delay: float,
) -> bytes:
    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            response = client.get(seg.url)
            if response.status_code in {401, 403}:
                raise CatchupAuthExpiredError(response.status_code)
            if response.status_code != 200:
                raise CatchupDownloadError(f"分片 #{seg.index} 返回 HTTP {response.status_code}")
            payload = response.content
            if not payload:
                raise CatchupDownloadError(f"分片 #{seg.index} 响应为空")
            if seg.key and seg.key.method == "AES-128":
                if key_bytes is None:
                    raise CatchupDownloadError(f"分片 #{seg.index} 缺少 AES-128 密钥")
                iv = seg.key.iv if seg.key.iv is not None else seg.media_sequence.to_bytes(16, "big")
                payload = _decrypt_aes128_cbc(payload, key_bytes, iv)
            if not _is_valid_ts_payload(payload):
                raise CatchupDownloadError(f"分片 #{seg.index} 非有效 MPEG-TS 数据（缺少 0x47 同步字节）")
            return payload
        except CatchupAuthExpiredError:
            raise
        except (httpx.HTTPError, CatchupDownloadError) as exc:
            last_error = exc
            if attempt < max_retries and retry_base_delay > 0:
                time.sleep(retry_base_delay * (2**attempt))
    raise CatchupDownloadError(f"分片 #{seg.index} 重试 {max_retries} 次后失败：{last_error}")


def download_catchup_to_ts(
    playlist_url: str,
    output_path: Path,
    *,
    segment_concurrency: int = 16,
    segment_timeout_seconds: float = 20.0,
    max_retries: int = 3,
    min_coverage_ratio: float = 0.98,
    retry_base_delay: float = 1.0,
    max_ready_buffer_bytes: int = MAX_READY_BUFFER_BYTES,
    progress_callback: Callable[[int, int, int], None] | None = None,
) -> DownloadResult:
    """Download an HLS catchup playlist to ``output_path`` via bounded concurrent window."""
    started = time.monotonic()
    concurrency = max(1, min(32, int(segment_concurrency)))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    part_path = output_path.with_name(output_path.name + ".part")
    part_path.unlink(missing_ok=True)

    limits = httpx.Limits(
        max_connections=max(concurrency + 4, 20),
        max_keepalive_connections=max(concurrency, 16),
    )
    with httpx.Client(
        headers=DEFAULT_HEADERS,
        follow_redirects=True,
        timeout=httpx.Timeout(segment_timeout_seconds),
        limits=limits,
    ) as client:
        text, final_url = _fetch_text_or_raise(client, playlist_url)
        parsed = parse_hls_playlist(text, final_url)
        # Follow up to 2 levels of Master -> Media playlist
        depth = 0
        while parsed.is_master and parsed.variant_url and depth < 2:
            text, final_url = _fetch_text_or_raise(client, parsed.variant_url)
            parsed = parse_hls_playlist(text, final_url)
            depth += 1
        if parsed.is_master:
            raise CatchupDownloadError("HLS Master 播放列表嵌套过深")

        segments = parsed.segments
        total = len(segments)

        # Pre-fetch unique AES-128 keys if encrypted.
        key_cache: dict[str, bytes] = {}
        for seg in segments:
            if seg.key and seg.key.method == "AES-128" and seg.key.uri and seg.key.uri not in key_cache:
                try:
                    kresp = client.get(seg.key.uri)
                except httpx.HTTPError as exc:
                    raise CatchupDownloadError(f"拉取 AES-128 密钥失败：{redact_urls_in_text(str(exc))}") from exc
                if kresp.status_code in {401, 403}:
                    raise CatchupAuthExpiredError(kresp.status_code)
                if kresp.status_code != 200 or len(kresp.content) != 16:
                    raise CatchupDownloadError(f"AES-128 密钥响应无效（HTTP {kresp.status_code}）")
                key_cache[seg.key.uri] = kresp.content

        max_failed = int(total * max(0.0, 1.0 - min_coverage_ratio))
        max_window = max(concurrency * 2, 16)
        next_submit = 0
        next_write = 0
        ready: dict[int, bytes | None] = {}
        ready_bytes = 0
        in_flight: dict[Future, int] = {}
        segments_ok = 0
        segments_failed = 0
        bytes_written = 0
        last_progress_at = started

        try:
            with part_path.open("wb") as handle, ThreadPoolExecutor(
                max_workers=concurrency, thread_name_prefix="catchup-seg"
            ) as pool:
                while next_write < total:
                    # Submit new tasks while respecting concurrency and RAM buffer bounds.
                    while (
                        next_submit < total
                        and len(in_flight) < concurrency
                        and (next_submit - next_write) < max_window
                        and ready_bytes < max_ready_buffer_bytes
                    ):
                        seg = segments[next_submit]
                        key_bytes = key_cache.get(seg.key.uri) if (seg.key and seg.key.uri) else None
                        future = pool.submit(
                            _download_segment,
                            client,
                            seg,
                            key_bytes,
                            max_retries=max_retries,
                            retry_base_delay=retry_base_delay,
                        )
                        in_flight[future] = next_submit
                        next_submit += 1

                    # If head segment isn't submitted yet because ready_bytes hit cap, still allow next_write to drain.
                    if not in_flight:
                        break

                    done, _ = wait(in_flight.keys(), return_when=FIRST_COMPLETED)
                    for future in done:
                        seg_idx = in_flight.pop(future)
                        try:
                            chunk = future.result()
                            ready[seg_idx] = chunk
                            ready_bytes += len(chunk)
                        except CatchupAuthExpiredError:
                            for pending in in_flight:
                                pending.cancel()
                            raise
                        except Exception as exc:
                            segments_failed += 1
                            ready[seg_idx] = None
                            logger.warning(
                                "catchup segment failed idx=%s/%s failed=%s/%s err=%s",
                                seg_idx,
                                total,
                                segments_failed,
                                max_failed,
                                redact_urls_in_text(str(exc)),
                            )
                            if segments_failed > max_failed:
                                for pending in in_flight:
                                    pending.cancel()
                                raise CatchupDownloadError(
                                    f"回放分片缺失过多（失败 {segments_failed}/{total}，低于完整率阈值 {min_coverage_ratio:.0%}）"
                                ) from exc

                    while next_write in ready:
                        chunk = ready.pop(next_write)
                        if chunk is not None:
                            ready_bytes -= len(chunk)
                            handle.write(chunk)
                            bytes_written += len(chunk)
                            segments_ok += 1
                        next_write += 1

                    now_mono = time.monotonic()
                    if progress_callback and (
                        next_write == total
                        or segments_ok % 10 == 0
                        or (now_mono - last_progress_at) >= 5.0
                    ):
                        progress_callback(segments_ok, total, bytes_written)
                        last_progress_at = now_mono

                handle.flush()
        except Exception:
            part_path.unlink(missing_ok=True)
            raise

    if segments_ok == 0 or bytes_written == 0:
        part_path.unlink(missing_ok=True)
        raise CatchupDownloadError("回放下载未写入任何有效分片数据")

    coverage = segments_ok / total if total > 0 else 0.0
    if coverage < min_coverage_ratio:
        part_path.unlink(missing_ok=True)
        raise CatchupDownloadError(
            f"回放分片完整率不足（{segments_ok}/{total} = {coverage:.1%} < {min_coverage_ratio:.0%}）"
        )

    os.replace(part_path, output_path)
    elapsed = max(0.01, time.monotonic() - started)
    speed_mbps = (bytes_written / (1024 * 1024)) / elapsed
    realtime_x = (parsed.total_duration / elapsed) if parsed.total_duration > 0 else 0.0
    return DownloadResult(
        output_path=output_path,
        size_bytes=bytes_written,
        segments_total=total,
        segments_ok=segments_ok,
        segments_failed=segments_failed,
        coverage_ratio=round(coverage, 4),
        playlist_duration_sec=round(parsed.total_duration, 2),
        elapsed_sec=round(elapsed, 2),
        speed_mbps=round(speed_mbps, 2),
        realtime_x=round(realtime_x, 1),
    )


def _safe_name(value: str) -> str:
    return re.sub(r"[^\w\-.一-鿿]+", "_", value).strip("_") or "recording"


def _probe_duration(path: Path) -> float | None:
    try:
        from iptv_pilot.recorder.main import probe_media_duration

        return probe_media_duration(path)
    except Exception:
        return None


def claim_catchup_recording(database, worker_id: str) -> dict[str, Any] | None:
    """Atomically claim one eligible catchup recording task (isolated from live slots)."""
    if is_draining(database, "recorder"):
        return None
    cfg = load_catchup(database)
    if not cfg.get("enabled", True):
        return None
    runtime = load_recording_runtime(database)
    lease_sec = max(30, int(runtime["lease_seconds"]))
    now = datetime.now(UTC)
    stale_before = now - timedelta(seconds=lease_sec * 2)
    claim_id = uuid.uuid4().hex
    return database.recordings.find_one_and_update(
        {
            "capture_mode": "catchup",
            "$and": [
                {
                    "$or": [
                        {"status": "queued"},
                        {"status": "recording", "heartbeat_at": {"$lte": stale_before}},
                        {
                            "status": "recording",
                            "heartbeat_at": {"$exists": False},
                            "recording_started_at": {"$lte": stale_before},
                        },
                    ]
                },
                {
                    "$or": [
                        {"eligible_at": None},
                        {"eligible_at": {"$exists": False}},
                        {"eligible_at": {"$lte": now}},
                    ]
                },
                {
                    "$or": [
                        {"next_attempt_at": None},
                        {"next_attempt_at": {"$exists": False}},
                        {"next_attempt_at": {"$lte": now}},
                    ]
                },
            ],
        },
        {
            "$set": {
                "status": "recording",
                "recording_started_at": now,
                "claim_id": claim_id,
                "claimed_by": worker_id,
                "heartbeat_at": now,
            },
            "$inc": {"attempt": 1},
        },
        sort=[("eligible_at", 1), ("start_time", 1)],
        return_document=ReturnDocument.AFTER,
    )


def handle_catchup_auth_expired(
    database,
    channel_id: str,
    reason: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Mark channel catchup auth_expired, emit cooldown-limited alert, and fallback future tasks to live."""
    now = now or datetime.now(UTC)
    cfg = load_catchup(database)
    cooldown_hours = max(1, int(cfg.get("auth_alert_cooldown_hours", 6)))
    clean_reason = redact_urls_in_text(reason)

    channel = database.channels.find_one({"channel_id": channel_id}) or {}
    catchup = channel.get("catchup") if isinstance(channel.get("catchup"), dict) else {}
    alert_until = catchup.get("auth_alert_until")
    should_alert = not isinstance(alert_until, datetime) or (
        (alert_until.replace(tzinfo=UTC) if alert_until.tzinfo is None else alert_until) <= now
    )

    update_fields: dict[str, Any] = {
        "catchup.health": "auth_expired",
        "catchup.last_error": clean_reason,
        "updated_at": now,
    }
    if should_alert:
        update_fields["catchup.auth_alert_until"] = now + timedelta(hours=cooldown_hours)

    database.channels.update_one({"channel_id": channel_id}, {"$set": update_fields})

    # Convert any unfinished queued catchup recordings for this channel back to live capture.
    fallback_res = database.recordings.update_many(
        {
            "channel_id": channel_id,
            "capture_mode": "catchup",
            "status": "queued",
            "scheduled_end": {"$gt": now},
        },
        {
            "$set": {
                "capture_mode": "live",
                "catchup_fallback_reason": "auth_expired",
                "updated_at": now,
            },
            "$unset": {"eligible_at": ""},
        },
    )

    alert_sent = False
    if should_alert:
        alert_text = (
            f"IPTVPilot 回放鉴权失效告警\n\n"
            f"频道：{channel.get('name_override') or channel.get('name') or channel_id} ({channel_id})\n"
            f"原因：{clean_reason}\n"
            f"处理：已将未结束的 {fallback_res.modified_count} 条预约自动降级为实时直播录制；"
            f"请前往「直播源管理 → 批量刷新回放签名」更新鉴权参数（冷却 {cooldown_hours} 小时）。"
        )
        push_status = "skipped"
        try:
            push_cfg = push_settings.load_config(database)
            if push_cfg.get("provider") == "email":
                EmailProvider(push_cfg.get("email")).push_text(alert_text)
                alert_sent = True
                push_status = "delivered"
        except Exception as exc:
            push_status = "failed"
            logger.warning("catchup auth alert push failed channel=%s err=%s", channel_id, exc)
        try:
            event_provider = "email" if alert_sent or push_status == "failed" else "system"
            database.push_events.update_one(
                {"summary_id": f"catchup-auth:{channel_id}", "provider": event_provider},
                {
                    "$set": {
                        "event_type": "catchup_auth_expired",
                        "channel_id": channel_id,
                        "status": push_status,
                        "detail": clean_reason,
                        "updated_at": now,
                    },
                    "$setOnInsert": {"created_at": now},
                },
                upsert=True,
            )
        except Exception:
            logger.debug("could not persist catchup alert push_event", exc_info=True)

    logger.warning(
        "catchup_auth_expired channel=%s fallback_to_live=%s alert_sent=%s reason=%s",
        channel_id,
        fallback_res.modified_count,
        alert_sent,
        clean_reason,
    )
    return {
        "channel_id": channel_id,
        "alert_triggered": should_alert,
        "alert_sent": alert_sent,
        "fallback_count": fallback_res.modified_count,
    }


def process_catchup_recording(
    database,
    recording: dict[str, Any],
    *,
    recording_root: Path | None = None,
    retry_base_delay: float = 1.0,
) -> None:
    """Execute one claimed catchup recording task and publish standard .ts output."""
    claim_id = recording["claim_id"]
    channel_id = recording["channel_id"]
    now = datetime.now(UTC)
    root = recording_root or Path(os.getenv("RECORDINGS_ROOT", "/data/recordings"))
    cfg = load_catchup(database)

    channel = database.channels.find_one({"channel_id": channel_id})
    if not channel or not isinstance(channel.get("catchup"), dict) or not channel["catchup"].get("enabled"):
        raise CatchupDownloadError(f"频道 {channel_id} 未配置或已关闭回放源")

    start_time = recording.get("scheduled_start") or recording["start_time"]
    end_time = recording.get("scheduled_end") or recording["end_time"]
    rendered_url = render_catchup_url(
        channel["catchup"],
        start_time,
        end_time,
        live_url=channel.get("m3u_url"),
    )
    redacted_url = redact_stream_url(rendered_url)

    channel_dir = root / _safe_name(channel_id)
    channel_dir.mkdir(parents=True, exist_ok=True)
    filename = (
        f"{_safe_name(recording.get('program_title') or 'catchup')}_"
        f"{recording['start_time']:%Y%m%d_%H%M}_"
        f"{str(recording['_id'])[-8:]}_{claim_id[:8]}.ts"
    )
    output_path = channel_dir / filename

    logger.info(
        "catchup_download_start recording_id=%s channel=%s start=%s end=%s url=%s",
        recording["_id"],
        channel_id,
        start_time.isoformat(),
        end_time.isoformat(),
        redacted_url,
    )

    def _on_progress(ok_count: int, total_count: int, written_bytes: int) -> None:
        database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            {
                "$set": {
                    "heartbeat_at": datetime.now(UTC),
                    "catchup_progress": {
                        "downloaded_segments": ok_count,
                        "total_segments": total_count,
                        "bytes_written": written_bytes,
                    },
                }
            },
        )

    result = download_catchup_to_ts(
        rendered_url,
        output_path,
        segment_concurrency=int(cfg.get("segment_concurrency", 16)),
        segment_timeout_seconds=float(cfg.get("segment_timeout_seconds", 20.0)),
        max_retries=int(cfg.get("max_retries", 3)),
        min_coverage_ratio=float(cfg.get("min_coverage_ratio", 0.98)),
        retry_base_delay=retry_base_delay,
        progress_callback=_on_progress,
    )

    probed_duration = _probe_duration(output_path)
    final_duration = int(round(probed_duration or result.playlist_duration_sec or (end_time - start_time).total_seconds()))
    encode_settings = load_encode_settings(database)
    finished_at = datetime.now(UTC)

    database.recordings.update_one(
        {"_id": recording["_id"], "claim_id": claim_id},
        {
            "$set": {
                "status": "completed",
                "capture_state": "completed",
                "capture_method": "catchup_http",
                "file_path": str(output_path),
                "asr_source_path": str(output_path),
                "duration_sec": max(1, final_duration),
                "size_bytes": result.size_bytes,
                "capture_started_at": now,
                "capture_ended_at": finished_at,
                "completed_at": finished_at,
                "next_attempt_at": None,
                "error": None,
                "skip_reason": None,
                "partial": False,
                "encode_status": "pending" if encode_settings.get("enabled") else "disabled",
                "encode_retry_count": 0,
                "next_encode_attempt_at": None,
                "catchup_progress": {
                    "downloaded_segments": result.segments_ok,
                    "total_segments": result.segments_total,
                    "bytes_written": result.size_bytes,
                },
                "catchup_stats": {
                    "segments_total": result.segments_total,
                    "segments_ok": result.segments_ok,
                    "segments_failed": result.segments_failed,
                    "coverage_ratio": result.coverage_ratio,
                    "elapsed_sec": result.elapsed_sec,
                    "speed_mbps": result.speed_mbps,
                    "realtime_x": result.realtime_x,
                },
            }
        },
    )
    logger.info(
        "catchup_download_done recording_id=%s channel=%s segments=%s/%s bytes=%s elapsed=%.2fs speed_mbps=%.2f realtime_x=%.1f url=%s",
        recording["_id"],
        channel_id,
        result.segments_ok,
        result.segments_total,
        result.size_bytes,
        result.elapsed_sec,
        result.speed_mbps,
        result.realtime_x,
        redacted_url,
    )


def handle_catchup_failure(database, recording: dict[str, Any], exc: Exception) -> None:
    """Handle transient or auth_expired errors for a claimed catchup job."""
    now = datetime.now(UTC)
    claim_id = recording.get("claim_id")
    channel_id = recording["channel_id"]
    reason = redact_urls_in_text(str(exc))

    if isinstance(exc, CatchupAuthExpiredError):
        handle_catchup_auth_expired(database, channel_id, reason, now=now)
        scheduled_end = recording.get("scheduled_end") or recording.get("end_time")
        if isinstance(scheduled_end, datetime):
            se = scheduled_end.replace(tzinfo=UTC) if scheduled_end.tzinfo is None else scheduled_end
            if se > now:
                database.recordings.update_one(
                    {"_id": recording["_id"], "claim_id": claim_id},
                    {
                        "$set": {
                            "status": "queued",
                            "capture_mode": "live",
                            "catchup_fallback_reason": "auth_expired",
                            "error": reason,
                            "updated_at": now,
                        },
                        "$unset": {"eligible_at": "", "claim_id": "", "claimed_by": "", "heartbeat_at": ""},
                    },
                )
                return
        database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            {
                "$set": {
                    "status": "failed",
                    "skip_reason": "catchup_auth_expired",
                    "error": reason,
                    "updated_at": now,
                }
            },
        )
        return

    retry_count = int(recording.get("retry_count", 0))
    max_retries = max(0, int(load_catchup(database).get("max_retries", 3)))
    if retry_count < max_retries:
        delay_sec = 30 * (2**retry_count)
        database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            {
                "$set": {
                    "status": "queued",
                    "retry_count": retry_count + 1,
                    "next_attempt_at": now + timedelta(seconds=delay_sec),
                    "error": reason,
                    "updated_at": now,
                },
                "$unset": {"claim_id": "", "claimed_by": "", "heartbeat_at": ""},
            },
        )
        logger.warning(
            "catchup_download_retry recording_id=%s channel=%s attempt=%s/%s delay=%ss err=%s",
            recording["_id"],
            channel_id,
            retry_count + 1,
            max_retries,
            delay_sec,
            reason,
        )
    else:
        database.recordings.update_one(
            {"_id": recording["_id"], "claim_id": claim_id},
            {
                "$set": {
                    "status": "failed",
                    "skip_reason": "catchup_failed",
                    "error": reason,
                    "updated_at": now,
                }
            },
        )
        logger.error(
            "catchup_download_failed recording_id=%s channel=%s err=%s",
            recording["_id"],
            channel_id,
            reason,
        )


def run_catchup_recording(
    database,
    recording: dict[str, Any],
    *,
    recording_root: Path | None = None,
    retry_base_delay: float = 1.0,
) -> None:
    try:
        process_catchup_recording(
            database,
            recording,
            recording_root=recording_root,
            retry_base_delay=retry_base_delay,
        )
    except Exception as exc:
        handle_catchup_failure(database, recording, exc)


def run_catchup_once(
    database,
    *,
    worker_id: str = "catchup-worker",
    recording_root: Path | None = None,
    retry_base_delay: float = 1.0,
) -> bool:
    """Claim and run one catchup recording synchronously; returns True if work was claimed."""
    recording = claim_catchup_recording(database, worker_id)
    if not recording:
        return False
    run_catchup_recording(
        database,
        recording,
        recording_root=recording_root,
        retry_base_delay=retry_base_delay,
    )
    return True
