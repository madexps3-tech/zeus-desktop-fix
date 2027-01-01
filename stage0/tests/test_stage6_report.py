"""Stage 6. The report reads the new logs. The old launcher does not overwrite them."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from zeus3.v19.manager_book import MANAGER_MODE
from zeus3.v19.report import EMPTY, render
from zeus3.v19.signals_engine import AUTO_STOP

REFUSE = "This launcher is old. Use Install_ZEUS_Stage0.bat from the stage zip."


def _run(tmp: Path) -> str:
    src = Path(__file__).resolve().parents[1] / "src"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(src) + os.pathsep + env.get("PYTHONPATH", "")
    ran = subprocess.run(
        [sys.executable, "-m", "zeus3.v19.report"],
        cwd=tmp,
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    assert ran.returncode == 0, ran.stderr
    return ran.stdout.strip()


def _launcher() -> Path:
    here = Path(__file__).resolve()
    candidates = [
        here.parents[1] / "Open_ZEUS_Desktop.bat",
        here.parents[2] / "latest" / "Open_ZEUS_Desktop.bat",
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise AssertionError("the old launcher is not in the tree")


def test_an_empty_log_says_no_results_yet(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "signal_live.jsonl").write_text('{"event":"WIN","r":4}\n{"event":"LOSS","r":-1}\n', encoding="utf-8")
    (tmp_path / "signal_check.jsonl").write_text('{"event":"WIN","chart":"SWEEP","r":9}\n', encoding="utf-8")
    (tmp_path / "gold_bank.log").write_text("WIN\n", encoding="utf-8")
    assert render([], []) == EMPTY
    assert _run(tmp_path) == EMPTY
    assert MANAGER_MODE == "shadow"
    assert AUTO_STOP["XAUUSD"] == (2.0, 8.0)


def test_the_report_groups_by_chart_and_alignment(tmp_path: Path) -> None:
    live = [
        {
            "event": "CLOSED",
            "fill": True,
            "order": "target",
            "chart": "UNFINISHED",
            "r": 1.0,
            "favor_r": 1.5,
            "context": {"alignment": "with"},
        },
        {
            "event": "CLOSED",
            "fill": True,
            "order": "stop",
            "chart": "UNFINISHED",
            "r": -1.0,
            "favor_r": 0.4,
            "context": {"alignment": "against"},
        },
        {"event": "CLOSED", "fill": False, "order": "cancelled", "chart": "SWEEP", "r": 3},
        {"event": "WIN", "chart": "SCALP", "r": 8},
    ]
    paper = [
        {
            "event": "PAPER",
            "chart": "SWEEP",
            "r": -1.0,
            "mfe_r": 1.2,
            "context": {"alignment": "against"},
        },
        {"event": "PAPER_OPEN", "chart": "SWEEP", "r": 2},
    ]
    text = render(live, paper)
    assert "UNFINISHED  count 2  average R 0.00  reached 1R before the stop 1" in text
    assert "with  count 1  average R 1.00  reached 1R before the stop 1" in text
    assert "against  count 1  average R -1.00  reached 1R before the stop 1" in text
    assert "SWEEP  count 1  average R -1.00  reached 1R before the stop 1" in text
    assert "SCALP" not in text
    assert "count 3" not in text
    (tmp_path / "signal_live.jsonl").write_text(
        "\n".join(json.dumps(row) for row in live[:2]) + "\n",
        encoding="utf-8",
    )
    (tmp_path / "signal_paper.jsonl").write_text(json.dumps(paper[0]) + "\n", encoding="utf-8")
    ran = _run(tmp_path)
    assert ran == text


def test_the_old_launcher_refuses() -> None:
    path = _launcher()
    text = path.read_text(encoding="utf-8", errors="replace")
    assert REFUSE in text
    assert "3e3f7485" not in text
    lowered = text.lower()
    assert "invoke-webrequest" not in lowered
    assert "curl " not in lowered
    installer = Path(__file__).resolve().parents[1] / "install_stage0.py"
    if installer.is_file():
        source = installer.read_text(encoding="utf-8")
        assert "2026.12.31-stage9" in source
        assert "src/zeus3/v19/report.py" in source
