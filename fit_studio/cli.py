"""Command line: `fit-studio` (installed), `python -m fit_studio` or `python run.py`."""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fit-studio",
                                     description="FIT Studio: your training library, with plan changes you approve.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser tab")
    parser.add_argument("--data-dir", type=Path,
                        help="Folder for the library (default: $FIT_STUDIO_DATA or ~/.fit-studio)")
    parser.add_argument("--watch", type=Path, default=os.environ.get("FIT_STUDIO_WATCH") or None,
                        help="Import new workout files from this folder for this run, instead of the inbox ($FIT_STUDIO_WATCH)")
    parser.add_argument("--no-inbox", action="store_true", default=os.environ.get("FIT_STUDIO_NO_INBOX") == "1",
                        help="Do not watch the inbox folder ($FIT_STUDIO_NO_INBOX=1)")
    parser.add_argument("--mcp", action="store_true",
                        help="Run the MCP server on stdio for an AI assistant instead of the dashboard")
    parser.add_argument("--version", action="store_true", help="Print the version and exit")
    args = parser.parse_args(argv)
    if args.version:
        from . import __version__
        print(f"FIT Studio {__version__}")
        return 0
    if args.mcp:
        # stdout belongs to the MCP protocol: print nothing else.
        from .mcp_server import main as mcp_main
        mcp_main(args.data_dir)
        return 0
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535.")
    try:
        import uvicorn
        from .app import create_app
    except ImportError:
        print("Missing dependencies. Run start.command or: python3 -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    try:
        app = create_app(args.data_dir, watch=args.watch, inbox=not args.no_inbox)
    except ValueError as error:
        print(f"FIT Studio: {error}", file=sys.stderr)
        return 2
    # In a container the server must listen on all of the container's interfaces; publish the
    # port on the host's loopback only (docker run -p 127.0.0.1:8765:8765).
    host = "0.0.0.0" if os.environ.get("FIT_STUDIO_CONTAINER") == "1" else "127.0.0.1"  # noqa: S104
    url = f"http://127.0.0.1:{args.port}"
    watching = f"  Watching: {app.state.watcher.folder}\n" if app.state.watcher else ""
    print(f"\n  FIT Studio → {url}\n  Library: {app.state.store.path}\n{watching}"
          "  Stored on this computer only. Press Ctrl+C to stop.\n", flush=True)
    if not args.no_browser:
        def open_browser():
            for _ in range(40):
                try:
                    with urllib.request.urlopen(url + "/api/status", timeout=.3):
                        webbrowser.open(url)
                        return
                except OSError:
                    time.sleep(.2)
        threading.Thread(target=open_browser, daemon=True).start()
    try:
        uvicorn.run(app, host=host, port=args.port, log_level="warning", proxy_headers=False)
    except KeyboardInterrupt:
        pass
    return 0
