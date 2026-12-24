from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from backend.app.core import config
from backend.app.services.lan_rank_service import _LanHandler

OUTPUT_NAME = "bolum_001_sayfa_1-2.pdf"
FOREIGN_ORIGINS = [
    "https://evil.example",
    "null",
    "",
    "http://127.0.0.1.evil.example:8001",
    "http://localhost:3000",
    "https://127.0.0.1:8001",
    "http://127.0.0.1:5173.evil.example",
]


def _request(
    base_url: str,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
) -> tuple[int, http.client.HTTPMessage, bytes]:
    conn = http.client.HTTPConnection(urlsplit(base_url).netloc, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        res = conn.getresponse()
        return res.status, res.headers, res.read()
    finally:
        conn.close()


def _delete_output(base_url: str, out_dir: Path, headers: dict[str, str]) -> int:
    body = json.dumps({"outputDir": str(out_dir), "filename": OUTPUT_NAME}).encode()
    status, _, _ = _request(
        base_url,
        "POST",
        "/api/system/delete-output",
        {"Content-Type": "application/json", **headers},
        body,
    )
    return status


@pytest.fixture
def output_file(tmp_path: Path) -> Path:
    path = tmp_path / OUTPUT_NAME
    path.write_bytes(b"split output")
    return path


@pytest.mark.parametrize("origin", FOREIGN_ORIGINS)
def test_foreign_origin_cannot_delete_output(
    base_url: str, output_file: Path, origin: str
) -> None:
    assert _delete_output(base_url, output_file.parent, {"Origin": origin}) == 403
    assert output_file.exists()


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/system/scan-output"),
        ("POST", "/api/pdf/open"),
        ("POST", "/api/pdf/open-path"),
        ("PUT", "/api/system/save"),
        ("DELETE", "/api/system/save"),
        ("GET", "/api/system/lan-board"),
    ],
)
def test_foreign_origin_is_rejected_before_the_route(
    base_url: str, method: str, path: str
) -> None:
    status, headers, body = _request(base_url, method, path, {"Origin": "https://evil.example"})
    assert status == 403
    assert json.loads(body)["detail"]
    assert "access-control-allow-origin" not in headers


@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_cross_site_request_without_origin_is_rejected(base_url: str, site: str) -> None:
    # An <img> on another page sends no Origin header.
    status, _, _ = _request(base_url, "GET", "/api/health", {"Sec-Fetch-Site": site})
    assert status == 403


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_packaged_app_origin_is_allowed(base_url: str, output_file: Path, host: str) -> None:
    netloc = f"{host}:{urlsplit(base_url).port}"
    headers = {"Host": netloc, "Origin": f"http://{netloc}", "Sec-Fetch-Site": "same-origin"}
    assert _delete_output(base_url, output_file.parent, headers) == 200
    assert not output_file.exists()


@pytest.mark.parametrize("origin", ["http://127.0.0.1:5173", "http://localhost:5173"])
def test_vite_dev_origin_is_allowed(base_url: str, output_file: Path, origin: str) -> None:
    # The Vite proxy rewrites Host to the backend address and keeps Origin.
    headers = {"Origin": origin, "Sec-Fetch-Site": "same-origin"}
    assert _delete_output(base_url, output_file.parent, headers) == 200
    assert not output_file.exists()


def test_request_without_browser_headers_is_allowed(base_url: str, output_file: Path) -> None:
    assert _delete_output(base_url, output_file.parent, {}) == 200


def test_preflight_only_accepts_own_origins(base_url: str) -> None:
    def preflight(origin: str) -> tuple[int, str | None]:
        status, headers, _ = _request(
            base_url,
            "OPTIONS",
            "/api/system/delete-output",
            {
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )
        return status, headers.get("access-control-allow-origin")

    assert preflight("https://evil.example") == (400, None)
    assert preflight("http://127.0.0.1:5173") == (200, "http://127.0.0.1:5173")


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8001", "127.0.0.1.evil.example", "192.168.1.5:8001", ""],
)
def test_unexpected_host_is_rejected(base_url: str, output_file: Path, host: str) -> None:
    # DNS rebinding: Origin and Host agree, but neither is a loopback name.
    headers = {"Host": host, "Origin": f"http://{host}", "Sec-Fetch-Site": "same-origin"}
    assert _delete_output(base_url, output_file.parent, headers) == 400
    assert output_file.exists()
    assert _request(base_url, "GET", "/api/health", {"Host": host})[0] == 400


def test_allowed_origins_follow_port_and_packaging(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PDFSPLITTER_PORT", "9100")
    assert "http://127.0.0.1:9100" in config.allowed_origins()
    assert "http://localhost:5173" in config.allowed_origins()

    monkeypatch.setattr(config.sys, "frozen", True, raising=False)
    assert config.allowed_origins() == ["http://127.0.0.1:9100", "http://localhost:9100"]


@pytest.fixture
def lan_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _LanHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


@pytest.mark.parametrize("host", ["lan", "192.168.1.5:18181"])
def test_lan_listener_still_answers_peers(lan_url: str, host: str) -> None:
    status, _, body = _request(lan_url, "GET", "/lan", {"Host": host})
    assert status == 200
    assert "ready" in json.loads(body)
