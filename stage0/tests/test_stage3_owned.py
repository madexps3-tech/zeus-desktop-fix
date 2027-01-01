"""Stage 3. No other path moves a ticket the manager owns. Shadow stays shadow."""

from __future__ import annotations

import asyncio
import json
import sys
import types
from datetime import datetime, timezone
from pathlib import Path

import pytest


def _stub_aiohttp() -> None:
    if "aiohttp" in sys.modules and hasattr(sys.modules["aiohttp"], "web"):
        return
    web = types.ModuleType("aiohttp.web")
    web.Response = object
    web.Request = object
    web.json_response = lambda payload=None, status=200: payload
    aio = types.ModuleType("aiohttp")
    aio.web = web
    sys.modules["aiohttp"] = aio
    sys.modules["aiohttp.web"] = web


_stub_aiohttp()

from zeus3.v19 import signals_page as page
from zeus3.v19.desk_rules import manager_owns_ticket, note_owned, refuse_wider, stop_is_wider
from zeus3.v19.manager_book import MANAGER_MODE, other_modifiers
from zeus3.v19.trailing_runtime import V19TrailingManager


OWNED = "Advice. The manager owns this ticket. Nothing was sent."
WIDER = "Refused. The stop would be wider. Nothing was sent."


def _live(tmp: Path) -> list[dict]:
    path = tmp / "signal_live.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _store(tmp: Path, rows: dict) -> None:
    (tmp / "signal_tickets.json").write_text(json.dumps(rows), encoding="utf-8")


class _Link:
    calls: list[tuple] = []

    def __init__(self, host: object) -> None:
        self.host = host
        self.last_error = ""

    def modify(self, ticket: int, price: float, stop: float, target: float) -> bool:
        self.calls.append(("modify", int(ticket), float(stop)))
        return True

    def aim(self, ticket: int, stop: float, target: float) -> bool:
        self.calls.append(("aim", int(ticket), float(stop)))
        return True

    def close_ticket(self, ticket: int, row: dict) -> bool:
        self.calls.append(("close", int(ticket)))
        return True


def _use_link(monkeypatch: pytest.MonkeyPatch) -> None:
    _Link.calls = []
    monkeypatch.setattr("zeus3.v19.private_book._HostBook", _Link)


def test_restop_and_scratch_skip_a_manager_ticket_and_still_act_on_a_manual_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _use_link(monkeypatch)
    monkeypatch.setattr(page, "_positions", lambda host, symbol: [])
    _store(tmp_path, {
        "10": {"ticket": 10, "symbol": "XAUUSD", "chart": "SWEEP", "owner": "manager", "side": "BUY"},
        "11": {"ticket": 11, "symbol": "XAUUSD", "chart": "FAST", "owner": "manual", "side": "BUY"},
        "12": {"ticket": 12, "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "BUY"},
    })
    assert manager_owns_ticket(10) is True
    assert manager_owns_ticket(12) is True
    assert manager_owns_ticket(11) is False
    assert manager_owns_ticket(99) is False

    assert page._sweep_restop(object(), {"ticket": 10, "symbol": "XAUUSD", "side": "BUY", "entry": 100, "stop": 98}, 99, 110) is False
    assert page._sweep_restop(object(), {"ticket": 12, "symbol": "XAUUSD", "side": "BUY", "entry": 100, "stop": 98}, 99, 110) is False
    assert page._sweep_restop(object(), {"ticket": 11, "symbol": "XAUUSD", "side": "BUY", "entry": 100, "stop": 98}, 99, 110) is True
    page._sweep_scratch_fill(object(), {"log": []}, {"positions": [
        {"working": "position", "side": "BUY", "price_open": 100, "ticket": 10},
        {"working": "position", "side": "BUY", "price_open": 100, "ticket": 11},
    ]}, "XAUUSD", {"side": "BUY", "entry": 100}, "GOLD")
    page._sweep_restop(object(), {"ticket": 10, "symbol": "XAUUSD", "side": "BUY", "entry": 100, "stop": 98}, 99, 110)
    kinds = [name for name, *_rest in _Link.calls]
    assert "modify" not in [name for name, ticket, *_rest in _Link.calls if ticket == 10]
    assert ("modify", 11, 99.0) in _Link.calls
    assert ("close", 11) in _Link.calls
    assert ("close", 10) not in _Link.calls
    notes = [row for row in _live(tmp_path) if row.get("note") == OWNED]
    assert {row["ticket"] for row in notes} >= {10, 12}
    assert len([row for row in notes if row["ticket"] == 10 and row["reason"] == "sweep_restop"]) == 1
    assert any(row["reason"] == "sweep_scratch" and row["ticket"] == 10 for row in notes)


def test_a_wider_stop_is_refused_on_every_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert stop_is_wider("BUY", 100, 98, 90) is True
    assert stop_is_wider("BUY", 100, 98, 99) is False
    assert stop_is_wider("SELL", 100, 102, 106) is True
    assert stop_is_wider("SELL", 100, 102, 101) is False
    assert stop_is_wider("BUY", 100, 0, 90) is False

    _use_link(monkeypatch)
    monkeypatch.setattr(page, "_positions", lambda host, symbol: [])
    _store(tmp_path, {"11": {"ticket": 11, "chart": "FAST", "owner": "manual", "side": "BUY"}})
    assert page._sweep_restop(object(), {"ticket": 11, "symbol": "XAUUSD", "side": "BUY", "entry": 100, "stop": 98}, 90, 110) is False
    assert _Link.calls == []
    assert _live(tmp_path)[-1]["note"] == WIDER

    sent: list[dict] = []

    class _Pos:
        symbol = "XAUUSD"
        volume = 1.0
        price_open = 100.0
        sl = 98.0
        tp = 110.0
        type = 0

    class _Info:
        point = 0.01
        volume_step = 0.01
        volume_min = 0.01

    class _Tick:
        bid = 101.0
        ask = 101.2

    class _MT5:
        TRADE_ACTION_SLTP = 6
        TRADE_ACTION_DEAL = 1
        TRADE_RETCODE_DONE = 10009

        def positions_get(self, ticket: int):
            return [_Pos()]

        def symbol_select(self, *args, **kwargs):
            return True

        def symbol_info(self, symbol: str):
            return _Info()

        def symbol_info_tick(self, symbol: str):
            return _Tick()

        def order_send(self, request: dict):
            sent.append(request)
            return types.SimpleNamespace(retcode=10009, comment="ok")

    monkeypatch.setattr(page, "_execution_mt5", lambda host: _MT5())
    refused = page._manage_live(object(), 11, "MODIFY_POSITION", None, 90, None)
    assert refused["broker_writes"] == 0
    assert refused["management"]["reason"] == WIDER
    assert sent == []
    allowed = page._manage_live(object(), 11, "MODIFY_POSITION", None, 99, None)
    assert allowed["management"]["ok"] is True
    assert sent and sent[0]["sl"] == 99

    import zeus3.v19.manager_book as book

    class Link:
        def __init__(self, host: object) -> None:
            self.last_error = ""
            self.aims: list[float] = []

        def partial(self, ticket: int, row: dict, percent: float) -> bool:
            return True

        def aim(self, ticket: int, stop: float, target: float) -> bool:
            self.aims.append(stop)
            return True

        def close_ticket(self, ticket: int, row: dict) -> bool:
            return True

        def read_volume(self, ticket: int) -> float:
            return 1.0

    holder: dict = {}

    class Tracking(Link):
        def __init__(self, host: object) -> None:
            super().__init__(host)
            holder["link"] = self

    monkeypatch.setattr(book, "MANAGER_MODE", "live")
    monkeypatch.setattr(book, "decide", lambda *args, **kwargs: {
        "action": "part", "why": "test", "partial": 50, "stop": 90, "target": 110, "r": 1, "way": 1, "trend": "with",
    })
    monkeypatch.setattr("zeus3.v19.private_book._HostBook", Tracking)
    _store(tmp_path, {
        "11": {"ticket": 11, "symbol": "XAUUSD", "chart": "UNFINISHED", "owner": "manager", "side": "BUY", "entry": 100, "stop": 98, "original_stop": 98, "targets": [110]},
    })
    book.publish_trend("XAUUSD", "BULLISH", "2026-12-31 00:00:00")
    pos = {"ticket": 11, "working": "position", "side": "BUY", "price_open": 100, "stop_loss": 98, "volume": 1.0, "volume_step": 0.01, "volume_min": 0.01}
    book.tend(object(), lambda symbol: [pos] if symbol == "XAUUSD" else [], lambda _s: (101, 101.2, {}, {"state": "defend", "hit": "BUYERS", "thin": True}), datetime(2026, 12, 31, tzinfo=timezone.utc))
    assert holder["link"].aims == []
    logged = (tmp_path / "manager_log.jsonl").read_text(encoding="utf-8")
    assert WIDER in logged


def test_extreme_and_leave_and_trail_are_advice_on_a_manager_ticket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _store(tmp_path, {
        "10": {"ticket": 10, "symbol": "XAUUSD", "chart": "EXTREME", "owner": "manager", "side": "BUY"},
        "11": {"ticket": 11, "symbol": "XAUUSD", "chart": "", "owner": "manual", "side": "BUY"},
    })
    calls: list[int] = []
    monkeypatch.setattr(page, "_ticket_by_volume", lambda *args, **kwargs: calls.append(args[1]) or {"management": {"ok": True}})
    monkeypatch.setattr(page, "_broker_quote", lambda host, symbol: (102.0, 102.2))
    monkeypatch.setattr("zeus3.v19.private_book.extreme_buffer_stop", lambda *args, **kwargs: 100.2)
    (tmp_path / "extreme_guards.json").write_text(json.dumps([{
        "symbol": "XAUUSD", "side": "BUY", "entry": 100, "stop": 98,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), "done": False,
    }]), encoding="utf-8")
    positions = [
        {"symbol": "XAUUSD", "side": "BUY", "stop_loss": 98, "price_open": 100, "ticket": 10},
        {"symbol": "XAUUSD", "side": "BUY", "stop_loss": 98, "price_open": 100, "ticket": 11},
    ]
    page.protect_extreme_tickets(object(), positions)
    page.protect_extreme_tickets(object(), positions)
    assert calls == [11]
    owned = [row for row in _live(tmp_path) if row.get("note") == OWNED and row.get("reason") == "extreme"]
    assert len(owned) == 1 and owned[0]["ticket"] == 10

    blocked = page._owned_block(10, "PARTIAL", "LEAVE TRAIL")
    assert blocked is not None and blocked["broker_writes"] == 0
    assert blocked["management"]["reason"] == OWNED
    assert page._owned_block(10, "PARTIAL", "LEAVE TRAIL")["management"]["reason"] == OWNED
    assert len([row for row in _live(tmp_path) if row.get("reason") == "leave_trail"]) == 1
    assert page._owned_block(11, "CLOSE", "LEAVE TRAIL") is None
    assert page._owned_block(10, "CLOSE", "SIGNALS PAGE") is None
    assert page._owned_block(10, "MODIFY_LIMIT", "SWEEP")["broker_writes"] == 0
    source = Path("/workspace/zeus_build/src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    trail = source[source.index("async function leaveTick"):source.index("async function trade")]
    assert "LEAVE TRAIL" in source[source.index("async function leaveModify"):source.index("async function leaveTick")]
    assert trail.count('leaveModify(ticket, {action:"CLOSE"})') == 2
    assert "closeTicket" not in trail

    class Runtime:
        def __init__(self, ticket: int) -> None:
            self.ticket = ticket
            self.writes = 0

        def reconcile_physical_plan(self, plan_id: str) -> dict:
            return {"lifecycle": {
                "status": "OPEN", "fill_price": 100, "initial_stop": 98, "current_stop": 99,
                "side": "BUY", "canonical_symbol": "XAUUSD", "broker_position_id": self.ticket,
            }}

        def quote_snapshot(self, symbol: str, ensure_fresh: bool = True) -> dict:
            return {"bid": 104, "ask": 104.2}

        def _ensure_physical_execution_bridge(self, require_acceptance_armed: bool = False):
            runtime = self

            class Bridge:
                def authority_snapshot(self, refresh: bool = True) -> dict:
                    return {"management_effective": True}

                def manage(self, **kwargs):
                    runtime.writes += 1
                    return {"ok": True, "broker_writes": 1, "reason": "moved"}

            return Bridge()

    trail_mgr = V19TrailingManager(root=tmp_path / "trail")
    trail_mgr.configure(plan_id="p1", mode="ACHIEVED_R_PROTECTION", achieved_r_locks=[(1.0, -1.0)])
    trail_mgr.arm(plan_id="p1", armed=True)
    owned_runtime = Runtime(10)
    refused = trail_mgr.evaluate_plan(owned_runtime, "p1")
    assert refused.status == "ADVICE"
    assert refused.broker_writes == 0
    assert owned_runtime.writes == 0
    assert trail_mgr.snapshot()["plans"]["p1"]["armed"] is True
    manual = Runtime(11)
    # A lock of -1R from a stop already at 99 is farther from the entry. Refused, and the plan stays armed.
    wider = trail_mgr.evaluate_plan(manual, "p1")
    assert wider.status == "REFUSED_WIDER"
    assert wider.broker_writes == 0
    assert manual.writes == 0
    assert any(row.get("note") == WIDER for row in _live(tmp_path))


def test_a_manual_click_still_sends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _store(tmp_path, {"10": {"ticket": 10, "chart": "UNFINISHED", "owner": "manager", "side": "BUY"}})
    sent: list[tuple] = []

    def _send(host, ticket, action, partial, stop, targets):
        sent.append((ticket, action, partial))
        return {"management": {"ok": True, "reason": "sent"}, "broker_writes": 1}

    monkeypatch.setattr(page, "_ticket_by_volume", _send)
    monkeypatch.setattr(page.web, "json_response", lambda payload=None, status=200: payload)

    class Request:
        async def json(self) -> dict:
            return {"owner_approved": True, "ticket": 10, "action": "CLOSE", "reason": "SIGNALS PAGE"}

    out = asyncio.run(page.signals_ticket(object(), Request()))
    assert sent == [(10, "CLOSE", None)]
    assert out["management"]["ok"] is True
    source = Path("/workspace/zeus_build/src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    start = source.index("async function manage")
    click = source[start:start + 400]
    assert 'reason:"SIGNALS PAGE"' in click
    assert MANAGER_MODE == "shadow"
    assert "live" not in MANAGER_MODE
    joined = "\n".join(other_modifiers())
    assert "does not move a ticket the manager owns" in joined
    assert "advice only on a ticket the manager owns" in joined


def test_manager_mode_stays_shadow() -> None:
    assert MANAGER_MODE == "shadow"
    assert note_owned.__doc__
    assert refuse_wider(0, "BUY", 100, 98, 99) is False
