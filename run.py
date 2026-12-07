#!/usr/bin/env python3
"""Run FIT Studio locally; no frontend compilation or hosted services required."""
import argparse
from pathlib import Path
import sys
import threading
import time
import urllib.request
import webbrowser


def main():
    parser = argparse.ArgumentParser(description="FIT Studio: import, inspect and export your workouts.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--data-dir", type=Path,
                        help="Folder for the library (default: $FIT_STUDIO_DATA or ~/.fit-studio)")
    parser.add_argument("--mcp", action="store_true",
                        help="Run the MCP server on stdio for an AI assistant instead of the dashboard")
    args = parser.parse_args()
    if args.mcp:
        # stdout belongs to the MCP protocol: print nothing else.
        from fit_studio.mcp_server import main as mcp_main
        mcp_main(args.data_dir)
        return 0
    if not 1024 <= args.port <= 65535:
        parser.error("Choose a port between 1024 and 65535.")
    try:
        import uvicorn
        from fit_studio.app import create_app
    except ImportError:
        print("Missing dependencies. Run start.command or: python3 -m pip install -r requirements.txt", file=sys.stderr)
        return 1
    app = create_app(args.data_dir)
    url = f"http://127.0.0.1:{args.port}"
    print(f"\n  FIT Studio → {url}\n  Library: {app.state.store.path}\n"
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
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", proxy_headers=False)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
