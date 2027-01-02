"""Stage 8. A row switch that is on sends on demo. Off does not. The manager stays in shadow."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from zeus3.v19.manager_book import MANAGER_MODE
from zeus3.v19.signals_engine import AUTO_STOP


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


def _live(tmp: Path) -> list[dict]:
    path = tmp / "signal_live.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class _Broker:
    def __init__(self, ticket: int = 88011) -> None:
        self.ticket = ticket
        self.calls: list[tuple[str, dict]] = []

    def execute_owner_order_clean(self, **kwargs):
        self.calls.append(("clean", kwargs))
        return {"submitted": True, "execution": {"position_id": self.ticket, "volume": 0.1}}

    def execute_owner_order_fast(self, **kwargs):
        self.calls.append(("fast", kwargs))
        return {"ok": True, "submitted": True, "execution": {"submitted": True, "position_id": self.ticket}, "timings_ms": {}}


class _Host:
    def __init__(self, ticket: int = 88011) -> None:
        self.runtime = _Broker(ticket)


def _arm(symbol: str, chart: str, file_on: bool) -> None:
    Path("private_book.json").write_text(
        json.dumps({"symbol_rows": {symbol: [chart]}}),
        encoding="utf-8",
    )
    Path("row_switches.txt").write_text(
        "\n".join(
            key + "=" + ("on" if file_on and key == chart.lower() else "off")
            for key in ("sweep", "pullback", "extreme", "unfinished")
        )
        + "\n",
        encoding="utf-8",
    )


def _agree(side: str = "BUY") -> dict:
    up = side == "BUY"
    return {
        "broker": "XAUUSD",
        "matched": True,
        "book_missing": False,
        "spread": 0.2,
        "quote": {"bid": 100.0, "ask": 100.2},
        "flow": {"stepping": "BUYERS" if up else "SELLERS"},
        "brief": {"lines": {"outlook": "The M15 swing is up." if up else "The M15 swing is down."}},
        "adviser": {"speed": "fast", "side": "up" if up else "down", "day": "up" if up else "down"},
    }


def test_a_switch_that_is_on_sends_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _arm("XAUUSD", "UNFINISHED", True)
    host = _Host()
    cfg: dict = {"log": []}
    desk = _agree()
    page._switch_send(host, cfg, desk, "XAUUSD", "UNFINISHED", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    page._switch_send(host, cfg, desk, "XAUUSD", "UNFINISHED", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    assert len(host.runtime.calls) == 2
    sent = [row for row in _live(tmp_path) if row.get("event") == "SENT"]
    assert len(sent) == 1
    assert sent[0]["ticket"] == 88011
    assert sent[0]["auto"] is True
    assert sent[0]["chart"] == "UNFINISHED"
    assert sent[0]["original_stop"] == 98.0
    assert MANAGER_MODE == "shadow"
    assert page._auto_choose([{"chart": "UNFINISHED", "button": True}]) is None
    assert page._auto_default()["armed"] is False
    assert AUTO_STOP["XAUUSD"] == (2.0, 8.0)


def test_a_switch_that_is_off_does_not_send(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    Path("private_book.json").write_text(json.dumps({"symbol_rows": {"XAUUSD": []}}), encoding="utf-8")
    Path("row_switches.txt").write_text("unfinished=on\nsweep=on\npullback=on\textreme=on\n", encoding="utf-8")
    host = _Host()
    cfg: dict = {"log": []}
    page._switch_send(host, cfg, {"broker": "XAUUSD"}, "XAUUSD", "UNFINISHED", "BUY", "LIMIT", 100.0, 98.0, 104.0, 1.0)
    assert host.runtime.calls == []
    assert _live(tmp_path) == []
    assert any("switch is off" in line for line in cfg["log"])


def test_a_finished_sweep_does_not_send_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    _arm("EURUSD", "SWEEP", True)
    Path("signal_research_state_v2.json").write_text(
        json.dumps({"sweep_finished": ["EURUSD|BUY|1.1"]}),
        encoding="utf-8",
    )
    host = _Host()
    page._sweep_switch(
        host,
        {"log": []},
        "EURUSD",
        {"positions": []},
        {"chart": "SWEEP", "side": "BUY", "entry": 1.1, "stop": 1.09, "target": 1.12, "button": True, "sweep_live": "ready"},
        None,
        [],
        1.11,
        1.12,
        0.0001,
        "Euro",
        1.0,
        "1%",
    )
    assert host.runtime.calls == []


def test_scalp_and_ice_send_only_when_the_switch_file_is_on(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    host = _Host(88012)
    monkeypatch.setattr(page, "_positions", lambda host, name: [])
    page._SCALP_SENT.clear()
    page._scalp_auto_send(host, {
        "symbol": "XAUUSD",
        "broker": "XAUUSD",
        "rows": [{
            "chart": "SCALP", "button": True, "tradeable": True, "side": "BUY",
            "r": 2, "entry": 100, "stop": 99, "target": 103, "market": "BULLISH",
        }],
    })
    assert host.runtime.calls == []
    Path("scalp_auto.txt").write_text("on\nrisk=1\n", encoding="utf-8")
    desk = _agree()
    desk["symbol"] = "XAUUSD"
    desk["rows"] = [{
        "chart": "SCALP", "button": True, "tradeable": True, "side": "BUY",
        "r": 2, "entry": 100, "stop": 99, "target": 103, "market": "BULLISH",
    }]
    page._scalp_auto_send(host, desk)
    assert [name for name, _payload in host.runtime.calls] == ["clean"]
    sent = [row for row in _live(tmp_path) if row.get("event") == "SENT"]
    assert len(sent) == 1
    assert sent[0]["auto"] is True
    assert sent[0]["chart"] == "SCALP"

    told: list[str] = []
    monkeypatch.setattr(alert, "_send", lambda *args, **kwargs: told.append(str(args[-1] if args else "")))
    monkeypatch.setattr(alert, "_quote", lambda symbol: (100.0, 100.2))
    monkeypatch.setattr(alert, "_order_percent", lambda offer: 1.0)
    monkeypatch.setattr(alert, "_HOST", host)
    Path("telegram.txt").write_text("token\nchat\n2\non\non\n", encoding="utf-8")
    before = len(host.runtime.calls)
    alert._submit("token", "chat", {"symbol": "XAUUSD", "side": "BUY", "chart": "SCALP", "entry": 100, "stop": 98, "target": 104, "reason": "SCALP"}, "Scalp auto. ")
    alert._submit("token", "chat", {"symbol": "XAUUSD", "side": "BUY", "chart": "ICEBERG", "entry": 100, "stop": 98, "target": 104, "reason": "ICE"}, "Iceberg auto. ")
    assert len(host.runtime.calls) == before
    assert told == [
        "Advice. Not sent. Only the desk auto sends.",
        "Advice. Not sent. Only the desk auto sends.",
    ]


def test_the_manager_still_does_not_send() -> None:
    text = Path("/workspace/zeus_build/src/zeus3/v19/manager_book.py").read_text(encoding="utf-8")
    gate = text[text.index("def tend"):text.index("def render")]
    assert 'if mode != "live"' in gate
    assert gate.index('if mode != "live"') < gate.index("close_ticket")
    assert MANAGER_MODE == "shadow"
