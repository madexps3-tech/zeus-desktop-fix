"""The manager follows the stored plan. It does not take half at a fixed R."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from zeus3.v19 import manager_book as book
from zeus3.v19.desk_rules import remember_ticket


def _paths(tmp: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp)
    monkeypatch.setattr(book, "LOG", tmp / "manager_log.jsonl")
    monkeypatch.setattr(book, "STATE", tmp / "manager_state.json")
    monkeypatch.setattr(book, "TREND", tmp / "manager_trend.json")
    monkeypatch.setattr(book, "SHADOW", tmp / "manager_shadow.jsonl")
    monkeypatch.setattr(book, "MANAGER_MODE", "shadow")


def test_unknown_and_blank_and_private_are_not_managed() -> None:
    tickets = {
        "1": {"ticket": 1, "chart": "", "symbol": "XAUUSD", "side": "BUY"},
        "2": {"ticket": 2, "chart": "UNFINISHED", "owner": "private", "note": "ZEUS PRIVATE", "symbol": "XAUUSD", "side": "SELL"},
        "3": {"ticket": 3, "chart": "UNFINISHED", "owner": "manager", "symbol": "NAS100", "side": "SELL", "closed": False},
    }
    positions = [{"ticket": 9, "working": "position"}, {"ticket": 3, "working": "position"}]
    mapped = book.ownership_map(tickets, positions)
    assert [item["ticket"] for item in mapped["managed"]] == [3]
    assert [item["ticket"] for item in mapped["private"]] == [2]
    assert mapped["ignored"][0]["ticket"] == 1
    assert mapped["orphaned"] == []
    assert mapped["untouched"][0]["ticket"] == 9
    orphan = book.ownership_map(tickets, [])
    assert orphan["orphaned"][0]["ticket"] == 3


def test_no_fixed_r_partial_before_the_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(book, "CONFIRM_SECONDS", 30)
    for live in (105.0, 110.0):
        call = book.decide("BUY", 100, 90, [130, 160], live, live, "defend", "BUYERS", "UNFINISHED", "BULLISH", 0, 0.2, True, None, False, 90)
        assert call["action"] == "leave"
        assert "Half an R" not in call["why"]


def test_one_against_tick_does_nothing() -> None:
    call = book.decide("BUY", 100, 90, [130], 105, 105, "against", "SELLERS", "UNFINISHED", "BULLISH", 0, 0.2, False, 129, False, 90)
    assert call["action"] == "leave"


def test_confirmed_against_exits() -> None:
    call = book.decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "UNFINISHED", "BULLISH", 30, 0.2, True, None, False, 90)
    assert call["action"] == "bank"
    assert "against" in call["why"]
    sweep = book.decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "SWEEP", "BULLISH", 30, 0.2, True, None, False, 90)
    assert sweep["action"] == "leave"
    assert "last target" in sweep["why"]
    assert sweep["shadow"]["action"] == "bank"


def test_runner_and_no_runner_at_ninety_percent() -> None:
    runner = book.decide("BUY", 100, 90, [130, 160], 127, 127, "defend", "BUYERS", "UNFINISHED", "BULLISH", 0, 0.2, True, None, False, 90)
    assert runner["action"] == "part"
    assert runner["partial"] == 50
    assert runner["target"] == 160
    assert runner["stop"] is not None and runner["stop"] >= 100
    full = book.decide("BUY", 100, 90, [130], 127, 127, "defend", "BUYERS", "SCALP", "BULLISH", 0, 0.2, True, None, False, 90)
    assert full["action"] == "bank"
    counter = book.decide("BUY", 100, 90, [130, 160], 127, 127, "defend", "BUYERS", "UNFINISHED", "BEARISH", 0, 0.2, True, None, False, 90)
    assert counter["action"] == "bank"


def test_r_uses_the_original_stop_after_the_stop_moves() -> None:
    call = book.decide("BUY", 100, 90, [130, 160], 127, 127, "defend", "BUYERS", "UNFINISHED", "BULLISH", 0, 0.2, True, None, False, 110)
    assert call["original_stop"] == 90
    assert call["r"] == pytest.approx(2.7, abs=0.01)
    assert call["stop"] is None or call["stop"] >= 110


def test_unknown_trend_still_allows_the_runner() -> None:
    call = book.decide("BUY", 100, 98, [104, 110], 103.7, 103.8, "defend", "BUYERS", "UNFINISHED", "unknown", False, 0.1, True, None, False, 98)
    assert call["action"] == "part"
    assert call["trend"] == "unknown"


def test_against_window_exits_only_in_profit() -> None:
    loss = book.decide("BUY", 100, 98, [104, 110], 99, 99.1, "against", "SELLERS", "UNFINISHED", "BULLISH", True, 0.1, False, None, False, 98)
    assert loss["action"] == "leave"
    profit = book.decide("BUY", 100, 98, [104, 110], 101, 101.1, "against", "SELLERS", "UNFINISHED", "BULLISH", True, 0.1, False, None, False, 98)
    assert profit["action"] == "bank"


def test_flow_window_needs_delta_and_a_flip() -> None:
    book._FLOW.clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.note_flow("XAUUSD", -12, "hitting", False, moment)
    assert book.flow_against("XAUUSD", "BUY", moment) is False
    book.note_flow("XAUUSD", -12, "flip_down", False, moment)
    assert book.flow_against("XAUUSD", "BUY", moment) is True


def test_next_level_is_kept_and_a_repeat_does_not_close_the_rest() -> None:
    hit = book.decide("BUY", 100, 98, [106, 112], 101, 101.1, "defend", "SELLERS", "UNFINISHED", "BULLISH", True, 0.1, False, 101.5, False, 98)
    assert hit["action"] == "bank"
    again = book.decide("BUY", 100, 98, [106, 112], 101, 101.1, "defend", "SELLERS", "UNFINISHED", "BULLISH", True, 0.1, False, 101.5, True, 98)
    assert again["action"] == "leave"


def test_same_bar_counts_the_stop() -> None:
    found = book.bar_outcome("BUY", 100, 98, [104], [{"low": 97, "high": 105}])
    assert found is not None
    assert found["which"] == "stop"
    assert found["r"] == -1.0
