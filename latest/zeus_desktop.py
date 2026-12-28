"""Open ZEUS in one window. This is the program, not a browser."""

from __future__ import annotations

import socket
import sys
import time
from pathlib import Path


def _port() -> int | None:
    try:
        number = int(Path("zeus_port.txt").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    if number <= 0:
        return None
    return number


def wait_until_up(timeout: float = 180.0) -> int | None:
    print("ZEUS is starting. The window opens when the server is listening.", flush=True)
    deadline = time.time() + timeout
    next_note = time.time() + 10
    while time.time() < deadline:
        port = _port()
        sock = socket.socket()
        sock.settimeout(1)
        try:
            sock.connect(("127.0.0.1", port or 8783))
        except OSError:
            if time.time() >= next_note:
                if port is None:
                    print("Still waiting. The server has not taken a port yet.", flush=True)
                else:
                    print(
                        "The server took port "
                        + str(port)
                        + ", but Windows is not letting the window through. Open http://127.0.0.1:"
                        + str(port)
                        + "/v19/private",
                        flush=True,
                    )
                next_note = time.time() + 15
            time.sleep(0.4)
            continue
        finally:
            sock.close()
        return port or 8783
    print("ZEUS did not start listening. Leave the ZEUS Server window open and read its last line.")
    return None


def main() -> int:
    port = wait_until_up()
    if port is None:
        return 1
    url = "http://127.0.0.1:" + str(port) + "/v19/private"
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
