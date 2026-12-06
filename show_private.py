"""Put Private on the top bar. Safe to run twice."""
from pathlib import Path
import sys

path = Path(sys.argv[1] if len(sys.argv) > 1 else "signals_page.py")
text = path.read_text(encoding="utf-8")
link = '  <a href="/v19/private">PRIVATE</a>\n'
auto = '  <a href="/v19/auto">AUTO</a>\n'
if auto + link not in text:
    if auto not in text:
        print("Could not find the bar.")
        raise SystemExit(1)
    text = text.replace(auto, auto + link)
alone = "<header>\n  <a href=\"/v19/signals\">SIGNALS</a>\n"
if alone in text and alone + link not in text:
    text = text.replace(alone, alone + link)
path.write_text(text, encoding="utf-8")
print("Private is on the bar.")
