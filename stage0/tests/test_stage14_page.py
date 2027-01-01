"""Stage 14. Candles use the terminal name. A click is not blocked by the switch. The manager switch answers."""

from __future__ import annotations

import asyncio
import inspect
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


def _stub_aiohttp() -> None:
    if "aiohttp" in sys.modules and hasattr(sys.modules["aiohttp"], "WSMsgType"):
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

from zeus3.v19 import signals_page as page
from zeus3.v19.desk_rules import swing_is_done
from zeus3.v19.manager_book import MANAGER_MODE, VERSION, manager_mode
from zeus3.v19.signals_engine import AUTO_STOP


def _rows(price: float = 100000.0) -> list[dict]:
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    found = []
    for index in range(3):
        low = price + index
        found.append({
            "time": int((now - timedelta(minutes=3 - index)).timestamp()),
            "open": low,
            "high": low + 20,
            "low": low - 5,
            "close": low + 4,
        })
    return found


class _Snap:
    def __init__(self, when: datetime, price: float) -> None:
        self.open_time_utc = when
        self.open = price
        self.high = price + 2
        self.low = price - 2
        self.close = price + 1


class _Quote:
    def __init__(self, bid: float, ask: float, broker_symbol: str) -> None:
        self.bid = bid
        self.ask = ask
        self.broker_symbol = broker_symbol


class _Market:
    def __init__(self, quote: _Quote, bars: tuple = ()) -> None:
        self.quote_value = quote
        self.store = bars
        self.bar_calls: list[str] = []

    def quote(self, symbol: str) -> _Quote:
        return self.quote_value

    def refresh_quote(self, symbol: str) -> _Quote:
        return self.quote_value

    def bars(self, symbol: str, timeframe: object, count: int = 160) -> tuple:
        self.bar_calls.append(symbol)
        return self.store

    def add_quote_watch(self, *args: object, **kwargs: object) -> None:
        return None


class _Worker:
    def __init__(self, book: dict[str, list[dict]], catalog: tuple[str, ...] = ()) -> None:
        self.book = book
        self.catalog = catalog
        self.calls: list[str] = []

    def bars(self, name: str, timeframe: object, count: int = 200) -> list[dict]:
        self.calls.append(str(name))
        return list(self.book.get(str(name), []))

    def symbol_catalog(self) -> tuple[str, ...]:
        return self.catalog

    def quote(self, name: str) -> _Quote:
        raise RuntimeError("not used")


class _Host:
    def __init__(self, market: _Market, worker: _Worker | None) -> None:
        self.runtime = type("R", (), {})()
        self.runtime.projection = type("P", (), {"market_data": market})()
        self.runtime.market_runtime = market
        self.runtime.worker = worker


def _reset() -> None:
    page._CACHE.clear()
    page._BAR_TRIED.clear()
    page._BAR_NAME.clear()
    page._BAR_MISS.clear()
    page._CATALOG_CACHE = None


def test_store_bars_paint_without_the_worker() -> None:
    _reset()
    when = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    market = _Market(_Quote(4300.0, 4300.2, "XAUUSD"), (_Snap(when, 4300.0),))
    worker = _Worker({})

    def refuse(*args: object, **kwargs: object) -> list[dict]:
        raise AssertionError("the gold store already has bars")

    worker.bars = refuse  # type: ignore[method-assign]
    found = page._bars(_Host(market, worker), "XAUUSD", "M1", 0.0)
    assert found[0]["open"] == 4300.0
    assert found[0]["close"] == 4301.0
    assert page._live_candles([], 4300.0, "M1") == []


def test_the_quote_name_then_try_then_a_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZEUS_SIERRA_DATA_DIR", str(tmp_path / "sierra"))
    _reset()
    wanted = _rows()
    worker = _Worker({"BTCUSD.pro": wanted}, ("EURUSD", "BTCUSD.cash"))
    market = _Market(_Quote(100000.0, 100010.0, "BTCUSD.pro"))
    host = _Host(market, worker)
    found = page._bars(host, "BTCUSD", "M5", 0.0)
    assert [bar["open"] for bar in found] == [bar["open"] for bar in wanted]
    assert worker.calls[0] == "BTCUSD.pro"
    assert "BTCUSD.cash" not in worker.calls
    assert page._BAR_NAME["BTCUSD"] == "BTCUSD.pro"

    _reset()
    worker = _Worker({"BTCUSD+": wanted}, ("BTCUSD.cash",))
    market = _Market(_Quote(100000.0, 100010.0, "BTCUSD"))
    found = page._bars(_Host(market, worker), "BTCUSD", "H1", 0.0)
    assert found[0]["open"] == wanted[0]["open"]
    assert worker.calls[0] == "BTCUSD"
    assert "BTCUSD+" in worker.calls
    assert "BTCUSD.cash" not in worker.calls
    assert page._BAR_NAME["BTCUSD"] == "BTCUSD+"

    _reset()
    worker = _Worker({"BTCUSD.cash": wanted}, ("EURUSD", "BTCUSD.cash"))
    market = _Market(_Quote(100000.0, 100010.0, "BTCUSD"))
    found = page._bars(_Host(market, worker), "BTCUSD", "H4", 0.0)
    assert found[-1]["close"] == wanted[-1]["close"]
    assert worker.calls[-1] == "BTCUSD.cash"
    assert page._BAR_NAME["BTCUSD"] == "BTCUSD.cash"


def test_no_bars_names_every_try_and_does_not_invent_one(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZEUS_SIERRA_DATA_DIR", str(tmp_path / "sierra"))
    _reset()
    worker = _Worker({}, ())
    market = _Market(_Quote(100000.0, 100010.0, "BTCUSD"))
    host = _Host(market, worker)
    assert page._bars(host, "BTCUSD", "M1", 0.0) == []
    tried = page._BAR_TRIED["BTCUSD|M1"]
    assert tried[0] == "BTCUSD"
    for name in ("BTCUSD+", "BTCUSD.r", "BTCUSD.pro"):
        assert name in tried
    # An empty candle read must not replace the rows, the brief, or the book.
    assert page._fast_view(host, "BTCUSD", "M1") is None
    payload = page._payload("BTCUSD", "D1", host, False)
    assert payload["candles"] == []
    assert "BTCUSD.pro" in payload["candle_note"]
    assert payload["candle_note"].startswith("No candles for BTCUSD D1. Tried ")
    assert payload["quote"]["bid"] == 100000.0
    assert payload["rows"]
    assert payload["brief"].get("session") or payload["brief"].get("error")
    assert str(payload["flow"].get("mbo_line") or "").startswith("No zeus_mbo file")
    assert not any(bar.get("open") == 100000.0 and bar.get("high") == 100000.0 for bar in payload["candles"])


def test_a_click_sends_when_the_switch_is_off_and_the_auto_stays_gated() -> None:
    source = page.PAGE
    assert "that switch is off" not in source
    assert "function handOrder(r)" in source
    assert "MANAGER NOT SAVED" in source
    assert 'id="mgrmode"' in source
    trade = source.split("async function trade(", 1)[1].split("async function fastSend", 1)[0]
    assert "handOrder(row)" in trade
    assert "data.matched===false" in trade
    assert "matched:!(data&&data.matched===false)" in trade
    auto = inspect.getsource(page._switch_send)
    assert "The switch is off." in auto
    assert page._auto_choose([]) is None
    assert AUTO_STOP["XAUUSD"] == (2.0, 8.0)
    assert VERSION == "2026.12.31-stage9"
    assert MANAGER_MODE == "shadow"
    assert "finished 4-hour break" in inspect.getsource(swing_is_done)


def test_the_manager_switch_writes_or_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    box: dict = {}

    def respond(payload: dict, **kwargs: object) -> dict:
        box["body"] = payload
        box["status"] = kwargs.get("status", 200)
        return payload

    monkeypatch.setattr(page.web, "json_response", respond)

    class Silent:
        async def json(self) -> dict:
            return {}

    empty = asyncio.run(page.signals_manager_mode(None, Silent()))
    assert empty["ok"] is False
    assert "not sent" in empty["message"]
    assert manager_mode() == "off"
    assert not (tmp_path / "manager_mode.txt").exists()

    class On:
        def __init__(self, on: bool) -> None:
            self.on = on

        async def json(self) -> dict:
            return {"on": self.on}

    saved = asyncio.run(page.signals_manager_mode(None, On(True)))
    assert saved["ok"] is True
    assert saved["mode"] == "live"
    assert saved["header"] == "ZEUS 2026.12.31-stage9 · MANAGER live"
    assert (tmp_path / "manager_mode.txt").read_text(encoding="utf-8").strip() == "live"
    assert manager_mode() == "live"

    off = asyncio.run(page.signals_manager_mode(None, On(False)))
    assert off["ok"] is True
    assert off["mode"] == "off"
    assert manager_mode() == "off"

    def boom(live: bool) -> str:
        raise OSError("disk full")

    monkeypatch.setattr("zeus3.v19.manager_book.set_manager_mode", boom)
    failed = asyncio.run(page.signals_manager_mode(None, On(True)))
    assert failed["ok"] is False
    assert box["status"] == 500
    assert "disk full" in failed["message"]
    assert manager_mode() == "off"


def test_the_chart_scales_to_the_candles_and_leaves_a_far_level_off_the_axis(tmp_path: Path) -> None:
    source = page.PAGE
    assert "function candleScale" in source
    assert "function levelOnScale" in source
    assert "Math.abs(candleMid)*0.02" not in source
    assert "if(!levelOnScale(level, {lo:lo, hi:hi})) return;" in source
    assert "if(!levelOnScale(price, {lo:lo, hi:hi})) return;" in source
    assert "paintSessionLevel(level.high" in source
    assert "isFinite(pocN)&&pocN>0&&isFinite(vahN)&&vahN>0&&isFinite(valN)&&valN>0" in source
    assert "function fit(){visible=Math.max(30,(data&&data.candles||[]).length||80);pan=0;priceLock=null;draw()}" in source
    assert "function zoom(d){visible=Math.max(30,Math.min(240,visible+d));draw()}" in source
    script = "function candleScale" + source.split("function candleScale", 1)[1].split("function zoom", 1)[0]
    script += """
const bars=[];
for(let i=0;i<40;i++) bars.push({low:100000+(i%3), high:100020+(i%3)});
const scale=candleScale(bars);
const span=scale.hi-scale.lo;
const candles=scale.candleHi-scale.candleLo;
if(Math.abs(span-candles*1.16)>1e-6) throw Error("pad is not 8 percent: "+span);
if(span>50) throw Error("a far level widened the axis: "+span);
if(levelOnScale(scale.candleHi+1000, scale)) throw Error("a session level 1000 points away is on the axis");
if(levelOnScale(scale.candleLo-1000, scale)) throw Error("value below the candles widened the axis");
if(!levelOnScale((scale.candleLo+scale.candleHi)/2, scale)) throw Error("a level on the candles was dropped");
if(!levelOnScale(scale.lo, scale)||!levelOnScale(scale.hi, scale)) throw Error("the pad is not part of the scale");
if(candleScale([{low:5, high:5}])!==null) throw Error("a flat candle needs the pad fallback");
"""
    path = tmp_path / "scale.js"
    path.write_text(script, encoding="utf-8")
    import subprocess

    done = subprocess.run(["node", str(path)], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr

