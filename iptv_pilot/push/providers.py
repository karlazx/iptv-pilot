from __future__ import annotations

import html
import os
import smtplib
from abc import ABC, abstractmethod
from datetime import datetime
from email.message import EmailMessage


class PushProvider(ABC):
    name: str

    @abstractmethod
    def push_summary(self, summary: dict) -> bool:
        raise NotImplementedError

    @abstractmethod
    def push_text(self, text: str) -> bool:
        raise NotImplementedError


class EmailProvider(PushProvider):
    name = "email"

    def __init__(self, config: dict | None = None, web_base_url: str = "") -> None:
        self.config = config
        self.web_base_url = (web_base_url or "").rstrip("/")

    def _settings(self) -> dict:
        if self.config is not None:
            return self.config
        return {
            "host": os.getenv("SMTP_HOST", ""),
            "port": int(os.getenv("SMTP_PORT", "465")),
            "username": os.getenv("SMTP_USERNAME", ""),
            "password": os.getenv("SMTP_PASSWORD", ""),
            "sender": os.getenv("SMTP_FROM") or os.getenv("SMTP_USERNAME", ""),
            "recipient": os.getenv("SMTP_TO", ""),
            "use_ssl": os.getenv("SMTP_USE_SSL", "true").lower() in {"1", "true", "yes"},
        }

    def _smtp_send(self, message: EmailMessage) -> bool:
        config = self._settings()
        host = config.get("host", "")
        username = config.get("username", "")
        password = config.get("password", "")
        sender = config.get("sender") or username
        recipient = config.get("recipient", "")
        if not all([host, sender, recipient]):
            raise RuntimeError("SMTP_HOST, SMTP_FROM/SMTP_USERNAME and SMTP_TO are required")
        port = int(config.get("port") or 465)
        if config.get("use_ssl", True):
            with smtplib.SMTP_SSL(host, port, timeout=30) as smtp:
                if username:
                    smtp.login(username, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=30) as smtp:
                smtp.starttls()
                if username:
                    smtp.login(username, password)
                smtp.send_message(message)
        return True

    def _base_message(self, subject: str) -> EmailMessage:
        config = self._settings()
        sender = config.get("sender") or config.get("username", "")
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = sender
        message["To"] = config.get("recipient", "")
        return message

    def _send(self, subject: str, body: str) -> bool:
        message = self._base_message(subject)
        message.set_content(body)
        return self._smtp_send(message)

    def send_rich(
        self,
        subject: str,
        text_body: str,
        html_body: str | None = None,
        inline_images: list[tuple[str, bytes, str]] | None = None,
    ) -> bool:
        """Send a ``multipart/alternative`` (plain + HTML) message.

        ``inline_images`` is a list of ``(cid, bytes, subtype)``; when present the
        HTML part becomes ``multipart/related`` so screenshots can be embedded via
        ``cid:`` references.  This generic abstraction is reused by later watch
        flash briefs and daily digest mailings without reworking the push API.
        """
        message = self._base_message(subject)
        message.set_content(text_body)
        if html_body:
            message.add_alternative(html_body, subtype="html")
            if inline_images:
                html_part = message.get_body(preferencelist=("html",))
                for cid, data, subtype in inline_images:
                    clean = cid.strip("<>")
                    html_part.add_related(data, maintype="image", subtype=subtype, cid=f"<{clean}>")
        return self._smtp_send(message)

    def push_summary(self, summary: dict) -> bool:
        title = summary.get("program_title") or "新节目摘要"
        text_body = format_summary(summary, self.web_base_url)
        html_body = format_summary_html(summary, self.web_base_url)
        return self.send_rich(f"IPTVPilot：{title}", text_body, html_body)

    def push_text(self, text: str) -> bool:
        return self._send("IPTVPilot通知", text)


def _summary_links(summary: dict, web_base_url: str) -> tuple[str, str]:
    """Return (summary_detail_url, recording_play_url); empty when unconfigured."""
    if not web_base_url:
        return "", ""
    base = web_base_url.rstrip("/")
    summary_id = summary.get("_id")
    recording_id = summary.get("recording_id")
    detail = f"{base}/#/summaries?detail={summary_id}" if summary_id else ""
    play = f"{base}/#/recordings?play={recording_id}" if recording_id else ""
    return detail, play


def format_summary(summary: dict, web_base_url: str = "") -> str:
    points = "\n".join(f"- {item}" for item in summary.get("key_points", [])) or "- 暂无"
    started = summary.get("start_time")
    if isinstance(started, datetime):
        started = started.astimezone().strftime("%Y-%m-%d %H:%M")
    follow_up = str(summary.get("follow_up") or "").strip()
    lines = [
        "📺 IPTVPilot",
        f"节目：{summary.get('program_title') or '未知节目'}",
        f"频道：{summary.get('channel_id') or '未知频道'}",
        f"时间：{started or '未知'}",
        "",
        "摘要：",
        str(summary.get("summary_text", "")),
        "",
        "要点：",
        points,
    ]
    if follow_up:
        lines += ["", f"跟进：{follow_up}"]
    detail, play = _summary_links(summary, web_base_url)
    if detail or play:
        lines += ["", "直达链接："]
        if detail:
            lines.append(f"📄 查看原文依据与章节：{detail}")
        if play:
            lines.append(f"▶ 一键定位回看：{play}")
    return "\n".join(lines)


def format_summary_html(summary: dict, web_base_url: str = "") -> str:
    esc = lambda value: html.escape(str(value if value is not None else ""))  # noqa: E731
    started = summary.get("start_time")
    if isinstance(started, datetime):
        started = started.astimezone().strftime("%Y-%m-%d %H:%M")
    title = esc(summary.get("program_title") or "未知节目")
    channel = esc(summary.get("channel_id") or "未知频道")
    when = esc(started or "未知")
    overview = esc(summary.get("summary_text", ""))
    points = "".join(f"<li style='margin:0 0 8px;line-height:1.7;'>{esc(item)}</li>"
                     for item in summary.get("key_points", [])) or "<li>暂无</li>"
    entities = summary.get("entities") or []
    entity_html = ""
    if entities:
        tags = "".join(
            f"<span style='display:inline-block;margin:0 6px 6px 0;padding:4px 10px;border-radius:8px;"
            f"background:#edf0ff;color:#3449bb;font-size:12px;font-weight:700;'>{esc(e if isinstance(e, str) else str(e))}</span>"
            for e in entities
        )
        entity_html = f"<div style='margin-top:14px;'>{tags}</div>"
    follow_up = str(summary.get("follow_up") or "").strip()
    follow_html = (
        f"<div style='margin-top:14px;padding:12px 14px;border-radius:10px;background:#f2f4ff;"
        f"color:#445278;font-size:13px;line-height:1.7;'><strong>跟进：</strong>{esc(follow_up)}</div>"
        if follow_up else ""
    )
    detail, play = _summary_links(summary, web_base_url)
    buttons = ""
    if detail or play:
        primary = (
            f"<a href='{esc(detail)}' style='display:inline-block;padding:11px 18px;background:#4c63d9;"
            f"color:#ffffff;border-radius:11px;text-decoration:none;font-weight:700;font-size:13px;margin:0 8px 8px 0;'>"
            f"📄 查看原文依据与章节</a>" if detail else ""
        )
        secondary = (
            f"<a href='{esc(play)}' style='display:inline-block;padding:11px 18px;background:#ffffff;"
            f"color:#152033;border:1px solid #e4e8f0;border-radius:11px;text-decoration:none;font-weight:700;"
            f"font-size:13px;margin:0 8px 8px 0;'>▶ 一键定位回看</a>" if play else ""
        )
        buttons = f"<div style='margin-top:20px;'>{primary}{secondary}</div>"
    return (
        "<div style='margin:0;padding:20px;background:#f4f6fa;font-family:Inter,-apple-system,\"Segoe UI\",\"PingFang SC\",\"Microsoft YaHei\",sans-serif;'>"
        "<div style='max-width:640px;margin:0 auto;background:#ffffff;border:1px solid #e4e8f0;border-radius:16px;padding:26px;'>"
        "<div style='color:#4c63d9;font-weight:800;font-size:12px;letter-spacing:.12em;'>📺 IPTVPILOT</div>"
        f"<h2 style='margin:10px 0 6px;font-size:20px;color:#152033;line-height:1.4;'>{title}</h2>"
        f"<div style='color:#6c778a;font-size:13px;margin-bottom:16px;'>{channel} · {when}</div>"
        f"<p style='margin:0 0 16px;font-size:14px;line-height:1.85;color:#3d495c;'>{overview}</p>"
        "<h3 style='margin:0 0 10px;font-size:14px;color:#152033;'>核心要点</h3>"
        f"<ol style='margin:0;padding-left:20px;color:#3d495c;font-size:14px;'>{points}</ol>"
        f"{entity_html}{follow_html}{buttons}"
        "</div></div>"
    )


def configured_channels() -> list[str]:
    raw = os.getenv("PUSH_PROVIDER", "none")
    channels = [value.strip().lower() for value in raw.split(",") if value.strip()]
    return list(dict.fromkeys(channels or ["none"]))


def create_providers(
    channels: list[str] | None = None,
    config: dict | None = None,
    runtime: dict | None = None,
) -> list[PushProvider]:
    """Build providers for the configured channels.

    ``config`` carries the MongoDB-backed SMTP settings (see ``push.settings``).
    """
    providers: list[PushProvider] = []
    email_config = (config or {}).get("email")
    web_base_url = (config or {}).get("web_base_url", "")
    for channel in channels if channels is not None else configured_channels():
        if channel in {"none", "coze", "coze_query"}:
            continue
        if channel == "email":
            providers.append(EmailProvider(email_config, web_base_url))
            continue
        raise RuntimeError(f"unsupported PUSH_PROVIDER channel={channel}")
    return providers
