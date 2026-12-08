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
    parser.add_argument("--port", type=int, default=None, help="Dashboard port (default 8765; 8767 with --mcp-http)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open a browser tab")
    parser.add_argument("--data-dir", type=Path,
                        help="Folder for the library (default: $FIT_STUDIO_DATA or ~/.fit-studio)")
    parser.add_argument("--watch", type=Path, default=os.environ.get("FIT_STUDIO_WATCH") or None,
                        help="Import new workout files from this folder for this run, instead of the inbox ($FIT_STUDIO_WATCH)")
    parser.add_argument("--no-inbox", action="store_true", default=os.environ.get("FIT_STUDIO_NO_INBOX") == "1",
                        help="Do not watch the inbox folder ($FIT_STUDIO_NO_INBOX=1)")
    parser.add_argument("--mcp", action="store_true",
                        help="Run the MCP server on stdio for an AI assistant instead of the dashboard")
    parser.add_argument("--mcp-http", action="store_true",
                        help="Run the MCP server over HTTP on 127.0.0.1 (token required) for clients that take a URL")
    parser.add_argument("--read-only", action="store_true", default=None,
                        help="With --mcp or --mcp-http: no propose_change tool ($FIT_STUDIO_MCP_READ_ONLY=1)")
    parser.add_argument("--sandbox", action="store_true",
                        help="Practice with a separate library, sample files and a guided tour (in ~/FIT Studio Sandbox, or --data-dir)")
    parser.add_argument("--reset", action="store_true", help="With --sandbox: start the sandbox over")
    parser.add_argument("--version", action="store_true", help="Print the version and exit")
    args = parser.parse_args(argv)
    if args.version:
        from . import __version__
        print(f"FIT Studio {__version__}")
        return 0
    if args.mcp:
        # stdout belongs to the MCP protocol: print nothing else.
        from .mcp_server import main as mcp_main
        mcp_main(args.data_dir, read_only=args.read_only)
        return 0
    if args.mcp_http:
        from .mcp_http import DEFAULT_PORT, main as http_main
        port = args.port or DEFAULT_PORT
        if not 1024 <= port <= 65535:
            parser.error("Choose a port between 1024 and 65535.")
        return http_main(args.data_dir, port, read_only=args.read_only)
    start_page = ""
    if args.sandbox:
        from .sandbox import SandboxProblem, prepare
        try:
            where = prepare(args.data_dir, reset=args.reset)
        except SandboxProblem as error:
            print(f"FIT Studio: {error}", file=sys.stderr)
            return 2
        args.data_dir, args.watch, args.no_inbox, start_page = where["library"], None, False, "/#tour"
        print(f"\n  SANDBOX: practice data in {where['root']}\n  Drag the files from \"{where['samples'].name}\" into \"{where['inbox'].name}\".",
              flush=True)
    elif args.reset:
        parser.error("--reset works only with --sandbox.")
    args.port = args.port or 8765
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535.")
    try:
        import uvicorn
        from .app import create_app
    except ImportError:
        print("Missing dependencies. Run start.command or: python3 -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    try:
        app = create_app(args.data_dir, watch=args.watch, inbox=not args.no_inbox, mcp_http=True)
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
                        webbrowser.open(url + start_page)
                        return
                except OSError:
                    time.sleep(.2)
        threading.Thread(target=open_browser, daemon=True).start()
    try:
        uvicorn.run(app, host=host, port=args.port, log_level="warning", proxy_headers=False)
    except KeyboardInterrupt:
        pass
    return 0
