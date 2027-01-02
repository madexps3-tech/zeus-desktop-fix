"""The adviser picks the side. It does not send an order."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

FAST = ("XAUUSD", "XAGUSD", "BTCUSD", "WTI", "NG-C")
SLOW = ("EURUSD", "USDJPY", "NAS100", "GER40", "US30")
MAX_AGE = 120


def _when(stamp: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _fresh(bars: list[dict[str, Any]], now: datetime) -> bool:
    if not bars:
        return False
    moment = _when(str((bars[-1] or {}).get("time") or ""))
    if moment is None:
        return False
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return (now - moment).total_seconds() <= MAX_AGE


def read_swing(bars: list[dict[str, Any]] | None, now: datetime | None = None) -> str:
    """up, down, range, or unknown. Two bars on each side. The last five minutes are not read here."""
    from zeus3.v19.signals_engine import _trend, swings

    moment = now or datetime.now(timezone.utc)
    series = [bar for bar in (bars or []) if isinstance(bar, dict)]
    if not series or not _fresh(series, moment):
        return "unknown"
    closed = series[:-1] if len(series) > 1 else series
    trend = _trend(swings(closed))
    if trend == "UP":
        return "up"
    if trend == "DOWN":
        return "down"
    return "range"


def advise(symbol: str, bars_by_chart: dict[str, Any] | None, now: datetime | None = None) -> dict[str, Any]:
    """Fast pairs: the 5-minute swing is the side and the 15-minute swing is the day. Slow pairs: the 15-minute swing is the side."""
    name = str(symbol or "").upper()
    moment = now or datetime.now(timezone.utc)
    book = bars_by_chart if isinstance(bars_by_chart, dict) else {}
    m5 = book.get("M5") or []
    m15 = book.get("M15") or []
    if name in SLOW:
        return {"speed": "slow", "side": read_swing(m15, moment), "day": None}
    if name in FAST:
        return {"speed": "fast", "side": read_swing(m5, moment), "day": read_swing(m15, moment)}
    return {"speed": "fast", "side": "unknown", "day": "unknown"}


def _fade(row: dict[str, Any] | None) -> bool:
    if not isinstance(row, dict):
        return False
    if row.get("fade") is True or row.get("at_edge") is True:
        return False if row.get("chase") is True else True
    if row.get("chase") is True:
        return False
    reason = str(row.get("reason") or "").upper()
    if "CHASE" in reason or reason in {"BREAK", "PUSH"}:
        return False
    if reason in {"FADE", "RANGE"} or "FADE" in reason:
        return True
    return False


def day_line(reading: dict[str, Any] | None, side: str) -> str:
    """Written on the row. It does not refuse the trade."""
    found = reading if isinstance(reading, dict) else {}
    trade = str(side or "").upper()
    state = str(found.get("side") or "unknown")
    day = found.get("day")
    market = ""
    if found.get("speed") == "slow":
        if state == "up":
            market = "buy"
        elif state == "down":
            market = "sell"
    elif day == "up":
        market = "buy"
    elif day == "down":
        market = "sell"
    if not market or trade not in {"BUY", "SELL"}:
        return "day unknown"
    if (market == "buy" and trade == "BUY") or (market == "sell" and trade == "SELL"):
        return "with the day"
    return "against the day. Market still in a " + market


def structure_finished(row: dict[str, Any] | None) -> bool:
    """A side, an entry, and a stop. A quiet book does not refuse this."""
    if not isinstance(row, dict):
        return False
    if str(row.get("side") or "") not in {"BUY", "SELL"}:
        return False
    try:
        entry = float(row.get("entry"))
        stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
    except (TypeError, ValueError):
        return False
    return entry > 0 and stop > 0 and abs(entry - stop) > 0


def side_allows(reading: dict[str, Any] | None, side: str, row: dict[str, Any] | None = None) -> str | None:
    """None when this side may send. The sentence when it may not."""
    found = reading if isinstance(reading, dict) else {}
    state = str(found.get("side") or "unknown")
    day = found.get("day")
    trade = str(side or "").upper()
    if trade not in {"BUY", "SELL"} or state == "unknown":
        return "Advice. The adviser is unknown."
    if found.get("speed") == "fast":
        if day in (None, "", "unknown"):
            return "Advice. The adviser is unknown."
        if day == "range":
            return "Advice. Against the adviser."
        if day == "up" and state == "up" and trade == "BUY":
            return None
        if day == "down" and state == "down" and trade == "SELL":
            return None
        if state == "range" and _fade(row):
            if day == "up" and trade == "SELL":
                return "Advice. Against the adviser."
            if day == "down" and trade == "BUY":
                return "Advice. Against the adviser."
            return None
        return "Advice. Against the adviser."
    if state == "up":
        return None if trade == "BUY" else "Advice. Against the adviser."
    if state == "down":
        return None if trade == "SELL" else "Advice. Against the adviser."
    if _fade(row):
        return None
    return "Advice. Against the adviser."


def _outlook_block(text: str, side: str) -> str | None:
    low = str(text or "").strip().lower()
    if not low or low == "unknown":
        return "Advice. The brief is unknown."
    if "against" in low:
        return "Advice. The brief is against the side."
    up = "swing is up" in low
    down = "swing is down" in low
    if up and side == "SELL":
        return "Advice. The brief is against the side."
    if down and side == "BUY":
        return "Advice. The brief is against the side."
    if up or down or "range" in low:
        return None
    return "Advice. The brief is unknown."


def _spread(payload: dict[str, Any]) -> float | None:
    raw = payload.get("spread")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and float(raw) >= 0:
        return float(raw)
    quote = payload.get("quote") if isinstance(payload.get("quote"), dict) else {}
    try:
        bid = float(quote.get("bid"))
        ask = float(quote.get("ask"))
    except (TypeError, ValueError):
        return None
    if bid <= 0 or ask <= 0:
        return None
    return abs(ask - bid)


def auto_block(
    symbol: str,
    side: str,
    row: dict[str, Any] | None,
    payload: dict[str, Any] | None,
    entry: float | None = None,
    stop: float | None = None,
    now: datetime | None = None,
) -> str | None:
    """The auto gate. None means the order may be sent. A manual click does not call this."""
    body = payload if isinstance(payload, dict) else {}
    if body.get("matched") is False:
        return "Advice. No terminal match."
    if body.get("book_missing") is True:
        return "Advice. No book."
    flow = body.get("flow") if isinstance(body.get("flow"), dict) else {}
    hitting = str(flow.get("stepping") if flow.get("stepping") is not None else body.get("who_hitting") or "")
    if hitting in {"", "QUIET"} and not structure_finished(row):
        return "Advice. No one is hitting."
    price = entry
    if price is None and isinstance(row, dict):
        try:
            price = float(row.get("entry"))
        except (TypeError, ValueError):
            price = None
    risk_stop = stop
    if risk_stop is None and isinstance(row, dict):
        try:
            risk_stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        except (TypeError, ValueError):
            risk_stop = None
    spread = _spread(body)
    if spread is not None and price is not None and risk_stop is not None:
        risk = abs(float(price) - float(risk_stop))
        if risk > 0 and spread > risk:
            return "Advice. The spread is wider than the stop."
    return None
