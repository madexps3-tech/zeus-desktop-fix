"""Stage 7. A root launcher that downloads source refuses. The installer copies the report."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from zeus3.v19.manager_book import MANAGER_MODE, VERSION, manager_mode
from zeus3.v19.signals_engine import AUTO_STOP

REFUSE = "This launcher is old. Use Install_ZEUS_Stage0.bat from the stage zip."
HEADER = "ZEUS 2026.12.31-stage9 · MANAGER off"


def _repo_root() -> Path:
    here = Path(__file__).resolve()
    candidates = list(here.parents) + [Path("/tmp/zeus-push")]
    for path in candidates:
        if (path / "zeus_stage0" / "install_stage0.py").is_file() and (path / "Open_ZEUS_Desktop.bat").is_file():
            return path
    raise AssertionError("the branch root with the old launchers was not found")


def _downloads(text: str) -> bool:
    lowered = text.lower()
    return (
        "invoke-webrequest" in lowered
        or "curl " in lowered
        or "curl.exe" in lowered
        or "raw.githubusercontent" in lowered
        or "###payload###" in lowered
    )


def test_every_root_bat_that_downloads_refuses() -> None:
    root = _repo_root()
    bats = sorted(path for path in root.glob("*.bat") if path.is_file())
    assert bats
    for path in bats:
        text = path.read_text(encoding="utf-8", errors="replace")
        assert REFUSE in text, path.name
        assert not _downloads(text), path.name
        assert "exit /b 1" in text, path.name
    assert MANAGER_MODE == "shadow"
    assert AUTO_STOP["XAUUSD"] == (2.0, 8.0)


def test_the_installer_copies_the_report(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("zeus3.v19.manager_book.MODE_FILE", tmp_path / "manager_mode.txt")
    spec = importlib.util.spec_from_file_location(
        "install_stage0", Path("/workspace/zeus_build/install_stage0.py")
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "src/zeus3/v19/report.py" in mod.FILES
    assert "src/zeus3/v19/adviser.py" in mod.FILES
    assert mod.VERSION == "2026.12.31-stage9"
    dest = tmp_path / "zeus"
    dest.mkdir()
    mod.install(dest, Path("/workspace/zeus_build"))
    copied = dest / "src/zeus3/v19/report.py"
    assert copied.is_file()
    assert "def main" in copied.read_text(encoding="utf-8")
    assert VERSION == "2026.12.31-stage9"
    assert manager_mode() == "off"
    assert f"ZEUS {VERSION} · MANAGER {manager_mode()}" == HEADER
