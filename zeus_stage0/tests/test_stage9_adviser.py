"""Stage 9. The adviser gates the autos. A click is not gated. The manager switch defaults off."""

from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from zeus3.v19.adviser import advise, auto_block, day_line
from zeus3.v19.manager_book import MANAGER_MODE, VERSION, decide, manager_mode, set_manager_mode
from zeus3.v19.signals_engine import AUTO_STOP, PAIRS, choose_swing_stop, swing_stop_after_hit


def _stub_aiohttp() -> None:
    if "aiohttp" in sys.modules:
        return
    web = types.ModuleType("aiohttp.web")
    web.Response = object
    web.Request = object
    web.StreamResponse = object
    web.Application = object
    web.middleware = lambda fn: fn
    web.json_response = lambda *args, **kwargs: None
    aio = types.ModuleType("aiohttp")
    aio.web = web
    aio.WSMsgType = type("WSMsgType", (), {"TEXT": 1, "ERROR": 2, "CLOSE": 8})
    sys.modules["aiohttp"] = aio
    sys.modules["aiohttp.web"] = web


_stub_aiohttp()

from zeus3.v19 import manager_book as book
from zeus3.v19 import signals_page as page
from zeus3.v19.desk_rules import USER_SWITCH, swing_is_done


NOW = datetime(2026, 12, 31, 12, 0, tzinfo=timezone.utc)


def _bars(direction: str, step_minutes: int) -> list[dict]:
    """Two confirmed highs and two confirmed lows. The last bar is fresh."""
    if direction == "up":
        # Lows 100 then 102, highs 110 then 115. Plains sit between so they are not swings.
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


def _up_down_checked() -> None:
    from zeus3.v19.signals_engine import _trend, swings

    assert _trend(swings(_bars("up", 15)[:-1])) == "UP"
    assert _trend(swings(_bars("down", 15)[:-1])) == "DOWN"


def test_fast_day_filter_and_slow_us30() -> None:
    _up_down_checked()
    gold = {"M5": _bars("up", 5), "M15": _bars("down", 15), "M1": _bars("up", 1)}
    reading = advise("XAUUSD", gold, NOW)
    assert reading["speed"] == "fast"
    assert reading["side"] == "up"
    assert reading["day"] == "down"
    assert day_line(reading, "BUY") == "against the day. Market still in a sell"
    blocked = auto_block(
        "XAUUSD",
        "BUY",
        {"chart": "SCALP"},
        {
            "matched": True,
            "book_missing": False,
            "flow": {"stepping": "BUYERS"},
            "spread": 0.1,
            "brief": {"lines": {"outlook": "The M15 swing is up."}},
            "adviser": reading,
        },
        100,
        98,
        NOW,
    )
    assert blocked is None
    slow = {"M5": _bars("up", 5), "M15": _bars("down", 15), "M1": _bars("up", 1)}
    dow = advise("US30", slow, NOW)
    assert dow["speed"] == "slow"
    assert dow["side"] == "down"
    assert dow["day"] is None
    assert "US30" in PAIRS
    allowed = auto_block(
        "US30",
        "SELL",
        {"chart": "SWING", "side": "SELL"},
        {
            "matched": True,
            "book_missing": False,
            "flow": {"stepping": "SELLERS"},
            "spread": 1.0,
            "brief": {"lines": {"outlook": "The M15 swing is down."}},
            "bars": slow,
        },
        100,
        110,
        NOW,
    )
    assert allowed is None


def test_unknown_adviser_is_written_and_still_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    Path("private_book.json").write_text(json.dumps({"symbol_rows": {"XAUUSD": ["UNFINISHED"]}}), encoding="utf-8")
    Path("row_switches.txt").write_text("unfinished=on\nsweep=off\npullback=off\textreme=off\n", encoding="utf-8")
    host = _Host(88111)
    cfg: dict = {"log": []}
    page._switch_send(host, cfg, {
        "broker": "XAUUSD",
        "matched": True,
        "book_missing": False,
        "spread": 0.2,
        "flow": {"stepping": "BUYERS"},
        "brief": {"lines": {"outlook": "The M15 swing is up."}},
        "adviser": {"speed": "fast", "side": "unknown", "day": "unknown"},
    }, "XAUUSD", "UNFINISHED", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    assert len(host.runtime.calls) == 1
    assert host.runtime.calls[0][1]["requested_risk_pct"] == 1.0
    assert any("day unknown" in line for line in cfg["log"]) or any(
        "day unknown" in str(row.get("note") or "") or str(row.get("day_line") or "") == "day unknown"
        for row in [json.loads(line) for line in (tmp_path / "signal_live.jsonl").read_text(encoding="utf-8").splitlines()]
    )


def test_book_spread_and_quiet_do_not_auto_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    Path("private_book.json").write_text(json.dumps({"symbol_rows": {"XAUUSD": ["SCALP"]}}), encoding="utf-8")
    host = _Host(88130)
    cfg: dict = {"log": []}
    base = {
        "broker": "XAUUSD",
        "matched": True,
        "spread": 0.2,
        "flow": {"stepping": "BUYERS"},
        "brief": {"lines": {"outlook": "The M15 swing is up."}},
        "adviser": {"speed": "fast", "side": "up", "day": "up"},
    }
    missing = dict(base)
    missing["book_missing"] = True
    page._switch_send(host, cfg, missing, "XAUUSD", "SCALP", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    assert host.runtime.calls == []
    quiet_row = auto_block("XAUUSD", "BUY", {"chart": "SCALP"}, {"matched": True, "flow": {"stepping": "QUIET"}, "spread": 0.2}, None, None)
    assert quiet_row == "Advice. No one is hitting."
    quiet = dict(base)
    quiet["book_missing"] = False
    quiet["flow"] = {"stepping": "QUIET"}
    page._switch_send(host, cfg, quiet, "XAUUSD", "SCALP", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    assert len(host.runtime.calls) == 1
    wide = dict(base)
    wide["book_missing"] = False
    wide["spread"] = 5.0
    page._switch_send(host, cfg, wide, "XAUUSD", "SCALP", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    assert len(host.runtime.calls) == 1
    text = "\n".join(cfg["log"])
    assert "Advice. No book." in text
    assert "Advice. The spread is wider than the stop." in text
    unknown = dict(base)
    unknown["book_missing"] = False
    unknown["brief"] = {"lines": {"outlook": ""}}
    unknown["adviser"] = {"speed": "fast", "side": "unknown", "day": "unknown"}
    page._switch_send(host, cfg, unknown, "XAUUSD", "SCALP", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    against = dict(base)
    against["book_missing"] = False
    against["brief"] = {"lines": {"outlook": "The M15 swing is down."}}
    against["adviser"] = {"speed": "fast", "side": "up", "day": "down"}
    page._switch_send(host, cfg, against, "XAUUSD", "SCALP", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    assert len(host.runtime.calls) == 3
    text = "\n".join(cfg["log"])
    assert "Advice. The brief is unknown." not in text
    assert "Advice. The brief is against the side." not in text
    assert day_line({"speed": "fast", "side": "unknown", "day": "unknown"}, "BUY") == "day unknown"
    assert day_line({"speed": "fast", "side": "up", "day": "down"}, "BUY") == "against the day. Market still in a sell"
    sent = [json.loads(line) for line in (tmp_path / "signal_live.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(row.get("day_line") == "with the day" for row in sent)


def test_a_missing_symbol_does_not_raise_or_send() -> None:
    class Quote:
        bid = 0
        ask = 0

    class Market:
        def quote(self, symbol: str) -> Quote:
            return Quote()

        def refresh_quote(self, symbol: str) -> Quote:
            return Quote()

    class Projection:
        market_data = Market()

    class Runtime:
        projection = Projection()
        worker = None

        def execute_owner_order_clean(self, **kwargs):
            raise AssertionError("a missing symbol must not send")

    class Host:
        runtime = Runtime()

    missed = page._payload("US30", "M5", Host(), False)
    assert missed["matched"] is False
    assert missed["flow"]["stepping"] == ""
    assert "US30" in missed["feed"]["line"]
    assert "US30.cash" in missed["feed"]["line"]
    other = page._payload("XAUUSD", "M5", Host(), False)
    assert other["matched"] is False
    assert "XAUUSD" in other["feed"]["line"]


def test_swing_switch_horizon_and_finished(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert "SWING" in USER_SWITCH
    text = Path("/workspace/zeus_build/src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    assert '["US30","US30"]' in text
    assert 'r.chart!=="SWING"' not in text
    assert '["SWING","Swing"]' in text
    Path("private_book.json").write_text(json.dumps({"symbol_rows": {"XAUUSD": ["SWING"]}}), encoding="utf-8")
    host = _Host(88021)
    cfg: dict = {"log": []}
    desk = {
        "broker": "XAUUSD",
        "matched": True,
        "book_missing": False,
        "spread": 0.2,
        "quote": {"bid": 100.0, "ask": 100.2},
        "flow": {"stepping": "BUYERS"},
        "brief": {"lines": {"outlook": "The M15 swing is up."}},
        "adviser": {"speed": "fast", "side": "up", "day": "up"},
        "rows": [{"chart": "SWING", "side": "BUY", "level": 110.0, "entry": 100.0, "stop": 98.0}],
    }
    page._switch_send(host, cfg, desk, "XAUUSD", "SWING", "BUY", "MARKET", None, 98.0, 112.0, 1.0)
    assert host.runtime.calls[0][1]["horizon_lane"] == "SWING"
    sent = [json.loads(line) for line in (tmp_path / "signal_live.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len([row for row in sent if row.get("event") == "SENT"]) == 1
    assert sent[-1]["auto"] is True
    assert sent[-1]["chart"] == "SWING"
    from zeus3.v19.signals_engine import note_swing_finished

    note_swing_finished("XAUUSD", "BUY", 110.0)
    assert swing_is_done("XAUUSD", {"chart": "SWING", "side": "BUY", "level": 110.0})
    host.runtime.calls.clear()
    page._switch_send(host, cfg, desk, "XAUUSD", "SWING", "BUY", "MARKET", None, 98.0, 112.0, 1.0)
    assert host.runtime.calls == []


def test_structure_is_not_cut_by_thirty_seconds_and_a_fail_banks() -> None:
    held = decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "UNFINISHED", "BULLISH", 30, 0.2, False, None, False, 90)
    assert held["action"] == "leave"
    fast = decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "RESPONSIVE", "BULLISH", 30, 0.2, False, None, False, 90)
    assert fast["action"] == "bank"
    banked = decide("BUY", 100, 90, [130, 160], 105, 105, "defend", "BUYERS", "SWING", "BULLISH", 0, 0.2, False, None, False, 90, structure_fail=True)
    assert banked["action"] == "bank"
    early = decide("BUY", 100, 90, [130, 160], 102, 102, "defend", "BUYERS", "PULLBACK", "BULLISH", 30, 0.2, False, None, False, 90, adviser_with=False)
    assert early["action"] == "leave"
    stopped = decide("BUY", 100, 98, [110], 97, 97.1, "defend", "BUYERS", "INTERDAY", "BULLISH", 0, 0.1, False, None, False, 98)
    assert stopped["action"] == "leave"
    assert "Full loss" in stopped["why"]


def test_a_tight_stop_does_not_fall_back() -> None:
    chosen = choose_swing_stop("BUY", 100, 95, 97, 1)
    assert chosen == 99
    assert swing_stop_after_hit(chosen, 95, True) == 99
    from zeus3.v19.desk_rules import stop_is_wider

    assert stop_is_wider("BUY", 100, chosen, 95) is True


def test_manager_switch_defaults_off_and_live_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(book, "LOG", tmp_path / "manager_log.jsonl")
    monkeypatch.setattr(book, "STATE", tmp_path / "manager_state.json")
    monkeypatch.setattr(book, "TREND", tmp_path / "manager_trend.json")
    monkeypatch.setattr(book, "SHADOW", tmp_path / "manager_shadow.jsonl")
    monkeypatch.setattr(book, "MODE_FILE", tmp_path / "manager_mode.txt")
    assert manager_mode() == "off"
    assert VERSION == "2026.12.31-stage9"
    assert MANAGER_MODE == "shadow"
    assert page.render_signals_page().count("ZEUS 2026.12.31-stage9 · MANAGER off") == 1
    (tmp_path / "signal_tickets.json").write_text(json.dumps({
        "44": {
            "ticket": 44, "symbol": "XAUUSD", "chart": "RESPONSIVE", "owner": "manager", "side": "BUY",
            "entry": 100, "stop": 90, "original_stop": 90, "targets": [110], "reason": "SCALP", "who": "machine",
        }
    }), encoding="utf-8")
    book.publish_trend("XAUUSD", "BULLISH", "2026-12-31 00:00:00")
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
    pos = {"ticket": 44, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 90}

    def positions(symbol: str) -> list[dict]:
        return [pos] if symbol == "XAUUSD" else []

    def view(_symbol: str):
        return 109, 109.2, {"fresh": True, "delta_60s": 12}, {"state": "defend", "hit": "BUYERS", "thin": False}

    book.tend(object(), positions, view, moment)
    assert called["n"] == 0
    line = json.loads((tmp_path / "manager_log.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert "Shadow. Nothing sent." in line["did"]
    assert line["action"] == "bank"
    set_manager_mode(True)
    assert manager_mode() == "live"
    book.STATE.write_text("{}", encoding="utf-8")
    book.tend(object(), positions, view, moment + timedelta(seconds=5))
    assert called["n"] == 1
    (tmp_path / "manager_mode.txt").unlink()
    assert manager_mode() == "off"


def test_manual_click_still_sends_when_the_adviser_is_against() -> None:
    calls: list[dict] = []

    class Runtime:
        def execute_owner_order_clean(self, **kwargs):
            calls.append(kwargs)
            return {"submitted": True, "execution": {"position_id": 7, "broker_result": {"position_id": 7}}}

    class App:
        runtime = Runtime()

    class Request:
        def __init__(self, body: dict) -> None:
            self.body = body

        async def json(self) -> dict:
            return self.body

    body = {
        "owner_approved": True,
        "symbol": "XAUUSD",
        "order_type": "MARKET_BUY",
        "stop": 98,
        "targets": [104],
        "requested_risk_pct": 1,
        "matched": True,
        "adviser": {"speed": "fast", "side": "down", "day": "down"},
        "brief": {"lines": {"outlook": "The M15 swing is down."}},
        "book_missing": True,
        "flow": {"stepping": "QUIET"},
        "spread": 50,
    }
    from zeus3.v19 import web as webmod
    from zeus3.v19.web import V19WebApp

    webmod.web.json_response = lambda payload=None, status=200, **kwargs: payload
    asyncio.run(V19WebApp.owner_order_submit(App(), Request(body)))
    assert calls and calls[0]["order_type"] == "MARKET_BUY"
    calls.clear()
    blocked = dict(body)
    blocked["matched"] = False
    out = asyncio.run(_submit(App(), Request(blocked)))
    assert calls == []
    assert out["submitted"] is False


async def _submit(app: object, request: object):
    from zeus3.v19.web import V19WebApp

    return await V19WebApp.owner_order_submit(app, request)


class _Broker:
    def __init__(self, ticket: int = 88021) -> None:
        self.ticket = ticket
        self.calls: list[tuple[str, dict]] = []

    def execute_owner_order_clean(self, **kwargs):
        self.calls.append(("clean", kwargs))
        return {"submitted": True, "execution": {"position_id": self.ticket, "volume": 0.1}}


class _Host:
    def __init__(self, ticket: int = 88021) -> None:
        self.runtime = _Broker(ticket)


def test_weekly_report_groups_closed_trades(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    from zeus3.v19.manager_book import shadow_report, weekly_report

    lines = [
        {"event": "SENT", "r": 5},
        {"event": "CLOSED", "fill": False, "order": "cancelled", "r": 1},
        {
            "event": "CLOSED", "order": "target", "fill": True, "r": 2,
            "entry": 100, "stop": 90, "target": 120,
            "day_line": "with the day", "book_play": "hold", "favor_r": 1.2, "targets_hit": ["TP1"],
        },
        {
            "event": "CLOSED", "order": "stop", "fill": True, "r": -1,
            "entry": 100, "stop": 90, "target": 140,
            "day_line": "against the day. Market still in a sell", "book_play": "break", "favor_r": 0.2,
        },
        {
            "event": "CLOSED", "order": "stop", "fill": True, "r": -1,
            "entry": 100, "original_stop": 90, "target": 130, "day_line": "day unknown", "favor_r": 0,
        },
    ]
    keys = {(row["book"], row["alignment"], row["distance"]): row for row in weekly_report(lines)["groups"]}
    assert keys[("hold", "with", "1.5 to 2.5R")]["n"] == 1
    assert keys[("hold", "with", "1.5 to 2.5R")]["average_r"] == 2
    assert keys[("hold", "with", "1.5 to 2.5R")]["reached_1r"] == 1
    assert keys[("break", "against", "over 2.5R")]["reached_1r"] == 0
    assert keys[("quiet", "unknown", "over 2.5R")]["n"] == 1
    assert "weekly" in shadow_report([])


def test_two_stops_finish_the_level(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    Path("private_book.json").write_text(json.dumps({"symbol_rows": {"XAUUSD": ["UNFINISHED"]}}), encoding="utf-8")
    Path("signal_live.jsonl").write_text(
        "\n".join(
            json.dumps({"event": "CLOSED", "order": "stop", "fill": True, "symbol": "XAUUSD", "entry": 100.0, "r": -1})
            for _ in range(2)
        )
        + "\n",
        encoding="utf-8",
    )
    host = _Host(88112)
    cfg: dict = {"log": []}
    page._switch_send(
        host, cfg,
        {"broker": "XAUUSD", "matched": True, "book_missing": False, "spread": 0.2, "flow": {"stepping": "BUYERS"}, "adviser": {"speed": "fast", "side": "up", "day": "up"}},
        "XAUUSD", "UNFINISHED", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0,
    )
    assert host.runtime.calls == []
    assert any("That level is done." in line for line in cfg["log"])


def test_risk_numbers_and_desk_auto_stay() -> None:
    assert AUTO_STOP["XAUUSD"] == (2.0, 8.0)
    assert AUTO_STOP["US30"] == (20.0, 80.0)
    assert page._auto_choose([{"chart": "SWING", "button": True}]) is None
    assert page._auto_default()["armed"] is False


def test_swing_zones_are_built_before_the_row() -> None:
    from zeus3.v19.signals_engine import build_rows

    for symbol in PAIRS:
        rows = build_rows(symbol, {}, None, 0.2, {"levels": []}, 100.0, 100.2)
        assert any(row.get("chart") == "SWING" for row in rows)


def test_a_confirmed_break_plans_a_market() -> None:
    quote = {"quote": {"bid": 100.0, "ask": 100.2}}
    row = {
        "side": "BUY", "entry": 99.0, "stop": 97.0, "risk_stop": 97.0,
        "target": 104.0, "targets": [104.0], "button": True,
        "order_mode": "MARKET", "book_play": "break",
    }
    assert page._switch_plan("XAUUSD", quote, "UNFINISHED", row) == ("MARKET", None)
    sweep = dict(row, chart="SWEEP", sweep_live="ready", sweep_place=False, entry=100.0, limit_entry=100.0)
    assert page._switch_plan("XAUUSD", quote, "SWEEP", sweep) == ("MARKET", None)
    fade = dict(row, order_mode="LIMIT", book_play="hold")
    assert page._switch_plan("XAUUSD", quote, "UNFINISHED", fade) == ("LIMIT", 99.0)


def test_a_confirmed_sweep_break_sends_a_market(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    Path("private_book.json").write_text(json.dumps({"symbol_rows": {"XAUUSD": ["SWEEP"]}}), encoding="utf-8")
    host = _Host(88114)
    cfg: dict = {"log": []}
    row = {
        "chart": "SWEEP", "side": "BUY", "entry": 100.0, "limit_entry": 100.0, "stop": 98.0, "risk_stop": 98.0,
        "target": 104.0, "targets": [104.0], "button": True, "sweep_live": "ready", "sweep_place": False,
        "order_mode": "MARKET", "book_play": "break", "zone": 100.0, "wick": 100.4,
        "level": "15-MINUTE LOW",
    }
    page._sweep_switch(
        host, cfg, "XAUUSD",
        {"broker": "XAUUSD", "matched": True, "book_missing": False, "spread": 0.2, "rows": [row], "positions": [], "flow": {"stepping": "BUYERS"}, "adviser": {"speed": "fast", "side": "up", "day": "up"}},
        row, None, [], 100.0, 100.2, 0.2, "Gold", 1.0, "1%",
    )
    assert host.runtime.calls
    assert host.runtime.calls[0][1]["order_type"] == "MARKET_BUY"
    assert host.runtime.calls[0][1]["requested_risk_pct"] == 1.0


def test_an_unread_book_is_not_a_trade() -> None:
    from zeus3.v19.desk_rules import _shape_book_rows

    row = {"chart": "UNFINISHED", "side": "BUY", "entry": 100.0, "stop": 98.0, "button": True, "tradeable": True, "chase_early": True, "note": ""}
    _shape_book_rows("XAUUSD", [row], {}, 100.0, 100.2)
    assert row["button"] is False
    assert row["chase_early"] is False
    assert "Neither is clear" in row["note"]
    assert page._switch_plan("XAUUSD", {"quote": {"bid": 100.0, "ask": 100.2}}, "UNFINISHED", row) is None


def test_extreme_target_is_the_near_zone_not_the_far_one() -> None:
    from zeus3.v19.desk_rules import _shape_book_rows

    row = {
        "chart": "EXTREME", "side": "BUY", "entry": 100.0, "stop": 98.0, "level": 100.0,
        "button": True, "tradeable": True, "note": "",
    }
    book = {"absorption": True, "delta_60s": 20, "swing_highs": [101.0, 106.0]}
    _shape_book_rows("XAUUSD", [row], book, 100.0, 100.2)
    assert row["target"] == 101.0
    assert row["order_mode"] == "LIMIT"
    assert row["book_play"] == "hold"
    quote = {"quote": {"bid": 100.0, "ask": 100.2}}
    assert page._switch_plan("XAUUSD", quote, "EXTREME", row) == ("LIMIT", 100.0)


def test_a_sweep_with_no_book_play_uses_the_hold_exit() -> None:
    under = decide("BUY", 100, 90, [130, 160], 105, 105, "against", "SELLERS", "SWEEP", "BULLISH", 30, 0.2, False, None, False, 90)
    assert under["action"] == "leave"
    assert "hold" in under["why"].lower()
    assert "last target" not in under["why"].lower()
    at = decide("BUY", 100, 90, [130, 160], 110, 110, "defend", "BUYERS", "SWEEP", "BULLISH", 0, 0.2, False, None, False, 90)
    assert at["action"] == "part"
    assert at["partial"] == 50
    broken = decide("BUY", 100, 90, [130], 130, 130, "defend", "BUYERS", "SWEEP", "BULLISH", 0, 0.2, False, None, False, 90, play="break")
    assert broken["action"] == "bank"
    assert "next zone" in broken["why"].lower()


def test_the_same_sweep_zone_is_done_when_the_label_is_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    Path("private_book.json").write_text(json.dumps({"symbol_rows": {"XAUUSD": ["SWEEP"]}}), encoding="utf-8")
    lines = []
    for entry in (101.5, 102.2):
        lines.append(json.dumps({
            "event": "CLOSED", "order": "stop", "fill": True, "symbol": "XAUUSD",
            "entry": entry, "zone": 100.0, "wick": entry, "level": "15-MINUTE HIGH",
        }))
    Path("signal_live.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    host = _Host(88113)
    cfg: dict = {"log": []}
    desk = {
        "broker": "XAUUSD", "matched": True, "book_missing": False, "spread": 0.2,
        "flow": {"stepping": "BUYERS"},
        "adviser": {"speed": "fast", "side": "up", "day": "up"},
        "rows": [{
            "chart": "SWEEP", "side": "BUY", "level": "15-MINUTE HIGH",
            "entry": 100.0, "zone": 100.0, "wick": 100.8, "limit_entry": 100.8,
            "stop": 98.0, "target": 104.0,
        }],
    }
    page._switch_send(host, cfg, desk, "XAUUSD", "SWEEP", "BUY", "MARKET", 100.8, 98.0, 104.0, 1.0)
    assert host.runtime.calls == []
    assert any("That level is done." in line for line in cfg["log"])


def test_a_hand_click_uses_the_same_two_stop_cap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    lines = []
    for _ in range(2):
        lines.append(json.dumps({
            "event": "CLOSED", "order": "stop", "fill": True, "symbol": "XAUUSD",
            "zone": 100.0, "level": "15-MINUTE LOW",
        }))
    (tmp_path / "signal_live.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert page._hand_level_done("XAUUSD", {"signal_entry": 100.0, "level": "15-MINUTE LOW"}) is True
    assert page._hand_level_done("XAUUSD", {"stop": 98.0}) is False
    text = Path(__file__).resolve().parents[1].joinpath("src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    click = text.split("async function trade")[1].split("async function fastSend")[0]
    assert "signal_entry:entryPx" in click
    web = Path(__file__).resolve().parents[1].joinpath("src/zeus3/v19/web.py").read_text(encoding="utf-8")
    assert "_hand_level_done" in web


def test_a_pullback_click_does_not_go_through_the_mover() -> None:
    text = Path(__file__).resolve().parents[1].joinpath("src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    middle = text.split("async function pullTick")[1].split("async function runPull")[0]
    assert 'if(chartName==="PULLBACK"&&mode==="LIMIT")' not in text
    assert "the limit moves to" not in middle

