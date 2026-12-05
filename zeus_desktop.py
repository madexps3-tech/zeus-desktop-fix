"""Open the ZEUS local UI in its own window.

This does not start Chrome or Edge. On Windows it uses the WebView2
system component (a window toolkit, not your Edge browser profile).
"""

from __future__ import annotations

import os
import sys
import time
import urllib.error
import urllib.request


URL = os.environ.get("ZEUS_URL", "http://127.0.0.1:8783/")
BASE = "http://127.0.0.1:8783/"


def wait_until_up(timeout: float = 90.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(BASE, timeout=2) as response:
                if response.status < 500:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.4)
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
    webview.create_window("ZEUS", URL, width=1440, height=900, min_size=(1100, 700))
    webview.start()
    return 0


if __name__ == "__main__":
    sys.exit(main())
