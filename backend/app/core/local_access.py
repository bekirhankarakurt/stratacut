from __future__ import annotations

from collections.abc import Collection

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send


class LocalOriginMiddleware:
    """Reject API requests that a page outside this app made the browser send.

    CORS only hides responses. Simple requests (form posts, images) still reach the
    route, so they have to be refused here. Must run behind TrustedHostMiddleware,
    because the Host header is used to recognise same-origin requests.
    """

    def __init__(self, app: ASGIApp, allowed_origins: Collection[str]) -> None:
        self.app = app
        self.allowed_origins = frozenset(allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["path"].startswith("/api/")
            and not self._is_local(Headers(scope=scope))
        ):
            response = JSONResponse({"detail": "Bu kaynaktan gelen istek reddedildi."}, 403)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def _is_local(self, headers: Headers) -> bool:
        origin = headers.get("origin")
        if origin is not None:
            return origin in self.allowed_origins or origin == f"http://{headers.get('host')}"
        # Browsers omit Origin on plain GETs. Non-browser clients send neither header.
        return headers.get("sec-fetch-site", "none") in ("same-origin", "none")
