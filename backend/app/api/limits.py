from threading import Lock
from time import monotonic

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api import API_PREFIX


def error_response(status: int, code: str, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status, headers=headers)


class SearchLimits:
    def __init__(self, app: ASGIApp, requests_per_minute: int) -> None:
        self.app = app
        self.limit = requests_per_minute
        self.lock = Lock()
        self.window = -1
        self.counts: dict[str, int] = {}

    def allowed(self, address: str) -> bool:
        with self.lock:
            window = int(monotonic() // 60)
            if window != self.window:
                self.window = window
                self.counts.clear()
            if address not in self.counts and len(self.counts) >= 10_000:
                return False
            count = self.counts.get(address, 0)
            if count >= self.limit:
                return False
            self.counts[address] = count + 1
            return True

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST" or scope["path"].rstrip("/") != f"{API_PREFIX}/search":
            await self.app(scope, receive, send)
            return

        client = scope.get("client")
        if not self.allowed(client[0] if client else ""):
            response = error_response(429, "rate_limited", "Too many searches", {"Retry-After": "60"})
            await response(scope, receive, send)
            return

        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if len(body) + len(chunk) > 16_384:
                response = error_response(413, "request_too_large", "Search body exceeds 16 KiB")
                await response(scope, receive, send)
                return
            body.extend(chunk)
            if not message.get("more_body", False):
                break

        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if delivered:
                return await receive()
            delivered = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)
