"""Stage 2. One automatic sender. Shadow stays shadow. Caps stay where they were."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest


def _stub_aiohttp() -> None:
    if "aiohttp" in sys.modules:
        return
    web = types.ModuleType("aiohttp.web")
    web.Response = object
    web.Request = object
    web.json_response = lambda *args, **kwargs: None
    aio = types.ModuleType("aiohttp")
    aio.web = web
    sys.modules["aiohttp"] = aio
    sys.modules["aiohttp.web"] = web


_stub_aiohttp()

from zeus3.v19 import signals_page as page
from zeus3.v19 import telegram_alert as alert
from zeus3.v19.native_auto_dispatcher import V19NativeAutoDispatcher
from zeus3.v19.v1_demo_execution_bridge import V1DemoExecutionBridge


def _live(tmp: Path) -> list[dict]:
    path = tmp / "signal_live.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class _Broker:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def execute_owner_order_clean(self, **kwargs):
        self.calls.append(("clean", kwargs))
        return {"submitted": True, "execution": {"position_id": 501, "volume": 0.1}}

    def execute_owner_order_fast(self, **kwargs):
        self.calls.append(("fast", kwargs))
        return {"ok": True, "submitted": True, "execution": {"submitted": True, "position_id": 77}, "timings_ms": {}}

    def execute_native_auto_signal(self, **kwargs):
        self.calls.append(("native", kwargs))
        raise AssertionError("native auto sent")


class _Host:
    def __init__(self) -> None:
        self.runtime = _Broker()


def _ready_cfg(**extra) -> dict:
    cfg = {
        "armed": True,
        "symbols": ["XAUUSD"],
        "unit": "usd",
        "risk": 200.0,
        "max_risk": 400.0,
        "compound": False,
        "base_balance": None,
        "sent": {},
        "log": [],
        "symbol_rows": {"XAUUSD": ["UNFINISHED"]},
    }
    cfg.update(extra)
    return cfg


def test_other_autos_do_not_call_the_broker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    host = _Host()
    cfg = {"log": []}
    page._switch_send(host, cfg, {"broker": "XAUUSD"}, "XAUUSD", "UNFINISHED", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    assert host.runtime.calls == []
    assert any("Advice" in line and "unfinished" in line for line in cfg["log"])

    page._SCALP_SENT.clear()
    monkeypatch.setattr(page, "scalp_enabled", lambda: True)
    monkeypatch.setattr(page, "scalp_risk", lambda: 1.0)
    monkeypatch.setattr(page, "_positions", lambda host, name: [])
    page._scalp_auto_send(host, {
        "symbol": "XAUUSD",
        "rows": [{
            "chart": "SCALP", "button": True, "tradeable": True, "side": "BUY",
            "r": 2, "entry": 100, "stop": 99, "target": 103, "market": "BULLISH",
        }],
    })
    assert host.runtime.calls == []
    saved = json.loads((tmp_path / "zeus_auto.json").read_text(encoding="utf-8"))
    assert any("scalp auto was not sent" in line for line in saved["log"])

    native = V19NativeAutoDispatcher.__new__(V19NativeAutoDispatcher)
    native._last = {}
    native.evaluate = lambda runtime: {"status": "READY", "blockers": [], "dispatch_key": "ready-key"}
    out = native.tick(host.runtime)
    assert out["status"] == "ADVICE"
    assert out["broker_writes"] == 0
    assert host.runtime.calls == []

    bridge = V1DemoExecutionBridge.__new__(V1DemoExecutionBridge)
    bridge.evaluate = lambda runtime, event, now=None: {"status": "READY", "symbol": "XAUUSD"}
    blocked = bridge.tick(host.runtime, {})
    assert blocked["status"] == "ADVICE"
    assert blocked["broker_writes"] == 0

    sent: list[str] = []
    monkeypatch.setattr(alert, "_send", lambda *args, **kwargs: sent.append(str(args[-1] if args else "")))
    alert._submit("token", "chat", {"symbol": "XAUUSD", "side": "BUY", "chart": "SCALP", "stop": 1, "target": 2}, "Scalp auto. ")
    alert._submit("token", "chat", {"symbol": "XAUUSD", "side": "BUY", "chart": "ICEBERG", "stop": 1, "target": 2}, "Iceberg auto. ")
    assert host.runtime.calls == []
    assert all("Advice" in line for line in sent)


def test_manual_click_and_private_still_send() -> None:
    page_source = Path("/workspace/zeus_build/src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    click = page_source[page_source.index("async function submitOrder"):page_source.index("async function submitOrder") + 400]
    assert "/api/v19/owner-order/submit" in click
    web = Path("/workspace/zeus_build/src/zeus3/v19/web.py").read_text(encoding="utf-8")
    owner = web[web.index("async def owner_order_submit"):web.index("async def owner_manual_live_management")]
    assert "execute_owner_order_clean" in owner
    private = Path("/workspace/zeus_build/src/zeus3/v19/private_book.py").read_text(encoding="utf-8")
    assert "execute_owner_order_clean" in private
    assert "order_send" in private
    auto = page_source[page_source.index("def _auto_pass"):page_source.index("def _log_rest")]
    assert "execute_owner_order_clean" in auto
    switch = page_source[page_source.index("def _switch_send"):page_source.index("def _switch_cancel")]
    scalp = page_source[page_source.index("def _scalp_auto_send"):page_source.index("async def signals_scalp")]
    assert "execute_owner_order_clean" not in switch
    assert "execute_owner_order_clean" not in scalp
    native = Path("/workspace/zeus_build/src/zeus3/v19/native_auto_dispatcher.py").read_text(encoding="utf-8")
    tick = native[native.index("def tick"):native.index("def snapshot")]
    assert "execute_native_auto_signal" not in tick
    bridge = Path("/workspace/zeus_build/src/zeus3/v19/v1_demo_execution_bridge.py").read_text(encoding="utf-8")
    bridge_tick = bridge[bridge.index("def tick"):bridge.index("def tick") + 700]
    assert "execute_native_auto_signal" not in bridge_tick


def test_telegram_confirm_still_sends_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    host = _Host()
    monkeypatch.setattr(alert, "_HOST", host)
    monkeypatch.setattr(alert, "_quote", lambda symbol: (100.0, 100.2))
    monkeypatch.setattr(alert, "_order_percent", lambda offer: 1.0)
    told: list[str] = []
    monkeypatch.setattr(alert, "_send", lambda *args, **kwargs: told.append(str(args[-1] if args else "")))
    alert._submit("token", "chat", {
        "symbol": "XAUUSD",
        "side": "BUY",
        "chart": "UNFINISHED",
        "entry": 100,
        "stop": 98,
        "target": 104,
        "targets": [104],
        "reason": "EARLY",
    }, "")
    assert [name for name, _payload in host.runtime.calls] == ["fast"]
    sent = [row for row in _live(tmp_path) if row.get("event") == "SENT"]
    assert len(sent) == 1
    assert sent[0]["ticket"] == 77
    assert sent[0]["auto"] is False
    assert sent[0]["chart"] == "UNFINISHED"
    assert sent[0]["original_stop"] == 98
    assert sent[0]["context"]["trend"] == ""
    alert._submit("token", "chat", {
        "symbol": "XAUUSD",
        "side": "BUY",
        "chart": "UNFINISHED",
        "entry": 100,
        "stop": 98,
        "target": 104,
        "targets": [104],
    }, "")
    assert len([row for row in _live(tmp_path) if row.get("event") == "SENT" and row.get("ticket") == 77]) == 1


def test_desk_auto_respects_caps_and_writes_one_sent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    default = page._auto_default()
    assert default["armed"] is False
    assert default["risk"] == 200.0
    assert default["max_risk"] == 400.0
    host = _Host()
    monkeypatch.setattr(page, "_account", lambda host: {"balance": 10000, "equity": 10000})
    monkeypatch.setattr(page, "_auto_positions", lambda host: [])
    monkeypatch.setattr(page, "_payload", lambda *args, **kwargs: {"feed": {"market": "OPEN"}, "broker": "XAUUSD", "rows": []})
    page._auto_pass(host, _ready_cfg(risk=500, max_risk=400))
    assert host.runtime.calls == []

    page._auto_pass(host, _ready_cfg())
    assert host.runtime.calls == []

    monkeypatch.setattr(page, "_auto_positions", lambda host: [{"symbol": "XAUUSD", "protected": False, "ticket": 9}])
    monkeypatch.setattr(page, "_payload", lambda *args, **kwargs: {"feed": {"market": "OPEN"}, "broker": "XAUUSD"})
    page._auto_pass(host, _ready_cfg())
    assert host.runtime.calls == []

    monkeypatch.setattr(page, "_auto_positions", lambda host: [{"symbol": "NAS100", "protected": False, "ticket": 8}])
    waiting = _ready_cfg(sent={"NAS100": {"risk_usd": 400}})
    page._auto_pass(host, waiting)
    assert host.runtime.calls == []
    assert any("waits" in line for line in waiting["log"])

    row = {
        "chart": "UNFINISHED",
        "side": "BUY",
        "entry": 100,
        "stop": 98,
        "original_stop": 98,
        "target": 104,
        "targets": [104, 108],
        "reason": "EARLY",
        "market": "BULLISH",
        "time": "2026-12-31 00:00:00",
    }
    monkeypatch.setattr(page, "_auto_positions", lambda host: [])
    monkeypatch.setattr(page, "_auto_choose", lambda rows: row)
    monkeypatch.setattr(page, "_payload", lambda *args, **kwargs: {"feed": {"market": "OPEN"}, "broker": "XAUUSD", "rows": [row], "market": "BULLISH"})
    page._auto_pass(host, _ready_cfg())
    assert len(host.runtime.calls) == 1
    assert host.runtime.calls[0][0] == "clean"
    assert host.runtime.calls[0][1]["requested_risk_pct"] == pytest.approx(2.0)
    sent = [line for line in _live(tmp_path) if line.get("event") == "SENT"]
    assert len(sent) == 1
    line = sent[0]
    assert line["ticket"] == 501
    assert line["auto"] is True
    assert line["chart"] == "UNFINISHED"
    assert line["side"] == "BUY"
    assert line["entry"] == 100
    assert line["stop"] == 98
    assert line["original_stop"] == 98
    assert line["targets"] == [104, 108]
    assert line["owner"] == "manager"
    assert "context" in line
    from zeus3.v19.signals_engine import note_placed

    note_placed({"who": "manual", "symbol": "XAUUSD", "chart": "UNFINISHED", "side": "BUY", "entry": 100, "stop": 98, "target": 104, "targets": [104], "ticket": 501, "order": "MARKET"})
    assert len([item for item in _live(tmp_path) if item.get("event") == "SENT" and item.get("ticket") == 501]) == 1


def test_private_line_is_not_marked_auto(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    from zeus3.v19.manager_book import MANAGER_MODE
    from zeus3.v19.signals_engine import note_placed

    assert MANAGER_MODE == "shadow"
    note_placed({
        "who": "machine",
        "symbol": "XAUUSD",
        "chart": "RESPONSIVE",
        "side": "BUY",
        "entry": 100,
        "stop": 98,
        "original_stop": 98,
        "target": 104,
        "targets": [104],
        "ticket": 90,
        "order": "MARKET",
        "note": "ZEUS PRIVATE",
        "owner": "private",
    })
    sent = [row for row in _live(tmp_path) if row.get("event") == "SENT"]
    assert len(sent) == 1
    assert sent[0]["auto"] is False
    assert sent[0]["owner"] == "private"
