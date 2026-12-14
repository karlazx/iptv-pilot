"""Tests for v0.1.0-rc.35: long-lived VOD/catchup HLS proxy tokens and Master->Media propagation."""

from __future__ import annotations

import asyncio
import time

import httpx

from iptv_pilot.web import main as web_main
from iptv_pilot.web.live import (
    CATCHUP_TOKEN_MIN_LIFETIME_SECONDS,
    LiveTokenSigner,
    is_vod_playlist,
    rewrite_hls_manifest,
)


def test_is_vod_playlist_distinguishes_static_vod_from_live_rolling():
    vod_endlist = "#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\n0.ts\n#EXT-X-ENDLIST\n"
    vod_type = "#EXTM3U\n#EXT-X-PLAYLIST-TYPE:VOD\n#EXTINF:10,\n0.ts\n"
    live_rolling = "#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:100\n#EXTINF:4,\n100.ts\n"
    assert is_vod_playlist(vod_endlist) is True
    assert is_vod_playlist(vod_type) is True
    assert is_vod_playlist(live_rolling) is False


def test_signer_supports_per_call_lifetime_override_without_mutating_default():
    signer = LiveTokenSigner(secret=b"unit-test-secret", lifetime_seconds=900)
    now = int(time.time())
    live_token = signer.sign("http://example.invalid/live/1.ts")
    vod_token = signer.sign(
        "http://example.invalid/vod/1.ts",
        lifetime_seconds=CATCHUP_TOKEN_MIN_LIFETIME_SECONDS,
    )
    live_url, live_exp = signer.verify_with_expiry(live_token)
    vod_url, vod_exp = signer.verify_with_expiry(vod_token)

    assert live_url == "http://example.invalid/live/1.ts"
    assert vod_url == "http://example.invalid/vod/1.ts"
    assert 900 <= (live_exp - now) <= 1800
    assert (vod_exp - now) >= CATCHUP_TOKEN_MIN_LIFETIME_SECONDS
    assert signer.lifetime_seconds == 900


def test_rewrite_hls_manifest_propagates_vod_lifetime_to_segments():
    signer = LiveTokenSigner(secret=b"unit-test-secret", lifetime_seconds=900)
    manifest = "#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\n147.ts\n#EXT-X-ENDLIST\n"
    rewritten = rewrite_hls_manifest(
        manifest,
        "http://example.invalid/tvod/index.m3u8",
        signer,
        lifetime_seconds=CATCHUP_TOKEN_MIN_LIFETIME_SECONDS,
    )
    seg_line = [line for line in rewritten.splitlines() if line.startswith("/api/live/proxy/")][0]
    token = seg_line.rsplit("/", 1)[-1]
    url, exp = signer.verify_with_expiry(token)
    assert url == "http://example.invalid/tvod/147.ts"
    assert (exp - int(time.time())) >= CATCHUP_TOKEN_MIN_LIFETIME_SECONDS


def test_build_live_response_auto_extends_vod_playlist_and_propagates_master_ttl(monkeypatch):
    signer = LiveTokenSigner(secret=b"unit-test-secret", lifetime_seconds=900)
    monkeypatch.setattr(web_main, "refresh_live_signer", lambda: signer)

    # 1) Static VOD playlist automatically signs segments for >= 6h even without caller override.
    vod_body = b"#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:10,\n147.ts\n#EXT-X-ENDLIST\n"
    vod_resp = httpx.Response(
        200,
        headers={"content-type": "application/vnd.apple.mpegurl"},
        content=vod_body,
        request=httpx.Request("GET", "http://example.invalid/tvod/media.m3u8"),
    )
    proxied_vod = asyncio.run(web_main.build_live_response(vod_resp))
    vod_lines = [line for line in proxied_vod.body.decode().splitlines() if line.startswith("/api/live/proxy/")]
    assert len(vod_lines) == 1
    _, vod_exp = signer.verify_with_expiry(vod_lines[0].rsplit("/", 1)[-1])
    assert (vod_exp - int(time.time())) >= CATCHUP_TOKEN_MIN_LIFETIME_SECONDS

    # 2) Master playlist without #EXT-X-ENDLIST inherits long TTL when token_lifetime_seconds is passed.
    master_body = b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=4000000\nvariant.m3u8\n"
    master_resp = httpx.Response(
        200,
        headers={"content-type": "application/vnd.apple.mpegurl"},
        content=master_body,
        request=httpx.Request("GET", "http://example.invalid/tvod/master.m3u8"),
    )
    proxied_master = asyncio.run(
        web_main.build_live_response(master_resp, token_lifetime_seconds=CATCHUP_TOKEN_MIN_LIFETIME_SECONDS)
    )
    master_lines = [line for line in proxied_master.body.decode().splitlines() if line.startswith("/api/live/proxy/")]
    _, master_exp = signer.verify_with_expiry(master_lines[0].rsplit("/", 1)[-1])
    assert (master_exp - int(time.time())) >= CATCHUP_TOKEN_MIN_LIFETIME_SECONDS

    # 3) Regular live rolling playlist keeps short 15-min TTL.
    live_body = b"#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:1\n#EXTINF:4,\nseg1.ts\n"
    live_resp = httpx.Response(
        200,
        headers={"content-type": "application/vnd.apple.mpegurl"},
        content=live_body,
        request=httpx.Request("GET", "http://example.invalid/live/index.m3u8"),
    )
    proxied_live = asyncio.run(web_main.build_live_response(live_resp))
    live_lines = [line for line in proxied_live.body.decode().splitlines() if line.startswith("/api/live/proxy/")]
    _, live_exp = signer.verify_with_expiry(live_lines[0].rsplit("/", 1)[-1])
    assert (live_exp - int(time.time())) <= 1800
