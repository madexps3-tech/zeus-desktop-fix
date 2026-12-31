"""Install the stage 0 manager. It does not download the old desk, and it does not turn the manager live."""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

FILES = (
    "src/zeus3/v19/manager_book.py",
    "src/zeus3/v19/desk_rules.py",
    "src/zeus3/v19/signals_engine.py",
    "src/zeus3/v19/signals_page.py",
    "src/zeus3/v19/private_book.py",
    "src/zeus3/v19/part_owners.py",
)
VERSION = "2026.12.31-stage0"


def install(zeus_root: Path, source_root: Path) -> Path:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    backup = zeus_root / "backup_stage0" / stamp
    for rel in FILES:
        src = source_root / rel
        dest = zeus_root / rel
        if not src.is_file():
            raise FileNotFoundError(str(src))
        if dest.is_file():
            kept = backup / rel
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(dest, kept)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    check(zeus_root)
    return backup


def check(zeus_root: Path) -> None:
    text = (zeus_root / "src/zeus3/v19/manager_book.py").read_text(encoding="utf-8")
    page = (zeus_root / "src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    if f'VERSION = "{VERSION}"' not in text:
        raise SystemExit("The version string is not in manager_book.py")
    if 'MANAGER_MODE = "shadow"' not in text:
        raise SystemExit("MANAGER_MODE is not shadow")
    if "Half an R. Half off." in text:
        raise SystemExit("The old half-R line is still in manager_book.py")
    if f"ZEUS {VERSION}" not in page or "MANAGER shadow" not in page:
        raise SystemExit("The desk does not show the version")
    print(VERSION)
    print("MANAGER_MODE shadow")


if __name__ == "__main__":
    import sys

    here = Path(__file__).resolve().parent
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else here
    source = Path(sys.argv[2]) if len(sys.argv) > 2 else here
    install(root, source)
