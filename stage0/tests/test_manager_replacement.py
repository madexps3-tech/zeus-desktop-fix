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
    # entry 100, original stop 90. One R is 110. A structure row holds under 1R and takes half at 1R.
    under = book.decide("BUY", 100, 90, [130, 160], 105.0, 105.0, "defend", "BUYERS", "UNFINISHED", "BULLISH", 0, 0.2, True, None, False, 90)
    assert under["action"] == "leave"
    assert "Half an R" not in under["why"]
    at = book.decide("BUY", 100, 90, [130, 160], 110.0, 110.0, "defend", "BUYERS", "UNFINISHED", "BULLISH", 0, 0.2, True, None, False, 90)
    assert at["action"] == "part"
    assert at["partial"] == 50
    assert at["stop"] == 100
    assert "Half an R" not in at["why"]


def test_one_against_tick_does_nothing() -> None:
    call = book.decide("BUY", 100, 90, [130], 105, 105, "against", "SELLERS", "UNFINISHED", "BULLISH", 0, 0.2, False, 129, False, 90)
    assert call["action"] == "leave"


def test_confirmed_against_exits() -> None:
    call = book.decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "RESPONSIVE", "BULLISH", 30, 0.2, True, None, False, 90)
    assert call["action"] == "bank"
    assert "against" in call["why"]
    sweep = book.decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "SWEEP", "BULLISH", 30, 0.2, True, None, False, 90)
    assert sweep["action"] == "leave"
    assert "last target" in sweep["why"]
    assert sweep["shadow"]["action"] == "bank"


def test_runner_and_no_runner_at_ninety_percent() -> None:
    # 90% of the way from 100 to 130 is 127.
    runner = book.decide("BUY", 100, 90, [130, 160], 127, 127, "defend", "BUYERS", "RESPONSIVE", "BULLISH", 0, 0.2, True, None, False, 90)
    assert runner["action"] == "part"
    assert runner["partial"] == 50
    assert runner["target"] == 160
    assert runner["stop"] is not None and runner["stop"] >= 100
    full = book.decide("BUY", 100, 90, [130], 127, 127, "defend", "BUYERS", "SCALP", "BULLISH", 0, 0.2, True, None, False, 90)
    assert full["action"] == "leave"
    printed = book.decide("BUY", 100, 90, [130], 130, 130, "defend", "BUYERS", "SCALP", "BULLISH", 0, 0.2, True, None, False, 90)
    assert printed["action"] == "bank"
    counter = book.decide("BUY", 100, 90, [130, 160], 127, 127, "defend", "BUYERS", "RESPONSIVE", "BEARISH", 0, 0.2, True, None, False, 90)
    assert counter["action"] == "bank"


def test_r_uses_the_original_stop_after_the_stop_moves() -> None:
    call = book.decide("BUY", 100, 90, [130, 160], 127, 127, "defend", "BUYERS", "RESPONSIVE", "BULLISH", 0, 0.2, True, None, False, 110)
    assert call["original_stop"] == 90
    assert call["r"] == pytest.approx(2.7, abs=0.01)
    assert call["stop"] is None or call["stop"] >= 110


def test_shadow_sends_nothing_and_a_reject_is_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    remember_ticket({
        "ticket": 11,
        "symbol": "XAUUSD",
        "chart": "UNFINISHED",
        "side": "BUY",
        "entry": 100,
        "stop": 90,
        "original_stop": 90,
        "targets": [130, 160],
        "reason": "REVISIT",
        "who": "machine",
        "market": "BULLISH",
        "time": "2026-12-31 00:00:00",
    })
    book.publish_trend("XAUUSD", "BULLISH", "2026-12-31 00:00:00")
    called = {"n": 0}

    class Link:
        def __init__(self, host: object) -> None:
            self.host = host
            self.last_error = ""

        def close_ticket(self, ticket: int, row: dict) -> bool:
            called["n"] += 1
            self.last_error = "rejected"
            return False

        def partial(self, ticket: int, row: dict, percent: float) -> bool:
            called["n"] += 1
            return False

        def aim(self, ticket: int, stop: float, target: float) -> bool:
            called["n"] += 1
            return False

    monkeypatch.setattr("zeus3.v19.private_book._HostBook", Link)
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    pos = {"ticket": 11, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 90}

    def positions(symbol: str) -> list[dict]:
        return [pos] if symbol == "XAUUSD" else []

    def view(_symbol: str):
        return 105, 105.2, {}, {"state": "defend", "hit": "BUYERS", "thin": True}

    report = book.tend(object(), positions, view, moment)
    assert called["n"] == 0
    assert report["managed"][0]["ticket"] == 11
    line = json.loads((tmp_path / "manager_log.jsonl").read_text().splitlines()[-1])
    assert line["mode"] == "shadow"
    assert "Shadow. Nothing sent." in line["did"]
    assert line["plan"]["original_stop"] == 90
    assert line["alternatives"]["planned"]["hold_tp1"] == 3.0
    assert "hold_tp1" not in line["alternatives"]["outcome"]

    monkeypatch.setattr(book, "MANAGER_MODE", "live")
    book.STATE.write_text("{}")
    # Put price at the decision so the live pass tries to bank a scalp with one target.
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "11": {
            "ticket": 11, "symbol": "XAUUSD", "chart": "SCALP", "owner": "manager", "side": "BUY", "entry": 100,
            "stop": 90, "original_stop": 90, "targets": [110], "reason": "SCALP", "who": "machine",
        }
    }))
    pos["price_open"] = 100

    def view_late(_symbol: str):
        return 110, 110.2, {}, {"state": "defend", "hit": "BUYERS", "thin": False}

    book.tend(object(), positions, view_late, moment + timedelta(seconds=5))
    book.tend(object(), positions, view_late, moment + timedelta(seconds=6))
    lines = [json.loads(raw) for raw in (tmp_path / "manager_log.jsonl").read_text().splitlines()]
    live = [item for item in lines if item.get("mode") == "live"]
    assert live
    assert any("Retry" in item["did"] for item in live)
    assert called["n"] >= 1


def test_unknown_trend_still_allows_the_runner() -> None:
    call = book.decide("BUY", 100, 98, [104, 110], 103.7, 103.8, "defend", "BUYERS", "RESPONSIVE", "unknown", False, 0.1, True, None, False, 98)
    assert call["action"] == "part"
    assert call["trend"] == "unknown"


def test_against_window_exits_only_in_profit() -> None:
    loss = book.decide("BUY", 100, 98, [104, 110], 99, 99.1, "against", "SELLERS", "RESPONSIVE", "BULLISH", True, 0.1, False, None, False, 98)
    assert loss["action"] == "leave"
    small = book.decide("BUY", 100, 98, [104, 110], 100.4, 100.5, "against", "SELLERS", "RESPONSIVE", "BULLISH", True, 0.1, False, None, False, 98)
    assert small["action"] == "leave"
    assert small["r"] == pytest.approx(0.2, abs=0.01)
    profit = book.decide("BUY", 100, 98, [104, 110], 101, 101.1, "against", "SELLERS", "RESPONSIVE", "BULLISH", True, 0.1, False, None, False, 98)
    assert profit["action"] == "bank"
    assert profit["r"] == pytest.approx(0.5, abs=0.01)


def test_flow_window_needs_delta_and_a_flip() -> None:
    book._FLOW.clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.note_flow("XAUUSD", -12, "hitting", False, moment)
    assert book.flow_against("XAUUSD", "BUY", moment) is False
    book.note_flow("XAUUSD", -12, "flip_down", False, moment)
    assert book.flow_against("XAUUSD", "BUY", moment) is False
    later = moment + timedelta(seconds=30)
    book.note_flow("XAUUSD", -12, "hitting", False, later)
    assert book.flow_against("XAUUSD", "BUY", later) is True


def test_next_level_is_kept_and_a_repeat_does_not_close_the_rest() -> None:
    # The next-level check needed the same window that already banks at MIN_EXIT_R, so it was removed.
    hit = book.decide("BUY", 100, 98, [106, 112], 101, 101.1, "defend", "SELLERS", "RESPONSIVE", "BULLISH", True, 0.1, False, 101.5, False, 98)
    assert hit["action"] == "bank"
    assert "next level" not in hit["why"]
    near = book.decide("BUY", 100, 98, [106, 112], 100.4, 100.5, "defend", "SELLERS", "RESPONSIVE", "BULLISH", True, 0.1, False, 100.5, False, 98)
    assert near["action"] == "leave"
    again = book.decide("BUY", 100, 98, [106, 112], 101, 101.1, "defend", "SELLERS", "RESPONSIVE", "BULLISH", True, 0.1, False, 101.5, True, 98)
    assert again["action"] == "leave"


def test_stop_retry_does_not_repeat_the_partial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    monkeypatch.setattr(book, "MANAGER_MODE", "live")
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "31": {"ticket": 31, "symbol": "XAUUSD", "chart": "RESPONSIVE", "owner": "manager", "side": "BUY", "original_stop": 98, "stop": 98, "targets": [104, 110], "reason": "EARLY", "who": "machine"}
    }))
    book.publish_trend("XAUUSD", "BULLISH", "2026-12-31 00:00:00")
    counts = {"partial": 0, "aim": 0}

    class Link:
        def __init__(self, host: object) -> None:
            self.last_error = ""

        def close_ticket(self, ticket: int, row: dict) -> bool:
            return False

        def partial(self, ticket: int, row: dict, percent: float) -> bool:
            counts["partial"] += 1
            return True

        def aim(self, ticket: int, stop: float, target: float) -> bool:
            counts["aim"] += 1
            return counts["aim"] > 1

    monkeypatch.setattr("zeus3.v19.private_book._HostBook", Link)
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    pos = {"ticket": 31, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 98}

    def view(_symbol: str):
        return 103.7, 103.8, {"delta_60s": 5}, {"state": "defend", "hit": "BUYERS", "thin": True, "kind": "hitting"}

    book.tend(object(), lambda symbol: [pos] if symbol == "XAUUSD" else [], view, moment)
    book.tend(object(), lambda symbol: [pos] if symbol == "XAUUSD" else [], view, moment + timedelta(seconds=2))
    assert counts["partial"] == 1
    assert counts["aim"] == 2


def test_half_under_the_minimum_closes_the_ticket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    monkeypatch.setattr(book, "MANAGER_MODE", "live")
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "32": {"ticket": 32, "symbol": "XAUUSD", "chart": "RESPONSIVE", "owner": "manager", "side": "BUY", "original_stop": 98, "stop": 98, "targets": [104, 110], "reason": "EARLY", "who": "machine"}
    }))
    closed = {"n": 0}

    class Link:
        def __init__(self, host: object) -> None:
            self.last_error = "volume is under the minimum"

        def partial(self, ticket: int, row: dict, percent: float) -> bool:
            return False

        def close_ticket(self, ticket: int, row: dict) -> bool:
            closed["n"] += 1
            return True

        def aim(self, ticket: int, stop: float, target: float) -> bool:
            return False

    monkeypatch.setattr("zeus3.v19.private_book._HostBook", Link)
    pos = {"ticket": 32, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 98, "volume": 0.01, "volume_step": 0.01, "volume_min": 0.01}
    book.publish_trend("XAUUSD", "BULLISH", "2026-12-31 00:00:00")
    book.tend(object(), lambda symbol: [pos] if symbol == "XAUUSD" else [], lambda _s: (103.7, 103.8, {"delta_60s": 4, "fresh": True}, {"state": "defend", "hit": "BUYERS", "thin": True, "kind": "hitting"}), datetime(2026, 12, 31, tzinfo=timezone.utc))
    assert closed["n"] == 1
    line = json.loads((tmp_path / "manager_log.jsonl").read_text().splitlines()[-1])
    assert "under the minimum" in line["did"]


def test_pending_and_closed_are_not_orphans_and_one_orphan_is_logged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    tickets = {
        "40": {"ticket": 40, "chart": "SWEEP", "owner": "manager", "symbol": "EURUSD", "side": "SELL"},
        "41": {"ticket": 41, "chart": "SWEEP", "owner": "manager", "symbol": "EURUSD", "side": "SELL", "closed": True},
        "42": {"ticket": 42, "chart": "UNFINISHED", "owner": "manager", "symbol": "NAS100", "side": "SELL"},
    }
    mapped = book.ownership_map(tickets, [], [{"ticket": 40}], [41])
    assert [item["ticket"] for item in mapped["orphaned"]] == [42]
    (tmp_path / "signal_tickets.json").write_text(json.dumps({"42": tickets["42"]}))
    book.tend(object(), lambda _s: [], lambda _s: (1, 1.1, {}, {"state": "missing", "kind": "missing"}), datetime(2026, 12, 31, tzinfo=timezone.utc))
    book.tend(object(), lambda _s: [], lambda _s: (1, 1.1, {}, {"state": "missing", "kind": "missing"}), datetime(2026, 12, 31, 0, 1, tzinfo=timezone.utc))
    lines = [json.loads(raw) for raw in (tmp_path / "manager_log.jsonl").read_text().splitlines()]
    orphans = [item for item in lines if item.get("event") == "ORPHAN"]
    assert [item["ticket"] for item in orphans] == [42]
    found = book.resolve_position(900, [{"ticket": 42}], [], [{"deal": 900, "order": 901, "position_id": 42, "entry": "in"}])
    assert found == {"id": 42, "kind": "position"}


def test_private_note_is_stored_as_an_owner_field(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    remember_ticket({"ticket": 50, "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "SELL", "entry": 3550, "stop": 3554, "targets": [3540, 3530], "who": "machine", "note": "ZEUS PRIVATE", "reason": "EARLY", "time": "2026-12-31 00:00:00"})
    stored = json.loads((tmp_path / "signal_tickets.json").read_text())["50"]
    assert stored["note"] == "ZEUS PRIVATE"
    assert stored["owner"] == "private"
    assert book.owns(stored) == "private"


def test_each_send_path_stores_the_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    from zeus3.v19.signals_engine import note_placed

    paths = [
        ("unfinished", {"who": "manual", "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "SELL", "reason": "EARLY", "entry": 3550, "stop": 3554, "target": 3540, "targets": [3540, 3530], "ticket": 61, "order": "LIMIT", "owner": "manager", "market": "BULLISH", "time": "2026-12-31 00:00:00"}),
        ("pullback", {"who": "manual", "symbol": "XAUUSD", "chart": "PULLBACK", "side": "BUY", "reason": "PULL", "entry": 3540, "stop": 3536, "target": 3552, "targets": [3552, 3564], "ticket": 62, "order": "LIMIT", "owner": "manager", "market": "BULLISH", "time": "2026-12-31 00:00:00"}),
        ("sweep", {"who": "manual", "symbol": "NAS100", "chart": "SWEEP", "side": "SELL", "reason": "SWEEP", "entry": 20000, "stop": 20040, "target": 19920, "targets": [19960, 19920], "ticket": 63, "order": "LIMIT", "owner": "manager", "market": "BEARISH", "time": "2026-12-31 00:00:00"}),
        ("general", {"who": "manual", "symbol": "EURUSD", "chart": "RESPONSIVE", "side": "BUY", "reason": "RESPONSIVE", "entry": 1.06, "stop": 1.058, "target": 1.064, "targets": [1.064, 1.068], "ticket": 64, "order": "MARKET", "owner": "manager", "market": "RANGE", "time": "2026-12-31 00:00:00"}),
        ("sweep_switch", {"who": "machine", "symbol": "NAS100", "chart": "SWEEP", "side": "SELL", "reason": "SWEEP", "entry": 20010, "stop": 20050, "target": 19930, "targets": [19970, 19930], "ticket": 65, "order": "LIMIT", "owner": "manager", "market": "BEARISH", "time": "2026-12-31 00:01:00"}),
        ("switch_pass", {"who": "machine", "symbol": "BTCUSD", "chart": "SCALP", "side": "BUY", "reason": "SCALP", "entry": 48000, "stop": 47900, "target": 48300, "targets": [48300], "ticket": 66, "order": "LIMIT", "owner": "manager", "market": "BULLISH", "time": "2026-12-31 00:01:00"}),
        ("unfinished_chase", {"who": "machine", "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "SELL", "reason": "EARLY", "entry": 3560, "stop": 3564, "target": 3548, "targets": [3548, 3536], "ticket": 67, "order": "MARKET", "owner": "manager", "market": "BEARISH", "time": "2026-12-31 00:02:00", "note": "SWITCH"}),
        ("switch_adds", {"who": "machine", "symbol": "XAUUSD", "chart": "UNFINISHED ADD", "side": "BUY", "reason": "UNFINISHED", "entry": 3542, "stop": 3538, "target": 3554, "targets": [3554, 3566], "ticket": 68, "order": "LIMIT", "owner": "manager", "market": "BULLISH", "time": "2026-12-31 00:02:00"}),
        ("private", {"who": "machine", "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "SELL", "reason": "EARLY", "entry": 3570, "stop": 3574, "original_stop": 3574, "target": 3558, "targets": [3558, 3546], "ticket": 69, "order": "MARKET", "owner": "private", "note": "ZEUS PRIVATE", "market": "BULLISH", "time": "2026-12-31 00:03:00"}),
    ]
    for _name, row in paths:
        note_placed(row)
    stored = json.loads((tmp_path / "signal_tickets.json").read_text())
    sent = [json.loads(raw) for raw in (tmp_path / "signal_live.jsonl").read_text().splitlines()]
    assert len(sent) == len(paths)
    for row in sent:
        assert row["event"] == "SENT"
        for key in ("chart", "reason", "who", "original_stop", "targets", "time"):
            assert row.get(key) not in (None, "", []), row
    private = stored["69"]
    assert private["owner"] == "private"
    assert private["note"] == "ZEUS PRIVATE"
    assert private["targets"] == [3558.0, 3546.0]
    assert stored["61"]["owner"] == "manager"
    assert stored["61"]["original_stop"] == 3554
    note_placed({"who": "manual", "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "BUY", "reason": "EARLY", "entry": 3500, "stop": 3496, "target": 3512, "targets": [3512, 3524], "ticket": 70, "order": "LIMIT", "market": "BULLISH", "time": ""})
    page = json.loads((tmp_path / "signal_tickets.json").read_text())["70"]
    page_sent = [json.loads(raw) for raw in (tmp_path / "signal_live.jsonl").read_text().splitlines() if '"ticket": 70' in raw or '"ticket":70' in raw]
    assert page["owner"] == "manager"
    assert page["note"] != "ZEUS PRIVATE"
    assert page["original_stop"] == 3496
    assert page["targets"] == [3512.0, 3524.0]
    assert page["trend"] == "BULLISH"
    assert page["time"]
    assert page_sent and page_sent[-1]["owner"] == "manager" and page_sent[-1]["time"]
    note_placed({"who": "machine", "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "SELL", "reason": "EARLY", "entry": 3600, "stop": 3604, "target": 3588, "ticket": 71, "order": "MARKET", "note": "ZEUS PRIVATE", "market": "BULLISH"})
    private_sent = json.loads((tmp_path / "signal_tickets.json").read_text())["71"]
    assert private_sent["owner"] == "private"
    assert private_sent["note"] == "ZEUS PRIVATE"


def test_same_bar_counts_the_stop() -> None:
    found = book.bar_outcome("BUY", 100, 98, [104], [{"low": 97, "high": 105}])
    assert found is not None
    assert found["which"] == "stop"
    assert found["r"] == -1.0


def test_old_ticket_without_owner_follows_the_chart() -> None:
    blank = {"ticket": 1, "chart": "", "symbol": "XAUUSD", "side": "BUY"}
    row = {"ticket": 2, "chart": "UNFINISHED", "symbol": "XAUUSD", "side": "BUY"}
    fast = {"ticket": 3, "chart": "FAST", "symbol": "XAUUSD", "side": "BUY"}
    private = {"ticket": 4, "chart": "UNFINISHED", "note": "ZEUS PRIVATE", "symbol": "XAUUSD", "side": "SELL"}
    assert book.owns(blank) == "ignored"
    assert book.owns(row) == "manager"
    assert book.owns(fast) == "manual"
    assert book.owns(private) == "private"
    assert book.owns({"ticket": 5, "chart": "UNFINISHED ADD", "symbol": "XAUUSD"}) == "manager"


def test_raw_ladder_flip_ignores_a_shift_and_a_sideless_pull() -> None:
    book._MANAGER_LADDER.clear()
    book._FLOW.clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    first = {"fresh": True, "levels": [{"price": 4380.5, "bid_contracts": 40, "ask_contracts": 12}], "size_pulled": True}
    assert book.ladder_flip("XAUUSD", first) == ""
    dropped = {"fresh": True, "levels": [{"price": 4380.5, "bid_contracts": 10, "ask_contracts": 12}]}
    assert book.ladder_flip("XAUUSD", dropped) == "flip_down"
    book._MANAGER_LADDER.clear()
    assert book.ladder_flip("XAUUSD", first) == ""
    shifted = {"fresh": True, "levels": [{"price": 4381.0, "bid_contracts": 10, "ask_contracts": 12}]}
    assert book.ladder_flip("XAUUSD", shifted) == ""
    book.note_flow("XAUUSD", -8, "hitting", True, moment)
    assert book.flow_against("XAUUSD", "BUY", moment) is False
    book.note_flow("XAUUSD", -8, "hitting", "bid", moment)
    assert book.flow_against("XAUUSD", "BUY", moment) is False
    later = moment + timedelta(seconds=30)
    book.note_flow("XAUUSD", -8, "hitting", False, later)
    assert book.flow_against("XAUUSD", "BUY", later) is True
    stale = {"fresh": False, "levels": [{"price": 4380.5, "bid_contracts": 1, "ask_contracts": 1}]}
    assert book.book_stale(stale) is True
    assert book.ladder_flip("NAS100", stale) == ""


def test_price_against_is_shadow_only() -> None:
    book._FLOW.clear()
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.note_flow("XAUUSD", -5, "hitting", "", moment, 101, 101.2)
    later = moment + timedelta(seconds=10)
    book.note_flow("XAUUSD", -6, "hitting", "", later, 100.4, 100.6)
    assert book.flow_against("XAUUSD", "BUY", later) is False
    assert book.flow_price_against("XAUUSD", "BUY", later) is True
    call = book.decide("BUY", 100, 98, [104], 101, 101.1, "against", "SELLERS", "UNFINISHED", "BULLISH", False, 0.1, False, None, False, 98)
    assert call["action"] == "leave"


def test_failed_position_read_does_not_log_an_orphan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "42": {"ticket": 42, "chart": "UNFINISHED", "owner": "manager", "symbol": "NAS100", "side": "SELL"}
    }))
    book.tend(object(), lambda _s: {"ok": False, "error": "broker down", "rows": []}, lambda _s: (1, 1.1, {"fresh": True}, {"state": "missing"}), datetime(2026, 12, 31, tzinfo=timezone.utc))
    text = (tmp_path / "manager_log.jsonl").read_text() if (tmp_path / "manager_log.jsonl").exists() else ""
    assert "ORPHAN" not in text


def test_history_rewrites_an_order_id(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "900": {"ticket": 900, "chart": "UNFINISHED", "owner": "manager", "symbol": "XAUUSD", "side": "BUY", "entry": 100, "original_stop": 98, "stop": 98, "targets": [104, 110]}
    }))

    class Host:
        def history(self, _symbol: str) -> dict:
            return {"ok": True, "deals": [{"deal": 900, "order": 901, "position_id": 42, "entry": "in"}], "orders": [{"order": 901, "position_id": 42}]}

    pos = {"ticket": 42, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 98}
    book.publish_trend("XAUUSD", "BULLISH", "2026-12-31 00:00:00")
    book.tend(Host(), lambda symbol: [pos] if symbol == "XAUUSD" else [], lambda _s: (100.2, 100.3, {"fresh": True, "delta_60s": 1}, {"state": "defend", "hit": "BUYERS"}), datetime(2026, 12, 31, tzinfo=timezone.utc))
    stored = json.loads((tmp_path / "signal_tickets.json").read_text())
    assert "42" in stored
    assert stored["42"]["resolved_from"] == 900
    assert "900" not in stored


def test_other_rejection_retries_and_a_filled_half_is_not_repeated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    monkeypatch.setattr(book, "MANAGER_MODE", "live")
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "33": {"ticket": 33, "symbol": "XAUUSD", "chart": "RESPONSIVE", "owner": "manager", "side": "BUY", "original_stop": 98, "stop": 98, "targets": [104, 110], "reason": "EARLY", "who": "machine"}
    }))
    counts = {"partial": 0, "close": 0}
    volumes = {"n": 1.0}

    class Link:
        def __init__(self, host: object) -> None:
            self.last_error = "requote"

        def partial(self, ticket: int, row: dict, percent: float) -> bool:
            counts["partial"] += 1
            volumes["n"] = 0.5
            return False

        def close_ticket(self, ticket: int, row: dict) -> bool:
            counts["close"] += 1
            return True

        def aim(self, ticket: int, stop: float, target: float) -> bool:
            return False

        def read_volume(self, ticket: int) -> float:
            return volumes["n"]

    monkeypatch.setattr("zeus3.v19.private_book._HostBook", Link)
    pos = {"ticket": 33, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 98, "volume": 1.0, "volume_step": 0.01, "volume_min": 0.01}
    book.publish_trend("XAUUSD", "BULLISH", "2026-12-31 00:00:00")
    view = lambda _s: (103.7, 103.8, {"fresh": True, "delta_60s": 3}, {"state": "defend", "hit": "BUYERS", "thin": True})
    moment = datetime(2026, 12, 31, tzinfo=timezone.utc)
    book.tend(object(), lambda symbol: [dict(pos)] if symbol == "XAUUSD" else [], view, moment)
    book.tend(object(), lambda symbol: [dict(pos, volume=0.5)] if symbol == "XAUUSD" else [], view, moment + timedelta(seconds=2))
    assert counts["partial"] == 1
    assert counts["close"] == 0


def test_zero_ticket_is_logged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    from zeus3.v19.signals_engine import note_placed

    sent = []
    monkeypatch.setattr("zeus3.v19.telegram_alert.announce", lambda payload: sent.append(payload))
    note_placed({"who": "manual", "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "BUY", "reason": "EARLY", "entry": 100, "stop": 98, "target": 104, "targets": [104], "ticket": 0, "order": "MARKET", "market": "BULLISH"})
    rows = [json.loads(raw) for raw in (tmp_path / "signal_live.jsonl").read_text().splitlines()]
    assert rows[-1]["event"] == "ZERO"
    assert "ticket 0" in rows[-1]["why"]
    assert sent and "Ticket 0" in sent[-1]["text"]
    assert not (tmp_path / "signal_tickets.json").exists() or "0" not in json.loads((tmp_path / "signal_tickets.json").read_text())


def test_real_send_functions_store_one_record_each(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    from zeus3.v19.signals_engine import mark_taken, note_placed

    mark_taken({"symbol": "XAUUSD", "chart": "UNFINISHED", "side": "SELL", "reason": "EARLY", "entry": 3550, "stop": 3554, "target": 3540, "targets": [3540, 3530], "ticket": 81, "lot": 0.1, "order": "LIMIT", "market": "BULLISH", "time": "2026-12-31 00:00:00", "who": "manual"})
    mark_taken({"symbol": "XAUUSD", "chart": "PULLBACK", "side": "BUY", "reason": "PULL", "entry": 3540, "stop": 3536, "target": 3552, "targets": [3552, 3564], "ticket": 82, "lot": 0.1, "order": "LIMIT", "market": "BULLISH", "time": "2026-12-31 00:00:00", "who": "manual"})
    mark_taken({"symbol": "NAS100", "chart": "SWEEP", "side": "SELL", "reason": "SWEEP", "entry": 20000, "stop": 20040, "target": 19920, "targets": [19960, 19920], "ticket": 83, "lot": 1, "order": "LIMIT", "market": "BEARISH", "time": "2026-12-31 00:00:00", "who": "machine"})
    mark_taken({"symbol": "EURUSD", "chart": "RESPONSIVE", "side": "BUY", "reason": "RESPONSIVE", "entry": 1.06, "stop": 1.058, "target": 1.064, "targets": [1.064, 1.068], "ticket": 84, "lot": 0.1, "order": "MARKET", "market": "RANGE", "time": "2026-12-31 00:00:00", "who": "manual"})
    mark_taken({"symbol": "XAUUSD", "chart": "UNFINISHED ADD", "side": "BUY", "reason": "UNFINISHED", "entry": 3542, "stop": 3538, "target": 3554, "targets": [3554, 3566], "ticket": 85, "lot": 0.05, "order": "LIMIT", "market": "BULLISH", "time": "2026-12-31 00:01:00", "who": "machine"})
    mark_taken({"symbol": "BTCUSD", "chart": "SCALP", "side": "BUY", "reason": "SCALP", "entry": 48000, "stop": 47900, "target": 48300, "targets": [48300], "ticket": 86, "lot": 0.1, "order": "MARKET", "market": "BULLISH", "time": "2026-12-31 00:01:00", "who": "machine"})
    note_placed({"who": "machine", "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "SELL", "reason": "EARLY", "entry": 3570, "stop": 3574, "target": 3558, "targets": [3558, 3546], "ticket": 87, "order": "MARKET", "note": "ZEUS PRIVATE", "owner": "private", "original_stop": 3574, "market": "BULLISH", "time": "2026-12-31 00:03:00"})
    note_placed({"who": "machine", "symbol": "XAUUSD", "chart": "SCALP", "side": "BUY", "reason": "SCALP", "entry": 3500, "stop": 3496, "target": 3512, "ticket": 88, "lot": 0.1, "order": "MARKET", "note": "ZEUS SCALP AUTO"})
    note_placed({"who": "manual", "symbol": "XAUUSD", "chart": "FAST", "side": "BUY", "reason": "FAST LOT", "entry": 3490, "stop": 3486, "target": 3502, "ticket": 89, "lot": 0.1, "order": "MARKET", "note": "ZEUS FAST LOT"})
    stored = json.loads((tmp_path / "signal_tickets.json").read_text())
    assert stored["81"]["owner"] == "manager" and stored["81"]["targets"] == [3540.0, 3530.0]
    assert stored["82"]["owner"] == "manager"
    assert stored["83"]["chart"] == "SWEEP" and stored["83"]["owner"] == "manager"
    assert stored["84"]["owner"] == "manager"
    assert stored["85"]["owner"] == "manager" and stored["85"]["chart"] == "UNFINISHED ADD"
    assert stored["86"]["owner"] == "manager"
    assert stored["87"]["owner"] == "private" and stored["87"]["note"] == "ZEUS PRIVATE"
    assert stored["88"]["owner"] == "manager"
    assert stored["89"]["owner"] == "manual"
    assert book.owns(stored["89"]) == "manual"


def test_outcomes_follow_after_the_ticket_closes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    monkeypatch.setattr(book, "OUTCOMES", tmp_path / "manager_outcomes.json")
    monkeypatch.setattr(book, "OUTCOME_LOG", tmp_path / "manager_outcomes.jsonl")
    report = book.simulate_outcomes()
    names = {(item["ticket"], item["alternative"], item["which"]) for item in report["finished"]}
    assert (501, "hold_tp1", "stop") in names
    assert (501, "half_0.5", "both") in names
    half = next(item for item in report["finished"] if item["alternative"] == "half_0.5")
    assert half["first"] == 0.5
    assert half["second"] == -1.0
    assert half["r"] == pytest.approx(-0.25, abs=0.01)
    again = book.outcome_report()
    assert len(again["finished"]) == len(report["finished"])


def test_legacy_manage_does_not_send() -> None:
    source = Path("/workspace/zeus_build/src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    protect = source[source.index("def _protect_quick"):source.index("def _broker_deals")]
    run = source[source.index("def _run_manage"):source.index("MAP_PAGE")]
    assert "_ticket_by_volume" not in protect
    assert "Nothing was sent" in protect
    assert "_ticket_by_volume" not in run
    assert "Nothing was sent" in run
    start = source.index("async function submitOrder")
    chunk = source[start:start + 1200]
    assert chunk.index("position_id") < chunk.index("order_id")
    assert "ticket 0" in chunk
    assert "ZEUS_MANAGER_MARK" in source
    assert 'return PAGE.replace("ZEUS_MANAGER_MARK", "ZEUS " + VERSION + " · MANAGER " + word)' in source


def test_manual_order_outside_the_rows_is_manual(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    from zeus3.v19.signals_engine import note_placed

    note_placed({"who": "manual", "symbol": "XAUUSD", "chart": "", "side": "BUY", "reason": "OWNER", "entry": 3500, "stop": 3496, "target": 3512, "ticket": 91, "order": "MARKET", "note": "OWNER ORDER"})
    stored = json.loads((tmp_path / "signal_tickets.json").read_text())["91"]
    assert stored["owner"] == "manual"
    assert book.owns(stored) == "manual"
    old = {"ticket": 92, "chart": "", "symbol": "XAUUSD", "side": "BUY"}
    assert book.owns(old) == "ignored"


def test_history_error_does_not_log_an_orphan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _paths(tmp_path, monkeypatch)
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "42": {"ticket": 42, "chart": "UNFINISHED", "owner": "manager", "symbol": "NAS100", "side": "SELL"}
    }))

    class Host:
        def history(self, _symbol: str) -> dict:
            raise RuntimeError("history down")

    book.tend(Host(), lambda _s: [], lambda _s: (1, 1.1, {"fresh": True}, {"state": "missing"}), datetime(2026, 12, 31, tzinfo=timezone.utc))
    text = (tmp_path / "manager_log.jsonl").read_text() if (tmp_path / "manager_log.jsonl").exists() else ""
    assert "ORPHAN" not in text


def test_fast_and_owner_order_prefer_the_position_id() -> None:
    page = Path("/workspace/zeus_build/src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    fast = page[page.index("async def signals_fast_lot"):page.index("async def signals_ticket")]
    assert '"ticket": payload.get("ticket")' in fast
    assert '"owner": "manual"' in fast
    send = page[page.index("def _fast_lot_send"):page.index("async def signals_fast_lot")]
    assert send.index("position_id") < send.index("order_id")
    web = Path("/workspace/zeus_build/src/zeus3/v19/web.py").read_text(encoding="utf-8")
    owner = web[web.index("async def owner_order_submit"):web.index("async def owner_manual_live_management")]
    assert owner.index('"position_id"') < owner.index('"order_id"')
    assert '"owner": "manual"' in owner


def test_part_owners_names_manual_orders() -> None:
    from zeus3.v19.part_owners import OWNERS

    manager = next(item for item in OWNERS if item["id"] == "manager")
    assert "manual" in manager["leaves"]
    assert "90%" in manager["owns"]
    assert "Half an R" not in manager["owns"]


def test_installer_refuses_the_same_folder_and_restores(tmp_path: Path) -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location("install_stage0", Path("/workspace/zeus_build/install_stage0.py"))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with pytest.raises(SystemExit):
        mod.install(tmp_path, tmp_path)
    source = Path("/workspace/zeus_build")
    dest = tmp_path / "zeus"
    dest.mkdir()
    (dest / "src/zeus3/v19").mkdir(parents=True)
    old = dest / "src/zeus3/v19/manager_book.py"
    old.write_text('MANAGER_MODE = "live"\nVERSION = "old"\n', encoding="utf-8")
    mod.install(dest, source)
    text = (dest / "src/zeus3/v19/manager_book.py").read_text(encoding="utf-8")
    assert 'MANAGER_MODE = "shadow"' in text
    assert "2026.12.31-stage9" in text
    backup = mod.rollback(dest)
    assert backup.is_dir()
    restored = (dest / "src/zeus3/v19/manager_book.py").read_text(encoding="utf-8")
    assert 'MANAGER_MODE = "live"' in restored



