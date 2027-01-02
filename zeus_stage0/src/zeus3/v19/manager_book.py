"""The open ticket only. It does not open a row and it does not add to one.

A ticket is managed only when signal_tickets.json has it and the chart name is filled in.
A private-book ticket stays with private_book. A blank chart is a manual order and is left alone.
MANAGER_MODE defaults to shadow: the decision is written and the broker order is not touched.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from typing import Any

NAMES = (
    ("XAUUSD", "GOLD"),
    ("XAGUSD", "SILVER"),
    ("NAS100", "NASDAQ"),
    ("BTCUSD", "BITCOIN"),
    ("EURUSD", "EURO"),
    ("USDJPY", "USDJPY"),
    ("WTI", "OIL"),
    ("NG-C", "GAS"),
    ("GER40", "DAX"),
    ("US30", "US30"),
)
MANAGED = tuple(symbol for symbol, _name in NAMES)
LOG = Path("manager_log.jsonl")
STATE = Path("manager_state.json")
TREND = Path("manager_trend.json")
SHADOW = Path("manager_shadow.jsonl")
FLOW = Path("manager_flow.json")
STATS = Path("manager_flow_stats.json")
OUTCOMES = Path("manager_outcomes.json")
OUTCOME_LOG = Path("manager_outcomes.jsonl")
VERSION = "2026.12.31-stage9"
TREND_SOURCE = "M15"
MANAGER_MODE = "shadow"
MODE_FILE = Path("manager_mode.txt")
CONFIRM_SECONDS = 30
NEAR_FRACTION = 0.10
RETRY_LIMIT = 3
TREND_MAX_AGE = 120
DECISION_WAY = 0.90
PARTIAL_FALLBACK = "close"
MIN_EXIT_R = 0.5
HISTORY_SECONDS = 30
BOOK_FRESH_SECONDS = 20
OUTCOME_EXPIRE_HOURS = 48
ADD_CONFLICT = "An add used to come off on one against reading. It now waits for the same window as the original."
_FLOW: dict[str, list[dict[str, Any]]] = {}
STRUCTURE_ROWS = {"SWING", "INTERDAY", "UNFINISHED", "PULLBACK"}


def manager_mode() -> str:
    """off or live. A missing file stays off. A restart does not turn it on."""
    word = ""
    try:
        lines = MODE_FILE.read_text(encoding="utf-8").splitlines()
        word = lines[0].strip().lower() if lines else ""
    except OSError:
        word = ""
    if word == "live":
        return "live"
    if word == "off":
        return "off"
    if MANAGER_MODE == "live":
        return "live"
    return "off"


def set_manager_mode(live: bool) -> str:
    MODE_FILE.write_text(("live" if live else "off") + "\n", encoding="utf-8")
    return manager_mode()
_MANAGER_LADDER: dict[str, dict[float, tuple[float, float]]] = {}
_HISTORY_AT: dict[str, datetime] = {}
_HISTORY_CACHE: dict[str, dict[str, Any]] = {}
_STATS: dict[str, dict[str, int]] = {}


def _load_state() -> dict[str, Any]:
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _save_state(data: dict[str, Any]) -> None:
    STATE.write_text(json.dumps(data), encoding="utf-8")


def _write(line: dict[str, Any]) -> None:
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, default=str) + "\n")


def _write_shadow(line: dict[str, Any]) -> None:
    with SHADOW.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line, default=str) + "\n")


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if float(value) <= 0:
        return None
    return float(value)


def _side(text: str) -> str:
    raw = str(text or "")
    if raw.startswith("BUY"):
        return "BUY"
    if raw.startswith("SELL"):
        return "SELL"
    return ""


def _base_chart(chart: str) -> str:
    """An add uses the row it was added to. A fast add stays fast."""
    text = str(chart or "").strip()
    if text.endswith(" ADD"):
        return text[:-4].strip()
    return text


def _delta_against(side: str, delta: Any) -> bool:
    """Strictly against. Zero, a missing number, and a gap are not against."""
    if isinstance(delta, bool) or not isinstance(delta, (int, float)):
        return False
    value = float(delta)
    if value == 0 or value != value:
        return False
    if side == "BUY":
        return value < 0
    if side == "SELL":
        return value > 0
    return False


def _load_flow(now: datetime | None = None) -> None:
    """Read the window back. Samples older than 30 seconds are dropped."""
    moment = now or datetime.now(timezone.utc)
    try:
        data = json.loads(FLOW.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(data, dict):
        return
    loaded: dict[str, list[dict[str, Any]]] = {}
    for symbol, rows in data.items():
        if not isinstance(rows, list):
            continue
        kept = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            when = _when(str(item.get("at") or ""))
            if when is None or (moment - when).total_seconds() > CONFIRM_SECONDS:
                continue
            kept.append(item)
        if kept:
            loaded[str(symbol).upper()] = kept
    _FLOW.clear()
    _FLOW.update(loaded)


def _is_add(chart: str) -> bool:
    text = str(chart or "")
    return text == "ADD" or text.endswith(" ADD")


def _stamp(moment: datetime | None = None) -> str:
    return (moment or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M:%S")


def _when(text: str) -> datetime | None:
    try:
        return datetime.strptime(str(text or ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


_load_flow()


def owns(saved: Any) -> str:
    """manager, private, manual, or ignored. A stored owner is not guessed over.

    A ticket saved before this update has no owner field. It is not rewritten.
    An allow-list row is managed. FAST and any other named chart is manual and is not managed.
    A blank chart is ignored. ZEUS PRIVATE in the note is private.
    """
    if not isinstance(saved, dict):
        return "ignored"
    from zeus3.v19.desk_rules import _ticket_owner

    owner = _ticket_owner(saved)
    if owner == "private":
        return "private"
    if owner == "manual":
        return "manual"
    if owner == "manager" and str(saved.get("chart") or "").strip():
        return "manager"
    return "ignored"


def ownership_map(
    tickets: dict[str, Any] | None,
    positions: list[dict[str, Any]] | None,
    pending: list[dict[str, Any]] | None = None,
    closed: list[Any] | None = None,
) -> dict[str, Any]:
    """Which stored tickets this manager would take. A pending limit or a closed trade is not an orphan."""
    stored = tickets if isinstance(tickets, dict) else {}

    def _ids(rows: list[Any] | None) -> set[int]:
        found = set()
        for pos in rows or []:
            if isinstance(pos, dict):
                raw = pos.get("ticket")
            else:
                raw = pos
            try:
                ticket = int(raw or 0)
            except (TypeError, ValueError):
                continue
            if ticket > 0:
                found.add(ticket)
        return found

    live_ids = _ids(positions)
    pending_ids = _ids(pending)
    closed_ids = _ids(closed)
    managed = []
    private = []
    ignored = []
    orphaned = []
    for key, row in stored.items():
        if not isinstance(row, dict):
            ignored.append({"ticket": key, "why": "not a ticket"})
            continue
        try:
            ticket = int(row.get("ticket") or key)
        except (TypeError, ValueError):
            ticket = 0
        kind = owns(row)
        item = {
            "ticket": ticket,
            "symbol": row.get("symbol") or "",
            "chart": row.get("chart") or "",
            "side": row.get("side") or "",
            "why": kind,
        }
        if kind == "manager":
            managed.append(item)
            if row.get("closed") or ticket in closed_ids or ticket in pending_ids or ticket in live_ids:
                continue
            orphaned.append(dict(item, why="stored ticket is not an open position, a pending limit, or a closed trade"))
        elif kind == "private":
            private.append(item)
        else:
            item["why"] = "blank chart" if not str(row.get("chart") or "").strip() else "no owner"
            ignored.append(item)
    untouched = []
    known = set()
    for row in stored.values():
        if isinstance(row, dict):
            try:
                known.add(int(row.get("ticket") or 0))
            except (TypeError, ValueError):
                continue
    for ticket in live_ids:
        if ticket not in known:
            untouched.append({"ticket": ticket, "why": "not in signal_tickets.json"})
    return {
        "mode": MANAGER_MODE,
        "version": VERSION,
        "managed": managed,
        "private": private,
        "ignored": ignored,
        "orphaned": orphaned,
        "untouched": untouched,
    }


def publish_trend(symbol: str, market: str, at: str | None = None) -> None:
    """The row pass writes the M15 headline. tend only reads it. This is not D1, H4, or H1."""
    name = str(symbol or "").upper()
    if not name:
        return
    try:
        data = json.loads(TREND.read_text(encoding="utf-8"))
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data[name] = {"market": str(market or ""), "source": TREND_SOURCE, "at": at or _stamp()}
    TREND.write_text(json.dumps(data), encoding="utf-8")


def read_trend(symbol: str, now: datetime | None = None) -> str:
    """BULLISH, BEARISH, RANGE, or unknown when the cache is missing or older than TREND_MAX_AGE."""
    try:
        data = json.loads(TREND.read_text(encoding="utf-8"))
    except Exception:
        return "unknown"
    row = data.get(str(symbol or "").upper()) if isinstance(data, dict) else None
    if not isinstance(row, dict):
        return "unknown"
    moment = _when(str(row.get("at") or ""))
    if moment is None:
        return "unknown"
    age = ((now or datetime.now(timezone.utc)) - moment).total_seconds()
    if age > TREND_MAX_AGE:
        return "unknown"
    market = str(row.get("market") or "").upper()
    if market in {"BULLISH", "BEARISH", "RANGE"}:
        return market
    return "unknown"


def alignment(side: str, trend: str) -> str:
    if trend not in {"BULLISH", "BEARISH", "RANGE"}:
        return "unknown"
    if trend == "RANGE":
        return "range"
    if (side == "BUY" and trend == "BULLISH") or (side == "SELL" and trend == "BEARISH"):
        return "with"
    return "counter"


def note_flow(
    symbol: str,
    delta_60s: Any,
    kind: str,
    pulled: Any,
    at: datetime | None = None,
    bid: float | None = None,
    ask: float | None = None,
) -> None:
    """One reading for this symbol. The manager's ladder snapshot is separate from depth_state.

    A bare size_pulled flag has no side. It is stored and it is not an opposing pull.
    """
    name = str(symbol or "").upper()
    if not name:
        return
    moment = at or datetime.now(timezone.utc)
    try:
        delta = float(delta_60s)
    except (TypeError, ValueError):
        delta = None
    if isinstance(delta, float) and delta != delta:
        delta = None
    side_name = pulled if isinstance(pulled, str) and pulled in {"bid", "ask"} else ""
    _FLOW.setdefault(name, []).append({
        "at": _stamp(moment),
        "delta": delta,
        "kind": str(kind or ""),
        "pulled_side": side_name,
        "bid": bid if isinstance(bid, (int, float)) and not isinstance(bid, bool) else None,
        "ask": ask if isinstance(ask, (int, float)) and not isinstance(ask, bool) else None,
    })
    kept = []
    for item in _FLOW[name]:
        when = _when(str(item.get("at") or ""))
        if when is not None and (moment - when).total_seconds() <= CONFIRM_SECONDS:
            kept.append(item)
    _FLOW[name] = kept
    FLOW.write_text(json.dumps(_FLOW), encoding="utf-8")


def _window(symbol: str, now: datetime | None) -> list[dict[str, Any]]:
    moment = now or datetime.now(timezone.utc)
    rows = []
    for item in _FLOW.get(str(symbol or "").upper()) or []:
        when = _when(str(item.get("at") or ""))
        if when is None or (moment - when).total_seconds() > CONFIRM_SECONDS:
            continue
        rows.append(item)
    return rows


def _against_delta(side: str, rows: list[dict[str, Any]]) -> bool:
    deltas = [float(item["delta"]) for item in rows if isinstance(item.get("delta"), (int, float)) and not isinstance(item.get("delta"), bool)]
    if not deltas:
        return False
    latest = deltas[-1]
    return (side == "BUY" and latest < 0) or (side == "SELL" and latest > 0)


def flow_against(symbol: str, side: str, now: datetime | None = None) -> bool:
    """True only after 30 seconds of against deltas, plus an opposing flip or a sided pull.

    One sample is not enough. A zero, a missing delta, or a sample with the trade
    breaks the window. The clock starts again from the next against sample.
    """
    moment = now or datetime.now(timezone.utc)
    rows = _window(symbol, moment)
    if len(rows) < 2:
        return False
    stamped: list[tuple[datetime, dict[str, Any]]] = []
    for item in rows:
        when = _when(str(item.get("at") or ""))
        if when is None:
            return False
        stamped.append((when, item))
    stamped.sort(key=lambda pair: pair[0])
    if (moment - stamped[0][0]).total_seconds() + 1e-9 < CONFIRM_SECONDS:
        return False
    for _when_at, item in stamped:
        if not _delta_against(side, item.get("delta")):
            return False
    opposing = "flip_down" if side == "BUY" else "flip_up"
    want = "bid" if side == "BUY" else "ask"
    return any(
        str(item.get("kind") or "") == opposing or str(item.get("pulled_side") or "") == want
        for _when_at, item in stamped
    )


def flow_price_against(symbol: str, side: str, now: datetime | None = None) -> bool:
    """Shadow only. 60s delta against the trade and the price in this window moved against it. This does not exit."""
    rows = _window(symbol, now)
    if not rows or not _against_delta(side, rows):
        return False
    key = "bid" if side == "BUY" else "ask"
    marks = [float(item[key]) for item in rows if isinstance(item.get(key), (int, float)) and not isinstance(item.get(key), bool)]
    if len(marks) < 2:
        return False
    return marks[-1] < marks[0] if side == "BUY" else marks[-1] > marks[0]


def book_stale(book: Any) -> bool:
    """A missing book is not a reading. An explicit stale flag, a stale reason, or an age over 20s is ignored."""
    if not isinstance(book, dict) or not book:
        return True
    if book.get("fresh") is False:
        return True
    reason = str(book.get("reason") or "")
    if "STALE" in reason.upper():
        return True
    age = book.get("age_seconds")
    if isinstance(age, (int, float)) and not isinstance(age, bool) and float(age) > BOOK_FRESH_SECONDS:
        return True
    return False


def pulled_side(book: Any) -> str:
    """bid or ask when the packet names the side. A bare size_pulled flag is not a side."""
    if not isinstance(book, dict):
        return ""
    raw = book.get("pulled_side")
    if raw is None:
        raw = book.get("size_pulled_side")
    text = str(raw or "").strip().lower()
    if text in {"bid", "buy", "bids"}:
        return "bid"
    if text in {"ask", "sell", "asks"}:
        return "ask"
    return ""


def ladder_flip(symbol: str, book: Any) -> str:
    """flip_up or flip_down from raw futures prices. The previous snapshot is this manager's, not depth_state's.

    Shifted CFD prices are not compared. A level that was not in the previous snapshot is not a flip.
    """
    name = str(symbol or "").upper()
    if not name or book_stale(book) or not isinstance(book, dict):
        return ""
    rows: list[tuple[float, float, float]] = []
    for level in book.get("levels") or []:
        if not isinstance(level, dict):
            continue
        try:
            price = round(float(level.get("price")), 5)
            bid_size = float(level.get("bid_contracts") or 0)
            ask_size = float(level.get("ask_contracts") or 0)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        rows.append((price, bid_size, ask_size))
    prev = _MANAGER_LADDER.get(name) or {}
    bid_gave = False
    ask_gave = False
    for price, bid_size, ask_size in rows:
        old = prev.get(price)
        if not old:
            continue
        if old[0] > 0 and bid_size + 1e-9 < old[0] * 0.7:
            bid_gave = True
        if old[1] > 0 and ask_size + 1e-9 < old[1] * 0.7:
            ask_gave = True
    if rows:
        _MANAGER_LADDER[name] = {price: (bid_size, ask_size) for price, bid_size, ask_size in rows}
    if ask_gave and not bid_gave:
        return "flip_up"
    if bid_gave and not ask_gave:
        return "flip_down"
    return ""


def note_stat(symbol: str, key: str) -> None:
    name = str(symbol or "").upper()
    if not name:
        return
    if not _STATS:
        try:
            loaded = json.loads(STATS.read_text(encoding="utf-8"))
        except Exception:
            loaded = {}
        if isinstance(loaded, dict):
            _STATS.update(loaded)
    row = _STATS.setdefault(name, {"readings": 0, "flips": 0, "windows": 0, "shadow_windows": 0, "stale": 0})
    row[key] = int(row.get(key) or 0) + 1
    try:
        STATS.write_text(json.dumps(_STATS), encoding="utf-8")
    except OSError:
        pass


def flow_stats() -> dict[str, Any]:
    if not _STATS and STATS.exists():
        try:
            loaded = json.loads(STATS.read_text(encoding="utf-8"))
        except Exception:
            loaded = {}
        if isinstance(loaded, dict):
            _STATS.update(loaded)
    return dict(_STATS)


def resolve_position(raw: Any, positions: list[Any] | None, pending: list[Any] | None, deals: list[dict[str, Any]] | None) -> dict[str, Any]:
    """An order id or a deal id is not the position. A pending limit and a closed trade are not orphans."""
    try:
        number = int(raw or 0)
    except (TypeError, ValueError):
        number = 0
    if number <= 0:
        return {"id": 0, "kind": "zero"}

    def _ids(rows: list[Any] | None) -> set[int]:
        found = set()
        for item in rows or []:
            try:
                found.add(int(item.get("ticket") if isinstance(item, dict) else item))
            except (TypeError, ValueError):
                continue
        return found

    if number in _ids(positions):
        return {"id": number, "kind": "position"}
    if number in _ids(pending):
        return {"id": number, "kind": "pending"}
    for deal in deals or []:
        if not isinstance(deal, dict):
            continue
        try:
            deal_id = int(deal.get("deal") or 0)
            order_id = int(deal.get("order") or 0)
            position_id = int(deal.get("position_id") or 0)
        except (TypeError, ValueError):
            continue
        if number not in {deal_id, order_id, position_id} or position_id <= 0:
            continue
        if position_id in _ids(positions):
            return {"id": position_id, "kind": "position"}
        if str(deal.get("entry") or "") in {"out", "out_by"}:
            return {"id": position_id, "kind": "closed"}
        return {"id": position_id, "kind": "position"}
    return {"id": number, "kind": "unresolved"}


def _directed(side: str, entry: float, prices: list[Any]) -> list[float]:
    found = []
    for raw in prices:
        price = _num(raw)
        if price is None or price in found:
            continue
        if side == "BUY" and price > entry:
            found.append(price)
        elif side == "SELL" and price < entry:
            found.append(price)
    found.sort(reverse=(side == "SELL"))
    return found


def _way(side: str, entry: float, target: float, live: float) -> float | None:
    span = (target - entry) if side == "BUY" else (entry - target)
    if span <= 0:
        return None
    moved = (live - entry) if side == "BUY" else (entry - live)
    return moved / span


def _r(side: str, entry: float, stop: float, live: float) -> float | None:
    risk = abs(float(entry) - float(stop))
    if risk <= 0:
        return None
    favor = (live - entry) if side == "BUY" else (entry - live)
    return favor / risk


def _be_stop(side: str, entry: float, spread: float) -> float:
    cost = max(float(spread or 0.0), 0.0)
    if side == "BUY":
        return float(entry) + cost
    return float(entry) - cost


def _tighter(side: str, current: float, proposed: float, live: float | None) -> float | None:
    """A stop only moves in the trade's favour. A wider stop is not returned."""
    if side == "BUY":
        if proposed <= current + 1e-12:
            return None
        if live is not None and proposed >= live:
            return None
        return proposed
    if proposed >= current - 1e-12:
        return None
    if live is not None and proposed <= live:
        return None
    return proposed


def _near(entry: float, first: float, live: float, level: float) -> bool:
    room = abs(float(first) - float(entry)) * NEAR_FRACTION
    if room <= 0:
        return False
    return abs(float(live) - float(level)) <= room + 1e-9


def _leave(why: str, **extra: Any) -> dict[str, Any]:
    out = {"action": "leave", "why": why, "partial": None, "stop": None, "target": None}
    out.update(extra)
    return out


def _adviser_with(symbol: str, bars: dict[str, Any], side: str, now: datetime) -> bool | None:
    """True when the adviser is with the trade, False when it has flipped against, None when it is unknown or a range."""
    from zeus3.v19.adviser import advise

    reading = advise(symbol, bars, now)
    state = str(reading.get("side") or "unknown")
    day = reading.get("day")
    if state == "unknown":
        return None
    if reading.get("speed") == "fast":
        if day in (None, "", "unknown", "range") or state == "range":
            return None
        if day != state:
            return False
        if state == "up":
            return True if side == "BUY" else False
        if state == "down":
            return True if side == "SELL" else False
        return None
    if state == "range":
        return None
    if state == "up":
        return True if side == "BUY" else False
    if state == "down":
        return True if side == "SELL" else False
    return None


def _closed_through(side: str, chart: str, level: Any, bars: dict[str, Any]) -> bool:
    """The last closed bar went back through the level. SWING and INTERDAY use the 4-hour close. The others use 15 minutes."""
    base = _base_chart(chart)
    if base in {"SWING", "INTERDAY"}:
        series = bars.get("H4") or []
    elif base in {"UNFINISHED", "PULLBACK", "SWEEP"}:
        series = bars.get("M15") or []
    else:
        return False
    if not isinstance(series, list) or len(series) < 2:
        return False
    closed = series[-2]
    if not isinstance(closed, dict):
        return False
    try:
        close = float(closed.get("close"))
        price = float(level)
    except (TypeError, ValueError):
        return False
    if side == "BUY":
        return close < price
    if side == "SELL":
        return close > price
    return False


def _read_structure_bars(host: Any, symbol: str) -> dict[str, list[Any]] | None:
    try:
        from zeus3.v19.signals_page import _bars
    except Exception:
        return None
    found: dict[str, list[Any]] = {}
    try:
        for name in ("M5", "M15", "H4"):
            found[name] = list(_bars(host, symbol, name, 120, 80) or [])
    except Exception:
        return None
    return found


def structure_break(
    symbol: str,
    side: str,
    chart: str,
    level: Any,
    bars: dict[str, Any] | None,
    favor: float | None,
    best: float | None,
    now: datetime | None = None,
) -> bool:
    """The adviser flipped against, price closed back through the level, or half the best open profit was given back and the adviser is no longer with the trade."""
    if not isinstance(bars, dict):
        return False
    moment = now or datetime.now(timezone.utc)
    adviser = _adviser_with(symbol, bars, side, moment)
    closed = _closed_through(side, chart, level, bars)
    gave = False
    try:
        peak = float(best) if best is not None else None
        live = float(favor) if favor is not None else None
    except (TypeError, ValueError):
        peak = None
        live = None
    if peak is not None and live is not None and peak > 0 and live <= peak * 0.5 and adviser is not True:
        gave = True
    return bool(adviser is False or closed or gave)


def decide(
    side: str,
    entry: float,
    original_stop: float,
    targets: list[Any],
    bid: float | None,
    ask: float | None,
    state: str,
    hit: str,
    chart: str = "",
    trend: str = "unknown",
    against_seconds: float = 0.0,
    spread: float = 0.0,
    thin: bool = False,
    next_level: float | None = None,
    just_partial: bool = False,
    current_stop: float | None = None,
    *,
    structure_fail: bool = False,
    closed_through: bool = False,
    gave_back: bool = False,
    adviser_with: bool | None = None,
    play: str = "",
) -> dict[str, Any]:
    """Hold, bank, or take half. There is no fixed 0.5R partial.

    R is the fill against the original stop. The exit price is the bid on a buy and the ask on a sell, so the spread is in the number.
    The early exit needs the window and at least MIN_EXIT_R. next_level is not used: that rule needed the same window, so it never changed the result.
    """
    name = str(chart or "")
    live = bid if side == "BUY" else ask
    if side not in {"BUY", "SELL"} or live is None:
        return _leave("No live price. The ticket stays.")
    if state in {"", "missing"}:
        return _leave("The book is missing. The broker stop and target stay.")
    fill = float(entry)
    stop = float(original_stop)
    ladder = _directed(side, fill, list(targets or []))
    first = ladder[0] if ladder else None
    second = ladder[1] if len(ladder) > 1 else None
    last = ladder[-1] if ladder else None
    way = _way(side, fill, first, float(live)) if first is not None else None
    current_r = _r(side, fill, stop, float(live))
    align = alignment(side, trend)
    confirmed = bool(against_seconds)
    enough = current_r is not None and current_r + 1e-12 >= MIN_EXIT_R
    opposite = (side == "BUY" and hit == "SELLERS") or (side == "SELL" and hit == "BUYERS")
    base = {
        "r": None if current_r is None else round(current_r, 4),
        "way": None if way is None else round(way, 4),
        "trend": align,
        "book": state,
        "original_stop": stop,
    }
    if _is_add(name):
        base["conflict"] = ADD_CONFLICT
    if just_partial:
        confirmed = False
    base_name = _base_chart(name)
    kind = str(play or "")
    stop_hit = (side == "BUY" and float(live) <= stop) or (side == "SELL" and float(live) >= stop)
    if base_name == "SWING":
        if stop_hit:
            return _leave("The original stop is the exit. Full loss.", **base)
        if structure_fail:
            return _leave("The structure failed. The ticket comes off.", action="bank", **base)
        return _leave("The structure is still with it. The ticket stays.", **base)
    if base_name == "SCALP":
        if confirmed and (state == "against" or opposite):
            return _leave("The book has been against the scalp. The ticket comes off.", action="bank", **base)
        if first is not None and way is not None and way + 1e-12 >= 1.0:
            return _leave("The scalp target printed. The whole ticket comes off.", action="bank", **base)
        return _leave("The scalp stays. The 30-second window has not closed and the target has not printed.", **base)
    if kind == "break":
        if opposite or state == "against":
            return _leave("The book flipped. The break comes off.", action="bank", **base)
        if closed_through:
            return _leave("Price closed back through the level. The break comes off.", action="bank", **base)
        if first is not None and way is not None and way + 1e-12 >= 1.0:
            return _leave("The next zone printed. The break comes off.", action="bank", **base)
        return _leave("Held for the next zone.", **base)
    if kind == "hold" or base_name in {"EXTREME", "PULLBACK", "UNFINISHED"}:
        if base_name == "EXTREME" and structure_fail:
            return _leave("The structure failed. The ticket comes off.", action="bank", **base)
        under = first is None or way is None or way + 1e-12 < 1.0
        if current_r is not None and current_r + 1e-12 >= 1.0 and under and not just_partial:
            proposed = float(fill)
            current = float(current_stop) if current_stop is not None else stop
            return {
                "action": "part",
                "why": "At 1R and still under the target. Half off. The stop on the rest is the entry.",
                "partial": 50,
                "stop": _tighter(side, current, proposed, float(live)),
                "target": first,
                **base,
            }
        if first is not None and way is not None and way + 1e-12 >= 1.0:
            return _leave("The target printed. The ticket comes off.", action="bank", **base)
        stalled = state in {"quiet", "stall"} or hit in {"", "QUIET"}
        if (not just_partial) and current_r is not None and current_r + 1e-12 >= 1.0 and (opposite or state == "against" or stalled):
            return _leave("The book flipped or stalled. The rest comes off.", action="bank", **base)
        return _leave("The hold stays.", **base)
    if base_name == "SWEEP":
        alt = decide(
            side, fill, stop, ladder, bid, ask, state, hit, "", trend, confirmed, spread, thin, next_level, just_partial, current_stop,
        )
        if last is not None and way is not None and _way(side, fill, last, float(live)) is not None and _way(side, fill, last, float(live)) + 1e-12 >= 1.0:
            return _leave("The last sweep target printed. The sweep comes off.", action="bank", shadow=alt, **base)
        return _leave("Held for the last target.", shadow=alt, **base)
    if base_name in STRUCTURE_ROWS:
        failed = bool(structure_fail or closed_through or gave_back or adviser_with is False)
        stop_hit = (side == "BUY" and float(live) <= stop) or (side == "SELL" and float(live) >= stop)
        if stop_hit:
            return _leave("The original stop is the exit. Full loss.", **base)
        if failed and enough:
            return _leave("In profit, and the structure failed. The ticket comes off.", action="bank", **base)
        if failed:
            return _leave("Not yet 0.5R. The original stop is the exit.", **base)
        if current_r is not None and current_r + 1e-12 >= 1.0:
            proposed = float(fill)
            current = float(current_stop) if current_stop is not None else stop
            moved = _tighter(side, current, proposed, float(live))
            return {
                "action": "part",
                "why": "At 1R. Half off. The stop on the rest is the entry.",
                "partial": 50,
                "stop": moved,
                "target": second or first,
                **base,
            }
        if current_r is not None and current_r > 0:
            return _leave("In profit. The structure is still with it. Hold.", **base)
        return _leave("The structure is still with it. The ticket stays.", **base)
    if confirmed and enough and (state == "against" or opposite):
        return _leave("The book has been against the trade, and the open profit is at least the minimum. The ticket comes off.", action="bank", **{k: v for k, v in base.items()})
    if base_name == "SCALP" and first is not None and way is not None and way + 1e-12 >= 1.0:
        return _leave("The scalp target printed. The whole ticket comes off.", action="bank", **base)
    if way is None or way + 1e-12 < DECISION_WAY:
        return _leave("Before the first target. The ticket stays.", **base)
    runner = (
        second is not None
        and thin
        and state != "against"
        and align != "counter"
        and base_name != "SCALP"
        and base_name not in STRUCTURE_ROWS
        and base_name != "SWEEP"
    )
    if not runner:
        return _leave("At the first target. No runner. The ticket comes off.", action="bank", **base)
    proposed = _be_stop(side, fill, spread)
    current = float(current_stop) if current_stop is not None else stop
    moved = _tighter(side, current, proposed, float(live))
    return {
        "action": "part",
        "why": "At 90% of the first target. Half off. The rest is for the next target.",
        "partial": 50,
        "stop": moved,
        "target": second,
        **base,
    }


def _alternatives(side: str, entry: float, stop: float, targets: list[float], live: float | None) -> dict[str, Any]:
    """Planned distances are not outcomes. An outcome is written only when that alternative would have exited."""
    first = targets[0] if targets else None
    second = targets[1] if len(targets) > 1 else None

    def at(level: float | None) -> float | None:
        if level is None or live is None:
            return None
        value = _r(side, entry, stop, level)
        return None if value is None else round(value, 4)

    planned = {
        "hold_tp1": at(first),
        "hold_tp2": at(second),
        "half_0.5": 0.5,
        "half_1": 1.0,
    }
    outcome: dict[str, Any] = {}
    if live is None:
        return {"planned": planned, "outcome": outcome}
    current = _r(side, entry, stop, live)
    stop_hit = (side == "BUY" and live <= stop) or (side == "SELL" and live >= stop)
    if stop_hit:
        stopped = _r(side, entry, stop, stop)
        stopped = None if stopped is None else round(stopped, 4)
        outcome = {"hold_tp1": stopped, "hold_tp2": stopped, "half_0.5": stopped, "half_1": stopped, "which": "stop"}
        return {"planned": planned, "outcome": outcome}
    if first is not None and ((side == "BUY" and live >= first) or (side == "SELL" and live <= first)):
        outcome["hold_tp1"] = at(first)
    if second is not None and ((side == "BUY" and live >= second) or (side == "SELL" and live <= second)):
        outcome["hold_tp2"] = at(second)
    if current is not None and current + 1e-12 >= 0.5:
        outcome["half_0.5"] = 0.5
    if current is not None and current + 1e-12 >= 1.0:
        outcome["half_1"] = 1.0
    return {"planned": planned, "outcome": outcome}


def bar_outcome(side: str, entry: float, stop: float, targets: list[float], bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Walk bars after the fill. Stop and target in the same bar counts as the stop."""
    first = targets[0] if targets else None
    for bar in bars:
        try:
            lo = float(bar.get("low"))
            hi = float(bar.get("high"))
        except (TypeError, ValueError):
            continue
        stop_in = lo <= float(stop) <= hi
        target_in = first is not None and lo <= float(first) <= hi
        if stop_in:
            value = _r(side, entry, stop, float(stop))
            return {"which": "stop", "price": float(stop), "r": None if value is None else round(value, 4)}
        if target_in:
            value = _r(side, entry, stop, float(first))
            return {"which": "target", "price": float(first), "r": None if value is None else round(value, 4)}
    return None


def other_modifiers() -> list[str]:
    """Every path that can still change a broker position. Shadow mode does not turn these off."""
    return [
        "private_book: close, partial, aim, and break-even on its own tickets. A wider stop is refused.",
        "signals_page._run_manage: advice only. It does not close, partial, or move a stop.",
        "signals_page._protect_quick: advice only. It does not send a break-even.",
        "signals_page._sweep_restop: does not move a ticket the manager owns. A wider stop is refused. A manual ticket can still be aimed.",
        "signals_page._sweep_scratch_fill: does not close a ticket the manager owns. A manual ticket can still be closed.",
        "the page sweepRestop: does not modify a ticket the manager owns. A wider stop is refused.",
        "signals_page.protect_extreme_tickets: advice only on a ticket the manager owns. Another ticket can still be locked.",
        "the leave trail: advice only on a ticket the manager owns. Another ticket can still partial, close, or trail.",
        "trailing_runtime: an armed trail keeps running. It does not widen a stop and it does not act on a ticket the manager owns.",
        "a clicked partial, break-even, close, or stop edit still sends. A wider stop is refused.",
        "telegram_alert: cancel, and partial or close after CONFIRM, still send.",
        "the manager, when it is later turned live, can close, partial, or aim its own ticket. A wider stop is refused. Shadow sends nothing.",
        "signals_page._ticket_by_volume and order_send: the broker write. A wider stop is refused before the send.",
        "web.py owner-order submit: a manual order still sends.",
    ]


def _move_stop(link: Any, ticket: int, side: str, entry: float, current: float | None, proposed: Any, target: Any) -> tuple[bool, bool]:
    """(moved, refused). A wider stop is not sent. This is the check the live manager uses."""
    from zeus3.v19.desk_rules import refuse_wider

    if proposed is not None and target is not None and refuse_wider(ticket, side, entry, current, proposed):
        return False, True
    if proposed is None or target is None:
        return False, False
    return bool(link.aim(ticket, float(proposed), float(target))), False


def _seconds(since: str, now: datetime) -> float:
    moment = _when(since)
    if moment is None:
        return 0.0
    return max(0.0, (now - moment).total_seconds())


def split_half(volume: float | None, step: float | None, minimum: float | None) -> dict[str, Any]:
    """Half and the piece left, on the broker step. below is true only when one of those is under the minimum."""
    if volume is None or step is None or minimum is None or volume <= 0 or step <= 0:
        return {"known": False, "below": False, "half": None, "left": None}
    half = round(int((float(volume) * 0.5) / float(step) + 1e-9) * float(step), 8)
    left = round(float(volume) - half, 8)
    below = half <= 0 or half + 1e-12 < float(minimum) or (left > 1e-12 and left + 1e-12 < float(minimum))
    return {"known": True, "below": below, "half": half, "left": left}


def _volume_limits(host: Any, symbol: str, pos: dict[str, Any]) -> tuple[float | None, float | None]:
    step = _num(pos.get("volume_step"))
    minimum = _num(pos.get("volume_min"))
    if step is not None and minimum is not None:
        return step, minimum
    try:
        from zeus3.v19.signals_page import _execution_mt5

        mt5 = _execution_mt5(host)
        info = mt5.symbol_info(symbol) if mt5 is not None and hasattr(mt5, "symbol_info") else None
    except Exception:
        info = None
    if info is not None:
        if step is None:
            step = _num(getattr(info, "volume_step", None))
        if minimum is None:
            minimum = _num(getattr(info, "volume_min", None))
    return step, minimum


def _fresh_volume(link: Any, ticket: int, pos: dict[str, Any]) -> float | None:
    reader = getattr(link, "read_volume", None)
    if callable(reader):
        try:
            return _num(reader(ticket))
        except Exception:
            return _num(pos.get("volume"))
    return _num(pos.get("volume"))


def read_broker_history(host: Any, symbol: str, now: datetime) -> dict[str, Any]:
    """Deals and orders for this symbol. No terminal is not a failure. A thrown read is a failure. Rate limited."""
    hook = getattr(host, "history", None)
    if callable(hook):
        try:
            got = hook(symbol)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "deals": [], "orders": []}
        return got if isinstance(got, dict) else {"ok": False, "error": "history hook failed", "deals": [], "orders": []}
    name = str(symbol or "").upper()
    prior = _HISTORY_AT.get(name)
    if prior is not None and (now - prior).total_seconds() < HISTORY_SECONDS:
        cached = _HISTORY_CACHE.get(name)
        if isinstance(cached, dict):
            return cached
    try:
        from zeus3.v19.signals_page import _execution_mt5

        mt5 = _execution_mt5(host)
    except Exception:
        mt5 = None
    if mt5 is None or not hasattr(mt5, "history_deals_get"):
        return {"ok": True, "skipped": True, "deals": [], "orders": []}
    try:
        start = now - timedelta(days=5)
        deals_raw = mt5.history_deals_get(start, now)
        orders_raw = mt5.history_orders_get(start, now) if hasattr(mt5, "history_orders_get") else []
    except Exception as exc:
        return {"ok": False, "error": str(exc), "deals": [], "orders": []}
    if deals_raw is None:
        try:
            err = str(mt5.last_error())
        except Exception:
            err = "history returned nothing"
        return {"ok": False, "error": err or "history returned nothing", "deals": [], "orders": []}
    deals: list[dict[str, Any]] = []
    for deal in list(deals_raw or []):
        try:
            deals.append({
                "deal": int(getattr(deal, "ticket", 0) or 0),
                "order": int(getattr(deal, "order", 0) or 0),
                "position_id": int(getattr(deal, "position_id", 0) or 0),
                "entry": "out" if int(getattr(deal, "entry", -1) or -1) == 1 else "in",
                "symbol": str(getattr(deal, "symbol", "") or ""),
            })
        except (TypeError, ValueError):
            continue
    orders: list[dict[str, Any]] = []
    for order in list(orders_raw or []):
        try:
            order_id = int(getattr(order, "ticket", 0) or 0)
            position_id = int(getattr(order, "position_id", 0) or 0)
        except (TypeError, ValueError):
            continue
        orders.append({"order": order_id, "position_id": position_id})
        if position_id > 0:
            deals.append({"deal": 0, "order": order_id, "position_id": position_id, "entry": "in"})
    found = {"ok": True, "skipped": False, "deals": deals, "orders": orders}
    _HISTORY_AT[name] = now
    _HISTORY_CACHE[name] = found
    return found


def relink_tickets(
    saved: dict[str, Any],
    positions: list[Any] | None,
    pending: list[Any] | None,
    deals: list[dict[str, Any]] | None,
) -> bool:
    """Rewrite a stored order or deal id to the position id. A pending or closed id is left as it is."""
    changed = False
    for key, row in list(saved.items()):
        if not isinstance(row, dict) or owns(row) != "manager":
            continue
        found = resolve_position(row.get("ticket") or key, positions, pending, deals)
        if found.get("kind") != "position":
            continue
        new_id = int(found.get("id") or 0)
        try:
            old = int(row.get("ticket") or key)
        except (TypeError, ValueError):
            old = 0
        if new_id <= 0 or new_id == old:
            continue
        if str(new_id) in saved and str(new_id) != str(key):
            continue
        saved.pop(str(key), None)
        row["ticket"] = new_id
        row["resolved_from"] = old
        saved[str(new_id)] = row
        changed = True
    return changed


def read_m1(host: Any, symbol: str) -> list[dict[str, Any]]:
    hook = getattr(host, "m1", None)
    if callable(hook):
        got = hook(symbol)
        return [item for item in got if isinstance(item, dict)] if isinstance(got, list) else []
    try:
        from zeus3.v19.signals_page import _execution_mt5

        mt5 = _execution_mt5(host)
    except Exception:
        return []
    if mt5 is None or not hasattr(mt5, "copy_rates_from_pos"):
        return []
    try:
        rates = mt5.copy_rates_from_pos(symbol, getattr(mt5, "TIMEFRAME_M1", 1), 0, 120)
    except Exception:
        return []
    bars = []
    for rate in list(rates or []):
        try:
            bars.append({"time": int(rate["time"]), "low": float(rate["low"]), "high": float(rate["high"])})
        except Exception:
            continue
    return bars


def _load_outcomes() -> dict[str, Any]:
    try:
        data = json.loads(OUTCOMES.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _save_outcomes(data: dict[str, Any]) -> None:
    OUTCOMES.write_text(json.dumps(data), encoding="utf-8")


def _outcome_row(track: dict[str, Any], name: str, alt: dict[str, Any]) -> None:
    line = {
        "event": "OUTCOME",
        "at": alt.get("at"),
        "ticket": track.get("ticket"),
        "symbol": track.get("symbol"),
        "side": track.get("side"),
        "alternative": name,
        "which": alt.get("which"),
        "price": alt.get("price"),
        "r": alt.get("r"),
        "first": alt.get("first"),
        "second": alt.get("second"),
    }
    with OUTCOME_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def _price_r(side: str, entry: float, stop: float, multiple: float) -> float:
    risk = abs(entry - stop)
    if side == "BUY":
        return entry + risk * multiple
    return entry - risk * multiple


def ensure_track(row: dict[str, Any], spread: float, at: str) -> None:
    try:
        ticket = int(row.get("ticket") or 0)
    except (TypeError, ValueError):
        return
    if ticket <= 0 or owns(row) != "manager":
        return
    data = _load_outcomes()
    key = str(ticket)
    if key in data:
        return
    side = _side(str(row.get("side") or ""))
    entry = _num(row.get("entry"))
    stop = _num(row.get("original_stop")) or _num(row.get("stop"))
    if side not in {"BUY", "SELL"} or entry is None or stop is None:
        return
    targets = []
    for price in row.get("targets") or []:
        number = _num(price)
        if number is not None and ((side == "BUY" and number > entry) or (side == "SELL" and number < entry)):
            targets.append(number)
    targets.sort(reverse=(side == "SELL"))
    data[key] = {
        "ticket": ticket,
        "symbol": str(row.get("symbol") or ""),
        "side": side,
        "entry": entry,
        "stop": stop,
        "targets": targets,
        "spread": float(spread or 0),
        "opened": at,
        "real_open": True,
        "real_closed": "",
        "last_bar": 0,
        "alts": {
            "hold_tp1": {"state": "open"},
            "hold_tp2": {"state": "open"},
            "half_0.5": {"state": "open", "first": None, "second": None},
            "half_1": {"state": "open", "first": None, "second": None},
        },
    }
    _save_outcomes(data)


def _finish_alt(track: dict[str, Any], name: str, which: str, price: float | None, r: float | None, at: str) -> None:
    alt = track["alts"][name]
    if alt.get("state") == "done":
        return
    alt.update({"state": "done", "which": which, "price": price, "r": None if r is None else round(float(r), 4), "at": at})
    _outcome_row(track, name, alt)


def _advance_track(track: dict[str, Any], stop_in: bool, reached, at: str) -> None:
    """reached(price) is true when that price traded on the exit side. Stop in the same bar wins."""
    side = track["side"]
    entry = float(track["entry"])
    stop = float(track["stop"])
    targets = list(track.get("targets") or [])
    first = targets[0] if targets else None
    second = targets[1] if len(targets) > 1 else None

    def hold(name: str, target: float | None) -> None:
        alt = track["alts"][name]
        if alt.get("state") == "done":
            return
        if target is None:
            _finish_alt(track, name, "no target", None, None, at)
            return
        if stop_in:
            _finish_alt(track, name, "stop", stop, -1.0, at)
        elif reached(target):
            value = _r(side, entry, stop, target)
            _finish_alt(track, name, "target", target, value, at)

    hold("hold_tp1", first)
    hold("hold_tp2", second)

    def half(name: str, multiple: float, runner: float | None) -> None:
        alt = track["alts"][name]
        if alt.get("state") == "done":
            return
        level = _price_r(side, entry, stop, multiple)
        if alt.get("first") is None:
            if stop_in:
                alt["first"] = -1.0
                alt["second"] = -1.0
                _finish_alt(track, name, "stop", stop, -1.0, at)
                return
            if not reached(level):
                return
            alt["first"] = multiple
        if alt.get("second") is None:
            if runner is None:
                _finish_alt(track, name, "no target", None, alt.get("first"), at)
                return
            if stop_in:
                alt["second"] = -1.0
            elif reached(runner):
                value = _r(side, entry, stop, runner)
                alt["second"] = None if value is None else round(value, 4)
            else:
                return
            first_r = float(alt["first"])
            second_r = float(alt["second"])
            _finish_alt(track, name, "both", runner if not stop_in else stop, (first_r + second_r) / 2.0, at)

    half("half_0.5", 0.5, first)
    half("half_1", 1.0, second if second is not None else first)


def advance_price(track: dict[str, Any], price: float, at: str) -> None:
    side = track["side"]
    stop = float(track["stop"])
    stop_in = (side == "BUY" and price <= stop) or (side == "SELL" and price >= stop)

    def reached(level: float) -> bool:
        if stop_in:
            return False
        return price >= level if side == "BUY" else price <= level

    _advance_track(track, stop_in, reached, at)


def advance_bar(track: dict[str, Any], bar: dict[str, Any], at: str) -> None:
    """M1 bid high and low. A sell is marked on the ask, which is the bid plus the spread. Stop wins a shared bar."""
    try:
        lo = float(bar.get("low"))
        hi = float(bar.get("high"))
    except (TypeError, ValueError):
        return
    side = track["side"]
    stop = float(track["stop"])
    spread = float(track.get("spread") or 0)
    if side == "BUY":
        stop_in = lo <= stop

        def reached(level: float) -> bool:
            return not stop_in and hi >= level
    else:
        stop_in = hi + spread >= stop

        def reached(level: float) -> bool:
            return not stop_in and lo + spread <= level

    _advance_track(track, stop_in, reached, at)


def follow_outcomes(
    symbol: str,
    saved: dict[str, Any],
    open_ids: set[int],
    bid: float | None,
    ask: float | None,
    spread: float,
    bars: list[dict[str, Any]] | None,
    now: datetime,
) -> None:
    """One record per ticket. Each alternative is followed until it exits or 48 hours after the real close."""
    stamp = _stamp(now)
    for row in saved.values():
        if isinstance(row, dict) and str(row.get("symbol") or "").upper() == symbol and owns(row) == "manager":
            ensure_track(row, spread, stamp)
    data = _load_outcomes()
    changed = False
    for key, track in data.items():
        if str(track.get("symbol") or "").upper() != symbol or not isinstance(track, dict):
            continue
        try:
            ticket = int(track.get("ticket") or key)
        except (TypeError, ValueError):
            continue
        if track.get("real_open") and ticket not in open_ids:
            track["real_open"] = False
            track["real_closed"] = track.get("real_closed") or stamp
            changed = True
        if bid is not None and ask is not None:
            price = float(bid) if track.get("side") == "BUY" else float(ask)
            advance_price(track, price, stamp)
            changed = True
        for bar in bars or []:
            try:
                bar_time = int(bar.get("time") or 0)
            except (TypeError, ValueError):
                bar_time = 0
            if bar_time and bar_time <= int(track.get("last_bar") or 0):
                continue
            advance_bar(track, bar, stamp)
            if bar_time:
                track["last_bar"] = bar_time
            changed = True
        closed_at = _when(str(track.get("real_closed") or ""))
        if closed_at is not None and (now - closed_at).total_seconds() >= OUTCOME_EXPIRE_HOURS * 3600:
            for name, alt in (track.get("alts") or {}).items():
                if isinstance(alt, dict) and alt.get("state") != "done":
                    _finish_alt(track, name, "expired", None, None, stamp)
                    changed = True
    if changed:
        _save_outcomes(data)


def outcome_report() -> dict[str, Any]:
    """One finished row per alternative. Open alternatives are listed and are not averaged."""
    done = []
    if OUTCOME_LOG.exists():
        for raw in OUTCOME_LOG.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(raw)
            except Exception:
                continue
            if isinstance(item, dict) and item.get("event") == "OUTCOME":
                done.append(item)
    open_rows = []
    for track in _load_outcomes().values():
        if not isinstance(track, dict):
            continue
        for name, alt in (track.get("alts") or {}).items():
            if isinstance(alt, dict) and alt.get("state") != "done":
                open_rows.append({"ticket": track.get("ticket"), "alternative": name, "state": "open"})
    return {"finished": done, "open": open_rows}


def simulate_outcomes() -> dict[str, Any]:
    """A fixed gold-like buy. Bar 2 pays the first half. Bar 3 contains the stop and the target, so the stop wins."""
    if OUTCOMES.exists():
        OUTCOMES.unlink()
    if OUTCOME_LOG.exists():
        OUTCOME_LOG.unlink()
    row = {
        "ticket": 501,
        "symbol": "XAUUSD",
        "chart": "UNFINISHED",
        "owner": "manager",
        "side": "BUY",
        "entry": 100,
        "stop": 98,
        "original_stop": 98,
        "targets": [104, 110],
    }
    start = datetime(2026, 12, 31, tzinfo=timezone.utc)
    ensure_track(row, 0.1, _stamp(start))
    bars = [
        {"time": 1, "low": 99.5, "high": 100.4},
        {"time": 2, "low": 99.6, "high": 101.2},
        {"time": 3, "low": 97.0, "high": 105.0},
    ]
    follow_outcomes("XAUUSD", {"501": row}, {501}, None, None, 0.1, bars[:2], start)
    follow_outcomes("XAUUSD", {"501": row}, set(), None, None, 0.1, bars, start + timedelta(minutes=5))
    return outcome_report()


def tend(host: Any, positions_of: Any = None, view_of: Any = None, now: datetime | None = None) -> dict[str, Any]:
    from zeus3.v19.book_amend import book_state
    from zeus3.v19.desk_rules import _load_tickets
    from zeus3.v19.private_book import _HostBook

    moment = now or datetime.now(timezone.utc)
    stamp = _stamp(moment)
    saved = _load_tickets()
    memory = _load_state()
    link = _HostBook(host)
    if positions_of is None or view_of is None:
        from zeus3.v19.signals_engine import depth_state
        from zeus3.v19.signals_page import _open_view, _positions
    report = ownership_map(saved, [])
    seen_positions: list[dict[str, Any]] = []
    positions_failed = False
    history_failed = False
    for symbol in MANAGED:
        if view_of is None:
            try:
                bid, ask, book = _open_view(host, symbol)
            except Exception:
                continue
            view = depth_state(symbol, book, bid, ask)
        else:
            try:
                bid, ask, book, view = view_of(symbol)
            except Exception:
                continue
        if positions_of is None:
            positions = _positions(host, symbol)
            if getattr(_positions, "last_error", ""):
                positions_failed = True
        else:
            got = positions_of(symbol)
            if isinstance(got, dict) and got.get("ok") is False:
                positions_failed = True
                positions = list(got.get("rows") or [])
            else:
                positions = list(got or [])
        for pos in positions or []:
            if isinstance(pos, dict):
                seen_positions.append(pos)
        try:
            history = read_broker_history(host, symbol, moment)
        except Exception as exc:
            history = {"ok": False, "error": str(exc), "deals": [], "orders": []}
        if history.get("ok") is False:
            history_failed = True
        pending_here = [pos for pos in positions or [] if isinstance(pos, dict) and str(pos.get("working") or "") == "limit"]
        opened_here = [pos for pos in positions or [] if isinstance(pos, dict) and str(pos.get("working") or "") == "position"]
        if relink_tickets(saved, opened_here, pending_here, history.get("deals") or []):
            from zeus3.v19.desk_rules import _save_tickets

            _save_tickets(saved)
        trend = read_trend(symbol, moment)
        if book_stale(book):
            note_stat(symbol, "stale")
            kind = ""
            side_pulled = ""
        else:
            kind = ladder_flip(symbol, book)
            side_pulled = pulled_side(book)
            note_flow(
                symbol,
                book.get("delta_60s") if isinstance(book, dict) else None,
                kind,
                side_pulled,
                moment,
                bid if isinstance(bid, (int, float)) and not isinstance(bid, bool) else None,
                ask if isinstance(ask, (int, float)) and not isinstance(ask, bool) else None,
            )
            try:
                from zeus3.v19.market_brief import note_actor

                note_actor(symbol, kind, side_pulled, moment)
            except Exception:
                pass
            note_stat(symbol, "readings")
            if kind in {"flip_up", "flip_down"}:
                note_stat(symbol, "flips")
        open_ids: set[int] = set()
        for pos in positions or []:
            if not isinstance(pos, dict) or str(pos.get("working") or "") != "position":
                continue
            try:
                ticket = int(pos.get("ticket") or 0)
            except (TypeError, ValueError):
                continue
            if ticket > 0:
                open_ids.add(ticket)
            row = saved.get(str(ticket))
            if owns(row) != "manager":
                continue
            side = _side(str(pos.get("side") or row.get("side") or ""))
            fill = _num(pos.get("price_open"))
            original = _num(row.get("original_stop")) or _num(row.get("stop"))
            broker_stop = _num(pos.get("stop_loss"))
            if side not in {"BUY", "SELL"} or fill is None or original is None:
                continue
            targets = _directed(side, fill, list(row.get("targets") or []))
            chart = str(row.get("chart") or "")
            state = str((view or {}).get("state") or "") or book_state(side, view or {}, book)
            hit = str((view or {}).get("hit") or "")
            prior = memory.get(str(ticket)) if isinstance(memory.get(str(ticket)), dict) else {}
            confirmed = flow_against(symbol, side, moment)
            if confirmed:
                note_stat(symbol, "windows")
            shadow_window = flow_price_against(symbol, side, moment)
            if shadow_window:
                note_stat(symbol, "shadow_windows")
            partial_age = _seconds(str(prior.get("partial_at") or ""), moment) if prior.get("partial_at") else CONFIRM_SECONDS
            adviser_flag = True if alignment(side, trend) == "with" else False if alignment(side, trend) == "counter" else None
            failed = False
            live_favor = None
            if side == "BUY" and isinstance(bid, (int, float)) and not isinstance(bid, bool):
                live_favor = float(bid) - float(fill)
            elif side == "SELL" and isinstance(ask, (int, float)) and not isinstance(ask, bool):
                live_favor = float(fill) - float(ask)
            if _base_chart(chart) in STRUCTURE_ROWS or _base_chart(chart) == "SWEEP":
                bars = _read_structure_bars(host, symbol)
                if bars is not None:
                    try:
                        previous_best = float(prior.get("best_favor")) if prior.get("best_favor") is not None else None
                    except (TypeError, ValueError):
                        previous_best = None
                    failed = structure_break(symbol, side, chart, row.get("level"), bars, live_favor, previous_best, moment)
                    adviser_flag = _adviser_with(symbol, bars, side, moment)
            if live_favor is not None and live_favor > 0:
                try:
                    peak = float(prior.get("best_favor")) if prior.get("best_favor") is not None else live_favor
                except (TypeError, ValueError):
                    peak = live_favor
                prior["best_favor"] = max(peak, live_favor)
            call = decide(
                side,
                fill,
                original,
                targets,
                bid,
                ask,
                state,
                hit,
                chart,
                trend,
                confirmed,
                abs(float(ask or 0) - float(bid or 0)) if bid is not None and ask is not None else 0.0,
                bool((view or {}).get("thin")),
                _num((view or {}).get("next_level")),
                partial_age < CONFIRM_SECONDS,
                broker_stop if broker_stop is not None else original,
                structure_fail=failed,
                adviser_with=adviser_flag,
                play=str(row.get("book_play") or ""),
            )
            action = str(call.get("action") or "leave")
            why = str(call.get("why") or "")
            running = manager_mode()
            mode = "live" if running == "live" else MANAGER_MODE
            accepted = False
            fails = int(prior.get("fails") or 0)
            if mode != "live" or action == "leave":
                done = "Shadow. Nothing sent." if mode != "live" else "Left."
                text = why + " " + done
            else:
                link.last_error = ""
                ok = False
                refused_wider = False
                current_stop = broker_stop if broker_stop not in (None, 0) else original
                if action == "bank":
                    ok = bool(link.close_ticket(ticket, pos))
                    done = "Closed." if ok else "The close was not accepted."
                elif action == "part":
                    if prior.get("partial_done"):
                        moved = False
                        if call.get("stop") is not None and call.get("target") is not None:
                            moved, refused_wider = _move_stop(link, ticket, side, fill, current_stop, call.get("stop"), call.get("target"))
                        if refused_wider:
                            done = "Refused. The stop would be wider. Nothing was sent."
                        elif moved:
                            prior["stop_moved"] = True
                            ok = True
                            done = "The stop moved. The half was not sent again."
                        else:
                            done = "The stop was not moved. The half was not sent again."
                    else:
                        step, minimum = _volume_limits(host, symbol, pos)
                        check = split_half(_num(pos.get("volume")), step, minimum)
                        if check["known"] and check["below"]:
                            ok = bool(link.close_ticket(ticket, pos))
                            done = "Half is under the minimum. The whole ticket was closed." if ok else "Half is under the minimum. The close was not accepted."
                        else:
                            before = _fresh_volume(link, ticket, pos)
                            ok = bool(link.partial(ticket, pos, 50))
                            if ok:
                                prior["partial_done"] = True
                                prior["partial_at"] = stamp
                                moved = False
                                if call.get("stop") is not None and call.get("target") is not None:
                                    moved, refused_wider = _move_stop(link, ticket, side, fill, current_stop, call.get("stop"), call.get("target"))
                                if refused_wider:
                                    ok = False
                                    done = "Half off. Refused. The stop would be wider. Nothing was sent."
                                elif moved:
                                    prior["stop_moved"] = True
                                    done = "Half off. The stop and the target moved."
                                else:
                                    ok = False
                                    done = "Half off. The stop was not moved."
                            else:
                                fresh = _fresh_volume(link, ticket, pos)
                                filled = before is not None and fresh is not None and fresh + 1e-9 < before * 0.75
                                if filled:
                                    prior["partial_done"] = True
                                    prior["partial_at"] = stamp
                                    done = "The half filled. The stop was not moved. The half was not sent again."
                                else:
                                    done = "The half was not accepted."
                else:
                    done = "Left."
                if refused_wider:
                    pass
                elif ok:
                    accepted = True
                    fails = 0
                    if action == "part":
                        prior["partial_at"] = stamp
                else:
                    fails += 1
                    if fails <= RETRY_LIMIT:
                        done = done + " ALERT. Retry " + str(fails) + " of " + str(RETRY_LIMIT) + "."
                        action = ""
                    else:
                        done = done + " ALERT. Retries stopped."
                reason = str(getattr(link, "last_error", "") or "").strip()
                if reason and reason not in done:
                    done = done + " " + reason
                text = why + " " + done
            prior["fails"] = fails
            if action:
                prior["action"] = action
                prior["why"] = why
            prior["last"] = text
            memory[str(ticket)] = prior
            live = bid if side == "BUY" else ask
            alts = _alternatives(side, fill, original, targets, float(live) if live is not None else None)
            line = {
                "at": stamp,
                "mode": mode,
                "symbol": symbol,
                "row": chart,
                "reason": row.get("reason") or "",
                "ticket": ticket,
                "side": side,
                "entry": fill,
                "stop": original,
                "broker_stop": broker_stop,
                "target": targets[0] if targets else None,
                "targets": targets,
                "r": call.get("r"),
                "way": call.get("way"),
                "book": state,
                "trend": call.get("trend"),
                "action": action or "retry",
                "accepted": accepted,
                "did": text,
                "plan": {
                    "chart": chart,
                    "reason": row.get("reason") or "",
                    "who": row.get("who") or "",
                    "original_stop": original,
                    "targets": targets,
                    "trend": trend,
                },
                "alternatives": alts,
                "shadow": call.get("shadow"),
                "shadow_window": shadow_window,
                "conflict": call.get("conflict") or "",
            }
            if prior.get("logged") != text:
                _write(line)
                _write_shadow(line)
                prior["logged"] = text
                memory[str(ticket)] = prior
        spread = abs(float(ask or 0) - float(bid or 0)) if isinstance(bid, (int, float)) and isinstance(ask, (int, float)) and not isinstance(bid, bool) and not isinstance(ask, bool) else 0.0
        try:
            bars = read_m1(host, symbol)
        except Exception:
            bars = []
        follow_outcomes(symbol, saved, open_ids, bid if isinstance(bid, (int, float)) and not isinstance(bid, bool) else None, ask if isinstance(ask, (int, float)) and not isinstance(ask, bool) else None, spread, bars, moment)
    pending = [pos for pos in seen_positions if str(pos.get("working") or "") == "limit"]
    opened = [pos for pos in seen_positions if str(pos.get("working") or "") == "position"]
    closed = [row for row in saved.values() if isinstance(row, dict) and row.get("closed")]
    report = ownership_map(saved, opened, pending, closed)
    if positions_failed or history_failed:
        report["orphans_skipped"] = "The position read failed or the history read failed. No orphan was logged."
        _save_state(memory)
        return report
    logged = memory.setdefault("_orphans", [])
    if not isinstance(logged, list):
        logged = []
        memory["_orphans"] = logged
    for item in report["orphaned"]:
        key = str(item.get("ticket"))
        if key in logged:
            continue
        logged.append(key)
        _write({"at": stamp, "event": "ORPHAN", "mode": MANAGER_MODE, "ticket": item.get("ticket"), "symbol": item.get("symbol"), "row": item.get("chart"), "why": item.get("why")})
    _save_state(memory)
    return report


def weekly_report(lines: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Closed trades only. Count, average R, and how many reached 1R before the stop. It does not send or close."""
    if lines is None:
        lines = []
        path = Path("signal_live.jsonl")
        if path.exists():
            for raw in path.read_text(encoding="utf-8").splitlines():
                try:
                    item = json.loads(raw)
                except Exception:
                    continue
                if isinstance(item, dict):
                    lines.append(item)
    groups: dict[str, dict[str, Any]] = {}
    for item in lines:
        if str(item.get("event") or "") != "CLOSED":
            continue
        if item.get("fill") is False or str(item.get("order") or "") == "cancelled":
            continue
        context = item.get("context") if isinstance(item.get("context"), dict) else {}
        play = str(item.get("book_play") or "").lower()
        book = str(context.get("book") or "").lower()
        if play == "break" or book in {"against", "turned"}:
            state = "break"
        elif play == "hold" or book in {"defend", "hitting", "pushing"}:
            state = "hold"
        else:
            state = "quiet"
        align_words = str(item.get("day_line") or "")
        if align_words.startswith("with the day"):
            align = "with"
        elif align_words.startswith("against the day"):
            align = "against"
        else:
            align = str(context.get("alignment") or "unknown")
            if align not in {"with", "against", "unknown"}:
                align = "unknown"
        distance = "under 1.5R"
        try:
            entry = float(item.get("entry"))
            stop = float(item.get("original_stop") if item.get("original_stop") is not None else item.get("stop"))
            target = float(item.get("target"))
            risk = abs(entry - stop)
            planned = abs(target - entry) / risk if risk > 0 else 0.0
        except (TypeError, ValueError):
            planned = 0.0
        if planned >= 2.5:
            distance = "over 2.5R"
        elif planned >= 1.5:
            distance = "1.5 to 2.5R"
        key = state + "|" + align + "|" + distance
        group = groups.setdefault(key, {"book": state, "alignment": align, "distance": distance, "n": 0, "sum": 0.0, "reached_1r": 0})
        group["n"] += 1
        try:
            group["sum"] += float(item.get("r") or 0.0)
        except (TypeError, ValueError):
            pass
        reached = False
        try:
            reached = float(item.get("favor_r") or 0.0) + 1e-9 >= 1.0
        except (TypeError, ValueError):
            reached = False
        if not reached and item.get("targets_hit"):
            reached = True
        if reached:
            group["reached_1r"] += 1
    found = []
    for group in groups.values():
        found.append({
            "book": group["book"],
            "alignment": group["alignment"],
            "distance": group["distance"],
            "n": group["n"],
            "average_r": round(group["sum"] / group["n"], 4) if group["n"] else 0.0,
            "reached_1r": group["reached_1r"],
        })
    return {"groups": found}


def shadow_report(lines: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Sample size and average R of each alternative, by row, alignment, and target distance."""
    if lines is None:
        lines = []
        if SHADOW.exists():
            for raw in SHADOW.read_text(encoding="utf-8").splitlines():
                try:
                    item = json.loads(raw)
                except Exception:
                    continue
                if isinstance(item, dict):
                    lines.append(item)
    groups: dict[str, dict[str, Any]] = {}
    for item in lines:
        alts = item.get("alternatives") if isinstance(item.get("alternatives"), dict) else {}
        outcome = alts.get("outcome") if isinstance(alts.get("outcome"), dict) else {}
        if not outcome:
            continue
        way = item.get("way")
        if isinstance(way, (int, float)) and not isinstance(way, bool):
            if way < 0.5:
                distance = "under half way"
            elif way < DECISION_WAY:
                distance = "half way to the decision"
            else:
                distance = "at the decision"
        else:
            distance = "no first target"
        key = str(item.get("row") or "") + "|" + str(item.get("trend") or "") + "|" + distance
        group = groups.setdefault(key, {"row": item.get("row") or "", "trend": item.get("trend") or "", "distance": distance, "n": 0, "sums": {}})
        group["n"] += 1
        for name, value in outcome.items():
            if name == "which" or isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            bucket = group["sums"].setdefault(name, {"n": 0, "sum": 0.0})
            bucket["n"] += 1
            bucket["sum"] += float(value)
    found = []
    for group in groups.values():
        averages = {name: round(bucket["sum"] / bucket["n"], 4) for name, bucket in group["sums"].items() if bucket["n"]}
        found.append({"row": group["row"], "trend": group["trend"], "distance": group["distance"], "n": group["n"], "average_r": averages})
    return {"groups": found, "weekly": weekly_report()}


def _result(saved: dict[str, Any], bid: float | None, ask: float | None) -> str:
    hit = [str(name) for name in (saved.get("hit") or [])]
    if not hit:
        return "Still open. No target."
    names = {"TP1": "the first target", "TP2": "the first and the second", "TP3": "all of them"}
    last = hit[-1]
    return "Still open. " + names.get(last, last) + " traded."


def _lines() -> list[dict[str, Any]]:
    if not LOG.exists():
        return []
    found = []
    for raw in LOG.read_text(encoding="utf-8").splitlines()[-400:]:
        try:
            item = json.loads(raw)
        except Exception:
            continue
        if isinstance(item, dict):
            found.append(item)
    return found


def render() -> str:
    grouped: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol, _name in NAMES}
    for item in _lines():
        symbol = str(item.get("symbol") or "")
        if symbol in grouped:
            grouped[symbol].append(item)
    blocks = []
    for symbol, name in NAMES:
        rows = grouped[symbol][-12:]
        body = []
        for item in reversed(rows):
            body.append(
                "<p><b>" + escape(str(item.get("row") or "")) + " " + escape(str(item.get("ticket") or ""))
                + "</b> " + escape(str(item.get("side") or ""))
                + " · entry " + escape(str(item.get("entry") or ""))
                + " · original stop " + escape(str(item.get("stop") or ""))
                + " · target " + escape(str(item.get("target") or ""))
                + "<br>" + escape(str(item.get("did") or ""))
                + " · " + escape(str(item.get("mode") or ""))
                + " · " + escape(str(item.get("at") or ""))
                + "</p>"
            )
        if not body:
            body.append("<p class='muted'>Nothing on this symbol yet.</p>")
        note = "Off. This log does not send. A private ticket and a blank chart are not in it."
        if manager_mode() == "live":
            note = "Live. Only a Zeus ticket with a chart is managed."
        blocks.append("<section><h2>" + escape(name) + "</h2><p class='muted'>" + note + "</p>" + "".join(body) + "</section>")
    return """<!doctype html><html><head><meta charset="utf-8"><title>Manager</title>
<style>
body{margin:0;background:#05090e;color:#e8eef5;font-family:Arial,sans-serif}
header{display:flex;gap:10px;align-items:center;padding:10px 14px;background:#071019;border-bottom:1px solid #23374a}
a{color:#69b8ff;text-decoration:none;font-size:12px;font-weight:800}
main{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px;padding:12px}
section{border:1px solid #23374a;border-radius:8px;padding:10px;background:#09121b}
h2{margin:0 0 6px;font-size:14px}
p{margin:8px 0;font-size:12px;line-height:1.4}
.muted{color:#8799aa}
</style></head><body>
<header><b>MANAGER</b> <span>""" + escape(VERSION) + """ · """ + escape(manager_mode()) + """</span><a href="/v19/signals">Desk</a><a href="/v19/manager">This log</a></header>
<main>""" + "".join(blocks) + "</main></body></html>"


def main() -> None:
    print(json.dumps({"version": VERSION, "mode": MANAGER_MODE, "report": shadow_report()}, indent=2))


if __name__ == "__main__":
    main()
