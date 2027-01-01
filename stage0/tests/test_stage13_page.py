"""Stage 13. The brief is not swallowed. A range still lists its rows. Session levels do not need a book."""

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
from zeus3.v19.manager_book import MANAGER_MODE, VERSION
from zeus3.v19.market_brief import write_brief
from zeus3.v19.session_clock import operational_session_key
from zeus3.v19.signals_engine import AUTO_STOP


def _bars(start: datetime, step: int, count: int) -> list[dict]:
    found = []
    for index in range(count):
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


def _load(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("ZEUS_SIERRA_DATA_DIR", str(tmp_path / "sierra"))
    page._CACHE.clear()
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(hours=36)
    stamped = page.monotonic()
    for name, step in (("M1", 1), ("M15", 15), ("H1", 60), ("H4", 240), ("D1", 1440)):
        count = 40 if name != "M15" else 160
        page._CACHE["XAUUSD|" + name] = (stamped, _bars(start, step, count))
    return page._payload("XAUUSD", "M15", _Host())


def test_a_symbol_with_bars_gets_a_brief_or_the_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    london = datetime(2026, 12, 31, 8, 30, tzinfo=timezone.utc)
    assert operational_session_key(london) == "LONDON"
    written = write_brief("XAUUSD", london, 2000.0, True, None)
    assert written["session"] == "London"
    payload = _load(monkeypatch, tmp_path)
    brief = payload["brief"]
    assert brief.get("session") or str(brief.get("error") or "").startswith("Brief failed:") or "No brief" in str(brief.get("error") or "")
    page_source = inspect.getsource(page)
    assert "if(brief.error)" in page_source
    assert "Brief failed:" in page_source

    def boom(*args, **kwargs):
        raise ImportError("No module named 'zeus3.v19.session_clock'")

    monkeypatch.setattr("zeus3.v19.market_brief.write_brief", boom)
    failed = page._payload("XAUUSD", "M15", _Host())
    assert str(failed["brief"]["error"]).startswith("Brief failed:")
    assert "session_clock" in failed["brief"]["error"]
    assert "src/zeus3/v19/session_clock.py" in Path("/workspace/zeus_build/install_stage0.py").read_text(encoding="utf-8")


def test_a_range_lists_rows_with_no_side_and_an_empty_build_says_why(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _load(monkeypatch, tmp_path)
    shown = [row for row in payload["rows"] if str(row.get("chart") or "") not in {"INTRADAY", "PRIOR", "BALANCE"}]
    assert shown
    assert any(not row.get("side") for row in shown)
    for row in shown:
        assert row.get("chart")
        assert row.get("state") or row.get("note")
    source = inspect.getsource(page)
    assert 'let rows=(data.rows||[]).filter(r=>r&&r.chart!=="INTRADAY"&&r.chart!=="PRIOR"&&r.chart!=="BALANCE")' in source
    assert "No row." in source

    monkeypatch.setattr(page, "build_rows", lambda *args, **kwargs: [])
    empty = page._payload("XAUUSD", "M15", _Host())
    notes = [str(row.get("note") or "") for row in empty["rows"]]
    assert any(note.startswith("No row.") for note in notes)


def test_session_levels_draw_without_a_book_and_value_stays_in_the_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = _load(monkeypatch, tmp_path)
    names = [str(pool.get("name") or "") for pool in payload["pools"] if pool.get("kind") == "RANGE"]
    assert any("YESTERDAY" in name for name in names)
    assert any(any(key in name for key in ("ASIA", "LONDON", "NEW_YORK")) for name in names)
    assert payload["flow"]["poc"] is None
    assert payload["flow"]["vah"] is None
    assert payload["flow"]["val"] is None
    assert payload["flow"]["mbo_line"].startswith("No zeus_mbo file for this symbol. Looked in ")
    assert str(tmp_path / "sierra") in payload["flow"]["mbo_line"]
    source = inspect.getsource(page)
    flow = source.split("ORDER FLOW", 1)[1]
    assert flow.index("mbo_line") < flow.index("DELTA 5s")
    assert "paintSessionLevel" in source
    assert "ABOVE" in source and "BELOW" in source
    assert "isFinite(pocN)&&pocN>0&&isFinite(vahN)&&vahN>0&&isFinite(valN)&&valN>0" in source
    (tmp_path / "zeus_mbo_GC.json").write_text(json.dumps({
        "poc": 2650.5,
        "vah": 2660.0,
        "val": 2640.0,
        "delta_60s": -4,
    }), encoding="utf-8")
    monkeypatch.setenv("ZEUS_SIERRA_DATA_DIR", str(tmp_path))
    book = page._book("XAUUSD")
    assert book["poc"] == 2650.5
    assert book["vah"] == 2660.0
    assert book["val"] == 2640.0
    assert "mbo_line" not in book


def test_the_fast_view_names_the_folders_and_does_not_invent_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZEUS_SIERRA_DATA_DIR", str(tmp_path))
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    m15 = _bars(now - timedelta(hours=30), 15, 120)
    page._CACHE["XAUUSD|M15"] = (page.monotonic(), m15)

    def bars(*args, **kwargs):
        return m15

    monkeypatch.setattr(page, "_bars", bars)
    view = page._fast_view(_Host(), "XAUUSD", "M15")
    assert view is not None and view["partial"] is True
    assert str(view["row_reason"]).startswith("Candles are up")
    assert view["rows"] == []
    assert view["flow"]["mbo_line"].startswith("No zeus_mbo file for this symbol. Looked in ")
    assert str(tmp_path) in view["flow"]["mbo_line"]
    assert "poc" not in view["flow"] and "vah" not in view["flow"] and "val" not in view["flow"]
    names = [str(pool.get("name") or "") for pool in view["pools"]]
    assert any("YESTERDAY" in name or "ASIA" in name or "LONDON" in name or "NEW_YORK" in name for name in names)
    assert VERSION == "2026.12.31-stage9"
    assert MANAGER_MODE == "shadow"
    assert AUTO_STOP["XAUUSD"] == (2.0, 8.0)
