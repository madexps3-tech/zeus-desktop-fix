"""Open ZEUS in one window. This is the program, not a browser."""

from __future__ import annotations

import os
import socket
import sys
import time


URL = os.environ.get("ZEUS_URL", "http://127.0.0.1:8783/v19/private")


def wait_until_up(timeout: float = 600.0) -> bool:
    print("ZEUS is starting. One window opens when the server accepts a connection.", flush=True)
    deadline = time.time() + timeout
    next_note = time.time() + 15
    last_error = "no answer yet"
    while time.time() < deadline:
        sock = socket.socket()
        sock.settimeout(2)
        try:
            sock.connect(("127.0.0.1", 8783))
            return True
        except OSError as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        finally:
            sock.close()
        if time.time() >= next_note:
            print(f"Still waiting. {last_error}", flush=True)
            next_note = time.time() + 15
        time.sleep(0.4)
    print(last_error)
    return False


def main() -> int:
    if not wait_until_up():
        print("ZEUS did not answer on http://127.0.0.1:8783/")
        print("Start failed. Read ZEUS3_V19_STARTUP_LOG.txt in the ZEUS folder.")
        return 1
    try:
        import webview
    except ImportError:
        print("pywebview is not installed in this Python.")
        print("From the ZEUS folder run:")
        print("  runtime\\python\\python.exe -m pip install pywebview")
        return 2
    print("Opening ZEUS.", flush=True)
    webview.create_window("ZEUS", URL, width=1440, height=900, min_size=(1100, 700))
    webview.start()
    return 0


if __name__ == "__main__":
    sys.exit(main())
