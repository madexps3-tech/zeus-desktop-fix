"""Stage 1. The log only. Shadow stays shadow."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from zeus3.v19 import signals_engine as engine
from zeus3.v19.desk_rules import exit_from_deals, note_tickets


def _live(tmp: Path) -> list[dict]:
    path = tmp / "signal_live.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _research(tmp: Path) -> list[dict]:
    path = tmp / "signal_research_v2.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _ticket(tmp: Path, **extra) -> None:
    row = {
        "ticket": 10,
        "symbol": "XAUUSD",
        "chart": "UNFINISHED",
        "side": "BUY",
        "entry": 100,
        "stop": 98,
        "original_stop": 98,
        "targets": [104],
        "seen": True,
        "working": "position",
        "market": "BULLISH",
    }
    row.update(extra)
    (tmp / "signal_tickets.json").write_text(json.dumps({str(row["ticket"]): row}), encoding="utf-8")


def test_no_exit_deals_does_not_write_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _ticket(tmp_path)
    deals = [{"position_id": 10, "entry": 0, "price": 100, "volume": 1, "time": 1_767_139_200, "profit": 0}]
    assert exit_from_deals(deals, 10)["ready"] is False
    assert exit_from_deals(deals, 10)["price"] is None

    def deal(_ticket: int) -> dict:
        return {"broker_read": True, "ready": False, "price": None, "exit_count": 0}

    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:00:00")
    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:00:02")
    assert _live(tmp_path) == []
    stored = json.loads((tmp_path / "signal_tickets.json").read_text())["10"]
    assert stored.get("closed") is not True


def test_one_exit_deal_has_price_and_money(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _ticket(tmp_path)
    deals = [
        {"position_id": 10, "entry": 0, "price": 100.0, "volume": 1.0, "time": 1_767_139_200, "profit": 0},
        {"position_id": 10, "entry": 1, "price": 101.5, "volume": 0.2, "time": 1_767_140_000, "profit": 20, "swap": 0, "commission": -1, "fee": -0.5, "reason": 4},
    ]
    found = exit_from_deals(deals, 10)
    assert found["ready"] is True
    assert found["price"] == pytest.approx(101.5)
    assert found["dollars"] == pytest.approx(18.5)
    assert found["fill_price"] == pytest.approx(100)
    assert found["kind"] == "stop"

    def deal(_ticket: int) -> dict:
        return {**found, "broker_read": True}

    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:00:00")
    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:00:02")
    closed = [row for row in _live(tmp_path) if row.get("event") == "CLOSED"]
    assert len(closed) == 1
    assert closed[0]["price"] == pytest.approx(101.5)
    assert closed[0]["dollars"] == pytest.approx(18.5)
    assert closed[0]["r"] == pytest.approx(0.75)
    assert closed[0]["fill_price"] == pytest.approx(100)
    assert closed[0]["fill_time"]
    assert closed[0]["exit_time"]
    assert closed[0]["context"]["trend"] == "BULLISH"
    assert closed[0]["context"]["alignment"] == "with"


def test_two_partials_are_weighted_and_summed() -> None:
    deals = [
        {"position_id": 10, "entry": 1, "price": 100.0, "volume": 1.0, "profit": 10, "swap": 1, "commission": -2, "fee": -0.5},
        {"position_id": 10, "entry": 1, "price": 110.0, "volume": 1.0, "profit": 4, "swap": 0, "commission": -1, "fee": 0},
        {"position_id": 11, "entry": 1, "price": 1.0, "volume": 9.0, "profit": 999},
    ]
    found = exit_from_deals(deals, 10)
    assert found["price"] == pytest.approx(105)
    assert found["dollars"] == pytest.approx(11.5)
    assert found["exit_count"] == 2


def test_entry_deal_alone_is_never_the_exit() -> None:
    deals = [{"position_id": 10, "entry": 0, "price": 3550.0, "volume": 1, "profit": 0, "reason": 0}]
    found = exit_from_deals(deals, 10)
    assert found["ready"] is False
    assert found["price"] is None


def test_cancelled_limit_is_not_a_fill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _ticket(tmp_path, working="limit")

    def deal(_ticket: int) -> dict:
        return {"broker_read": True, "ready": False, "price": None, "exit_count": 0}

    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:00:00")
    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:00:02")
    closed = _live(tmp_path)[-1]
    assert closed["order"] == "cancelled"
    assert closed["fill"] is False


def test_history_gives_up_after_ten_minutes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _ticket(tmp_path)

    def deal(_ticket: int) -> dict:
        return {"broker_read": False, "ready": False, "price": None}

    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:00:00")
    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:00:02")
    assert _live(tmp_path) == []
    note_tickets("XAUUSD", [], None, None, deal, "2026-12-31 00:10:02")
    closed = _live(tmp_path)[-1]
    assert closed["event"] == "CLOSED"
    assert closed["price"] is None
    assert closed["note"] == "history not ready after retries"


def test_backfill_fills_a_null_and_leaves_a_price(tmp_path: Path) -> None:
    from zeus3.v19.backfill_closes import backfill_lines

    deals = [{"position_id": 10, "entry": 1, "price": 104.0, "volume": 1, "profit": 8, "commission": -1, "time": 1_767_140_000}]
    lines = [
        json.dumps({"event": "CLOSED", "ticket": 10, "symbol": "XAUUSD", "side": "BUY", "entry": 100, "stop": 98, "original_stop": 98, "price": None}),
        json.dumps({"event": "CLOSED", "ticket": 11, "price": 50, "r": 1}),
    ]
    updated = [json.loads(line) for line in backfill_lines(lines, lambda ticket: deals if ticket == 10 else [])]
    assert updated[0]["price"] == pytest.approx(104)
    assert updated[0]["dollars"] == pytest.approx(7)
    assert updated[0]["r"] == pytest.approx(2)
    assert updated[1]["price"] == 50
    assert updated[1]["r"] == 1


def test_close_reader_does_not_fall_back_to_the_entry() -> None:
    source = Path("/workspace/zeus_build/src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    body = source[source.index("def _close_from_broker"):source.index("def _positions")]
    assert "(out or matched)" not in body
    assert "exit_from_deals" in body


def _sweep_row(**extra) -> dict:
    row = {
        "chart": "SWEEP",
        "side": "BUY",
        "level": 100,
        "entry": 100,
        "stop": 98,
        "target": 104,
        "targets": [104, 108],
        "time": "",
        "button": True,
        "ticket": 77,
        "market": "BULLISH",
    }
    row.update(extra)
    return row


def test_sweep_freezes_levels_and_ignores_bars_before_at(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    when = datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc)
    engine.note_sweep("XAUUSD", _sweep_row(), [
        {"time": "2026-12-31T01:00:00Z", "high": 90, "low": 90},
    ], when)
    saved = json.loads((tmp_path / "signal_research_state_v2.json").read_text())["sweep_open"]
    key = "XAUUSD|BUY|100.0"
    assert saved[key]["at"] == "2026-12-31 02:00:00"
    assert saved[key]["time"] == "2026-12-31 02:00:00"
    assert saved[key]["stop"] == 98
    assert saved[key]["ticket"] == 77
    assert saved[key]["stop_hit"] is False
    engine.note_sweep("XAUUSD", _sweep_row(stop=90, target=120, targets=[120]), [], when + timedelta(minutes=5))
    saved = json.loads((tmp_path / "signal_research_state_v2.json").read_text())["sweep_open"]
    assert saved[key]["stop"] == 98
    assert saved[key]["target"] == 104
    done = [row for row in _research(tmp_path) if row.get("event") == "SWEEP_DONE"]
    assert done == []


def test_sweep_same_bar_stop_is_not_logged_twice(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    when = datetime(2026, 12, 31, 2, 0, tzinfo=timezone.utc)
    bar = {"time": "2026-12-31 02:01:00", "high": 105, "low": 97}
    engine.note_sweep("XAUUSD", _sweep_row(), [bar], when)
    engine.note_sweep("XAUUSD", _sweep_row(), [bar], when + timedelta(minutes=2))
    done = [row for row in _research(tmp_path) if row.get("event") == "SWEEP_DONE"]
    assert len(done) == 1
    assert done[0]["which"] == "stop"
    assert done[0]["at"] == "2026-12-31 02:00:00"
    assert done[0]["mfe_r"] >= 1
    assert done[0]["stop"] == 98


def test_score_uses_the_fill_clock_and_books_the_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    row = {
        "side": "BUY",
        "entry": 100,
        "stop": 98,
        "target": 110,
        "targets": [110],
        "opened": "2026-12-31 02:00:00",
        "time": "2026-12-31T00:00:00Z",
        "r": 5,
    }
    bars = [
        {"time": "2026-12-31T01:00:00Z", "high": 101, "low": 90},
        {"time": "2026-12-31 02:00:00", "high": 100.2, "low": 99.8},
        {"time": "2026-12-31 02:10:00", "high": 102.5, "low": 100.2},
        {"time": "2026-12-31 02:20:00", "high": 101, "low": 97},
    ]
    result, _be, _mfe, _hit = engine._score_path(row, bars, 2.0, "XAUUSD")
    extremes = engine._path_extremes(row, bars)
    assert result == "LOSS"
    assert extremes["mfe_r"] >= 1
    assert engine._booked_r(result, 5) == -1.0
    assert engine._booked_r("WIN", 1.5) == 1.5


def test_paper_starts_once_and_a_replaced_row_does_not_kill_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    ready = {"chart": "UNFINISHED", "side": "BUY", "button": True, "entry": 100, "stop": 98, "target": 104, "targets": [104], "market": "BULLISH"}
    engine.note_paper("XAUUSD", [ready], [], 100.0, 100.2, "2026-12-31 02:00:00")
    engine.note_paper("XAUUSD", [ready], [], 100.0, 100.2, "2026-12-31 02:01:00")
    opened = [json.loads(line) for line in (tmp_path / "signal_paper.jsonl").read_text().splitlines()]
    assert len([row for row in opened if row.get("event") == "PAPER_OPEN"]) == 1
    state = json.loads((tmp_path / "signal_research_state_v2.json").read_text())
    first = "XAUUSD|UNFINISHED|BUY|100.0|98.0|104.0"
    assert first in state["paper_open"]
    replaced = {"chart": "UNFINISHED", "side": "BUY", "button": True, "entry": 101, "stop": 99, "target": 105, "targets": [105], "market": "BULLISH"}
    engine.note_paper("XAUUSD", [replaced], [], 100.0, 100.2, "2026-12-31 02:02:00")
    state = json.loads((tmp_path / "signal_research_state_v2.json").read_text())
    assert first in state["paper_open"]
    assert "XAUUSD|UNFINISHED|BUY|101.0|99.0|105.0" in state["paper_open"]
    assert not (tmp_path / "signal_live.jsonl").exists()


def test_paper_same_bar_is_the_stop_and_a_touch_then_stop_is_minus_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    ready = {"chart": "UNFINISHED", "side": "BUY", "button": True, "entry": 100, "stop": 98, "target": 110, "targets": [110], "market": "BEARISH"}
    both = [{"time": "2026-12-31 02:01:00", "high": 110, "low": 97}]
    engine.note_paper("XAUUSD", [ready], both, 100.0, 100.1, "2026-12-31 02:00:00")
    paper = [json.loads(line) for line in (tmp_path / "signal_paper.jsonl").read_text().splitlines() if '"PAPER"' in line or '"event": "PAPER"' in line]
    done = [row for row in paper if row.get("event") == "PAPER"]
    assert done[-1]["which"] == "stop"
    assert done[-1]["r"] == -1.0
    other = {"chart": "PULLBACK", "side": "BUY", "button": True, "entry": 100, "stop": 98, "target": 110, "targets": [110], "market": "BULLISH"}
    bars = [
        {"time": "2026-12-31T01:00:00Z", "high": 130, "low": 90},
        {"time": "2026-12-31 02:00:00", "high": 100.2, "low": 99.8},
        {"time": "2026-12-31 02:10:00", "high": 102.5, "low": 100.2},
        {"time": "2026-12-31 02:20:00", "high": 101, "low": 97},
    ]
    engine.note_paper("XAUUSD", [other], bars, 100.0, 100.1, "2026-12-31 02:00:00")
    paper = [json.loads(line) for line in (tmp_path / "signal_paper.jsonl").read_text().splitlines()]
    last = [row for row in paper if row.get("event") == "PAPER" and row.get("chart") == "PULLBACK"][-1]
    assert last["r"] == -1.0
    assert last["mfe_r"] >= 1
    assert last["context"]["alignment"] in {"with", "against", "unknown"}
    assert "context" in last


def test_manager_mode_stays_shadow() -> None:
    from zeus3.v19.manager_book import MANAGER_MODE

    assert MANAGER_MODE == "shadow"
