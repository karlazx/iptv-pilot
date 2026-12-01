"""Synthetic extension used only by tests. It has no product behaviour."""

from pathlib import Path

from fastapi import APIRouter

router = APIRouter()


@router.get("/api/extension-sample")
def sample_status() -> dict:
    return {"ok": True}


def _load(database):
    return {"enabled": True}


def _save(database, payload):
    return {"enabled": bool(payload.get("enabled", True))}


def _public(database):
    return {"enabled": True}


def _run(database) -> None:
    return None


def register(host) -> None:
    host.add_router(router)
    host.add_worker("sample-tick", _run, 30)
    host.add_settings_section("sample_extension", _load, _save, _public)
    host.add_page(
        __import__(__name__),
        page_id="sample",
        title="Sample",
        route="sample",
        static_dir=Path(__file__).with_name("static"),
        render="renderSample",
    )
