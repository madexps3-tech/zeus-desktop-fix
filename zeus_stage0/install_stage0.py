"""Install the stage 0 manager into a ZEUS folder.

The zip unpacks into its own folder. This script copies from that folder into ZEUS.
It does not download the old desk, and it does not turn the manager live.
"""

from __future__ import annotations

import ast
import py_compile
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

FILES = (
    "src/zeus3/v19/manager_book.py",
    "src/zeus3/v19/desk_rules.py",
    "src/zeus3/v19/signals_engine.py",
    "src/zeus3/v19/signals_page.py",
    "src/zeus3/v19/private_book.py",
    "src/zeus3/v19/part_owners.py",
    "src/zeus3/v19/web.py",
    "src/zeus3/v19/backfill_closes.py",
    "src/zeus3/v19/telegram_alert.py",
    "src/zeus3/v19/native_auto_dispatcher.py",
    "src/zeus3/v19/v1_demo_execution_bridge.py",
    "src/zeus3/v19/trailing_runtime.py",
    "src/zeus3/v19/market_brief.py",
    "src/zeus3/v19/session_clock.py",
    "src/zeus3/v19/report.py",
    "src/zeus3/v19/adviser.py",
    "src/gold_shadow/mbo_book.py",
)
VERSION = "2026.12.31-stage9"


def _same(left: Path, right: Path) -> bool:
    return left.resolve() == right.resolve()


def _latest_backup(zeus_root: Path) -> Path | None:
    root = zeus_root / "backup_stage0"
    if not root.is_dir():
        return None
    stamps = sorted(path for path in root.iterdir() if path.is_dir())
    return stamps[-1] if stamps else None


def install(zeus_root: Path, source_root: Path) -> Path:
    zeus_root = Path(zeus_root)
    source_root = Path(source_root)
    if _same(zeus_root, source_root):
        raise SystemExit("Refusing to install. The source folder and the ZEUS folder are the same.")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    backup = zeus_root / "backup_stage0" / stamp
    copied: list[str] = []
    try:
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
            copied.append(rel)
        check(zeus_root)
    except Exception:
        restore(zeus_root, backup, copied)
        raise
    return backup


def restore(zeus_root: Path, backup: Path, only: list[str] | None = None) -> None:
    """Put the backed-up files back. A file that did not exist before is removed."""
    names = only if only is not None else list(FILES)
    for rel in names:
        dest = zeus_root / rel
        kept = backup / rel
        if kept.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(kept, dest)
        elif dest.is_file():
            dest.unlink()


def rollback(zeus_root: Path) -> Path:
    backup = _latest_backup(Path(zeus_root))
    if backup is None:
        raise SystemExit("There is no stage 0 backup to roll back.")
    restore(Path(zeus_root), backup, list(FILES))
    return backup


def check(zeus_root: Path) -> None:
    root = Path(zeus_root)
    for rel in FILES:
        path = root / rel
        if not path.is_file():
            raise SystemExit("Missing " + rel)
        py_compile.compile(str(path), doraise=True)
    text = (root / "src/zeus3/v19/manager_book.py").read_text(encoding="utf-8")
    page = (root / "src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    mode = None
    version = None
    for node in ast.parse(text).body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if not isinstance(target, ast.Name):
                continue
            if target.id == "MANAGER_MODE":
                mode = ast.literal_eval(node.value)
            if target.id == "VERSION":
                version = ast.literal_eval(node.value)
    if version != VERSION:
        raise SystemExit("The version string is not in manager_book.py")
    if mode != "shadow":
        raise SystemExit("MANAGER_MODE is not shadow")
    if "Half an R. Half off." in text:
        raise SystemExit("The old half-R line is still in manager_book.py")
    if "ZEUS_MANAGER_MARK" not in page or "MANAGER_MODE" not in page:
        raise SystemExit("The desk does not read the manager mode")
    print(version)
    print("MANAGER_MODE " + str(mode))


if __name__ == "__main__":
    here = Path(__file__).resolve().parent
    if len(sys.argv) > 1 and sys.argv[1] == "--rollback":
        root = Path(sys.argv[2]) if len(sys.argv) > 2 else here
        print(rollback(root))
    else:
        root = Path(sys.argv[1]) if len(sys.argv) > 1 else here
        source = Path(sys.argv[2]) if len(sys.argv) > 2 else here
        install(root, source)
