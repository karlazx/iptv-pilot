import gzip
import logging
import os
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import MagicMock

import httpx
import pytest
from pymongo import MongoClient
from pymongo.errors import OperationFailure

from iptv_pilot.epg_engine import main as epg

URL = "https://example.invalid/guide?key=synthetic-secret"


def programme(channel, title):
    return (
        f'<programme channel="{channel}" start="20260901120000 +0000" '
        f'stop="20260901130000 +0000"><title>{title}</title></programme>'
    )


def guide(channel, title):
    return (
        f'<tv><channel id="{channel}"><display-name>Same</display-name></channel>'
        + programme(channel, title)
        + "</tv>"
    ).encode()


def sources(monkeypatch, *payloads):
    monkeypatch.setattr(
        epg, "_indexed_sources", lambda db: [(i, URL, data) for i, data in enumerate(payloads, 1)]
    )


@pytest.fixture
def database():
    uri = os.environ.get("TEST_MONGODB_URI")
    if not uri:
        pytest.skip("isolated MongoDB required")
    with MongoClient(uri, tz_aware=True) as client:
        db = client["epg_ingest_test_" + uuid.uuid4().hex]
        try:
            yield db
        finally:
            client.drop_database(db.name)


def test_invalid_tail_cannot_publish_or_claim_keys(database, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    sources(monkeypatch, guide("only", "old"), guide("full.1", "previous"))
    epg.ingest_once(database)
    prefix = "<tv>" + "".join(f'<channel id="bad{i}"/>' for i in range(501))
    prefix += programme("only", "wrong") + programme("full.1", "wrong")
    prefix += "".join(programme(f"bad{i}", "wrong") for i in range(1001))
    sources(
        monkeypatch,
        (prefix + "<channel>").encode(),
        guide("full.1", "fresh"),
        guide("full.1", "duplicate"),
        guide("full.2", "distinct"),
    )
    epg.ingest_once(database)
    assert {r["channel_id"]: r["title"] for r in database.epg_programs.find()} == {
        "only": "old",
        "full.1": "fresh",
        "full.2": "distinct",
    }
    assert database.channels.count_documents({}) == 3
    assert "synthetic-secret" not in caplog.text


@pytest.mark.parametrize(
    "bad",
    [
        b"<tv/>",
        b"<tv><channel>",
        b"<tv><channel/></tv>",
        b"<tv><channel id=' '/></tv>",
        b"<tv><programme channel='a'/></tv>",
        b"<html>raw-marker</html>",
        guide("", "missing channel"),
        guide("a", "raw-marker").replace(b"20260901", b"20261301"),
        guide("a", "raw-marker").replace(b"20260901", b"bad-date"),
    ],
)
def test_invalid_source_isolated_and_all_failed_is_safe(monkeypatch, bad, caplog):
    db = MagicMock()
    sources(monkeypatch, bad)
    with pytest.raises(RuntimeError, match="all EPG sources failed") as exc:
        epg.ingest_once(db)
    assert not db.mock_calls
    sources(monkeypatch, bad, guide("a", "good"))
    epg.ingest_once(db)
    assert db.epg_programs.bulk_write.call_count == 1
    assert db.epg_programs.bulk_write.call_args.args[0][0]._doc["$set"]["title"] == "good"
    for marker in ("synthetic-secret", "raw-marker", "example.invalid"):
        assert marker not in caplog.text + str(exc.value)


def test_database_failure_stops_import(monkeypatch, caplog):
    db = MagicMock()
    failure = OperationFailure("raw-marker")
    db.channels.bulk_write.side_effect = failure
    sources(monkeypatch, guide("a", "one"), guide("b", "two"))
    with pytest.raises(OperationFailure) as exc:
        epg.ingest_once(db)
    assert exc.value is failure
    assert "raw-marker" not in caplog.text
    db.channels.update_many.assert_not_called()


def test_download_and_parse_errors_are_safe(monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    monkeypatch.setattr("iptv_pilot.settings.catalog.apply_outbound_proxy", lambda db: None)
    config = {"urls": ",".join([URL] * 3), "request_timeout": 2}
    monkeypatch.setattr(epg, "load_epg", lambda db: config)
    responses = iter(
        [
            (503, b"raw-marker"),
            (200, b"<tv><channel>"),
            (200, gzip.compress(guide("ok", "fresh"))),
            (503, b"raw-marker"),
            (200, b"<tv><channel>"),
            (200, b"\x1f\x8bbroken"),
        ]
    )

    def respond(self, request):
        status, data = next(responses)
        return httpx.Response(status, stream=httpx.ByteStream(data))

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    db = MagicMock()
    db.epg_programs.count_documents.return_value = 0
    epg.ingest_once(db)
    db.epg_programs.bulk_write.assert_called_once()
    with pytest.raises(RuntimeError, match="all EPG sources failed") as exc:
        epg.ingest_once(db)
    db.epg_programs.bulk_write.assert_called_once()
    assert "source 1 failed category=fetch" in caplog.text
    assert "source 2 failed category=xml" in caplog.text
    assert "ingested source=3" in caplog.text
    for marker in ("synthetic-secret", "raw-marker", "example.invalid"):
        assert marker not in caplog.text + str(exc.value)


def test_publish_batches_are_bounded(monkeypatch):
    xml = (
        "<tv>"
        + "".join(f'<channel id="{i}"/>' + programme(str(i), "show") for i in range(1001))
        + "</tv>"
    )
    sources(monkeypatch, xml.encode())
    db = MagicMock()
    epg.ingest_once(db)
    assert [len(call.args[0]) for call in db.channels.bulk_write.call_args_list] == [500, 500, 1]
    assert [len(call.args[0]) for call in db.epg_programs.bulk_write.call_args_list] == [1000, 1]


def test_download_exception_hides_request(monkeypatch, caplog):
    def fail(self, request):
        raise httpx.ConnectError(str(request.url), request=request)

    http_logger = logging.getLogger("httpx")
    before = list(http_logger.filters)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", fail)
    with pytest.raises(epg.InvalidGuide, match="^fetch$") as exc:
        epg.fetch_source(URL, 2)
    assert exc.value.__suppress_context__ is True
    assert http_logger.filters == before
    monkeypatch.setattr("iptv_pilot.settings.catalog.apply_outbound_proxy", lambda db: None)
    monkeypatch.setattr(epg, "load_epg", lambda db: {"urls": URL, "request_timeout": 2})
    with pytest.raises(RuntimeError, match="all EPG sources failed"):
        epg.ingest_once(MagicMock())
    assert "example.invalid" not in caplog.text and "synthetic-secret" not in caplog.text


def test_download_contract(monkeypatch, tmp_path):
    payload = guide("a", "show")
    path = tmp_path / "guide.gz"
    path.write_bytes(gzip.compress(payload))
    url = "file://" + str(path)
    monkeypatch.setattr("iptv_pilot.settings.catalog.apply_outbound_proxy", lambda db: None)
    monkeypatch.setattr(epg, "load_epg", lambda db: {"urls": url, "request_timeout": 2})
    assert epg.fetch_source(url, 2) == payload
    assert epg.fetch_epg_sources() == [(url, payload)]
    assert epg.fetch_epg() == (url, payload)


@pytest.mark.parametrize("title", [b"", b"<title/>"])
def test_untitled_programme_preserves_source_and_priority(monkeypatch, title):
    first = guide("a", "show").replace(b"<title>show</title>", title)
    first = first.replace(b" +0000", b" UTC")
    sources(monkeypatch, first, guide("a", "later"))
    db = MagicMock()
    epg.ingest_once(db)
    operations = db.epg_programs.bulk_write.call_args.args[0]
    assert len(operations) == 1
    assert operations[0]._doc["$set"]["title"] == "未命名节目"


def test_http_gzip_redirect_and_proxy(monkeypatch, caplog):
    payload = guide("a", "show")
    requests = []
    http_logger = logging.getLogger("httpx")
    before = list(http_logger.filters)
    caplog.set_level(logging.INFO, logger="httpx")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requests.append(self.path)
            if self.path.startswith("/redirect"):
                self.send_response(302)
                self.send_header("Location", "/guide.xml")
                self.end_headers()
                return
            # A log from the server thread must remain visible during the download.
            http_logger.info("synthetic server request")
            body = gzip.compress(payload) if self.path.endswith(".gz") else payload
            self.send_response(200)
            self.send_header("Content-Encoding", "gzip")
            self.end_headers()
            self.wfile.write(gzip.compress(body))

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        base = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setenv("HTTP_PROXY", base)
        monkeypatch.setenv("NO_PROXY", "127.0.0.1")
        monkeypatch.setenv("http_proxy", base)
        monkeypatch.setenv("no_proxy", "127.0.0.1")
        worker = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        worker.start()
        try:
            assert epg.fetch_source(base + "/redirect?key=synthetic-secret", 3) == payload
            assert epg.fetch_source("http://guide.invalid/feed.xml.gz", 3) == payload
        finally:
            server.shutdown()
            worker.join()
    assert requests == [
        "/redirect?key=synthetic-secret",
        "/guide.xml",
        "http://guide.invalid/feed.xml.gz",
    ]
    assert http_logger.filters == before
    assert "synthetic server request" in caplog.text
    assert "synthetic-secret" not in caplog.text and "guide.invalid" not in caplog.text
