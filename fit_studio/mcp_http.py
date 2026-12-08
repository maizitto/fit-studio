"""The same MCP server over HTTP (streamable HTTP), for clients that take a URL instead of a command.

* Listens on 127.0.0.1 only. Every request needs the library's access token, either as
  `Authorization: Bearer <token>` or inside the URL path: http://127.0.0.1:8767/<token>/mcp
  (for clients that accept only a URL). A wrong or missing token gets 401 and nothing else.
* Because of the token, the Host header is not checked: the URL can be reached through a tunnel
  (for ChatGPT, which needs a public HTTPS address) or from a container (host.docker.internal).
  Anyone holding the URL with the token can read the training data the tools expose.
* The token lives in the library settings; rotating it locks out every client at once.
"""
from __future__ import annotations

import hmac
import logging
import secrets
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

DEFAULT_PORT = 8767
TOKEN_KEY = "mcp_token"


class _QuietDisconnects(logging.Filter):
    """The MCP SDK logs an error when a client closes its event stream; that is normal, not a failure."""

    def filter(self, record: logging.LogRecord) -> bool:
        error = record.exc_info[1] if record.exc_info else None
        return type(error).__name__ != "ClosedResourceError"


logging.getLogger("mcp.server.streamable_http").addFilter(_QuietDisconnects())


def ensure_token(store) -> str:
    token = store.setting(TOKEN_KEY)
    if not isinstance(token, str) or len(token) < 24:
        token = secrets.token_urlsafe(24)
        store.set_setting(TOKEN_KEY, token)
    return token


def rotate_token(store) -> str:
    token = secrets.token_urlsafe(24)
    store.set_setting(TOKEN_KEY, token)
    return token


class TokenGate:
    """ASGI middleware: lets a request through only with the current token, then strips it from the path."""

    def __init__(self, app, token: Callable[[], str]):
        self.app, self.token = app, token

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        expected = self.token().encode()
        path: str = scope.get("path", "")
        header = dict(scope.get("headers") or []).get(b"authorization", b"")
        allowed = False
        if header.lower().startswith(b"bearer ") and hmac.compare_digest(header[7:].strip(), expected):
            allowed = True
        else:
            first, _, rest = path.lstrip("/").partition("/")
            if hmac.compare_digest(first.encode(), expected):
                allowed, path = True, "/" + rest
                scope = {**scope, "path": path, "raw_path": path.encode()}
        if not allowed:
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]})
            await send({"type": "http.response.body", "body": b'{"error":"FIT Studio: missing or wrong access token."}'})
            return
        return await self.app(scope, receive, send)


def build_http_app(data_dir: Path | str | None, read_only: bool | None = None):
    """(ASGI app, server store). The app serves MCP at /mcp behind the token gate."""
    from mcp.server.transport_security import TransportSecuritySettings

    from .mcp_server import build_server

    server = build_server(data_dir, read_only=read_only)
    server.settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    store = server._fit_store  # type: ignore[attr-defined]
    ensure_token(store)
    return TokenGate(server.streamable_http_app(), lambda: store.setting(TOKEN_KEY) or secrets.token_hex(32)), store


class HttpMcp:
    """Runs the HTTP MCP server in a background thread of the dashboard process."""

    def __init__(self, data_dir: Path | str | None, host: str = "127.0.0.1"):
        self.data_dir, self.host = data_dir, host
        self.server: Any = None
        self.thread: threading.Thread | None = None
        self.port = DEFAULT_PORT
        self.read_only = False
        self.error: str | None = None

    @property
    def running(self) -> bool:
        return bool(self.thread and self.thread.is_alive() and self.server and self.server.started)

    def start(self, port: int = DEFAULT_PORT, read_only: bool = False) -> None:
        import socket

        import uvicorn

        self.stop()
        self.error = None
        with socket.socket() as probe:
            try:
                probe.bind((self.host, port))
            except OSError:
                self.error = f"Port {port} is already in use."
                return
        app, _ = build_http_app(self.data_dir, read_only=read_only)
        config = uvicorn.Config(app, host=self.host, port=port, log_level="warning", proxy_headers=False, lifespan="on")
        server = self.server = uvicorn.Server(config)
        self.port, self.read_only = port, read_only
        self.thread = threading.Thread(target=server.run, name="fit-studio-mcp-http", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
        if self.thread is not None:
            self.thread.join(5)
        self.server = self.thread = None


def main(data_dir: Path | str | None, port: int = DEFAULT_PORT, read_only: bool | None = None) -> int:
    import sys

    import uvicorn

    app, store = build_http_app(data_dir, read_only=read_only)
    token = ensure_token(store)
    print(f"\n  FIT Studio MCP over HTTP → http://127.0.0.1:{port}/mcp\n"
          f"  Header: Authorization: Bearer {token}\n"
          f"  Or a URL with the token inside: http://127.0.0.1:{port}/{token}/mcp\n"
          "  Keep the token private: it gives read access to your training data. Ctrl+C to stop.\n",
          file=sys.stderr, flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", proxy_headers=False)
    except KeyboardInterrupt:
        pass
    return 0
