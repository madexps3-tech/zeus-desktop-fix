"""Put Private on the top bar once. Safe to run twice."""
from pathlib import Path
import sys

path = Path(sys.argv[1] if len(sys.argv) > 1 else "signals_page.py")
text = path.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in text else "\n"
link = '  <a href="/v19/private">PRIVATE</a>' + nl
auto = '  <a href="/v19/auto">AUTO</a>' + nl
start = "<header>" + nl + '  <a href="/v19/signals">SIGNALS</a>' + nl


def insert_when(source: str, line: str, extra: str, skip: tuple[str, ...]) -> str:
    if line not in source:
        return source
    parts = source.split(line)
    out = [parts[0]]
    for part in parts[1:]:
        if any(part.startswith(item) for item in skip):
            out.append(line + part)
        else:
            out.append(line + extra + part)
    return "".join(out)


text = insert_when(text, start, link, (link, auto))
text = insert_when(text, auto, link, (link,))
if 'href="/v19/private"' not in text:
    print("Could not find the bar.")
    raise SystemExit(1)
path.write_text(text, encoding="utf-8")
print("Private is on the bar.")
