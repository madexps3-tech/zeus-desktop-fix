"""Stage 12. The payload must return. A missing Sierra file names the folders it looked in."""

from __future__ import annotations

import inspect
import json
import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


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

from zeus3.v19 import signals_page as page
from zeus3.v19.signals_engine import FUTURES_ROOTS, _range_detail, swings
from gold_shadow.mbo_book import MBO_ROOT


def _bars(step: int) -> list[dict]:
    start = datetime(2026, 12, 31, tzinfo=timezone.utc)
    found = []
    for index in range(40):
        low = 1990 + (index % 6)
        high = low + 8
        found.append({
            "time": (start + timedelta(minutes=step * index)).isoformat(),
            "open": low,
            "high": high,
            "low": low,
            "close": (low + high) / 2,
        })
    return found


class _Quote:
    bid = 2000.0
    ask = 2000.2


class _Market:
    def quote(self, symbol: str) -> _Quote:
        return _Quote()

    def add_quote_watch(self, *args, **kwargs) -> None:
        return None


class _Runtime:
    def __init__(self) -> None:
        self.projection = type("P", (), {"market_data": _Market()})()
        self.market_runtime = _Market()


class _Host:
    runtime = _Runtime()


def test_payload_returns_rows_range_line_and_zones(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZEUS_SIERRA_DATA_DIR", str(tmp_path / "sierra"))
    source = inspect.getsource(page._payload)
    assert "import _headline, swings" not in source
    page._CACHE.clear()
    now = page.monotonic()
    for name, step in (("M1", 1), ("M15", 15), ("H1", 60), ("H4", 240), ("D1", 1440)):
        page._CACHE["XAUUSD|" + name] = (now, _bars(step))
    payload = page._payload("XAUUSD", "M15", _Host())
    assert isinstance(payload["rows"], list) and payload["rows"]
    m15 = page._CACHE["XAUUSD|M15"][1]
    assert payload["range_line"] == _range_detail(swings(m15))
    assert "sessions" in payload and "pools" in payload and "m5" in payload
    assert payload["flow"]["mbo_line"].startswith("No zeus_mbo file for this symbol. Looked in ")
    assert str(tmp_path / "sierra") in payload["flow"]["mbo_line"]
    assert "mbo_line" in inspect.getsource(page)


def test_a_present_file_still_fills_the_book(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZEUS_SIERRA_DATA_DIR", str(tmp_path))
    (tmp_path / "zeus_mbo_GC.json").write_text(json.dumps({
        "poc": 2650.5,
        "vah": 2660.0,
        "val": 2640.0,
        "delta_5s": 12,
        "delta_60s": -30,
        "bid": 2651,
        "ask": 2651.3,
    }), encoding="utf-8")
    book = page._book("XAUUSD")
    assert book["poc"] == 2650.5
    assert book["vah"] == 2660.0
    assert book["val"] == 2640.0
    assert book["delta_5s"] == 12
    assert book["delta_60s"] == -30.0
    assert "mbo_line" not in book


def test_us30_reads_zeus_mbo_ym(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert FUTURES_ROOTS["US30"] == ("YM",)
    assert MBO_ROOT["US30"] == "YM"
    monkeypatch.setenv("ZEUS_SIERRA_DATA_DIR", str(tmp_path))
    (tmp_path / "zeus_mbo_US30.json").write_text(json.dumps({"poc": 1}), encoding="utf-8")
    assert page._read_raw("US30") is None
    (tmp_path / "zeus_mbo_YM.json").write_text(json.dumps({
        "poc": 42500.0,
        "vah": 42600.0,
        "val": 42400.0,
        "delta_60s": 15,
    }), encoding="utf-8")
    raw = page._read_raw("US30")
    assert raw is not None
    assert raw["poc"] == 42500.0
    missing = page._book("GER40")
    assert missing["mbo_line"].startswith("No zeus_mbo file for this symbol. Looked in ")
    assert str(tmp_path) in missing["mbo_line"]
    assert missing.get("poc") is None
