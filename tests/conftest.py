from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn

from backend.app.core.config import settings
from backend.app.main import app
from backend.app.services.pdf_service import close_other_sessions


@pytest.fixture(scope="module")
def base_url() -> Iterator[str]:
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "test server never came up"
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture(autouse=True)
def workdir(tmp_path: Path) -> Iterator[Path]:
    previous = settings.workdir
    path = tmp_path / "wd"
    object.__setattr__(settings, "workdir", path)
    yield path
    close_other_sessions()
    object.__setattr__(settings, "workdir", previous)
