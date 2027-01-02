"""Confirmed signals. A zone is touched only after a 1-minute close. The stop has to clear the spread."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any

PAIRS = ("XAUUSD", "XAGUSD", "NAS100", "BTCUSD", "EURUSD", "USDJPY", "WTI", "NG-C", "GER40", "US30")
CHARTS = ("M1", "M5", "M15", "M30", "H1", "H4", "D1")
ROWS = ("ICEBERG", "INTRADAY", "INTERDAY", "SCALP", "SWING")
MIN_R = 0.5
TRADE_R = 0.5
BUTTON_R = 1.5
SCALP_R = 1.0
MANUAL = {"PULLBACK", "BREAK", "RANGE", "SWING", "ICEBERG", "CHOCH", "SCALP", "PUSH"}
# One price step. Five of these is close enough to bank the first target.
PIP = {
    "XAUUSD": 0.1,
    "XAGUSD": 0.01,
    "NAS100": 1.0,
    "WTI": 0.01,
    "EURUSD": 0.0001,
    "USDJPY": 0.01,
    "BTCUSD": 10.0,
    "NG-C": 0.01,
    "GER40": 1.0,
    "US30": 1.0,
}
# A ladder scalp. Bitcoin is the only one still written, and only as a limit in front of
# the wall. Gold, oil and Nasdaq stay in the map so an open log can finish. They do not open a new one.
DOM_RANGE = {
    "XAUUSD": (1.0, 3.0),
    "WTI": (0.10, 0.30),
    "NAS100": (10.0, 30.0),
    "BTCUSD": (100.0, 300.0),
}
# The touch into the wall is finished on these. The loss was the same on all three.
DOM_RETIRED = {"XAUUSD", "WTI", "NAS100"}
# After a stop, the same side is not written again inside this distance for 5 minutes.
DOM_COOL = {
    "XAUUSD": 2.0,
    "WTI": 0.30,
    "NAS100": 30.0,
    "BTCUSD": 200.0,
}
DOM_COOL_SECONDS = 300
GOLD_MIN_STOP = 2.0
GOLD_WICK_FLOOR = 1.70


def structure_stop(
    symbol: str,
    side: str,
    entry: float,
    wick: float,
    neighbors: list[float],
    floor: float | None = None,
) -> tuple[float, bool]:
    """The further of the minimum and the candle next to the entry. It is not pulled back inside that wick."""
    band = AUTO_STOP.get(symbol) or (0.0, 0.0)
    minimum = float(band[0] or 0.0)
    if floor is not None and float(floor) > minimum:
        minimum = float(floor)
    if symbol == "XAUUSD":
        minimum = max(minimum, GOLD_MIN_STOP)
    pad = float(PIP.get(symbol, 0.0) or 0.0)
    if pad <= 0:
        pad = minimum * 0.01 if minimum else 0.0
    far = float(wick)
    for raw in neighbors:
        try:
            price = float(raw)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        if side == "SELL":
            far = max(far, price)
        elif side == "BUY":
            far = price if far <= 0 else min(far, price)
    widened = False
    if side == "SELL":
        stop = max(float(entry) + minimum, float(far) + pad)
        widened = stop > float(entry) + minimum + 1e-9
        return float(stop), widened
    if side == "BUY":
        stop = min(float(entry) - minimum, float(far) - pad)
        widened = stop < float(entry) - minimum - 1e-9
        return float(stop), widened
    return float(wick), False


def stop_floor(symbol: str, chart: str = "") -> float:
    """The minimum for this row. Bitcoin is $50 on every row."""
    band = float((AUTO_STOP.get(symbol) or (0.0, 0.0))[0] or 0.0)
    if symbol == "XAUUSD":
        band = max(band, GOLD_MIN_STOP)
    if symbol == "BTCUSD":
        band = max(band, 50.0)
    return band


def stop_kind_of(symbol: str, chart: str, entry: float, stop: float) -> str:
    """floor when the stop is the minimum. wick when the candle next to it is further."""
    try:
        risk = abs(float(entry) - float(stop))
    except (TypeError, ValueError):
        return ""
    floor = stop_floor(symbol, chart)
    pad = float(PIP.get(symbol, 0.0) or 0.0)
    if risk <= 0 or floor <= 0:
        return ""
    return "floor" if risk <= floor + pad + 1e-9 else "wick"


def scalp_stop_allowed(symbol: str, entry: float, stop: float) -> bool:
    """A scalp whose real stop is wider than the band is not a scalp. It is not forced back to the minimum."""
    band = AUTO_STOP.get(symbol) or (0.0, 0.0)
    cap = float(band[1] or 0.0)
    if cap <= 0:
        return True
    return abs(float(entry) - float(stop)) <= cap + 1e-9


def who_hitting(book: dict[str, Any] | None) -> str:
    """Buyers or sellers when a clock is at least 10. Under 10 the word is QUIET. A missing book stays blank."""
    if not isinstance(book, dict):
        return ""

    def _clock(value: Any) -> float | None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    longer = _clock(book.get("delta_60s"))
    short = _clock(book.get("delta_5s"))
    if longer is None and short is None:
        return ""
    if longer is not None and abs(longer) >= 10:
        return "BUYERS" if longer > 0 else "SELLERS"
    if short is not None and abs(short) >= 10:
        return "BUYERS" if short > 0 else "SELLERS"
    return "QUIET"


def book_play(book: dict[str, Any] | None) -> str:
    """fade when size is sitting and absorbed. break when size is pulled or hits take new prices. Blank when neither is clear."""
    if not isinstance(book, dict):
        return ""
    absorbed = bool(book.get("absorption"))
    pulled = bool(book.get("size_pulled"))
    if pulled or (who_hitting(book) in {"BUYERS", "SELLERS"} and not absorbed):
        return "break"
    if absorbed:
        return "fade"
    return ""


def _beside(bars: list[dict[str, Any]], side: str) -> list[float]:
    """The candle next to the entry, including the one still forming. The stop is not put inside it."""
    field = "low" if side == "BUY" else "high"
    found: list[float] = []
    for bar in (bars or [])[-2:]:
        try:
            price = float(_num(bar, field))
        except (TypeError, ValueError):
            continue
        if price > 0:
            found.append(price)
    return found


def _gold_stop(side: str, entry: float, stop: float) -> float:
    """Gold's order stop is never inside $2. A tighter wick is moved out to $2."""
    if side not in {"BUY", "SELL"}:
        return float(stop)
    risk = abs(float(entry) - float(stop))
    if risk + 1e-9 >= GOLD_MIN_STOP:
        return float(stop)
    if side == "BUY" and float(stop) < float(entry):
        return round(float(entry) - GOLD_MIN_STOP, 5)
    if side == "SELL" and float(stop) > float(entry):
        return round(float(entry) + GOLD_MIN_STOP, 5)
    return float(stop)
# The gold bank is a separate rule. It is not armed, so it never sends an order.
BANK_ARMED = False
BANK_MIN = 2.0
BANK_MAX = 8.0
# A 1-minute wick wider than this is not a scalp. Price units, not pips.
MAX_WICK = {
    "XAUUSD": 8.0,
    "XAGUSD": 0.20,
    "NAS100": 80.0,
    "WTI": 0.40,
    "EURUSD": 0.0012,
    "USDJPY": 0.20,
    "BTCUSD": 200.0,
    "NG-C": 0.10,
    "GER40": 80.0,
    "US30": 80.0,
}
# Gold and oil stop just past the iceberg. Nasdaq is wider because one tick is run through.
ICE_ONLY = {"XAUUSD", "WTI", "NAS100", "NG-C"}
# These four send. A limit while the iceberg is still there. One market when it is eaten.
ICE_AUTO = {"NAS100", "WTI", "XAGUSD", "BTCUSD"}
ICE_STOP = {"XAUUSD": 3.0, "WTI": 0.30, "NAS100": 20.0, "NG-C": 0.05, "XAGUSD": 0.05, "BTCUSD": 50.0}
# A broken iceberg is only a trade while the price is still at the break.
ICE_BREAK_SECONDS = 180.0
_LAST_ICE: dict[str, dict[str, Any]] = {}
ICE_TICK = {
    "XAUUSD": 0.1,
    "XAGUSD": 0.005,
    "NAS100": 1.0,
    "WTI": 0.01,
    "EURUSD": 0.0001,
    "USDJPY": 0.01,
    "BTCUSD": 1.0,
    "NG-C": 0.001,
    "GER40": 1.0,
    "US30": 1.0,
}
WING = 2
LOG = Path("signal_research_v2.jsonl")
CHECK_LOG = Path("signal_check.jsonl")
LEVEL_LOG = Path("signal_levels.jsonl")
BANK_LOG = Path("gold_bank.log")
SCAN_LOG = Path("scan_bank.log")
SCAN_PAIRS = ("WTI", "EURUSD", "USDJPY")
BITCOIN_LOG = Path("bitcoin_scalp.log")
STATE = Path("signal_research_state_v2.json")
AUCTION = Path("auction_state.json")
NY = ZoneInfo("America/New_York")
PROFILE_PAIRS = {"XAUUSD", "XAGUSD", "NAS100", "WTI"}
FLOW_PAIRS = set(PAIRS)
# How far a zone may sit past the value edge and still be that edge. Not five pips on every pair.
EDGE = {
    "XAUUSD": 5.0,
    "XAGUSD": 0.15,
    "NAS100": 25.0,
    "WTI": 0.15,
    "EURUSD": 0.0006,
    "USDJPY": 0.06,
    "BTCUSD": 150.0,
    "NG-C": 0.05,
    "GER40": 25.0,
    "US30": 25.0,
}
BE_MOVE = {
    "XAUUSD": 2.0,
    "XAGUSD": 0.20,
    "NAS100": 20.0,
    "WTI": 0.20,
    "EURUSD": 0.0020,
    "USDJPY": 0.20,
    "BTCUSD": 50.0,
    "NG-C": 0.05,
    "GER40": 20.0,
    "US30": 20.0,
}
# A responsive stop inside one fast minute is not a trade. Gold stays on its own $2.
# The stop is not pushed out to this distance.
RESPONSIVE_ROOM = {
    "BTCUSD": 50.0,
    "NAS100": 80.0,
    "GER40": 80.0,
    "US30": 80.0,
}
# The break-even lock only. BE_MOVE stays the distance used before the second score.
BE_BUFFER = {
    "XAUUSD": 0.30,
    "XAGUSD": 0.02,
    "NAS100": 2.0,
    "WTI": 0.02,
    "EURUSD": 0.0002,
    "USDJPY": 0.02,
    "BTCUSD": 5.0,
    "NG-C": 0.005,
    "GER40": 2.0,
    "US30": 2.0,
}
# A map inside this width is balance. Wider, with the point of control at one end, is a trend.
DAY_WIDTH = {
    "XAUUSD": 15.0,
    "XAGUSD": 0.40,
    "NAS100": 40.0,
    "WTI": 0.40,
    "EURUSD": 0.0015,
    "USDJPY": 0.15,
    "BTCUSD": 400.0,
    "NG-C": 0.10,
    "GER40": 40.0,
    "US30": 40.0,
}
# Scalp auto only. A manual row is not removed for being outside this band.
AUTO_STOP = {
    "XAUUSD": (2.0, 8.0),
    "XAGUSD": (0.20, 0.80),
    "WTI": (0.20, 0.80),
    "NAS100": (20.0, 80.0),
    "GER40": (20.0, 80.0),
    "US30": (20.0, 80.0),
    "BTCUSD": (50.0, 0.0),
    "EURUSD": (0.0020, 0.0080),
    "USDJPY": (0.20, 0.80),
    "NG-C": (0.05, 0.20),
}
# A futures price this far from the CFD is not drawn. The gap is measured live.
MAX_BASIS = {
    "XAUUSD": 80.0,
    "XAGUSD": 2.0,
    "NAS100": 400.0,
    "US30": 400.0,
    "WTI": 5.0,
    "EURUSD": 0.02,
    "USDJPY": 2.0,
    "BTCUSD": 2000.0,
    "NG-C": 0.50,
    "GER40": 250.0,
}
POSITION_NAMES = {
    "XAUUSD": ("XAUUSD", "XAU"),
    "XAGUSD": ("XAGUSD", "XAG"),
    "NAS100": ("NAS100", "NAS", "US100", "USTEC"),
    "BTCUSD": ("BTCUSD", "BTC"),
    "EURUSD": ("EURUSD",),
    "USDJPY": ("USDJPY",),
    "WTI": ("WTI", "USOIL", "USOUSD", "XTIUSD", "XTI", "CL"),
    "NG-C": ("NG-C", "NATGAS", "NGAS"),
    "GER40": ("GER40", "GER30", "DE40", "DAX"),
    "US30": ("US30", "DJ30", "WS30", "USA30"),
}
# The file the new study can write. Bitcoin is checked under both names.
FUTURES_ROOTS = {
    "XAUUSD": ("GC",),
    "XAGUSD": ("SI",),
    "NAS100": ("NQ",),
    "WTI": ("CL",),
    "EURUSD": ("6E",),
    "USDJPY": ("6J",),
    "BTCUSD": ("BTC",),
    "NG-C": ("NG",),
    "GER40": ("DAX",),
    "US30": ("YM",),
}


def _num(bar: dict[str, Any], name: str) -> float:
    return float(bar[name])


def _time(bar: dict[str, Any]) -> str:
    return str(bar.get("time") or "")


def _flow_word(side: str, book: dict[str, Any] | None) -> tuple[str, float | None, float | None]:
    """The 60-second book at the signal. Pushing is with the side. Turned is against it."""
    book = book if isinstance(book, dict) else {}

    def read(name: str) -> float | None:
        value = book.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    short = read("delta_5s")
    longer = read("delta_60s")
    if longer is None:
        return "missing", short, None
    if longer == 0:
        return "quiet", short, longer
    with_side = (side == "BUY" and longer > 0) or (side == "SELL" and longer < 0)
    return ("pushing" if with_side else "turned"), short, longer


def _bar_clock(bar: dict[str, Any]) -> str:
    parsed = _when(_time(bar))
    if parsed is None:
        return _time(bar)
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def _when(stamp: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _moment(value: Any) -> datetime | None:
    """A clock time. Dates are parsed. They are not compared as text."""
    if isinstance(value, datetime):
        parsed = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        raw = float(value)
        if raw > 10_000_000_000:
            raw /= 1000.0
        if raw <= 0:
            return None
        try:
            return datetime.fromtimestamp(raw, timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    text = str(value or "").strip()
    if not text:
        return None
    if text.isdigit():
        return _moment(int(text))
    return _when(text)


def _fill_moment(row: dict[str, Any]) -> datetime | None:
    """The fill, not the signal. The bar that contains the fill is the first bar that counts."""
    for key in ("filled_at", "fill_time", "opened", "time", "at"):
        found = _moment(row.get(key))
        if found is not None:
            return found
    return None


def _bars_from_fill(row: dict[str, Any], bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    fill = _fill_moment(row)
    stamped: list[tuple[datetime, dict[str, Any]]] = []
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        stamp = _moment(bar.get("time"))
        if stamp is None:
            continue
        stamped.append((stamp, bar))
    stamped.sort(key=lambda item: item[0])
    if not stamped:
        return []
    if fill is None or stamped[0][0] > fill:
        return [bar for _, bar in stamped]
    start = 0
    for index, (stamp, _bar) in enumerate(stamped):
        if stamp <= fill:
            start = index
        else:
            break
    return [bar for _, bar in stamped[start:]]


def swings(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A swing is confirmed only after two bars on each side."""
    found: list[dict[str, Any]] = []
    for index in range(WING, len(bars) - WING):
        high = _num(bars[index], "high")
        low = _num(bars[index], "low")
        left = bars[index - WING : index]
        right = bars[index + 1 : index + 1 + WING]
        if high > max(_num(bar, "high") for bar in left + right):
            found.append({"kind": "HIGH", "index": index, "price": high, "time": _time(bars[index])})
        if low < min(_num(bar, "low") for bar in left + right):
            found.append({"kind": "LOW", "index": index, "price": low, "time": _time(bars[index])})
    return found


def _trend(points: list[dict[str, Any]]) -> str:
    highs = [point for point in points if point["kind"] == "HIGH"][-2:]
    lows = [point for point in points if point["kind"] == "LOW"][-2:]
    if len(highs) < 2 or len(lows) < 2:
        return "RANGE"
    higher_high = highs[1]["price"] > highs[0]["price"]
    higher_low = lows[1]["price"] > lows[0]["price"]
    lower_high = highs[1]["price"] < highs[0]["price"]
    lower_low = lows[1]["price"] < lows[0]["price"]
    if higher_high and higher_low:
        return "UP"
    if lower_high and lower_low:
        return "DOWN"
    return "RANGE"


def market_state(points: list[dict[str, Any]]) -> str:
    """A label only. It does not hide a row."""
    trend = _trend(points)
    if trend == "UP":
        return "TREND UP"
    if trend == "DOWN":
        return "TREND DOWN"
    recent = points[-6:]
    if len(recent) >= 4:
        span = max(point["price"] for point in recent) - min(point["price"] for point in recent)
        kinds = [point["kind"] for point in recent[-4:]]
        flipping = all(kinds[index] != kinds[index - 1] for index in range(1, len(kinds)))
        earlier = points[-12:-6]
        if earlier and flipping:
            wider = max(point["price"] for point in earlier) - min(point["price"] for point in earlier)
            if wider > 0 and span < wider * 0.6:
                return "CHOP"
    return "RANGE"


def _session_name(moment: datetime) -> str:
    hour = moment.hour
    if hour < 7:
        return "ASIA"
    if hour < 12:
        return "LONDON"
    if hour < 21:
        return "NEW_YORK"
    return "LATE"


def _session(stamp: str) -> str:
    moment = _when(stamp)
    if moment is None:
        return "UNKNOWN"
    return _session_name(moment)


def _row(
    chart: str,
    side: str,
    reason: str,
    entry: float,
    stop: float,
    target: float,
    when: str,
    ready: bool,
    *,
    tradeable: bool = True,
) -> dict[str, Any] | None:
    risk = abs(entry - stop)
    reward = (target - entry) if side == "BUY" else (entry - target)
    if risk <= 0 or reward <= 0:
        return None
    ratio = reward / risk
    if ratio < MIN_R:
        return None
    return {
        "chart": chart,
        "side": side,
        "reason": reason,
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "target": round(target, 5),
        "r": round(ratio, 2),
        "time": when,
        "ready": ready,
        "tradeable": bool(tradeable),
        "session": _session(when),
    }


def _swept(bars: list[dict[str, Any]], level: float, kind: str) -> bool:
    for bar in bars:
        if kind == "HIGH" and _num(bar, "high") > level and _num(bar, "close") < level:
            return True
        if kind == "LOW" and _num(bar, "low") < level and _num(bar, "close") > level:
            return True
    return False


def _aim(side: str, entry: float, stop: float, candidate: float | None) -> float:
    """The next swing when it is at least 0.5R. Otherwise one times the risk."""
    risk = abs(entry - stop)
    if risk <= 0:
        return entry
    one_r = entry + risk if side == "BUY" else entry - risk
    if side == "BUY" and candidate is not None and candidate >= entry + risk * MIN_R:
        return candidate
    if side == "SELL" and candidate is not None and candidate <= entry - risk * MIN_R:
        return candidate
    return one_r


ABOVE = {
    "M1": ("M5", "M15"),
    "M5": ("M15", "H1"),
    "M15": ("H1", "H4"),
    "M30": ("H1", "H4"),
    "H1": ("H4", "D1"),
    "H4": ("D1",),
    "D1": (),
}


def signal_for_chart(chart: str, bars: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The latest structure event on this chart. Below 0.5R is not a signal."""
    if len(bars) < 20:
        return None
    closed = bars[:-1]
    points = swings(closed)
    if len(points) < 4:
        return None
    trend = _trend(points)
    last = closed[-1]
    close = _num(last, "close")
    highs = [point for point in points if point["kind"] == "HIGH"]
    lows = [point for point in points if point["kind"] == "LOW"]
    if not highs or not lows:
        return None
    last_high = highs[-1]
    last_low = lows[-1]
    prior_high = highs[-2]["price"] if len(highs) > 1 else last_high["price"]
    prior_low = lows[-2]["price"] if len(lows) > 1 else last_low["price"]
    earlier = closed[-8:-1]

    swept_high = _num(last, "high") > last_high["price"] and close < last_high["price"]
    swept_low = _num(last, "low") < last_low["price"] and close > last_low["price"]
    if swept_high:
        stop = _num(last, "high")
        return _row(chart, "SELL", "SWEEP", close, stop, _aim("SELL", close, stop, last_low["price"]), _time(last), True)
    if swept_low:
        stop = _num(last, "low")
        return _row(chart, "BUY", "SWEEP", close, stop, _aim("BUY", close, stop, last_high["price"]), _time(last), True)

    if trend == "UP" and close < last_low["price"] and _swept(earlier, last_low["price"], "LOW"):
        stop = _num(last, "high")
        return _row(chart, "SELL", "MSS", close, stop, _aim("SELL", close, stop, prior_low), _time(last), True)
    if trend == "DOWN" and close > last_high["price"] and _swept(earlier, last_high["price"], "HIGH"):
        stop = _num(last, "low")
        return _row(chart, "BUY", "MSS", close, stop, _aim("BUY", close, stop, prior_high), _time(last), True)

    if trend == "UP" and close > last_high["price"]:
        ready = _num(last, "low") <= last_high["price"] and close > last_high["price"]
        entry = last_high["price"]
        stop = last_low["price"]
        return _row(chart, "BUY", "BOS", entry, stop, _aim("BUY", entry, stop, None), _time(last), ready)
    if trend == "DOWN" and close < last_low["price"]:
        ready = _num(last, "high") >= last_low["price"] and close < last_low["price"]
        entry = last_low["price"]
        stop = last_high["price"]
        return _row(chart, "SELL", "BOS", entry, stop, _aim("SELL", entry, stop, None), _time(last), ready)
    if trend == "UP" and close < last_low["price"]:
        stop = last_high["price"]
        return _row(chart, "SELL", "CHoCH", close, stop, _aim("SELL", close, stop, prior_low), _time(last), True)
    if trend == "DOWN" and close > last_high["price"]:
        stop = last_low["price"]
        return _row(chart, "BUY", "CHoCH", close, stop, _aim("BUY", close, stop, prior_high), _time(last), True)
    if trend == "RANGE":
        span = last_high["price"] - last_low["price"]
        if span <= 0:
            return None
        if close >= last_high["price"] - span * 0.2:
            return _row(
                chart, "SELL", "RANGE", last_high["price"], last_high["price"] + span * 0.1,
                last_low["price"], _time(last), close >= last_high["price"],
            )
        if close <= last_low["price"] + span * 0.2:
            return _row(
                chart, "BUY", "RANGE", last_low["price"], last_low["price"] - span * 0.1,
                last_high["price"], _time(last), close <= last_low["price"],
            )
    return None


def session_levels(bars: list[dict[str, Any]]) -> dict[str, Any]:
    """Today's session highs and lows, plus yesterday. Lines only."""
    parsed: list[tuple[datetime, dict[str, Any]]] = []
    for bar in bars:
        moment = _when(_time(bar))
        if moment is not None:
            parsed.append((moment, bar))
    if not parsed:
        return {"current": "UNKNOWN", "levels": []}
    latest = parsed[-1][0]
    today = latest.date()
    yesterday = today - timedelta(days=1)
    buckets: dict[str, list[dict[str, Any]]] = {}
    yday: list[dict[str, Any]] = []
    for moment, bar in parsed:
        if moment.date() == yesterday:
            yday.append(bar)
        elif moment.date() == today:
            buckets.setdefault(_session_name(moment), []).append(bar)
    levels = []
    if yday:
        levels.append({
            "name": "YESTERDAY",
            "high": max(_num(bar, "high") for bar in yday),
            "low": min(_num(bar, "low") for bar in yday),
        })
    for name in ("ASIA", "LONDON", "NEW_YORK", "LATE"):
        group = buckets.get(name) or []
        if not group:
            continue
        levels.append({
            "name": name,
            "high": max(_num(bar, "high") for bar in group),
            "low": min(_num(bar, "low") for bar in group),
        })
    return {"current": _session_name(latest), "levels": levels}


def _tight(bars: list[dict[str, Any]]) -> bool:
    if len(bars) < 16:
        return False
    recent = bars[-8:]
    earlier = bars[-16:-8]
    recent_span = max(_num(bar, "high") for bar in recent) - min(_num(bar, "low") for bar in recent)
    earlier_span = max(_num(bar, "high") for bar in earlier) - min(_num(bar, "low") for bar in earlier)
    return earlier_span > 0 and recent_span <= earlier_span * 0.7


def breakout_watch(chart: str, bars: list[dict[str, Any]], levels: dict[str, Any]) -> dict[str, Any] | None:
    """A tight range pressing the session extreme. Through the high is a buy."""
    closed = bars[:-1]
    if len(closed) < 17:
        return None
    current = next((level for level in levels.get("levels") or [] if level["name"] == levels.get("current")), None)
    if current is None:
        return None
    span = float(current["high"]) - float(current["low"])
    if span <= 0 or not _tight(closed[:-1]):
        return None
    last = closed[-1]
    close = _num(last, "close")
    near = span * 0.15
    stop = _num(last, "low") if close >= float(current["high"]) - near else _num(last, "high")
    if close > float(current["high"]):
        risk = abs(float(current["high"]) - stop)
        row = _row(chart, "BUY", "BOS", float(current["high"]), stop, float(current["high"]) + risk, _time(last), True)
        return row
    if close < float(current["low"]):
        risk = abs(stop - float(current["low"]))
        row = _row(chart, "SELL", "BOS", float(current["low"]), stop, float(current["low"]) - risk, _time(last), True)
        return row
    if float(current["high"]) - close <= near and _num(last, "high") <= float(current["high"]):
        return {
            "chart": chart, "side": "BUY", "reason": "POTENTIAL", "ready": False, "tradeable": False,
            "entry": None, "stop": None, "target": None, "r": None, "time": _time(last),
            "session": levels.get("current"),
            "note": "POTENTIAL BUY. The range is tight and price is pressing the session high. The candle has not closed through.",
        }
    if close - float(current["low"]) <= near and _num(last, "low") >= float(current["low"]):
        return {
            "chart": chart, "side": "SELL", "reason": "POTENTIAL", "ready": False, "tradeable": False,
            "entry": None, "stop": None, "target": None, "r": None, "time": _time(last),
            "session": levels.get("current"),
            "note": "POTENTIAL SELL. The range is tight and price is pressing the session low. The candle has not closed through.",
        }
    return None


def pair_flow(symbol: str, book: dict[str, Any] | None, ready: bool) -> tuple[str, str]:
    """The pair state. No price in the file, so this never says the book is at the entry."""
    book = book or {}
    if not ready:
        return "WAIT", "The candle has not closed back yet."
    delta = book.get("delta_5s")
    ice = book.get("iceberg")
    if not (isinstance(ice, dict) and ice.get("price") is not None) and book.get("iceberg_refresh"):
        return "ICEBERG SOMEWHERE", "An iceberg flag is on for this pair. The file has no price, so this is not an entry."
    if book.get("size_pulled"):
        return "PULLED", "Orders were pulled on this pair. The file does not say at which price."
    if book.get("sweep_consumed"):
        return "SWEEP ON THE BOOK", "The book shows a sweep. The file has no price."
    if isinstance(delta, (int, float)) and not isinstance(delta, bool):
        if delta > 0:
            return "BUYERS STEPPING IN", "More buying than selling in the last 5 seconds."
        if delta < 0:
            return "SELLERS STEPPING IN", "More selling than buying in the last 5 seconds."
    if book.get("fresh"):
        return "BOOK LIVE", "The book is live. Nothing is stepping in."
    if symbol not in FLOW_PAIRS:
        return "NO_BOOK", "This pair has no live book. The structure is still shown."
    return "NO_BOOK", str(book.get("reason") or "The live book is not fresh.")


def align_ladder(symbol: str, book: dict[str, Any] | None, bid: float, ask: float) -> dict[str, Any]:
    """Shift a future ladder onto the CFD. An empty file stays empty. Not an entry."""
    book = book or {}
    levels = list(book.get("levels") or [])
    icebergs = list(book.get("icebergs") or [])
    if not icebergs:
        for item in (book.get("iceberg"), book.get("other")):
            if not isinstance(item, dict) or item.get("price") is None:
                continue
            side_name = str(item.get("side") or "").lower()
            chart_side = "BUY" if side_name in {"bid", "buy"} else "SELL" if side_name in {"ask", "sell"} else ""
            if chart_side:
                icebergs.append({"price": item.get("price"), "side": chart_side, "shown": item.get("bid_size")})
    if not levels and not icebergs:
        return {"shown": False, "reason": "NO_LADDER", "levels": [], "icebergs": []}
    try:
        futures = (float(book.get("futures_bid")) + float(book.get("futures_ask"))) / 2.0
    except (TypeError, ValueError):
        last = book.get("last")
        if isinstance(last, bool) or not isinstance(last, (int, float)) or float(last) <= 0:
            return {"shown": False, "reason": "NO_FUTURES_QUOTE", "levels": [], "icebergs": []}
        futures = float(last)
    if symbol == "USDJPY":
        futures = _yen_spot(futures)
    shift = ((bid + ask) / 2.0) - futures
    if abs(shift) > MAX_BASIS.get(symbol, 0.0):
        return {"shown": False, "reason": "BASIS_TOO_WIDE", "shift": round(shift, 5), "levels": [], "icebergs": []}
    moved_levels = []
    for level in levels:
        try:
            price = float(level.get("price"))
            if symbol == "USDJPY":
                price = _yen_spot(price)
            moved_levels.append({
                "price": round(price + shift, 5),
                "bid_contracts": level.get("bid_contracts"),
                "ask_contracts": level.get("ask_contracts"),
            })
        except (TypeError, ValueError):
            continue
    moved_ice = []
    for item in icebergs:
        try:
            price = float(item.get("price"))
            if symbol == "USDJPY":
                price = _yen_spot(price)
            moved_ice.append({
                "side": str(item.get("side") or ""),
                "price": round(price + shift, 5),
                "executed": item.get("executed"),
                "hidden": item.get("hidden"),
                "shown": item.get("shown"),
            })
        except (TypeError, ValueError):
            continue
    moved_levels.sort(key=lambda level: float(level["price"]))
    return {
        "shown": bool(moved_levels or moved_ice),
        "reason": "ALIGNED",
        "shift": round(shift, 5),
        "levels": moved_levels,
        "icebergs": moved_ice[:8],
    }


_DEPTH_PREV: dict[str, dict[float, tuple[float, float]]] = {}


def depth_state(symbol: str, book: dict[str, Any] | None, bid: float | None, ask: float | None) -> dict[str, Any]:
    """The resting book at this quote. A wall is size that is still there. A flip is size that gave way."""
    empty: dict[str, Any] = {
        "have": False,
        "kind": "missing",
        "hit": "",
        "hit_price": None,
        "thick_bid": None,
        "thick_ask": None,
        "thick_bid_size": None,
        "thick_ask_size": None,
        "rows": [],
    }
    if isinstance(bid, bool) or isinstance(ask, bool):
        return empty
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or float(bid) <= 0 or float(ask) <= 0:
        return empty
    ladder = align_ladder(symbol, book, float(bid), float(ask))
    rows: list[tuple[float, float, float]] = []
    for level in ladder.get("levels") or []:
        if not isinstance(level, dict):
            continue
        try:
            price = float(level.get("price"))
            bid_size = float(level.get("bid_contracts") or 0)
            ask_size = float(level.get("ask_contracts") or 0)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        rows.append((price, bid_size, ask_size))
    if not rows:
        return empty
    mid = (float(bid) + float(ask)) / 2.0
    max_bid = max(row[1] for row in rows)
    max_ask = max(row[2] for row in rows)
    below = [row for row in rows if row[0] < mid and row[1] > 0 and row[1] >= max_bid * 0.5]
    above = [row for row in rows if row[0] > mid and row[2] > 0 and row[2] >= max_ask * 0.5]
    thick_bid = max(below, key=lambda row: row[0]) if below else None
    thick_ask = min(above, key=lambda row: row[0]) if above else None
    delta = (book or {}).get("delta_60s") if isinstance(book, dict) else None
    short = (book or {}).get("delta_5s") if isinstance(book, dict) else None
    split = (
        isinstance(short, (int, float))
        and not isinstance(short, bool)
        and isinstance(delta, (int, float))
        and not isinstance(delta, bool)
        and abs(float(short)) >= 10
        and abs(float(delta)) >= 10
        and float(short) * float(delta) < 0
    )
    hit = who_hitting(book if isinstance(book, dict) else None)
    hit_price = None
    if hit == "BUYERS":
        offers = [row for row in rows if row[0] >= mid and row[2] > 0]
        hit_price = min(offers, key=lambda row: row[0])[0] if offers else None
    elif hit == "SELLERS":
        bids = [row for row in rows if row[0] <= mid and row[1] > 0]
        hit_price = max(bids, key=lambda row: row[0])[0] if bids else None
    prev = _DEPTH_PREV.get(symbol) or {}

    def gave_way(price: float, size: float, index: int) -> bool:
        old = prev.get(round(price, 5))
        if not old or old[index] <= 0:
            return bool(isinstance(book, dict) and book.get("size_pulled"))
        return size + 1e-9 < old[index] * 0.7

    offer_gave = bool(thick_ask and gave_way(thick_ask[0], thick_ask[2], 1))
    bid_gave = bool(thick_bid and gave_way(thick_bid[0], thick_bid[1], 0))
    size_below = sum(row[1] for row in rows if row[0] < mid)
    size_above = sum(row[2] for row in rows if row[0] > mid)
    kind = "quiet"
    if split:
        kind = "split"
    elif hit == "BUYERS":
        if thick_ask and not offer_gave:
            kind = "wall"
        elif offer_gave and size_above < size_below:
            kind = "flip_up"
        else:
            kind = "hitting"
    elif hit == "SELLERS":
        if thick_bid and not bid_gave:
            kind = "wall"
        elif bid_gave and size_below < size_above:
            kind = "flip_down"
        else:
            kind = "hitting"
    _DEPTH_PREV[symbol] = {round(row[0], 5): (row[1], row[2]) for row in rows}
    return {
        "have": True,
        "kind": kind,
        "hit": hit,
        "hit_price": None if hit_price is None else round(hit_price, 5),
        "thick_bid": None if thick_bid is None else round(thick_bid[0], 5),
        "thick_ask": None if thick_ask is None else round(thick_ask[0], 5),
        "thick_bid_size": None if thick_bid is None else thick_bid[1],
        "thick_ask_size": None if thick_ask is None else thick_ask[2],
        "rows": rows,
    }


def _path_thin(view: dict[str, Any], side: str, mark: float, target: float) -> bool:
    """Little resting size between the price and the target. Unknown is not thin."""
    rows = view.get("rows") or []
    if not rows:
        return False
    if side == "BUY":
        if target <= mark:
            return False
        between = sum(row[2] for row in rows if mark < row[0] < target)
        behind = float(view.get("thick_bid_size") or 0)
    else:
        if target >= mark:
            return False
        between = sum(row[1] for row in rows if target < row[0] < mark)
        behind = float(view.get("thick_ask_size") or 0)
    if between <= 0:
        return True
    if behind <= 0:
        return False
    return between < behind * 0.5


def _book_side(side: str, view: dict[str, Any]) -> str:
    """Against, with, or neither. A wall is not a flip."""
    kind = str(view.get("kind") or "")
    hit = str(view.get("hit") or "")
    if side == "SELL" and kind == "flip_up":
        return "against"
    if side == "BUY" and kind == "flip_down":
        return "against"
    if side == "SELL" and (kind == "flip_down" or (hit == "SELLERS" and kind != "wall")):
        return "with"
    if side == "BUY" and (kind == "flip_up" or (hit == "BUYERS" and kind != "wall")):
        return "with"
    return ""


def _closed(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return bars[:-1] if len(bars) > 1 else []


def _ends(bars: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    closed = _closed(bars)
    if len(closed) < 20:
        return [], [], []
    points = swings(closed)
    highs = [point for point in points if point["kind"] == "HIGH"]
    lows = [point for point in points if point["kind"] == "LOW"]
    return points, highs, lows


def _nearest(side: str, entry: float, prices: list[float]) -> float | None:
    if side == "BUY":
        above = [price for price in prices if price > entry]
        return min(above) if above else None
    below = [price for price in prices if price < entry]
    return max(below) if below else None


def _offer(
    chart: str,
    side: str,
    reason: str,
    entry: float,
    stop: float,
    target: float | None,
    when: str,
    spread: float,
    symbol: str,
    *,
    wick_limit: bool,
) -> dict[str, Any]:
    """Show the R that is on offer. The button exists only at 1.5R with a stop the spread can live behind."""
    risk = abs(entry - stop)
    reward = None if target is None else ((target - entry) if side == "BUY" else (entry - target))
    notes: list[str] = []
    tradeable = True
    ratio = None
    if risk <= 0 or reward is None or reward <= 0:
        tradeable = False
        notes.append("No next level in the trade direction, so this is not an order.")
    else:
        ratio = reward / risk
        if ratio < TRADE_R:
            tradeable = False
            notes.append(f"On offer {ratio:.2f}R. Below {TRADE_R:.1f}R is shown, not sent.")
    if wick_limit and risk > float(MAX_WICK.get(symbol, risk or 0.0)):
        tradeable = False
        notes.append("The 1-minute wick is wider than this pair allows.")
    if spread > 0 and risk > 0 and spread > risk * 0.1 + 1e-9:
        tradeable = False
        notes.append("The spread is more than a tenth of the stop.")
    if tradeable:
        notes.append("Manual entry. Nothing is sent until TRADE is pressed.")
    return {
        "chart": chart,
        "side": side,
        "reason": reason,
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "target": None if target is None or reward is None or reward <= 0 else round(target, 5),
        "r": None if ratio is None else round(ratio, 2),
        "time": when,
        "ready": True,
        "tradeable": tradeable,
        "state": "READY" if tradeable else "SHOWN",
        "session": _session(when),
        "note": " ".join(notes),
        "spread_eats_target": bool(spread > 0 and risk > 0 and spread > risk * 0.1 + 1e-9),
    }


def _pullback(symbol: str, m15: list[dict[str, Any]], m5: list[dict[str, Any]], m1: list[dict[str, Any]], spread: float) -> dict[str, Any] | None:
    points, highs, lows = _ends(m15)
    if len(highs) < 2 or len(lows) < 2:
        return None
    trend = _trend(points)
    if trend not in ("UP", "DOWN"):
        return None
    _, highs5, lows5 = _ends(m5)
    closed = _closed(m1)
    if not highs5 or not lows5 or not closed:
        return None
    last = closed[-1]
    if trend == "UP":
        dip = lows5[-1]
        if highs5[-1]["index"] > dip["index"]:
            return None
        if not (_num(last, "low") <= dip["price"] and _num(last, "close") > dip["price"] and _num(last, "close") > _num(last, "open")):
            return None
        target = _nearest("BUY", _num(last, "close"), [point["price"] for point in highs5 + highs])
        return _offer("M15", "BUY", "PULLBACK", _num(last, "close"), _num(last, "low"), target, _time(last), spread, symbol, wick_limit=True)
    peak = highs5[-1]
    if lows5[-1]["index"] > peak["index"]:
        return None
    if not (_num(last, "high") >= peak["price"] and _num(last, "close") < peak["price"] and _num(last, "close") < _num(last, "open")):
        return None
    target = _nearest("SELL", _num(last, "close"), [point["price"] for point in lows5 + lows])
    return _offer("M15", "SELL", "PULLBACK", _num(last, "close"), _num(last, "high"), target, _time(last), spread, symbol, wick_limit=True)


def _break_side(closed: list[dict[str, Any]], level: float, side: str) -> bool:
    """A close through the level, then the next close still outside. A wick back inside is not this."""
    for index in range(len(closed) - 2, max(len(closed) - 6, 1), -1):
        previous = closed[index - 1]
        broke = closed[index]
        held = closed[index + 1]
        if side == "BUY":
            through = _num(previous, "close") <= level and _num(broke, "close") > level and _num(held, "close") > level
        else:
            through = _num(previous, "close") >= level and _num(broke, "close") < level and _num(held, "close") < level
        if through and index >= len(closed) - 4:
            return True
    return False


def _break(symbol: str, m15: list[dict[str, Any]], m1: list[dict[str, Any]], spread: float) -> dict[str, Any] | None:
    closed15 = _closed(m15)
    _, highs, lows = _ends(m15)
    closed1 = _closed(m1)
    if len(closed15) < 6 or not closed1 or not (highs or lows):
        return None
    last = closed1[-1]
    if highs and _break_side(closed15, highs[-1]["price"], "BUY") and _num(last, "low") <= highs[-1]["price"] and _num(last, "close") > highs[-1]["price"]:
        level = highs[-1]["price"]
        target = _nearest("BUY", _num(last, "close"), [point["price"] for point in highs if point["price"] > level])
        return _offer("M15", "BUY", "BREAK", _num(last, "close"), _num(last, "low"), target, _time(last), spread, symbol, wick_limit=True)
    if lows and _break_side(closed15, lows[-1]["price"], "SELL") and _num(last, "high") >= lows[-1]["price"] and _num(last, "close") < lows[-1]["price"]:
        level = lows[-1]["price"]
        target = _nearest("SELL", _num(last, "close"), [point["price"] for point in lows if point["price"] < level])
        return _offer("M15", "SELL", "BREAK", _num(last, "close"), _num(last, "high"), target, _time(last), spread, symbol, wick_limit=True)
    return None


def _saved_bands(m15: list[dict[str, Any]]) -> list[float]:
    """Highs and lows already drawn: sessions, yesterday, and confirmed swings."""
    prices: list[float] = []
    for level in session_levels(m15).get("levels") or []:
        for name in ("high", "low"):
            try:
                prices.append(float(level[name]))
            except (TypeError, ValueError, KeyError):
                continue
    _points, highs, lows = _ends(m15)
    for point in list(highs) + list(lows):
        try:
            prices.append(float(point["price"]))
        except (TypeError, ValueError, KeyError):
            continue
    found: list[float] = []
    for price in sorted(prices):
        if not found or abs(price - found[-1]) > 1e-9:
            found.append(price)
    return found


def _range(symbol: str, m15: list[dict[str, Any]], m1: list[dict[str, Any]], spread: float) -> dict[str, Any] | None:
    """A 1-minute close back from the outer drawn band. The target is the next band."""
    points, _highs, _lows = _ends(m15)
    if not points or _trend(points) != "RANGE":
        return None
    bands = _saved_bands(m15)
    closed = _closed(m1)
    if len(bands) < 2 or not closed:
        return None
    last = closed[-1]
    candle_high = _num(last, "high")
    candle_low = _num(last, "low")
    close = _num(last, "close")
    opened = _num(last, "open")
    outer_high = max(bands)
    outer_low = min(bands)
    floor = float(BE_MOVE.get(symbol, 0.0) or 0.0)
    gate = max(floor, float(spread or 0.0))
    if candle_high + 1e-9 >= outer_high and close < outer_high and close <= opened:
        below = [band for band in bands if band < outer_high - 1e-9]
        target = max(below) if below else None
        if target is None or close <= target:
            return None
        risk = abs(close - candle_high)
        distance = close - target
        if risk <= 0 or distance + 1e-9 < gate or distance + 1e-9 < risk:
            return None
        return _offer("M15", "SELL", "RANGE", close, candle_high, target, _time(last), spread, symbol, wick_limit=True)
    if candle_low - 1e-9 <= outer_low and close > outer_low and close >= opened:
        above = [band for band in bands if band > outer_low + 1e-9]
        target = min(above) if above else None
        if target is None or close >= target:
            return None
        risk = abs(close - candle_low)
        distance = target - close
        if risk <= 0 or distance + 1e-9 < gate or distance + 1e-9 < risk:
            return None
        return _offer("M15", "BUY", "RANGE", close, candle_low, target, _time(last), spread, symbol, wick_limit=True)
    return None


def _m3(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Three-minute candles built from the one-minute feed. The broker has no 3-minute chart."""
    groups: list[dict[str, Any]] = []
    bucket: dict[str, Any] | None = None
    key = ""
    for bar in _closed(bars):
        moment = _when(_time(bar))
        if moment is None:
            continue
        stamp = moment.replace(minute=(moment.minute // 3) * 3, second=0, microsecond=0)
        stamp_key = stamp.isoformat()
        if bucket is None or stamp_key != key:
            if bucket is not None:
                groups.append(bucket)
            key = stamp_key
            bucket = {
                "time": stamp_key,
                "open": _num(bar, "open"),
                "high": _num(bar, "high"),
                "low": _num(bar, "low"),
                "close": _num(bar, "close"),
            }
        else:
            bucket["high"] = max(float(bucket["high"]), _num(bar, "high"))
            bucket["low"] = min(float(bucket["low"]), _num(bar, "low"))
            bucket["close"] = _num(bar, "close")
    if bucket is not None:
        groups.append(bucket)
    return groups


def _choch(symbol: str, m15: list[dict[str, Any]], m1: list[dict[str, Any]], spread: float) -> dict[str, Any] | None:
    """15-minute body close through a swing, then a 3-minute order block retest and a 3-minute sweep."""
    closed15 = _closed(m15)
    _, highs, lows = _ends(m15)
    three = _m3(m1)
    if len(closed15) < 6 or len(three) < 8 or not highs or not lows:
        return None
    last15 = closed15[-1]
    body_down = _num(last15, "close") < _num(last15, "open") and _num(last15, "close") < lows[-1]["price"]
    body_up = _num(last15, "close") > _num(last15, "open") and _num(last15, "close") > highs[-1]["price"]
    if not body_down and not body_up:
        return None
    side = "SELL" if body_down else "BUY"
    level = lows[-1]["price"] if side == "SELL" else highs[-1]["price"]
    # The order block is the last 3-minute candle in the old direction, before the close through.
    opposite = [bar for bar in three if (_num(bar, "close") > _num(bar, "open") if side == "SELL" else _num(bar, "close") < _num(bar, "open"))]
    if not opposite:
        return None
    block = opposite[-1]
    block_high = _num(block, "high")
    block_low = _num(block, "low")
    later = [bar for bar in three if _time(bar) > _time(block)]
    if len(later) < 2:
        return None
    retested = False
    for bar in later[:-1]:
        touched = _num(bar, "high") >= block_low and _num(bar, "low") <= block_high
        rejected = _num(bar, "close") < block_low if side == "SELL" else _num(bar, "close") > block_high
        if touched and rejected:
            retested = True
            break
    if not retested:
        return None
    sweep = later[-1]
    if side == "SELL":
        swept = _num(sweep, "high") > block_high and _num(sweep, "close") < block_high and _num(sweep, "close") < _num(sweep, "open")
        if not swept:
            return None
        target = _nearest("SELL", _num(sweep, "close"), [point["price"] for point in lows if point["price"] < level])
        return _offer("M15", "SELL", "CHOCH", _num(sweep, "close"), _num(sweep, "high"), target, _time(sweep), spread, symbol, wick_limit=True)
    swept = _num(sweep, "low") < block_low and _num(sweep, "close") > block_low and _num(sweep, "close") > _num(sweep, "open")
    if not swept:
        return None
    target = _nearest("BUY", _num(sweep, "close"), [point["price"] for point in highs if point["price"] > level])
    return _offer("M15", "BUY", "CHOCH", _num(sweep, "close"), _num(sweep, "low"), target, _time(sweep), spread, symbol, wick_limit=True)


def _intraday(symbol: str, bars_by_chart: dict[str, list[dict[str, Any]]], spread: float) -> dict[str, Any] | None:
    m15 = bars_by_chart.get("M15") or []
    m5 = bars_by_chart.get("M5") or []
    m1 = bars_by_chart.get("M1") or []
    return _choch(symbol, m15, m1, spread) or _break(symbol, m15, m1, spread) or _pullback(symbol, m15, m5, m1, spread) or _range(symbol, m15, m1, spread)


def choose_swing_stop(side: str, entry: float, swing_stop: float, pullback: float | None, atr: float) -> float:
    """The 4-hour swing, or the closer of the pullback and one ATR when that is tighter. Never wider."""
    chosen = float(swing_stop)
    options: list[float] = []
    if isinstance(pullback, (int, float)) and not isinstance(pullback, bool):
        options.append(float(pullback))
    if isinstance(atr, (int, float)) and not isinstance(atr, bool) and float(atr) > 0:
        if side == "BUY":
            options.append(float(entry) - float(atr))
        elif side == "SELL":
            options.append(float(entry) + float(atr))
    if side == "BUY":
        tighter = [price for price in options if float(swing_stop) < price < float(entry)]
        if tighter:
            chosen = max(tighter)
    elif side == "SELL":
        tighter = [price for price in options if float(entry) < price < float(swing_stop)]
        if tighter:
            chosen = min(tighter)
    return chosen


def swing_stop_after_hit(chosen: float, swing_stop: float, hit: bool) -> float:
    """A tight stop that is hit is done. It is not moved back out to the swing stop."""
    del swing_stop, hit
    return float(chosen)


def _h4_atr(closed: list[dict[str, Any]]) -> float:
    if len(closed) < 2:
        return 0.0
    ranges: list[float] = []
    previous = _num(closed[0], "close")
    for bar in closed[1:]:
        high = _num(bar, "high")
        low = _num(bar, "low")
        ranges.append(max(high - low, abs(high - previous), abs(low - previous)))
        previous = _num(bar, "close")
    window = ranges[-14:]
    if not window:
        return 0.0
    return sum(window) / len(window)


def _pullback_inside(points: list[dict[str, Any]], kind: str, entry: float, swing_stop: float) -> float | None:
    inside = []
    for point in points:
        if point.get("kind") != kind:
            continue
        price = float(point["price"])
        if swing_stop < price < entry or entry < price < swing_stop:
            inside.append(price)
    if not inside:
        return None
    return inside[-1]


def _swing(symbol: str, bars_by_chart: dict[str, list[dict[str, Any]]], spread: float) -> dict[str, Any] | None:
    """A 4-hour break of the last swing. The stop starts at that swing. The target is the next 4-hour swing."""
    h4 = bars_by_chart.get("H4") or []
    points, highs, lows = _ends(h4)
    closed = _closed(h4)
    if len(highs) < 2 or len(lows) < 2 or len(closed) < 6:
        return None
    atr = _h4_atr(closed)
    if _break_side(closed, highs[-1]["price"], "BUY"):
        entry = _num(closed[-1], "close")
        level = float(highs[-1]["price"])
        swing_stop = float(lows[-1]["price"])
        if swing_stop >= entry:
            return None
        target = _nearest("BUY", entry, [float(point["price"]) for point in highs if float(point["price"]) > level])
        pullback = _pullback_inside(points, "LOW", entry, swing_stop)
        stop = choose_swing_stop("BUY", entry, swing_stop, pullback, atr)
        row = _offer("H4", "BUY", "SWING", entry, stop, target, _time(closed[-1]), spread, symbol, wick_limit=False)
        if row.get("target") is None:
            return None
        row["level"] = level
        row["swing_stop"] = swing_stop
        row["normal_stop"] = swing_stop
        row["tight_stop"] = stop
        row["tight"] = abs(stop - swing_stop) > 1e-9
        left = pullback is not None and entry - float(pullback) > max(float(spread or 0.0), 1e-9)
        row["order_mode"] = "MARKET" if left else "LIMIT"
        if pullback is not None and not left:
            row["limit_entry"] = round(float(pullback), 5)
        note = str(row.get("note") or "")
        extra = " Tight stop behind the last swing. Normal stop behind the structure. Exit is the structure only."
        if extra.strip() not in note:
            row["note"] = (note + extra).strip()
        return row
    if _break_side(closed, lows[-1]["price"], "SELL"):
        entry = _num(closed[-1], "close")
        level = float(lows[-1]["price"])
        swing_stop = float(highs[-1]["price"])
        if swing_stop <= entry:
            return None
        target = _nearest("SELL", entry, [float(point["price"]) for point in lows if float(point["price"]) < level])
        pullback = _pullback_inside(points, "HIGH", entry, swing_stop)
        stop = choose_swing_stop("SELL", entry, swing_stop, pullback, atr)
        row = _offer("H4", "SELL", "SWING", entry, stop, target, _time(closed[-1]), spread, symbol, wick_limit=False)
        if row.get("target") is None:
            return None
        row["level"] = level
        row["swing_stop"] = swing_stop
        row["normal_stop"] = swing_stop
        row["tight_stop"] = stop
        row["tight"] = abs(stop - swing_stop) > 1e-9
        left = pullback is not None and float(pullback) - entry > max(float(spread or 0.0), 1e-9)
        row["order_mode"] = "MARKET" if left else "LIMIT"
        if pullback is not None and not left:
            row["limit_entry"] = round(float(pullback), 5)
        note = str(row.get("note") or "")
        extra = " Tight stop behind the last swing. Normal stop behind the structure. Exit is the structure only."
        if extra.strip() not in note:
            row["note"] = (note + extra).strip()
        return row
    return None


def _on_cfd(symbol: str, price: float, book: dict[str, Any], bid: float | None, ask: float | None) -> float | None:
    """Move a futures iceberg onto the CFD. Too wide a gap is not an entry."""
    try:
        futures = float((book or {}).get("last"))
        mid = (float(bid) + float(ask)) / 2.0
    except (TypeError, ValueError):
        return None
    if futures <= 0 or mid <= 0:
        return None
    shift = mid - futures
    if abs(shift) > float(MAX_BASIS.get(symbol, 0.0)):
        return None
    return price + shift


def _ice_stop(symbol: str, spread: float) -> float:
    """Just through the iceberg. Ten times the spread is not the stop."""
    stop = float(ICE_STOP.get(symbol, 0.0) or 0.0)
    if symbol not in ICE_AUTO:
        return max(stop, spread * 10.0 if spread > 0 else 0.0)
    if spread > 0 and spread >= stop:
        return 0.0
    return stop


def _ice_here(side: str, price: float, stop: float, bid: float | None, ask: float | None) -> bool:
    """The live price is still at the iceberg. Further than the stop is gone."""
    if side == "BUY":
        if not isinstance(bid, (int, float)) or isinstance(bid, bool):
            return False
        return price - stop <= float(bid) <= price + stop
    if not isinstance(ask, (int, float)) or isinstance(ask, bool):
        return False
    return price - stop <= float(ask) <= price + stop


def _iceberg(symbol: str, bars_by_chart: dict[str, list[dict[str, Any]]], book: dict[str, Any] | None, spread: float, bid: float | None = None, ask: float | None = None) -> dict[str, Any] | None:
    if symbol not in ICE_ONLY and symbol not in ICE_AUTO:
        return None
    auto = symbol in ICE_AUTO
    ice = (book or {}).get("iceberg")
    fresh = bool((book or {}).get("fresh"))
    if isinstance(ice, dict) and ice.get("price") is not None and str(ice.get("side") or "").lower() in ("bid", "ask"):
        side_name = str(ice.get("side") or "").lower()
        side = "BUY" if side_name == "bid" else "SELL"
        try:
            raw_price = float(ice["price"])
        except (TypeError, ValueError):
            raw_price = 0.0
        price = _on_cfd(symbol, raw_price, book or {}, bid, ask) if raw_price > 0 else None
        if price is not None:
            stop_dist = _ice_stop(symbol, spread)
            if stop_dist <= 0:
                return None
            if auto and not fresh:
                return None
            if fresh:
                _LAST_ICE[symbol] = {"price": float(price), "side": side, "at": datetime.now(timezone.utc).timestamp()}
            if auto and not _ice_here(side, float(price), stop_dist, bid, ask):
                return None
            stop = price - stop_dist if side == "BUY" else price + stop_dist
            other = (book or {}).get("other") if isinstance((book or {}).get("other"), dict) else None
            target = None
            bank = "No iceberg the other way yet. The first target is 1R, and it banks early when that iceberg prints."
            if other is not None and other.get("price") is not None:
                try:
                    other_price = _on_cfd(symbol, float(other["price"]), book or {}, bid, ask)
                except (TypeError, ValueError):
                    other_price = None
                if other_price is not None and ((side == "SELL" and other_price < price) or (side == "BUY" and other_price > price)):
                    target = other_price
                    bank = "The iceberg the other way is the target. Bank there."
            if target is None:
                target = price + stop_dist if side == "BUY" else price - stop_dist
            stamp = ice.get("time")
            when = ""
            try:
                when = datetime.fromtimestamp(float(stamp), timezone.utc).isoformat()
            except (TypeError, ValueError, OSError):
                when = datetime.now(timezone.utc).isoformat()
            row = _offer("M1", side, "ICEBERG", price, stop, target, when, spread, symbol, wick_limit=False)
            shifted = abs(float(raw_price) - float(price)) > max(float(spread or 0.0), 1e-9)
            where = (
                f"The futures iceberg is {round(raw_price, 5)}. This row is the CFD price {round(float(price), 5)}. "
                if shifted
                else ""
            )
            row["note"] = where + bank + " " + str(row.get("note") or "")
            if auto:
                row["ice_order"] = "limit"
                row["note"] = (str(row["note"]) + " Auto limit on the iceberg. If price leaves, the limit comes off.").strip()
            elif not fresh:
                row["tradeable"] = False
                row["state"] = "SHOWN"
                row["note"] = "The iceberg file is stale. " + str(row.get("note") or "")
            return row
    if not fresh:
        return None
    seen = _LAST_ICE.get(symbol)
    now = datetime.now(timezone.utc).timestamp()
    if not isinstance(seen, dict) or now - float(seen.get("at") or 0) > ICE_BREAK_SECONDS:
        _LAST_ICE.pop(symbol, None)
        return None
    try:
        level = float(seen["price"])
        join = str(seen["side"])
    except (TypeError, ValueError, KeyError):
        _LAST_ICE.pop(symbol, None)
        return None
    stop_dist = _ice_stop(symbol, spread)
    if stop_dist <= 0 or level <= 0:
        return None
    room = max(spread, 0.0)
    if join == "BUY":
        if not isinstance(bid, (int, float)) or isinstance(bid, bool) or float(bid) > level - room:
            return None
        if level - float(bid) > stop_dist:
            _LAST_ICE.pop(symbol, None)
            return None
        side, entry, stop, target = "SELL", float(bid), level + stop_dist, float(bid) - stop_dist
        which = "bid"
    else:
        if not isinstance(ask, (int, float)) or isinstance(ask, bool) or float(ask) < level + room:
            return None
        if float(ask) - level > stop_dist:
            _LAST_ICE.pop(symbol, None)
            return None
        side, entry, stop, target = "BUY", float(ask), level - stop_dist, float(ask) + stop_dist
        which = "offer"
    if auto and abs(float(target) - float(entry)) + 1e-9 < stop_dist:
        return None
    when = datetime.now(timezone.utc).isoformat()
    row = _offer("M1", side, "ICEBERG_BREAK", entry, stop, target, when, spread, symbol, wick_limit=False)
    row["note"] = (
        f"The {which} iceberg at {round(level, 5)} was eaten. This is the break, the other way. "
        + str(row.get("note") or "")
    )
    if auto:
        row["ice_order"] = "market"
        row["note"] = (str(row["note"]) + " Auto market. One order. If 1R has already printed, it does not send.").strip()
    return row


def _wait(chart: str, note: str, trend: str) -> dict[str, Any]:
    return {
        "chart": chart, "side": "", "reason": "NO_SIGNAL", "r": None,
        "decision": "—", "note": note, "state": "WAIT", "trend": trend, "tradeable": False,
    }


def _live_stop(row: dict[str, Any], bid: float | None, ask: float | None, symbol: str = "") -> None:
    """A market order uses the live price. Once the first target is traded, it is late."""
    if not row.get("side") or row.get("stop") is None or row.get("entry") is None:
        return
    stop = float(row["stop"])
    targets = [float(price) for price in (row.get("targets") or []) if price is not None]
    target = row.get("target")
    if target is None and targets:
        target = targets[0]
    push = str(row.get("reason") or "") == "PUSH" and len(targets) > 1
    last = targets[-1] if push else target
    entry = float(row["entry"])
    band = _band(symbol)
    if row["side"] == "SELL":
        dead = ask is not None and stop <= float(ask)
        reward = None if last is None else entry - float(last)
        at_target = bid is not None and last is not None and float(bid) <= float(last)
        near_target = (
            bid is not None and last is not None and reward is not None
            and reward > band and float(bid) <= float(last) + band
        )
        passed = at_target or near_target
        begun = push and bid is not None and float(bid) <= float(targets[0]) + band
    else:
        dead = bid is not None and stop >= float(bid)
        reward = None if last is None else float(last) - entry
        at_target = ask is not None and last is not None and float(ask) >= float(last)
        near_target = (
            ask is not None and last is not None and reward is not None
            and reward > band and float(ask) >= float(last) - band
        )
        passed = at_target or near_target
        begun = push and ask is not None and float(ask) >= float(targets[0]) - band
    if begun and not dead and not passed:
        row["tradeable"] = False
        row["state"] = "SHOWN"
        return
    if not (dead or passed):
        return
    chart = str(row.get("chart") or "")
    trend = str(row.get("trend") or "")
    note = (
        "Price is already through this stop. Not a trade."
        if dead
        else "The last target is already reached. Not a new order."
        if push
        else "The first target is already reached. Not a new order."
    )
    row.clear()
    row.update(_wait(chart, note, trend))


def _headline(points: list[dict[str, Any]]) -> str:
    """The line on the chart. It does not open a trade."""
    trend = _trend(points)
    if trend == "UP":
        return "BULLISH"
    if trend == "DOWN":
        return "BEARISH"
    return "RANGE"


def _range_detail(points: list[dict[str, Any]]) -> str:
    """The three range results. It does not open or close a trade."""
    highs = [point for point in points if point["kind"] == "HIGH"][-2:]
    lows = [point for point in points if point["kind"] == "LOW"][-2:]
    if len(highs) < 2 or len(lows) < 2:
        return "One side is not confirming."
    higher_high = highs[1]["price"] > highs[0]["price"]
    higher_low = lows[1]["price"] > lows[0]["price"]
    lower_high = highs[1]["price"] < highs[0]["price"]
    lower_low = lows[1]["price"] < lows[0]["price"]
    if higher_high and higher_low:
        return ""
    if lower_high and lower_low:
        return ""
    if lower_high and higher_low:
        return "Price is consolidating."
    if higher_high and lower_low:
        return "The swings are getting wider."
    return "One side is not confirming."


def _range_book(market: str, bid: Any, vah: Any, val: Any, delta: Any) -> str:
    """One line under a range tag. It does not open or close a trade."""
    if str(market or "").upper() != "RANGE":
        return ""
    if isinstance(bid, bool) or not isinstance(bid, (int, float)) or float(bid) <= 0:
        return ""
    if isinstance(vah, bool) or not isinstance(vah, (int, float)):
        return ""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return ""
    if float(vah) <= float(val):
        return ""
    if isinstance(delta, bool) or not isinstance(delta, (int, float)) or abs(float(delta)) < 10:
        return ""
    price = float(bid)
    buyers = float(delta) > 0
    if price > float(vah):
        return "Buyers are still hitting above the value high." if buyers else "Sellers are hitting above the value high."
    if price < float(val):
        return "Sellers are hitting under the value low." if not buyers else "Buyers are hitting under the value low."
    return ""


def _dedupe(zones: list[dict[str, Any]], spread: float) -> list[dict[str, Any]]:
    gap = max(float(spread or 0.0), 0.0) * 2.0
    kept: list[dict[str, Any]] = []
    for zone in sorted(zones, key=lambda item: (item["kind"], float(item["price"]))):
        if kept and kept[-1]["kind"] == zone["kind"] and abs(float(zone["price"]) - float(kept[-1]["price"])) <= gap:
            continue
        kept.append(zone)
    return kept


def _collect_zones(
    levels: dict[str, Any],
    highs: list[float],
    lows: list[float],
    spread: float,
    *,
    high_name: str,
    low_name: str,
) -> list[dict[str, Any]]:
    zones: list[dict[str, Any]] = []
    for level in levels.get("levels") or []:
        name = str(level.get("name") or "LEVEL")
        if level.get("high") is not None:
            zones.append({"name": name + " HIGH", "price": float(level["high"]), "kind": "HIGH"})
        if level.get("low") is not None:
            zones.append({"name": name + " LOW", "price": float(level["low"]), "kind": "LOW"})
    for price in highs:
        zones.append({"name": high_name, "price": float(price), "kind": "HIGH"})
    for price in lows:
        zones.append({"name": low_name, "price": float(price), "kind": "LOW"})
    return _dedupe(zones, spread)


def _harvest(symbol: str, entry: float, target: float) -> str:
    dist = abs(float(target) - float(entry))
    if symbol == "XAUUSD":
        return f"{round(dist / 0.1)} pips"
    if symbol == "EURUSD":
        return f"{round(dist / 0.0001)} pips"
    if symbol == "USDJPY":
        return f"{round(dist / 0.01)} pips"
    if symbol == "NAS100":
        return f"{round(dist)} points"
    if symbol == "BTCUSD":
        return f"${round(dist)}"
    if symbol == "XAGUSD":
        return f"{dist:.3f}"
    if symbol == "WTI" or symbol == "NG-C":
        return f"{dist:.2f}"
    if symbol == "GER40" or symbol == "US30":
        return f"{round(dist)} points"
    return f"{dist:.5f}"


def _nearest_zone(side: str, entry: float, zones: list[dict[str, Any]]) -> float | None:
    ahead = _targets_ahead(side, entry, entry, zones)
    return ahead[0] if ahead else None


def _targets_ahead(side: str, entry: float, stop: float, zones: list[dict[str, Any]]) -> list[float]:
    """Every zone beyond the entry. The first has to be further than the stop."""
    risk = abs(float(entry) - float(stop))
    prices = []
    for zone in zones:
        price = round(float(zone["price"]), 5)
        if side == "BUY" and price <= entry:
            continue
        if side == "SELL" and price >= entry:
            continue
        if any(abs(price - kept) <= max(abs(entry) * 1e-8, 1e-8) for kept in prices):
            continue
        prices.append(price)
    prices.sort(reverse=(side == "SELL"))
    kept: list[float] = []
    for price in prices:
        if not kept and abs(price - entry) <= risk:
            continue
        kept.append(price)
    return kept[:4]


def _beyond(side: str, entry: float, prices: list[float], need: float) -> float | None:
    if side == "BUY":
        cands = [price for price in prices if price <= entry - need]
        return max(cands) if cands else None
    cands = [price for price in prices if price >= entry + need]
    return min(cands) if cands else None


def _stop_price(side: str, entry: float, wick: float, spread: float, beyond: list[float], *, wider: list[float] | None = None) -> float | None:
    """The wick first. If it is inside 10 times the spread, the swing beyond the zone. A higher-timeframe swing is wider."""
    need = float(spread) * 10.0 if spread and spread > 0 else 0.0
    if side == "BUY" and wick >= entry:
        wick = entry - need if need else entry - 1e-9
    if side == "SELL" and wick <= entry:
        wick = entry + need if need else entry + 1e-9
    stop = wick
    if wider:
        further = _beyond(side, entry, wider, max(abs(entry - wick), need))
        if further is not None:
            stop = further
    if need and abs(entry - stop) + 1e-9 < need:
        stop = _beyond(side, entry, list(beyond) + list(wider or []), need)
    if stop is None:
        return None
    if need and abs(entry - stop) + 1e-9 < need:
        return None
    if side == "BUY" and stop >= entry:
        return None
    if side == "SELL" and stop <= entry:
        return None
    return stop


def _turn(last: dict[str, Any], zones: list[dict[str, Any]], side: str) -> dict[str, Any] | None:
    kind = "LOW" if side == "BUY" else "HIGH"
    close = _num(last, "close")
    open_ = _num(last, "open")
    hits = []
    for zone in zones:
        if zone["kind"] != kind:
            continue
        price = float(zone["price"])
        if side == "BUY" and _num(last, "low") <= price and close > price and close >= open_:
            hits.append(zone)
        if side == "SELL" and _num(last, "high") >= price and close < price and close <= open_:
            hits.append(zone)
    if not hits:
        return None
    return min(hits, key=lambda zone: abs(float(zone["price"]) - close))


def _break_confirm(closed: list[dict[str, Any]], zones: list[dict[str, Any]], side: str) -> dict[str, Any] | None:
    if len(closed) < 3:
        return None
    older, broke, held = closed[-3], closed[-2], closed[-1]
    kind = "HIGH" if side == "BUY" else "LOW"
    hits = []
    for zone in zones:
        if zone["kind"] != kind:
            continue
        price = float(zone["price"])
        if side == "BUY":
            ok = _num(older, "close") <= price and _num(broke, "close") > price and _num(held, "close") > price
        else:
            ok = _num(older, "close") >= price and _num(broke, "close") < price and _num(held, "close") < price
        if ok:
            hits.append(zone)
    if not hits:
        return None
    close = _num(held, "close")
    return min(hits, key=lambda zone: abs(float(zone["price"]) - close))


def _sentence(state: str, reason: str, side: str, zone: dict[str, Any], entry: float, stop: float, targets: list[float], symbol: str, clock: str = "1-minute") -> str:
    edge = "buy zone" if side == "BUY" else "sell zone"
    price = round(float(zone["price"]), 5)
    if reason == "SCALP":
        what = f"The {clock} candle closed on the point of control at {price}."
    elif reason == "RANGE":
        what = f"The {clock} candle closed back out of the {edge} at {price}."
    elif reason == "PULLBACK":
        way = "up" if side == "BUY" else "down"
        what = f"The trend is {way}. The {clock} candle closed back {way} from the {edge} at {price}."
    else:
        what = f"Two {clock} candles closed through the {edge} at {price}."
    side_word = "below" if side == "BUY" else "above"
    listed = ", ".join(
        f"T{index} {round(target, 5)} {_harvest(symbol, entry, target)}"
        for index, target in enumerate(targets, 1)
    )
    return (
        f"{reason} {side}. Price is {state.lower()}. {what} "
        f"Stop {side_word} the wick at {round(stop, 5)}. {listed}."
    )


def _pack(
    symbol: str,
    chart: str,
    reason: str,
    side: str,
    state: str,
    zone: dict[str, Any],
    last: dict[str, Any],
    stop: float,
    targets: list[float],
    spread: float,
) -> dict[str, Any] | None:
    entry = _num(last, "close")
    target = targets[0]
    if side == "BUY" and not (target > entry > stop):
        return None
    if side == "SELL" and not (stop > entry > target):
        return None
    if abs(target - entry) <= abs(entry - stop):
        return None
    row = _offer(chart, side, reason, entry, stop, target, _time(last), spread, symbol, wick_limit=False)
    if not row.get("tradeable"):
        return None
    row["targets"] = [round(price, 5) for price in targets]
    row["harvest"] = " · ".join(
        f"T{index} {_harvest(symbol, entry, price)}" for index, price in enumerate(targets, 1)
    )
    row["market"] = state
    row["score_on"] = "M1"
    row["zone"] = float(zone["price"])
    row["note"] = _sentence(state, reason, side, zone, entry, stop, targets, symbol, "4-hour" if chart == "SWING" else "1-minute")
    return row


def _choose(
    symbol: str,
    chart: str,
    state: str,
    closed: list[dict[str, Any]],
    zones: list[dict[str, Any]],
    spread: float,
    beyond: list[float],
    *,
    wider: list[float] | None = None,
    swing_stop: bool = False,
) -> dict[str, Any] | None:
    if len(closed) < 3 or not zones:
        return None
    last = closed[-1]
    found: list[tuple[str, str, dict[str, Any]]] = []
    for side in ("BUY", "SELL"):
        zone = _break_confirm(closed, zones, side)
        if zone is not None:
            found.append(("BREAK", side, zone))
    if not found:
        for side in ("BUY", "SELL"):
            zone = _turn(last, zones, side)
            if zone is None:
                continue
            with_trend = (state == "BULLISH" and side == "BUY") or (state == "BEARISH" and side == "SELL")
            found.append(("PULLBACK" if with_trend else "RANGE", side, zone))
    if not found:
        return None
    close = _num(last, "close")
    reason, side, zone = min(found, key=lambda item: abs(float(item[2]["price"]) - close))
    if swing_stop:
        pad = max(float(spread) * 10.0, PIP.get(symbol, 0.0) or 0.0)
        stop = float(zone["price"]) - pad if side == "BUY" else float(zone["price"]) + pad
        further = _beyond(side, close, list(wider or []), abs(close - stop))
        if further is not None and abs(close - further) > abs(close - stop):
            stop = further
        if spread > 0 and abs(close - stop) + 1e-9 < spread * 10.0:
            return None
        if side == "BUY" and stop >= close:
            return None
        if side == "SELL" and stop <= close:
            return None
    else:
        if reason == "BREAK":
            earlier = closed[-2]
            wick = min(_num(earlier, "low"), _num(last, "low")) if side == "BUY" else max(_num(earlier, "high"), _num(last, "high"))
        else:
            wick = _num(last, "low") if side == "BUY" else _num(last, "high")
        stop = _stop_price(side, close, wick, spread, beyond, wider=wider)
        if stop is None:
            return None
    targets = _targets_ahead(side, close, stop, zones)
    if not targets:
        return None
    return _pack(symbol, chart, reason, side, state, zone, last, stop, targets, spread)


def _prices(points: list[dict[str, Any]], kind: str, count: int = 6) -> list[float]:
    return [float(point["price"]) for point in points if point["kind"] == kind][-count:]


def _bars_for(row: dict[str, Any], bars_by_chart: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    name = str(row.get("score_on") or "M1")
    return bars_by_chart.get(name) or bars_by_chart.get(str(row.get("chart"))) or []


def _two_closes(closed: list[dict[str, Any]], level: float, side: str) -> bool:
    if len(closed) < 2:
        return False
    first, second = closed[-2], closed[-1]
    if side == "BUY":
        return _num(first, "close") > level and _num(second, "close") > level
    return _num(first, "close") < level and _num(second, "close") < level


def _touched(closed: list[dict[str, Any]], level: float, side: str) -> bool:
    if not closed:
        return False
    last = closed[-1]
    if side == "BUY":
        return _num(last, "high") >= level
    return _num(last, "low") <= level


def _reached_target(side: str, price: float, bid: float | None, ask: float | None, closed: list[dict[str, Any]]) -> bool:
    """The bid through a sell target counts. So does the ask through a buy target. Two closes count as well."""
    if side == "SELL" and isinstance(bid, (int, float)) and not isinstance(bid, bool) and float(bid) <= price:
        return True
    if side == "BUY" and isinstance(ask, (int, float)) and not isinstance(ask, bool) and float(ask) >= price:
        return True
    return _two_closes(closed, price, side)


def _stop_holds(side: str, stop: Any, entry: float, bid: float | None, ask: float | None) -> bool:
    """A stop counts while the price has not gone through it. It does not have to sit beyond the entry."""
    if isinstance(stop, bool) or not isinstance(stop, (int, float)) or float(stop) <= 0:
        return False
    price = float(stop)
    if side == "BUY":
        if isinstance(bid, (int, float)) and not isinstance(bid, bool) and float(bid) > 0:
            return price < float(bid)
        return entry > 0 and price < entry
    if side == "SELL":
        if isinstance(ask, (int, float)) and not isinstance(ask, bool) and float(ask) > 0:
            return price > float(ask)
        return entry > 0 and price > entry
    return False


def auto_stop_ok(symbol: str, entry: float, stop: float) -> bool:
    """True only when this scalp stop is inside that symbol's band."""
    band = AUTO_STOP.get(symbol)
    if not band:
        return False
    try:
        dist = abs(float(entry) - float(stop))
    except (TypeError, ValueError):
        return False
    low, high = band
    return low - 1e-9 <= dist <= high + 1e-9


def day_read(symbol: str, vah: float, poc: float, val: float) -> str:
    """BALANCE, TREND UP, or TREND DOWN. A wide map is a trend only when value sits at one end."""
    try:
        high, mid, low = float(vah), float(poc), float(val)
    except (TypeError, ValueError):
        return ""
    if not (low <= mid <= high) or high <= low:
        return ""
    cut = float(DAY_WIDTH.get(symbol, 0.0) or 0.0)
    if cut <= 0:
        return ""
    width = high - low
    pos = (mid - low) / width
    if width > cut and pos >= (2.0 / 3.0):
        return "TREND UP"
    if width > cut and pos <= (1.0 / 3.0):
        return "TREND DOWN"
    return "BALANCE"


def break_even_price(
    symbol: str,
    side: str,
    entry: float,
    bid: float | None,
    ask: float | None,
    current: Any,
) -> tuple[float | None, str]:
    """A small lock past the entry. None means the button does not send."""
    buffer = float(BE_BUFFER.get(symbol, 0.0) or 0.0)
    if side not in {"BUY", "SELL"} or entry <= 0 or buffer <= 0:
        return None, "No buffer is set for this symbol. Nothing was sent."
    price = entry + buffer if side == "BUY" else entry - buffer
    if side == "BUY":
        if isinstance(bid, bool) or not isinstance(bid, (int, float)) or float(bid) <= 0:
            return None, "No live bid. Nothing was sent."
        if price >= float(bid):
            return None, "The buffered stop is already through the bid. Nothing was sent."
        held = isinstance(current, (int, float)) and not isinstance(current, bool) and float(current) > 0
        if held and float(current) >= price and float(current) < float(bid):
            return None, "The stop on the ticket is already better. Nothing was sent."
    else:
        if isinstance(ask, bool) or not isinstance(ask, (int, float)) or float(ask) <= 0:
            return None, "No live ask. Nothing was sent."
        if price <= float(ask):
            return None, "The buffered stop is already through the ask. Nothing was sent."
        held = isinstance(current, (int, float)) and not isinstance(current, bool) and float(current) > 0
        if held and float(current) <= price and float(current) > float(ask):
            return None, "The stop on the ticket is already better. Nothing was sent."
    return round(price, 5), ""


def _r_multiple(entry: float, stop: float, price: float) -> float | None:
    risk = abs(float(entry) - float(stop))
    if risk <= 0:
        return None
    return round(abs(float(price) - float(entry)) / risk, 2)


def _guide(
    row: dict[str, Any],
    book: dict[str, Any] | None,
    closed: list[dict[str, Any]],
    symbol: str,
    bid: float | None = None,
    ask: float | None = None,
    open_trade: bool = False,
) -> str:
    """An open trade does not say hold until 90% of its own first R is made."""
    if not row.get("side") or row.get("entry") is None or row.get("book_scalp"):
        return ""
    targets = [float(price) for price in (row.get("targets") or []) if price is not None]
    if not targets and row.get("target") is not None:
        targets = [float(row["target"])]
    if not targets:
        return ""
    side = str(row["side"])
    entry = float(row["entry"])
    protective = _stop_holds(side, row.get("stop"), entry, bid, ask)
    stop = float(row["stop"]) if protective else entry
    book = book or {}

    def _signed(name: str) -> bool | None:
        value = book.get(name)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return None
        if side == "BUY":
            return value > 0
        return value < 0

    with_60 = _signed("delta_60s")
    with_5 = _signed("delta_5s")
    known = with_60 is not None
    passed = [price for price in targets if _reached_target(side, price, bid, ask, closed)]
    remaining = [price for price in targets if price not in passed]
    at_zone = any(_touched(closed, price, side) for price in remaining or targets)
    absorption = bool(book.get("absorption")) and at_zone
    longer_raw = book.get("delta_60s")
    quiet = isinstance(longer_raw, (int, float)) and not isinstance(longer_raw, bool) and abs(float(longer_raw)) < 10
    both_against = (not quiet) and with_60 is False and with_5 is False
    row["targets"] = [round(price, 5) for price in targets]
    if protective:
        row["legs"] = [
            {"price": round(price, 5), "r": _r_multiple(entry, stop, price)}
            for price in targets
        ]
        row["harvest"] = " · ".join(
            f"T{index} {_r_multiple(entry, stop, price) or 0:.2f}R"
            for index, price in enumerate(targets, 1)
        )
    else:
        row["legs"] = [{"price": round(price, 5), "r": None} for price in targets]
        row["harvest"] = "—"
        row["r"] = None
    aim = remaining[0] if remaining else targets[-1]
    risk = abs(entry - stop)
    mark = None
    if side == "BUY" and isinstance(bid, (int, float)) and not isinstance(bid, bool):
        mark = float(bid)
    elif side == "SELL" and isinstance(ask, (int, float)) and not isinstance(ask, bool):
        mark = float(ask)
    traveled = 0.0
    if mark is not None:
        traveled = (mark - entry) if side == "BUY" else (entry - mark)
        if traveled < 0:
            traveled = 0.0
    near_target = False
    if mark is not None:
        span = abs(float(aim) - entry)
        if risk > 0 and span <= risk * 1.25:
            near_target = traveled >= span * 0.90
        else:
            near_target = abs(mark - float(aim)) <= _band(symbol)
    one_r = risk > 0 and traveled + 1e-9 >= risk
    book_agrees = _hold_full(side, book)
    if passed and not remaining:
        line = f"The last target {round(passed[-1], 5)} is reached."
    elif open_trade:
        line = _open_guide(
            side=side,
            entry=entry,
            stop=float(row["stop"]) if protective else None,
            bid=bid,
            ask=ask,
            targets=targets,
            book=book,
            symbol=symbol,
        )["line"]
    elif not known and passed and remaining:
        line = (
            f"{round(passed[-1], 5)} is reached. No 60-second delta in this book. "
            f"The next target is {round(remaining[0], 5)}. Nothing says hold or bank."
        )
    elif not known:
        line = "No 60-second delta in this book. The targets stay. Nothing says hold or bank."
    elif both_against and near_target:
        line = "Bank. Both clocks are against the trade and the price is near the target."
    elif passed and remaining and book_agrees:
        line = f"Hold the rest for {round(remaining[0], 5)}."
    elif one_r and not both_against:
        line = "Move to break even."
    else:
        line = "Hold. The stop is still the exit."
    if not open_trade and (
        line in {"Move to break even.", "Hold. The stop is still the exit."}
        or line.startswith("Bank.")
        or line.startswith("Hold the rest")
    ):
        line = ""
    previous = str(row.get("guide") or "")
    row["guide"] = line
    sentence = str(row.get("note") or "").strip()
    if previous and sentence.endswith(previous):
        sentence = sentence[: -len(previous)].rstrip()
    if line and not sentence.endswith(line):
        sentence = (sentence + " " + line).strip()
    row["note"] = sentence
    if remaining and not both_against and not absorption:
        row["target"] = round(float(remaining[0]), 5)
    elif passed:
        row["target"] = round(float(passed[-1]), 5)
    if row.get("target") is not None and protective:
        multiple = _r_multiple(entry, float(row["stop"]), float(row["target"]))
        if multiple is not None:
            row["r"] = multiple
    return line


def _coming(
    live: dict[str, Any] | None,
    zones: list[dict[str, Any]],
    area: tuple[float, float, float] | None,
    symbol: str,
    spread: float,
    beyond: list[float],
) -> dict[str, Any] | None:
    """The live candle is at the value low or the value high. A swing in the middle stays quiet."""
    if not live or area is None:
        return None
    val, _poc, vah = area
    slack = _band(symbol)
    watched = [dict(zone) for zone in zones if zone.get("price") is not None]
    watched.append({"name": "VALUE LOW", "price": float(val), "kind": "LOW"})
    watched.append({"name": "VALUE HIGH", "price": float(vah), "kind": "HIGH"})
    low = _num(live, "low")
    high = _num(live, "high")
    close = _num(live, "close")
    open_ = _num(live, "open")
    hits: list[tuple[float, str, dict[str, Any], bool]] = []
    for zone in watched:
        price = float(zone["price"])
        if zone.get("kind") == "LOW" and price <= val + slack and low <= price <= high:
            hits.append((abs(price - close), "BUY", zone, close > price and close >= open_))
        if zone.get("kind") == "HIGH" and price >= vah - slack and low <= price <= high:
            hits.append((abs(price - close), "SELL", zone, close < price and close <= open_))
    if not hits:
        return None
    _distance, side, zone, back = min(hits, key=lambda item: item[0])
    price = round(float(zone["price"]), 5)
    entry = float(price)
    wick = low if side == "BUY" else high
    stop = _stop_price(side, entry, wick, spread, beyond)
    if stop is not None:
        targets = _targets_ahead(side, entry, stop, watched)
        preview = {"side": side, "entry": entry, "stop": stop, "targets": targets, "target": targets[0] if targets else None}
        _use_value_target(preview, area)
        targets = [float(level) for level in (preview.get("targets") or [])]
    else:
        ahead = []
        for level in watched:
            level_price = float(level["price"])
            if side == "BUY" and level_price > entry:
                ahead.append(level_price)
            elif side == "SELL" and level_price < entry:
                ahead.append(level_price)
        other = float(vah if side == "BUY" else val)
        if (side == "BUY" and other > entry) or (side == "SELL" and other < entry):
            ahead.append(other)
        targets = []
        for level_price in sorted(ahead, reverse=(side == "SELL")):
            if any(abs(level_price - kept) <= max(abs(entry) * 1e-8, 1e-8) for kept in targets):
                continue
            targets.append(level_price)
            if len(targets) == 4:
                break
    risk = abs(entry - float(stop)) if stop is not None else 0.0
    planned = []
    for level_price in targets:
        multiple = round(abs(level_price - entry) / risk, 2) if risk > 0 else None
        planned.append({"price": round(level_price, 5), "r": multiple})
    listed = " · ".join(
        f"TP{index} {item['price']} {item['r']}R" if item["r"] is not None else f"TP{index} {item['price']}"
        for index, item in enumerate(planned, 1)
    )
    first_r = planned[0]["r"] if planned else None
    if back and (first_r is None or float(first_r) + 1e-9 < BUTTON_R):
        if first_r is None:
            text = f"The 1-minute candle has closed back out of {price}. The first target has no R. Not a trade."
        else:
            text = (
                f"The 1-minute candle has closed back out of {price}. "
                f"The first target is {first_r}R. Not a trade."
            )
        state = "COMING"
    elif back:
        text = f"The 1-minute candle has closed back out of {price}. It is a trade when that candle finishes."
        state = "CLOSING BACK"
    else:
        text = f"Price is trading into {price}. Not a trade until the 1-minute candle closes back out."
        state = "COMING"
    if listed:
        text = text + " " + listed + "."
    return {
        "side": side,
        "zone": price,
        "name": zone.get("name"),
        "state": state,
        "time": _time(live),
        "text": text,
        "stop": None if stop is None else round(float(stop), 5),
        "targets": planned,
        "tps": listed,
    }


def _both_against(side: str, book: dict[str, Any] | None) -> bool:
    """Both clocks are against the trade, and the 60-second book is not quiet."""
    def signed(name: str) -> float | None:
        value = (book or {}).get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    short = signed("delta_5s")
    longer = signed("delta_60s")
    if short is None or longer is None or abs(longer) < 10:
        return False
    if side == "BUY":
        return short < 0 and longer < 0
    return short > 0 and longer > 0


def _push(
    symbol: str,
    closed: list[dict[str, Any]],
    zones: list[dict[str, Any]],
    spread: float,
    area: tuple[float, float, float] | None,
    book: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """A finished close back out of a middle swing. The wick is the stop. Not an order."""
    if area is None or not closed or not zones:
        return None
    last = closed[-1]
    close = _num(last, "close")
    found: list[tuple[str, dict[str, Any]]] = []
    for side in ("BUY", "SELL"):
        zone = _turn(last, zones, side)
        if zone is None:
            continue
        if _at_edge({"side": side, "zone": float(zone["price"])}, area, symbol):
            continue
        found.append((side, zone))
    if not found:
        return None
    side, zone = min(found, key=lambda item: abs(float(item[1]["price"]) - close))
    entry = close
    stop = _num(last, "low") if side == "BUY" else _num(last, "high")
    if side == "BUY" and stop >= entry:
        return None
    if side == "SELL" and stop <= entry:
        return None
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    if symbol == "EURUSD" and risk <= _band(symbol, 1.5):
        return None
    natural_stop = stop
    if symbol == "XAUUSD" and risk + 1e-9 < GOLD_MIN_STOP:
        stop = _gold_stop(side, entry, stop)
        risk = abs(entry - stop)
    if symbol == "BTCUSD" and risk + 1e-9 < 50.0:
        stop = round(entry - 50.0, 5) if side == "BUY" else round(entry + 50.0, 5)
        risk = abs(entry - stop)
    ahead: list[float] = []
    for level in zones:
        level_price = float(level["price"])
        if side == "BUY" and level_price > entry:
            ahead.append(level_price)
        elif side == "SELL" and level_price < entry:
            ahead.append(level_price)
    if not ahead:
        return None
    nearest = min(ahead) if side == "BUY" else max(ahead)
    multiple = round(abs(nearest - entry) / risk, 2)
    ordered = sorted(set(round(price, 5) for price in ahead), reverse=(side == "SELL"))
    if multiple < BUTTON_R:
        listed = f"TP1 {round(nearest, 5)} {multiple}R"
        return {
            "chart": "INTRADAY",
            "side": side,
            "reason": "PUSH",
            "r": multiple,
            "decision": "HIGH RISK",
            "note": (
                f"HIGH RISK. The 1-minute candle closed back out of {round(float(zone['price']), 5)}. "
                f"The stop is the wick. The next swing is under 1.5R. No button. {listed}."
            ).strip(),
            "state": "HIGH RISK",
            "trend": "",
            "tradeable": False,
            "button": False,
            "entry": round(entry, 5),
            "stop": round(stop, 5),
            "natural_stop": round(natural_stop, 5),
            "risk_stop": round(stop, 5),
            "target": round(nearest, 5),
            "targets": [round(price, 5) for price in ordered[:4]],
            "time": _time(last),
            "zone": round(float(zone["price"]), 5),
            "harvest": listed,
            "push": True,
            "score_on": "M1",
        }
    if multiple < 2:
        if _both_against(side, book):
            return None
        listed = f"TP1 {round(nearest, 5)} {multiple}R"
        longer = (book or {}).get("delta_60s")
        quiet = isinstance(longer, (int, float)) and not isinstance(longer, bool) and abs(float(longer)) < 10
        extra = " The book is quiet." if quiet else ""
        if spread and float(spread) > risk * 0.1 + 1e-9:
            return {
                "chart": "INTRADAY",
                "side": side,
                "reason": "PUSH",
                "r": multiple,
                "decision": "HIGH RISK",
                "note": (
                    f"HIGH RISK. The 1-minute candle closed back out of {round(float(zone['price']), 5)}. "
                    f"The stop is the wick. The next swing is {multiple}R. "
                    f"The spread is more than a tenth of the stop. Not an order.{extra} {listed}."
                ).strip(),
                "state": "HIGH RISK",
                "trend": "",
                "tradeable": False,
                "button": False,
                "entry": round(entry, 5),
                "stop": round(stop, 5),
                "natural_stop": round(natural_stop, 5),
                "risk_stop": round(stop, 5),
                "target": round(nearest, 5),
                "targets": [round(price, 5) for price in ordered[:4]],
                "time": _time(last),
                "zone": round(float(zone["price"]), 5),
                "harvest": listed,
                "push": True,
                "score_on": "M1",
            }
        return {
            "chart": "INTRADAY",
            "side": side,
            "reason": "PUSH",
            "r": multiple,
            "decision": "HIGH RISK",
            "note": (
                f"HIGH RISK. The 1-minute candle closed back out of {round(float(zone['price']), 5)}. "
                f"The stop is the wick. The next swing is {multiple}R. The button stays. Auto will not send it.{extra} {listed}."
            ).strip(),
            "state": "HIGH RISK",
            "trend": "",
            "tradeable": False,
            "button": True,
            "entry": round(entry, 5),
            "stop": round(stop, 5),
            "natural_stop": round(natural_stop, 5),
            "risk_stop": round(stop, 5),
            "target": round(nearest, 5),
            "targets": [round(price, 5) for price in ordered[:4]],
            "time": _time(last),
            "zone": round(float(zone["price"]), 5),
            "harvest": listed,
            "push": True,
            "score_on": "M1",
        }
    if spread and float(spread) > risk * 0.1 + 1e-9:
        return {
            "chart": "INTRADAY",
            "side": side,
            "reason": "PUSH",
            "r": multiple,
            "decision": "PUSH",
            "note": (
                f"The 1-minute candle closed back out of {round(float(zone['price']), 5)}. "
                "The stop is the wick. The target is the next swing. "
                "The spread is more than a tenth of the stop. Not an order."
            ).strip(),
            "state": "SHOWN",
            "trend": "",
            "tradeable": False,
            "button": False,
            "entry": round(entry, 5),
            "stop": round(stop, 5),
            "natural_stop": round(natural_stop, 5),
            "risk_stop": round(stop, 5),
            "target": round(nearest, 5),
            "targets": [round(price, 5) for price in ordered[:4]],
            "time": _time(last),
            "zone": round(float(zone["price"]), 5),
            "harvest": f"TP1 {round(nearest, 5)} {multiple}R",
            "score_on": "M1",
        }
    return {
        "chart": "INTRADAY",
        "side": side,
        "reason": "PUSH",
        "r": multiple,
        "decision": "PUSH",
        "note": (
            f"The 1-minute candle closed back out of {round(float(zone['price']), 5)}. "
            f"The stop is the wick. The target is the next swing."
        ).strip(),
        "state": "READY",
        "trend": "",
        "tradeable": True,
        "button": True,
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "natural_stop": round(natural_stop, 5),
        "risk_stop": round(stop, 5),
        "target": round(nearest, 5),
        "targets": [round(price, 5) for price in ordered[:4]],
        "time": _time(last),
        "zone": round(float(zone["price"]), 5),
        "harvest": f"TP1 {round(nearest, 5)} {multiple}R",
        "score_on": "M1",
    }


def _at_edge(row: dict[str, Any], area: tuple[float, float, float], symbol: str) -> bool:
    """A buy only at the value low. A sell only at the value high. The middle is not this row."""
    val, _poc, vah = area
    zone = row.get("zone")
    if zone is None or not row.get("side"):
        return False
    slack = _band(symbol)
    if row["side"] == "BUY":
        return float(zone) <= val + slack
    return float(zone) >= vah - slack


def _scalp(
    symbol: str,
    closed: list[dict[str, Any]],
    zones: list[dict[str, Any]],
    spread: float,
    area: tuple[float, float, float] | None,
    state: str,
) -> dict[str, Any] | None:
    """The close is on the point of control. The target is the next zone. One order."""
    if area is None or not closed:
        return None
    val, poc, vah = area
    if len(closed) >= 2:
        older = _num(closed[-2], "close")
        newer = _num(closed[-1], "close")
        if (older < val and newer < val) or (older > vah and newer > vah):
            return None
    last = closed[-1]
    close = _num(last, "close")
    if abs(close - poc) > _band(symbol):
        return None
    low = _num(last, "low")
    high = _num(last, "high")
    open_ = _num(last, "open")
    side = None
    if low <= poc <= close and close >= open_:
        side = "BUY"
    elif high >= poc >= close and close <= open_:
        side = "SELL"
    if side is None:
        return None
    kind = "LOW" if side == "BUY" else "HIGH"
    zone = {"name": "POINT OF CONTROL", "price": poc, "kind": kind}
    wick = low if side == "BUY" else high
    stop = _stop_price(side, close, wick, spread, [float(item["price"]) for item in zones])
    if stop is None:
        return None
    neighbor = _num(closed[-2], "low" if side == "BUY" else "high") if len(closed) >= 2 else wick
    stop, _widened = structure_stop(symbol, side, close, float(stop), [float(neighbor)] if neighbor else [])
    if not scalp_stop_allowed(symbol, close, stop):
        return None
    targets = _targets_ahead(side, close, stop, zones)
    if not targets:
        other = vah if side == "BUY" else val
        if (side == "BUY" and other > close) or (side == "SELL" and other < close):
            targets = [other]
    if not targets:
        return None
    return _pack(symbol, "SCALP", "SCALP", side, state, zone, last, stop, targets, spread)


def _value_break(
    symbol: str,
    closed: list[dict[str, Any]],
    zones: list[dict[str, Any]],
    spread: float,
    area: tuple[float, float, float] | None,
) -> dict[str, Any] | None:
    """The last two closes just left value. An older close is not a new market order."""
    if area is None or len(closed) < 3:
        return None
    val, poc, vah = area
    prior = _num(closed[-3], "close")
    older = _num(closed[-2], "close")
    newer = _num(closed[-1], "close")
    if older > vah and newer > vah and prior <= vah:
        start, side, level = closed[-1], "BUY", vah
    elif older < val and newer < val and prior >= val:
        start, side, level = closed[-1], "SELL", val
    else:
        return None
    entry = _num(start, "close")
    pad = max(float(spread) * 10.0, PIP.get(symbol, 0.0) or 0.0)
    stop = (level + pad) if side == "SELL" else (level - pad)
    if side == "SELL" and stop <= entry:
        stop = entry + pad
    if side == "BUY" and stop >= entry:
        stop = entry - pad
    targets = _targets_ahead(side, entry, stop, zones)
    if not targets:
        if side == "SELL" and poc < entry:
            targets = [poc]
        elif side == "BUY" and poc > entry:
            targets = [poc]
    if not targets:
        span = abs(vah - val)
        projected = (level - span) if side == "SELL" else (level + span)
        if span > 0 and ((side == "SELL" and projected < entry) or (side == "BUY" and projected > entry)):
            targets = [round(projected, 5)]
    if not targets:
        return None
    zone = {
        "name": "VALUE LOW" if side == "SELL" else "VALUE HIGH",
        "price": level,
        "kind": "LOW" if side == "SELL" else "HIGH",
    }
    row = _pack(symbol, "SWING", "BREAK", side, "TREND", zone, start, stop, targets, spread)
    if row is None:
        return None
    row["note"] = (
        f"BREAK {side}. Price left value. Two 4-hour candles closed outside {round(level, 5)}. "
        f"Stop back inside value at {round(float(row['stop']), 5)}. "
        + str(row.get("note") or "")
    ).strip()
    return row


def _listed(book: dict[str, Any] | None, name: str) -> float | None:
    try:
        value = float((book or {}).get(name))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _is_yesterday(level: float, book: dict[str, Any] | None) -> bool:
    for name in ("yesterday_high", "yesterday_low"):
        other = _listed(book, name)
        if other is None:
            continue
        if abs(float(level) - other) <= max(abs(float(level)) * 1e-4, 1e-8):
            return True
    return False


def next_level(side: str, price: float, book: dict[str, Any] | None) -> tuple[float | None, str]:
    """The unfinished high or low when that price is on this chart. Otherwise the next swing.

    Yesterday's high and yesterday's low are not used.
    """
    if side not in {"BUY", "SELL"}:
        return None, ""
    unfinished_key = "unfinished_high" if side == "BUY" else "unfinished_low"
    swing_key = "chart_high" if side == "BUY" else "chart_low"
    for key, kind in ((unfinished_key, "unfinished"), (swing_key, "swing")):
        level = _listed(book, key)
        if level is None or _is_yesterday(level, book):
            continue
        if side == "BUY" and level > float(price):
            return level, kind
        if side == "SELL" and level < float(price):
            return level, kind
    return None, ""


def _chart_swings(book: dict[str, Any] | None, side: str) -> list[float]:
    """Every swing high above, or swing low below, already stored for this chart."""
    key = "swing_highs" if side == "BUY" else "swing_lows"
    raw = (book or {}).get(key)
    prices: list[float] = []
    if isinstance(raw, list):
        for item in raw:
            try:
                price = float(item)
            except (TypeError, ValueError):
                continue
            if price > 0:
                prices.append(price)
    if prices:
        return prices
    one = _listed(book, "chart_high" if side == "BUY" else "chart_low")
    return [] if one is None else [float(one)]


def next_past(
    side: str,
    price: float,
    book: dict[str, Any] | None,
    symbol: str = "",
) -> tuple[float | None, str]:
    """The nearest high or low strictly past price. The first target itself is not the remainder."""
    if side not in {"BUY", "SELL"}:
        return None, ""
    mark = float(price)
    best: tuple[float, str] | None = None

    def _keep(level: float | None, kind: str) -> None:
        nonlocal best
        if level is None or _is_yesterday(float(level), book):
            return
        level = float(level)
        if side == "BUY" and not level > mark:
            return
        if side == "SELL" and not (0 < level < mark):
            return
        if best is None:
            best = (level, kind)
            return
        closer = level < best[0] if side == "BUY" else level > best[0]
        if closer:
            best = (level, kind)

    unfinished = _listed(book, "unfinished_high" if side == "BUY" else "unfinished_low")
    _keep(unfinished, "unfinished")
    for level in _chart_swings(book, side):
        _keep(level, "swing")
    if best is None:
        return None, ""
    return best


def _ahead_target(
    symbol: str,
    side: str,
    entry: float,
    risk: float,
    book: dict[str, Any] | None,
) -> tuple[float | None, float | None, str]:
    """The unfinished price when it is at least 1.5R. Otherwise the next swing that is.

    The second value is the nearest price in front, even when that is under 1.5R.
    A swing on this chart is not thrown out for being far. An unfinished price is not thrown out for being far. Yesterday is not used.
    """
    if side not in {"BUY", "SELL"} or risk <= 0:
        return None, None, ""
    nearest: float | None = None
    nearest_kind = ""

    def _nearer(level: float, kind: str) -> None:
        nonlocal nearest, nearest_kind
        if nearest is None:
            nearest, nearest_kind = level, kind
            return
        closer = level < nearest if side == "BUY" else level > nearest
        if closer:
            nearest, nearest_kind = level, kind

    unfinished = _listed(book, "unfinished_high" if side == "BUY" else "unfinished_low")
    if (
        unfinished is not None
        and not _is_yesterday(float(unfinished), book)
        and ((side == "BUY" and float(unfinished) > float(entry)) or (side == "SELL" and 0 < float(unfinished) < float(entry)))
    ):
        _nearer(float(unfinished), "unfinished")
        if abs(float(unfinished) - float(entry)) / risk + 1e-9 >= BUTTON_R:
            return float(unfinished), float(unfinished), "unfinished"
    chosen: float | None = None
    ordered = sorted(_chart_swings(book, side), reverse=(side == "SELL"))
    seen = 1 if nearest is not None else 0
    for level in ordered:
        if seen >= 2:
            break
        if _is_yesterday(level, book):
            continue
        if side == "BUY" and not level > float(entry):
            continue
        if side == "SELL" and not (0 < level < float(entry)):
            continue
        _nearer(level, "swing")
        seen += 1
        if chosen is None and abs(level - float(entry)) / risk + 1e-9 >= BUTTON_R:
            chosen = level
    if chosen is not None:
        return chosen, chosen, "swing"
    return None, nearest, nearest_kind


def daily_range_factor(d1: list[dict[str, Any]]) -> dict[str, Any]:
    """Today's high minus low, divided by the last 14 completed days. Today is not in the average.

    Over 1 means the day is already spent, so a leave banks its first target and does not trail.
    The factor never moves the stop. A missing file leaves the trail on.
    """
    bars = [bar for bar in d1 if isinstance(bar, dict)]
    empty = {"factor": None, "today": None, "average": None, "days": 0, "trail": True}
    if len(bars) < 6:
        return empty
    ranges: list[float] = []
    for bar in bars[:-1][-14:]:
        try:
            span = float(bar["high"]) - float(bar["low"])
        except (KeyError, TypeError, ValueError):
            continue
        if span > 0:
            ranges.append(span)
    try:
        today = float(bars[-1]["high"]) - float(bars[-1]["low"])
    except (KeyError, TypeError, ValueError):
        today = 0.0
    if len(ranges) < 5 or today <= 0:
        empty["days"] = len(ranges)
        return empty
    average = sum(ranges) / len(ranges)
    factor = today / average
    return {
        "factor": round(factor, 2),
        "today": round(today, 5),
        "average": round(average, 5),
        "days": len(ranges),
        "trail": factor <= 1.0,
    }


def _left_value(
    symbol: str,
    m1: list[dict[str, Any]],
    book: dict[str, Any] | None,
    spread: float,
    bid: float | None,
    ask: float | None,
    state: str,
) -> dict[str, Any]:
    """The wall gave way and trades are going through it. One minute outside the value file is not this."""
    view = depth_state(symbol, book, bid, ask)
    if not view.get("have"):
        return _wait("LEAVE", "The book is not on this price. Not a trade.", state)
    kind = str(view.get("kind") or "")
    hit = str(view.get("hit") or "")
    if kind == "flip_up" and hit == "BUYERS":
        side = "BUY"
        wall = view.get("thick_ask")
    elif kind == "flip_down" and hit == "SELLERS":
        side = "SELL"
        wall = view.get("thick_bid")
    else:
        return _wait("LEAVE", "The wall is still there, or trades have not gone through it. Not a trade.", state)
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return _wait("LEAVE", "No live price. Not a trade.", state)
    entry = float(ask) if side == "BUY" else float(bid)
    if not isinstance(wall, (int, float)) or isinstance(wall, bool):
        wall = entry
    stop, _widened = structure_stop(symbol, side, entry, float(wall), [])
    risk = abs(entry - stop)
    if risk <= 0:
        return _wait("LEAVE", "The stop is not back through the price that gave way. Not a trade.", state)
    if symbol == "XAUUSD" and risk + 1e-9 < GOLD_MIN_STOP:
        stop = _gold_stop(side, entry, stop)
        risk = abs(entry - stop)
    chosen, nearest, target_kind = _ahead_target(symbol, side, entry, risk, book)
    target = chosen if chosen is not None else nearest
    which = "high" if side == "BUY" else "low"
    if target is None:
        return _wait("LEAVE", "The wall gave way. No next " + which + " is ahead. Not a trade.", state)
    multiple = abs(float(target) - entry) / risk
    trade = chosen is not None
    named = ("unfinished " if target_kind == "unfinished" else "next swing ") + which
    note = (
        "The wall gave way and trades are going through it. "
        "The stop is back through " + format(round(float(wall), 5), ".5f") + ". The target is the " + named + " "
        + format(round(float(target), 5), ".5f") + " " + format(round(multiple, 2), ".2f") + "R."
    )
    if not trade:
        note += " The first target is under 1.5R. Not a trade."
    closed = _closed(m1)
    return {
        "chart": "LEAVE",
        "side": side,
        "reason": "LEAVE",
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "risk_stop": round(stop, 5),
        "target": round(float(target), 5),
        "targets": [round(float(target), 5)] if trade else [],
        "r": round(multiple, 2),
        "time": _time(closed[-1]) if closed else "",
        "tradeable": trade,
        "button": trade,
        "state": "READY" if trade else "SHOWN",
        "market": state,
        "note": note,
    }


def _next_printed(side: str, entry: float, zones: list[dict[str, Any]]) -> float | None:
    """The next low for a sell, or the next high for a buy. A high is not a sell target."""
    kind = "HIGH" if side == "BUY" else "LOW"
    prices: list[float] = []
    for zone in zones:
        if str(zone.get("kind") or "") != kind:
            continue
        try:
            price = float(zone["price"])
        except (TypeError, ValueError):
            continue
        if side == "BUY" and price > entry + 1e-9:
            prices.append(price)
        elif side == "SELL" and price < entry - 1e-9:
            prices.append(price)
    if not prices:
        return None
    prices.sort(reverse=(side == "SELL"))
    return prices[0]


def _break_block(
    side: str,
    entry: float,
    stop: float,
    target: float,
    level: float,
    spread: float,
    bid: float | None,
    ask: float | None,
) -> str:
    """No button if the stop does not clear the live price, or the next price is already through."""
    risk = abs(float(entry) - float(stop))
    if spread > 0 and (risk + 1e-9 < float(spread) or abs(float(entry) - float(level)) + 1e-9 < float(spread)):
        return "The stop does not clear the spread. Not a new order."
    try:
        live = float(bid if side == "BUY" else ask)
    except (TypeError, ValueError):
        live = 0.0
    if live > 0 and side == "SELL" and live >= float(stop):
        return "The stop is not above the ask. Not a new order."
    if live > 0 and side == "BUY" and live <= float(stop):
        return "The stop is not under the bid. Not a new order."
    if live > 0 and ((side == "BUY" and live >= float(target)) or (side == "SELL" and live <= float(target))):
        return "The price is already through the next price. Not a new order."
    return ""


def _load_breaks() -> dict[str, Any]:
    try:
        raw = json.loads(Path("accepted_breaks.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _save_breaks(raw: dict[str, Any]) -> None:
    Path("accepted_breaks.json").write_text(json.dumps(raw), encoding="utf-8")


def _break_order(
    symbol: str,
    side: str,
    entry: float,
    stop: float,
    target: float,
    when: str,
    level: float,
    spread: float,
) -> dict[str, Any] | None:
    """One acceptance order. Under 1R is not a button. The spread has to clear."""
    risk = abs(float(entry) - float(stop))
    reward = abs(float(target) - float(entry))
    if risk <= 0 or reward <= 0:
        return None
    if side == "SELL" and not (stop > entry > target):
        return None
    if side == "BUY" and not (target > entry > stop):
        return None
    if spread > 0 and (risk + 1e-9 < float(spread) or abs(entry - level) + 1e-9 < float(spread)):
        return None
    ratio = reward / risk
    if ratio + 1e-9 < 1.0:
        return None
    where = "value low" if side == "SELL" else "value high"
    return {
        "chart": "INTRADAY",
        "side": side,
        "reason": "BREAK",
        "accepted": True,
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "risk_stop": round(stop, 5),
        "target": round(target, 5),
        "targets": [round(target, 5)],
        "zone": round(level, 5),
        "r": round(ratio, 2),
        "time": when,
        "ready": True,
        "tradeable": True,
        "button": True,
        "state": "READY",
        "score_on": "M15",
        "harvest": "—",
        "note": (
            f"Two 15-minute closes left the {where}. "
            f"The stop is back inside value at {round(stop, 5)}. "
            f"The next price is {round(target, 5)}."
        ),
    }


def _break_zones(zones: list[dict[str, Any]], book: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The highs and lows already on the chart, including the unfinished line."""
    found = [dict(zone) for zone in zones]
    book = book if isinstance(book, dict) else {}
    for name, kind in (("unfinished_high", "HIGH"), ("unfinished_low", "LOW")):
        try:
            price = float(book.get(name) or 0)
        except (TypeError, ValueError):
            price = 0.0
        if price > 0:
            found.append({"name": name.replace("_", " ").upper(), "price": price, "kind": kind})
    return found


def _place_break(
    symbol: str,
    rows: list[dict[str, Any]],
    m15: list[dict[str, Any]],
    area: tuple[float, float, float] | None,
    spread: float,
    zones: list[dict[str, Any]],
    bid: float | None,
    ask: float | None,
) -> None:
    """Two 15-minute closes outside value. The one before them was inside. It stays until price closes back in."""
    intra = next((row for row in rows if row.get("chart") == "INTRADAY"), None)
    if intra is None or area is None:
        return
    closed = _closed(m15)
    if len(closed) < 3:
        return
    val, _poc, vah = area
    newer = _num(closed[-1], "close")
    book = _load_breaks()
    saved = book.get(symbol) if isinstance(book.get(symbol), dict) else None
    market = str(intra.get("market") or "")
    if saved:
        side = str(saved.get("side") or "")
        still = (side == "SELL" and newer < val) or (side == "BUY" and newer > vah)
        if not still:
            book.pop(symbol, None)
            _save_breaks(book)
            if str(intra.get("reason") or "") == "BREAK":
                intra.clear()
                intra.update(_wait("INTRADAY", "Price closed back inside value. Not a break.", market))
                intra["market"] = market
            return
        kept = dict(saved)
        try:
            entry = float(kept["entry"])
            stop_price = float(kept["stop"])
            target = float(kept["target"])
            level = float(kept.get("zone") or 0)
        except (TypeError, ValueError, KeyError):
            book.pop(symbol, None)
            _save_breaks(book)
            return
        block = _break_block(side, entry, stop_price, target, level, spread, bid, ask)
        if block:
            kept["tradeable"] = False
            kept["button"] = False
            kept["state"] = "SHOWN"
            kept["note"] = block
        kept["chart"] = "INTRADAY"
        kept["market"] = market
        intra.clear()
        intra.update(kept)
        return
    prior = _num(closed[-3], "close")
    older = _num(closed[-2], "close")
    if older < val and newer < val and prior >= val:
        side, level = "SELL", val
    elif older > vah and newer > vah and prior <= vah:
        side, level = "BUY", vah
    else:
        return
    pad = max(float(spread or 0.0), float(PIP.get(symbol, 0.0) or 0.0))
    if pad <= 0:
        return
    stop = (level + pad) if side == "SELL" else (level - pad)
    target = _next_printed(side, newer, zones)
    if target is None:
        return
    if (side == "SELL" and newer <= target) or (side == "BUY" and newer >= target):
        return
    order = _break_order(symbol, side, newer, stop, target, _time(closed[-1]), level, spread)
    if order is None:
        return
    block = _break_block(side, newer, stop, target, level, spread, bid, ask)
    if block:
        return
    order["market"] = market
    book[symbol] = {key: value for key, value in order.items() if key != "market"}
    _save_breaks(book)
    intra.clear()
    intra.update(order)


def _quiet_wrong_side(rows: list[dict[str, Any]]) -> None:
    """The break is the side. The other side loses the button. The row stays."""
    side = ""
    for row in rows:
        if row.get("chart") == "INTRADAY" and row.get("accepted") and row.get("side") in {"BUY", "SELL"}:
            side = str(row["side"])
            break
    if not side:
        return
    line = "Price left the value low. Not a buy." if side == "SELL" else "Price left the value high. Not a sell."
    for row in rows:
        if str(row.get("side") or "") in {"", side} or not row.get("tradeable"):
            continue
        _silence(row, line)
        row["button"] = False


def _silence(row: dict[str, Any], text: str) -> None:
    if not row.get("side") or not row.get("tradeable"):
        return
    row["tradeable"] = False
    row["state"] = "SHOWN"
    note = str(row.get("note") or "")
    if text not in note:
        row["note"] = (text + " " + note).strip()


def _spent(symbol: str, chart: str, side: str, zone: float) -> bool:
    """One order per zone on the fast rows and the scalp. The swing is allowed to show beside them."""
    if chart not in ("INTRADAY", "INTERDAY", "SCALP"):
        return False
    state = _load_state()
    band = _band(symbol)
    for item in (state.get("spent_zones") or {}).values():
        if item.get("symbol") != symbol or item.get("chart") != chart or item.get("side") != side:
            continue
        try:
            if abs(float(item.get("zone")) - float(zone)) <= band:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _limits(row: dict[str, Any], symbol: str, spread: float) -> None:
    """A missing quote, a one-pip euro stop, and a gold stop inside $2 are not buttons. A raw quote can have no spread."""
    if not row.get("side") or row.get("entry") is None or row.get("stop") is None or not row.get("tradeable"):
        return
    if spread is None or float(spread) < 0:
        _silence(row, "The spread is not on the quote, so this is not an order.")
        return
    risk = abs(float(row["entry"]) - float(row["stop"]))
    if symbol == "EURUSD" and risk <= _band(symbol, 1.5):
        _silence(row, "The stop is about one pip. Not a trade.")
        return
    if symbol == "XAUUSD" and str(row.get("chart") or "") in {"INTERDAY", "RESPONSIVE"} and not row.get("accepted") and risk + 1e-9 < GOLD_MIN_STOP:
        _silence(row, "The stop is under $2. Not a trade.")
        return
    if symbol == "XAUUSD" and row.get("chart") != "SCALP" and not row.get("accepted") and risk + 1e-9 < GOLD_MIN_STOP:
        if str(row.get("chart") or "") == "UNFINISHED" and risk + 1e-9 < GOLD_WICK_FLOOR:
            _silence(row, "The unfinished wick is under $1.70. Not a trade.")
            return
        side = str(row.get("side") or "")
        entry = float(row["entry"])
        row["stop"] = _gold_stop(side, entry, float(row["stop"]))
        if row.get("risk_stop") is not None:
            row["risk_stop"] = row["stop"]
        target = row.get("target")
        if target is None and row.get("targets"):
            target = row["targets"][0]
        try:
            new_risk = abs(entry - float(row["stop"]))
            if target is not None and new_risk > 0:
                row["r"] = round(abs(float(target) - entry) / new_risk, 2)
        except (TypeError, ValueError):
            pass
        if str(row.get("chart") or "") == "UNFINISHED":
            row["wick_half"] = True
            text = "The wick stop was at least $1.70 and inside $2. The stop is $2."
        else:
            text = "The wick stop was inside $2. The stop is $2."
        note = str(row.get("note") or "")
        if text not in note:
            row["note"] = (note + " " + text).strip()
        return
    if symbol == "BTCUSD" and row.get("chart") != "SCALP" and risk + 1e-9 < 50.0:
        side = str(row.get("side") or "")
        entry = float(row["entry"])
        row["stop"] = round(entry - 50.0, 5) if side == "BUY" else round(entry + 50.0, 5)
        if row.get("risk_stop") is not None:
            row["risk_stop"] = row["stop"]
        target = row.get("target")
        if target is None and row.get("targets"):
            target = row["targets"][0]
        try:
            new_risk = abs(entry - float(row["stop"]))
            if target is not None and new_risk > 0:
                row["r"] = round(abs(float(target) - entry) / new_risk, 2)
                if row["r"] + 1e-9 < BUTTON_R:
                    _silence(row, "The stop is $50 and the target is under 1.5R. Not a trade.")
        except (TypeError, ValueError):
            pass
        note = str(row.get("note") or "")
        text = "The wick was inside $50. The stop is $50."
        if text not in note:
            row["note"] = (note + " " + text).strip()
        return


TEST_STATE = Path("failed_break_state.json")
TEST_LOG = Path("failed_break_log.jsonl")


def _flow_snap(book: dict[str, Any] | None) -> dict[str, Any]:
    book = book or {}
    ice = book.get("iceberg") if isinstance(book.get("iceberg"), dict) else {}
    return {
        "delta_5s": book.get("delta_5s"),
        "delta_60s": book.get("delta_60s"),
        "absorption": bool(book.get("absorption")),
        "iceberg": ice.get("price"),
        "iceberg_side": ice.get("side"),
        "sweep": bool(book.get("sweep_consumed")),
        "pulled": bool(book.get("size_pulled")),
    }


def _probe(bars: list[dict[str, Any]], val: float, vah: float) -> dict[str, Any] | None:
    """The latest close back through a low under value, or a high over value."""
    found: dict[str, Any] | None = None
    index = 0
    count = len(bars)
    while index < count:
        low = _num(bars[index], "low")
        high = _num(bars[index], "high")
        if low < val or high > vah:
            side = "BUY" if low < val else "SELL"
            if low < val and high > vah:
                side = "BUY" if (val - low) >= (high - vah) else "SELL"
            extreme = low if side == "BUY" else high
            extreme_at = index
            cursor = index
            while cursor < count:
                bar_low = _num(bars[cursor], "low")
                bar_high = _num(bars[cursor], "high")
                if side == "BUY" and bar_low > val and cursor > extreme_at:
                    break
                if side == "SELL" and bar_high < vah and cursor > extreme_at:
                    break
                if side == "BUY" and bar_low < extreme:
                    extreme = bar_low
                    extreme_at = cursor
                if side == "SELL" and bar_high > extreme:
                    extreme = bar_high
                    extreme_at = cursor
                cursor += 1
            close_at = None
            for later in range(extreme_at, count):
                close = _num(bars[later], "close")
                if (side == "BUY" and close > extreme) or (side == "SELL" and close < extreme):
                    close_at = later
                    break
            found = {"side": side, "extreme": extreme, "extreme_at": extreme_at, "close_at": close_at, "bars": bars}
            index = max(cursor, extreme_at + 1)
            continue
        index += 1
    return found


def _m15_against(m15: list[dict[str, Any]], side: str) -> bool:
    """The last two 15-minute swings are still moving against this side. No extra rule."""
    points = swings(m15)
    if side == "SELL":
        highs = [point for point in points if point["kind"] == "HIGH"][-2:]
        return len(highs) == 2 and highs[1]["price"] > highs[0]["price"]
    if side == "BUY":
        lows = [point for point in points if point["kind"] == "LOW"][-2:]
        return len(lows) == 2 and lows[1]["price"] < lows[0]["price"]
    return False


def _range_gold_targets(entry: float, stop: float, targets: list[float]) -> list[float] | None:
    """A target at least 1R. One inside $8 is preferred. A farther one still counts."""
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    near: list[float] = []
    far: list[float] = []
    for price in targets:
        distance = abs(float(price) - entry)
        if distance + 1e-9 < risk:
            continue
        if distance <= 8.0 + 1e-9:
            near.append(float(price))
        else:
            far.append(float(price))
    if near:
        return near + far
    return far or None


def _range_level_open(symbol: str, side: str, extreme: float, entry: float, band: float = 8.0) -> bool:
    """One responsive order per level. The same excess may keep updating."""
    try:
        saved = json.loads(TEST_STATE.read_text(encoding="utf-8")) if TEST_STATE.exists() else {}
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(saved, dict):
        return False
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for item in saved.values():
        if not isinstance(item, dict) or not item.get("ordered"):
            continue
        if item.get("symbol") != symbol or str(item.get("side") or "") != side:
            continue
        opened = str(item.get("opened") or item.get("candle") or "")
        if not opened.startswith(today):
            continue
        try:
            prior_entry = float(item.get("entry"))
            prior_extreme = float(item.get("extreme"))
        except (TypeError, ValueError):
            continue
        if abs(prior_extreme - extreme) <= 1e-9:
            continue
        if abs(prior_entry - entry) <= float(band):
            return True
    return False


def _mark_range_order(symbol: str, side: str, extreme: float) -> None:
    key = "|".join((str(symbol), str(side), str(round(float(extreme), 5))))
    try:
        saved = json.loads(TEST_STATE.read_text(encoding="utf-8")) if TEST_STATE.exists() else {}
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(saved, dict):
        return
    item = saved.get(key)
    if not isinstance(item, dict):
        return
    item["ordered"] = True
    try:
        TEST_STATE.write_text(json.dumps(saved), encoding="utf-8")
    except OSError:
        return


def _saved_edges(levels: dict[str, Any], bars_by_chart: dict[str, list[dict[str, Any]]], book: dict[str, Any] | None) -> tuple[list[float], list[float]]:
    """The highs and lows the chart can draw, including the unfinished price."""
    highs: list[float] = []
    lows: list[float] = []

    def add(bucket: list[float], price: Any) -> None:
        try:
            value = float(price)
        except (TypeError, ValueError):
            return
        if value <= 0 or any(abs(value - kept) <= 1e-9 for kept in bucket):
            return
        bucket.append(value)

    for pool in liquidity(levels, bars_by_chart):
        if pool.get("kind") == "RANGE":
            add(highs, pool.get("high"))
            add(lows, pool.get("low"))
        elif pool.get("kind") == "HIGH":
            add(highs, pool.get("price"))
        elif pool.get("kind") == "LOW":
            add(lows, pool.get("price"))
    if isinstance(book, dict):
        add(highs, book.get("unfinished_high"))
        add(lows, book.get("unfinished_low"))
    return highs, lows


def _small_plan(side: str, price: float | None) -> str:
    """The early fade is the small one. The confirmed trade is the close back through the next band."""
    if side == "SELL":
        named = f" at {round(price, 5)}" if price else ""
        return (
            "Bank the profit this one gives. Do not hold it for the far target. "
            "The stop is still the exit. The confirmed sell is a close back under the next high" + named + "."
        )
    named = f" at {round(price, 5)}" if price else ""
    return (
        "Bank the profit this one gives. Do not hold it for the far target. "
        "The stop is still the exit. The confirmed buy is a close back through the next low" + named + "."
    )


def _failed_test(
    symbol: str,
    m1: list[dict[str, Any]],
    m15: list[dict[str, Any]],
    area: tuple[float, float, float] | None,
    book: dict[str, Any] | None,
    spread: float,
    bid: float | None,
    ask: float | None,
    market: str = "",
    ahead_highs: list[float] | None = None,
    ahead_lows: list[float] | None = None,
) -> dict[str, Any]:
    """A 1-minute close back through an excess. The button is only on that candle, and only while value is still ahead."""
    if area is None:
        raw_val = _price_field(book, "val")
        raw_poc = _price_field(book, "poc")
        raw_vah = _price_field(book, "vah")
        if (
            raw_val is not None
            and raw_poc is not None
            and raw_vah is not None
            and raw_val <= raw_poc <= raw_vah
        ):
            return _wait(
                "RESPONSIVE",
                "The value area is on the chart. The point of control is "
                + format(float(raw_poc), ".2f")
                + ". It is too far from this price. Not a trade.",
                "",
            )
        return _wait("RESPONSIVE", "Value area is not on this chart yet. Not a trade.", "")
    val, poc, vah = area
    minute = _closed(m1)
    probe = _probe(minute, val, vah) if len(minute) >= 5 else None
    source = "1-minute"
    if probe is None or probe.get("close_at") is None:
        return _wait("RESPONSIVE", "No close back through a low under value or a high over value. Not a trade.", "")
    show = int(probe["close_at"]) >= len(probe["bars"]) - 1
    side = str(probe["side"])
    series: list[dict[str, Any]] = probe["bars"]
    extreme = float(probe["extreme"])
    close_at = int(probe["close_at"])
    entry = _num(series[close_at], "close")
    if side == "BUY" and not entry < val:
        return _wait("RESPONSIVE", "The close is already through the value low. Not a trade.", "")
    if side == "SELL" and not entry > vah:
        return _wait("RESPONSIVE", "The close is already through the value high. Not a trade.", "")
    pad = max(float(spread), _band(symbol))
    natural = extreme - pad if side == "BUY" else extreme + pad
    if symbol == "XAGUSD" and abs(entry - natural) + 1e-9 < float(BE_MOVE["XAGUSD"]):
        return _wait("RESPONSIVE", "The stop is inside 0.20. Not a trade.", "")
    if symbol == "XAGUSD" and _range_level_open(symbol, side, extreme, entry, float(BE_MOVE["XAGUSD"])):
        return _wait("RESPONSIVE", "A responsive order is already at this level. Not a new trade.", "")
    stop = natural
    risk = abs(entry - stop)
    if risk <= 0:
        return _wait("RESPONSIVE", "The stop is not beyond the extreme. Not a trade.", "")
    floor = float(BE_MOVE.get(symbol, 0.0) or 0.0)
    if floor > 0 and risk + 1e-9 < floor:
        if symbol == "XAUUSD":
            return {
                "chart": "RESPONSIVE",
                "side": side,
                "reason": "RESPONSIVE",
                "entry": round(float(entry), 5),
                "stop": round(float(stop), 5),
                "risk_stop": round(float(stop), 5),
                "target": None,
                "targets": [],
                "tradeable": False,
                "button": False,
                "state": "SHOWN",
                "market": market,
                "note": "The stop is under $2. Not a trade.",
            }
        elif symbol == "XAGUSD":
            return _wait("RESPONSIVE", "The stop is inside 0.20. Not a trade.", "")
        else:
            return _wait("RESPONSIVE", "The stop is under the minimum. Not a trade.", "")
    room = float(RESPONSIVE_ROOM.get(symbol, 0.0) or 0.0)
    if room > 0 and risk + 1e-9 < room:
        if symbol == "BTCUSD":
            why = "The stop is inside $50. Not a trade."
        else:
            why = "The stop is inside 80 points. Not a trade."
        return _wait("RESPONSIVE", why, "")
    ranging = str(market).upper() == "RANGE"
    if ranging and symbol == "XAUUSD" and _range_level_open(symbol, side, extreme, entry):
        return _wait("RESPONSIVE", "A responsive order is already at this level. Not a new trade.", "")
    ladder = [val, poc, vah] if side == "BUY" else [vah, poc, val]
    targets = [price for price in ladder if (price > entry if side == "BUY" else price < entry)]
    if not targets:
        return _wait("RESPONSIVE", "Price is already through the value low, the point of control, and the value high. Not a new entry.", "")
    far = vah if side == "BUY" else val
    deciding = [
        price for price in (poc, far)
        if (price > entry if side == "BUY" else price < entry) and abs(float(price) - entry) > risk
    ]
    if not deciding:
        return _wait("RESPONSIVE", "The point of control and the far side are not further than the stop. Not a trade.", "")
    if symbol == "USDJPY":
        beyond = [price for price in targets if abs(float(price) - entry) > risk]
        if not beyond:
            return _wait("RESPONSIVE", "The point of control and the far side are not further than the stop. Not a trade.", "")
        targets = beyond
    if ranging and symbol == "XAUUSD":
        held = _range_gold_targets(entry, stop, targets)
        if not held:
            far_price = vah if side == "BUY" else val
            if not ((side == "BUY" and far_price > entry) or (side == "SELL" and far_price < entry)):
                far_price = targets[-1]
            refused = _wait("RESPONSIVE", "The first target is under 1R. Not a trade.", "")
            refused["old_range"] = {
                "side": side,
                "entry": entry,
                "stop": stop,
                "target": far_price,
                "risk": risk,
            }
            return refused
        targets = held
    furthest = entry
    adverse = entry
    stopped = False
    live = bid if side == "BUY" else ask
    if isinstance(live, (int, float)) and not isinstance(live, bool):
        furthest = max(furthest, float(live)) if side == "BUY" else min(furthest, float(live))
        adverse = min(adverse, float(live)) if side == "BUY" else max(adverse, float(live))
    for bar in series[close_at + 1:]:
        if side == "BUY":
            furthest = max(furthest, _num(bar, "high"))
            adverse = min(adverse, _num(bar, "low"))
            if _num(bar, "low") <= stop:
                stopped = True
        else:
            furthest = min(furthest, _num(bar, "low"))
            adverse = max(adverse, _num(bar, "high"))
            if _num(bar, "high") >= stop:
                stopped = True
    if side == "BUY":
        reached_value = furthest + 1e-9 >= val
        reached_poc = furthest + 1e-9 >= poc
        reached_far = furthest + 1e-9 >= vah
    else:
        reached_value = furthest - 1e-9 <= vah
        reached_poc = furthest - 1e-9 <= poc
        reached_far = furthest - 1e-9 <= val
    ratios = [round(abs(price - entry) / risk, 2) for price in targets]
    band = _band(symbol)
    still_high = None
    still_low = None

    def _unfinished(name: str) -> float:
        if not isinstance(book, dict):
            return 0.0
        try:
            value = float(book.get(name))
        except (TypeError, ValueError):
            return 0.0
        return value if value > 0 else 0.0

    if side == "SELL" and str(market).upper() == "BULLISH":
        unfinished = _unfinished("unfinished_high")
        if unfinished > entry + band:
            above = [unfinished]
        else:
            anchor = unfinished if unfinished else entry
            above = sorted(price for price in (ahead_highs or []) if price > anchor + band)[:2]
            above = [price for price in above if price > entry + band]
        if above:
            still_high = min(above)
    if side == "BUY" and str(market).upper() == "BEARISH":
        unfinished = _unfinished("unfinished_low")
        if unfinished and unfinished < entry - band:
            below = [unfinished]
        else:
            anchor = unfinished if unfinished else entry
            below = sorted((price for price in (ahead_lows or []) if price < anchor - band), reverse=True)[:2]
            below = [price for price in below if price < entry - band]
        if below:
            still_low = max(below)
    at_signal = close_at >= len(series) - 1
    _remember_test({
        "symbol": symbol, "side": side, "extreme": extreme, "entry": entry, "stop": stop,
        "target": targets[0], "targets": targets, "r": ratios, "value_low": val, "poc": poc,
        "value_high": vah, "candle": _time(series[close_at]), "candle_size": source,
        "spread": spread, "mae": round(abs(entry - adverse), 5), "furthest": furthest,
        "stopped": stopped, "reached_value": reached_value, "reached_poc": reached_poc,
        "reached_far": reached_far, "flow": _flow_snap(book), "flow_at_signal": at_signal,
    })
    levels = " ".join(f"T{index} {round(price, 5)} {ratio:.2f}R" for index, (price, ratio) in enumerate(zip(targets, ratios), 1))
    row = {
        "chart": "RESPONSIVE", "side": side, "reason": "RESPONSIVE", "r": ratios[0],
        "decision": "—", "note": "", "state": "READY",
        "trend": "", "tradeable": True, "entry": entry, "stop": stop, "risk_stop": stop,
        "target": targets[0], "targets": targets, "time": _time(series[close_at]),
    }
    _guide(row, book, series, symbol, bid, ask)
    guide = str(row.pop("guide", "") or "")
    row["note"] = (
        f"RESPONSIVE {side}. Excess {round(extreme, 5)}. "
        f"The {source} candle closed back at {round(entry, 5)}. Stop {round(stop, 5)}. {levels}. {guide}"
    ).strip()
    live_px = bid if side == "BUY" else ask
    first = float(targets[0])
    printed = (
        side == "BUY" and isinstance(ask, (int, float)) and not isinstance(ask, bool) and float(ask) >= first
    ) or (
        side == "SELL" and isinstance(bid, (int, float)) and not isinstance(bid, bool) and float(bid) <= first
    )
    if printed:
        return _wait("RESPONSIVE", "The first target is already reached. Not a new order.", "")
    if symbol == "USDJPY" and float(ratios[0]) + 1e-9 < BUTTON_R:
        later = [price for price, ratio in zip(targets, ratios) if float(ratio) + 1e-9 >= BUTTON_R]
        if not later:
            row["tradeable"] = False
            row["button"] = False
            row["state"] = "SHOWN"
            row["late"] = False
            row["note"] = (
                f"From {round(entry, 5)} the stop stays {round(stop, 5)}. "
                f"{round(float(targets[0]), 5)} is {ratios[0]}R. The first target is under 1.5R. Not a trade."
            )
            return row
        targets = later
        ratios = [round(abs(float(price) - entry) / risk, 2) for price in targets]
        row["target"] = targets[0]
        row["targets"] = targets
        row["r"] = ratios[0]
        row["note"] = (
            str(row.get("note") or "")
            + f" The nearest level is under 1.5R. The target is the next one, {round(float(targets[0]), 5)} {ratios[0]}R."
        ).strip()
    if side == "SELL" and str(market).upper() == "BULLISH":
        row["high_risk"] = True
        row["note"] = (str(row.get("note") or "") + " Higher risk. The price is still rising. The stop is the exit.").strip()
        if still_high is not None and _buying(book):
            row["note"] = (str(row.get("note") or "") + f" A high is still above at {round(still_high, 5)}. The market is still rising.").strip()
    if side == "BUY" and str(market).upper() == "BEARISH":
        row["high_risk"] = True
        row["note"] = (str(row.get("note") or "") + " Higher risk. The price is still falling. The stop is the exit.").strip()
        if still_low is not None and _selling(book):
            row["note"] = (str(row.get("note") or "") + f" A low is still below at {round(still_low, 5)}. The market is still falling.").strip()
    if ranging and symbol == "XAUUSD":
        row["range_gold"] = True
    if ranging and _m15_against(m15, side):
        row["range_against"] = True
    if ranging and symbol == "XAUUSD" and row.get("tradeable"):
        _mark_range_order(symbol, side, extreme)
    if symbol == "XAGUSD" and row.get("tradeable"):
        row["min_stop"] = float(BE_MOVE["XAGUSD"])
        _mark_range_order(symbol, side, extreme)
    higher = (side == "SELL" and str(market).upper() == "BULLISH") or (
        side == "BUY" and str(market).upper() == "BEARISH"
    )
    if higher and row.get("tradeable"):
        band = _band(symbol)
        if side == "SELL":
            prices = [price for price in (ahead_highs or []) if price > entry + band]
            if still_high is not None:
                prices.append(still_high)
            unfinished = _unfinished("unfinished_high")
            if unfinished > entry + band:
                prices.append(unfinished)
            named = min(prices) if prices else None
        else:
            prices = [price for price in (ahead_lows or []) if price < entry - band]
            if still_low is not None:
                prices.append(still_low)
            unfinished = _unfinished("unfinished_low")
            if unfinished and unfinished < entry - band:
                prices.append(unfinished)
            named = max(prices) if prices else None
        row["note"] = (str(row.get("note") or "") + " " + _small_plan(side, named)).strip()
    return row


def _buying(book: dict[str, Any] | None) -> bool:
    if not isinstance(book, dict):
        return False
    delta = book.get("delta_60s")
    return isinstance(delta, (int, float)) and not isinstance(delta, bool) and float(delta) > 0


def _selling(book: dict[str, Any] | None) -> bool:
    if not isinstance(book, dict):
        return False
    delta = book.get("delta_60s")
    return isinstance(delta, (int, float)) and not isinstance(delta, bool) and float(delta) < 0


def _wall_price(book: dict[str, Any] | None, name: str) -> float | None:
    if not isinstance(book, dict):
        return None
    try:
        value = float(book.get(name))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _book_lines(symbol: str, row: dict[str, Any], book: dict[str, Any] | None, bid: float | None, ask: float | None, spread: float) -> str:
    """Name the live size. A bank sentence is only the higher-risk responsive case. Nothing is closed."""
    if str(row.get("chart") or "") not in {"INTRADAY", "SCALP", "RESPONSIVE", "PRIOR", "BALANCE", "UNFINISHED"}:
        return ""
    if not row.get("tradeable") or not row.get("side"):
        return ""
    side = str(row.get("side"))
    try:
        entry = float(row.get("entry"))
        target = float(row.get("target")) if row.get("target") is not None else None
    except (TypeError, ValueError):
        return ""
    room = max(abs(float(spread or 0.0)), _band(symbol) * 4.0, float(BE_MOVE.get(symbol, 0.0) or 0.0))
    parts: list[str] = []
    ask_wall = _wall_price(book, "ask_wall")
    bid_wall = _wall_price(book, "bid_wall")
    if side == "BUY" and ask_wall is not None and isinstance(ask, (int, float)) and not isinstance(ask, bool) and ask_wall > float(ask):
        where = "the next zone " if target is not None and target > entry and abs(ask_wall - target) <= room else ""
        line = f"Offers sitting at {where}{round(ask_wall, 5)}."
        if _buying(book):
            line += " The book is still pushing into it."
        parts.append(line)
    if side == "SELL" and bid_wall is not None and isinstance(bid, (int, float)) and not isinstance(bid, bool) and bid_wall < float(bid):
        where = "the next zone " if target is not None and target < entry and abs(bid_wall - target) <= room else ""
        line = f"Bids sitting at {where}{round(bid_wall, 5)}."
        if _selling(book):
            line += " The book is still pushing into it."
        parts.append(line)
    against = (side == "SELL" and str(row.get("market") or "").upper() == "BULLISH") or (
        side == "BUY" and str(row.get("market") or "").upper() == "BEARISH"
    )
    if str(row.get("chart")) == "RESPONSIVE" and against:
        unfinished = _wall_price(book, "unfinished_high" if side == "SELL" else "unfinished_low")
        if side == "SELL" and ask_wall is not None and isinstance(bid, (int, float)) and not isinstance(bid, bool):
            in_favor = float(bid) < entry - max(abs(float(spread or 0.0)), 0.0)
            at_band = unfinished is not None and abs(ask_wall - unfinished) <= room
            if in_favor and at_band and not (_selling(book) and ask_wall is None):
                parts.append("Bank. Size is still above and the market is still rising. The stop is still the exit.")
        if side == "BUY" and bid_wall is not None and isinstance(ask, (int, float)) and not isinstance(ask, bool):
            in_favor = float(ask) > entry + max(abs(float(spread or 0.0)), 0.0)
            at_band = unfinished is not None and abs(bid_wall - unfinished) <= room
            if in_favor and at_band and not (_buying(book) and bid_wall is None):
                parts.append("Bank. Size is still below and the market is still falling. The stop is still the exit.")
    return " ".join(parts)


def _remember_test(fields: dict[str, Any]) -> dict[str, Any]:
    """One record per excess low or high. A later price updates it. The same entry is not written again."""
    key = "|".join((str(fields["symbol"]), str(fields["side"]), str(round(float(fields["extreme"]), 5))))
    try:
        state = json.loads(TEST_STATE.read_text(encoding="utf-8")) if TEST_STATE.exists() else {}
    except (OSError, json.JSONDecodeError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    prior = state.get(key) if isinstance(state.get(key), dict) else None
    milestone = (
        bool(fields["reached_value"]), bool(fields["reached_poc"]),
        bool(fields["reached_far"]), bool(fields["stopped"]),
    )
    if prior is None:
        prior = {
            **fields,
            "opened": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "milestone": list(milestone),
        }
        _test_event({"event": "OPEN", **prior})
    else:
        old = tuple(prior.get("milestone") or [])
        moved = prior.get("furthest") != fields["furthest"] or old != milestone
        prior["furthest"] = fields["furthest"]
        prior["mae"] = fields["mae"]
        prior["milestone"] = list(milestone)
        if moved and old != milestone:
            prior["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            _test_event({
                "event": "UPDATE", "symbol": fields["symbol"], "side": fields["side"],
                "extreme": fields["extreme"], "entry": fields["entry"], "stop": fields["stop"],
                "targets": fields["targets"], "r": fields["r"], "furthest": fields["furthest"],
                "mae": fields["mae"], "milestone": list(milestone),
            })
    state[key] = prior
    try:
        TEST_STATE.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass
    return prior


def _test_event(row: dict[str, Any]) -> None:
    try:
        with TEST_LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except OSError:
        return


def _ny(moment: datetime | None = None) -> datetime:
    now = moment or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(NY)


def _load_auction() -> dict[str, Any]:
    try:
        state = json.loads(AUCTION.read_text(encoding="utf-8")) if AUCTION.exists() else {}
    except (OSError, json.JSONDecodeError):
        state = {}
    return state if isinstance(state, dict) else {}


def _save_auction(state: dict[str, Any]) -> None:
    try:
        AUCTION.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        return


def _bar_ny(bar: dict[str, Any]) -> datetime | None:
    text = str(_time(bar) or "")
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(NY)


def _cash_start(now: datetime) -> datetime:
    """The latest 9:30 New York that has already started. Weekends roll back to Friday."""
    day = now
    if day.weekday() >= 5:
        day = day - timedelta(days=day.weekday() - 4)
    start = day.replace(hour=9, minute=30, second=0, microsecond=0)
    if now < start:
        prev = day - timedelta(days=1)
        while prev.weekday() >= 5:
            prev = prev - timedelta(days=1)
        start = prev.replace(hour=9, minute=30, second=0, microsecond=0)
    return start


def _remember_prior(symbol: str, area: tuple[float, float, float] | None) -> None:
    """One snapshot per New York date, taken at or after 16:00. Today's snapshot is not yesterday."""
    if symbol not in PAIRS or area is None:
        return
    now = _ny()
    if (now.hour, now.minute) < (16, 0) or now.weekday() >= 5:
        return
    day = now.date().isoformat()
    state = _load_auction()
    book = state.setdefault("prior", {})
    rows = book.get(symbol) if isinstance(book.get(symbol), list) else []
    if any(isinstance(item, dict) and item.get("day") == day for item in rows):
        return
    val, poc, vah = area
    rows.append({"day": day, "val": float(val), "poc": float(poc), "vah": float(vah)})
    book[symbol] = rows[-6:]
    _save_auction(state)


def _prior_area(symbol: str, session: datetime) -> tuple[float, float, float] | None:
    rows = (_load_auction().get("prior") or {}).get(symbol)
    if not isinstance(rows, list):
        return None
    day = session.date().isoformat()
    older = [item for item in rows if isinstance(item, dict) and str(item.get("day") or "") < day]
    if not older:
        return None
    saved = older[-1]
    try:
        val, poc, vah = float(saved["val"]), float(saved["poc"]), float(saved["vah"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (val <= poc <= vah) or vah <= val:
        return None
    return val, poc, vah


def _freeze(symbol: str, chart: str, side: str, level: float, day: str, fields: dict[str, Any]) -> dict[str, Any]:
    """The first prices for this level stand. A later tick does not become a new entry."""
    state = _load_auction()
    fired = state.setdefault("fired", {})
    key = "|".join((symbol, chart, side, str(round(float(level), 2)), day))
    saved = fired.get(key) if isinstance(fired.get(key), dict) else None
    if saved is not None:
        return saved
    fired[key] = fields
    if len(fired) > 400:
        for old in list(fired)[:-400]:
            fired.pop(old, None)
    _save_auction(state)
    return fields


def _auction_order(
    chart: str,
    side: str,
    reason: str,
    entry: float,
    stop: float,
    targets: list[float],
    when: str,
    note: str,
    trend: str,
) -> dict[str, Any]:
    risk = abs(entry - stop)
    ahead = [price for price in targets if (price > entry if side == "BUY" else price < entry)]
    row = _wait(chart, note, trend)
    row["button"] = False
    if risk <= 0 or not ahead:
        row["note"] = note + " Nothing is ahead of the close. Not an order."
        return row
    first = ahead[0]
    multiple = abs(first - entry) / risk
    row.update({
        "side": side,
        "reason": reason,
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "risk_stop": round(stop, 5),
        "target": round(first, 5),
        "targets": [round(price, 5) for price in ahead],
        "r": round(multiple, 2),
        "time": when,
        "state": "READY" if multiple + 1e-9 >= BUTTON_R else "SHOWN",
        "tradeable": multiple + 1e-9 >= BUTTON_R,
        "button": multiple + 1e-9 >= BUTTON_R,
        "note": note,
    })
    if not row["tradeable"]:
        row["note"] = note + f" {row['r']}R. Under 1.5R. Not an order."
    return row


def _prior_row(symbol: str, bars: list[dict[str, Any]], spread: float, trend: str) -> dict[str, Any]:
    if symbol not in PROFILE_PAIRS:
        return _wait("PRIOR", "This market has no futures value in the file. Not a trade.", trend)
    session = _cash_start(_ny())
    area = _prior_area(symbol, session)
    if area is None:
        return _wait("PRIOR", "Yesterday's value is not saved yet. It is written at 16:00 New York.", trend)
    val, poc, vah = area
    start = session
    end = start + timedelta(hours=6, minutes=30)
    chosen = None
    outside = ""
    extreme = 0.0
    counted = 0
    for bar in _closed(bars):
        stamp = _bar_ny(bar)
        if stamp is None or stamp < start or stamp >= end:
            continue
        close = _num(bar, "close")
        high = _num(bar, "high")
        low = _num(bar, "low")
        if outside == "LOW":
            extreme = min(extreme, low)
            counted += 1
            if close > val:
                chosen = ("FAIL", "BUY", val, extreme, bar)
                outside = ""
                continue
            if counted >= 2 and close < val:
                chosen = ("ACCEPT", "SELL", val, extreme, bar)
                outside = ""
                continue
        elif outside == "HIGH":
            extreme = max(extreme, high)
            counted += 1
            if close < vah:
                chosen = ("FAIL", "SELL", vah, extreme, bar)
                outside = ""
                continue
            if counted >= 2 and close > vah:
                chosen = ("ACCEPT", "BUY", vah, extreme, bar)
                outside = ""
                continue
        if close < val:
            if outside != "LOW":
                outside, extreme, counted = "LOW", low, 1
        elif close > vah:
            if outside != "HIGH":
                outside, extreme, counted = "HIGH", high, 1
    if chosen is None:
        return _wait("PRIOR", f"Prior value {round(val, 5)} to {round(vah, 5)}. No close back in, and no two closes still outside.", trend)
    kind, side, level, extreme, bar = chosen
    pad = max(float(spread or 0.0), float(PIP.get(symbol, 0.0) or 0.0))
    entry = _num(bar, "close")
    width = vah - val
    if kind == "FAIL":
        stop = extreme - pad if side == "BUY" else extreme + pad
        targets = [poc, vah] if side == "BUY" else [poc, val]
        text = f"Prior {round(val, 5)} to {round(vah, 5)}. Close back inside. Failed auction."
    else:
        stop = level + pad if side == "SELL" else level - pad
        targets = [level + width] if side == "BUY" else [level - width]
        text = f"Prior {round(val, 5)} to {round(vah, 5)}. Two closes still outside. Accepted."
    frozen = _freeze(symbol, "PRIOR", side, level, start.date().isoformat(), {
        "entry": entry, "stop": stop, "targets": targets, "time": _time(bar), "note": text, "reason": kind,
    })
    return _auction_order("PRIOR", side, str(frozen.get("reason") or kind), float(frozen["entry"]), float(frozen["stop"]), list(frozen["targets"]), str(frozen.get("time") or ""), str(frozen.get("note") or text), trend)


def _balance_row(symbol: str, bars: list[dict[str, Any]], spread: float, trend: str) -> dict[str, Any]:
    if symbol != "NAS100":
        return _wait("BALANCE", "The initial balance is the first hour after 9:30 New York. That is Nasdaq, not this market.", trend)
    start = _cash_start(_ny())
    hour = start + timedelta(hours=1)
    now = _ny()
    if now < hour:
        return _wait("BALANCE", "The first hour after 9:30 New York is still forming. Not a trade.", trend)
    highs = []
    lows = []
    later = []
    for bar in _closed(bars):
        stamp = _bar_ny(bar)
        if stamp is None or stamp < start:
            continue
        if stamp < hour:
            highs.append(_num(bar, "high"))
            lows.append(_num(bar, "low"))
        else:
            later.append(bar)
    if not highs or not lows:
        return _wait("BALANCE", "The first hour has no candles yet. Not a trade.", trend)
    top, bottom = max(highs), min(lows)
    if top <= bottom:
        return _wait("BALANCE", "The first hour has no range. Not a trade.", trend)
    chosen = None
    outside = ""
    extreme = 0.0
    counted = 0
    for bar in later:
        close = _num(bar, "close")
        high = _num(bar, "high")
        low = _num(bar, "low")
        if outside == "HIGH":
            extreme = max(extreme, high)
            counted += 1
            if close < top:
                chosen = ("FAIL", "SELL", top, extreme, bar)
                outside = ""
                continue
            if counted >= 2 and close > top:
                chosen = ("DRIVE", "BUY", top, extreme, bar)
                outside = ""
                continue
        elif outside == "LOW":
            extreme = min(extreme, low)
            counted += 1
            if close > bottom:
                chosen = ("FAIL", "BUY", bottom, extreme, bar)
                outside = ""
                continue
            if counted >= 2 and close < bottom:
                chosen = ("DRIVE", "SELL", bottom, extreme, bar)
                outside = ""
                continue
        if close > top:
            if outside != "HIGH":
                outside, extreme, counted = "HIGH", high, 1
        elif close < bottom:
            if outside != "LOW":
                outside, extreme, counted = "LOW", low, 1
    if chosen is None:
        return _wait("BALANCE", f"Initial balance {round(bottom, 5)} to {round(top, 5)}. No two closes outside, and no close back in.", trend)
    kind, side, level, extreme, bar = chosen
    pad = max(float(spread or 0.0), 1.0)
    entry = _num(bar, "close")
    height = top - bottom
    if kind == "FAIL":
        stop = extreme + pad if side == "SELL" else extreme - pad
        targets = [bottom if side == "SELL" else top, bottom if side == "BUY" else top]
        text = f"Initial balance {round(bottom, 5)} to {round(top, 5)}. Close back inside. The break failed."
    else:
        stop = (top - pad) if side == "BUY" else (bottom + pad)
        targets = [top + height] if side == "BUY" else [bottom - height]
        text = f"Initial balance {round(bottom, 5)} to {round(top, 5)}. Two closes still outside. Initiative."
    frozen = _freeze(symbol, "BALANCE", side, level, start.date().isoformat(), {
        "entry": entry, "stop": stop, "targets": targets, "time": _time(bar), "note": text, "reason": kind,
    })
    return _auction_order("BALANCE", side, str(frozen.get("reason") or kind), float(frozen["entry"]), float(frozen["stop"]), list(frozen["targets"]), str(frozen.get("time") or ""), str(frozen.get("note") or text), trend)


def _floor_note(symbol: str) -> str:
    """The stop is the minimum because the wick was inside it. It is not a fixed wider number."""
    if symbol == "XAUUSD":
        return " The stop is the $2 minimum. The wick was inside that."
    return " The stop is the minimum. The wick was inside that."


def _blank_unfinished(book: dict[str, Any] | None) -> str:
    """Why the file has no unfinished price. The session high is not used as one."""
    book = book or {}
    if book.get("unfinished_basis"):
        return "The futures price is too far from this quote. Not a trade."
    lines: list[str] = []
    if book.get("unfinished_was_yesterday"):
        lines.append("That price is yesterday's high or low.")

    def one(which: str) -> str:
        bid = book.get("session_" + which + "_bid")
        ask = book.get("session_" + which + "_ask")
        if isinstance(bid, bool) or isinstance(ask, bool):
            return ""
        if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)):
            return ""
        name = "high" if which == "high" else "low"
        if float(bid) > 0 and float(ask) > 0:
            return "The " + name + " has both sides."
        if which == "high" and float(bid) > 0 and float(ask) == 0:
            return "The high was only sold."
        if which == "low" and float(ask) > 0 and float(bid) == 0:
            return "The low was only bought."
        if float(bid) == 0 and float(ask) == 0:
            return "The " + name + " has no closed volume."
        return ""

    for which in ("high", "low"):
        line = one(which)
        if line and line not in lines:
            lines.append(line)
    if not lines:
        return "No unfinished price in the file. Not a trade."
    return " ".join(lines) + " Not unfinished."


def _unfinished_row(symbol: str, bars: list[dict[str, Any]], book: dict[str, Any] | None, spread: float, area: tuple[float, float, float] | None, trend: str) -> dict[str, Any]:
    low = _price_field(book, "unfinished_low")
    high = _price_field(book, "unfinished_high")
    if low is None and high is None:
        return _wait("UNFINISHED", _blank_unfinished(book), trend)
    hits = []
    start = _cash_start(_ny())
    for level, side in ((low, "BUY"), (high, "SELL")):
        if level is None:
            continue
        seen = False
        extreme = float(level)
        for bar in _closed(bars):
            stamp = _bar_ny(bar)
            if stamp is None or stamp < start:
                continue
            price_low = _num(bar, "low")
            price_high = _num(bar, "high")
            close = _num(bar, "close")
            if side == "BUY" and price_low <= float(level):
                seen = True
                extreme = min(extreme, price_low)
            if side == "SELL" and price_high >= float(level):
                seen = True
                extreme = max(extreme, price_high)
            if not seen:
                continue
            back = close > float(level) if side == "BUY" else close < float(level)
            if back:
                hits.append((side, float(level), extreme, bar))
                break
    if not hits:
        return _early_unfinished(symbol, bars, book, spread, area, trend, low, high)
    side, level, extreme, bar = max(hits, key=lambda item: str(_time(item[3])))
    pad = max(float(spread or 0.0), float(PIP.get(symbol, 0.0) or 0.0))
    entry = float(level)
    neighbors = _beside(bars, side)
    extra = (book or {}).get("_beside_low" if side == "BUY" else "_beside_high") if isinstance(book, dict) else None
    if isinstance(extra, list):
        for raw in extra:
            try:
                price = float(raw)
            except (TypeError, ValueError):
                continue
            if price > 0:
                neighbors.append(price)
    stop, widened = structure_stop(symbol, side, float(entry), float(extreme), neighbors)
    if side == "BUY" and stop > float(extreme) - pad:
        stop = float(extreme) - pad
    if side == "SELL" and stop < float(extreme) + pad:
        stop = float(extreme) + pad
    raw = abs(float(entry) - float(extreme))
    wick_half = False
    wick_refuse = False
    if symbol == "XAUUSD" and raw + 1e-9 < GOLD_WICK_FLOOR:
        wick_refuse = True
    elif symbol == "XAUUSD" and not widened and raw + 1e-9 < GOLD_MIN_STOP:
        wick_half = True
    targets: list[float] = []
    risk = abs(float(entry) - float(stop))
    chosen, _nearest, _kind = _ahead_target(symbol, side, float(entry), risk, book)
    if chosen is not None:
        targets = [float(chosen)]
    text = f"Unfinished {'low' if side == 'BUY' else 'high'} {round(level, 5)}. Price traded it and closed back through. The limit is that price."
    if not targets:
        text += " No next unfinished price or swing is ahead."
    if wick_half:
        text += " The wick stop was at least $1.70 and inside $2. The stop is $2."
    elif wick_refuse:
        text += " The unfinished wick is under $1.70. Not a trade."
    elif widened:
        text += " The stop is beyond the candle next to the entry."
    elif symbol == "XAUUSD":
        text += _floor_note(symbol)
    day = _cash_start(_ny()).date().isoformat()
    frozen = _freeze(symbol, "UNFINISHED", side, level, day, {
        "entry": entry, "stop": stop, "targets": targets, "time": _time(bar), "note": text, "reason": "REVISIT",
        "wick_half": wick_half, "wick_refuse": wick_refuse,
    })
    row = _auction_order("UNFINISHED", side, "REVISIT", float(frozen["entry"]), float(frozen["stop"]), list(frozen.get("targets") or []), str(frozen.get("time") or ""), str(frozen.get("note") or text), trend)
    row["limit_entry"] = round(float(level), 5)
    if frozen.get("wick_half"):
        row["wick_half"] = True
    if frozen.get("wick_refuse"):
        row["tradeable"] = False
        row["button"] = False
        row["state"] = "SHOWN"
    return row


def _unfinished_wick(bars: list[dict[str, Any]], level: float, side: str) -> float:
    """The furthest traded price beyond the unfinished line today. The line itself if none."""
    extreme = float(level)
    start = _cash_start(_ny())
    for bar in _closed(bars):
        stamp = _bar_ny(bar)
        if stamp is None or stamp < start:
            continue
        if side == "BUY":
            price = _num(bar, "low")
            if price is not None and price <= float(level):
                extreme = min(extreme, price)
        else:
            price = _num(bar, "high")
            if price is not None and price >= float(level):
                extreme = max(extreme, price)
    return extreme


def _early_unfinished(
    symbol: str,
    bars: list[dict[str, Any]],
    book: dict[str, Any] | None,
    spread: float,
    area: tuple[float, float, float] | None,
    trend: str,
    low: float | None,
    high: float | None,
) -> dict[str, Any]:
    """The chase button as soon as the line exists. Nothing is an order until price trades back through it."""
    ref = None
    if isinstance(book, dict):
        for name in ("bid", "last"):
            price = _price_field(book, name)
            if price is not None:
                ref = price
                break
    if ref is None:
        closed = _closed(bars)
        if closed:
            ref = _num(closed[-1], "close")
    choices: list[tuple[str, float]] = []
    if high is not None:
        choices.append(("SELL", float(high)))
    if low is not None:
        choices.append(("BUY", float(low)))
    if ref is not None and len(choices) == 2:
        choices.sort(key=lambda item: abs(item[1] - float(ref)))
    why = ""
    shown = []
    if low is not None:
        shown.append(f"low {round(low, 5)}")
    if high is not None:
        shown.append(f"high {round(high, 5)}")
    for side, level in choices:
        extreme = _unfinished_wick(bars, level, side)
        pad = max(float(spread or 0.0), float(PIP.get(symbol, 0.0) or 0.0))
        neighbors = _beside(bars, side)
        extra = (book or {}).get("_beside_low" if side == "BUY" else "_beside_high") if isinstance(book, dict) else None
        if isinstance(extra, list):
            for raw in extra:
                try:
                    price = float(raw)
                except (TypeError, ValueError):
                    continue
                if price > 0:
                    neighbors.append(price)
        stop, widened = structure_stop(symbol, side, float(level), float(extreme), neighbors)
        stop = extreme - pad if side == "BUY" and stop > extreme - pad else stop
        stop = extreme + pad if side == "SELL" and stop < extreme + pad else stop
        wick = abs(float(level) - float(stop))
        placed_floor = False
        if symbol == "XAUUSD":
            raw = abs(float(extreme) - float(level))
            if raw > 1e-8 and raw + 1e-9 < GOLD_WICK_FLOOR:
                why = "The unfinished wick is under $1.70."
                continue
            placed_floor = not widened
        else:
            placed_floor = not widened
        targets: list[float] = []
        risk_now = abs(float(level) - float(stop))
        chosen, _nearest, _kind = _ahead_target(symbol, side, float(level), risk_now, book)
        if chosen is not None:
            targets = [float(chosen)]
        name = "low" if side == "BUY" else "high"
        text = (
            f"Unfinished {name} {round(level, 5)}. The limit is on it and it moves with it. "
            f"If that limit is missed and the stop has not printed, it chases once. The stop is {round(stop, 5)}."
        )
        if placed_floor:
            text += _floor_note(symbol)
        row = _auction_order("UNFINISHED", side, "EARLY", float(level), float(stop), targets, "", text, trend)
        if not row.get("side"):
            why = "No next unfinished price or swing is ahead."
            continue
        ahead: list[float] = []
        for raw in list(row.get("targets") or []):
            try:
                price = float(raw)
            except (TypeError, ValueError):
                continue
            if side == "BUY" and price > float(level):
                ahead.append(price)
            elif side == "SELL" and 0 < price < float(level):
                ahead.append(price)
        if side == "BUY":
            ahead.sort()
        else:
            ahead.sort(reverse=True)
        risk = abs(float(level) - float(stop))
        pays = risk > 0 and any(abs(price - float(level)) / risk + 1e-9 >= BUTTON_R for price in ahead[:2])
        if not pays:
            why = "Nothing ahead pays 1.5R." if ahead else "No next unfinished price or swing is ahead."
            continue
        if ahead and abs(ahead[0] - float(level)) / risk + 1e-9 < BUTTON_R:
            text += " The nearest level is under 1.5R. The next one keeps the row."
        row["chase_early"] = True
        row["limit_entry"] = round(float(level), 5)
        row["button"] = False
        row["tradeable"] = False
        row["auto_order"] = False
        row["state"] = "SHOWN"
        row["note"] = text
        return row
    note = "Unfinished " + " and ".join(shown) + ". No close back through it."
    if why:
        note += " " + why
    return _wait("UNFINISHED", note, trend)


def _px(value: float) -> str:
    return f"{value:.5f}".rstrip("0").rstrip(".")


def _bar_when(bar: dict[str, Any]) -> datetime | None:
    text = str(bar.get("time") or "")
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc)


def _clocks(book: dict[str, Any] | None) -> tuple[float | None, float | None]:
    def read(name: str) -> float | None:
        value = (book or {}).get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    return read("delta_5s"), read("delta_60s")


def speed_read(
    symbol: str,
    row: dict[str, Any],
    bars: list[dict[str, Any]] | None,
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
    spike: bool,
) -> tuple[str, bool]:
    """One sentence on an open trade. It does not open one, and it does not move the stop."""
    chart = str(row.get("chart") or "")
    side = str(row.get("side") or "")
    if chart not in {"INTRADAY", "RESPONSIVE", "SWING"} or side not in {"BUY", "SELL"}:
        return "", False
    if spike:
        return "", False
    floor = float(BE_MOVE.get(symbol) or 0.0)
    if floor <= 0 or row.get("entry") is None:
        return "", False
    fast = floor * 4.0
    try:
        entry = float(row["entry"])
        mark = float(bid) if side == "BUY" else float(ask)
    except (TypeError, ValueError):
        return "", False
    if mark <= 0:
        return "", False
    targets = [float(price) for price in (row.get("targets") or []) if price is not None]
    if not targets and row.get("target") is not None:
        try:
            targets = [float(row["target"])]
        except (TypeError, ValueError):
            targets = []
    if side == "BUY":
        ahead = [price for price in targets if price > mark]
        target = min(ahead) if ahead else None
    else:
        ahead = [price for price in targets if price < mark]
        target = max(ahead) if ahead else None
    gap = abs(target - mark) if target is not None else None
    way = 1.0 if side == "BUY" else -1.0
    closed = _closed(bars or [])
    forming = None
    if bars:
        last = bars[-1]
        if not closed or last is not closed[-1]:
            forming = last

    def net(bar: dict[str, Any] | None) -> float | None:
        if not isinstance(bar, dict):
            return None
        try:
            return (float(bar["close"]) - float(bar["open"])) * way
        except (TypeError, ValueError, KeyError):
            return None

    closed_net = net(closed[-1] if closed else None)
    forming_net = net(forming)
    if closed_net is None:
        return "", False
    favor = closed_net if closed_net > 0 else 0.0
    against = -closed_net if closed_net < 0 else 0.0
    moved = against if against >= favor else favor
    if spread > floor and moved <= float(spread) + 1e-9:
        return "The spread is wider than the move. It is not a move.", False
    short, longer = _clocks(book)
    untrusted = (short is None or short == 0.0) and (longer is None or longer == 0.0)
    traveled = (mark - entry) * way
    try:
        risk = abs(entry - float(row.get("stop")))
    except (TypeError, ValueError):
        risk = 0.0
    at_least_1r = risk > 0 and traveled + 1e-9 >= risk
    book_against = isinstance(longer, float) and abs(longer) >= 10 and ((side == "BUY" and longer < 0) or (side == "SELL" and longer > 0))
    five_against = isinstance(short, float) and abs(short) >= 10 and ((side == "BUY" and short < 0) or (side == "SELL" and short > 0))
    leaving = five_against and forming_net is not None and forming_net < 0 and against + 1e-9 < fast
    gap_text = f" The target is {_px(gap)} away." if gap is not None else ""
    stop_words = " The stop is still the exit." if risk > 0 else ""
    if untrusted:
        return f"The last minute moved {_px(moved)}.{gap_text} The book is not trusted.", False
    if chart != "SWING" and at_least_1r and book_against and against + 1e-9 >= fast:
        return f"The last minute moved {_px(against)} against it. Bank.", True
    if against + 1e-9 >= fast:
        return f"The last minute moved {_px(against)} against it.{stop_words}", False
    if forming_net is not None and abs(forming_net) + 1e-9 < floor and book_against:
        return "The book is hitting and the price has not left.", False
    if leaving:
        return "It is leaving.", False
    if favor + 1e-9 >= fast and gap is not None and favor > gap:
        return "It is pushing into the target. Hold.", False
    if favor + 1e-9 < floor and against + 1e-9 < floor:
        return ("This minute is a grind. Hold." + stop_words, False)
    return f"The last minute moved {_px(moved)}.{gap_text}", False


def attach_speed(
    symbol: str,
    rows: list[dict[str, Any]],
    bars: list[dict[str, Any]] | None,
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
    spike: bool,
) -> None:
    for row in rows:
        if str(row.get("state") or "") != "OPEN":
            continue
        sentence, bank = speed_read(symbol, row, bars, book, bid, ask, spread, spike)
        row["speed_bank"] = bank
        row["speed_line"] = sentence
        if not sentence:
            continue
        old = str(row.get("guide") or "").strip()
        note = str(row.get("note") or "").strip()
        if bank:
            row["guide"] = sentence
            if old and note.endswith(old):
                note = note[: -len(old)].rstrip()
        if sentence not in note:
            note = (note + " " + sentence).strip()
        row["note"] = note
        if not bank:
            guide = str(row.get("guide") or "").strip()
            if sentence not in guide:
                row["guide"] = (guide + " " + sentence).strip()


def news_row(
    symbol: str,
    bars: list[dict[str, Any]] | None,
    book: dict[str, Any] | None,
    spread: float,
    bid: float | None,
    ask: float | None,
    upcoming: list[dict[str, Any]] | None,
    bands: list[float] | None,
) -> dict[str, Any] | None:
    """The half hour before a high-impact release. No button. The spike is not a trade."""
    chosen = None
    for item in upcoming or []:
        impact = str(item.get("impact") or "").upper()
        if impact != "HIGH":
            continue
        try:
            seconds = float(item.get("seconds"))
        except (TypeError, ValueError):
            continue
        if seconds > 1800 or seconds < -7200:
            continue
        if chosen is None or abs(seconds) < abs(float(chosen["seconds"])):
            chosen = {"name": str(item.get("name") or "News"), "seconds": seconds}
    if chosen is None:
        return None
    now = datetime.now(timezone.utc)
    event = now + timedelta(seconds=float(chosen["seconds"]))
    window = [
        bar for bar in (bars or [])
        if (when := _bar_when(bar)) is not None and event - timedelta(minutes=30) <= when < event
    ]
    base = {
        "chart": "NEWS",
        "market": "",
        "side": "",
        "entry": None,
        "stop": None,
        "target": None,
        "targets": [],
        "tradeable": False,
        "button": False,
        "state": "SHOWN",
        "decision": "—",
        "higher": "—",
        "next_vote": "NONE",
        "score_on": "M1",
        "harvest": "—",
    }
    if len(window) < 2:
        base["note"] = f"{chosen['name']}. The half hour before it is not on the chart yet. Not an order."
        return base
    box_high = max(_num(bar, "high") for bar in window)
    box_low = min(_num(bar, "low") for bar in window)
    seconds = float(chosen["seconds"])
    if seconds > 0:
        base["note"] = (
            f"{chosen['name']}. The box is {_px(box_low)} to {_px(box_high)}. "
            "Nothing is an order before the number."
        )
        return base
    if seconds >= -60:
        base["note"] = f"{chosen['name']}. The spike is not a trade."
        return base
    after = []
    for bar in _closed(bars or []):
        when = _bar_when(bar)
        if when is not None and when >= event + timedelta(seconds=60):
            after.append(bar)
    if not after:
        base["note"] = f"{chosen['name']}. The box is {_px(box_low)} to {_px(box_high)}. Waiting for the close after the spike. Not an order."
        return base
    spike_bars = [
        bar for bar in (bars or [])
        if (when := _bar_when(bar)) is not None and event <= when < event + timedelta(seconds=60)
    ]
    spike_high = max((_num(bar, "high") for bar in spike_bars), default=box_high)
    spike_low = min((_num(bar, "low") for bar in spike_bars), default=box_low)
    broke_high = spike_high > box_high + 1e-9
    broke_low = spike_low < box_low - 1e-9
    floor = float(BE_MOVE.get(symbol) or 0.0)
    short, longer = _clocks(book)
    untrusted = (short is None or short == 0.0) and (longer is None or longer == 0.0)

    def finish(side: str, entry: float, stop: float, target: float | None, kind: str) -> dict[str, Any]:
        base["side"] = side
        base["entry"] = round(entry, 5)
        base["stop"] = round(stop, 5)
        base["risk_stop"] = round(stop, 5)
        if target is None:
            base["note"] = f"{chosen['name']}. {kind}. No band is beyond it. Not a trade."
            return base
        risk = abs(entry - stop)
        reward = abs(target - entry)
        base["target"] = round(target, 5)
        base["targets"] = [round(target, 5)]
        multiple = reward / risk if risk > 0 else 0.0
        base["r"] = round(multiple, 2)
        base["harvest"] = f"T1 {multiple:.2f}R"
        agrees = isinstance(longer, float) and abs(longer) >= 10 and ((side == "BUY" and longer > 0) or (side == "SELL" and longer < 0))
        reason = ""
        if risk + 1e-9 < floor or reward + 1e-9 < floor:
            reason = "It is inside the floor."
        elif spread and (reward <= float(spread) + 1e-9 or risk <= float(spread) + 1e-9):
            reason = "It is inside the spread."
        elif multiple + 1e-9 < 1:
            reason = "It is under 1R."
        elif untrusted:
            reason = "The book is not trusted."
        elif not agrees:
            reason = "The book does not agree."
        if reason:
            extra = " The book is not trusted." if untrusted and reason != "The book is not trusted." else ""
            base["note"] = f"{chosen['name']}. {kind}. Entry {_px(entry)}. Stop {_px(stop)}. Target {_px(target)}. {reason}{extra} Not a trade."
            return base
        base["note"] = f"{chosen['name']}. {kind}. Entry {_px(entry)}. Stop {_px(stop)}. Target {_px(target)}. The book agrees. Not a button."
        return base

    def placed(price: float) -> str:
        if price > box_high + 1e-9:
            return "BUY"
        if price < box_low - 1e-9:
            return "SELL"
        return ""

    tagged = [(placed(_num(bar, "close")), _num(bar, "close")) for bar in after]
    latest_side = tagged[-1][0]
    if latest_side:
        start = len(tagged) - 1
        while start > 0 and tagged[start - 1][0] == latest_side:
            start -= 1
        if len(tagged) - start >= 2:
            entry = tagged[start + 1][1]
            if latest_side == "BUY":
                target = min((price for price in (bands or []) if price > entry), default=None)
                stop = box_low
            else:
                target = max((price for price in (bands or []) if price < entry), default=None)
                stop = box_high
            return finish(latest_side, entry, stop, target, "Two closes are still outside")
        base["note"] = (
            f"{chosen['name']}. The box is {_px(box_low)} to {_px(box_high)}. "
            "The second close is not there yet. Not an order."
        )
        return base
    if broke_high != broke_low:
        start = len(tagged) - 1
        while start > 0 and tagged[start - 1][0] == "":
            start -= 1
        entry = tagged[start][1]
        if broke_high:
            return finish("SELL", entry, spike_high, box_low, "The close is back inside")
        return finish("BUY", entry, spike_low, box_high, "The close is back inside")
    if broke_high and broke_low:
        base["note"] = (
            f"{chosen['name']}. The box is {_px(box_low)} to {_px(box_high)}. "
            "Both sides of the box broke. Not a trade."
        )
        return base
    base["note"] = (
        f"{chosen['name']}. The box is {_px(box_low)} to {_px(box_high)}. "
        "No side of the box broke. Not an order."
    )
    return base


def _pullback_distances(symbol: str, spread: float) -> tuple[float, float]:
    """The window, then the stop. Bitcoin is 20 and 50. A spread that eats the minimum widens the stop, and it does not pass the maximum."""
    band = AUTO_STOP.get(symbol) or (0.0, 0.0)
    window = float(band[0] or 0.0)
    cap = float(band[1] or 0.0)
    if window <= 0:
        window = max(abs(float(spread or 0.0)), _band(symbol))
    if symbol == "BTCUSD":
        return 20.0, 50.0
    stop = window
    width = abs(float(spread or 0.0))
    if width > 0 and stop + 1e-9 < width * 3.0:
        stop = width * 3.0
    if cap > 0 and stop > cap:
        stop = cap
    if stop < window:
        stop = window
    return window, stop


def _sweep_extreme(
    m15: list[dict[str, Any]],
    side: str,
    bid: float | None,
    ask: float | None,
) -> float | None:
    """The low or high of the bar still forming. An older bar is not reused."""
    if not m15 or side not in {"BUY", "SELL"}:
        return None
    field = "low" if side == "BUY" else "high"
    prices: list[float] = []
    try:
        prices.append(float(_num(m15[-1], field)))
    except (KeyError, TypeError, ValueError):
        pass
    live = bid if side == "BUY" else ask
    if isinstance(live, (int, float)) and not isinstance(live, bool) and float(live) > 0:
        prices.append(float(live))
    prices = [price for price in prices if price > 0]
    if not prices:
        return None
    return min(prices) if side == "BUY" else max(prices)


def _forming_extreme(
    m15: list[dict[str, Any]],
    points: list[dict[str, Any]],
    side: str,
    bid: float | None,
    ask: float | None,
) -> float | None:
    """The low since the last 15-minute high, or the high since the last 15-minute low. The current bar counts."""
    kind = "HIGH" if side == "BUY" else "LOW"
    marks = [point for point in points if point.get("kind") == kind]
    if not marks:
        return None
    start = int(marks[-1]["index"])
    field = "low" if side == "BUY" else "high"
    prices: list[float] = []
    for bar in m15[start:]:
        try:
            prices.append(float(_num(bar, field)))
        except (TypeError, ValueError, KeyError):
            continue
    live = bid if side == "BUY" else ask
    if isinstance(live, (int, float)) and not isinstance(live, bool) and float(live) > 0:
        prices.append(float(live))
    if not prices:
        return None
    return min(prices) if side == "BUY" else max(prices)


def _pullback_held(
    symbol: str,
    side: str,
    level: float,
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
) -> tuple[bool, str]:
    """True only while the resting size is still at the extreme and both clocks are hitting that way."""
    which = "low" if side == "BUY" else "high"
    resting = "bid" if side == "BUY" else "offer"
    prev = dict(_DEPTH_PREV.get(symbol) or {})
    view = depth_state(symbol, book, bid, ask)
    rows = view.get("rows") or []
    if not view.get("have") or not rows:
        return False, f"No {resting} at that {which}. Not a trade."
    band = max(abs(float(spread or 0.0)), float(PIP.get(symbol, 0.0) or 0.0), 1e-9)
    slot = 0 if side == "BUY" else 1
    size = 0.0
    old = 0.0
    for row in rows:
        try:
            price, bid_size, ask_size = float(row[0]), float(row[1]), float(row[2])
        except (TypeError, ValueError, IndexError):
            continue
        if abs(price - float(level)) > band + 1e-9:
            continue
        size += bid_size if side == "BUY" else ask_size
        remembered = prev.get(round(price, 5))
        if remembered:
            old += float(remembered[slot])
    if size <= 0:
        return False, f"The {resting} at that {which} is not there. Not a trade."
    if old > 0 and size + 1e-9 < old * 0.7:
        return False, f"The {resting} at that {which} has pulled. Not a trade."
    return True, ""


def _trend_day(symbol: str, book: dict[str, Any] | None, bid: float | None) -> str:
    """The value map. Balance is not a pullback day."""
    area = _value_area(book, bid, symbol)
    if area is not None:
        return day_read(symbol, area[2], area[1], area[0])
    found = str((book or {}).get("day") or "")
    if found in {"TREND UP", "TREND DOWN", "BALANCE"}:
        return found
    return ""


def _return_swing(
    symbol: str,
    m15: list[dict[str, Any]],
    book: dict[str, Any] | None,
    spread: float,
    bid: float | None,
    ask: float | None,
    market: str,
) -> dict[str, Any]:
    """One limit with the swings. A rising pair buys the low and does not sell it. A falling pair sells the high. No market."""
    points = swings(m15)
    highs = [point for point in points if point.get("kind") == "HIGH"][-2:]
    lows = [point for point in points if point.get("kind") == "LOW"][-2:]
    if len(highs) < 2 or len(lows) < 2:
        return _wait("PULLBACK", "The 15-minute swings are not both there. Not a trade.", market)
    older_high, last_high = float(highs[0]["price"]), float(highs[1]["price"])
    older_low, last_low = float(lows[0]["price"]), float(lows[1]["price"])
    falling = last_high < older_high and last_low < older_low
    rising = last_high > older_high and last_low > older_low
    if rising:
        side = "BUY"
    elif falling:
        side = "SELL"
    else:
        return _wait("PULLBACK", "The 15-minute highs and lows are not both rising or both falling. Not a trade.", market)
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return _wait("PULLBACK", "No live price. Not a trade.", market)
    entry = _sweep_extreme(m15, side, float(bid), float(ask))
    if entry is None or entry <= 0:
        return _wait("PULLBACK", "The pullback low is not there yet. Not a trade." if side == "BUY" else "The pullback high is not there yet. Not a trade.", market)
    window, legacy = _pullback_distances(symbol, spread)
    which = "low" if side == "BUY" else "high"
    way = "rising" if side == "BUY" else "falling"
    old = last_low if side == "BUY" else last_high
    dead = entry < old - 1e-9 if side == "BUY" else entry > old + 1e-9
    field = "low" if side == "BUY" else "high"
    neighbors: list[float] = []
    if len(m15) >= 1:
        for bar in m15[-2:]:
            try:
                neighbors.append(float(_num(bar, field)))
            except (TypeError, ValueError):
                pass
    stop, _widened = structure_stop(symbol, side, entry, entry, neighbors, legacy if symbol == "BTCUSD" else None)
    stop_dist = abs(float(entry) - float(stop))
    live = float(bid) if side == "BUY" else float(ask)
    away = live - entry if side == "BUY" else entry - live
    fill = entry + window if side == "BUY" else entry - window
    risk = abs(fill - stop)
    text = "Rising swings. " if side == "BUY" else "Falling swings. "
    text += "Both 15-minute highs and both 15-minute lows are " + way + ". "
    text += "The pullback " + ("buys the low " if side == "BUY" else "sells the high ") + format(round(entry, 5), ".5f") + ". "
    text += "It does not " + ("sell that low. " if side == "BUY" else "buy that high. ")
    if dead:
        text += (
            "The old 15-minute "
            + which
            + " "
            + format(round(old, 5), ".5f")
            + " has been traded through. The sweep has it. Not a pullback."
        )
    else:
        text += (
            "The limit sits on that "
            + which
            + ". The stop is "
            + format(round(stop_dist, 5), ".5f")
            + " beyond the further of the minimum and the candle next to it. No market and no chase."
        )

    def _shown(note: str, live_state: str, button: bool = False, target: float | None = None, multiple: float | None = None) -> dict[str, Any]:
        return {
            "chart": "PULLBACK",
            "side": side,
            "reason": "PULLBACK",
            "r": None if multiple is None else round(multiple, 2),
            "decision": "—",
            "note": note,
            "state": "READY" if button else "SHOWN",
            "tradeable": button,
            "button": button,
            "auto_order": False,
            "pull_limit": True,
            "pull_live": live_state,
            "pull_window": round(window, 5),
            "pull_stop": round(stop_dist, 5),
            "entry": round(entry, 5),
            "limit_entry": round(entry, 5),
            "stop": round(stop, 5),
            "risk_stop": round(stop, 5),
            "target": None if target is None else round(float(target), 5),
            "targets": [] if target is None or not button else [round(float(target), 5)],
            "market": market,
            "score_on": "M15",
            "zone": round(entry, 5),
        }

    if dead:
        return _shown(text, "off")
    if abs(float(spread or 0.0)) + 1e-9 >= stop_dist:
        return _shown(text + " The spread is wider than the stop. Not a button.", "off")
    if away > window + 1e-9:
        return _wait("PULLBACK", "Price has left that " + which + ". Not a pullback.", market)
    if away < -1e-9:
        return _shown(text + " Price has traded through that " + which + ". Not a trade.", "off")
    held, held_note = _pullback_held(symbol, side, entry, book, float(bid), float(ask), spread)
    if not held:
        return _shown(text + " " + held_note, "fake")
    chosen, nearest, kind = _ahead_target(symbol, side, fill, risk, book)
    shown = chosen if chosen is not None else nearest
    if shown is None:
        return _shown(text + " No next level is on this chart. Not a trade.", "off")
    multiple = abs(float(shown) - fill) / risk if risk > 0 else 0.0
    if chosen is None:
        return _shown(
            text
            + " From the fill "
            + format(round(fill, 5), ".5f")
            + " the nearest level is "
            + format(round(float(shown), 5), ".5f")
            + " "
            + format(round(multiple, 2), ".2f")
            + "R. Under 1.5R. Not an order.",
            "off",
            target=float(shown),
            multiple=multiple,
        )
    named = "unfinished " if kind == "unfinished" else "next "
    named += "high." if side == "BUY" else "low."
    made = _shown(
        text + " The target is the " + named + " Press limit once.",
        "ready",
        button=True,
        target=float(chosen),
        multiple=abs(float(chosen) - fill) / risk if risk > 0 else None,
    )
    try:
        from zeus3.v19.desk_rules import hold_switches

        hold_switches(symbol, [made])
    except Exception:
        pass
    return made


def _candle_loc(side: str, bar: dict[str, Any] | None) -> float | None:
    """How far the close finished through its own candle. 1 is a close at the far side."""
    if not isinstance(bar, dict):
        return None
    try:
        high = _num(bar, "high")
        low = _num(bar, "low")
        close = _num(bar, "close")
    except (KeyError, TypeError, ValueError):
        return None
    span = high - low
    if span <= 0:
        return None
    if side == "SELL":
        return (high - close) / span
    if side == "BUY":
        return (close - low) / span
    return None


def _entry_bar(closed: list[dict[str, Any]], entry: float) -> dict[str, Any] | None:
    if not closed:
        return None
    for bar in reversed(closed):
        try:
            if abs(_num(bar, "close") - entry) <= max(abs(entry) * 1e-8, 1e-4):
                return bar
        except (KeyError, TypeError, ValueError):
            continue
    return closed[-1]


def _still_open(row: dict[str, Any], bars: list[dict[str, Any]]) -> bool:
    """The signal bar does not count. A later bar that hits the stop or the target ends it."""
    started = str(row.get("time") or "")
    side = str(row.get("side") or "")
    if side not in {"BUY", "SELL"} or not started:
        return False
    try:
        stop = float(row["stop"])
        target = float(row["target"])
    except (KeyError, TypeError, ValueError):
        return False
    for bar in bars:
        if _time(bar) <= started:
            continue
        try:
            if side == "BUY":
                hit = _num(bar, "low") <= stop or _num(bar, "high") >= target
            else:
                hit = _num(bar, "high") >= stop or _num(bar, "low") <= target
        except (KeyError, TypeError, ValueError):
            continue
        if hit:
            return False
    return True


def _keep_first(symbol: str, row: dict[str, Any], bars: list[dict[str, Any]]) -> None:
    """The first close that qualified stays. A later close does not move the entry, the stop, or the side."""
    state = _load_state()
    held_all = state.setdefault("first_close", {})
    key = symbol + "|INTERDAY"
    held = held_all.get(key)
    fields = ("side", "entry", "stop", "risk_stop", "target", "targets", "r", "time", "reason", "harvest", "candle_loc", "note", "guide")
    if isinstance(held, dict) and held.get("side") in {"BUY", "SELL"} and held.get("entry") is not None:
        if _still_open(held, bars):
            for field in fields:
                if held.get(field) is not None:
                    row[field] = held[field]
            row["chart"] = "INTERDAY"
            row["tradeable"] = True
            row["button"] = True
            row["state"] = "READY"
            text = "The first close is still the order."
            note = str(row.get("note") or "")
            if text not in note:
                row["note"] = (note + " " + text).strip()
            return
        held_all.pop(key, None)
        _save_state(state)
    try:
        loc = float(row.get("candle_loc"))
    except (TypeError, ValueError):
        loc = None
    if row.get("button") and row.get("tradeable") and row.get("entry") is not None and loc is not None and loc + 1e-9 >= 0.5:
        held_all[key] = {field: row.get(field) for field in fields}
        _save_state(state)


def build_rows(
    symbol: str,
    bars_by_chart: dict[str, list[dict[str, Any]]],
    book: dict[str, Any] | None,
    spread: float,
    levels: dict[str, Any],
    bid: float | None = None,
    ask: float | None = None,
) -> list[dict[str, Any]]:
    """Five rows. A touch is not a signal. The middle of value is not a fast trade."""
    m1 = bars_by_chart.get("M1") or []
    m15 = bars_by_chart.get("M15") or []
    h4 = bars_by_chart.get("H4") or []
    d1 = bars_by_chart.get("D1") or []
    closed = _closed(m1)
    points15, highs15, lows15 = _ends(m15)
    points4, highs4, lows4 = _ends(h4)
    _points_d, highs_d, lows_d = _ends(d1)
    state = _headline(points15)
    day_levels = levels or {"levels": []}
    _h1_points, highs_h1, lows_h1 = _ends(bars_by_chart.get("H1") or [])
    intraday_zones = _collect_zones(
        day_levels,
        _prices(highs15, "HIGH") + _prices(highs_h1, "HIGH", 4),
        _prices(lows15, "LOW") + _prices(lows_h1, "LOW", 4),
        spread,
        high_name="SWING HIGH",
        low_name="SWING LOW",
    )
    four_highs = _prices(highs4, "HIGH")
    four_lows = _prices(lows4, "LOW")
    swing_zones = (
        _collect_zones(
            {"levels": []},
            four_highs,
            four_lows,
            spread,
            high_name="SWING HIGH",
            low_name="SWING LOW",
        )
        if four_highs or four_lows
        else []
    )
    wider = four_lows + four_highs
    beyond = _prices(lows15, "LOW") + _prices(highs15, "HIGH")
    mid = None
    if isinstance(bid, (int, float)) and isinstance(ask, (int, float)):
        mid = (float(bid) + float(ask)) / 2.0
    area = _value_area(book, mid if mid is not None else bid, symbol)
    if isinstance(book, dict):
        y_high = y_low = None
        for level in day_levels.get("levels") or []:
            if str(level.get("name") or "") != "YESTERDAY":
                continue
            try:
                y_high = float(level.get("high"))
            except (TypeError, ValueError):
                y_high = None
            try:
                y_low = float(level.get("low"))
            except (TypeError, ValueError):
                y_low = None
        book["yesterday_high"] = y_high if y_high and y_high > 0 else None
        book["yesterday_low"] = y_low if y_low and y_low > 0 else None
        anchor = mid if isinstance(mid, (int, float)) and mid > 0 else (_num(closed[-1], "close") if closed else None)
        swing_highs = _prices(highs15, "HIGH") + _prices(highs_h1, "HIGH", 4)
        swing_lows = _prices(lows15, "LOW") + _prices(lows_h1, "LOW", 4)

        def _blocked(price: float, banned: float | None) -> bool:
            return banned is not None and abs(price - banned) <= max(abs(price) * 1e-4, 1e-8)

        if isinstance(anchor, (int, float)) and float(anchor) > 0:
            def _unique(prices: list[float], banned: float | None) -> list[float]:
                out: list[float] = []
                for price in sorted(price for price in prices if price > 0 and not _blocked(price, banned)):
                    if out and abs(price - out[-1]) <= max(abs(price) * 1e-6, 1e-8):
                        continue
                    out.append(round(price, 5))
                return out

            book["swing_highs"] = _unique(swing_highs, book["yesterday_high"])
            book["swing_lows"] = _unique(swing_lows, book["yesterday_low"])
            above = [price for price in book["swing_highs"] if price > float(anchor)]
            below = [price for price in book["swing_lows"] if price < float(anchor)]
            book["chart_high"] = above[0] if above else None
            book["chart_low"] = below[-1] if below else None
        else:
            book["swing_highs"] = []
            book["swing_lows"] = []
            book["chart_high"] = None
            book["chart_low"] = None
        _fill_chart_extreme(book, m15, symbol)
    _remember_prior(symbol, area)
    intraday = _choose(symbol, "INTRADAY", state, closed, intraday_zones, spread, beyond)
    intraday_note = "No close back from the value low or the value high."
    if area is None:
        intraday = None
        intraday_note = "Value area is not on this chart yet."
    elif intraday is not None and not _at_edge(intraday, area, symbol):
        intraday = None
        val, _poc, vah = area
        outside = mid is not None and (float(mid) < val or float(mid) > vah)
        intraday_note = (
            "Price is outside the value area. No close back from the value low or the value high."
            if outside
            else "Price is in the middle of the value area. Not a trade."
        )
    if symbol == "XAUUSD":
        from zeus3.v19.book_amend import wall_scalp

        made = wall_scalp(symbol, book, bid, ask, spread)
        notes_scalp = str(made.get("note") or "No ladder on this price. Not a trade.")
        scalp = made if made.get("side") else None
    else:
        from zeus3.v19.book_amend import wall_scalp

        made = wall_scalp(symbol, book, bid, ask, spread)
        notes_scalp = str(made.get("note") or "No thick price on this book. Not a trade.")
        scalp = made if made.get("side") else None
    swing = _swing(symbol, bars_by_chart, spread)
    swing_miss = "No 4-hour break of the last swing."
    iceberg = _iceberg(symbol, bars_by_chart, book, spread, bid, ask)
    if symbol not in ICE_ONLY and symbol not in ICE_AUTO:
        iceberg_note = "Iceberg auto is Nasdaq, oil, silver, and bitcoin. Gold and natural gas stay on the old row."
    else:
        iceberg_note = "No iceberg price in the file."
    notes = {
        "ICEBERG": iceberg_note,
        "INTRADAY": intraday_note,
        "INTERDAY": "Nothing. No intraday signal is open.",
        "SCALP": notes_scalp,
        "SWING": swing_miss,
    }
    chosen = {"ICEBERG": iceberg, "INTRADAY": intraday, "SCALP": scalp, "SWING": swing}
    rows: list[dict[str, Any]] = []
    for chart in ROWS:
        row = dict(chosen[chart]) if chosen.get(chart) else _wait(chart, notes[chart], state)
        row["chart"] = chart
        row["market"] = state
        row["score_on"] = "M1"
        row.setdefault("harvest", "—")
        if row.get("side"):
            delta = (book or {}).get("delta_60s")
            if isinstance(delta, (int, float)) and not isinstance(delta, bool) and delta > 0:
                row["decision"] = "60s BUYERS"
            elif isinstance(delta, (int, float)) and not isinstance(delta, bool) and delta < 0:
                row["decision"] = "60s SELLERS"
            else:
                row["decision"] = "—"
            if chart == "ICEBERG":
                row["decision"] = "ICEBERG"
        else:
            row["decision"] = "—"
            row["higher"] = "—"
            row["next_vote"] = "NONE"
        rows.append(row)
    _retain(symbol, rows, bars_by_chart)
    _held_scalp(rows, bid, ask)
    by_name = {row["chart"]: row for row in rows}
    intra = by_name.get("INTRADAY") or {}
    if intra.get("side") and str(intra.get("reason") or "") != "PUSH":
        _use_value_target(intra, area)
        _guide(intra, book, closed, symbol, bid, ask)
    elif intra.get("side"):
        _guide(intra, book, closed, symbol, bid, ask)
    swing_row = by_name.get("SWING") or {}
    if swing_row.get("side"):
        _use_value_target(swing_row, area)
        _guide(swing_row, book, closed, symbol, bid, ask)
    scalp_row = by_name.get("SCALP") or {}
    if scalp_row.get("side"):
        _use_value_target(scalp_row, area)
        _guide(scalp_row, book, closed, symbol, bid, ask)
    inter = by_name["INTERDAY"]
    targets = [float(price) for price in (intra.get("targets") or [])]
    guide = str(intra.get("guide") or "")
    carrier = intra
    opposite = intra.get("opposite") if isinstance(intra.get("opposite"), dict) else None
    if not (opposite and opposite.get("side") and opposite.get("side") != intra.get("side")):
        swing_opp = swing_row.get("opposite") if isinstance(swing_row.get("opposite"), dict) else None
        if swing_opp and swing_opp.get("side") and swing_opp.get("side") != swing_row.get("side"):
            carrier = swing_row
            opposite = swing_opp
            guide = str(swing_row.get("guide") or "")
    if opposite and opposite.get("side") and opposite.get("side") != carrier.get("side"):
        protected = "stop is at the entry" in guide
        held_side = str(carrier.get("side"))
        close = (
            f"Get ready to close the open {held_side}. The stop is at the entry, so closing it is not a loss."
            if protected
            else f"Get ready to close the open {held_side}. The stop is not at the entry, so closing it can still lose."
        )
        inter.update(opposite)
        inter["chart"] = "INTERDAY"
        inter["market"] = state
        inter["score_on"] = "M1"
        inter["tradeable"] = False
        inter["state"] = "SHOWN"
        inter["decision"] = "—"
        inter["higher"] = "—"
        inter["next_vote"] = "NONE"
        inter["note"] = close
        inter["signal_note"] = str(opposite.get("note") or "")
        inter["closes"] = held_side
    elif not intra.get("side"):
        inter.update(_wait("INTERDAY", "Nothing. No intraday signal is open.", state))
        inter["tradeable"] = False
    elif "Do not aim further" in guide or "against the trade" in guide:
        inter.update(_wait("INTERDAY", "Not a new order. " + guide, state))
        inter["side"] = intra.get("side")
        inter["state"] = "SHOWN"
        inter["tradeable"] = False
    elif not targets:
        inter.update(_wait("INTERDAY", "Not a new order. No level ahead of this close.", state))
        inter["tradeable"] = False
    else:
        entry = float(intra["entry"])
        raw_stop = intra.get("stop") if symbol == "BTCUSD" else intra.get("natural_stop")
        original = float(raw_stop) if raw_stop not in (None, "") else float(intra["stop"])
        risk = abs(entry - original)
        side = str(intra.get("side") or "")
        paying = [price for price in targets if risk > 0 and abs(price - entry) / risk + 1e-9 >= BUTTON_R]
        bar = _entry_bar(closed, entry)
        loc = _candle_loc(side, bar)
        through = loc is not None and loc + 1e-9 >= 0.5
        if symbol == "XAUUSD" and risk + 1e-9 < GOLD_MIN_STOP:
            trade = False
            why = "The stop is under $2. Not a trade."
        elif not paying:
            trade = False
            why = "The nearest level is under 1.5R. Not a trade."
        elif not through:
            trade = False
            why = (
                "The close is still on the high. Not a trade."
                if side == "SELL"
                else "The close is still on the low. Not a trade."
            )
        else:
            trade = True
            why = ""
        chosen = paying[0] if paying else targets[0]
        listed = " · ".join(
            f"T{index + 1} {round(price, 5)} {abs(price - entry) / risk:.2f}R"
            if risk > 0 else f"T{index + 1} {round(price, 5)}"
            for index, price in enumerate(targets)
        )
        inter.update({
            "chart": "INTERDAY",
            "side": side,
            "reason": "RUNNER",
            "entry": entry,
            "stop": round(original, 5),
            "risk_stop": round(original, 5),
            "target": round(float(chosen), 5),
            "targets": [round(float(price), 5) for price in targets],
            "r": round(abs(float(chosen) - entry) / risk, 2) if risk > 0 else None,
            "harvest": listed,
            "tradeable": trade,
            "button": trade,
            "state": "READY" if trade else "SHOWN",
            "market": state,
            "score_on": "M1",
            "time": intra.get("time") or (_time(bar) if bar is not None else ""),
            "candle_loc": None if loc is None else round(loc, 2),
            "decision": "—",
            "higher": "—",
            "next_vote": "NONE",
            "guide": guide,
            "note": why or f"{listed}. {guide}".strip(),
        })
    _keep_first(symbol, inter, closed)
    inter["market"] = state
    live = m1[-1] if m1 else None
    for row in rows:
        row["market"] = state
        if row["chart"] == "INTRADAY":
            if not row.get("side"):
                push = _push(symbol, closed, intraday_zones, spread, area, book)
                if push:
                    push["market"] = state
                    row.clear()
                    row.update(push)
                    if row.get("tradeable"):
                        _guide(row, book, closed, symbol, bid, ask)
            row["coming"] = _coming(live, intraday_zones, area, symbol, spread, beyond)
        elif row["chart"] == "SWING":
            row["coming"] = _coming(live, swing_zones, area, symbol, spread, wider)
        if row.get("coming") and not row.get("side"):
            row["note"] = str(row["coming"].get("text") or row.get("note") or "")
        if row.get("side") and (row["chart"] != "INTERDAY" or row.get("tradeable")):
            _live_stop(row, bid, ask, symbol)
    _place_break(symbol, rows, m15, area, spread, _break_zones(intraday_zones, book), bid, ask)
    for row in rows:
        _limits(row, symbol, spread)
        zone = row.get("zone")
        if zone is not None and row.get("side") and not row.get("accepted") and _spent(symbol, str(row.get("chart")), str(row.get("side")), float(zone)):
            _silence(row, "Not a new order. This zone already has one.")
    _gate(rows, book)
    responsive = _failed_test(symbol, m1, m15, area, book, spread, bid, ask, state, *_saved_edges(levels, bars_by_chart, book))
    responsive["market"] = state
    if responsive.get("side") and responsive.get("tradeable"):
        _live_stop(responsive, bid, ask, symbol)
        _limits(responsive, symbol, spread)
    rows.append(responsive)
    rows.append(_left_value(symbol, m1, book, spread, bid, ask, state))
    for row in rows:
        if row.get("side") and row.get("entry") is not None and row.get("stop") is not None:
            _guide(row, book, closed, symbol, bid, ask)
    span = daily_range_factor(d1)
    for row in rows:
        if str(row.get("chart") or "") != "LEAVE":
            continue
        row["range_factor"] = span["factor"]
        row["range_today"] = span["today"]
        row["range_average"] = span["average"]
        row["trail"] = bool(span["trail"])
        if span["factor"] is None:
            _say(row, "The daily range factor is not in the file. The first target is banked. The rest trails.")
        elif span["trail"]:
            _say(
                row,
                "The daily range factor is "
                + format(float(span["factor"]), ".2f")
                + ". The first target is banked. The rest trails behind the swing outside value.",
            )
        else:
            _say(
                row,
                "The daily range factor is "
                + format(float(span["factor"]), ".2f")
                + ". The day is already spent. The first target is banked. There is no trail.",
            )
        break
    if isinstance(book, dict) and m15:
        highs: list[float] = []
        lows: list[float] = []
        for bar in m15[-2:]:
            try:
                highs.append(float(_num(bar, "high")))
                lows.append(float(_num(bar, "low")))
            except (TypeError, ValueError):
                continue
        book["_beside_high"] = highs
        book["_beside_low"] = lows
    for maker in (_prior_row(symbol, m1, spread, state), _balance_row(symbol, m1, spread, state), _unfinished_row(symbol, m1, book, spread, area, state)):
        if maker.get("tradeable"):
            _limits(maker, symbol, spread)
            _arm_button(maker)
        maker["market"] = state
        rows.append(maker)
    for row in rows:
        extra = _book_lines(symbol, row, book, bid, ask, spread)
        if extra:
            row["note"] = (str(row.get("note") or "") + " " + extra).strip()
    sweep = _sweep_row(symbol, m15, area, book, spread, bid, ask, state)
    rows.append(sweep)
    pull = _return_swing(symbol, m15, book, spread, bid, ask, state)
    if sweep.get("entry") is not None and pull.get("entry") is not None:
        try:
            same_wick = abs(float(sweep["entry"]) - float(pull["entry"])) <= max(float(PIP.get(symbol, 0.0) or 0.0), 1e-9)
        except (TypeError, ValueError):
            same_wick = False
        if same_wick:
            pull["button"] = False
            pull["tradeable"] = False
            pull["auto_order"] = False
            pull["pull_live"] = "off"
            pull["state"] = "SHOWN"
            taken = "The sweep has this price. Not a pullback."
            if taken not in str(pull.get("note") or ""):
                pull["note"] = (str(pull.get("note") or "") + " " + taken).strip()
    rows.append(pull)
    _quiet_wrong_side(rows)
    if isinstance(book, dict):
        if closed:
            try:
                book["_loud_bar"] = abs(float(closed[-1]["high"]) - float(closed[-1]["low"]))
            except (KeyError, TypeError, ValueError):
                book["_loud_bar"] = None
        else:
            book["_loud_bar"] = None
        book["day"] = day_read(symbol, area[2], area[1], area[0]) if area is not None else ""
    try:
        from zeus3.v19.desk_rules import enforce_desk

        enforce_desk(symbol, rows, book, bid, ask, spread)
    except Exception:
        pass
    return rows


def _sweep_row(
    symbol: str,
    m15: list[dict[str, Any]],
    area: tuple[float, float, float] | None,
    book: dict[str, Any] | None,
    spread: float,
    bid: float | None,
    ask: float | None,
    market: str,
) -> dict[str, Any]:
    """The limit sits on the 15-minute swing before that bar closes. A close back keeps a fill and puts the stop past the wick. A close outside is not a trade. Nothing new is sent at the close."""
    del area, book
    closed = _closed(m15)
    if len(closed) < 5:
        return _wait("SWEEP", "The 15-minute bars are not in yet. Not a trade.", market)
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return _wait("SWEEP", "No live price. Not a trade.", market)
    floor = stop_floor(symbol)
    touch = max(float(PIP.get(symbol, 0.0) or 0.0), floor * 0.05, 1e-9)
    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    for i in range(1, len(closed) - 1):
        try:
            high = float(_num(closed[i], "high"))
            low = float(_num(closed[i], "low"))
            prev_high = float(_num(closed[i - 1], "high"))
            prev_low = float(_num(closed[i - 1], "low"))
            next_high = float(_num(closed[i + 1], "high"))
            next_low = float(_num(closed[i + 1], "low"))
        except (KeyError, TypeError, ValueError):
            continue
        if high > prev_high and high > next_high:
            highs.append((i + 2, high))
        if low < prev_low and low < next_low:
            lows.append((i + 2, low))
    active_high = None
    active_low = None
    pierced_high = False
    pierced_low = False
    high_at = 0
    low_at = 0
    latest = None
    failed = None
    last_closed = len(closed) - 1
    for i, bar in enumerate(closed):
        while high_at < len(highs) and highs[high_at][0] <= i:
            active_high = highs[high_at][1]
            pierced_high = False
            high_at += 1
        while low_at < len(lows) and lows[low_at][0] <= i:
            active_low = lows[low_at][1]
            pierced_low = False
            low_at += 1
        try:
            high = float(_num(bar, "high"))
            low = float(_num(bar, "low"))
            close = float(_num(bar, "close"))
        except (KeyError, TypeError, ValueError):
            continue
        if active_high is not None and not pierced_high and high > active_high + touch:
            pierced_high = True
            if close < active_high:
                latest = ("SELL", float(active_high), high, i)
            elif i == last_closed:
                failed = ("SELL", float(active_high), high, i)
        if active_low is not None and not pierced_low and low < active_low - touch:
            pierced_low = True
            if close > active_low:
                latest = ("BUY", float(active_low), low, i)
            elif i == last_closed:
                failed = ("BUY", float(active_low), low, i)
    forming_bar = m15[-1] if len(m15) > len(closed) else None
    live = None
    if isinstance(forming_bar, dict):
        try:
            form_high = float(_num(forming_bar, "high"))
            form_low = float(_num(forming_bar, "low"))
        except (KeyError, TypeError, ValueError):
            form_high = None
            form_low = None
        if form_high is not None and active_high is not None and not pierced_high and form_high > active_high + touch:
            live = ("SELL", float(active_high), form_high, len(closed))
        if form_low is not None and active_low is not None and not pierced_low and form_low < active_low - touch:
            live = ("BUY", float(active_low), form_low, len(closed))
    scratch_from = None
    if failed is not None and (latest is None or int(failed[3]) >= int(latest[3])):
        scratch_from = failed

    def limit_ok(side_name: str, level: float) -> bool:
        if side_name == "BUY":
            return float(level) < float(ask)
        return float(level) > float(bid)

    chosen = None
    if live is not None:
        side, entry, extreme, born = live
        chosen = (side, float(entry), float(extreme), born, True, False, limit_ok(side, float(entry)))
    else:
        mid = (float(bid) + float(ask)) / 2.0
        options: list[tuple[float, str, float]] = []
        if active_high is not None and not pierced_high:
            blocked = scratch_from is not None and scratch_from[0] == "SELL" and abs(float(scratch_from[1]) - float(active_high)) <= touch
            if not blocked and limit_ok("SELL", float(active_high)):
                options.append((abs(float(active_high) - mid), "SELL", float(active_high)))
        if active_low is not None and not pierced_low:
            blocked = scratch_from is not None and scratch_from[0] == "BUY" and abs(float(scratch_from[1]) - float(active_low)) <= touch
            if not blocked and limit_ok("BUY", float(active_low)):
                options.append((abs(float(active_low) - mid), "BUY", float(active_low)))
        if options:
            options.sort(key=lambda item: item[0])
            _distance, side, entry = options[0]
            chosen = (side, entry, entry, len(closed), True, False, True)
        elif scratch_from is not None:
            side, entry, _extreme, born = scratch_from
            which = "high" if side == "SELL" else "low"
            return {
                "chart": "SWEEP",
                "side": side,
                "reason": "SWEEP",
                "r": None,
                "decision": "—",
                "note": "The 15-minute bar closed outside the " + which + " " + format(round(entry, 5), ".5f") + ". The limit is off. A fill is closed. It is not held.",
                "state": "WAIT",
                "tradeable": False,
                "button": False,
                "auto_order": False,
                "sweep_limit": False,
                "sweep_arm": False,
                "sweep_live": "scratch",
                "sweep_off": "outside",
                "sweep_forming": False,
                "sweep_closed": False,
                "sweep_place": False,
                "level": "15-MINUTE " + which.upper(),
                "entry": round(float(entry), 5),
                "limit_entry": round(float(entry), 5),
                "stop": None,
                "target": None,
                "targets": [],
                "zone": round(float(entry), 5),
                "market": market,
                "score_on": "M15",
                "time": _time(closed[born]) if isinstance(born, int) and born < len(closed) else "",
            }
        elif latest is not None:
            side, entry, extreme, born = latest
            chosen = (side, float(entry), float(extreme), born, False, True, False)
        else:
            return _wait("SWEEP", "No 15-minute swing is waiting, and none has closed back. Not a trade.", market)
    side, entry, extreme, born, forming, closed_back, place = chosen
    which = "high" if side == "SELL" else "low"
    if forming:
        floor = stop_floor(symbol)
        stop = max(float(entry) + floor, float(extreme) + floor) if side == "SELL" else min(float(entry) - floor, float(extreme) - floor)
        # The quote is the wick. A stop that has already printed is not moved further.
        if side == "BUY" and float(bid) <= float(stop):
            forming_dead = True
        elif side == "SELL" and float(ask) >= float(stop):
            forming_dead = True
        else:
            forming_dead = False
            if side == "BUY" and float(bid) < float(extreme):
                extreme = float(bid)
                stop = min(float(entry) - floor, float(extreme) - floor)
                place = False
            elif side == "SELL" and float(ask) > float(extreme):
                extreme = float(ask)
                stop = max(float(entry) + floor, float(extreme) + floor)
                place = False
    else:
        forming_dead = False
        stop, _widened = structure_stop(symbol, side, float(entry), float(extreme), [])
    risk = abs(float(entry) - float(stop))
    first = float(entry) - risk if side == "SELL" else float(entry) + risk
    second = float(entry) - (risk * 2.0) if side == "SELL" else float(entry) + (risk * 2.0)

    def stopped(high: float, low: float) -> bool:
        if side == "SELL":
            return high >= stop
        return low <= stop

    def reached(high: float, low: float) -> bool:
        if side == "SELL":
            return low <= second
        return high >= second

    done = ""
    if forming_dead:
        done = "The wick stop has printed. Not a trade."
    elif not forming:
        later = list(closed[born + 1 :]) if isinstance(born, int) else []
        if len(m15) > len(closed):
            later.append(m15[-1])
        for bar in later:
            try:
                high = float(_num(bar, "high"))
                low = float(_num(bar, "low"))
            except (KeyError, TypeError, ValueError):
                continue
            if stopped(high, low):
                done = "The wick stop has printed. Not a trade."
                break
            if reached(high, low):
                done = "The second target has printed. Not a trade."
                break
        if not done:
            if side == "SELL" and float(ask) >= stop:
                done = "The wick stop has printed. Not a trade."
            elif side == "BUY" and float(bid) <= stop:
                done = "The wick stop has printed. Not a trade."
            elif side == "SELL" and float(bid) <= second:
                done = "The second target has printed. Not a trade."
            elif side == "BUY" and float(ask) >= second:
                done = "The second target has printed. Not a trade."
    if forming_dead:
        text = (
            "The 15-minute "
            + which
            + " "
            + format(round(entry, 5), ".5f")
            + " has been traded. The stop "
            + format(round(stop, 5), ".5f")
            + " has printed."
        )
    elif forming and abs(float(extreme) - float(entry)) <= touch:
        text = (
            "The 15-minute "
            + which
            + " "
            + format(round(entry, 5), ".5f")
            + " is not traded yet. The limit sits on it before the bar closes. The stop is one minimum past it, at "
            + format(round(stop, 5), ".5f")
            + ". The first target is "
            + format(round(first, 5), ".5f")
            + ". The second target is "
            + format(round(second, 5), ".5f")
            + ". The close is not chased."
        )
    elif forming:
        text = (
            "The 15-minute "
            + which
            + " "
            + format(round(entry, 5), ".5f")
            + " is being traded. The limit is on it before the bar closes. The stop is one minimum past the wick so far, at "
            + format(round(stop, 5), ".5f")
            + ". The close is not chased."
        )
    else:
        text = (
            "The 15-minute "
            + which
            + " "
            + format(round(entry, 5), ".5f")
            + " was traded through and closed back. The limit is that "
            + which
            + ". The stop is past the wick at "
            + format(round(stop, 5), ".5f")
            + ". The first target is "
            + format(round(first, 5), ".5f")
            + ". The second target is "
            + format(round(second, 5), ".5f")
            + ". The close is not chased. Nothing new is sent at the close."
        )
    if done:
        return _wait("SWEEP", text + " " + done, market)
    if abs(float(spread or 0.0)) + 1e-9 >= risk:
        return _wait("SWEEP", text + " The spread is wider than the stop. Not a trade.", market)
    row = {
        "chart": "SWEEP",
        "side": side,
        "reason": "SWEEP",
        "r": 2.0,
        "decision": "—",
        "note": text,
        "state": "READY",
        "tradeable": True,
        "button": True,
        "auto_order": True,
        "sweep_limit": True,
        "sweep_arm": True,
        "sweep_live": "ready",
        "sweep_off": "",
        "sweep_forming": forming,
        "sweep_closed": closed_back,
        "sweep_place": bool(place) and not closed_back,
        "sweep_window": round(touch, 5),
        "sweep_stop": round(risk, 5),
        "level": "15-MINUTE " + which.upper(),
        "entry": round(entry, 5),
        "limit_entry": round(entry, 5),
        "wick": round(float(extreme), 5),
        "stop": round(stop, 5),
        "risk_stop": round(stop, 5),
        "target": round(second, 5),
        "targets": [round(first, 5), round(second, 5)],
        "zone": round(entry, 5),
        "market": market,
        "score_on": "M15",
        "time": _time(closed[born]) if born < len(closed) else "",
    }
    if forming and not place and not done:
        row["button"] = False
        row["tradeable"] = False
        row["auto_order"] = False
        row["sweep_place"] = False
        row["sweep_live"] = "off"
        row["state"] = "SHOWN"
        row["note"] = text + " Price has traded the level. The limit is not in front. Not a trade."
    if scratch_from is not None and (scratch_from[0] != side or abs(float(scratch_from[1]) - float(entry)) > touch):
        row["sweep_scratch_side"] = scratch_from[0]
        row["sweep_scratch_entry"] = round(float(scratch_from[1]), 5)
    try:
        from zeus3.v19.desk_rules import hold_switches

        hold_switches(symbol, [row])
    except Exception:
        pass
    return row


def gold_dom_setup(symbol: str, book: dict[str, Any] | None, bid: Any, ask: Any, spread: Any, reason: dict[str, str] | None = None) -> dict[str, Any] | None:
    """Bitcoin only. A limit one step in front of a thick price, after price has come off it. Not an order."""
    def idle(text: str) -> None:
        if reason is not None:
            reason["text"] = text

    if symbol in DOM_RETIRED:
        idle("The old touch is off. It was taken while the wall was being hit. Not logged.")
        return None
    band = DOM_RANGE.get(symbol)
    if band is None or not isinstance(book, dict):
        return None
    near, far = band
    try:
        bid_f = float(bid)
        ask_f = float(ask)
        pad = max(float(spread or 0.0), float(PIP.get(symbol, 0.0) or 0.0))
    except (TypeError, ValueError):
        return None
    if bid_f <= 0 or ask_f <= 0 or pad <= 0:
        return None
    try:
        futures = (float(book.get("futures_bid")) + float(book.get("futures_ask"))) / 2.0
    except (TypeError, ValueError):
        last = book.get("last")
        if isinstance(last, bool) or not isinstance(last, (int, float)) or float(last) <= 0:
            idle("The ladder file has no futures price.")
            return None
        futures = float(last)
    shift = ((bid_f + ask_f) / 2.0) - futures
    if abs(shift) > MAX_BASIS.get(symbol, 0.0):
        idle("The futures price is too far from this quote.")
        return None
    levels = []
    for level in book.get("levels") or []:
        if not isinstance(level, dict):
            continue
        try:
            price = float(level.get("price")) + shift
            bid_size = float(level.get("bid_contracts") or 0)
            ask_size = float(level.get("ask_contracts") or 0)
        except (TypeError, ValueError):
            continue
        if price > 0:
            levels.append((price, bid_size, ask_size))
    if not levels:
        idle("The ladder file has no prices.")
        return None
    front = float(PIP.get(symbol, 0.0) or 0.0)
    if front <= 0:
        return None
    buy = _dom_side("BUY", ask_f, pad, levels, near, far, front=front)
    sell = _dom_side("SELL", bid_f, pad, levels, near, far, front=front)
    if buy and sell:
        buy_size = float(buy.get("size") or 0)
        sell_size = float(sell.get("size") or 0)
        if buy_size >= sell_size * 2.0:
            chosen = buy
        elif sell_size >= buy_size * 2.0:
            chosen = sell
        else:
            idle("Both sides are there. Not logged.")
            return None
    else:
        chosen = buy or sell
    if chosen is None:
        idle("Price has not come off a thick wall, or the next thick price does not pay 1.5R. Not logged.")
        return None
    longer = book.get("delta_60s")
    short = book.get("delta_5s")
    chosen["delta_5s"] = float(short) if isinstance(short, (int, float)) and not isinstance(short, bool) else None
    chosen["delta_60s"] = float(longer) if isinstance(longer, (int, float)) and not isinstance(longer, bool) else None
    chosen["absorption"] = bool(book.get("absorption"))
    chosen["sweep"] = bool(book.get("sweep_consumed"))
    chosen["pulled"] = bool(book.get("size_pulled"))
    chosen["iceberg"] = bool(book.get("iceberg_refresh")) or isinstance(book.get("iceberg"), dict)
    chosen["shift"] = round(shift, 5)
    chosen["spread"] = round(pad, 5)
    return chosen


def _next_thick(levels: list[tuple[float, float, float]], side: str, lo: float, hi: float) -> tuple[float, float] | None:
    """The nearest price in the band that still holds at least half of the largest size on its side."""
    if side == "BUY":
        pool = [row for row in levels if lo <= row[0] <= hi and row[2] > 0]
        if not pool:
            return None
        biggest = max(row[2] for row in pool)
        thick = [row for row in pool if row[2] + 1e-9 >= biggest * 0.5]
        price, _bid, size = min(thick, key=lambda row: row[0])
        return price, size
    pool = [row for row in levels if lo <= row[0] <= hi and row[1] > 0]
    if not pool:
        return None
    biggest = max(row[1] for row in pool)
    thick = [row for row in pool if row[1] + 1e-9 >= biggest * 0.5]
    price, size, _ask = max(thick, key=lambda row: row[0])
    return price, size


def _dom_side(
    side: str,
    entry: float,
    pad: float,
    levels: list[tuple[float, float, float]],
    near: float,
    far: float,
    *,
    front: float = 0.0,
) -> dict[str, Any] | None:
    """Limit one step in front of the thick price, and only after price has come off it.

    The touch is not a trade. The size has to still be there. The target is the next
    thick price, and it has to pay 1.5R after the spread. Nothing here is sent.
    """
    if front <= 0:
        return None
    hold = near * 2.0
    live = entry
    if side == "BUY":
        holding = [row for row in levels if live - hold <= row[0] < live and row[1] > 0]
        if not holding:
            return None
        price, size, _ask = max(holding, key=lambda row: (row[1], row[0]))
        book_max = max(row[1] for row in levels)
        if book_max <= 0 or size + 1e-9 < book_max * 0.5:
            return None
        if not (price + 2.0 * front <= live <= price + near):
            return None
        entry = price + front
        if not (price < entry < live):
            return None
        stop = price - pad
        if stop >= entry:
            return None
        found = _next_thick(levels, side, entry + near, entry + far)
        if found is None:
            return None
        target, target_size = found
        between = [row for row in levels if entry < row[0] < target and row[2] >= size / 3.0]
        reward = target - entry
        risk = entry - stop
    else:
        holding = [row for row in levels if live < row[0] <= live + hold and row[2] > 0]
        if not holding:
            return None
        price, _bid, size = max(holding, key=lambda row: (row[2], -row[0]))
        book_max = max(row[2] for row in levels)
        if book_max <= 0 or size + 1e-9 < book_max * 0.5:
            return None
        if not (price - near <= live <= price - 2.0 * front):
            return None
        entry = price - front
        if not (live < entry < price):
            return None
        stop = price + pad
        if stop <= entry:
            return None
        found = _next_thick(levels, side, entry - far, entry - near)
        if found is None:
            return None
        target, target_size = found
        between = [row for row in levels if target < row[0] < entry and row[1] >= size / 3.0]
        reward = entry - target
        risk = stop - entry
    needed = risk * 1.5 + pad
    if between or risk <= 0 or reward + 1e-9 < needed:
        return None
    ratio = round((reward - pad) / risk, 2)
    row = {
        "chart": "DOM",
        "side": side,
        "reason": "DOM",
        "state": "WATCH",
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "risk_stop": round(stop, 5),
        "target": round(target, 5),
        "targets": [round(target, 5)],
        "r": ratio,
        "zone": round(price, 5),
        "size": size,
        "target_size": target_size,
        "tradeable": False,
        "button": False,
        "placement": "front",
        "wall": round(price, 5),
        "wall_size": size,
        "note": f"Test. Limit {entry:.10g} is in front of the wall. Not sent. Stop {stop:.10g}. Target {target:.10g} is {ratio:.2f}R.",
    }
    return row


def _dom_book(side: str, market: str) -> str:
    """With the 15-minute, against it, or range. A blank state is not a book."""
    name = str(market or "").upper()
    if name == "RANGE":
        return "range"
    if (name == "BULLISH" and side == "BUY") or (name == "BEARISH" and side == "SELL"):
        return "with"
    if (name == "BULLISH" and side == "SELL") or (name == "BEARISH" and side == "BUY"):
        return "against"
    return ""


def _dom_bucket(summary: dict[str, Any], name: str) -> dict[str, int]:
    raw = summary.get(name) if isinstance(summary.get(name), dict) else {}
    return {
        "logged": int(raw.get("logged") or 0),
        "target": int(raw.get("target") or 0),
        "stop": int(raw.get("stop") or 0),
        "both": int(raw.get("both") or 0),
    }


def _dom_same(symbol: str, row: dict[str, Any], saved: dict[str, Any], step: float) -> bool:
    try:
        return (
            str(saved.get("symbol")) == symbol
            and str(saved.get("side")) == str(row.get("side"))
            and abs(float(saved["stop"]) - float(row["stop"])) <= step
            and abs(float(saved["target"]) - float(row["target"])) <= step
        )
    except (TypeError, ValueError):
        return False


def _dom_row_note(
    symbol: str,
    row: dict[str, Any],
    open_rows: dict[str, dict[str, Any]],
    closed: list[dict[str, Any]],
    allow: bool,
    idle: str,
    step: float,
) -> str:
    """The row says what happened to this level. Logged is not a result."""
    for saved in closed:
        if not _dom_same(symbol, row, saved, step):
            continue
        result = str(saved.get("result") or "")
        if result == "target":
            return "Logged. The target printed. The stop did not."
        if result == "stop":
            return "Logged. The stop printed. The target did not."
        if result == "both":
            return "Logged. The target and the stop both printed. Not counted as a win."
        if result == "cancelled":
            return "Test. The wall dropped. The limit was cancelled. Not sent."
        if result == "missed":
            return "Test. Price left before the limit. Not a fill."
        return "Logged. Neither printed. It expired."
    for saved in open_rows.values():
        if _dom_same(symbol, row, saved, step):
            if saved.get("placement") == "front" and not saved.get("filled"):
                return "Test. The limit is working in front of the wall. Not sent."
            return "Logged. Open. Neither the target nor the stop has printed."
    if not allow:
        return idle or "Not logged."
    return "Logged. Open. Neither the target nor the stop has printed."


def _dom_wall_size(book: dict[str, Any] | None, bid: float, ask: float, wall: float, side: str) -> float | None:
    """Size still resting at the wall. No ladder is not the same as a wall that has gone."""
    if not isinstance(book, dict):
        return None
    levels = book.get("levels")
    if not isinstance(levels, list) or not levels:
        return None
    futures = None
    try:
        futures = (float(book.get("futures_bid")) + float(book.get("futures_ask"))) / 2.0
    except (TypeError, ValueError):
        last = book.get("last")
        if isinstance(last, (int, float)) and not isinstance(last, bool) and float(last) > 0:
            futures = float(last)
    shift = 0.0
    if futures and bid > 0 and ask > 0:
        shift = ((bid + ask) / 2.0) - futures
    found = False
    best = 0.0
    for level in levels:
        if not isinstance(level, dict):
            continue
        try:
            price = float(level.get("price")) + shift
            bid_size = float(level.get("bid_contracts") or 0)
            ask_size = float(level.get("ask_contracts") or 0)
        except (TypeError, ValueError):
            continue
        if abs(price - wall) > 15:
            continue
        found = True
        size = bid_size if side == "BUY" else ask_size
        if size > best:
            best = size
    if not found:
        return 0.0
    return best


def note_dom(symbol: str, row: dict[str, Any] | None, bid: Any, ask: Any, market: str = "", book: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Keep each ladder scalp until a price prints. Both in one check is not called a win."""
    if symbol not in DOM_RANGE:
        return None
    state = _load_state()
    open_rows: dict[str, dict[str, Any]] = state.setdefault("dom_open", {})
    days = state.setdefault("dom_day", {})
    if "logged" in days or "day" in days:
        days = {"XAUUSD": dict(days)}
        state["dom_day"] = days
    summary: dict[str, Any] = days.setdefault(symbol, {})
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if summary.get("day") != day:
        summary.clear()
        summary["day"] = day
    step = float(PIP.get(symbol, 0.1) or 0.1)
    open_for_symbol = any(saved.get("symbol") == symbol for saved in open_rows.values())
    allow = isinstance(row, dict) and bool(row.get("side")) and not open_for_symbol
    idle = ""
    if allow and symbol == "XAUUSD":
        try:
            allow = abs(float(row["entry"]) - float(row["stop"])) + 1e-9 >= 0.50
        except (TypeError, ValueError):
            allow = False
        if not allow and not idle:
            idle = "The gold stop is inside $0.50. Not logged."
    book_name = ""
    if allow:
        book_name = _dom_book(str(row.get("side") or ""), market or str(row.get("market") or ""))
        if not book_name:
            allow = False
            idle = "No 15-minute state. Not counted."
    cool_rows: list[dict[str, Any]] = state.setdefault("dom_cool", {}).setdefault(symbol, [])
    now = datetime.now(timezone.utc)
    fresh_cool = []
    for item in cool_rows:
        if not isinstance(item, dict):
            continue
        try:
            when = datetime.strptime(str(item.get("at")), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        if (now - when).total_seconds() < DOM_COOL_SECONDS:
            fresh_cool.append(item)
    state["dom_cool"][symbol] = fresh_cool
    if allow:
        gap = float(DOM_COOL.get(symbol, 0.0) or 0.0)
        for item in fresh_cool:
            try:
                same = str(item.get("side")) == str(row.get("side")) and abs(float(item.get("entry")) - float(row["entry"])) <= gap
            except (TypeError, ValueError):
                same = False
            if same:
                allow = False
                idle = "A stop on this side is still inside 5 minutes."
                break
    if allow:
        key = "|".join((
            symbol,
            str(row.get("side")),
            str(round(round(float(row["stop"]) / step) * step, 5)),
            str(round(round(float(row["target"]) / step) * step, 5)),
        ))
        if key not in open_rows:
            open_rows[key] = {
                "symbol": symbol,
                "side": row.get("side"),
                "entry": row.get("entry"),
                "stop": row.get("stop"),
                "target": row.get("target"),
                "r": row.get("r"),
                "size": row.get("size"),
                "target_size": row.get("target_size"),
                "spread": row.get("spread"),
                "shift": row.get("shift"),
                "delta_5s": row.get("delta_5s"),
                "delta_60s": row.get("delta_60s"),
                "absorption": bool(row.get("absorption")),
                "sweep": bool(row.get("sweep")),
                "pulled": bool(row.get("pulled")),
                "iceberg": bool(row.get("iceberg")),
                "market": market or str(row.get("market") or ""),
                "book": book_name,
                "placement": row.get("placement") or "market",
                "wall": row.get("wall"),
                "wall_size": row.get("wall_size"),
                "limit": row.get("entry") if row.get("placement") == "front" else None,
                "filled": row.get("placement") != "front",
                "opened": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "mfe": 0.0,
                "target_hit": False,
                "stop_hit": False,
                "result": "",
            }
            summary["logged"] = int(summary.get("logged") or 0) + 1
            bucket = summary.setdefault(book_name, {"logged": 0, "target": 0, "stop": 0, "both": 0})
            bucket["logged"] = int(bucket.get("logged") or 0) + 1
            _append({"event": "DOM_SCALP", **open_rows[key]})
    try:
        bid_f = float(bid)
        ask_f = float(ask)
    except (TypeError, ValueError):
        bid_f = ask_f = 0.0
    done = []
    for key, saved in open_rows.items():
        if saved.get("symbol") != symbol:
            continue
        try:
            entry = float(saved["entry"])
            stop = float(saved["stop"])
            target = float(saved["target"])
            opened = datetime.strptime(str(saved.get("opened")), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except (TypeError, ValueError):
            continue
        side = str(saved.get("side") or "")
        if str(saved.get("placement") or "") == "front" and not saved.get("filled"):
            try:
                seen = float(saved.get("wall_size"))
                wall = float(saved.get("wall"))
            except (TypeError, ValueError):
                seen = wall = 0.0
            size_now = _dom_wall_size(book, bid_f, ask_f, wall, side) if seen > 0 else None
            early = None
            if size_now is not None and size_now < seen * 0.70:
                early = "cancelled"
            elif side == "BUY" and bid_f > 0 and bid_f <= entry:
                saved["filled"] = True
            elif side == "SELL" and ask_f > 0 and ask_f >= entry:
                saved["filled"] = True
            elif side == "BUY" and bid_f >= target:
                early = "missed"
            elif side == "SELL" and ask_f > 0 and ask_f <= target:
                early = "missed"
            elif (now - opened).total_seconds() >= 1800:
                early = "expired"
            else:
                continue
            if early:
                saved["result"] = early
                saved["closed"] = now.strftime("%Y-%m-%d %H:%M:%S")
                summary[early] = int(summary.get(early) or 0) + 1
                _append({"event": "DOM_DONE", **saved})
                done.append(saved)
                continue
        if side == "BUY" and bid_f > 0:
            saved["mfe"] = round(max(float(saved.get("mfe") or 0.0), bid_f - entry), 5)
            if bid_f >= target:
                saved["target_hit"] = True
            if bid_f <= stop:
                saved["stop_hit"] = True
        elif side == "SELL" and ask_f > 0:
            saved["mfe"] = round(max(float(saved.get("mfe") or 0.0), entry - ask_f), 5)
            if ask_f <= target:
                saved["target_hit"] = True
            if ask_f >= stop:
                saved["stop_hit"] = True
        aged = (now - opened).total_seconds() >= 1800 and not saved.get("target_hit") and not saved.get("stop_hit")
        if not (saved.get("target_hit") or saved.get("stop_hit") or aged):
            continue
        name = str(saved.get("book") or _dom_book(side, str(saved.get("market") or "")))
        bucket = summary.setdefault(name, {"logged": 0, "target": 0, "stop": 0, "both": 0}) if name in {"with", "against", "range"} else None
        if saved.get("target_hit") and saved.get("stop_hit"):
            saved["result"] = "both"
            summary["both"] = int(summary.get("both") or 0) + 1
            if bucket is not None:
                bucket["both"] = int(bucket.get("both") or 0) + 1
        elif saved.get("target_hit"):
            saved["result"] = "target"
            summary["target"] = int(summary.get("target") or 0) + 1
            if bucket is not None:
                bucket["target"] = int(bucket.get("target") or 0) + 1
        elif saved.get("stop_hit"):
            saved["result"] = "stop"
            summary["stop"] = int(summary.get("stop") or 0) + 1
            if bucket is not None:
                bucket["stop"] = int(bucket.get("stop") or 0) + 1
            state["dom_cool"][symbol].append({
                "side": side,
                "entry": entry,
                "at": now.strftime("%Y-%m-%d %H:%M:%S"),
            })
        else:
            saved["result"] = "expired"
            summary["expired"] = int(summary.get("expired") or 0) + 1
        saved["closed"] = now.strftime("%Y-%m-%d %H:%M:%S")
        _append({"event": "DOM_DONE", **saved})
        done.append(saved)
    for key in list(open_rows):
        if any(saved is open_rows.get(key) for saved in done):
            open_rows.pop(key, None)
    if isinstance(row, dict) and row.get("side"):
        row["note"] = _dom_row_note(symbol, row, open_rows, done, allow, idle, step)
    summary["open"] = sum(1 for saved in open_rows.values() if saved.get("symbol") == symbol)
    summary["idle"] = idle
    _save_state(state)
    return {
        "logged": int(summary.get("logged") or 0),
        "target": int(summary.get("target") or 0),
        "stop": int(summary.get("stop") or 0),
        "both": int(summary.get("both") or 0),
        "open": int(summary.get("open") or 0),
        "cancelled": int(summary.get("cancelled") or 0),
        "missed": int(summary.get("missed") or 0),
        "with": _dom_bucket(summary, "with"),
        "against": _dom_bucket(summary, "against"),
        "range": _dom_bucket(summary, "range"),
        "idle": idle,
    }


def _sweep_targets(row: dict[str, Any]) -> list[float]:
    found: list[float] = []
    for price in list(row.get("targets") or []) + [row.get("target")]:
        try:
            number = float(price)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in found:
            found.append(number)
    return found


def note_swing_finished(symbol: str, side: str, level: float) -> str:
    """One finished swing. A later pass does not arm the same break again."""
    key = "|".join((str(symbol or "").upper(), str(side or "").upper(), str(round(float(level), 5))))
    state = _load_state()
    finished = state.setdefault("swing_finished", [])
    if not isinstance(finished, list):
        finished = []
        state["swing_finished"] = finished
    if key not in finished:
        finished.append(key)
        state["swing_finished"] = finished[-500:]
        _save_state(state)
    return key


def mark_swing_hit(symbol: str, row: dict[str, Any], bid: float | None, ask: float | None) -> bool:
    """The chosen stop was traded. The swing stop is not put back, and the row is not armed again."""
    if not isinstance(row, dict) or str(row.get("chart") or "").upper() != "SWING":
        return False
    side = str(row.get("side") or "")
    try:
        chosen = float(row.get("stop"))
        level = float(row.get("level") if row.get("level") is not None else row.get("entry"))
    except (TypeError, ValueError):
        return False
    if side == "BUY" and isinstance(bid, (int, float)) and not isinstance(bid, bool) and float(bid) <= chosen:
        hit = True
    elif side == "SELL" and isinstance(ask, (int, float)) and not isinstance(ask, bool) and float(ask) >= chosen:
        hit = True
    else:
        return False
    swing_stop = row.get("swing_stop")
    try:
        wider = float(swing_stop)
    except (TypeError, ValueError):
        wider = chosen
    row["stop"] = swing_stop_after_hit(chosen, wider, True)
    row["risk_stop"] = row["stop"]
    row["button"] = False
    row["auto_order"] = False
    row["done"] = True
    note_swing_finished(symbol, side, level)
    return hit


def _sweep_px(row: dict[str, Any]) -> float | None:
    for key in ("level", "entry"):
        try:
            number = float(row.get(key))
        except (TypeError, ValueError):
            continue
        if number > 0:
            return round(number, 5)
    return None


def _sweep_ticket(state: dict[str, Any], symbol: str, side: str, row: dict[str, Any]) -> int | None:
    for key in ("ticket", "open_ticket"):
        try:
            number = int(row.get(key) or 0)
        except (TypeError, ValueError):
            number = 0
        if number > 0:
            return number
    for taken in (state.get("taken_open") or {}).values():
        if not isinstance(taken, dict):
            continue
        if taken.get("symbol") == symbol and str(taken.get("chart") or "") == "SWEEP" and str(taken.get("side") or "") == side:
            try:
                number = int(taken.get("ticket") or 0)
            except (TypeError, ValueError):
                number = 0
            if number > 0:
                return number
    try:
        from zeus3.v19.desk_rules import _load_tickets

        for saved in _load_tickets().values():
            if not isinstance(saved, dict):
                continue
            if str(saved.get("symbol") or "") == symbol and str(saved.get("chart") or "") == "SWEEP" and str(saved.get("side") or "") == side:
                try:
                    number = int(saved.get("ticket") or 0)
                except (TypeError, ValueError):
                    number = 0
                if number > 0:
                    return number
    except Exception:
        return None
    return None


def note_sweep(symbol: str, row: dict[str, Any] | None, bars: list[dict[str, Any]], now: datetime | None = None) -> None:
    """One setup, frozen at first sight. Bars before that clock are not measured. A finished setup is not written again."""
    if symbol not in PAIRS:
        return
    state = _load_state()
    open_rows: dict[str, dict[str, Any]] = state.setdefault("sweep_open", {})
    finished = state.setdefault("sweep_finished", [])
    if not isinstance(finished, list):
        finished = []
        state["sweep_finished"] = finished
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    stamp = moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(row, dict) and row.get("side") and row.get("entry") is not None and row.get("stop") is not None:
        side = str(row.get("side") or "")
        swing = _sweep_px(row)
        if swing is not None and side in {"BUY", "SELL"}:
            key = "|".join((symbol, side, str(swing)))
            ticket = _sweep_ticket(state, symbol, side, row)
            if key in finished:
                frozen = (state.get("sweep_frozen") or {}).get(key)
                if isinstance(frozen, dict):
                    for field in ("entry", "stop", "target", "targets"):
                        if frozen.get(field) is not None:
                            row[field] = frozen[field]
                    if frozen.get("stop") is not None:
                        row["risk_stop"] = frozen["stop"]
                row["button"] = False
                row["auto_order"] = False
                row["sweep_arm"] = False
                row["sweep_place"] = False
                row["sweep_live"] = "done"
            elif key not in open_rows:
                targets = _sweep_targets(row)
                try:
                    entry = float(row.get("entry"))
                    stop = float(row.get("stop"))
                except (TypeError, ValueError):
                    entry = None
                    stop = None
                if entry is not None and stop is not None and entry > 0 and stop > 0:
                    armed = False
                    for taken in (state.get("taken_open") or {}).values():
                        if (
                            isinstance(taken, dict)
                            and taken.get("symbol") == symbol
                            and str(taken.get("chart") or "") == "SWEEP"
                            and str(taken.get("side") or "") == side
                        ):
                            armed = True
                            break
                    open_rows[key] = {
                        "id": key,
                        "symbol": symbol,
                        "side": side,
                        "level": swing,
                        "zone": row.get("zone"),
                        "entry": entry,
                        "stop": stop,
                        "target": targets[0] if targets else None,
                        "targets": targets,
                        "r": row.get("r"),
                        "window": row.get("sweep_window"),
                        "button": bool(row.get("button")),
                        "off": "" if row.get("button") else str(row.get("sweep_off") or ""),
                        "armed": armed,
                        "time": stamp,
                        "at": stamp,
                        "ticket": ticket,
                        "mfe": 0.0,
                        "mae": 0.0,
                        "mfe_r": None,
                        "mae_r": None,
                        "target_hit": False,
                        "stop_hit": False,
                    }
                    _append({"event": "SWEEP", "symbol": symbol, **open_rows[key]})
                    if len(open_rows) > 80:
                        oldest = sorted(open_rows, key=lambda item: str(open_rows[item].get("at") or ""))[:20]
                        for item in oldest:
                            if item != key:
                                open_rows.pop(item, None)
            else:
                saved_now = open_rows[key]
                saved_now["button"] = bool(row.get("button"))
                saved_now["off"] = "" if row.get("button") else str(row.get("sweep_off") or "")
                saved_now["armed"] = bool(saved_now.get("armed"))
                if ticket:
                    saved_now["ticket"] = ticket
    done = []
    for key, saved in open_rows.items():
        if saved.get("symbol") != symbol or key in finished or saved.get("done"):
            continue
        try:
            entry = float(saved["entry"])
            stop = float(saved["stop"])
        except (TypeError, ValueError):
            continue
        target = None
        try:
            if saved.get("target") is not None:
                target = float(saved["target"])
        except (TypeError, ValueError):
            target = None
        side = str(saved.get("side") or "")
        seen = _moment(saved.get("at") or saved.get("time"))
        risk = abs(entry - stop)
        mfe = 0.0
        mae = 0.0
        which = ""
        ordered: list[tuple[datetime, dict[str, Any]]] = []
        for bar in bars or []:
            if not isinstance(bar, dict):
                continue
            bar_time = _moment(bar.get("time"))
            if bar_time is None:
                continue
            ordered.append((bar_time, bar))
        ordered.sort(key=lambda item: item[0])
        for bar_time, bar in ordered:
            if seen is None or bar_time <= seen:
                continue
            try:
                high = float(bar["high"])
                low = float(bar["low"])
            except (TypeError, ValueError, KeyError):
                continue
            favorable = high - entry if side == "BUY" else entry - low
            adverse = entry - low if side == "BUY" else high - entry
            mfe = max(mfe, favorable)
            mae = max(mae, adverse)
            stop_hit = (side == "BUY" and low <= stop) or (side == "SELL" and high >= stop)
            target_hit = target is not None and ((side == "BUY" and high >= target) or (side == "SELL" and low <= target))
            if stop_hit:
                which = "stop"
                saved["stop_hit"] = True
                break
            if target_hit:
                which = "target"
                saved["target_hit"] = True
                break
        saved["mfe"] = round(mfe, 5)
        saved["mae"] = round(mae, 5)
        saved["mfe_r"] = None if risk <= 0 else round(mfe / risk, 4)
        saved["mae_r"] = None if risk <= 0 else round(mae / risk, 4)
        if not which:
            continue
        saved["which"] = which
        saved["done"] = True
        finished.append(key)
        state.setdefault("sweep_frozen", {})[key] = {
            "entry": saved.get("entry"),
            "stop": saved.get("stop"),
            "target": saved.get("target"),
            "targets": list(saved.get("targets") or []),
        }
        _append({"event": "SWEEP_DONE", **saved})
        done.append(key)
    for key in done:
        open_rows.pop(key, None)
    state["sweep_finished"] = finished[-500:]
    _save_state(state)


def note_sweep_log(row: dict[str, Any]) -> dict[str, Any]:
    """The press, the cancel, and a limit that moved. One line each. Not a line on every tick."""
    symbol = str(row.get("symbol") or "").upper()
    event = str(row.get("event") or "").upper()
    if symbol not in PAIRS or event not in {"SWEEP_ARM", "SWEEP_CANCEL", "SWEEP_MOVE"}:
        raise ValueError("not a sweep note")
    state = _load_state()
    notes = state.setdefault("sweep_notes", {})
    why = str(row.get("why") or "").strip()
    key = "|".join((
        event,
        symbol,
        str(row.get("side") or ""),
        str(row.get("entry")),
        str(row.get("stop")),
        str(row.get("from")),
        why,
    ))
    if notes.get(symbol) == key:
        return {"ok": True, "written": False}
    notes[symbol] = key
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    _append({
        "event": event,
        "symbol": symbol,
        "at": now,
        "chart": "SWEEP",
        "side": row.get("side") or "",
        "entry": row.get("entry"),
        "stop": row.get("stop"),
        "target": row.get("target"),
        "from": row.get("from"),
        "zone": row.get("zone"),
        "why": why,
    })
    try:
        from zeus3.v19.desk_rules import _live_write

        _live_write({
            "event": event,
            "order": "working" if event != "SWEEP_CANCEL" else "cancelled",
            "fill": False,
            "symbol": symbol,
            "at": now,
            "chart": "SWEEP",
            "side": row.get("side") or "",
            "entry": row.get("entry"),
            "stop": row.get("stop"),
            "target": row.get("target"),
            "from": row.get("from"),
            "why": why,
            "note": "The sweep order changed. This is not a fill.",
        })
    except Exception:
        pass
    _save_state(state)
    return {"ok": True, "written": True}


def _yen_spot(price: float) -> float:
    """6J is quoted as dollars per 100 yen. The chart is yen per dollar."""
    if 0.3 < price < 1.5:
        return 100.0 / price
    if 0.004 < price < 0.02:
        return 1.0 / price
    return price


def place_yen(book: dict[str, Any] | None, bid: float | None, ask: float | None) -> None:
    """Move the yen future onto the 159 chart. A higher future is a lower yen price."""
    if not isinstance(book, dict):
        return
    converted: dict[str, float] = {}
    for name in ("poc", "vah", "val"):
        value = book.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) <= 0:
            return
        converted[name] = _yen_spot(float(value))
    if converted["vah"] < converted["val"]:
        converted["vah"], converted["val"] = converted["val"], converted["vah"]
    last = book.get("last")
    if not isinstance(last, (int, float)) or isinstance(last, bool):
        last = book.get("futures_bid")
    shift = 0.0
    if isinstance(last, (int, float)) and not isinstance(last, bool) and isinstance(bid, (int, float)) and isinstance(ask, (int, float)):
        anchor = _yen_spot(float(last))
        if anchor > 10:
            shift = ((float(bid) + float(ask)) / 2.0) - anchor
            if abs(shift) > float(MAX_BASIS.get("USDJPY", 2.0)):
                shift = 0.0
    for name, value in converted.items():
        book[name] = round(value + shift, 5)


def place_value(book: dict[str, Any] | None, symbol: str, bid: float | None, ask: float | None) -> None:
    """Move Sierra's value area onto the CFD. The yen is already moved. A price already on the candle stays."""
    if symbol == "USDJPY" or not isinstance(book, dict):
        return
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return
    val = _price_field(book, "val")
    poc = _price_field(book, "poc")
    vah = _price_field(book, "vah")
    if val is None or poc is None or vah is None or not (val <= poc <= vah):
        return
    mid = (float(bid) + float(ask)) / 2.0
    if abs(poc - mid) <= _band(symbol):
        book["value_on_quote"] = True
        return
    last = book.get("last")
    if isinstance(last, bool) or not isinstance(last, (int, float)) or float(last) <= 0:
        return
    last_f = float(last)
    # The profile and the futures last come from the same study. A number on neither scale is not moved onto the quote.
    if abs(poc - last_f) > max(abs(last_f) * 0.05, float(MAX_BASIS.get(symbol, 0.0) or 0.0)):
        return
    shift = mid - last_f
    book["val"] = round(val + shift, 5)
    book["poc"] = round(poc + shift, 5)
    book["vah"] = round(vah + shift, 5)
    book["value_on_quote"] = True


def _hold_full(side: str, book: dict[str, Any] | None) -> bool:
    """Both clocks with the trade, and no absorption. One clock is not a hold."""
    book = book or {}
    short = book.get("delta_5s")
    longer = book.get("delta_60s")
    if isinstance(short, bool) or isinstance(longer, bool):
        return False
    if not isinstance(short, (int, float)) or not isinstance(longer, (int, float)):
        return False
    if bool(book.get("absorption")):
        return False
    if side == "BUY":
        return short > 0 and longer > 0
    return short < 0 and longer < 0


def range_dip(bars: list[dict[str, Any]] | None) -> float | None:
    """Twice the average candle range. Locked by the caller so a fast hour cannot widen it."""
    if not bars:
        return None
    sample = list(bars[-15:-1]) if len(bars) > 15 else list(bars[-14:])
    ranges = []
    for bar in sample:
        try:
            ranges.append(abs(_num(bar, "high") - _num(bar, "low")))
        except (KeyError, TypeError, ValueError):
            continue
    if len(ranges) < 5:
        return None
    average = sum(ranges) / len(ranges)
    if average <= 0:
        return None
    return average * 2.0


LADDER_PAIRS = {"XAUUSD", "WTI", "NAS100", "BTCUSD"}


def _untouched_swing(bars: list[dict[str, Any]], kind: str, banned: float | None) -> float | None:
    """The latest swing that later bars have not traded through. Yesterday is not this."""
    closed = _closed(bars)
    if len(closed) < 20:
        return None
    points = [point for point in swings(closed) if point.get("kind") == kind]
    for point in reversed(points):
        price = float(point["price"])
        if banned is not None and abs(price - float(banned)) <= max(abs(price) * 1e-4, 1e-8):
            continue
        later = closed[int(point["index"]) + 1 :]
        if kind == "HIGH" and any(_num(bar, "high") > price + 1e-9 for bar in later):
            continue
        if kind == "LOW" and any(_num(bar, "low") < price - 1e-9 for bar in later):
            continue
        return round(price, 5)
    return None


def _fill_chart_extreme(book: dict[str, Any] | None, bars: list[dict[str, Any]], symbol: str = "") -> None:
    """A file unfinished price stays unless it is yesterday. A swing is not used."""
    del bars, symbol
    if not isinstance(book, dict):
        return
    y_high = _price_field(book, "yesterday_high")
    y_low = _price_field(book, "yesterday_low")
    high = _price_field(book, "unfinished_high")
    low = _price_field(book, "unfinished_low")
    if high is not None and y_high is not None and abs(high - y_high) <= max(abs(high) * 1e-4, 1e-8):
        book["unfinished_high"] = None
        book["unfinished_was_yesterday"] = True
    if low is not None and y_low is not None and abs(low - y_low) <= max(abs(low) * 1e-4, 1e-8):
        book["unfinished_low"] = None
        book["unfinished_was_yesterday"] = True


def chart_unfinished(book: dict[str, Any] | None, bars: list[dict[str, Any]]) -> tuple[float | None, float | None]:
    """The unfinished lines for every chart. Sierra writes them into the MBO file. A swing is not used."""
    del bars
    book = book if isinstance(book, dict) else {}
    return _price_field(book, "unfinished_high"), _price_field(book, "unfinished_low")


def _basis_shift(book: dict[str, Any], symbol: str, bid: float, ask: float) -> float | None:
    """The live futures-to-CFD gap. A gap wider than the pair's cap is not a price."""
    last = book.get("last")
    if isinstance(last, bool) or not isinstance(last, (int, float)) or float(last) <= 0:
        return None
    shift = ((float(bid) + float(ask)) / 2.0) - float(last)
    if abs(shift) > float(MAX_BASIS.get(symbol, 0.0) or 0.0):
        return None
    return shift


def place_marks(book: dict[str, Any] | None, symbol: str, bid: float | None, ask: float | None) -> None:
    """Shift the Sierra unfinished high and low onto the CFD. Every pair. The stack stays on the ladder pairs."""
    if not isinstance(book, dict):
        return
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        book["stack"] = None
        book["unfinished_high"] = None
        book["unfinished_low"] = None
        return
    shift = _basis_shift(book, symbol, float(bid), float(ask))
    if shift is None:
        had = False
        for name in ("unfinished_high", "unfinished_low"):
            value = book.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) > 0:
                had = True
            book[name] = None
        book["stack"] = None
        if had:
            book["unfinished_basis"] = True
        return
    stack = book.get("stack") if isinstance(book.get("stack"), dict) else None
    if symbol in LADDER_PAIRS and stack and isinstance(stack.get("price"), (int, float)) and not isinstance(stack.get("price"), bool):
        stack["price"] = round(float(stack["price"]) + shift, 5)
        book["stack"] = stack
    else:
        book["stack"] = None
    for name in ("unfinished_high", "unfinished_low"):
        value = book.get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or float(value) <= 0:
            book[name] = None
        else:
            book[name] = round(float(value) + shift, 5)


def stack_line(symbol: str, side: str, stack: dict[str, Any] | None) -> str:
    """A check on a row that is already a trade. Not a button and not a new signal."""
    if symbol not in LADDER_PAIRS or side not in {"BUY", "SELL"} or not isinstance(stack, dict):
        return ""
    try:
        price = float(stack.get("price"))
    except (TypeError, ValueError):
        return ""
    if price <= 0:
        return ""
    book_side = str(stack.get("side") or "")
    stands = (side == "BUY" and book_side == "bid") or (side == "SELL" and book_side == "ask")
    if not stands:
        return "Stack " + str(price) + ". It is the other way, so this row does not stand."
    if symbol == "NAS100":
        stop = price - 20.0 if side == "BUY" else price + 20.0
        return "Stack " + str(price) + ". This row stands. The stop is 20 points beyond it, at " + str(stop) + "."
    return "Stack " + str(price) + ". This row stands. The stop is just beyond the stack."


def _open_guide(
    *,
    side: str,
    entry: float,
    stop: float | None,
    bid: float | None,
    ask: float | None,
    targets: list[float],
    book: dict[str, Any] | None,
    symbol: str,
) -> dict[str, Any]:
    """Words for an open ticket. No stop means there is no R and the stop is not the exit."""
    prices = []
    for price in targets:
        try:
            prices.append(float(price))
        except (TypeError, ValueError):
            continue
    if side == "BUY":
        prices = sorted(price for price in prices if price > 0)
    else:
        prices = sorted((price for price in prices if price > 0), reverse=True)
    protective = _stop_holds(side, stop, entry, bid, ask)
    risk = abs(entry - float(stop)) if protective else 0.0
    mark = None
    if side == "BUY" and isinstance(bid, (int, float)) and not isinstance(bid, bool):
        mark = float(bid)
    elif side == "SELL" and isinstance(ask, (int, float)) and not isinstance(ask, bool):
        mark = float(ask)
    under = mark is not None and ((side == "BUY" and mark < entry) or (side == "SELL" and mark > entry))
    place = "The price is under the entry." if under else "The price is not at the target yet."
    aim = prices[0] if prices else None
    named = f"The target is {round(aim, 5)}." if aim is not None else "No target is on the ticket."
    if side not in {"BUY", "SELL"} or entry <= 0:
        return {"line": "No stop is on the ticket. " + named, "bank": False, "take_profit": None, "risk": None, "stop": None}
    if not protective:
        return {"line": f"No stop is on the ticket. {named} {place}", "bank": False, "take_profit": None, "risk": None, "stop": None}
    if mark is None or aim is None:
        return {"line": f"{named} The stop is still the exit.", "bank": False, "take_profit": None, "risk": risk, "stop": None}
    traveled = (mark - entry) if side == "BUY" else (entry - mark)
    if traveled < 0:
        traveled = 0.0
    band = _band(symbol) if symbol else 0.0
    passed = [price for price in prices if (mark >= price if side == "BUY" else mark <= price)]
    remaining = [price for price in prices if price not in passed]
    if not remaining and passed:
        return {
            "line": f"The last target {round(passed[-1], 5)} is reached.",
            "bank": False,
            "take_profit": None,
            "risk": risk or None,
        }
    aim = remaining[0]
    named = f"The target is {round(aim, 5)}."
    span = abs(aim - entry)
    if risk > 0 and span <= risk * 1.25:
        near = traveled >= span * 0.90
    elif band > 0:
        near = abs(mark - aim) <= band
    else:
        near = False
    view = book.get("depth_view") if isinstance(book, dict) else None
    if not isinstance(view, dict):
        view = depth_state(symbol, book, bid, ask)
    have = bool(view.get("have"))
    stance = _book_side(side, view) if have else ""
    thin = _path_thin(view, side, mark, aim) if have else False
    clocks_against = _both_against(side, book)
    at_price = near or bool(passed)
    result = {
        "line": "",
        "bank": False,
        "take_profit": None,
        "risk": risk or None,
        "stop": None,
        "book_view": {key: view.get(key) for key in ("have", "kind", "hit", "hit_price", "thick_bid", "thick_ask", "thick_bid_size", "thick_ask_size")},
    }
    if at_price and ((have and stance == "against") or (not have and clocks_against and near)):
        if have:
            result["line"] = "Bank. The book flipped against the trade at the target."
        else:
            result["line"] = "Bank. Both clocks are against the trade and the price is near the target."
        result["bank"] = True
        return result
    if passed and have and stance == "with" and thin and remaining:
        result["line"] = f"Hold the rest for {round(aim, 5)}. The path is thin."
        result["take_profit"] = aim
        return result
    if have and str(view.get("kind") or "") == "wall":
        result["line"] = f"The stop stays. {named} Orders are being hit and the size is still there."
        return result
    if have and str(view.get("kind") or "").startswith("flip") and not at_price:
        result["line"] = f"The stop stays. {named} The book flipped, and the target is not reached."
        return result
    if passed and remaining:
        result["line"] = f"The stop stays. The next target {round(aim, 5)} is not held."
        return result
    result["line"] = f"{place} {named} The stop is still the exit."
    return result


def _guide_targets(
    symbol: str,
    side: str,
    fill: float,
    ticket_target: float,
    signal_targets: list[float],
    book: dict[str, Any] | None,
) -> list[float]:
    """A manual target is the price. A far signal target is used only when the manual target is on it."""
    band = _band(symbol) if symbol else 0.0
    pool: list[float] = []
    for price in signal_targets:
        try:
            pool.append(float(price))
        except (TypeError, ValueError):
            continue
    if ticket_target > 0:
        matched = [price for price in pool if abs(price - ticket_target) <= max(band, 1e-9)]
        if not matched:
            return [ticket_target]
        anchor = matched[0]
        if side == "BUY":
            chosen = sorted(price for price in pool if price >= anchor - 1e-9)
        else:
            chosen = sorted((price for price in pool if price <= anchor + 1e-9), reverse=True)
        return chosen or [ticket_target]
    return []


def manage_decision(
    *,
    side: str,
    entry: float,
    stop: float | None,
    risk: float | None,
    bid: float,
    ask: float,
    targets: list[float],
    dip: float | None,
    book: dict[str, Any] | None,
    volume: float,
    symbol: str = "",
    magnet: float | None = None,
    magnet_open: bool = False,
) -> dict[str, Any]:
    """Words only, until Manage is on. The stop is not walked and a far target is not a hold."""
    prices = []
    for price in targets:
        try:
            prices.append(float(price))
        except (TypeError, ValueError):
            continue
    if risk is None or risk <= 0:
        if isinstance(stop, (int, float)) and not isinstance(stop, bool):
            gap = abs(entry - float(stop))
            if _stop_holds(side, stop, entry, bid, ask) and gap > 0:
                risk = gap
    decision = _open_guide(
        side=side,
        entry=entry,
        stop=float(stop) if isinstance(stop, (int, float)) and not isinstance(stop, bool) else None,
        bid=bid,
        ask=ask,
        targets=prices,
        book=book,
        symbol=symbol,
    )
    return {
        "stop": decision.get("stop"),
        "take_profit": decision.get("take_profit"),
        "bank": bool(decision.get("bank")),
        "line": decision.get("line") or "",
        "risk": decision.get("risk") if decision.get("risk") is not None else risk,
        "dip": dip,
        "book_view": decision.get("book_view") or {},
    }



def quiet_walk(symbol: str, bars: list[dict[str, Any]] | None, bid: Any, ask: Any, book: dict[str, Any] | None) -> str:
    """Price has travelled while nobody is hitting. Not a trade."""
    amount = float(EDGE.get(symbol, 0.0) or 0.0)
    if amount <= 0 or not isinstance(book, dict):
        return ""
    longer = book.get("delta_60s")
    if not isinstance(longer, (int, float)) or isinstance(longer, bool) or abs(float(longer)) >= 10:
        return ""
    short = book.get("delta_5s")
    if isinstance(short, (int, float)) and not isinstance(short, bool) and float(short) != 0:
        return ""
    try:
        price = (float(bid) + float(ask)) / 2.0
    except (TypeError, ValueError):
        return ""
    if price <= 0:
        return ""
    lows: list[float] = []
    highs: list[float] = []
    for bar in (bars or [])[-90:]:
        if not isinstance(bar, dict):
            continue
        try:
            lows.append(float(bar["low"]))
            highs.append(float(bar["high"]))
        except (TypeError, ValueError, KeyError):
            continue
    if not lows or not highs:
        return ""
    up = price - min(lows)
    down = max(highs) - price
    seen = book.get("ts_records")
    used = book.get("ts_used")
    if isinstance(seen, (int, float)) and not isinstance(seen, bool) and int(seen) <= 0:
        why = "Time and sales is empty."
    elif isinstance(seen, (int, float)) and not isinstance(seen, bool) and isinstance(used, (int, float)) and not isinstance(used, bool) and int(used) <= 0:
        why = "Trades are in the file. None were counted."
    elif abs(float(longer)) < 1e-9:
        why = "Both clocks are 0."
    else:
        why = "The book is quiet."
    if up >= amount and up > down:
        return f"Walked up {up:.10g}. {why}"
    if down >= amount and down > up:
        return f"Walked down {down:.10g}. {why}"
    return ""


def _band(symbol: str, pips: float = 5.0) -> float:
    """Five pips is close enough to bank. The step is the pair's own pip."""
    return float(PIP.get(symbol, 0.0)) * pips


def late_room(entry: float, stop: float, spread: float) -> float:
    """A quarter of this trade's stop. Never smaller than the spread."""
    risk = abs(float(entry) - float(stop))
    room = risk * 0.25
    floor = abs(float(spread or 0.0))
    if room < floor:
        room = floor
    return room


def live_pays(side: str, live: float, stop: float, target: float, floor: float = 1.5) -> bool:
    """True when this target still pays from the live price back to the original stop."""
    try:
        live_f = float(live)
        stop_f = float(stop)
        target_f = float(target)
    except (TypeError, ValueError):
        return False
    if side == "BUY" and stop_f < live_f < target_f:
        risk = live_f - stop_f
    elif side == "SELL" and target_f < live_f < stop_f:
        risk = stop_f - live_f
    else:
        return False
    return risk > 0 and abs(target_f - live_f) / risk + 1e-9 >= floor


def either_pays(side: str, live: float, stop: float, targets: list[float], floor: float = 1.5) -> bool:
    """The first target or the next one. A first target just under the floor does not block."""
    ahead: list[float] = []
    for raw in targets:
        try:
            price = float(raw)
        except (TypeError, ValueError):
            continue
        if side == "BUY" and price > float(live):
            ahead.append(price)
        elif side == "SELL" and 0 < price < float(live):
            ahead.append(price)
    if side == "BUY":
        ahead.sort()
    else:
        ahead.sort(reverse=True)
    return any(live_pays(side, live, stop, price, floor) for price in ahead[:2])


def _left_entry(side: str, entry: float, stop: float, bid: float | None, ask: float | None, spread: float) -> bool:
    """True once the live price has left the entry by more than a quarter of the stop."""
    live = bid if side == "BUY" else ask
    if not isinstance(live, (int, float)) or isinstance(live, bool) or float(live) <= 0:
        return False
    return abs(float(live) - float(entry)) > late_room(entry, stop, spread)


def _price_field(book: dict[str, Any] | None, name: str) -> float | None:
    value = (book or {}).get(name)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number <= 0:
        return None
    return number


def _value_area(
    book: dict[str, Any] | None,
    bid: float | None = None,
    symbol: str = "",
) -> tuple[float, float, float] | None:
    """Session prices from Sierra. A number on the wrong scale is not a price."""
    val = _price_field(book, "val")
    poc = _price_field(book, "poc")
    vah = _price_field(book, "vah")
    if val is None or poc is None or vah is None or not (val <= poc <= vah) or vah <= val:
        return None
    if isinstance(book, dict) and book.get("value_on_quote") is True:
        return val, poc, vah
    if isinstance(bid, (int, float)) and not isinstance(bid, bool):
        limit = float(MAX_BASIS.get(symbol, 0.0) or 0.0)
        if limit and abs(float(poc) - float(bid)) > limit:
            return None
    return val, poc, vah


def _use_value_target(row: dict[str, Any], area: tuple[float, float, float] | None) -> None:
    """The other side of value is the first target only when it is closer than the next old level."""
    if area is None or not row.get("side") or row.get("entry") is None or row.get("stop") is None or row.get("book_scalp"):
        return
    val, _poc, vah = area
    side = str(row["side"])
    entry = float(row["entry"])
    risk = abs(entry - float(row["stop"]))
    other = vah if side == "BUY" else val
    if side == "BUY" and other <= entry:
        return
    if side == "SELL" and other >= entry:
        return
    if risk > 0 and abs(other - entry) <= risk:
        return
    targets = [float(price) for price in (row.get("targets") or [])]
    if not targets and row.get("target") is not None:
        targets = [float(row["target"])]
    other = round(other, 5)
    if targets:
        first = targets[0]
        closer = (other < first) if side == "BUY" else (other > first)
        if not closer:
            return
        targets = [other] + [price for price in targets if abs(price - other) > 1e-6]
    else:
        targets = [other]
    row["targets"] = [round(price, 5) for price in targets[:4]]
    row["target"] = row["targets"][0]
    if risk > 0:
        row["r"] = round(abs(float(row["target"]) - entry) / risk, 2)


def _say(row: dict[str, Any], text: str) -> None:
    note = str(row.get("note") or "").strip()
    if text not in note:
        row["note"] = (note + " " + text).strip()


def _book_agrees(side: str, book: dict[str, Any] | None) -> bool | None:
    """Both clocks, and the 60-second number has to be more than noise."""
    def signed(name: str) -> float | None:
        value = (book or {}).get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    short = signed("delta_5s")
    longer = signed("delta_60s")
    if short is None or longer is None:
        return None
    if abs(longer) < 10:
        return False
    if side == "BUY":
        return short > 0 and longer > 0
    return short < 0 and longer < 0


def _gate(rows: list[dict[str, Any]], book: dict[str, Any] | None) -> None:
    """One side. The middle of value does not send. The book has to agree."""
    area = _value_area(book)
    primary = None
    for chart in ("INTRADAY", "SWING", "ICEBERG"):
        found = next((row for row in rows if row.get("chart") == chart and row.get("side")), None)
        if found is not None:
            primary = str(found["side"])
            break
    for row in rows:
        if not row.get("side") or row.get("entry") is None:
            continue
        if area is None:
            _say(row, "Value area is not in the Sierra file yet.")
        else:
            val, _poc, vah = area
            close = float(row["entry"])
            band = (vah - val) * 0.10
            if (val + band) < close < (vah - band):
                _say(row, "Price is in the middle of the value area.")
        if primary and str(row["side"]) != primary:
            if row.get("tradeable"):
                _silence(row, "The other side is also on the page.")
            else:
                _say(row, "The other side is also on the page.")
        if bool((book or {}).get("absorption")):
            _say(row, "Absorption is on.")
        agreed = _book_agrees(str(row["side"]), book)
        if agreed is None:
            _say(row, "No 5-second and 60-second book.")
        elif not agreed:
            longer = (book or {}).get("delta_60s")
            if isinstance(longer, (int, float)) and not isinstance(longer, bool) and abs(float(longer)) < 10:
                _say(row, f"The 60-second book is only {longer}.")
            else:
                _say(row, "The book does not agree with this side.")


def _held_scalp(rows: list[dict[str, Any]], bid: float | None, ask: float | None) -> None:
    """A kept scalp is not a live wall. The prices stay until the target or the stop. The button does not."""
    for row in rows:
        if str(row.get("chart") or "") != "SCALP" or row.get("entry") is None:
            continue
        side = str(row.get("side") or "")
        mark = bid if side == "SELL" else ask
        if not isinstance(mark, (int, float)) or isinstance(mark, bool) or float(mark) <= 0:
            continue
        try:
            entry = float(row["entry"])
            risk = abs(entry - float(row.get("stop") or entry))
        except (TypeError, ValueError):
            continue
        if risk <= 0 or abs(float(mark) - entry) <= risk:
            continue
        row["button"] = False
        row["tradeable"] = False
        row["auto_order"] = False
        row["state"] = "SHOWN"
        line = "The wall is not at this price. The row stays until the target or the stop."
        note = str(row.get("note") or "")
        if line not in note:
            row["note"] = (note + " " + line).strip()


def _score_series(bars_by_chart: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Every loaded chart. A target printed on the hour is not missed because the minute is short."""
    series: list[dict[str, Any]] = []
    for name in ("M1", "M5", "M15", "M30", "H1", "H4", "D1"):
        series.extend(bars_by_chart.get(name) or [])
    return series


def _retain(symbol: str, rows: list[dict[str, Any]], bars_by_chart: dict[str, list[dict[str, Any]]]) -> None:
    """Keep a priced signal until its stop or its target. An opposite signal stays visible beside it."""
    state = _load_state()
    active: dict[str, dict[str, Any]] = state.setdefault("active", {})
    changed = False
    for row in rows:
        chart = str(row.get("chart"))
        if chart == "INTERDAY":
            continue
        key = symbol + "|" + chart
        held = active.get(key)
        if chart == "SCALP" and symbol == "XAUUSD" and held and not held.get("book_scalp"):
            # gold wall scalp only. A point-of-control scalp is not kept.
            active.pop(key, None)
            changed = True
            held = None
        if chart == "SWING":
            if held:
                active.pop(key, None)
                changed = True
            continue
        fresh = dict(row) if row.get("side") and row.get("entry") is not None and row.get("tradeable") else None
        if held and held.get("reason") in MANUAL and held.get("entry") is not None:
            result, _be, mfe, _when_hit = _score_path(held, _score_series(bars_by_chart) or _bars_for(held, bars_by_chart), float(BE_MOVE.get(symbol, 0.0)), symbol)
            if result not in ("WIN", "LOSS", "BOTH"):
                if fresh and fresh.get("side") != held.get("side"):
                    clean = {k: v for k, v in fresh.items() if k != "opposite"}
                    previous = held.get("opposite") if isinstance(held.get("opposite"), dict) else None
                    same = (
                        isinstance(previous, dict)
                        and previous.get("side") == clean.get("side")
                        and previous.get("entry") == clean.get("entry")
                        and str(previous.get("time")) == str(clean.get("time"))
                    )
                    if not same:
                        held["opposite"] = clean
                        changed = True
                stored = held.get("opposite") if isinstance(held.get("opposite"), dict) else None
                if stored and stored.get("side") != held.get("side") and stored.get("entry") is not None:
                    opp_result, _, opp_mfe, _opp_when = _score_path(
                        stored, _score_series(bars_by_chart) or _bars_for(stored, bars_by_chart), float(BE_MOVE.get(symbol, 0.0)), symbol
                    )
                    if opp_result in ("WIN", "LOSS", "BOTH"):
                        held.pop("opposite", None)
                        changed = True
                    else:
                        stored["mfe"] = opp_mfe
                elif stored:
                    held.pop("opposite", None)
                    changed = True
                if str(held.get("reason") or "") == "PUSH":
                    prices = [float(price) for price in (held.get("targets") or []) if price is not None]
                    if len(prices) > 1:
                        first = prices[0]
                        band = _band(symbol)
                        for bar in _bars_for(held, bars_by_chart):
                            if _time(bar) < str(held.get("time") or ""):
                                continue
                            hit = (
                                _num(bar, "high") >= first - band
                                if held.get("side") == "BUY"
                                else _num(bar, "low") <= first + band
                            )
                            if hit:
                                held["tradeable"] = False
                                changed = True
                                break
                row.clear()
                row.update(held)
                row["mfe"] = mfe
                row["tradeable"] = bool(held.get("tradeable")) and float(held.get("r") or 0) >= TRADE_R
                row["state"] = "READY" if row["tradeable"] else "SHOWN"
                row["decision"] = held.get("decision") or "HELD"
                continue
            active.pop(key, None)
            changed = True
        if row.get("reason") in MANUAL and row.get("entry") is not None and row.get("tradeable"):
            active[key] = {**row, "symbol": symbol}
            changed = True
        elif held:
            active.pop(key, None)
            changed = True
    if changed:
        _save_state(state)


def liquidity(levels: dict[str, Any], bars_by_chart: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Pools the candles can prove. Not the resting book."""
    pools: list[dict[str, Any]] = []
    names = [str(level.get("name")) for level in levels.get("levels") or []]
    current = str(levels.get("current") or "")
    previous = ""
    order = ["ASIA", "LONDON", "NEW_YORK", "LATE"]
    if current in order:
        index = order.index(current)
        previous = order[index - 1] if index else "YESTERDAY"
    for level in levels.get("levels") or []:
        name = str(level.get("name"))
        label = "PREVIOUS " + name if name == previous else name
        high = float(level["high"])
        low = float(level["low"])
        pools.append({
            "name": label,
            "price": (high + low) / 2.0,
            "high": high,
            "low": low,
            "kind": "RANGE",
        })
    for chart, count in (("M15", 6), ("H1", 4), ("H4", 4), ("D1", 2)):
        bars = bars_by_chart.get(chart) or []
        if len(bars) < 20:
            continue
        closed = bars[:-1]
        points = swings(closed)
        highs = [point for point in points if point["kind"] == "HIGH"][-count:]
        lows = [point for point in points if point["kind"] == "LOW"][-count:]
        for point in highs + lows:
            bar = closed[int(point["index"])]
            pools.append({
                "name": chart + " SWING " + point["kind"],
                "price": float(point["price"]),
                "high": _num(bar, "high"),
                "low": _num(bar, "low"),
                "kind": point["kind"],
                "time": point.get("time"),
            })
    return pools


def m5_bands(symbol: str, bars_by_chart: dict[str, list[dict[str, Any]]], bid: float | None) -> list[dict[str, Any]]:
    """The nearest 5-minute swing, and only when the 15-minute one is far. Not a trade."""
    edge = float(EDGE.get(symbol, 0.0) or 0.0)
    try:
        mark = float(bid)
    except (TypeError, ValueError):
        return []
    if mark <= 0 or edge <= 0:
        return []
    m5 = bars_by_chart.get("M5") or _fold_minutes(bars_by_chart.get("M1") or [], 5)
    _points5, highs5, lows5 = _ends(m5)
    _points15, highs15, lows15 = _ends(bars_by_chart.get("M15") or [])
    found: list[dict[str, Any]] = []
    for kind, near, far in (("HIGH", highs5, highs15), ("LOW", lows5, lows15)):
        if not near:
            continue
        point = min(near, key=lambda item: abs(float(item["price"]) - mark))
        if far:
            other = min(far, key=lambda item: abs(float(item["price"]) - mark))
            if abs(float(other["price"]) - mark) <= edge:
                continue
        price = float(point["price"])
        found.append({
            "name": "M5 SWING " + kind,
            "price": price,
            "high": price,
            "low": price,
            "kind": kind,
            "time": point.get("time"),
        })
    return found


def _fold_minutes(bars: list[dict[str, Any]], minutes: int) -> list[dict[str, Any]]:
    """Build closed bars from 1-minute candles. A short bucket is left out."""
    groups: dict[int, list[dict[str, Any]]] = {}
    for bar in bars[:-1] if len(bars) > 1 else []:
        stamp = _time(bar)
        try:
            when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            key = int(when.timestamp()) // (minutes * 60) * (minutes * 60)
        except (TypeError, ValueError):
            continue
        groups.setdefault(key, []).append(bar)
    folded = []
    for key in sorted(groups):
        group = groups[key]
        if len(group) < minutes:
            continue
        folded.append({
            "open": _num(group[0], "open"),
            "high": max(_num(bar, "high") for bar in group),
            "low": min(_num(bar, "low") for bar in group),
            "close": _num(group[-1], "close"),
            "time": _time(group[0]),
        })
    return folded


def reaction(bars: list[dict[str, Any]], pools: list[dict[str, Any]]) -> dict[str, Any]:
    """A wick through a pool that closes back inside is taken. The next pool is only a target."""
    closed = bars[:-1] if len(bars) > 1 else []
    if not closed or not pools:
        return {"taken": None, "next": None}
    last = closed[-1]
    close = _num(last, "close")
    taken = None
    for pool in pools:
        price = float(pool["price"])
        if pool["kind"] == "HIGH" and _num(last, "high") > price and close < price:
            if taken is None or abs(price - close) < abs(float(taken["price"]) - close):
                taken = pool
        if pool["kind"] == "LOW" and _num(last, "low") < price and close > price:
            if taken is None or abs(price - close) < abs(float(taken["price"]) - close):
                taken = pool
    nxt = None
    if taken and taken["kind"] == "HIGH":
        below = [pool for pool in pools if float(pool["price"]) < close]
        nxt = max(below, key=lambda pool: float(pool["price"])) if below else None
    elif taken and taken["kind"] == "LOW":
        above = [pool for pool in pools if float(pool["price"]) > close]
        nxt = min(above, key=lambda pool: float(pool["price"])) if above else None
    return {"taken": taken, "next": nxt}


def _load_state() -> dict[str, Any]:
    try:
        state = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        state = {}
    state.setdefault("if_open", {})
    state.setdefault("taken_open", {})
    state.setdefault("if_taken", {})
    state.setdefault("taken", {})
    state.setdefault("active", {})
    state.setdefault("alignment", {})
    return state


def _save_state(state: dict[str, Any]) -> None:
    STATE.write_text(json.dumps(state), encoding="utf-8")


LIVE_LOG = Path("signal_live.jsonl")
_LIVE_SEEN: set[str] = set()
_RECEIPT: dict[str, dict[str, Any]] = {}


def remember_receipt(symbol: str, ticket: Any, lot: Any, order: Any) -> None:
    """The broker answer, kept a few seconds so the signal line can carry the ticket and the lot."""
    try:
        number = int(ticket or 0)
    except (TypeError, ValueError):
        number = 0
    if number <= 0:
        return
    _RECEIPT[str(symbol or "").upper()] = {
        "ticket": number,
        "lot": lot,
        "order": order,
        "at": datetime.now(timezone.utc).timestamp(),
    }


def take_receipt(symbol: str) -> dict[str, Any]:
    row = _RECEIPT.pop(str(symbol or "").upper(), None)
    if not isinstance(row, dict):
        return {}
    try:
        age = datetime.now(timezone.utc).timestamp() - float(row.get("at") or 0)
    except (TypeError, ValueError):
        return {}
    if age > 20:
        return {}
    return row


def note_live(row: dict[str, Any]) -> None:
    """One real broker event. A shown row is not written. The same ticket and event are not written twice."""
    if not isinstance(row, dict):
        return
    event = str(row.get("event") or "SENT")
    ticket = str(row.get("ticket") or "")
    if event == "SENT" and ticket not in {"", "0", "None"}:
        key = "SENT|" + ticket
    else:
        key = "|".join(
            [
                event,
                ticket,
                str(row.get("symbol") or ""),
                str(row.get("chart") or ""),
                str(row.get("side") or ""),
                str(row.get("entry") or ""),
                str(row.get("stop") or ""),
            ]
        )
    if key in _LIVE_SEEN:
        return
    line = dict(row)
    line["event"] = event
    line.setdefault("at", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
    try:
        with LIVE_LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, default=str) + "\n")
    except OSError as exc:
        raise OSError("The send line was not written. " + str(exc)) from exc
    _LIVE_SEEN.add(key)
    if len(_LIVE_SEEN) > 4000:
        _LIVE_SEEN.clear()
        _LIVE_SEEN.add(key)


def note_placed(row: dict[str, Any]) -> None:
    """A real send. who is manual when a person clicked, machine when Zeus sent it."""
    who = str(row.get("who") or "")
    if who not in {"manual", "machine"}:
        return
    symbol = str(row.get("symbol") or "").upper()
    receipt = take_receipt(symbol)
    ticket = row.get("ticket") or receipt.get("ticket")
    lot = row.get("lot")
    if lot in (None, ""):
        lot = receipt.get("lot")
    order = row.get("order") or receipt.get("order")
    text = str(order or "").upper()
    if "LIMIT" in text:
        order = "LIMIT"
    elif "MARKET" in text:
        order = "MARKET"
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    chart = row.get("chart")
    note = str(row.get("note") or "")
    market = row.get("market") or row.get("trend") or ""
    trend = row.get("trend") or row.get("market") or ""
    original_stop = row.get("original_stop") if row.get("original_stop") is not None else row.get("stop")
    targets = list(row.get("targets") or [])
    if not targets and row.get("target") not in (None, ""):
        targets = [row.get("target")]
    when = str(row.get("time") or "").strip() or now
    from zeus3.v19.desk_rules import _ticket_owner

    owner = _ticket_owner({"owner": row.get("owner"), "note": note, "chart": chart, "who": who})
    try:
        ticket_id = int(ticket or 0)
    except (TypeError, ValueError):
        ticket_id = 0
    sent = {
        "event": "SENT",
        "who": who,
        "symbol": symbol,
        "chart": chart,
        "side": row.get("side"),
        "entry": row.get("entry"),
        "stop": row.get("stop"),
        "target": row.get("target"),
        "targets": targets,
        "reason": row.get("reason"),
        "market": market,
        "trend": trend,
        "time": when,
        "owner": owner,
        "original_stop": original_stop,
        "r": row.get("r"),
        "ticket": ticket_id,
        "lot": lot,
        "order": order,
        "switch": row.get("switch"),
        "hit": row.get("hit"),
        "stop_kind": row.get("stop_kind"),
        "delta_5s": row.get("delta_5s"),
        "delta_60s": row.get("delta_60s"),
        "note": note,
        "auto": row.get("auto") is True,
        "book_play": str(row.get("book_play") or ""),
        "day_line": str(row.get("day_line") or ""),
    }
    if row.get("level") not in (None, ""):
        sent["level"] = row.get("level")
    if row.get("wick") not in (None, ""):
        sent["wick"] = row.get("wick")
    if row.get("zone") not in (None, ""):
        sent["zone"] = row.get("zone")
    try:
        from zeus3.v19.desk_rules import trade_context

        sent["context"] = trade_context({
            "side": row.get("side"),
            "market": market,
            "trend": trend,
            "session": row.get("session"),
            "book": row.get("book"),
            "conviction": row.get("conviction"),
            "book_line": row.get("book_line"),
        })
    except Exception:
        sent["context"] = {"trend": "", "alignment": "unknown", "session": "", "book": ""}
    if ticket_id <= 0:
        note_live(dict(sent, event="ZERO", why="The send came back with ticket 0. It was not stored."))
        try:
            from zeus3.v19.telegram_alert import announce

            announce({"text": "ZEUS ALERT. Ticket 0. " + symbol + " " + str(chart or "") + " was not stored."})
        except Exception:
            pass
        return
    note_live(sent)
    from zeus3.v19.desk_rules import remember_ticket

    try:
        remember_ticket(dict(sent, at=now))
    except OSError as exc:
        raise OSError("The send line was written. The row was not stored on the ticket. " + str(exc)) from exc


_CHECK_SEEN: set[str] = set()
_CHECK_EVENTS = {"SHOWN", "SIGNAL", "IF_TAKEN", "AUTO", "TAKEN", "SENT", "PLACED", "WIN", "LOSS", "BOTH", "DOM_SCALP", "DOM_DONE", "REFUSED", "LEVEL"}
_CHECK_DAYS = {"", "BALANCE", "TREND UP", "TREND DOWN"}


def _check_price(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def check_signal(row: dict[str, Any]) -> list[str]:
    """What is wrong with one logged signal. Empty means the line can be trusted."""
    if not isinstance(row, dict):
        return ["not a signal"]
    event = str(row.get("event") or "")
    if event not in _CHECK_EVENTS:
        return []
    problems: list[str] = []
    symbol = str(row.get("symbol") or "")
    if symbol not in PAIRS:
        problems.append("symbol")
    side = str(row.get("side") or "")
    if event != "REFUSED" and side not in {"BUY", "SELL"}:
        problems.append("side")
    entry = _check_price(row.get("entry"))
    stop = _check_price(row.get("stop"))
    target = _check_price(row.get("target"))
    if event != "REFUSED":
        if entry is None or entry <= 0:
            problems.append("entry")
        if stop is None or stop <= 0:
            problems.append("stop")
    if entry is not None and stop is not None and side == "BUY" and stop >= entry:
        problems.append("stop side")
    if entry is not None and stop is not None and side == "SELL" and stop <= entry:
        problems.append("stop side")
    if entry is not None and target is not None and side == "BUY" and target <= entry:
        problems.append("target side")
    if entry is not None and target is not None and side == "SELL" and target >= entry:
        problems.append("target side")
    if entry is not None and stop is not None and target is not None and entry != stop:
        risk = abs(entry - stop)
        reward = abs(target - entry)
        written = _check_price(row.get("r"))
        if written is not None and risk > 0:
            spread = _check_price(row.get("spread")) or 0.0
            raw = reward / risk
            net = (reward - spread) / risk
            if min(abs(written - raw), abs(written - net)) > 0.25:
                problems.append("r")
    if event == "DOM_SCALP" and symbol in DOM_RETIRED:
        problems.append("retired touch")
    if event == "DOM_SCALP" and symbol == "BTCUSD":
        if row.get("placement") != "front" or _check_price(row.get("wall")) is None or _check_price(row.get("wall_size")) is None:
            problems.append("not a front limit")
        if row.get("button") or row.get("tradeable"):
            problems.append("sent")
    if event == "DOM_DONE" and str(row.get("result") or "") not in {"target", "stop", "both", "expired", "cancelled", "missed"}:
        problems.append("result")
    if event == "REFUSED" and not str(row.get("why") or row.get("note") or "").strip():
        problems.append("why")
    if event == "LEVEL":
        level = str(row.get("level") or "")
        if level != "SL" and level != "LATE" and not (level.startswith("TP") and level[2:].isdigit() and int(level[2:]) >= 1):
            problems.append("level")
        if row.get("filled") is not False:
            problems.append("filled")
        if row.get("order") != "not sent":
            problems.append("order")
    if event in {"SHOWN", "SIGNAL", "IF_TAKEN", "AUTO"}:
        if "day" not in row or str(row.get("day") or "") not in _CHECK_DAYS:
            problems.append("day")
        if "spread" not in row:
            problems.append("spread")
        if not isinstance(row.get("depth_rows"), int) or isinstance(row.get("depth_rows"), bool):
            problems.append("depth")
        if "delta_5s" not in row or "delta_60s" not in row:
            problems.append("book clocks")
        if not isinstance(row.get("button"), bool):
            problems.append("button")
        if row.get("button") is False and not str(row.get("note") or row.get("why") or "").strip():
            problems.append("why")
        chart = str(row.get("chart") or "")
        if chart in {"SCALP", "DOM"} and row.get("depth_rows") == 0:
            problems.append("book")
    return problems


def _write_check(row: dict[str, Any], problems: list[str]) -> None:
    key = "|".join((
        str(row.get("event") or ""),
        str(row.get("symbol") or ""),
        str(row.get("chart") or ""),
        str(row.get("side") or ""),
        str(row.get("entry") or ""),
        str(row.get("stop") or ""),
        ",".join(problems),
    ))
    if key in _CHECK_SEEN:
        return
    _CHECK_SEEN.add(key)
    if len(_CHECK_SEEN) > 5000:
        _CHECK_SEEN.clear()
    line = {
        "event": "CHECK",
        "at": row.get("at") or row.get("opened") or row.get("closed") or "",
        "of": row.get("event"),
        "symbol": row.get("symbol"),
        "chart": row.get("chart"),
        "side": row.get("side"),
        "entry": row.get("entry"),
        "stop": row.get("stop"),
        "problems": problems,
    }
    with CHECK_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(line) + "\n")


def _append(row: dict[str, Any]) -> None:
    _write_log(LOG, row)


def _append_level(row: dict[str, Any]) -> None:
    """The live level log only. A shown signal, then each target or the stop. Not a fill."""
    _write_log(LEVEL_LOG, row)


def _write_log(path: Path, row: dict[str, Any]) -> None:
    try:
        problems = check_signal(row)
    except Exception:
        problems = []
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    if problems:
        try:
            _write_check(row, problems)
        except Exception:
            pass


def _empty_bucket() -> dict[str, int]:
    return {"wins": 0, "losses": 0, "expired": 0, "open": 0, "be_wins": 0, "be_scratches": 0, "be_losses": 0}


def _path_extremes(row: dict[str, Any], bars: list[dict[str, Any]]) -> dict[str, Any]:
    """How far a trade went before the stop or the first target. A print after the stop is not green."""
    later = _bars_from_fill(row, bars)
    try:
        entry = float(row["entry"])
        stop = float(row.get("stop") if row.get("stop") is not None else row.get("risk_stop"))
    except (TypeError, ValueError, KeyError):
        return {}
    risk = abs(entry - stop)
    buy = row.get("side") == "BUY"
    targets = [float(price) for price in (row.get("targets") or []) if price is not None]
    try:
        target = targets[0] if targets else float(row["target"])
    except (TypeError, ValueError, KeyError):
        target = None
    peak = 0.0
    mfe = 0.0
    mae = 0.0
    dip = 0.0
    back = False
    stopped = False
    for bar in later:
        high = _num(bar, "high")
        low = _num(bar, "low")
        favorable = (high - entry) if buy else (entry - low)
        adverse = (entry - low) if buy else (high - entry)
        worst = (low - entry) if buy else (entry - high)
        hit_stop = low <= stop if buy else high >= stop
        hit_target = False
        if target is not None:
            hit_target = high >= target if buy else low <= target
        if hit_stop:
            mae = max(mae, adverse)
            stopped = True
            break
        if peak > 0:
            dip = max(dip, peak - worst)
            if worst <= 0:
                back = True
        mfe = max(mfe, favorable)
        mae = max(mae, adverse)
        peak = max(peak, favorable)
        if hit_target:
            break
    if not stopped:
        mfe = max(mfe, float(row.get("mfe") or 0.0))
        mae = max(mae, float(row.get("mae") or 0.0))
        dip = max(dip, float(row.get("dip") or 0.0))
        back = back or bool(row.get("back_to_entry"))
    def as_r(move: float) -> float | None:
        if risk <= 0:
            return None
        return round(move / risk, 3)

    return {
        "mfe": round(mfe, 5),
        "mae": round(mae, 5),
        "dip": round(max(dip, 0.0), 5),
        "mfe_r": as_r(mfe),
        "mae_r": as_r(mae),
        "dip_r": as_r(max(dip, 0.0)),
        "back_to_entry": back,
        "reached_1r": bool(as_r(mfe) is not None and as_r(mfe) >= 1.0),
        "reached_2r": bool(as_r(mfe) is not None and as_r(mfe) >= 2.0),
        "through_half_r": bool(as_r(mae) is not None and as_r(mae) >= 0.5),
    }


def _track_dip(state: dict[str, Any], symbol: str, bid: float | None, ask: float | None) -> None:
    """The live price, so a dip is kept even if the old bars roll off the chart."""
    if not isinstance(bid, (int, float)) or isinstance(bid, bool):
        return
    if not isinstance(ask, (int, float)) or isinstance(ask, bool):
        return
    for row in (state.get("if_open") or {}).values():
        if str(row.get("symbol")) != symbol or row.get("entry") is None:
            continue
        try:
            entry = float(row["entry"])
        except (TypeError, ValueError):
            continue
        buy = row.get("side") == "BUY"
        favorable = (float(bid) - entry) if buy else (entry - float(ask))
        adverse = (entry - float(bid)) if buy else (float(ask) - entry)
        now_fav = favorable
        peak = float(row.get("peak") or 0.0)
        if peak > now_fav:
            row["dip"] = round(max(float(row.get("dip") or 0.0), peak - now_fav), 5)
            if now_fav <= 0:
                row["back_to_entry"] = True
        row["mfe"] = round(max(float(row.get("mfe") or 0.0), favorable), 5)
        row["mae"] = round(max(float(row.get("mae") or 0.0), adverse), 5)
        row["peak"] = round(max(peak, favorable), 5)


def _score_path(row: dict[str, Any], bars: list[dict[str, Any]], be_move: float, symbol: str = "") -> tuple[str, str, float, str]:
    """The first target is the winner. A bar that also hits the stop is both, not a win."""
    later = _bars_from_fill(row, bars)
    entry = float(row["entry"])
    stop = float(row["stop"])
    targets = [float(price) for price in (row.get("targets") or []) if price is not None]
    if str(row.get("reason") or "") == "PUSH" and len(targets) > 1:
        target = targets[-1]
    else:
        target = targets[0] if targets else float(row["target"])
    buy = row["side"] == "BUY"
    pad = _band(symbol)
    near = (target - pad) if buy else (target + pad)
    mfe = 0.0
    armed = False
    result = ""
    be_result = ""
    hit = ""
    for bar in later:
        favorable = (_num(bar, "high") - entry) if buy else (entry - _num(bar, "low"))
        mfe = max(mfe, favorable)
        hit_stop = _num(bar, "low") <= stop if buy else _num(bar, "high") >= stop
        hit_target = _num(bar, "high") >= near if buy else _num(bar, "low") <= near
        if hit_target and hit_stop:
            result = "BOTH"
            be_result = "BOTH"
            hit = _bar_clock(bar)
            break
        if hit_target:
            result = "WIN"
            be_result = be_result or "WIN"
            hit = _bar_clock(bar)
            break
        if hit_stop:
            result = "LOSS"
            if not armed:
                be_result = "LOSS"
            hit = _bar_clock(bar)
            break
        if not armed and favorable >= be_move:
            armed = True
        if armed:
            back = _num(bar, "low") <= entry if buy else _num(bar, "high") >= entry
            if back and favorable < abs(target - entry):
                be_result = "SCRATCH"
    return result, be_result, round(mfe, 5), hit


def _booked_r(result: str, planned: float | None) -> float | None:
    """The exit R only. A trade that touches 1R and then hits the stop is -1R. The touch is the MFE, not the result."""
    if result == "WIN" and planned is not None:
        return planned
    if result in {"LOSS", "BOTH"}:
        return -1.0
    return None


def _apply(bucket: dict[str, int], result: str, be_result: str) -> None:
    bucket["open"] = max(0, int(bucket.get("open") or 0) - 1)
    if result == "WIN":
        bucket["wins"] = int(bucket.get("wins") or 0) + 1
    elif result == "LOSS":
        bucket["losses"] = int(bucket.get("losses") or 0) + 1
    elif result == "EXPIRED":
        bucket["expired"] = int(bucket.get("expired") or 0) + 1
    if be_result == "WIN":
        bucket["be_wins"] = int(bucket.get("be_wins") or 0) + 1
    elif be_result == "SCRATCH":
        bucket["be_scratches"] = int(bucket.get("be_scratches") or 0) + 1
    elif be_result == "LOSS":
        bucket["be_losses"] = int(bucket.get("be_losses") or 0) + 1


def _finish(state: dict[str, Any], store: str, summary_name: str, bars_by_chart: dict[str, list[dict[str, Any]]], symbol: str, now: str) -> None:
    summary: dict[str, dict[str, int]] = state.setdefault(summary_name, {})
    open_rows: dict[str, dict[str, Any]] = state.setdefault(store, {})
    done = []
    for key, row in open_rows.items():
        if str(row.get("symbol")) != symbol:
            continue
        result, be_result, mfe, hit = _score_path(row, _bars_for(row, bars_by_chart), float(BE_MOVE.get(symbol, 0.0)), symbol)
        for plan in (state.get("bank_open") or {}).values():
            if plan.get("banked"):
                continue
            if str(plan.get("symbol")) != symbol or plan.get("side") != row.get("side"):
                continue
            try:
                if abs(float(plan.get("entry")) - float(row.get("entry"))) > 1e-6:
                    continue
            except (TypeError, ValueError):
                continue
            plan["mfe"] = mfe
        for plan in (state.get("scan_open") or {}).values():
            if plan.get("done"):
                continue
            if str(plan.get("symbol")) != symbol or plan.get("side") != row.get("side"):
                continue
            try:
                if abs(float(plan.get("entry")) - float(row.get("entry"))) > 1e-6:
                    continue
            except (TypeError, ValueError):
                continue
            plan["mfe"] = mfe
        if not result:
            row["mfe"] = mfe
            continue
        if summary_name != "taken":
            done.append(key)
            continue
        chart = str(row.get("chart"))
        bucket = summary.setdefault(chart, _empty_bucket())
        _apply(bucket, result, be_result)
        vote = str(row.get("next_vote") or "NONE")
        if vote not in ("WITH", "AGAINST"):
            vote = "NONE"
        align = state.setdefault("alignment", {}).setdefault(vote, _empty_bucket())
        if result == "WIN":
            align["wins"] = int(align.get("wins") or 0) + 1
        elif result == "LOSS":
            align["losses"] = int(align.get("losses") or 0) + 1
        market = str(row.get("market") or "").strip() or "not read"
        extremes = _path_extremes(row, _bars_for(row, bars_by_chart))
        try:
            planned_r = float(row.get("r"))
        except (TypeError, ValueError):
            planned_r = None
        reached = bool(extremes.get("reached_1r"))
        booked_r = _booked_r(result, planned_r)
        _append({
            "event": result, "book": summary_name, "symbol": symbol, "at": hit or now,
            "chart": chart, "reason": row.get("reason"), "side": row.get("side"),
            "entry": row.get("entry"), "stop": row.get("stop"), "target": row.get("target"),
            "targets": row.get("targets"), "r": row.get("r"), "be": be_result, "mfe": extremes.get("mfe", mfe),
            "mae": extremes.get("mae"), "dip": extremes.get("dip"),
            "mfe_r": extremes.get("mfe_r"), "mae_r": extremes.get("mae_r"), "dip_r": extremes.get("dip_r"),
            "back_to_entry": extremes.get("back_to_entry"),
            "reached_1r": reached, "reached_2r": extremes.get("reached_2r"),
            "through_half_r": extremes.get("through_half_r"),
            "booked_r": booked_r,
            "market": market, "next_vote": vote,
            **(row.get("book_last") if isinstance(row.get("book_last"), dict) else {}),
        })
        done.append(key)
    for key in done:
        open_rows.pop(key, None)


def _note_manage(
    state: dict[str, Any],
    symbol: str,
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
    now: str,
) -> None:
    """One research line when an open row changes from hold, to break-even, to bank, or to hold the rest."""
    if not isinstance(bid, (int, float)) or isinstance(bid, bool):
        return
    if not isinstance(ask, (int, float)) or isinstance(ask, bool):
        return
    for row in (state.get("if_open") or {}).values():
        if str(row.get("symbol")) != symbol or row.get("entry") is None:
            continue
        try:
            entry = float(row["entry"])
            stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        except (TypeError, ValueError):
            continue
        targets = []
        for price in row.get("targets") or []:
            try:
                targets.append(float(price))
            except (TypeError, ValueError):
                continue
        if not targets and row.get("target") is not None:
            try:
                targets = [float(row["target"])]
            except (TypeError, ValueError):
                targets = []
        decision = _open_guide(
            side=str(row.get("side") or ""),
            entry=entry,
            stop=stop,
            bid=float(bid),
            ask=float(ask),
            targets=targets,
            book=book,
            symbol=symbol,
        )
        line = str(decision.get("line") or "")
        if not line or line == row.get("manage_line"):
            continue
        row["manage_line"] = line
        _append({
            "event": "MANAGE",
            "book": "if_taken",
            "symbol": symbol,
            "at": now,
            "chart": row.get("chart"),
            "side": row.get("side"),
            "entry": row.get("entry"),
            "stop": stop,
            "line": line,
        })


def _bitcoin_block(title: str, rows: list[tuple[str, str]]) -> None:
    lines = [title]
    for name, value in rows:
        lines.append(f"{name} {value}")
    lines.append("")
    with BITCOIN_LOG.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def bitcoin_scalp(
    state: dict[str, Any],
    symbol: str,
    bars_by_chart: dict[str, list[dict[str, Any]]],
    book: dict[str, Any] | None,
    now: str,
) -> None:
    """Weekend Bitcoin, on paper. One line when the minute closes. Nothing is sent."""
    if symbol != "BTCUSD":
        return
    minute = str(now or "")[:16]
    seen = state.setdefault("bitcoin_seen", {})

    def note(why: str) -> None:
        key = minute + "|CHECK"
        if not minute or key in seen:
            return
        seen[key] = now
        _bitcoin_block("CHECK", [("time", now), ("why", why), ("sent", "no")])

    if not isinstance(book, dict):
        note("No 60-second book on this minute. Not a trade.")
        return
    delta = book.get("delta_60s")
    if not isinstance(delta, (int, float)) or isinstance(delta, bool):
        note("No 60-second book on this minute. Not a trade.")
        return
    try:
        bid = float(book.get("futures_bid") if book.get("futures_bid") is not None else book.get("bid"))
        ask = float(book.get("futures_ask") if book.get("futures_ask") is not None else book.get("ask"))
    except (TypeError, ValueError):
        note("No bid or ask on the book. Not a trade.")
        return
    if ask <= bid or bid <= 0:
        note("No bid or ask on the book. Not a trade.")
        return
    spread = ask - bid
    _points, highs, lows = _ends(bars_by_chart.get("M15") or [])
    closed = _closed(bars_by_chart.get("M1") or [])
    if not highs or not lows or not closed:
        note("No 15-minute swing on this minute. Not a trade.")
        return
    last = closed[-1]
    try:
        book_price = float(book.get("last"))
    except (TypeError, ValueError):
        book_price = (bid + ask) / 2.0
    if abs(book_price - _num(last, "close")) > float(MAX_BASIS["BTCUSD"]):
        note("The book and the account candle are too far apart. Not a trade.")
        return
    low_level = float(lows[-1]["price"])
    high_level = float(highs[-1]["price"])
    candle_high = _num(last, "high")
    candle_low = _num(last, "low")
    close = _num(last, "close")
    opened = _num(last, "open")

    def prices_beyond(side: str, entry: float, risk: float) -> list[float]:
        if side == "BUY":
            ahead = sorted(price for price in (float(point["price"]) for point in highs) if price >= entry + risk)
        else:
            ahead = sorted((price for price in (float(point["price"]) for point in lows) if price <= entry - risk), reverse=True)
        return ahead

    side = ""
    level = 0.0
    stop = 0.0
    swept = False
    if candle_low <= low_level and close > low_level and close >= opened:
        swept = True
        side, level, stop = "BUY", low_level, candle_low
        if float(delta) < 0:
            key = "|".join((now[:10], "SELLING", str(round(level, 0))))
            if key not in seen:
                seen[key] = now
                _bitcoin_block("DIRECTION", [
                    ("time", now),
                    ("algos", "SELL"),
                    ("level", f"{level:.2f}"),
                    ("why", "The low was swept and the 60-second book is still selling. A buy would be their bid."),
                    ("sent", "no"),
                ])
            side = ""
    elif candle_high >= high_level and close < high_level and close <= opened:
        swept = True
        side, level, stop = "SELL", high_level, candle_high
        if float(delta) > 0:
            key = "|".join((now[:10], "BUYING", str(round(level, 0))))
            if key not in seen:
                seen[key] = now
                _bitcoin_block("DIRECTION", [
                    ("time", now),
                    ("algos", "BUY"),
                    ("level", f"{level:.2f}"),
                    ("why", "The high was swept and the 60-second book is still buying. A sell would be their offer."),
                    ("sent", "no"),
                ])
            side = ""
    if side:
        entry = close
        risk = abs(entry - stop)
        ahead = prices_beyond(side, entry, risk)
        key = "|".join((now[:10], side, str(round(level, 0))))
        if risk > 0 and spread < risk and ahead and key not in seen and key not in state.setdefault("bitcoin_open", {}):
            seen[key] = now
            plan = {
                "side": side,
                "entry": entry,
                "stop": stop,
                "target": ahead[0],
                "next": ahead[1] if len(ahead) > 1 else None,
                "risk": risk,
                "opened": now,
            }
            state.setdefault("bitcoin_open", {})[key] = plan
            _bitcoin_block("TAKEN", [
                ("time", now),
                ("side", side),
                ("entry", f"{entry:.2f}"),
                ("stop", f"{stop:.2f}"),
                ("target", f"{ahead[0]:.2f}"),
                ("next", "" if plan["next"] is None else f"{plan['next']:.2f}"),
                ("spread", f"{spread:.2f}"),
                ("why", "The sweep finished and the book is not still running that way."),
                ("sent", "no"),
            ])
        elif not ahead or not (risk > 0 and spread < risk):
            note("The sweep closed back, and there is no target beyond the stop. Not a trade.")
            swept = False
    if not swept:
        note("No sweep of a 15-minute high or low. Not a trade.")
    else:
        seen[minute + "|CHECK"] = now

    for key, plan in list(state.setdefault("bitcoin_open", {}).items()):
        if plan.get("done"):
            continue
        try:
            entry = float(plan["entry"])
            stop = float(plan["stop"])
            target = float(plan["target"])
        except (TypeError, ValueError, KeyError):
            continue
        buy = plan.get("side") == "BUY"
        favorable = (bid - entry) if buy else (entry - ask)
        hit_stop = bid <= stop if buy else ask >= stop
        hit_target = bid >= target if buy else ask <= target
        if not hit_stop and not hit_target:
            plan["mfe"] = max(float(plan.get("mfe") or 0.0), favorable)
            continue
        if hit_stop and not hit_target:
            _bitcoin_block("STOP", [
                ("time", now),
                ("side", str(plan.get("side"))),
                ("entry", f"{entry:.2f}"),
                ("stop", f"{stop:.2f}"),
                ("move", f"{float(plan.get('mfe') or 0.0):.2f}"),
                ("sent", "no"),
            ])
            plan["done"] = True
            continue
        pushing = (buy and float(delta) > 0) or ((not buy) and float(delta) < 0)
        if pushing and plan.get("next") is not None:
            _bitcoin_block("HOLD", [
                ("time", now),
                ("side", str(plan.get("side"))),
                ("entry", f"{entry:.2f}"),
                ("banked", f"{target:.2f}"),
                ("next", f"{float(plan['next']):.2f}"),
                ("why", "The book is still going. The stop stays. It is not moved to the first target."),
                ("sent", "no"),
            ])
            plan["target"] = float(plan["next"])
            plan["next"] = None
            continue
        _bitcoin_block("BANK", [
            ("time", now),
            ("side", str(plan.get("side"))),
            ("entry", f"{entry:.2f}"),
            ("target", f"{target:.2f}"),
            ("why", "The book is quiet or it has turned. Bank this one."),
            ("sent", "no"),
        ])
        plan["done"] = True


def gold_bank(symbol: str, row: dict[str, Any], book: dict[str, Any] | None) -> dict[str, Any] | None:
    """Gold responsive only. Not armed. Does not change the row and does not send."""
    if symbol != "XAUUSD" or str(row.get("chart")) != "RESPONSIVE":
        return None
    if row.get("side") not in ("BUY", "SELL") or not row.get("tradeable"):
        return None
    try:
        entry = float(row["entry"])
        stop = float(row["risk_stop"] if row.get("risk_stop") is not None else row["stop"])
    except (TypeError, ValueError, KeyError):
        return None
    risk = abs(entry - stop)
    if risk + 1e-9 < BANK_MIN or risk - 1e-9 > BANK_MAX:
        return None
    delta = book.get("delta_60s") if isinstance(book, dict) else None
    pushing = isinstance(delta, (int, float)) and not isinstance(delta, bool) and (
        (row["side"] == "BUY" and float(delta) > 0) or (row["side"] == "SELL" and float(delta) < 0)
    )
    return {
        "armed": BANK_ARMED,
        "send": False,
        "symbol": symbol,
        "chart": "RESPONSIVE",
        "side": row["side"],
        "entry": entry,
        "stop": stop,
        "risk": round(risk, 5),
        "at_two": "HOLD" if pushing else "CLOSE",
    }


def _bank_block(title: str, rows: list[tuple[str, str]]) -> None:
    """One trade, written down the page. Not an order."""
    lines = [title]
    for name, value in rows:
        lines.append(f"{name} {value}")
    lines.append("")
    with BANK_LOG.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def _bank_watch(state: dict[str, Any], symbol: str, book: dict[str, Any] | None, now: str) -> None:
    """One paper line when a gold bank first prints $2. Never an order."""
    if symbol != "XAUUSD":
        return
    pending = state.setdefault("bank_open", {})
    for key, plan in list(pending.items()):
        if plan.get("banked") or str(plan.get("symbol")) != symbol:
            continue
        mfe = float(plan.get("mfe") or 0.0)
        for open_row in (state.get("if_open") or {}).values():
            if str(open_row.get("symbol")) != symbol or str(open_row.get("chart")) != "RESPONSIVE":
                continue
            if open_row.get("side") != plan.get("side"):
                continue
            try:
                if abs(float(open_row.get("entry")) - float(plan.get("entry"))) > 1e-6:
                    continue
            except (TypeError, ValueError):
                continue
            try:
                mfe = max(mfe, float(open_row.get("mfe") or 0.0))
            except (TypeError, ValueError):
                continue
        if mfe + 1e-9 < BANK_MIN:
            continue
        delta = book.get("delta_60s") if isinstance(book, dict) else None
        side = plan.get("side")
        pushing = isinstance(delta, (int, float)) and not isinstance(delta, bool) and (
            (side == "BUY" and float(delta) > 0) or (side == "SELL" and float(delta) < 0)
        )
        action = "HOLD" if pushing else "CLOSE"
        _append({
            "event": "BANK",
            "symbol": symbol,
            "at": now,
            "side": side,
            "entry": plan.get("entry"),
            "stop": plan.get("stop"),
            "mfe": round(mfe, 5),
            "action": action,
            "armed": False,
            "send": False,
        })
        _bank_block("AT $2", [
            ("time", now),
            ("side", str(side)),
            ("entry", f"{float(plan.get('entry')):.2f}"),
            ("stop", f"{float(plan.get('stop')):.2f}"),
            ("move", f"{mfe:.2f}"),
            ("straight", "Bank $2"),
            ("flow", "Hold. The stop stays." if pushing else "Bank $2"),
            ("action", action),
            ("sent", "no"),
        ])
        plan["banked"] = True
    open_entries = []
    for open_row in (state.get("if_open") or {}).values():
        if str(open_row.get("symbol")) != symbol or str(open_row.get("chart")) != "RESPONSIVE":
            continue
        try:
            open_entries.append((str(open_row.get("side")), round(float(open_row.get("entry")), 5)))
        except (TypeError, ValueError):
            continue
    for key, plan in list(pending.items()):
        if plan.get("banked") or plan.get("stopped") or str(plan.get("symbol")) != symbol:
            continue
        try:
            mark = (str(plan.get("side")), round(float(plan.get("entry")), 5))
        except (TypeError, ValueError):
            continue
        if mark in open_entries:
            continue
        try:
            mfe = float(plan.get("mfe") or 0.0)
        except (TypeError, ValueError):
            mfe = 0.0
        if mfe + 1e-9 >= BANK_MIN:
            continue
        _bank_block("STOP", [
            ("time", now),
            ("side", str(plan.get("side"))),
            ("entry", f"{float(plan.get('entry')):.2f}"),
            ("stop", f"{float(plan.get('stop')):.2f}"),
            ("move", f"{mfe:.2f}"),
            ("straight", "Stop"),
            ("flow", "Stop. It never reached $2."),
            ("sent", "no"),
        ])
        plan["stopped"] = True


def _scan_px(symbol: str, price: float) -> str:
    if symbol == "EURUSD":
        return f"{float(price):.5f}"
    if symbol == "USDJPY":
        return f"{float(price):.3f}"
    return f"{float(price):.3f}"


def _scan_block(title: str, rows: list[tuple[str, str]]) -> None:
    lines = [title]
    for name, value in rows:
        lines.append(f"{name} {value}")
    lines.append("")
    with SCAN_LOG.open("a", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")


def _scan_spread(bid: float | None, ask: float | None) -> float | None:
    if isinstance(bid, bool) or isinstance(ask, bool):
        return None
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)):
        return None
    if float(ask) < float(bid) or float(bid) <= 0:
        return None
    return float(ask) - float(bid)


def scan_plan(symbol: str, row: dict[str, Any], bid: float | None, ask: float | None, book: dict[str, Any] | None) -> dict[str, Any] | None:
    """One combined paper trade. The exit is the row's own target, not a $5 scratch."""
    if symbol not in SCAN_PAIRS or str(row.get("chart")) != "RESPONSIVE":
        return None
    if row.get("side") not in ("BUY", "SELL") or not row.get("tradeable"):
        return None
    try:
        entry = float(row["entry"])
        stop = float(row["risk_stop"] if row.get("risk_stop") is not None else row["stop"])
    except (TypeError, ValueError, KeyError):
        return None
    if abs(entry - stop) <= 0:
        return None
    raw = row.get("targets") if isinstance(row.get("targets"), list) else []
    areas = []
    for price in list(raw) + [row.get("target")]:
        try:
            level = float(price)
        except (TypeError, ValueError):
            continue
        if row["side"] == "BUY" and level <= entry:
            continue
        if row["side"] == "SELL" and level >= entry:
            continue
        if any(abs(level - kept) <= 1e-9 for kept in areas):
            continue
        areas.append(level)
    if row["side"] == "SELL":
        areas.sort(reverse=True)
    else:
        areas.sort()
    spread = _scan_spread(bid, ask)
    if spread is None and isinstance(book, dict):
        spread = _scan_spread(book.get("bid"), book.get("ask"))
    spread = 0.0 if spread is None else spread
    areas = [level for level in areas if abs(level - entry) > spread]
    if not areas:
        return None
    return {
        "send": False,
        "symbol": symbol,
        "side": row["side"],
        "entry": entry,
        "stop": stop,
        "target": areas[0],
        "areas": areas,
        "spread": spread,
    }


def scan_take(state: dict[str, Any], symbol: str, row: dict[str, Any], bid: float | None, ask: float | None, book: dict[str, Any] | None, now: str) -> None:
    if symbol not in SCAN_PAIRS:
        return
    plan = scan_plan(symbol, row, bid, ask, book)
    if plan is None:
        return
    pending = state.setdefault("scan_open", {})
    if any(not item.get("done") for item in pending.values()):
        return
    try:
        entry = float(plan["entry"])
    except (TypeError, ValueError):
        return
    key = "|".join((now[:10], symbol, str(plan["side"]), str(round(entry, 5))))
    if key in pending or key in state.setdefault("scan_seen", {}):
        return
    state["scan_seen"][key] = now
    plan["opened"] = now
    pending[key] = plan
    _scan_block("TAKEN", [
        ("symbol", symbol),
        ("time", now),
        ("side", str(plan["side"])),
        ("entry", _scan_px(symbol, entry)),
        ("stop", _scan_px(symbol, float(plan["stop"]))),
        ("target", _scan_px(symbol, float(plan["target"]))),
        ("spread", _scan_px(symbol, float(plan["spread"]))),
        ("sent", "no"),
    ])


def scan_watch(state: dict[str, Any], symbol: str, bid: float | None, ask: float | None, book: dict[str, Any] | None, now: str) -> None:
    """Two results at a value level. Bank there, or hold for the next level while the book is pushing."""
    if symbol not in SCAN_PAIRS:
        return
    spread = _scan_spread(bid, ask)
    for key, plan in list(state.setdefault("scan_open", {}).items()):
        if plan.get("done") or str(plan.get("symbol")) != symbol:
            continue
        try:
            entry = float(plan["entry"])
            stop = float(plan["stop"])
            target = float(plan["target"])
        except (TypeError, ValueError, KeyError):
            continue
        buy = plan.get("side") == "BUY"
        if spread is None:
            hit_stop = False
            hit_target = False
        elif buy:
            hit_stop = float(bid) <= stop
            hit_target = float(bid) >= target
        else:
            hit_stop = float(ask) >= stop
            hit_target = float(ask) <= target
        if hit_target and not hit_stop:
            areas = [float(price) for price in (plan.get("areas") or [])]
            later = [price for price in areas if (price > target + 1e-9 if buy else price < target - 1e-9)]
            delta = book.get("delta_60s") if isinstance(book, dict) else None
            pushing = isinstance(delta, (int, float)) and not isinstance(delta, bool) and (
                (buy and float(delta) > 0) or ((not buy) and float(delta) < 0)
            )
            if pushing and later:
                _scan_block("AT AREA", [
                    ("symbol", symbol),
                    ("time", now),
                    ("side", str(plan.get("side"))),
                    ("entry", _scan_px(symbol, entry)),
                    ("area", _scan_px(symbol, target)),
                    ("set_area", "Bank " + _scan_px(symbol, target)),
                    ("flow", "Hold. Next " + _scan_px(symbol, later[0]) + ". The stop stays."),
                    ("sent", "no"),
                ])
                plan["target"] = later[0]
                continue
            _scan_block("BANK", [
                ("symbol", symbol),
                ("time", now),
                ("side", str(plan.get("side"))),
                ("entry", _scan_px(symbol, entry)),
                ("area", _scan_px(symbol, target)),
                ("set_area", "Bank " + _scan_px(symbol, target)),
                ("flow", "Bank " + _scan_px(symbol, target)),
                ("why", "The book is quiet, turned, or missing. Bank the area and get out."),
                ("sent", "no"),
            ])
            plan["done"] = True
            continue
        if hit_stop:
            _scan_block("STOP", [
                ("symbol", symbol),
                ("time", now),
                ("side", str(plan.get("side"))),
                ("entry", _scan_px(symbol, entry)),
                ("stop", _scan_px(symbol, stop)),
                ("set_area", "Stop"),
                ("flow", "Stop. The area was not reached."),
                ("sent", "no"),
            ])
            plan["done"] = True


PAPER_LOG = Path("signal_paper.jsonl")
PAPER_EXPIRE_HOURS = 24


def _paper_write(row: dict[str, Any]) -> None:
    with PAPER_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, default=str) + "\n")


def _paper_key(symbol: str, row: dict[str, Any], entry: float, stop: float, target: float) -> str:
    return "|".join((
        symbol,
        str(row.get("chart") or ""),
        str(row.get("side") or ""),
        str(round(entry, 5)),
        str(round(stop, 5)),
        str(round(target, 5)),
    ))


def _paper_hit(side: str, entry: float, stop: float, target: float, bar: dict[str, Any], spread: float) -> tuple[str, float, float]:
    """Bars are bid. A sell is closed on the ask, so the spread is in the exit. Stop wins a shared bar."""
    high = float(bar["high"])
    low = float(bar["low"])
    if side == "BUY":
        favor = high - entry
        if low <= stop:
            return "stop", stop, favor
        if high >= target:
            return "target", target, favor
        return "", 0.0, favor
    favor = entry - (low + spread)
    if high + spread >= stop:
        return "stop", stop, favor
    if low + spread <= target:
        return "target", target, favor
    return "", 0.0, favor


def note_paper(
    symbol: str,
    rows: list[dict[str, Any]],
    bars: list[dict[str, Any]],
    bid: float | None = None,
    ask: float | None = None,
    now: str = "",
    book: dict[str, Any] | None = None,
) -> None:
    """One paper trade per ready row. A new price is a new paper trade. The old one keeps its own levels.

    This is not log_desk and not the state-tape shadow. Those do not score a fill, a spread, and an expiry.
    Results are written to signal_paper.jsonl. Real CLOSED lines stay in signal_live.jsonl.
    """
    if symbol not in PAIRS:
        return
    state = _load_state()
    open_rows: dict[str, dict[str, Any]] = state.setdefault("paper_open", {})
    done_keys = state.setdefault("paper_done", [])
    if not isinstance(done_keys, list):
        done_keys = []
        state["paper_done"] = done_keys
    moment = _moment(now) or datetime.now(timezone.utc)
    stamp = moment.strftime("%Y-%m-%d %H:%M:%S")
    spread = 0.0
    try:
        if bid is not None and ask is not None:
            spread = abs(float(ask) - float(bid))
    except (TypeError, ValueError):
        spread = 0.0
    for row in rows or []:
        if not isinstance(row, dict) or row.get("button") is not True:
            continue
        side = str(row.get("side") or "")
        if side not in {"BUY", "SELL"}:
            continue
        try:
            entry = float(row.get("entry"))
            stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        except (TypeError, ValueError):
            continue
        targets = _sweep_targets(row)
        if not targets or entry <= 0 or stop <= 0 or entry == stop:
            continue
        target = targets[0]
        key = _paper_key(symbol, row, entry, stop, target)
        if key in open_rows or key in done_keys:
            continue
        from zeus3.v19.desk_rules import trade_context

        context = trade_context({**row, "side": side, "book": (book or {}).get("state") if isinstance(book, dict) else row.get("book")}, moment)
        stored = {
            "id": key,
            "symbol": symbol,
            "chart": row.get("chart") or "",
            "side": side,
            "entry": entry,
            "stop": stop,
            "target": target,
            "targets": targets,
            "at": stamp,
            "spread": spread,
            "mfe": 0.0,
            "context": context,
        }
        open_rows[key] = stored
        _paper_write({"event": "PAPER_OPEN", **stored, "note": "Paper. Filled at the signal price. Not a broker order."})
    finished = []
    for key, saved in list(open_rows.items()):
        if str(saved.get("symbol") or "") != symbol:
            continue
        try:
            entry = float(saved["entry"])
            stop = float(saved["stop"])
            target = float(saved["target"])
        except (TypeError, ValueError):
            continue
        side = str(saved.get("side") or "")
        opened = _moment(saved.get("at"))
        risk = abs(entry - stop)
        use_spread = float(saved.get("spread") or 0.0)
        mfe = 0.0
        which = ""
        exit_price = None
        exit_at = ""
        ordered: list[tuple[datetime, dict[str, Any]]] = []
        for bar in bars or []:
            if not isinstance(bar, dict):
                continue
            bar_time = _moment(bar.get("time"))
            if bar_time is None:
                continue
            ordered.append((bar_time, bar))
        ordered.sort(key=lambda item: item[0])
        start = 0
        if opened is not None and ordered and ordered[0][0] <= opened:
            for index, (bar_time, _bar) in enumerate(ordered):
                if bar_time <= opened:
                    start = index
                else:
                    break
        for bar_time, bar in ordered[start:]:
            try:
                hit, price, favor = _paper_hit(side, entry, stop, target, bar, use_spread)
            except (TypeError, ValueError, KeyError):
                continue
            mfe = max(mfe, favor)
            if hit:
                which = hit
                exit_price = price
                exit_at = bar_time.strftime("%Y-%m-%d %H:%M:%S")
                break
        saved["mfe"] = round(mfe, 5)
        saved["mfe_r"] = None if risk <= 0 else round(mfe / risk, 4)
        if not which and opened is not None and (moment - opened).total_seconds() >= PAPER_EXPIRE_HOURS * 3600:
            which = "expired"
            exit_at = stamp
        if not which:
            continue
        result_r = None
        if which == "stop":
            result_r = -1.0
        elif which == "target" and risk > 0 and exit_price is not None:
            moved = (float(exit_price) - entry) if side == "BUY" else (entry - float(exit_price))
            result_r = round(moved / risk, 4)
        line = {
            "event": "PAPER",
            "which": which,
            "symbol": symbol,
            "chart": saved.get("chart"),
            "side": side,
            "entry": entry,
            "stop": stop,
            "target": target,
            "at": exit_at or stamp,
            "opened": saved.get("at"),
            "exit_price": exit_price,
            "r": result_r,
            "mfe": saved["mfe"],
            "mfe_r": saved["mfe_r"],
            "spread": use_spread,
            "context": saved.get("context") or {},
            "note": "Paper result. Not a broker close.",
        }
        _paper_write(line)
        done_keys.append(key)
        finished.append(key)
    for key in finished:
        open_rows.pop(key, None)
    state["paper_done"] = done_keys[-500:]
    _save_state(state)


def record(
    symbol: str,
    rows: list[dict[str, Any]],
    bars_by_chart: dict[str, list[dict[str, Any]]],
    bid: float | None = None,
    ask: float | None = None,
    book: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Score a sent trade for real. Score every other ready row only as IF TAKEN."""
    state = _load_state()
    if_open: dict[str, dict[str, Any]] = state.setdefault("if_open", {})
    if_summary: dict[str, dict[str, int]] = state.setdefault("if_taken", {})
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    seen = state.setdefault("seen_entries", {})
    for row in rows:
        coming = row.get("coming") if isinstance(row.get("coming"), dict) else None
        if not coming or not coming.get("side") or coming.get("zone") is None:
            continue
        try:
            zone = round(float(coming["zone"]), 5)
        except (TypeError, ValueError):
            continue
        coming_key = "|".join(("COMING", now[:10], symbol, str(row.get("chart")), str(coming.get("side")), str(zone)))
        if coming_key in seen:
            continue
        seen[coming_key] = now
        _append({
            "event": "COMING",
            "symbol": symbol,
            "at": now,
            "chart": row.get("chart"),
            "side": coming.get("side"),
            "zone": zone,
            "text": coming.get("text") or "",
        })
    log_error = ""
    try:
        from zeus3.v19.desk_rules import log_desk

        log_desk(state, symbol, rows, book, bid, ask, now)
    except Exception as exc:
        log_error = str(exc)
    try:
        note_paper(symbol, rows, (bars_by_chart or {}).get("M1") or [], bid, ask, now, book if isinstance(book, dict) else None)
    except Exception:
        pass
    for row in rows:
        if not row.get("legacy_if_taken"):
            continue
        if not row.get("side") or not row.get("tradeable"):
            continue
        if row.get("deal_block"):
            continue
        if row.get("entry") is None:
            continue
        anchor = row.get("risk_stop")
        if anchor is None:
            anchor = row.get("stop")
        if anchor is None:
            anchor = row.get("entry")
        try:
            entry = float(row["entry"])
            stop = float(anchor)
        except (TypeError, ValueError):
            continue
        if symbol in {"BTCUSD", "NG-C", "GER40"}:
            spread_now = 0.0
            try:
                if bid is not None and ask is not None:
                    spread_now = abs(float(ask) - float(bid))
            except (TypeError, ValueError):
                spread_now = 0.0
            if row.get("spread_eats_target") or (spread_now > 0 and abs(entry - stop) <= spread_now):
                continue
        book_key = "|".join((now[:10], symbol, str(row.get("chart")), str(row.get("side"))))
        logged = state.setdefault("logged_stops", {}).setdefault(book_key, [])
        stop_id = round(stop, 5)
        entry_id = round(entry, 5)
        if any(isinstance(item, dict) and item.get("stop") == stop_id for item in logged):
            continue
        logged.append({"entry": entry_id, "stop": stop_id})
        key = "|".join((book_key, str(stop_id)))
        if key in if_open:
            continue
        market = str(row.get("market") or "").strip() or "not read"
        flow, delta_5s, delta_60s = _flow_word(str(row.get("side") or ""), book)
        try:
            from zeus3.v19.desk_rules import book_fact

            fact = book_fact(symbol, book, bid, ask, str(row.get("side") or ""), entry, row.get("target"))
        except Exception:
            fact = {}
        targets: list[float] = []
        for price in list(row.get("targets") or [])[:2]:
            try:
                targets.append(round(float(price), 5))
            except (TypeError, ValueError):
                continue
        risk = abs(entry - stop)
        second = round(abs(targets[1] - entry) / risk, 2) if len(targets) >= 2 and risk > 0 else None
        stored = {**row, "symbol": symbol, "opened": now, "market": market}
        if_open[key] = stored
        if row.get("chart") in ("INTRADAY", "INTERDAY", "SCALP") and row.get("zone") is not None:
            zone_key = "|".join((symbol, str(row.get("chart")), str(row.get("side")), str(round(float(row["zone"]), 5))))
            state.setdefault("spent_zones", {})[zone_key] = {
                "symbol": symbol,
                "chart": row.get("chart"),
                "side": row.get("side"),
                "zone": float(row["zone"]),
            }
        bucket = if_summary.setdefault(row["chart"], _empty_bucket())
        bucket["open"] = int(bucket.get("open") or 0) + 1
        _append({
            **{k: row[k] for k in row if k not in ("note", "market", "levels", "rows", "ladder", "depth", "depth_view")},
            "event": "IF_TAKEN",
            "order": "no",
            "symbol": symbol,
            "at": now,
            "market": market,
            "flow": flow,
            "delta_5s": delta_5s,
            "delta_60s": delta_60s,
            "targets": targets or row.get("targets") or [],
            "r2": second,
            "chase": bool(row.get("chase_early") or row.get("chase")),
            "button": bool(row.get("button")),
            "note": row.get("note") or "",
            **fact,
        })
        plan = gold_bank(symbol, row, book)
        if plan is not None and key not in state.setdefault("bank_open", {}):
            plan["opened"] = now
            state["bank_open"][key] = plan
            _bank_block("TAKEN", [
                ("time", now),
                ("side", str(plan["side"])),
                ("entry", f"{float(plan['entry']):.2f}"),
                ("stop", f"{float(plan['stop']):.2f}"),
                ("risk", f"{float(plan['risk']):.2f}"),
                ("sent", "no"),
            ])
        scan_take(state, symbol, row, bid, ask, book, now)
    _track_dip(state, symbol, bid, ask)
    _finish(state, "if_open", "if_taken", bars_by_chart, symbol, now)
    _finish(state, "auto_open", "auto", bars_by_chart, symbol, now)
    _finish(state, "taken_open", "taken", bars_by_chart, symbol, now)
    _bank_watch(state, symbol, book, now)
    scan_watch(state, symbol, bid, ask, book, now)
    _note_manage(state, symbol, bid, ask, book, now)
    bitcoin_scalp(state, symbol, bars_by_chart, book, now)
    _save_state(state)
    open_detail = [
        {
            "chart": row.get("chart"),
            "side": row.get("side"),
            "reason": row.get("reason"),
            "mfe": row.get("mfe"),
            "entry": row.get("entry"),
            "next_vote": row.get("next_vote") or "NONE",
        }
        for row in (state.get("if_open") or {}).values()
        if str(row.get("symbol")) == symbol
    ]
    return {
        "taken": state.get("taken") or {},
        "if_taken": state.get("if_taken") or {},
        "alignment": state.get("alignment") or {},
        "open": open_detail,
        "log_error": log_error,
    }


def mark_taken(row: dict[str, Any]) -> dict[str, Any]:
    """A broker-accepted order. This is the only row that counts as taken."""
    symbol = str(row.get("symbol") or "").upper()
    if symbol not in PAIRS or row.get("side") not in ("BUY", "SELL"):
        raise ValueError("unknown pair or side")
    who = "machine" if str(row.get("who") or "") == "machine" else "manual"
    if row.get("stop") is None or row.get("target") is None or (row.get("entry") is None and not row.get("ticket")):
        raise ValueError("missing prices")
    if row.get("entry") is None:
        note_placed({
            "who": who,
            "symbol": symbol,
            "chart": row.get("chart"),
            "side": row.get("side"),
            "reason": row.get("reason"),
            "entry": None,
            "stop": row.get("stop"),
            "target": row.get("target"),
            "targets": row.get("targets"),
            "ticket": row.get("ticket"),
            "lot": row.get("lot") if row.get("lot") not in (None, "") else row.get("volume"),
            "order": row.get("order"),
            "market": row.get("market"),
            "time": row.get("time"),
            "note": "PAGE",
            "auto": row.get("auto") is True,
            "book_play": str(row.get("book_play") or ""),
            "day_line": str(row.get("day_line") or ""),
            "level": row.get("level"),
            "wick": row.get("wick"),
            "zone": row.get("zone"),
        })
        return {"ok": True, "logged": True}
    from zeus3.v19.desk_rules import forget_send, remember_send

    entry = float(row["entry"])
    placed = {
        "who": who,
        "symbol": symbol,
        "chart": row.get("chart"),
        "side": row.get("side"),
        "reason": row.get("reason"),
        "entry": row.get("entry"),
        "stop": row.get("stop"),
        "target": row.get("target"),
        "targets": row.get("targets"),
        "ticket": row.get("ticket"),
        "lot": row.get("lot") if row.get("lot") not in (None, "") else row.get("volume"),
        "order": row.get("order"),
        "market": row.get("market"),
        "time": row.get("time"),
        "note": ("PAGE " + str(row.get("day_line") or "")).strip(),
        "r": row.get("r"),
        "switch": row.get("switch"),
        "hit": row.get("hit"),
        "stop_kind": row.get("stop_kind"),
        "delta_5s": row.get("delta_5s"),
        "delta_60s": row.get("delta_60s"),
        "auto": row.get("auto") is True,
        "book_play": str(row.get("book_play") or ""),
        "day_line": str(row.get("day_line") or ""),
        "level": row.get("level"),
        "wick": row.get("wick"),
        "zone": row.get("zone"),
    }
    if not remember_send(symbol, str(row.get("chart") or ""), str(row.get("side") or ""), entry):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        _append({
            "event": "REFUSED",
            "book": "sent",
            "symbol": symbol,
            "at": now,
            "chart": row.get("chart"),
            "side": row.get("side"),
            "entry": entry,
            "stop": row.get("stop"),
            "target": row.get("target"),
            "why": "The same signal was already sent.",
        })
        return {"ok": False, "refused": True, "why": "The same signal was already sent."}
    try:
        note_placed(placed)
    except Exception:
        try:
            forget_send(symbol, str(row.get("chart") or ""), str(row.get("side") or ""), entry)
        except Exception:
            pass
        raise
    state = _load_state()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    key = "|".join((symbol, str(row.get("chart")), str(row.get("reason")), str(row.get("side")), str(row.get("entry")), str(row.get("time")), now))
    state.setdefault("taken_open", {})[key] = {
        "symbol": symbol,
        "chart": row.get("chart"),
        "reason": row.get("reason"),
        "side": row.get("side"),
        "entry": float(row["entry"]),
        "stop": float(row["stop"]),
        "target": float(row["target"]),
        "r": row.get("r"),
        "time": str(row.get("time") or now),
        "opened": now,
        "market": str(row.get("market") or "").strip() or "not read",
    }
    bucket = state.setdefault("taken", {}).setdefault(str(row.get("chart")), _empty_bucket())
    bucket["open"] = int(bucket.get("open") or 0) + 1
    try:
        _save_state(state)
    except OSError as exc:
        raise OSError("The send line was written. The open count was not saved. " + str(exc)) from exc
    return {"taken": state.get("taken") or {}, "if_taken": state.get("if_taken") or {}}


_HELD_SIGNALS: dict[str, dict[str, dict[str, Any]]] = {}
_HELD_KEYS = (
    "chart", "side", "reason", "r", "entry", "stop", "risk_stop", "target", "targets",
    "time", "zone", "harvest", "market", "score_on", "button", "left", "limit_entry", "high_risk",
)


def _signal_snap(row: dict[str, Any]) -> dict[str, Any]:
    snap = {key: row.get(key) for key in _HELD_KEYS if key in row}
    targets = snap.get("targets")
    if isinstance(targets, list):
        snap["targets"] = [float(price) for price in targets if price is not None]
    return snap


def _first_printed(side: str, price: float, bid: float | None, ask: float | None) -> bool:
    if side == "BUY":
        return isinstance(ask, (int, float)) and not isinstance(ask, bool) and float(ask) >= float(price)
    return isinstance(bid, (int, float)) and not isinstance(bid, bool) and float(bid) <= float(price)


def _alive_signal(row: dict[str, Any]) -> bool:
    if str(row.get("reason") or "") == "OPEN":
        return False
    if str(row.get("reason") or "") == "PUSH" and not row.get("tradeable"):
        return False
    if not row.get("side") or row.get("entry") is None or row.get("stop") is None:
        return False
    return bool(row.get("tradeable") or row.get("late") or str(row.get("state") or "") == "LATE")


def _stop_was_traded(row: dict[str, Any], bid: float | None, ask: float | None) -> bool:
    side = str(row.get("side") or "")
    if side not in {"BUY", "SELL"}:
        return False
    try:
        stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
    except (TypeError, ValueError):
        return False
    live = ask if side == "BUY" else bid
    if not isinstance(live, (int, float)) or isinstance(live, bool) or float(live) <= 0:
        return False
    if side == "BUY":
        return float(live) <= stop
    return float(live) >= stop


def _arm_button(row: dict[str, Any], symbol: str = "") -> None:
    """1.5R is the floor for a fresh order. Under 1R never gets a button. A red row is not an order."""
    if str(row.get("state") or "") == "OPEN" or str(row.get("reason") or "") == "OPEN":
        row["button"] = False
        return
    if str(row.get("chart") or "") == "DOM":
        row["button"] = False
        return
    if row.get("late") or str(row.get("state") or "") == "LATE":
        row["button"] = False
        return
    if not row.get("tradeable") and str(row.get("reason") or "") != "PUSH":
        row["button"] = False
        return
    chart = str(row.get("chart") or "")
    floor = 1.0 if row.get("accepted") else (SCALP_R if chart == "SCALP" else BUTTON_R)
    try:
        stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        entry = float(row["entry"])
        target = row.get("target")
        if target is None:
            target = (row.get("targets") or [None])[0]
        target = float(target)
    except (TypeError, ValueError, IndexError):
        row["button"] = False
        return
    risk = abs(entry - stop)
    if risk <= 0 or abs(target - entry) / risk + 1e-9 < 1.0:
        row["button"] = False
        return
    if abs(target - entry) / risk + 1e-9 >= floor:
        try:
            from zeus3.v19.desk_rules import note_stays_off, switch_allows

            if switch_allows(symbol, chart) is False:
                row["button"] = False
                note_stays_off(symbol, chart)
                return
        except Exception:
            pass
        row["button"] = True
        return
    if chart == "SCALP":
        row["button"] = False
        return
    if not row.get("button"):
        row["button"] = False


def settle_rows(
    symbol: str,
    rows: list[dict[str, Any]],
    positions: list[dict[str, Any]],
    bid: float | None,
    ask: float | None,
    spread: float,
    book: dict[str, Any] | None,
    latest_time: str = "",
    memory: dict[str, dict[str, Any]] | None = None,
) -> None:
    """Keep a late entry on the row, and keep an open ticket on its fill."""
    charts = ("ICEBERG", "INTRADAY", "INTERDAY", "SCALP", "SWING", "RESPONSIVE")
    by_name = {str(row.get("chart")): row for row in rows}
    remembered = memory if memory is not None else _HELD_SIGNALS.setdefault(symbol, {})
    for chart in charts:
        row = by_name.get(chart)
        if row is not None and _alive_signal(row):
            remembered[chart] = _signal_snap(row)
    tickets = [row for row in positions if str(row.get("side") or "") in {"BUY", "SELL"}]
    claimed: set[int] = set()

    def closest(side: str, entry: float) -> dict[str, Any] | None:
        found = None
        gap = None
        for ticket in tickets:
            if str(ticket.get("side")) != side or id(ticket) in claimed:
                continue
            try:
                fill = float(ticket.get("price_open"))
            except (TypeError, ValueError):
                continue
            distance = abs(fill - entry)
            if gap is None or distance < gap:
                gap = distance
                found = ticket
        return found

    for chart in charts:
        snap = remembered.get(chart)
        row = by_name.get(chart)
        if not snap or row is None or snap.get("entry") is None or not snap.get("side"):
            continue
        side = str(snap["side"])
        entry = float(snap["entry"])
        if row is not None and row.get("accepted") and str(row.get("side") or "") != side:
            continue
        if row is not None and row.get("accepted"):
            ticket = closest(side, entry)
            try:
                fill = float(ticket.get("price_open")) if ticket is not None else entry
            except (TypeError, ValueError):
                fill = entry
            near = ticket is not None and abs(fill - entry) <= max(
                late_room(entry, float(snap.get("risk_stop") or snap.get("stop") or entry), spread) * 4.0,
                abs(entry) * 0.002,
                abs(float(spread or 0.0)),
            )
            if near:
                claimed.add(id(ticket))
                _write_open(row, snap, ticket, tickets, book, bid, ask, symbol)
            continue
        stop = float(snap.get("risk_stop") or snap.get("stop") or entry)
        targets = [float(price) for price in (snap.get("targets") or []) if price is not None]
        if not targets and snap.get("target") is not None:
            targets = [float(snap["target"])]
        printed = bool(targets) and _first_printed(side, targets[0], bid, ask)
        ticket = closest(side, entry)
        try:
            fill = float(ticket.get("price_open")) if ticket is not None else entry
        except (TypeError, ValueError):
            fill = entry
        near = ticket is not None and abs(fill - entry) <= max(
            late_room(entry, stop, spread) * 4.0,
            abs(entry) * 0.002,
            abs(float(spread or 0.0)),
        )
        current = row if _alive_signal(row) or (row.get("tradeable") and row.get("side") == side) else None
        same = (
            current is not None
            and str(current.get("side")) == side
            and current.get("entry") is not None
            and abs(float(current["entry"]) - entry) <= max(abs(spread), 1e-9)
        )
        if near and (same or current is None or not row.get("tradeable")):
            claimed.add(id(ticket))
            _write_open(row, snap, ticket, tickets, book, bid, ask, symbol)
            continue
        chart_name = str(row.get("chart") or chart)
        held_for_2r = chart_name in {"INTERDAY", "SWING", "RESPONSIVE"}
        if printed and not held_for_2r:
            remembered.pop(chart, None)
            if same and str(row.get("reason") or "") != "PUSH":
                row.clear()
                row.update(_wait(chart, "The first target is already reached. Not a new order.", str(row.get("market") or "")))
            continue
        if held_for_2r:
            fresh = bool(row.get("side")) and bool(row.get("tradeable") or row.get("late") or row.get("missed"))
            if chart_name != "INTERDAY" and not fresh and snap.get("side") and snap.get("entry") is not None:
                market = str(row.get("market") or snap.get("market") or "")
                row.clear()
                row.update(snap)
                row["chart"] = chart_name
                row["market"] = market
            continue
        if row.get("tradeable") and row.get("side") == side and row.get("entry") is not None:
            live_entry = float(row["entry"])
            live_stop = float(row.get("risk_stop") or row.get("stop") or live_entry)
            live = bid if side == "BUY" else ask
            room = late_room(live_entry, live_stop, spread)
            stale = bool(latest_time) and str(row.get("time") or "") not in {"", latest_time}
            away = isinstance(live, (int, float)) and not isinstance(live, bool) and abs(float(live) - live_entry) > room
            if chart_name in {"UNFINISHED", "INTERDAY", "RESPONSIVE", "INTRADAY"}:
                continue
            if chart_name == "SCALP":
                if not away:
                    continue
                _mark_late(row)
                remembered[chart] = _signal_snap(row)
                continue
            if not stale and not away:
                continue
            _mark_late(row)
            if chart_name == "INTRADAY" and away:
                row["note"] = "The entry price is gone."
                row["left"] = True
            remembered[chart] = _signal_snap(row)
            continue
        if row.get("tradeable"):
            continue
        if str(row.get("reason") or "") == "PUSH":
            continue
        if str(row.get("chart") or chart) == "SCALP" and snap.get("side") and snap.get("entry") is not None:
            side_name = str(snap.get("side") or "")
            try:
                entry_px = float(snap.get("entry"))
                stop_px = float(snap.get("risk_stop") or snap.get("stop") or entry_px)
            except (TypeError, ValueError):
                entry_px = None
                stop_px = None
            held_targets = [float(price) for price in (snap.get("targets") or []) if price is not None]
            if not held_targets and snap.get("target") is not None:
                try:
                    held_targets = [float(snap["target"])]
                except (TypeError, ValueError):
                    held_targets = []
            if side_name in {"BUY", "SELL"} and entry_px is not None and stop_px is not None:
                if held_targets and _first_printed(side_name, held_targets[0], bid, ask):
                    remembered.pop(chart, None)
                    market = str(row.get("market") or "")
                    row.clear()
                    row.update(_wait(chart, "The first target is already reached. Not a new order.", market))
                    continue
                if not _left_entry(side_name, entry_px, stop_px, bid, ask, spread):
                    market = str(row.get("market") or snap.get("market") or "")
                    row.clear()
                    row.update(snap)
                    row["chart"] = "SCALP"
                    row["market"] = market
                    row["late"] = False
                    row["left"] = False
                    row["state"] = "READY"
                    row["tradeable"] = True
                    row["missed"] = False
                    note = str(snap.get("note") or "")
                    if note.startswith("Entry is late"):
                        note = "The close was on the point of control. The price is still at the entry."
                    row["note"] = note
                    remembered[chart] = _signal_snap(row)
                    continue
        _mark_late_from(row, snap)

    intra = by_name.get("INTRADAY")
    inter = by_name.get("INTERDAY")
    if intra and inter and str(intra.get("state") or "") == "LATE" and intra.get("side"):
        if str(inter.get("state") or "") not in {"OPEN", "LATE"}:
            inter["side"] = intra.get("side")
            inter["entry"] = intra.get("entry")
            inter["stop"] = intra.get("stop")
            inter["risk_stop"] = intra.get("risk_stop") if intra.get("risk_stop") is not None else intra.get("stop")
            inter["target"] = intra.get("target")
            inter["targets"] = list(intra.get("targets") or [])
            inter["tradeable"] = False
            inter["state"] = "SHOWN"
            inter["note"] = "Not a new order. " + str(intra.get("note") or "")

    for chart in ("INTERDAY", "SWING", "RESPONSIVE"):
        row = by_name.get(chart)
        if row is None or str(row.get("state") or "") == "OPEN":
            continue
        if chart == "INTERDAY":
            missed_parent = intra is not None and str(intra.get("state") or "") == "LATE" and bool(intra.get("side"))
            intraday_live = (
                intra is not None
                and bool(intra.get("side"))
                and bool(intra.get("tradeable"))
                and str(intra.get("state") or "") not in {"LATE", "OPEN"}
            )
            if intraday_live:
                continue
            if missed_parent and not row.get("side"):
                row["side"] = intra.get("side")
                row["stop"] = intra.get("risk_stop") if intra.get("risk_stop") is not None else intra.get("stop")
                row["risk_stop"] = row["stop"]
                row["targets"] = list(intra.get("targets") or [])
                row["target"] = intra.get("target")
                row["market"] = intra.get("market") or row.get("market")
            if not row.get("side"):
                continue
            if not (row.get("tradeable") or row.get("late") or row.get("missed") or missed_parent):
                continue
        elif not row.get("side"):
            continue
        elif not (row.get("tradeable") or row.get("late") or row.get("missed")):
            continue
        _offer_missed(row, bid, ask, spread, symbol)
    for chart in charts:
        row = by_name.get(chart)
        if row is None or str(row.get("state") or "") == "OPEN" or str(row.get("reason") or "") == "OPEN":
            if row is not None and str(row.get("state") or "") == "OPEN":
                row["button"] = False
            continue
        if _stop_was_traded(row, bid, ask):
            remembered.pop(chart, None)
            market = str(row.get("market") or "")
            name = str(row.get("chart") or chart)
            row.clear()
            row.update(_wait(name, "The stop was traded. No order was placed.", market))
            continue
        prior = remembered.get(chart)
        same_signal = (
            isinstance(prior, dict)
            and prior.get("button")
            and str(row.get("chart") or chart) != "SCALP"
            and str(prior.get("side") or "") == str(row.get("side") or "")
            and prior.get("stop") == row.get("stop")
        )
        if same_signal:
            try:
                from zeus3.v19.desk_rules import note_stays_off, switch_allows

                if switch_allows(symbol, str(row.get("chart") or chart)) is False:
                    row["button"] = False
                    note_stays_off(symbol, str(row.get("chart") or chart))
                else:
                    row["button"] = True
            except Exception:
                row["button"] = True
        _arm_button(row, symbol)
        if row.get("button") and row.get("side") and row.get("entry") is not None:
            kept = _signal_snap(row)
            kept["button"] = True
            remembered[chart] = kept
    try:
        from zeus3.v19.desk_rules import enforce_desk

        enforce_desk(symbol, rows, book, bid, ask, spread)
    except Exception:
        pass
    _show_unfinished_chase(by_name.get("UNFINISHED"), bid, ask, spread)
    try:
        from zeus3.v19.desk_rules import hold_switches

        hold_switches(symbol, rows)
    except Exception:
        pass


def _show_unfinished_chase(
    row: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
) -> None:
    """A missed unfinished shows the live price while a target still pays 1.5R.

    The stop stays. The limit stays on the original unfinished price. Under 1.5R
    is not a new price. The first target printing is still a miss.
    """
    if not isinstance(row, dict):
        return
    if str(row.get("chart") or "") != "UNFINISHED":
        return
    if str(row.get("state") or "") == "OPEN" or str(row.get("reason") or "") == "OPEN":
        return
    if row.get("button") is not True:
        return
    side = str(row.get("side") or "")
    if side not in {"BUY", "SELL"} or row.get("entry") is None:
        return
    try:
        original = float(row.get("limit_entry") if row.get("limit_entry") is not None else row.get("entry"))
        stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
    except (TypeError, ValueError):
        return
    if row.get("limit_entry") is None:
        row["limit_entry"] = round(original, 5)
    live = ask if side == "BUY" else bid
    if not isinstance(live, (int, float)) or isinstance(live, bool) or float(live) <= 0:
        return
    live = float(live)
    toward = (side == "BUY" and live > original) or (side == "SELL" and live < original)
    if not toward or not _left_entry(side, original, stop, bid, ask, spread):
        return
    raw_targets = list(row.get("targets") or [])
    if row.get("target") is not None:
        raw_targets.insert(0, row.get("target"))
    chosen = None
    shown = None
    for raw in raw_targets:
        try:
            price = float(raw)
        except (TypeError, ValueError):
            continue
        if not live_pays(side, live, stop, price):
            continue
        chosen = price
        shown = _r_multiple(live, stop, price)
        break
    if chosen is None or shown is None:
        return
    row["entry"] = round(live, 5)
    row["r"] = shown
    row["chase"] = True
    note = (
        f"Missed {round(original, 5)}. Chase {round(live, 5)}. "
        f"The stop stays {round(stop, 5)}. {round(chosen, 5)} is still {shown}R."
    )
    if note not in str(row.get("note") or ""):
        row["note"] = note


def _may_arm(symbol: str, row: dict[str, Any]) -> bool:
    """False when the switch is off. The button is not set, and the refusal is logged once."""
    try:
        from zeus3.v19.desk_rules import note_stays_off, switch_allows

        if switch_allows(symbol, str(row.get("chart") or "")) is False:
            note_stays_off(symbol, str(row.get("chart") or ""))
            return False
    except Exception:
        return True
    return True


def _offer_missed(
    row: dict[str, Any],
    bid: float | None,
    ask: float | None,
    spread: float,
    symbol: str = "",
) -> None:
    """Swing stays an order while its first target is still 2R from the live price.

    Responsive keeps the signal price. A live price that has run toward the target
    does not replace the entry and does not cancel the row.
    """
    if str(row.get("chart") or "") not in {"INTERDAY", "SWING", "RESPONSIVE"}:
        return
    if str(row.get("state") or "") == "OPEN" or str(row.get("reason") or "") == "OPEN":
        return
    side = str(row.get("side") or "")
    if side not in {"BUY", "SELL"}:
        return
    if row.get("range_gold"):
        return
    try:
        stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
    except (TypeError, ValueError):
        return
    live = ask if side == "BUY" else bid
    if not isinstance(live, (int, float)) or isinstance(live, bool) or float(live) <= 0:
        return
    live = float(live)
    if row.get("limit_entry") is None and row.get("entry") is not None:
        try:
            row["limit_entry"] = float(row["entry"])
        except (TypeError, ValueError):
            pass
    targets = [float(price) for price in (row.get("targets") or []) if price is not None]
    if not targets and row.get("target") is not None:
        try:
            targets = [float(row["target"])]
        except (TypeError, ValueError):
            targets = []
    distinct: list[float] = []
    for price in targets:
        if any(abs(price - kept) <= 1e-8 for kept in distinct):
            continue
        distinct.append(price)
    targets = distinct
    row["stop"] = stop
    row["risk_stop"] = stop
    through = (side == "BUY" and live <= stop) or (side == "SELL" and live >= stop)
    if through:
        row["tradeable"] = False
        row["button"] = False
        row["button_reason"] = "The stop is through."
        return
    if not targets:
        row["late"] = True
        row["state"] = "LATE"
        row["tradeable"] = False
        row["button"] = False
        row["note"] = "No target is left. Not an order."
        return
    if str(row.get("chart")) == "RESPONSIVE":
        try:
            signal = float(row.get("limit_entry") if row.get("limit_entry") is not None else row.get("entry"))
        except (TypeError, ValueError):
            return
        row["entry"] = round(signal, 5)
        first = float(targets[0])
        reached = (side == "BUY" and live >= first) or (side == "SELL" and live <= first)
        if not reached:
            return
    first = float(targets[0])
    printed = (side == "BUY" and live >= first) or (side == "SELL" and live <= first)
    if printed:
        if side == "BUY":
            hits = [price for price in targets if live + 1e-9 >= price]
            later = [price for price in targets if live + 1e-9 < price]
        else:
            hits = [price for price in targets if live <= price + 1e-9]
            later = [price for price in targets if live > price + 1e-9]
        if side == "BUY":
            later.sort()
        else:
            later.sort(reverse=True)
        row["targets"] = [round(price, 5) for price in targets]
        row["hit"] = [round(price, 5) for price in hits]
        row["target"] = round(later[0], 5) if later else round(targets[-1], 5)
        row["next"] = round(later[0], 5) if later else None
        if later and str(row.get("chart")) in {"RESPONSIVE", "INTERDAY"} and either_pays(side, live, stop, later[:2]):
            nxt = float(later[0])
            multiple = abs(nxt - live) / abs(live - stop) if abs(live - stop) > 0 else 0.0
            row["late"] = False
            row["state"] = "READY"
            row["tradeable"] = True
            if not _may_arm(symbol, row):
                row["button"] = False
                row["auto_order"] = False
                return
            row["button"] = True
            row["missed"] = False
            row["target_passed"] = False
            row["note"] = (
                f"Hit {round(hits[0], 5)}. Next {round(nxt, 5)} is still {round(multiple, 2)}R. "
                "The first target is not the only one."
            )
            return
        row["late"] = True
        row["state"] = "LATE"
        row["tradeable"] = False
        row["button"] = False
        row["missed"] = False
        row["button_reason"] = "The price has left the entry."
        if later:
            row["note"] = f"Hit {round(hits[0], 5)}. Next {round(later[0], 5)}. The price has left the entry."
        else:
            row["note"] = "The targets are done. Printed " + ", ".join(format(round(price, 5), ".5f") for price in hits) + "."
            row["target_passed"] = True
        return
    if str(row.get("chart")) in {"INTERDAY", "RESPONSIVE"}:
        if not either_pays(side, live, stop, targets[:2]):
            row["late"] = False
            row["tradeable"] = False
            row["button"] = False
            row["note"] = (
                f"From {round(live, 5)} the stop stays {round(stop, 5)}. "
                "Neither target pays 1.5R."
            )
            return
        row["late"] = False
        row["left"] = False
        row["state"] = "READY"
        row["tradeable"] = True
        if not _may_arm(symbol, row):
            row["button"] = False
            row["auto_order"] = False
            return
        row["button"] = True
        row["missed"] = False
        if not live_pays(side, live, stop, first):
            extra = " The nearest level is under 1.5R. The next one keeps the button. The first target is still the exit."
            note = str(row.get("note") or "")
            if "keeps the button" not in note:
                row["note"] = (note + extra).strip()
        return
    risk = abs(live - stop)
    floor = row.get("min_stop")
    if isinstance(floor, (int, float)) and not isinstance(floor, bool) and risk + 1e-9 < float(floor):
        row["late"] = True
        row["state"] = "LATE"
        row["tradeable"] = False
        row["button"] = False
        row["note"] = "The stop is inside 0.20. Not a trade."
        return
    if risk <= abs(float(spread or 0.0)):
        row["late"] = True
        row["state"] = "LATE"
        row["tradeable"] = False
        row["button"] = False
        row["note"] = "The price is inside the spread of the stop. Not an order."
        return
    shown = _r_multiple(live, stop, first)
    row["entry"] = round(live, 5)
    row["target"] = round(first, 5)
    row["targets"] = [round(price, 5) for price in targets]
    row["r"] = shown
    floor = 1.0 if str(row.get("chart")) == "RESPONSIVE" else 2.0
    if shown is None or shown < floor:
        row["late"] = True
        row["state"] = "LATE"
        row["tradeable"] = False
        row["button"] = False
        row["missed"] = False
        row["note"] = (
            f"From {round(live, 5)} the stop stays {round(stop, 5)}. "
            f"{round(first, 5)} is {shown}R. Under {floor:.0f}R. Not an order."
        )
        return
    row["late"] = False
    row["left"] = False
    row["state"] = "READY"
    row["tradeable"] = True
    if not _may_arm(symbol, row):
        row["button"] = False
        row["auto_order"] = False
        return
    row["button"] = True
    row["missed"] = False
    row["note"] = (
        f"From {round(live, 5)} the stop stays {round(stop, 5)}. "
        f"{round(first, 5)} is {shown}R."
    )
    if str(row.get("chart")) == "RESPONSIVE" and side == "BUY" and str(row.get("market") or "").upper() == "BEARISH":
        row["high_risk"] = True
        row["note"] = (row["note"] + " Higher risk. The price is still falling. The stop is the exit.").strip()
    if str(row.get("chart")) == "RESPONSIVE" and side == "SELL" and str(row.get("market") or "").upper() == "BULLISH":
        row["high_risk"] = True
        row["note"] = (row["note"] + " Higher risk. The price is still rising. The stop is the exit.").strip()


def _mark_late(row: dict[str, Any]) -> None:
    row["tradeable"] = False
    row["state"] = "LATE"
    row["late"] = True
    row["note"] = "Entry is late. Not an order."
    row.pop("guide", None)


def _mark_late_from(row: dict[str, Any], snap: dict[str, Any]) -> None:
    chart = str(row.get("chart") or snap.get("chart") or "")
    market = str(row.get("market") or snap.get("market") or "")
    left = bool(snap.get("left")) and chart == "INTRADAY"
    row.clear()
    row.update(snap)
    row["chart"] = chart
    row["market"] = market
    _mark_late(row)
    if left:
        row["note"] = "The entry price is gone."
        row["left"] = True


def _manual_levels(ticket: dict[str, Any], remembered: dict[str, dict[str, Any]], book: dict[str, Any] | None) -> list[float]:
    """Signal targets on the same side. A manual ticket uses one only when its own target is near it."""
    side = str(ticket.get("side") or "")
    found: list[float] = []
    for snap in remembered.values():
        if str(snap.get("side") or "") != side:
            continue
        for price in snap.get("targets") or []:
            try:
                found.append(float(price))
            except (TypeError, ValueError):
                continue
        if snap.get("target") is not None:
            try:
                found.append(float(snap["target"]))
            except (TypeError, ValueError):
                continue
    return found


def _mark_hits(row: dict[str, Any], bid: float | None, ask: float | None) -> None:
    """A price already traded is marked. It stays on the row."""
    side = str(row.get("side") or "")
    prices: list[float] = []
    for price in row.get("targets") or []:
        try:
            prices.append(float(price))
        except (TypeError, ValueError):
            continue
    if not prices and row.get("target") is not None:
        try:
            prices.append(float(row["target"]))
        except (TypeError, ValueError):
            prices = []
    if side not in {"BUY", "SELL"} or not prices:
        return
    if side == "BUY":
        prices = sorted(set(round(price, 5) for price in prices))
        gone = isinstance(bid, (int, float)) and not isinstance(bid, bool) and float(bid) > 0
        mark = float(bid) if gone else None
        hits = [price for price in prices if mark is not None and mark + 1e-9 >= price]
        ahead = [price for price in prices if price not in hits]
    else:
        prices = sorted({round(price, 5) for price in prices}, reverse=True)
        gone = isinstance(ask, (int, float)) and not isinstance(ask, bool) and float(ask) > 0
        mark = float(ask) if gone else None
        hits = [price for price in prices if mark is not None and mark <= price + 1e-9]
        ahead = [price for price in prices if price not in hits]
    row["targets"] = prices
    row["hit"] = hits
    row["next"] = ahead[0] if ahead else None
    if ahead:
        row["target"] = ahead[0]


def _write_open(
    row: dict[str, Any],
    snap: dict[str, Any],
    ticket: dict[str, Any],
    tickets: list[dict[str, Any]],
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    symbol: str,
) -> None:
    chart = str(row.get("chart") or snap.get("chart") or "")
    market = str(row.get("market") or "")
    side = str(ticket.get("side") or snap.get("side") or "")
    try:
        fill = float(ticket.get("price_open"))
    except (TypeError, ValueError):
        return
    try:
        ticket_stop = float(ticket.get("stop_loss") or 0)
    except (TypeError, ValueError):
        ticket_stop = 0.0
    try:
        ticket_target = float(ticket.get("take_profit") or 0)
    except (TypeError, ValueError):
        ticket_target = 0.0
    if ticket_target > 0:
        saved = [ticket_target]
    else:
        saved = []
    for price in list(snap.get("targets") or []) + list(snap.get("signal_targets") or []):
        try:
            value = float(price)
        except (TypeError, ValueError):
            continue
        if value > 0 and not any(abs(value - kept) <= 1e-6 for kept in saved):
            saved.append(value)
    if not saved and snap.get("target") is not None:
        try:
            saved = [float(snap["target"])]
        except (TypeError, ValueError):
            saved = []
    if not saved:
        saved = _guide_targets(symbol, side, fill, ticket_target, [], book)
    if ticket_target > 0 and not any(abs(ticket_target - kept) <= 1e-6 for kept in saved):
        saved.append(ticket_target)
    targets = saved
    protective = _stop_holds(side, ticket_stop, fill, bid, ask)
    work_stop = ticket_stop if protective else None
    work = {
        "chart": chart,
        "side": side,
        "reason": "OPEN",
        "entry": fill,
        "stop": work_stop,
        "risk_stop": work_stop,
        "target": targets[0] if targets else None,
        "targets": targets,
        "time": snap.get("time") or "",
        "tradeable": False,
        "state": "OPEN",
        "late": False,
        "market": market,
        "score_on": "M1",
        "harvest": "—",
        "open_ticket": int(ticket.get("ticket") or 0),
    }
    if work["targets"]:
        _guide(work, book, [], symbol, bid, ask, open_trade=True)
    _mark_hits(work, bid, ask)
    hits = [price for price in (work.get("hit") or [])]
    ahead = [price for price in (work.get("targets") or []) if price not in hits]
    bits = []
    if work.get("next") is not None:
        bits.append(f"Next {work['next']}.")
    if hits:
        bits.append("Hit " + ", ".join(str(price) for price in hits) + ".")
    if len(ahead) > 1:
        bits.append(f"Far {ahead[-1]}.")
    if not bits:
        bits.append("The ticket is open. No target is on it.")
    guide = str(work.get("guide") or "")
    work["note"] = (" ".join(bits) + (" " + guide if guide else "")).strip()
    row.clear()
    row.update(work)
