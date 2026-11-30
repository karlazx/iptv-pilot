from __future__ import annotations

import os
import smtplib
from abc import ABC, abstractmethod
from datetime import datetime
from email.message import EmailMessage

import httpx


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

    def __init__(self, config: dict | None = None) -> None:
        self.config = config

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

    def _send(self, subject: str, body: str) -> bool:
        config = self._settings()
        host = config.get("host", "")
        username = config.get("username", "")
        password = config.get("password", "")
        sender = config.get("sender") or username
        recipient = config.get("recipient", "")
        if not all([host, sender, recipient]):
            raise RuntimeError("SMTP_HOST, SMTP_FROM/SMTP_USERNAME and SMTP_TO are required")
        message = EmailMessage()
        message["Subject"] = subject
        message["From"] = sender
        message["To"] = recipient
        message.set_content(body)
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

    def push_summary(self, summary: dict) -> bool:
        title = summary.get("program_title") or "新节目摘要"
        return self._send(f"IPTVPilot：{title}", format_summary(summary))

    def push_text(self, text: str) -> bool:
        return self._send("IPTVPilot通知", text)


def format_summary(summary: dict) -> str:
    points = "\n".join(f"- {item}" for item in summary.get("key_points", [])) or "- 暂无"
    started = summary.get("start_time")
    if isinstance(started, datetime):
        started = started.astimezone().strftime("%Y-%m-%d %H:%M")
    return (
        f"📺 IPTVPilot\n"
        f"节目：{summary.get('program_title') or '未知节目'}\n"
        f"频道：{summary.get('channel_id') or '未知频道'}\n"
        f"时间：{started or '未知'}\n\n"
        f"摘要：\n{summary.get('summary_text', '')}\n\n"
        f"要点：\n{points}\n\n"
        f"跟进：{summary.get('follow_up') or '无'}"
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
    for channel in channels if channels is not None else configured_channels():
        if channel in {"none", "coze", "coze_query"}:
            continue
        if channel == "email":
            providers.append(EmailProvider(email_config))
            continue
        raise RuntimeError(f"unsupported PUSH_PROVIDER channel={channel}")
    return providers
