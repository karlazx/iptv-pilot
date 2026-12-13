"""Catchup / TVOD (time-shift) URL template parsing, rendering, redaction, and auth refresh.

Supports standard M3U catchup attributes (``catchup``, ``catchup-source``, ``catchup-days``)
and common IPTV time placeholders while enforcing:
- Explicit distinction between local-timezone placeholders (``${(b)yyyyMMddHHmmss}``)
  and explicit UTC placeholders (``{utc:...}``, ``{utc}``).
- Mandatory redaction of auth/token query parameters before logging or exposing URLs.
- Host allowlist checks for same-origin catchup playback proxying.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

from iptv_pilot.sources.m3u import M3UEntry

CATCHUP_MODES = {"default", "append", "shift", "flussonic"}

# Query parameter names (lowercased) whose values must always be redacted in
# API responses, UI fields, logs, and error strings.
SENSITIVE_QUERY_KEYS = frozenset(
    {
        "accountinfo",
        "token",
        "access_token",
        "auth",
        "authinfo",
        "auth_info",
        "sign",
        "signature",
        "sig",
        "key",
        "apikey",
        "api_key",
        "password",
        "passwd",
        "pwd",
        "secret",
        "session",
        "sessionid",
        "sid",
        "ticket",
        "userid",
        "user_id",
        "stbid",
        "guardenc",
    }
)

_URL_IN_TEXT = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)
_BRACE_LOCAL_TOKEN = re.compile(r"\$\{\((b|e)\)([^}]+)\}")
_CURLY_FMT_TOKEN = re.compile(r"\{(utc|utcend|start|end):([^}]+)\}")

# Longer format tokens must be matched before shorter ones.
_JAVA_FMT_MAP = (
    ("yyyy", "%Y"),
    ("YYYY", "%Y"),
    ("MM", "%m"),
    ("dd", "%d"),
    ("DD", "%d"),
    ("HH", "%H"),
    ("mm", "%M"),
    ("ss", "%S"),
)


def _replace_query_raw(query: str, updater) -> str:
    """Apply ``updater(key, raw_value) -> new_raw_value`` across a raw query string.

    Preserves unescaped template placeholders such as ``${(b)yyyyMMddHHmmss}``
    and ``{utc}`` without percent-encoding them.
    """
    if not query:
        return query
    parts: list[str] = []
    for segment in query.split("&"):
        if not segment:
            parts.append(segment)
            continue
        if "=" in segment:
            key, value = segment.split("=", 1)
            new_value = updater(key, value)
            parts.append(f"{key}={new_value}")
        else:
            parts.append(segment)
    return "&".join(parts)


def redact_stream_url(url: str | None) -> str:
    """Mask sensitive authentication query parameters in a stream or template URL."""
    if not url:
        return ""
    raw = str(url).strip()
    if not raw:
        return ""
    # Support relative query fragments such as "?playseek=...&token=abc"
    if raw.startswith(("?", "&")):
        prefix = raw[0]
        redacted_query = _replace_query_raw(
            raw[1:],
            lambda k, v: "***" if k.lower() in SENSITIVE_QUERY_KEYS and v else v,
        )
        return f"{prefix}{redacted_query}"
    parsed = urlsplit(raw)
    if not parsed.query and not parsed.password:
        return raw
    netloc = parsed.netloc
    if parsed.password is not None and "@" in netloc:
        userinfo, hostpart = netloc.rsplit("@", 1)
        user = userinfo.split(":", 1)[0]
        netloc = f"{user}:***@{hostpart}"
    redacted_query = _replace_query_raw(
        parsed.query,
        lambda k, v: "***" if k.lower() in SENSITIVE_QUERY_KEYS and v else v,
    )
    return urlunsplit((parsed.scheme, netloc, parsed.path, redacted_query, parsed.fragment))


def redact_urls_in_text(text: str | None) -> str:
    """Redact sensitive query params from every HTTP(S) URL found inside free-form text."""
    if not text:
        return ""
    return _URL_IN_TEXT.sub(lambda match: redact_stream_url(match.group(0)), str(text))


def normalize_timezone(name: str | None, fallback: str = "Asia/Shanghai") -> str:
    candidate = (name or "").strip() or fallback
    try:
        ZoneInfo(candidate)
        return candidate
    except Exception:
        return fallback


def _translate_java_format(fmt: str) -> str:
    result = fmt
    for token, directive in _JAVA_FMT_MAP:
        result = result.replace(token, directive)
    return result


def _format_datetime(dt: datetime, fmt: str) -> str:
    lowered = fmt.strip().lower()
    if lowered in {"timestamp", "unix", "epoch"}:
        return str(int(dt.timestamp()))
    return dt.strftime(_translate_java_format(fmt))


def _ensure_aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


def extract_catchup_from_m3u_entry(
    entry: M3UEntry,
    *,
    default_timezone: str = "Asia/Shanghai",
) -> dict[str, Any] | None:
    """Extract normalized catchup configuration from an M3U entry, if present."""
    attrs = {key.lower(): (val or "").strip() for key, val in (entry.attributes or {}).items()}
    raw_mode = attrs.get("catchup", "").lower()
    source_template = attrs.get("catchup-source", "")
    raw_days = attrs.get("catchup-days") or attrs.get("tvg-rec") or ""

    if not source_template and raw_mode not in {"shift", "flussonic"}:
        return None

    mode = raw_mode
    if not mode:
        if source_template.startswith(("?", "&")):
            mode = "append"
        else:
            mode = "default"
    if mode not in CATCHUP_MODES:
        mode = "default"

    try:
        days = int(raw_days) if raw_days else 7
    except ValueError:
        days = 7
    days = max(1, min(30, days))

    if mode == "default":
        parsed = urlsplit(source_template)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return None

    base_url = ""
    if mode in {"append", "shift", "flussonic"}:
        entry_parsed = urlsplit(entry.url)
        if entry_parsed.scheme in {"http", "https"} and entry_parsed.netloc:
            base_url = entry.url

    if mode == "append" and not source_template:
        return None
    if mode in {"append", "shift", "flussonic"} and not base_url:
        # Full URL inside source_template is still acceptable.
        tpl_parsed = urlsplit(source_template)
        if tpl_parsed.scheme not in {"http", "https"} or not tpl_parsed.netloc:
            return None

    return {
        "enabled": True,
        "mode": mode,
        "source_template": source_template,
        "base_url": base_url,
        "days": days,
        "timezone": normalize_timezone(attrs.get("catchup-timezone"), default_timezone),
        "health": "ok",
        "last_error": None,
        "auth_alert_until": None,
    }


def _apply_placeholders(
    template: str,
    *,
    local_start: datetime,
    local_end: datetime,
    utc_start: datetime,
    utc_end: datetime,
    duration_sec: int,
) -> str:
    def _replace_brace_local(match: re.Match[str]) -> str:
        which = match.group(1)
        fmt = match.group(2)
        if fmt.lower().startswith("utc:"):
            target = utc_start if which == "b" else utc_end
            return _format_datetime(target, fmt[4:])
        target = local_start if which == "b" else local_end
        return _format_datetime(target, fmt)

    def _replace_curly_fmt(match: re.Match[str]) -> str:
        kind = match.group(1)
        fmt = match.group(2)
        if kind == "utc":
            return _format_datetime(utc_start, fmt)
        if kind == "utcend":
            return _format_datetime(utc_end, fmt)
        if kind == "start":
            return _format_datetime(local_start, fmt)
        return _format_datetime(local_end, fmt)

    rendered = _BRACE_LOCAL_TOKEN.sub(_replace_brace_local, template)
    rendered = _CURLY_FMT_TOKEN.sub(_replace_curly_fmt, rendered)

    start_ts = str(int(utc_start.timestamp()))
    end_ts = str(int(utc_end.timestamp()))
    simple = {
        "{utc}": start_ts,
        "{utcend}": end_ts,
        "{start}": start_ts,
        "{end}": end_ts,
        "{duration}": str(duration_sec),
        "{l}": str(duration_sec),
        "{Y}": local_start.strftime("%Y"),
        "{m}": local_start.strftime("%m"),
        "{d}": local_start.strftime("%d"),
        "{H}": local_start.strftime("%H"),
        "{M}": local_start.strftime("%M"),
        "{S}": local_start.strftime("%S"),
    }
    for token, value in simple.items():
        if token in rendered:
            rendered = rendered.replace(token, value)
    return rendered


def _join_append_url(base_url: str, suffix: str) -> str:
    if not suffix:
        return base_url
    cleaned = suffix.lstrip("?&")
    if not cleaned:
        return base_url
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}{cleaned}"


def render_catchup_url(
    catchup: dict[str, Any],
    start_time: datetime,
    end_time: datetime,
    *,
    live_url: str | None = None,
) -> str:
    """Render an executable HTTP(S) catchup URL for ``[start_time, end_time]``.

    Raises ``ValueError`` when the template is missing, invalid, or time range
    is inverted.
    """
    if not isinstance(catchup, dict) or not catchup.get("enabled"):
        raise ValueError("该频道未启用回放配置")
    start = _ensure_aware(start_time)
    end = _ensure_aware(end_time)
    if end <= start:
        raise ValueError("回放结束时间必须晚于开始时间")

    tz_name = normalize_timezone(catchup.get("timezone"), "Asia/Shanghai")
    local_tz = ZoneInfo(tz_name)
    local_start = start.astimezone(local_tz)
    local_end = end.astimezone(local_tz)
    utc_start = start.astimezone(UTC)
    utc_end = end.astimezone(UTC)
    duration_sec = max(1, int((utc_end - utc_start).total_seconds()))

    mode = str(catchup.get("mode") or "default").lower()
    if mode not in CATCHUP_MODES:
        raise ValueError(f"不支持的回放模式：{mode}")

    template = str(catchup.get("source_template") or "").strip()
    base = str(catchup.get("base_url") or live_url or "").strip()

    if mode == "default":
        if not template:
            raise ValueError("回放模板为空")
        rendered = _apply_placeholders(
            template,
            local_start=local_start,
            local_end=local_end,
            utc_start=utc_start,
            utc_end=utc_end,
            duration_sec=duration_sec,
        )
    elif mode == "append":
        if not template:
            raise ValueError("append 模式缺少 catchup-source 模板")
        rendered_part = _apply_placeholders(
            template,
            local_start=local_start,
            local_end=local_end,
            utc_start=utc_start,
            utc_end=utc_end,
            duration_sec=duration_sec,
        )
        if urlsplit(rendered_part).scheme in {"http", "https"}:
            rendered = rendered_part
        else:
            if not base:
                raise ValueError("append 模式缺少基础回放 URL")
            rendered = _join_append_url(base, rendered_part)
    elif mode == "shift":
        if template:
            rendered_part = _apply_placeholders(
                template,
                local_start=local_start,
                local_end=local_end,
                utc_start=utc_start,
                utc_end=utc_end,
                duration_sec=duration_sec,
            )
            rendered = rendered_part if urlsplit(rendered_part).scheme in {"http", "https"} else _join_append_url(base, rendered_part)
        else:
            if not base:
                raise ValueError("shift 模式缺少基础回放 URL")
            now_ts = int(datetime.now(UTC).timestamp())
            rendered = _join_append_url(base, f"utc={int(utc_start.timestamp())}&lutc={now_ts}")
    else:  # flussonic
        if template:
            rendered = _apply_placeholders(
                template,
                local_start=local_start,
                local_end=local_end,
                utc_start=utc_start,
                utc_end=utc_end,
                duration_sec=duration_sec,
            )
            if urlsplit(rendered).scheme not in {"http", "https"} and base:
                rendered = _join_append_url(base, rendered)
        else:
            if not base:
                raise ValueError("flussonic 模式缺少基础回放 URL")
            parsed_base = urlsplit(base)
            archive_path = re.sub(
                r"/(index|video|mono)\.m3u8$",
                f"/archive-{int(utc_start.timestamp())}-{duration_sec}.m3u8",
                parsed_base.path,
            )
            if archive_path == parsed_base.path:
                archive_path = parsed_base.path.rstrip("/") + f"/archive-{int(utc_start.timestamp())}-{duration_sec}.m3u8"
            rendered = urlunsplit((parsed_base.scheme, parsed_base.netloc, archive_path, parsed_base.query, ""))

    parsed_final = urlsplit(rendered)
    if parsed_final.scheme not in {"http", "https"} or not parsed_final.netloc:
        raise ValueError("渲染后的回放地址不是有效的 HTTP(S) URL")
    return rendered


def url_host_key(url: str | None) -> tuple[str, int] | None:
    """Return normalized ``(hostname, port)`` for HTTP(S) URLs, else ``None``."""
    if not url:
        return None
    parsed = urlsplit(str(url).strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return (parsed.hostname.lower(), port)


def channel_catchup_hosts(channel: dict[str, Any] | None) -> set[tuple[str, int]]:
    hosts: set[tuple[str, int]] = set()
    catchup = (channel or {}).get("catchup")
    if not isinstance(catchup, dict):
        return hosts
    for candidate in (catchup.get("source_template"), catchup.get("base_url")):
        key = url_host_key(candidate)
        if key:
            hosts.add(key)
    return hosts


def allowed_catchup_hosts(database) -> set[tuple[str, int]]:
    """Collect all ``(hostname, port)`` pairs from registered channel catchup templates."""
    hosts: set[tuple[str, int]] = set()
    for channel in database.channels.find({"catchup": {"$exists": True}}, {"catchup": 1}):
        hosts.update(channel_catchup_hosts(channel))
    return hosts


def is_allowed_catchup_url(url: str, allowed_hosts: set[tuple[str, int]]) -> bool:
    key = url_host_key(url)
    return bool(key and key in allowed_hosts)


def public_catchup(catchup: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return a redacted copy of a channel's catchup config safe for UI/API responses."""
    if not isinstance(catchup, dict):
        return None
    return {
        "enabled": bool(catchup.get("enabled")),
        "mode": catchup.get("mode") or "default",
        "source_template": redact_stream_url(catchup.get("source_template")),
        "base_url": redact_stream_url(catchup.get("base_url")),
        "days": int(catchup.get("days") or 7),
        "timezone": catchup.get("timezone") or "Asia/Shanghai",
        "batch_name": catchup.get("batch_name") or None,
        "health": catchup.get("health") or "ok",
        "last_error": redact_urls_in_text(catchup.get("last_error")) or None,
        "auth_updated_at": catchup.get("auth_updated_at"),
        "auth_alert_until": catchup.get("auth_alert_until"),
    }


def _update_query_params_raw(url: str, replacements: dict[str, str]) -> tuple[str, bool]:
    """Update matching query parameter keys in ``url`` without encoding placeholders."""
    if not url or not replacements:
        return url, False
    lower_map = {k.lower(): v for k, v in replacements.items()}
    changed = False

    def _updater(key: str, value: str) -> str:
        nonlocal changed
        lower = key.lower()
        if lower in lower_map and value != lower_map[lower]:
            changed = True
            return lower_map[lower]
        return value

    if url.startswith(("?", "&")):
        prefix = url[0]
        new_query = _replace_query_raw(url[1:], _updater)
        return f"{prefix}{new_query}", changed

    parsed = urlsplit(url)
    if not parsed.query:
        return url, False
    new_query = _replace_query_raw(parsed.query, _updater)
    if not changed:
        return url, False
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment)), True


def _extract_auth_params_from_sample(sample_url: str, param_name: str | None = None) -> dict[str, str]:
    raw = sample_url.strip()
    parsed = urlsplit(raw)
    query = parsed.query if parsed.scheme else raw.lstrip("?&")
    if not query:
        return {}
    found: dict[str, str] = {}
    for segment in query.split("&"):
        if "=" not in segment:
            continue
        key, value = segment.split("=", 1)
        if not key or not value:
            continue
        if param_name:
            if key.lower() == param_name.lower():
                found[key] = value
        elif key.lower() in SENSITIVE_QUERY_KEYS:
            found[key] = value
    return found


def refresh_catchup_auth(
    database,
    *,
    param_name: str | None = None,
    param_value: str | None = None,
    sample_url: str | None = None,
    channel_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Bulk-refresh auth query parameter(s) across channel catchup templates and reset auth_expired.

    Accepts either:
    - ``param_name`` + ``param_value`` (explicit key/value), or
    - ``sample_url`` (extracts sensitive auth parameters automatically, or the specific ``param_name``).
    """
    replacements: dict[str, str] = {}
    if sample_url and sample_url.strip():
        replacements = _extract_auth_params_from_sample(sample_url, param_name=(param_name or "").strip() or None)
        if not replacements:
            raise ValueError("示例 URL 中未检测到可识别的鉴权参数，请显式指定参数名和参数值")
    elif param_name and param_name.strip() and param_value is not None and str(param_value).strip():
        replacements = {param_name.strip(): str(param_value).strip()}
    else:
        raise ValueError("请提供示例回放 URL，或同时填写参数名与新参数值")

    query: dict[str, Any] = {"catchup": {"$exists": True}}
    if channel_ids:
        query["channel_id"] = {"$in": list(channel_ids)}

    now = datetime.now(UTC)
    updated_ids: list[str] = []
    skipped = 0

    for channel in database.channels.find(query, {"channel_id": 1, "catchup": 1}):
        catchup = channel.get("catchup")
        if not isinstance(catchup, dict):
            skipped += 1
            continue
        tpl = str(catchup.get("source_template") or "")
        base = str(catchup.get("base_url") or "")
        new_tpl, tpl_changed = _update_query_params_raw(tpl, replacements)
        new_base, base_changed = _update_query_params_raw(base, replacements)
        was_expired = catchup.get("health") == "auth_expired"
        if not (tpl_changed or base_changed or was_expired):
            skipped += 1
            continue
        database.channels.update_one(
            {"channel_id": channel["channel_id"]},
            {
                "$set": {
                    "catchup.source_template": new_tpl,
                    "catchup.base_url": new_base,
                    "catchup.health": "ok",
                    "catchup.last_error": None,
                    "catchup.auth_alert_until": None,
                    "catchup.auth_updated_at": now,
                    "updated_at": now,
                }
            },
        )
        updated_ids.append(channel["channel_id"])

    return {
        "updated": len(updated_ids),
        "skipped": skipped,
        "param_names": sorted(replacements.keys()),
        "channel_ids": updated_ids,
        "updated_at": now,
    }
