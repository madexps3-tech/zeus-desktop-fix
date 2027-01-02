"""Stage 10. The against window has to last 30 seconds. An add follows its row. A structure fail is real."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from zeus3.v19 import manager_book as book
from zeus3.v19.manager_book import MANAGER_MODE, VERSION, decide, manager_mode, structure_break


NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)


def _bars(direction: str, step_minutes: int) -> list[dict]:
    if direction == "up":
        pivots = {2: (107, 100), 6: (110, 105), 10: (107, 102), 14: (115, 106)}
        plain = (108, 104)
    else:
        pivots = {2: (115, 112), 6: (106, 100), 10: (110, 108), 14: (101, 96)}
        plain = (108, 107)
    found = []
    start = NOW - timedelta(minutes=step_minutes * 17)
    for index in range(18):
        high, low = pivots.get(index, plain)
        moment = start + timedelta(minutes=step_minutes * index)
        found.append({
            "time": moment.isoformat(),
            "open": low,
            "high": high,
            "low": low,
            "close": high if direction == "up" else low,
        })
    return found


def _clear() -> None:
    book._FLOW.clear()


def test_one_sample_does_not_confirm() -> None:
    _clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.note_flow("XAUUSD", -12, "flip_down", "bid", moment)
    assert book.flow_against("XAUUSD", "BUY", moment) is False
    assert book.flow_against("XAUUSD", "BUY", moment + timedelta(seconds=30)) is False


def test_a_with_sample_in_the_middle_does_not_confirm() -> None:
    _clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.note_flow("XAUUSD", -12, "flip_down", False, moment)
    book.note_flow("XAUUSD", 4, "hitting", False, moment + timedelta(seconds=10))
    book.note_flow("XAUUSD", -12, "hitting", False, moment + timedelta(seconds=30))
    assert book.flow_against("XAUUSD", "BUY", moment + timedelta(seconds=30)) is False
    book.note_flow("NAS100", -3, "flip_down", False, moment)
    book.note_flow("NAS100", 0, "hitting", False, moment + timedelta(seconds=15))
    book.note_flow("NAS100", -3, "hitting", False, moment + timedelta(seconds=30))
    assert book.flow_against("NAS100", "BUY", moment + timedelta(seconds=30)) is False


def test_thirty_seconds_of_against_with_a_flip_confirms() -> None:
    _clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.note_flow("XAUUSD", -12, "flip_down", False, moment)
    book.note_flow("XAUUSD", -9, "hitting", False, moment + timedelta(seconds=30))
    assert book.flow_against("XAUUSD", "BUY", moment + timedelta(seconds=30)) is True
    book.note_flow("USDJPY", 6, "flip_up", False, moment)
    book.note_flow("USDJPY", 4, "hitting", False, moment + timedelta(seconds=30))
    assert book.flow_against("USDJPY", "SELL", moment + timedelta(seconds=30)) is True


def test_the_clock_starts_again_after_a_break() -> None:
    _clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.note_flow("XAUUSD", -12, "flip_down", False, moment)
    book.note_flow("XAUUSD", 5, "hitting", False, moment + timedelta(seconds=10))
    restarted = moment + timedelta(seconds=11)
    book.note_flow("XAUUSD", -8, "flip_down", False, restarted)
    book.note_flow("XAUUSD", -8, "hitting", False, restarted + timedelta(seconds=30))
    assert book.flow_against("XAUUSD", "BUY", restarted + timedelta(seconds=30)) is True


def test_a_restart_keeps_the_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(book, "FLOW", tmp_path / "manager_flow.json")
    _clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.note_flow("XAUUSD", -12, "flip_down", False, moment)
    later = moment + timedelta(seconds=30)
    book.note_flow("XAUUSD", -9, "hitting", False, later)
    assert book.flow_against("XAUUSD", "BUY", later) is True
    book._FLOW.clear()
    assert book.flow_against("XAUUSD", "BUY", later) is False
    book._load_flow(later)
    assert book.flow_against("XAUUSD", "BUY", later) is True
    aged = later + timedelta(seconds=31)
    book._load_flow(aged)
    assert book.flow_against("XAUUSD", "BUY", aged) is False


def test_an_add_follows_its_row() -> None:
    held = decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "UNFINISHED ADD", "BULLISH", 30, 0.2, False, None, False, 90)
    assert held["action"] == "leave"
    fast = decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "RESPONSIVE ADD", "BULLISH", 30, 0.2, False, None, False, 90)
    assert fast["action"] == "bank"
    pull = decide("BUY", 100, 90, [130, 160], 102, 102, "defend", "BUYERS", "PULLBACK ADD", "BULLISH", 30, 0.2, False, None, False, 90, structure_fail=True)
    assert pull["action"] == "leave"
    assert "hold" in pull["why"].lower()
    assert "0.5R" not in pull["why"]
    swing = decide("BUY", 100, 90, [130, 160], 105, 105, "defend", "BUYERS", "SWING ADD", "BULLISH", 0, 0.2, False, None, False, 90, structure_fail=True)
    assert swing["action"] == "bank"


def test_structure_break_is_the_adviser_the_close_or_the_give_back() -> None:
    down = {"M5": _bars("down", 5), "M15": _bars("down", 15), "H4": []}
    assert structure_break("XAUUSD", "BUY", "UNFINISHED", None, down, 5, 5, NOW) is True
    up = {"M5": _bars("up", 5), "M15": _bars("up", 15), "H4": []}
    assert structure_break("XAUUSD", "BUY", "UNFINISHED", None, up, 4, 10, NOW) is False
    assert structure_break("XAUUSD", "BUY", "UNFINISHED", None, {"M5": [], "M15": [], "H4": []}, 4, 10, NOW) is True
    assert structure_break("XAUUSD", "BUY", "UNFINISHED", None, {"M5": [], "M15": [], "H4": []}, 6, 10, NOW) is False
    through = {"M5": [], "H4": [], "M15": [{"close": 110}, {"close": 100}, {"close": 110}]}
    assert structure_break("XAUUSD", "BUY", "UNFINISHED", 104, through, 5, 5, NOW) is True
    swing = {"M5": [], "M15": [{"close": 110}, {"close": 100}, {"close": 110}], "H4": [{"close": 120}, {"close": 120}, {"close": 120}]}
    assert structure_break("XAUUSD", "BUY", "SWING", 104, swing, 5, 5, NOW) is False
    swing["H4"] = [{"close": 110}, {"close": 100}, {"close": 110}]
    assert structure_break("XAUUSD", "BUY", "SWING", 104, swing, 5, 5, NOW) is True
    against = {"M5": _bars("down", 5), "M15": _bars("down", 15), "H4": [{"close": 120}, {"close": 120}, {"close": 120}]}
    assert structure_break("XAUUSD", "BUY", "UNFINISHED", 104, against, 4, 10, NOW) is True
    assert structure_break("XAUUSD", "BUY", "SWING", 104, against, 4, 10, NOW) is False


def test_a_real_structure_fail_banks_in_profit_and_leaves_under_half(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(book, "LOG", tmp_path / "manager_log.jsonl")
    monkeypatch.setattr(book, "STATE", tmp_path / "manager_state.json")
    monkeypatch.setattr(book, "TREND", tmp_path / "manager_trend.json")
    monkeypatch.setattr(book, "SHADOW", tmp_path / "manager_shadow.jsonl")
    monkeypatch.setattr(book, "MODE_FILE", tmp_path / "manager_mode.txt")
    monkeypatch.setattr(book, "FLOW", tmp_path / "manager_flow.json")
    bars = {"M5": [], "H4": [], "M15": [{"close": 110}, {"close": 100}, {"close": 110}]}
    monkeypatch.setattr(book, "_read_structure_bars", lambda _host, _symbol: bars)
    called = {"n": 0}

    class Link:
        def __init__(self, host: object) -> None:
            self.last_error = ""

        def close_ticket(self, ticket: int, row: dict) -> bool:
            called["n"] += 1
            return True

        def partial(self, ticket: int, row: dict, percent: float) -> bool:
            return False

        def aim(self, ticket: int, stop: float, target: float) -> bool:
            return False

    monkeypatch.setattr("zeus3.v19.private_book._HostBook", Link)
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "91": {
            "ticket": 91, "symbol": "XAUUSD", "chart": "UNFINISHED", "owner": "manager", "side": "BUY",
            "entry": 100, "stop": 90, "original_stop": 90, "targets": [130], "level": 104, "who": "machine",
        }
    }), encoding="utf-8")

    def positions(symbol: str) -> list[dict]:
        return [{"ticket": 91, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 90}] if symbol == "XAUUSD" else []

    def view(_symbol: str):
        return 105, 105.2, {"fresh": True, "delta_60s": -4}, {"state": "defend", "hit": "BUYERS", "thin": False}

    book.tend(object(), positions, view, moment)
    assert called["n"] == 0
    line = json.loads((tmp_path / "manager_log.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert line["action"] == "leave"
    assert "hold" in line["did"].lower()
    assert "Shadow. Nothing sent." in line["did"]
    assert manager_mode() == "off"
    assert MANAGER_MODE == "shadow"
    assert VERSION == "2026.12.31-stage9"

    book.STATE.write_text("{}", encoding="utf-8")
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "92": {
            "ticket": 92, "symbol": "XAUUSD", "chart": "UNFINISHED", "owner": "manager", "side": "BUY",
            "entry": 100, "stop": 90, "original_stop": 90, "targets": [130], "level": 104, "who": "machine",
        }
    }), encoding="utf-8")

    def small(symbol: str) -> list[dict]:
        return [{"ticket": 92, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 90}] if symbol == "XAUUSD" else []

    def view_small(_symbol: str):
        return 102, 102.2, {"fresh": True, "delta_60s": -4}, {"state": "defend", "hit": "BUYERS", "thin": False}

    book.tend(object(), small, view_small, moment + timedelta(seconds=5))
    assert called["n"] == 0
    left = json.loads((tmp_path / "manager_log.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert left["action"] == "leave"
    assert "hold" in left["did"].lower()
    assert "0.5R" not in left["did"]
    assert "Shadow. Nothing sent." in left["did"]


def test_a_break_close_and_an_extreme_fail_reach_decide(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(book, "LOG", tmp_path / "manager_log.jsonl")
    monkeypatch.setattr(book, "STATE", tmp_path / "manager_state.json")
    monkeypatch.setattr(book, "TREND", tmp_path / "manager_trend.json")
    monkeypatch.setattr(book, "SHADOW", tmp_path / "manager_shadow.jsonl")
    monkeypatch.setattr(book, "MODE_FILE", tmp_path / "manager_mode.txt")
    monkeypatch.setattr(book, "FLOW", tmp_path / "manager_flow.json")
    bars = {"M5": [], "H4": [], "M15": [{"close": 110}, {"close": 100}, {"close": 110}]}
    monkeypatch.setattr(book, "_read_structure_bars", lambda _host, _symbol: bars)

    class Link:
        def __init__(self, host: object) -> None:
            self.last_error = ""

        def close_ticket(self, ticket: int, row: dict) -> bool:
            return True

    monkeypatch.setattr("zeus3.v19.private_book._HostBook", Link)
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "93": {
            "ticket": 93, "symbol": "XAUUSD", "chart": "UNFINISHED", "owner": "manager", "side": "BUY",
            "entry": 100, "stop": 90, "original_stop": 90, "targets": [130], "level": 104,
            "book_play": "break", "who": "machine",
        }
    }), encoding="utf-8")

    def positions(symbol: str) -> list[dict]:
        return [{"ticket": 93, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 90}] if symbol == "XAUUSD" else []

    def view(_symbol: str):
        return 105, 105.2, {"fresh": True, "delta_60s": 4}, {"state": "defend", "hit": "BUYERS", "thin": False}

    book.tend(object(), positions, view, moment)
    line = json.loads((tmp_path / "manager_log.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert line["action"] == "bank"
    assert "closed back through the level" in line["did"].lower()

    book.STATE.write_text("{}", encoding="utf-8")
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "94": {
            "ticket": 94, "symbol": "XAUUSD", "chart": "EXTREME", "owner": "manager", "side": "BUY",
            "entry": 100, "stop": 90, "original_stop": 90, "targets": [130], "level": 104,
            "book_play": "hold", "who": "machine",
        }
    }), encoding="utf-8")

    def extreme(symbol: str) -> list[dict]:
        return [{"ticket": 94, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 90}] if symbol == "XAUUSD" else []

    book.tend(object(), extreme, view, moment + timedelta(seconds=5))
    left = json.loads((tmp_path / "manager_log.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert left["action"] == "bank"
    assert "structure failed" in left["did"].lower()
