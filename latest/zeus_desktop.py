"""Open ZEUS in one window. This is the program, not a browser."""

from __future__ import annotations

import socket
import sys
import time
import urllib.request
from pathlib import Path


def _port() -> int | None:
    try:
        number = int(Path("zeus_port.txt").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if number <= 0:
        return None
    return number


def _page(port: int) -> str:
    return "http://127.0.0.1:" + str(port) + "/v19/signals"


def _page_is_up(port: int) -> bool:
    try:
        with urllib.request.urlopen(_page(port), timeout=4) as response:
            body = response.read(300)
    except Exception:
        return False
    return b"html" in body.lower()


def wait_until_up(timeout: float = 180.0) -> int | None:
    print("ZEUS is starting. The window opens when the page is on screen.", flush=True)
    deadline = time.time() + timeout
    next_note = time.time() + 10
    while time.time() < deadline:
        port = _port() or 8783
        sock = socket.socket()
        sock.settimeout(1)
        listening = False
        try:
            sock.connect(("127.0.0.1", port))
            listening = True
        except OSError:
            listening = False
        finally:
            sock.close()
        if listening and _page_is_up(port):
            return port
        if time.time() >= next_note:
            if not listening:
                print("Still waiting. The server has not taken a port yet.", flush=True)
            else:
                print("The port is open. The page has not answered yet.", flush=True)
            next_note = time.time() + 15
        time.sleep(0.4)
    print("ZEUS did not put the page up. Leave the ZEUS Server window open and read its last line.")
    return None


def main() -> int:
    port = wait_until_up()
    if port is None:
        return 1
    url = _page(port)
    try:
        import webview
    except ImportError:
        print("pywebview is not installed in this Python.")
        print("From the ZEUS folder run:")
        print("  runtime\\python\\python.exe -m pip install pywebview")
        print("Or open " + url)
        return 2
    print("Opening ZEUS.", flush=True)
    webview.create_window("ZEUS", url, width=1440, height=900, min_size=(1100, 700))
    webview.start()
    return 0


if __name__ == "__main__":
    sys.exit(main())
