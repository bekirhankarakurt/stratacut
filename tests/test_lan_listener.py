from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from http.server import ThreadingHTTPServer
from typing import Any

import pytest

from backend.app.services import lan_rank_service as lan

PEER = {
    "id": "0123456789abcdef",
    "name": "Ayşe",
    "host": "PC-2",
    "level": 7,
    "xp": 1200,
    "achievements": 2,
    "coins": 30,
    "aliveDays": 3,
    "splits": 12,
    "deaths": 1,
    "rank": "Usta",
    "theme": "classic",
    "activity": "pdf",
    "deadly": False,
    "minecraftMs": 0,
    "classicMs": 60_000,
    "mobKills": 0,
    "bossKills": 0,
    "pdfsOpened": 4,
    "pagesSaved": 90,
    "bio": "Merhaba\nikinci satır",
    "unlocked": ["first_split", "bio"],
    "hasAvatar": False,
    "avatarAt": 0,
}


@pytest.fixture
def players(monkeypatch: pytest.MonkeyPatch) -> dict[str, dict[str, Any]]:
    board: dict[str, dict[str, Any]] = {}
    monkeypatch.setattr(lan, "_players", board)
    monkeypatch.setattr(lan, "_self", {})
    monkeypatch.setattr(lan, "_published", False)
    monkeypatch.setattr(lan, "_avatar_bytes", b"jpeg")
    return board


@pytest.fixture
def port(players: dict[str, dict[str, Any]]) -> Iterator[int]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), lan._LanHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _request(
    port: int,
    method: str,
    path: str = "/lan",
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, http.client.HTTPMessage]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        res = conn.getresponse()
        res.read()
        return res.status, res.headers
    finally:
        conn.close()


def _post(port: int, payload: object, headers: dict[str, str] | None = None) -> int:
    return _request(port, "POST", body=json.dumps(payload).encode(), headers=headers)[0]


BROWSER_HEADERS = [
    {"Origin": "https://evil.example"},
    {"Origin": "null"},
    {"Origin": ""},
    {"Origin": "http://127.0.0.1:8001"},
    {"Sec-Fetch-Site": "cross-site"},
    {"Sec-Fetch-Site": "same-site"},
    {"Sec-Fetch-Site": "Cross-Site"},
]


@pytest.mark.parametrize("headers", BROWSER_HEADERS)
def test_browser_requests_are_rejected(
    port: int, players: dict[str, dict[str, Any]], headers: dict[str, str]
) -> None:
    assert _post(port, PEER, headers) == 403
    assert players == {}
    assert _request(port, "GET", "/lan", headers=headers)[0] == 403
    assert _request(port, "GET", "/lan/avatar", headers=headers)[0] == 403


@pytest.mark.parametrize("path", ["/lan", "/lan/avatar"])
def test_responses_carry_no_cors_header(port: int, path: str) -> None:
    status, headers = _request(port, "GET", path)
    assert status == 200
    assert "Access-Control-Allow-Origin" not in headers


def test_preflight_is_not_granted(port: int) -> None:
    status, headers = _request(
        port,
        "OPTIONS",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert status >= 400
    assert "Access-Control-Allow-Origin" not in headers


def test_peer_scan_still_reads_the_profile(
    port: int, players: dict[str, dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(lan, "PORT", port)
    monkeypatch.setattr(lan, "_self", dict(PEER))
    monkeypatch.setattr(lan, "_published", True)
    lan._pull_host("127.0.0.1")
    assert players[PEER["id"]]["name"] == "Ayşe"
    assert players[PEER["id"]]["unlocked"] == PEER["unlocked"]


def test_valid_post_is_stored_without_unknown_fields(
    port: int, players: dict[str, dict[str, Any]]
) -> None:
    assert _post(port, {**PEER, "futureField": {"a": 1}, "ip": "10.0.0.9"}) == 200
    row = players[PEER["id"]]
    assert {k: row[k] for k in PEER} == PEER
    assert row["ip"] == "127.0.0.1"
    assert "futureField" not in row


def test_unready_post_only_refreshes_a_known_player(
    port: int, players: dict[str, dict[str, Any]]
) -> None:
    assert _post(port, {"id": PEER["id"], "ready": False}) == 200
    assert players == {}
    assert _post(port, PEER) == 200
    assert _post(port, {"id": PEER["id"], "ready": False}) == 200
    assert players[PEER["id"]]["xp"] == PEER["xp"]


@pytest.mark.parametrize(
    "change",
    [
        {"id": ""},
        {"id": 5},
        {"id": "x" * 33},
        {"id": "\ud800"},
        {"name": "   "},
        {"name": ["a"]},
        {"name": None},
        {"bio": {"a": 1}},
        {"xp": "100"},
        {"xp": 1.5},
        {"xp": True},
        {"xp": float("inf")},
        {"deadly": 1},
        {"unlocked": "a,b"},
        {"unlocked": ["a", 1]},
        {"unlocked": ["a"] * (lan.MAX_UNLOCKED + 1)},
        {"ready": "no"},
    ],
)
def test_malformed_fields_are_rejected(
    port: int, players: dict[str, dict[str, Any]], change: dict[str, Any]
) -> None:
    assert _post(port, {**PEER, **change}) == 400
    assert players == {}


@pytest.mark.parametrize(
    "body", [b"", b"{", b"[]", b"null", b'"text"', b"\xff\xfe", b"[" * 60_000]
)
def test_malformed_bodies_are_rejected(
    port: int, players: dict[str, dict[str, Any]], body: bytes
) -> None:
    assert _request(port, "POST", body=body)[0] == 400
    assert players == {}


@pytest.mark.parametrize("length", [str(lan.MAX_BODY + 1), "-1", "abc", "9" * 5000])
def test_bad_content_length_is_rejected_without_reading(port: int, length: str) -> None:
    assert _request(port, "POST", headers={"Content-Length": length})[0] == 400


def test_out_of_range_values_are_clamped(port: int, players: dict[str, dict[str, Any]]) -> None:
    change = {"name": "n" * 100, "bio": "b" * 1000, "xp": 10**30, "coins": -5}
    assert _post(port, {**PEER, **change}) == 200
    row = players[PEER["id"]]
    assert (len(row["name"]), len(row["bio"])) == (24, 140)
    assert (row["xp"], row["coins"]) == (100_000_000, 0)


def test_peer_cannot_post_this_pcs_own_row(port: int, players: dict[str, dict[str, Any]]) -> None:
    assert _post(port, {**PEER, "id": lan.local_identity()["id"]}) == 400
    assert players == {}


def test_one_address_cannot_flood_the_board(
    port: int, players: dict[str, dict[str, Any]]
) -> None:
    codes = [
        _post(port, {**PEER, "id": f"peer{i}"}) for i in range(lan.MAX_POSTED_PER_ADDRESS + 2)
    ]
    assert codes == [200] * lan.MAX_POSTED_PER_ADDRESS + [429, 429]
    assert len(players) == lan.MAX_POSTED_PER_ADDRESS
    assert _post(port, {**PEER, "id": "peer0", "xp": 5000}) == 200
    assert players["peer0"]["xp"] == 5000


def test_post_does_not_evict_players_from_a_full_board(
    port: int, players: dict[str, dict[str, Any]]
) -> None:
    for i in range(lan.MAX_PLAYERS):
        lan.ingest({**PEER, "id": f"udp{i}"}, "udp:192.168.1.9")
    before = set(players)
    assert _post(port, PEER) == 429
    assert set(players) == before


def test_beacon_with_unencodable_or_infinite_values_keeps_the_board_usable(
    players: dict[str, dict[str, Any]],
) -> None:
    beacon = {**PEER, "name": "A\ud800", "bio": "\udfff", "unlocked": ["x\ud800"]}
    lan.ingest({**beacon, "xp": float("inf")}, "udp:192.168.1.9")
    row = players[PEER["id"]]
    assert (row["name"], row["bio"], row["unlocked"], row["xp"]) == ("A", "", ["x"], 0)
    json.dumps(lan.snapshot(), ensure_ascii=False).encode("utf-8")
