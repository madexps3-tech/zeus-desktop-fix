"""Put the desk bar back. Private, Desk, FTMO, On. Does not replace the page."""
from pathlib import Path
import re
import sys

root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
signals = root / "src" / "zeus3" / "v19" / "signals_page.py"
shell = root / "src" / "zeus3" / "v19" / "shell.py"

BAR = """<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a class="here" href="/v19/signals">Desk</a>
  <a href="/v19/ftmo">FTMO</a>
  <a id="bookon" href="/v19/private">ON</a>
  <span class="muted" id="clock"></span>
</header>
<script>fetch("/api/v19/private").then(function(r){return r.json()}).then(function(s){var n=document.getElementById("bookon");if(!n||!s)return;n.textContent=s.armed?"ON":"OFF";if(s.armed)n.className="here";}).catch(function(){});</script>"""

SHORT = """<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a class="here" href="/v19/signals">Desk</a>
  <a href="/v19/ftmo">FTMO</a>
</header>"""

CSS = "header .brand{font-weight:900;letter-spacing:.14em;margin-right:6px}header a.here{border-color:#67d6a3;color:#67d6a3}"
OLD = ("AUTO", "BANK", "SCAN", "PLAN", "COMPARE", "WORLD", "STRATEGIES", "CHART")


def clean_headers(text: str) -> str:
    first = True

    def repl(match: re.Match[str]) -> str:
        nonlocal first
        block = match.group(0)
        if "/v19/" not in block:
            return block
        if "Private" in block and "Desk" in block and not any(word in block for word in OLD):
            return block
        bar = BAR if first else SHORT
        first = False
        return bar

    return re.sub(r"<header>.*?</header>", repl, text, flags=re.S)


if signals.exists():
    page = signals.read_text(encoding="utf-8")
    updated = clean_headers(page)
    if "header .brand{" not in updated and "</style>" in updated:
        updated = updated.replace("</style>", CSS + "\n</style>", 1)
    if updated == page and "Desk" not in page:
        print("Could not find the signals bar.")
        raise SystemExit(1)
    signals.write_text(updated, encoding="utf-8")
    print("Desk bar is on the signals page.")
else:
    print("No signals page here. Left it alone.")

if shell.exists():
    src = shell.read_text(encoding="utf-8")
    nav = '''NAV = (
    ("Private", "/v19/private"),
    ("Desk", "/v19/signals"),
    ("FTMO", "/v19/ftmo"),
)'''
    updated, count = re.subn(r"NAV = \(\n(?:    \([^\n]+\),\n)+\)", nav, src, count=1)
    if count != 1 and "WORLD BRAIN" in src:
        print("Could not find the old bar.")
        raise SystemExit(1)
    shell.write_text(updated, encoding="utf-8")
    print("Old pages now link back to Private, Desk and FTMO.")
else:
    print("No old bar file here. Left it alone.")
