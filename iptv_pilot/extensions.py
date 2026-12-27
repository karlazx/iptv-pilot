"""Optional process extensions. Empty IPTV_PILOT_EXTENSIONS keeps the core unchanged."""

from __future__ import annotations

import importlib
import os
import re
from pathlib import Path
from typing import Any, Callable

_NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_HOST: ExtensionHost | None = None


class ExtensionHost:
    def __init__(self) -> None:
        self.routers: list[Any] = []
        self.workers: list[tuple[str, Callable, Any]] = []
        self.settings: list[tuple[str, Callable, Callable, Callable]] = []
        self.pages: list[dict[str, Any]] = []

    def add_router(self, router: Any) -> None:
        self.routers.append(router)

    def add_worker(self, name: str, run: Callable, interval: Any) -> None:
        if not _NAME.match(name):
            raise ValueError(f"invalid extension worker name: {name}")
        self.workers.append((name, run, interval))

    def add_settings_section(self, name: str, load: Callable, save: Callable, public: Callable) -> None:
        if not name.isidentifier():
            raise ValueError(f"invalid settings section: {name}")
        self.settings.append((name, load, save, public))

    def add_page(self, module: Any, *, page_id: str, title: str, route: str, static_dir: str | Path,
                 eyebrow: str = "扩展", icon: str = "✦", html: str = "page.html",
                 script: str = "page.js", render: str = "", version: int = 1,
                 title_key: str = "", eyebrow_key: str = "",
                 titles: dict[str, str] | None = None,
                 eyebrows: dict[str, str] | None = None) -> None:
        if not _NAME.match(page_id) or not _NAME.match(route):
            raise ValueError("extension page id and route must be short lowercase names")
        root = Path(module.__file__).resolve().parent
        directory = Path(static_dir).resolve()
        directory.relative_to(root)
        if not directory.is_dir():
            raise ValueError(f"extension static directory does not exist: {directory}")
        page_entry: dict[str, Any] = {
            "id": page_id,
            "title": title,
            "route": route,
            "eyebrow": eyebrow,
            "icon": icon,
            "html": html,
            "script": script,
            "render": render,
            "version": version,
            "static_dir": str(directory),
        }
        if title_key:
            page_entry["title_key"] = title_key
        if eyebrow_key:
            page_entry["eyebrow_key"] = eyebrow_key
        if titles:
            page_entry["titles"] = dict(titles)
        if eyebrows:
            page_entry["eyebrows"] = dict(eyebrows)
        self.pages.append(page_entry)

    def public_pages(self) -> list[dict[str, Any]]:
        hidden = {"static_dir"}
        return [{key: value for key, value in page.items() if key not in hidden} for page in self.pages]


def load_host(*, force: bool = False) -> ExtensionHost:
    global _HOST
    if _HOST is not None and not force:
        return _HOST
    host = ExtensionHost()
    for name in os.getenv("IPTV_PILOT_EXTENSIONS", "").split(","):
        name = name.strip()
        if not name:
            continue
        module = importlib.import_module(name)
        register = getattr(module, "register", None)
        if not callable(register):
            raise RuntimeError(f"extension {name} does not define register(host)")
        register(host)
    _apply_settings(host)
    _HOST = host
    return host


def _apply_settings(host: ExtensionHost) -> None:
    from iptv_pilot.settings.catalog import SECTIONS

    for name, load, save, public in host.settings:
        if name in SECTIONS and SECTIONS[name] != (load, save, public):
            raise RuntimeError(f"extension settings section duplicates a built-in section: {name}")
        SECTIONS[name] = (load, save, public)
