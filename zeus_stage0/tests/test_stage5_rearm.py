"""Stage 5. A row that is off stays off. A finished sweep is not armed again on the same swing."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from zeus3.v19.desk_rules import STAYS_OFF, enforce_desk
from zeus3.v19.manager_book import MANAGER_MODE
from zeus3.v19.signals_engine import AUTO_STOP, note_sweep


def _lines(tmp: Path) -> list[dict]:
    path = tmp / "signal_live.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _switches(on: bool) -> None:
    Path("row_switches.txt").write_text(
        "sweep=" + ("on" if on else "off") + "\npullback=off\nextreme=off\nunfinished=off\n",
        encoding="utf-8",
    )


def _rows(include: bool) -> None:
    picked = ["SWEEP"] if include else []
    Path("private_book.json").write_text(json.dumps({"symbol_rows": {"EURUSD": picked}}), encoding="utf-8")


def _sweep(entry: float = 1.1) -> dict:
    risk = 0.003
    return {
        "chart": "SWEEP",
        "side": "BUY",
        "level": entry,
        "entry": entry,
        "stop": round(entry - risk, 5),
        "risk_stop": round(entry - risk, 5),
        "target": round(entry + risk, 5),
        "targets": [round(entry + risk, 5), round(entry + risk * 2, 5)],
        "state": "READY",
        "tradeable": True,
        "button": True,
        "sweep_live": "ready",
        "sweep_arm": True,
        "sweep_place": True,
    }


def _seen(entry: float = 1.1) -> dict:
    """A book that has been read, and size is sitting. The switch test is not an unread book."""
    return {"absorption": True, "delta_60s": 0.0, "val": round(entry + 0.01, 5), "poc": round(entry + 0.02, 5)}


def test_a_row_turned_off_stays_off_after_a_rebuild(tmp_path: Path, monkeypatch) -> None:
    """The hidden file does not veto. Switch off refuses the background send only. The button stays."""
    monkeypatch.chdir(tmp_path)
    from zeus3.v19.desk_rules import switch_allows

    _switches(False)
    _rows(True)
    row = _sweep()
    stop = row["stop"]
    targets = list(row["targets"])
    rows = [row]
    book = _seen(row["entry"])
    enforce_desk("EURUSD", rows, book, 1.101, 1.1012, 0.0002)
    enforce_desk("EURUSD", rows, book, 1.101, 1.1012, 0.0002)
    assert row in rows
    assert row["chart"] == "SWEEP"
    assert row["button"] is True
    assert row["sweep_arm"] is True
    assert row["stop"] == stop
    assert row["target"] == book["val"]
    assert [item for item in _lines(tmp_path) if item.get("note") == STAYS_OFF] == []
    _switches(True)
    _rows(False)
    enforce_desk("EURUSD", rows, book, 1.101, 1.1012, 0.0002)
    assert row["button"] is True
    assert switch_allows("EURUSD", "SWEEP") is False
    _rows(True)
    enforce_desk("EURUSD", rows, book, 1.101, 1.1012, 0.0002)
    assert row["button"] is True
    assert switch_allows("EURUSD", "SWEEP") is True
    assert row["stop"] == stop
    assert MANAGER_MODE == "shadow"
    assert AUTO_STOP["XAUUSD"] == (2.0, 8.0)


def test_a_finished_sweep_is_not_rearmed_on_the_same_swing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    _switches(True)
    _rows(True)
    when = datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc)
    first = _sweep(1.1)
    first["ticket"] = 77
    note_sweep("EURUSD", first, [{"time": "2026-12-31 02:01:00", "high": 1.106, "low": 1.096}], when)
    done = [json.loads(line) for line in Path("signal_research_v2.jsonl").read_text(encoding="utf-8").splitlines()]
    done = [row for row in done if row.get("event") == "SWEEP_DONE"]
    assert len(done) == 1
    assert done[0]["stop"] == first["stop"]
    rebuilt = _sweep(1.1)
    rebuilt["stop"] = 1.09
    rebuilt["risk_stop"] = 1.09
    rebuilt["target"] = 1.12
    rebuilt["targets"] = [1.12]
    note_sweep("EURUSD", rebuilt, [], when + timedelta(minutes=5))
    assert rebuilt["stop"] == first["stop"]
    assert rebuilt["targets"] == first["targets"]
    assert rebuilt["button"] is False
    assert rebuilt["sweep_live"] == "done"
    same = _sweep(1.1)
    enforce_desk("EURUSD", [same], {}, 1.101, 1.1012, 0.0002)
    assert same["button"] is False
    assert same["sweep_live"] == "done"
    fresh = _sweep(1.2)
    enforce_desk("EURUSD", [fresh], _seen(1.2), 1.201, 1.2012, 0.0002)
    assert fresh["button"] is True
    assert fresh["sweep_live"] == "ready"
    again = [json.loads(line) for line in Path("signal_research_v2.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len([row for row in again if row.get("event") == "SWEEP_DONE"]) == 1
