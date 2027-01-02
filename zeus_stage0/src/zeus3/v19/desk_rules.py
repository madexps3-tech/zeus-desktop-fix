"""The confirmed desk. A refused row has no button. A shown row is not a win."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PUSH_HELD: dict[str, dict[str, Any]] = {}
_EXTREME_LOCK: dict[str, dict[str, Any]] = {}
_EXTREME_COOL: dict[str, dict[str, Any]] = {}
ORDER_CHARTS = {"EXTREME", "RESPONSIVE", "PUSH", "SCALP", "ICEBERG", "LEAVE", "PULLBACK", "INTERDAY", "UNFINISHED", "INTRADAY", "SWEEP", "SWING"}
BOOK_CHARTS = {"SCALP", "EXTREME", "SWEEP", "PULLBACK", "UNFINISHED", "ICEBERG", "LEAVE"}
_BOOK_PRIOR: dict[str, dict[float, tuple[float, float]]] = {}
AUTO_CHARTS: set[str] = set()
HOLD_BUTTONS = {"UNFINISHED", "INTERDAY", "RESPONSIVE", "INTRADAY"}
RETIRED_CHARTS = {"PRIOR", "BALANCE"}
FILE_SWITCH = {
    "SWEEP": "sweep",
    "PULLBACK": "pullback",
    "EXTREME": "extreme",
    "UNFINISHED": "unfinished",
    "ICEBERG": "ice",
}
USER_SWITCH = {"UNFINISHED", "SWEEP", "PULLBACK", "EXTREME", "ICEBERG", "SCALP", "RESPONSIVE", "SWING"}
STAYS_OFF = "The row stays off. It was not re-armed."
_REARM_LOGGED: set[str] = set()


def _engine():
    from zeus3.v19 import signals_engine as engine

    return engine


def book_line(view: dict[str, Any] | None) -> str:
    """The only book sentences. A missing book is not a flip and it is not chopping."""
    if not isinstance(view, dict) or not view.get("have"):
        return ""
    kind = str(view.get("kind") or "")
    hit = str(view.get("hit") or "")
    if kind == "split":
        return "The 5-second and the 60-second do not agree."
    if kind == "flip_up":
        return "Price is pushing up."
    if kind == "flip_down":
        return "Price is pushing down."
    if hit == "BUYERS" and kind == "wall":
        return "Wall above. Not a buy."
    if hit == "SELLERS" and kind == "wall":
        return "Wall below. Not a sell."
    if hit == "BUYERS":
        return "Buy coming. Not an order yet."
    if hit == "SELLERS":
        return "Sell coming. Not an order yet."
    return "Price is chopping. Not a trade."


def book_place(view: dict[str, Any] | None) -> str:
    """The same sentence, plus the wall price. The button still uses the short sentence."""
    line = book_line(view)
    if not line or not isinstance(view, dict):
        return line
    above = line in {"Wall above. Not a buy.", "Price is pushing up.", "Buy coming. Not an order yet."}
    below = line in {"Wall below. Not a sell.", "Price is pushing down.", "Sell coming. Not an order yet."}
    price = view.get("thick_ask") if above else view.get("thick_bid") if below else None
    size = view.get("thick_ask_size") if above else view.get("thick_bid_size") if below else None
    if not isinstance(price, (int, float)) or isinstance(price, bool):
        return line
    shown = format(float(price), ".2f")
    name = "offer" if above else "bid"
    if isinstance(size, (int, float)) and not isinstance(size, bool) and float(size) > 0:
        amount = format(float(size), ".0f") if float(size) >= 10 else format(float(size), ".1f")
        return line + " The " + name + " is " + shown + ", " + amount + " resting."
    return line + " The " + name + " is " + shown + "."


_BUY_BLOCK = {
    "Price is pushing down.",
    "Wall above. Not a buy.",
    "Sell coming. Not an order yet.",
    "Price is chopping. Not a trade.",
}
_SELL_BLOCK = {
    "Price is pushing up.",
    "Wall below. Not a sell.",
    "Buy coming. Not an order yet.",
    "Price is chopping. Not a trade.",
}


def gold_note_only(symbol: str, chart: str, line: str) -> bool:
    """A wall refuses the send. It does not stay as a note."""
    return False


def line_blocks(side: str, line: str) -> str:
    """The sentence that keeps this side's button off. No sentence means the book was not read."""
    if side == "BUY" and line in _BUY_BLOCK:
        return line
    if side == "SELL" and line in _SELL_BLOCK:
        return line
    return ""


GOLD = "XAUUSD"
WALL_NOTE = {"Wall above. Not a buy.", "Wall below. Not a sell."}
CLOCK_NOTE = "The 5-second and the 60-second do not agree."
_HELD_LINE: dict[str, dict[str, str]] = {}


def held_line(symbol: str, line: str) -> str:
    """The line that can move a button. A new sentence has to come back once. One fast tick does not."""
    slot = _HELD_LINE.setdefault(symbol, {"last": "", "held": ""})
    if not line:
        slot["last"] = ""
        slot["held"] = ""
        return ""
    if line == slot.get("last"):
        slot["held"] = line
    else:
        slot["last"] = line
    return str(slot.get("held") or "")


def _saved_view(symbol: str, book: dict[str, Any] | None, bid: float | None, ask: float | None) -> dict[str, Any]:
    """One read of the book. A second read of the same prices is not a new flip."""
    ready = book.get("depth_view") if isinstance(book, dict) else None
    if isinstance(ready, dict) and "kind" in ready:
        return ready
    view = _engine().depth_state(symbol, book, bid, ask)
    if isinstance(book, dict):
        book["depth_view"] = view
    return view


def manage_target(
    symbol: str,
    side: str,
    entry: float,
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
) -> dict[str, Any]:
    """At a thick wall the price has reached, bank. This does not move the target."""
    engine = _engine()
    ready = book.get("depth_view") if isinstance(book, dict) else None
    view = ready if isinstance(ready, dict) and ready.get("rows") else engine.depth_state(symbol, book, bid, ask)
    if not view.get("have") or side not in {"BUY", "SELL"}:
        return {"do": "none"}
    try:
        price = float(bid if side == "BUY" else ask)
        float(entry)
    except (TypeError, ValueError):
        return {"do": "none"}
    if price <= 0:
        return {"do": "none"}
    rows = [row for row in (view.get("rows") or []) if isinstance(row, tuple) and len(row) >= 3]
    pad = float(engine.PIP.get(symbol, 0.0) or 0.0) * 2.0
    if side == "BUY":
        sizes = [row[2] for row in rows if row[2] > 0]
        walls = sorted(row[0] for row in rows if sizes and row[0] >= price - pad and row[2] >= max(sizes) * 0.5)
    else:
        sizes = [row[1] for row in rows if row[1] > 0]
        walls = sorted((row[0] for row in rows if sizes and row[0] <= price + pad and row[1] >= max(sizes) * 0.5), reverse=True)
    if not walls:
        return {"do": "none"}
    first = float(walls[0])
    reached = abs(price - first) <= max(pad, 1e-6)
    if reached and str(view.get("kind") or "") == "wall":
        return {"do": "bank", "at": first}
    return {"do": "none"}


def _value_place(price: float | None, val: Any, poc: Any, vah: Any) -> str:
    """Where the entry sits. This is a note. It does not allow or block the order."""
    try:
        px = float(price) if price is not None else None
        low = float(val)
        mid = float(poc)
        high = float(vah)
    except (TypeError, ValueError):
        return ""
    if px is None or not (high > low > 0 and mid > 0):
        return ""
    if px < low:
        return "below value"
    if px < mid:
        return "below the point of control"
    if abs(px - mid) <= max(abs(mid) * 1e-6, 1e-8):
        return "at the point of control"
    if px <= high:
        return "above the point of control"
    return "above value"


def book_fact(
    symbol: str,
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    side: str = "",
    entry: float | None = None,
    target: float | None = None,
) -> dict[str, Any]:
    engine = _engine()
    view = engine.depth_state(symbol, book, bid, ask)
    thin = None
    if view.get("have") and side in {"BUY", "SELL"} and entry is not None and target is not None:
        thin = engine._path_thin(view, side, float(entry), float(target))
    source = book if isinstance(book, dict) else {}
    spread = None
    if isinstance(bid, (int, float)) and isinstance(ask, (int, float)) and not isinstance(bid, bool) and not isinstance(ask, bool):
        spread = round(abs(float(ask) - float(bid)), 5)
    depth_rows = len(view.get("rows") or []) if view.get("have") else 0
    day = str(source.get("day") or "")
    width = None
    try:
        high = float(source.get("vah"))
        low = float(source.get("val"))
        if high > low > 0:
            width = round(high - low, 5)
    except (TypeError, ValueError):
        width = None
    short = source.get("delta_5s")
    longer = source.get("delta_60s")
    agree = None
    if isinstance(short, (int, float)) and isinstance(longer, (int, float)) and not isinstance(short, bool) and not isinstance(longer, bool):
        agree = abs(float(short)) >= 10 and abs(float(longer)) >= 10 and ((float(short) > 0 and float(longer) > 0) or (float(short) < 0 and float(longer) < 0))
    px = entry
    if px is None and isinstance(bid, (int, float)) and isinstance(ask, (int, float)) and not isinstance(bid, bool) and not isinstance(ask, bool):
        px = (float(bid) + float(ask)) / 2.0
    return {
        "line": book_line(view),
        "kind": "missing" if not view.get("have") else str(view.get("kind") or ""),
        "hit": "" if not view.get("have") else str(view.get("hit") or ""),
        "delta_5s": short,
        "delta_60s": longer,
        "agree": agree,
        "thick_bid": view.get("thick_bid"),
        "thick_bid_size": view.get("thick_bid_size"),
        "thick_ask": view.get("thick_ask"),
        "thick_ask_size": view.get("thick_ask_size"),
        "path_thin": thin,
        "day": day,
        "width": width,
        "poc": source.get("poc"),
        "vah": source.get("vah"),
        "val": source.get("val"),
        "place": _value_place(px, source.get("val"), source.get("poc"), source.get("vah")),
        "spread": spread,
        "bid": None if not isinstance(bid, (int, float)) or isinstance(bid, bool) else float(bid),
        "ask": None if not isinstance(ask, (int, float)) or isinstance(ask, bool) else float(ask),
        "depth_rows": depth_rows,
    }


def _mbo_state(book: dict[str, Any] | None) -> str:
    source = book if isinstance(book, dict) else {}
    reason = str(source.get("reason") or "")
    present = "sweep_consumed" in source or bool(source.get("levels"))
    if not present:
        return "missing"
    if source.get("fresh") is True or reason == "MBO_LIVE":
        return "live"
    return "stale"


def _entry_book(
    symbol: str,
    side: str,
    entry: float,
    prior: dict[float, tuple[float, float]],
    book: dict[str, Any] | None,
    have: bool,
) -> dict[str, Any]:
    """Size at the entry, once. Not the ladder, and not each order."""
    engine = _engine()
    levels = dict(engine._DEPTH_PREV.get(symbol) or {}) if have else {}
    tick = float(engine.PIP.get(symbol, 0.0) or 0.0)
    found_price = None
    found: tuple[float, float] | None = None
    best: float | None = None
    for price, sizes in levels.items():
        try:
            gap = abs(float(price) - float(entry))
            bid_size = float(sizes[0])
            ask_size = float(sizes[1])
        except (TypeError, ValueError, IndexError):
            continue
        if tick > 0 and gap > tick + 1e-9:
            continue
        if tick <= 0 and gap > 1e-8:
            continue
        if best is None or gap < best:
            best = gap
            found_price = round(float(price), 5)
            found = (bid_size, ask_size)
    at_bid = None if found is None else found[0]
    at_ask = None if found is None else found[1]
    at_wall = None
    at_pulled = None
    if found is not None:
        index = 0 if side == "BUY" else 1
        size = found[index]
        largest = 0.0
        for sizes in levels.values():
            try:
                largest = max(largest, float(sizes[index]))
            except (TypeError, ValueError, IndexError):
                continue
        at_wall = bool(size > 0 and largest > 0 and size + 1e-9 >= largest * 0.5)
        old = prior.get(found_price) if found_price is not None else None
        if old is not None:
            try:
                previous = float(old[index])
            except (TypeError, ValueError, IndexError):
                previous = 0.0
            at_pulled = bool(previous > 0 and size + 1e-9 < previous * 0.7)
    mbo = _mbo_state(book)
    ice = book.get("iceberg") if isinstance(book, dict) and isinstance(book.get("iceberg"), dict) else None
    flags = mbo != "missing"
    return {
        "ladder": bool(have),
        "at_bid": at_bid,
        "at_ask": at_ask,
        "at_wall": at_wall,
        "at_pulled": at_pulled,
        "mbo": mbo,
        "sweep_consumed": bool(book.get("sweep_consumed")) if flags and isinstance(book, dict) else None,
        "size_pulled": bool(book.get("size_pulled")) if flags and isinstance(book, dict) else None,
        "iceberg_refresh": bool(book.get("iceberg_refresh")) if flags and isinstance(book, dict) else None,
        "iceberg_price": None if not isinstance(ice, dict) else ice.get("price"),
        "iceberg_side": "" if not isinstance(ice, dict) else str(ice.get("side") or ""),
        "iceberg_bid": None if not isinstance(ice, dict) else ice.get("bid_size"),
        "iceberg_ask": None if not isinstance(ice, dict) else ice.get("ask_size"),
        "iceberg_refills": None if not isinstance(ice, dict) else ice.get("refills"),
    }


def _remember_ladder(symbol: str, have: bool) -> None:
    engine = _engine()
    if not have:
        _BOOK_PRIOR[symbol] = {}
        return
    levels = engine._DEPTH_PREV.get(symbol) or {}
    kept: dict[float, tuple[float, float]] = {}
    for price, sizes in levels.items():
        try:
            kept[round(float(price), 5)] = (float(sizes[0]), float(sizes[1]))
        except (TypeError, ValueError, IndexError):
            continue
    _BOOK_PRIOR[symbol] = kept


def _price(book: dict[str, Any] | None, name: str) -> float | None:
    try:
        value = float((book or {}).get(name))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _prices(row: dict[str, Any]) -> tuple[float, float, float] | None:
    try:
        entry = float(row["entry"])
        stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row["stop"])
        target = row.get("target")
        if target is None:
            target = (row.get("targets") or [None])[0]
        target = float(target)
    except (TypeError, ValueError, IndexError):
        return None
    return entry, stop, target


def _at_extreme(symbol: str, price: float, level: float | None) -> bool:
    """Close enough to the unfinished price for this symbol's own minimum stop to fit."""
    engine = _engine()
    if level is None:
        return False
    room = float(engine.AUTO_STOP.get(symbol, (0.0, 0.0))[0] or 0.0)
    return room > 0 and abs(float(price) - float(level)) <= room + 1e-9


def _near(symbol: str, price: float, level: float | None) -> bool:
    engine = _engine()
    if level is None:
        return False
    step = float(engine.PIP.get(symbol, 0.0) or 0.0) * 5.0
    return step > 0 and abs(float(price) - float(level)) <= step + 1e-9


def _minimum(symbol: str, entry: float, stop: float) -> bool:
    engine = _engine()
    floor = float(engine.AUTO_STOP.get(symbol, (0.0, 0.0))[0] or 0.0)
    return floor > 0 and abs(entry - stop) + 1e-9 < floor


def _refuse(row: dict[str, Any], text: str) -> None:
    row["button"] = False
    row["tradeable"] = False
    row["auto_order"] = False
    row["chase_early"] = False
    if str(row.get("state") or "") not in {"OPEN", "LATE", "SHOWN"}:
        row["state"] = "SHOWN"
    note = str(row.get("note") or "")
    if text not in note:
        row["note"] = (note + " " + text).strip()


def _only(row: dict[str, Any], text: str) -> None:
    """One reason. A short stop is not also late, and it does not keep the button."""
    row["button"] = False
    row["tradeable"] = False
    row["auto_order"] = False
    row["late"] = False
    row["missed"] = False
    if str(row.get("state") or "") != "OPEN":
        row["state"] = "SHOWN"
    row["note"] = text


def _put(rows: list[dict[str, Any]], made: dict[str, Any]) -> None:
    chart = str(made.get("chart") or "")
    for index, row in enumerate(rows):
        if str(row.get("chart") or "") == chart:
            rows[index] = made
            return
    rows.append(made)


def _on_this_chart(symbol: str, side: str, entry: float, risk: float, book: dict[str, Any] | None) -> list[float]:
    """A target at least 1.5R. The unfinished price when that clears it, otherwise the next swing that does."""
    engine = _engine()
    chosen, _nearest, _kind = engine._ahead_target(symbol, side, entry, risk, book)
    if chosen is None:
        return []
    return [round(float(chosen), 5)]


def _extreme(
    symbol: str,
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
    market: str,
) -> dict[str, Any]:
    """Written once. A higher or lower print does not make another one. The next one on that side waits until price has left and come back."""
    engine = _engine()
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return engine._wait("EXTREME", "No live price. Not a trade.", market)
    mid = (float(bid) + float(ask)) / 2.0
    near = float(engine.AUTO_STOP.get(symbol, (0.0, 0.0))[0] or 0.0)
    if symbol == "XAUUSD":
        near = max(near, float(engine.GOLD_MIN_STOP))
    floor = near
    high = _price(book, "unfinished_high")
    low = _price(book, "unfinished_low")
    lock = _EXTREME_LOCK.get(symbol)
    if isinstance(lock, dict) and near > 0:
        level = float(lock["level"])
        side = str(lock["side"])
        neighbors = []
        if isinstance(book, dict):
            raw = book.get("_beside_low" if side == "BUY" else "_beside_high")
            if isinstance(raw, list):
                neighbors = list(raw)
        stop, _widened = engine.structure_stop(symbol, side, float(level), float(level), neighbors)
        old = float(lock.get("stop") or 0)
        if side == "BUY":
            stop = min(float(stop), float(level) - floor)
            if old > 0 and old < float(stop):
                stop = old
        else:
            stop = max(float(stop), float(level) + floor)
            if old > float(stop):
                stop = old
        lock["stop"] = float(stop)
        _EXTREME_LOCK[symbol] = lock
        failed = (side == "SELL" and mid > stop) or (side == "BUY" and mid < stop)
        left = (side == "SELL" and mid < level - near) or (side == "BUY" and mid > level + near)
        if failed:
            _EXTREME_LOCK.pop(symbol, None)
            _EXTREME_COOL[symbol] = {"side": side, "level": level}
            lock = None
        elif left:
            _EXTREME_LOCK.pop(symbol, None)
            lock = None
    cool = _EXTREME_COOL.get(symbol)
    if isinstance(cool, dict) and near > 0:
        level = float(cool["level"])
        side = str(cool["side"])
        away = (side == "SELL" and mid < level - near) or (side == "BUY" and mid > level + near)
        if away:
            _EXTREME_COOL.pop(symbol, None)
            cool = None
    cooled = str(cool.get("side")) if isinstance(cool, dict) else ""
    if not isinstance(lock, dict) and near > 0 and floor > 0:
        near_low = low is not None and 0 <= mid - float(low) <= near + 1e-9 and cooled != "BUY"
        near_high = high is not None and 0 <= float(high) - mid <= near + 1e-9 and cooled != "SELL"
        if near_low and near_high:
            if abs(mid - float(low)) <= abs(float(high) - mid):
                near_high = False
            else:
                near_low = False
        if near_low and low is not None:
            level = float(low)
            lock = {"side": "BUY", "level": level, "entry": level, "stop": level - floor}
            _EXTREME_LOCK[symbol] = lock
        elif near_high and high is not None:
            level = float(high)
            lock = {"side": "SELL", "level": level, "entry": level, "stop": level + floor}
            _EXTREME_LOCK[symbol] = lock
    if not isinstance(lock, dict):
        return engine._wait("EXTREME", "Waiting for the unfinished high or the unfinished low. Not a trade.", market)
    side = str(lock["side"])
    level = float(lock["level"])
    entry = float(lock["entry"])
    neighbors = []
    if isinstance(book, dict):
        raw = book.get("_beside_low" if side == "BUY" else "_beside_high")
        if isinstance(raw, list):
            neighbors = list(raw)
    stop, _widened = engine.structure_stop(symbol, side, float(level), float(level), neighbors)
    old = float(lock.get("stop") or 0)
    if side == "BUY":
        stop = min(float(stop), float(level) - floor)
        if old > 0 and old < float(stop):
            stop = old
    else:
        stop = max(float(stop), float(level) + floor)
        if old > float(stop):
            stop = old
    lock["stop"] = float(stop)
    _EXTREME_LOCK[symbol] = lock
    risk = abs(entry - stop)
    chosen, nearest, _kind = engine._ahead_target(symbol, side, entry, risk, book)
    held = str((book or {}).get("_held_line") or "")
    hit = engine.who_hitting(book if isinstance(book, dict) else None)
    agrees = (side == "BUY" and hit == "BUYERS") or (side == "SELL" and hit == "SELLERS")
    view_line = book_line(engine.depth_state(symbol, book, bid, ask)) if isinstance(book, dict) else ""
    wall_line = "Wall below. Not a sell." if side == "SELL" else "Wall above. Not a buy."
    wall = held == wall_line or view_line == wall_line
    clocks = held == CLOCK_NOTE or view_line == CLOCK_NOTE
    live = float(ask if side == "BUY" else bid)
    ahead = []
    if chosen is not None:
        ahead.append(float(chosen))
    if nearest is not None:
        ahead.append(float(nearest))
    pays = engine.either_pays(side, live, float(stop), ahead) if ahead else False
    button = chosen is not None
    market_on = bool(agrees) and not wall and button and pays
    shown = chosen if chosen is not None else nearest
    text = "One extreme order at the unfinished " + ("low." if side == "BUY" else "high.") + " The stop is the further of the minimum and the candle next to it."
    if chosen is None:
        if shown is None:
            text += " Neither target pays 1.5R. Not a trade."
        else:
            near_r = abs(float(shown) - entry) / risk if risk > 0 else 0.0
            text += (
                " The nearest price is "
                + format(round(float(shown), 5), ".5f")
                + " "
                + format(round(near_r, 2), ".2f")
                + "R. Neither target pays 1.5R. Not a trade."
            )
    elif market_on:
        text += " Who is hitting agrees, and 1.5R is still there. One market."
    else:
        text += " The limit is on only while the book is defending that price. It comes off when the book turns. The market stays off until who is hitting agrees and 1.5R is still there."
    if wall:
        text += " " + wall_line
    elif clocks:
        text += " The clocks do not agree. They do not decide."
    ratio = None if shown is None or risk <= 0 else round(abs(float(shown) - entry) / risk, 2)
    return {
        "chart": "EXTREME",
        "side": side,
        "reason": "EXTREME",
        "r": ratio,
        "decision": "—",
        "note": text,
        "book_line": held,
        "state": "READY" if button else "SHOWN",
        "tradeable": button,
        "button": button,
        "market_on": market_on,
        "auto_order": False,
        "entry": round(entry, 5),
        "limit_entry": round(entry, 5),
        "stop": round(stop, 5),
        "risk_stop": round(stop, 5),
        "target": None if shown is None else round(float(shown), 5),
        "targets": [] if not button or shown is None else [round(float(shown), 5)],
        "market": market,
        "score_on": "M1",
        "zone": round(level, 5),
    }


def _hold_push(
    symbol: str,
    live: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
) -> dict[str, Any] | None:
    engine = _engine()
    if isinstance(live, dict) and live.get("side") and live.get("entry") is not None:
        _PUSH_HELD[symbol] = dict(live)
        return dict(live)
    held = _PUSH_HELD.get(symbol)
    if not isinstance(held, dict) or not held.get("side") or held.get("entry") is None:
        return None
    side = str(held.get("side") or "")
    try:
        entry = float(held["entry"])
        stop = float(held.get("risk_stop") if held.get("risk_stop") is not None else held["stop"])
        target = float(held.get("target"))
    except (TypeError, ValueError):
        _PUSH_HELD.pop(symbol, None)
        return None
    if engine._first_printed(side, target, bid, ask) or engine._left_entry(side, entry, stop, bid, ask, spread):
        _PUSH_HELD.pop(symbol, None)
        return None
    if engine._stop_was_traded(held, bid, ask):
        _PUSH_HELD.pop(symbol, None)
        return None
    return dict(held)


def already_sent(symbol: str, chart: str, side: str, entry: float) -> bool:
    engine = _engine()
    try:
        import json

        state = json.loads(engine.STATE.read_text(encoding="utf-8"))
    except (OSError, Exception):
        return False
    sent = state.get("sent_keys") if isinstance(state.get("sent_keys"), dict) else {}
    return "|".join((str(symbol), str(chart), str(side), str(round(float(entry), 5)))) in sent


def remember_send(symbol: str, chart: str, side: str, entry: float) -> bool:
    """True when this is the first send. False when the same signal was already sent."""
    engine = _engine()
    state = engine._load_state()
    sent = state.setdefault("sent_keys", {})
    key = "|".join((str(symbol), str(chart), str(side), str(round(float(entry), 5))))
    if key in sent:
        return False
    from datetime import datetime, timezone

    sent[key] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    engine._save_state(state)
    return True


def forget_send(symbol: str, chart: str, side: str, entry: float) -> None:
    """The live line was not kept. The same send can be written on the next try."""
    engine = _engine()
    state = engine._load_state()
    sent = state.get("sent_keys")
    if not isinstance(sent, dict):
        return
    key = "|".join((str(symbol), str(chart), str(side), str(round(float(entry), 5))))
    if key not in sent:
        return
    sent.pop(key, None)
    engine._save_state(state)


def _switch_file() -> dict[str, bool]:
    """The five auto switches. Off until the file says on. Ice uses the switch it already had."""
    found = {"sweep": False, "pullback": False, "extreme": False, "unfinished": False, "ice": False}
    try:
        from zeus3.v19.telegram_alert import ice_enabled

        found["ice"] = bool(ice_enabled())
    except Exception:
        pass
    try:
        for line in (Path.cwd() / "row_switches.txt").read_text(encoding="utf-8").splitlines():
            if "=" not in line:
                continue
            name, value = line.split("=", 1)
            name = name.strip().lower()
            if name in {"sweep", "pullback", "extreme", "unfinished"}:
                found[name] = value.strip().lower() == "on"
    except OSError:
        pass
    return found


def _user_on(symbol: str) -> list[str]:
    try:
        from zeus3.v19.private_book import load_config

        picked = (load_config().get("symbol_rows") or {}).get(str(symbol or "").upper()) or []
    except Exception:
        return []
    if isinstance(picked, str):
        picked = [picked]
    return [str(name) for name in picked]


def switch_allows(symbol: str, chart: str) -> bool | None:
    """None when this chart has no switch. False only when the user left that symbol's switch off."""
    name = str(chart or "").upper()
    if name not in USER_SWITCH:
        return None
    return name in _user_on(symbol)


def sweep_is_done(symbol: str, row: dict[str, Any]) -> bool:
    """A SWEEP_DONE on this swing. A different swing is not this one."""
    if str(row.get("chart") or "").upper() != "SWEEP":
        return False
    side = str(row.get("side") or "")
    if side not in {"BUY", "SELL"}:
        return False
    engine = _engine()
    swing = engine._sweep_px(row)
    if swing is None:
        return False
    key = "|".join((str(symbol or "").upper(), side, str(swing)))
    finished = engine._load_state().get("sweep_finished") or []
    return key in finished


def swing_is_done(symbol: str, row: dict[str, Any]) -> bool:
    """A finished 4-hour break. A different swing is not this one."""
    if str(row.get("chart") or "").upper() != "SWING":
        return False
    side = str(row.get("side") or "")
    if side not in {"BUY", "SELL"}:
        return False
    raw = row.get("level")
    if raw is None:
        raw = row.get("entry")
    try:
        level = round(float(raw), 5)
    except (TypeError, ValueError):
        return False
    key = "|".join((str(symbol or "").upper(), side, str(level)))
    finished = _engine()._load_state().get("swing_finished") or []
    return key in finished


def note_stays_off(symbol: str, chart: str) -> None:
    """One line per row. A later pass that would have armed it does not write again."""
    name = str(symbol or "").upper()
    label = str(chart or "").upper()
    key = name + "|" + label
    if not name or not label or key in _REARM_LOGGED:
        return
    _REARM_LOGGED.add(key)
    try:
        from zeus3.v19.signals_engine import LIVE_LOG

        line = {
            "event": "OFF",
            "symbol": name,
            "chart": label,
            "note": STAYS_OFF,
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        }
        with LIVE_LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line) + "\n")
    except OSError:
        pass


def hold_switches(symbol: str, rows: list[dict[str, Any]]) -> None:
    """A finished sweep or swing stays off. The switch does not take the button away."""
    for row in rows:
        if not isinstance(row, dict):
            continue
        chart = str(row.get("chart") or "")
        done = sweep_is_done(symbol, row) or swing_is_done(symbol, row)
        if not done:
            continue
        row["button"] = False
        row["auto_order"] = False
        row["tradeable"] = False
        if chart.upper() == "SWEEP":
            row["sweep_arm"] = False
            row["sweep_place"] = False
            if str(row.get("sweep_live") or "") == "ready":
                row["sweep_live"] = "done"


def _value_target(symbol: str, side: str, entry: float, book: dict[str, Any] | None) -> float | None:
    """VAL or POC, the nearer one on the trade side."""
    engine = _engine()
    area = engine._value_area(book, entry, symbol) if isinstance(book, dict) else None
    prices: list[float] = []
    if area is not None:
        prices.extend((float(area[0]), float(area[1])))
    elif isinstance(book, dict):
        for name in ("val", "poc"):
            try:
                price = float(book.get(name))
            except (TypeError, ValueError):
                continue
            if price > 0:
                prices.append(price)
    ahead = [price for price in prices if (side == "BUY" and price > entry) or (side == "SELL" and 0 < price < entry)]
    if not ahead:
        return None
    ahead.sort(reverse=(side == "SELL"))
    return round(ahead[0], 5)


def _next_zone(symbol: str, side: str, entry: float, stop: float, book: dict[str, Any] | None) -> float | None:
    engine = _engine()
    risk = abs(float(entry) - float(stop))
    chosen, nearest, _kind = engine._ahead_target(symbol, side, float(entry), risk, book)
    price = chosen if chosen is not None else nearest
    if price is None:
        return None
    return round(float(price), 5)


def _tail(side: str, level: float, bid: float | None, ask: float | None) -> bool:
    """Price printed the extreme and came back. A close through it is not a tail."""
    if side == "SELL" and isinstance(bid, (int, float)) and not isinstance(bid, bool):
        return float(bid) < float(level)
    if side == "BUY" and isinstance(ask, (int, float)) and not isinstance(ask, bool):
        return float(ask) > float(level)
    return False


def _near_zone(side: str, entry: float, book: dict[str, Any] | None) -> float | None:
    """The nearest zone ahead. A farther zone that pays 1.5R is not this one."""
    engine = _engine()
    prices: list[float] = []
    unfinished = engine._listed(book, "unfinished_high" if side == "BUY" else "unfinished_low")
    if unfinished is not None and not engine._is_yesterday(float(unfinished), book):
        prices.append(float(unfinished))
    for level in engine._chart_swings(book, side):
        if not engine._is_yesterday(float(level), book):
            prices.append(float(level))
    ahead = [price for price in prices if (side == "BUY" and price > entry) or (side == "SELL" and 0 < price < entry)]
    if not ahead:
        return None
    ahead.sort(reverse=(side == "SELL"))
    return round(ahead[0], 5)


def _book_seen(book: dict[str, Any] | None) -> bool:
    """A clock or a size flag. Without one, the book has not decided."""
    if not isinstance(book, dict):
        return False
    if "absorption" in book or "size_pulled" in book:
        return True
    return book.get("delta_60s") is not None or book.get("delta_5s") is not None


def _shape_book_rows(
    symbol: str,
    rows: list[dict[str, Any]],
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
) -> None:
    """Unfinished and sweep ask the book before the order. Extreme is a fade, and a later break drops it."""
    if not _book_seen(book):
        for row in rows:
            if not isinstance(row, dict):
                continue
            chart = str(row.get("chart") or "")
            side = str(row.get("side") or "")
            if chart not in {"UNFINISHED", "SWEEP", "EXTREME"} or side not in {"BUY", "SELL"}:
                continue
            if str(row.get("sweep_live") or "") == "done":
                continue
            _refuse(row, "The book was not read. Neither is clear. No trade.")
        return
    engine = _engine()
    play = engine.book_play(book if isinstance(book, dict) else None)
    hit = engine.who_hitting(book if isinstance(book, dict) else None)
    pulled = bool(isinstance(book, dict) and book.get("size_pulled"))
    for row in rows:
        if not isinstance(row, dict):
            continue
        chart = str(row.get("chart") or "")
        side = str(row.get("side") or "")
        if chart not in {"UNFINISHED", "SWEEP", "EXTREME"} or side not in {"BUY", "SELL"}:
            continue
        if str(row.get("sweep_live") or "") == "done":
            continue
        try:
            entry = float(row.get("limit_entry") if row.get("limit_entry") is not None else row.get("entry"))
            stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        except (TypeError, ValueError):
            continue
        if chart == "SWEEP":
            try:
                wick = float(row.get("wick"))
            except (TypeError, ValueError):
                wick = 0.0
            if wick > 0:
                entry = wick
        if chart == "EXTREME":
            level = float(row.get("level") or entry)
            if play == "break" or not _tail(side, level, bid, ask):
                _refuse(row, "The extreme broke. The row is off." if play == "break" else "No tail. Not a trade.")
                row["market_on"] = False
                continue
            if play != "fade":
                _refuse(row, "Neither is clear. No trade.")
                row["market_on"] = False
                continue
            target = _near_zone(side, entry, book)
            if target is None:
                _refuse(row, "No near zone. Not a trade.")
                continue
            row["book_play"] = "hold"
            row["order_mode"] = "LIMIT"
            row["button"] = True
            row["tradeable"] = True
            row["market_on"] = False
            row["target"] = target
            row["targets"] = [target]
            note = str(row.get("note") or "")
            line = "Fade. Limit at the rejection. Target is the near zone."
            if line not in note:
                row["note"] = (note + " " + line).strip()
            continue
        if play == "fade":
            target = _value_target(symbol, side, entry, book)
            if target is None:
                _refuse(row, "No value target. No trade.")
                continue
            row["book_play"] = "hold"
            row["order_mode"] = "LIMIT"
            row["button"] = True
            row["tradeable"] = True
            row["market_on"] = False
            row["target"] = target
            row["targets"] = [target]
            if chart == "SWEEP":
                row["limit_entry"] = round(entry, 5)
            line = "Fade. Limit at the level. Target is the value."
        elif play == "break":
            agrees = pulled or (side == "BUY" and hit == "BUYERS") or (side == "SELL" and hit == "SELLERS")
            target = _next_zone(symbol, side, entry, stop, book)
            if not agrees or target is None:
                _refuse(row, "The break is not confirmed. No trade.")
                continue
            row["book_play"] = "break"
            row["order_mode"] = "MARKET"
            row["button"] = True
            row["tradeable"] = True
            row["market_on"] = True
            row["target"] = target
            row["targets"] = [target]
            if chart == "SWEEP":
                row["limit_entry"] = round(entry, 5)
            line = "Break. One market. Target is the next zone."
        else:
            _refuse(row, "Neither is clear. No trade.")
            continue
        note = str(row.get("note") or "")
        if line not in note:
            row["note"] = (note + " " + line).strip()


def enforce_desk(
    symbol: str,
    rows: list[dict[str, Any]],
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
) -> None:
    engine = _engine()
    if isinstance(book, dict):
        live = book_line(_saved_view(symbol, book, bid, ask))
        book["_live_line"] = live
        book["_held_line"] = held_line(symbol, live)
    market = next((str(row.get("market") or "") for row in rows if row.get("market")), "")
    intra = next((row for row in rows if str(row.get("chart") or "") == "INTRADAY"), None)
    live_push = intra if isinstance(intra, dict) and (intra.get("push") or str(intra.get("reason") or "") == "PUSH") else None
    held = _hold_push(symbol, live_push, bid, ask, spread)
    if isinstance(held, dict) and held.get("side"):
        push = dict(held)
        push["chart"] = "PUSH"
        push["reason"] = "PUSH"
        push["push"] = True
        push["tradeable"] = False
        push["auto_order"] = False
        push["market"] = market or push.get("market") or ""
        prices = _prices(push)
        multiple = None
        if prices is not None and abs(prices[0] - prices[1]) > 0:
            multiple = abs(prices[2] - prices[0]) / abs(prices[0] - prices[1])
        tight = prices is not None and _minimum(symbol, prices[0], prices[1])
        under = multiple is None or multiple + 1e-9 < engine.BUTTON_R
        push["button"] = False
        push["state"] = "SHOWN"
        if tight:
            push["note"] = "The stop is under the minimum. Not a trade."
        elif under:
            push["note"] = "Price is chopping. Not a trade." if str(market).upper() == "RANGE" else "The next swing is under 1.5R. Not a trade."
        else:
            push["button"] = True
            push["tradeable"] = True
            push["auto_order"] = True
            push["state"] = "READY"
            push["note"] = "Close back out of a middle swing. The stop is the wick."
        push["book_line"] = book_line(engine.depth_state(symbol, book, bid, ask))
        _put(rows, push)
    else:
        _put(rows, engine._wait("PUSH", "No close back out of a middle swing. Not a trade.", market))
    _put(rows, _extreme(symbol, book, bid, ask, spread, market))
    extreme = next((row for row in rows if str(row.get("chart") or "") == "EXTREME"), None)
    extreme_live = (
        isinstance(extreme, dict)
        and bool(extreme.get("button"))
        and str(extreme.get("side") or "") in {"BUY", "SELL"}
    )
    for row in rows:
        chart = str(row.get("chart") or "")
        if str(row.get("state") or "") == "OPEN" or str(row.get("reason") or "") == "OPEN":
            row["button"] = False
            row["auto_order"] = False
            continue
        if row.get("chase_early"):
            row["button"] = False
            row["tradeable"] = False
            row["auto_order"] = False
            row["state"] = "SHOWN"
            continue
        if chart in RETIRED_CHARTS:
            row["button"] = False
            row["tradeable"] = False
            row["auto_order"] = False
            if row.get("side") and str(row.get("state") or "") in {"READY", "HIGH RISK"}:
                row["state"] = "SHOWN"
            note = str(row.get("note") or "")
            if row.get("side") and "Not an order" not in note and "Not a trade" not in note:
                row["note"] = (note + " Not an order.").strip()
            continue
        if chart not in ORDER_CHARTS or chart in {"EXTREME", "PUSH"}:
            if chart not in ORDER_CHARTS:
                row["button"] = False
                row["auto_order"] = False
            continue
        if chart == "ICEBERG" and symbol not in engine.ICE_ONLY and symbol not in engine.ICE_AUTO:
            _refuse(row, "Iceberg auto is Nasdaq, oil, silver, and bitcoin.")
            continue
        if chart == "PULLBACK" and str(row.get("pull_live") or "") != "ready":
            row["button"] = False
            row["tradeable"] = False
            row["auto_order"] = False
            continue
        if chart == "SWEEP" and str(row.get("sweep_live") or "") != "ready":
            row["button"] = False
            row["tradeable"] = False
            row["auto_order"] = False
            continue
        if chart not in HOLD_BUTTONS and (row.get("late") or row.get("missed") or str(row.get("state") or "") == "LATE"):
            _refuse(row, "Entry is late. Not an order.")
            continue
        if not row.get("side") or row.get("entry") is None:
            row["button"] = False
            row["auto_order"] = False
            continue
        prices = _prices(row)
        if prices is None:
            _refuse(row, "Not a trade.")
            continue
        entry, stop, target = prices
        if symbol == "XAUUSD" and chart in {"INTERDAY", "RESPONSIVE"} and _minimum(symbol, entry, stop):
            _only(row, "The stop is under $2. Not a trade.")
            continue
        if symbol == "XAUUSD" and chart != "SCALP" and _minimum(symbol, entry, stop):
            wick = abs(float(entry) - float(stop))
            if not (chart == "UNFINISHED" and wick + 1e-9 < 1.70):
                side_now = str(row.get("side") or "")
                stop = engine._gold_stop(side_now, entry, stop)
                row["stop"] = stop
                if row.get("risk_stop") is not None:
                    row["risk_stop"] = stop
                if chart == "UNFINISHED":
                    row["wick_half"] = True
                    text = "The wick stop was at least $1.70 and inside $2. The stop is $2."
                else:
                    text = "The wick stop was inside $2. The stop is $2."
                note = str(row.get("note") or "")
                if text not in note:
                    row["note"] = (note + " " + text).strip()
        risk = abs(entry - stop)
        if not (symbol == "XAUUSD" and chart == "SCALP") and not (chart == "ICEBERG" and symbol in engine.ICE_AUTO) and _minimum(symbol, entry, stop):
            _only(row, "The stop is under the minimum. Not a trade.")
            continue
        if chart in HOLD_BUTTONS:
            side = str(row.get("side") or "")
            live = ask if side == "BUY" else bid
            if not isinstance(live, (int, float)) or isinstance(live, bool) or float(live) <= 0:
                live = entry
            else:
                live = float(live)
            ladder: list[float] = []
            for raw in list(row.get("targets") or []) + [row.get("target")]:
                try:
                    price = float(raw)
                except (TypeError, ValueError):
                    continue
                if side == "BUY" and not price > entry:
                    continue
                if side == "SELL" and not (0 < price < entry):
                    continue
                if any(abs(price - kept) <= 1e-8 for kept in ladder):
                    continue
                ladder.append(price)
            if side == "BUY":
                ladder.sort()
            else:
                ladder.sort(reverse=True)
            if not ladder:
                _refuse(row, "Not a trade.")
                continue
            first = ladder[0]
            if (side == "BUY" and live <= stop) or (side == "SELL" and live >= stop):
                _refuse(row, "The stop has printed. Not an order.")
                continue
            if (side == "BUY" and live >= first) or (side == "SELL" and live <= first):
                _refuse(row, "The first target has printed. Not an order.")
                continue
            if not engine.either_pays(side, live, stop, ladder[:2]):
                _refuse(row, "Neither target pays 1.5R from this price. Not an order.")
                continue
            if already_sent(symbol, chart, side, entry):
                _refuse(row, "The same signal was already sent.")
                continue
            row["target"] = round(first, 5)
            row["targets"] = [round(price, 5) for price in ladder]
            row["next"] = None
            row["r"] = round(abs(first - entry) / risk, 2) if risk > 0 else None
            row["late"] = False
            row["missed"] = False
            row["tradeable"] = True
            row["button"] = True
            if str(row.get("state") or "") == "LATE":
                row["state"] = "READY"
            if len(ladder) > 1 and not engine.live_pays(side, live, stop, first):
                extra = " The nearest level is under 1.5R. The next one keeps the button. The first target is still the exit."
                note = str(row.get("note") or "")
                if "keeps the button" not in note:
                    row["note"] = (note + extra).strip()
            row["auto_order"] = chart in AUTO_CHARTS
            continue
        floor = 1.0 if (chart == "ICEBERG" and symbol in engine.ICE_AUTO) or chart == "SWEEP" else (1.5 if chart == "SCALP" and symbol == "XAUUSD" else (engine.SCALP_R if chart == "SCALP" else engine.BUTTON_R))
        side = str(row.get("side") or "")
        ladder: list[float] = []
        raw_levels = list(row.get("targets") or [])
        if row.get("target") is not None:
            raw_levels.append(row.get("target"))
        for raw in raw_levels:
            try:
                price = float(raw)
            except (TypeError, ValueError):
                continue
            if side == "BUY" and not price > entry:
                continue
            if side == "SELL" and not (0 < price < entry):
                continue
            if any(abs(price - kept) <= 1e-8 for kept in ladder):
                continue
            ladder.append(price)
        if side == "BUY":
            ladder.sort()
        else:
            ladder.sort(reverse=True)
        picked = None
        if risk > 0:
            for price in ladder:
                if abs(price - entry) / risk + 1e-9 >= floor:
                    picked = price
                    break
        if picked is not None:
            target = picked
            further = [
                round(price, 5)
                for price in ladder
                if (price > picked if side == "BUY" else price < picked)
            ]
            row["target"] = round(picked, 5)
            row["targets"] = [round(picked, 5)] + further
            row["r"] = round(abs(picked - entry) / risk, 2)
            if ladder and abs(ladder[0] - picked) > 1e-8:
                word = "1R" if chart == "SCALP" else "1.5R"
                row["note"] = (
                    str(row.get("note") or "")
                    + " The nearest level is under "
                    + word
                    + ". The target is the next one, "
                    + format(round(picked, 5), ".5f")
                    + "."
                ).strip()
        reward = abs(target - entry)
        if risk <= 0 or reward / risk + 1e-9 < floor:
            if chart == "SCALP" or chart == "SWEEP" or (chart == "ICEBERG" and symbol in engine.ICE_AUTO):
                _refuse(row, "The first target is under 1R. Not a trade.")
            else:
                _refuse(row, "The first target is under 1.5R. Not a trade.")
            continue
        if already_sent(symbol, chart, str(row.get("side") or ""), entry):
            _refuse(row, "The same signal was already sent.")
            continue
        row["button"] = True
        if chart == "ICEBERG" and symbol in engine.ICE_AUTO and row.get("ice_order") in {"limit", "market"}:
            row["auto_order"] = True
        elif not (chart == "EXTREME" and row.get("auto_order") is False):
            row["auto_order"] = chart in AUTO_CHARTS
    live = str(book.get("_live_line") or "") if isinstance(book, dict) else ""
    confirmed = str(book.get("_held_line") or "") if isinstance(book, dict) else ""
    for row in rows:
        chart = str(row.get("chart") or "")
        if chart not in ORDER_CHARTS or not row.get("button"):
            continue
        if row.get("book_scalp"):
            continue
        if str(row.get("chart") or "") == "ICEBERG":
            continue
        if chart in {"PULLBACK", "SWEEP"}:
            row["auto_order"] = True
            continue
        side = str(row.get("side") or "")
        if confirmed:
            blocked = line_blocks(side, confirmed)
        elif live:
            blocked = line_blocks(side, live)
        else:
            blocked = ""
        if blocked and chart in {"EXTREME", "UNFINISHED"}:
            row["market_on"] = False
            continue
    _session_gate(symbol, rows, book)
    try:
        from zeus3.v19.book_amend import apply_gates

        apply_gates(symbol, rows, book, bid, ask, spread)
    except Exception:
        pass
    _shape_book_rows(symbol, rows, book, bid, ask)
    hold_switches(symbol, rows)
    rows[:] = [row for row in rows if str(row.get("chart") or "") not in RETIRED_CHARTS]


def _agree(book: dict[str, Any] | None, side: str) -> bool:
    """Both clocks the same way, and more than 10 contracts. Opposite clocks are not agreement."""
    if not isinstance(book, dict) or side not in {"BUY", "SELL"}:
        return False
    short = book.get("delta_5s")
    longer = book.get("delta_60s")
    if isinstance(short, bool) or isinstance(longer, bool):
        return False
    if not isinstance(short, (int, float)) or not isinstance(longer, (int, float)):
        return False
    if abs(float(short)) < 10 or abs(float(longer)) < 10 or float(short) * float(longer) <= 0:
        return False
    if side == "BUY":
        return float(short) > 0 and float(longer) > 0
    return float(short) < 0 and float(longer) < 0


def _accepted_side(rows: list[dict[str, Any]], book: dict[str, Any] | None) -> str:
    """The first close outside value, and only while who is hitting agrees. The clocks do not decide."""
    engine = _engine()
    hit = engine.who_hitting(book)
    for row in rows:
        if str(row.get("chart") or "") != "LEAVE" or not row.get("button"):
            continue
        side = str(row.get("side") or "")
        note = str(row.get("note") or "")
        if "left the value area" not in note or "Not a trade" in note:
            continue
        if side == "BUY" and hit == "BUYERS":
            return side
        if side == "SELL" and hit == "SELLERS":
            return side
    return ""


def _session_gate(symbol: str, rows: list[dict[str, Any]], book: dict[str, Any] | None) -> None:
    """The day turns the wrong row off. Acceptance turns the fade off before the word changes."""
    day = str(book.get("day") or "") if isinstance(book, dict) else ""
    accepted = _accepted_side(rows, book)
    if isinstance(book, dict):
        book["accepted"] = accepted
    loud = None
    if isinstance(book, dict):
        try:
            loud = float(book.get("_loud_bar"))
        except (TypeError, ValueError):
            loud = None
        if loud is not None and loud <= 0:
            loud = None
    for row in rows:
        if str(row.get("state") or "") == "OPEN" or str(row.get("reason") or "") == "OPEN":
            continue
        chart = str(row.get("chart") or "")
        side = str(row.get("side") or "")
        if chart == "INTRADAY":
            _refuse(row, "Intraday is not the order. Interday holds it.")
            continue


def _on_side(side: str, entry: float, prices: list[float]) -> list[float]:
    """Every target on the trade side, nearest first. The same price is kept once."""
    kept: list[float] = []
    seen: set[float] = set()
    for price in prices:
        if price in seen:
            continue
        seen.add(price)
        if side == "BUY" and price > entry:
            kept.append(price)
        elif side == "SELL" and 0 < price < entry:
            kept.append(price)
    kept.sort(reverse=(side == "SELL"))
    return kept


def _quote_ok(bid: Any, ask: Any) -> bool:
    return (
        isinstance(bid, (int, float))
        and isinstance(ask, (int, float))
        and not isinstance(bid, bool)
        and not isinstance(ask, bool)
        and float(bid) > 0
        and float(ask) > 0
    )


def _forward_levels(watch: dict[str, Any], bid: float, ask: float) -> list[str]:
    """What price printed after the signal was shown. This is not a fill.

    The first quote already through a target or the stop is LATE. Nothing is awarded.
    A target and the stop on the same quote is not a win and not a loss.
    Every later target that prints is kept, nearest first, until the stop.
    """
    side = str(watch.get("side") or "")
    targets = [float(price) for price in (watch.get("targets") or [])]
    stop = float(watch["stop"])
    done = {int(n) for n in (watch.get("done") or [])}

    def at_target(price: float) -> bool:
        if side == "BUY":
            return float(bid) >= price
        return float(ask) <= price

    def at_stop() -> bool:
        if side == "BUY":
            return float(bid) <= stop
        return float(ask) >= stop

    if watch.get("closed"):
        return []
    if not watch.get("armed"):
        if at_stop() or any(at_target(price) for price in targets):
            watch["armed"] = True
            watch["closed"] = True
            return ["LATE"]
        watch["armed"] = True
        return []
    _remember_favor(watch, float(bid), float(ask))
    if at_stop():
        watch["closed"] = True
        fresh = [i for i, price in enumerate(targets) if i not in done and at_target(price)]
        if fresh:
            watch["same_quote"] = True
            return ["SAME"]
        return ["SL"]
    names: list[str] = []
    for i, price in enumerate(targets):
        if i in done or not at_target(price):
            continue
        done.add(i)
        names.append(f"TP{i + 1}")
    watch["done"] = sorted(done)
    return names


def _remember_favor(watch: dict[str, Any], bid: float, ask: float) -> None:
    """How far price went the right way. A later stop does not wipe it."""
    try:
        entry = float(watch.get("entry"))
    except (TypeError, ValueError):
        return
    side = str(watch.get("side") or "")
    if side == "BUY":
        favor = float(bid) - entry
    elif side == "SELL":
        favor = entry - float(ask)
    else:
        return
    if favor < 0:
        favor = 0.0
    try:
        prior = float(watch.get("mfe") or 0.0)
    except (TypeError, ValueError):
        prior = 0.0
    if favor > prior:
        watch["mfe"] = round(favor, 5)


def _which(count: int, total: int) -> str:
    """Which targets have traded. None, the first, the first and the second, or all."""
    if count <= 0 or total <= 0:
        return "none"
    if count >= total:
        return "all"
    if count == 1:
        return "the first"
    if count == 2:
        return "the first and the second"
    return "the first " + str(count)


def _favor_r(watch: dict[str, Any]) -> float | None:
    try:
        favor = float(watch.get("mfe") or 0.0)
        risk = float(watch.get("risk") or 0.0)
    except (TypeError, ValueError):
        return None
    if risk <= 0:
        return None
    return round(max(favor, 0.0) / risk, 2)


def _favor_text(favor: Any, favor_r: Any) -> str:
    try:
        price = format(float(favor), ".5f")
    except (TypeError, ValueError):
        price = "0"
    if favor_r is None:
        return price
    return price + " (" + format(float(favor_r), ".2f") + "R)"


def _against_text(adverse: Any, adverse_r: Any) -> str:
    if adverse is None:
        return "How far it went against was not measured."
    return "It went " + _favor_text(adverse, adverse_r) + " against."


def _finish_note(name: str, watch: dict[str, Any]) -> dict[str, Any]:
    """What price did after the row was shown. No dollars. The row was not a fill."""
    total = len(list(watch.get("targets") or []))
    done = [int(n) for n in (watch.get("done") or [])]
    favor = watch.get("mfe")
    favor_r = _favor_r(watch)
    if name == "SL":
        which = _which(len(done), total)
        no_target = len(done) == 0
        if no_target:
            text = "Stop. No target. Price went " + _favor_text(favor, favor_r) + " before it turned."
        else:
            text = "Stop. " + which + " had already traded. Price went " + _favor_text(favor, favor_r) + " before it turned."
        return {
            "which": which,
            "targets_hit": [f"TP{i + 1}" for i in done],
            "no_target": no_target,
            "favor": favor,
            "favor_r": favor_r,
            "note": text,
        }
    if name == "SAME":
        return {
            "which": "same quote",
            "targets_hit": [],
            "no_target": True,
            "scored": False,
            "favor": favor,
            "favor_r": favor_r,
            "note": "The target and the stop printed on the same quote. Not a win and not a loss.",
        }
    if name == "LATE":
        return {
            "which": "none",
            "targets_hit": [],
            "no_target": True,
            "favor": favor,
            "favor_r": favor_r,
            "note": "The first quote was already through. Nothing is awarded.",
        }
    if name.startswith("TP"):
        try:
            n = int(name[2:])
        except ValueError:
            n = 0
        so_far = sum(1 for i in done if i < n)
        which = _which(so_far, total)
        return {
            "which": which,
            "targets_hit": [f"TP{i + 1}" for i in done if i < n],
            "no_target": False,
            "favor": favor,
            "favor_r": favor_r,
            "note": "Price traded " + which + ". This is not a fill.",
        }
    return {"which": "none", "targets_hit": [], "no_target": True, "favor": favor, "favor_r": favor_r, "note": ""}


def _dom_block(
    symbol: str,
    chart: str,
    side: str,
    entry: float,
    prior: dict[float, tuple[float, float]],
    book: dict[str, Any] | None,
    have: bool,
    entry_book: dict[str, Any],
) -> dict[str, Any] | None:
    """The book at the entry. Unfinished and extreme also keep the book at the unfinished high and the unfinished low."""
    if chart not in BOOK_CHARTS:
        return None
    block: dict[str, Any] = {"entry": entry_book, "side": side, "entry_price": entry}
    if chart not in {"UNFINISHED", "EXTREME"}:
        return block
    high = _price(book, "unfinished_high")
    low = _price(book, "unfinished_low")
    if high is not None:
        high_book = _entry_book(symbol, "SELL", high, prior, book, have)
        high_book["price"] = high
        block["unfinished_high"] = high_book
    if low is not None:
        low_book = _entry_book(symbol, "BUY", low, prior, book, have)
        low_book["price"] = low
        block["unfinished_low"] = low_book
    return block


def _live_write(row: dict[str, Any]) -> None:
    """One truthful line. A shown signal is not a fill. Favor is kept when the stop prints."""
    import json
    from pathlib import Path
    from threading import Lock

    lock = getattr(_live_write, "lock", None)
    if lock is None:
        lock = Lock()
        setattr(_live_write, "lock", lock)
    line = json.dumps(row, default=str, separators=(",", ":"))
    with lock:
        with Path("signal_live.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def _ticket_path():
    from pathlib import Path

    return Path("signal_tickets.json")


def _load_tickets() -> dict[str, Any]:
    import json

    path = _ticket_path()
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save_tickets(data: dict[str, Any], strict: bool = False) -> None:
    import json

    try:
        _ticket_path().write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        if strict:
            raise
        return


def _order_mode(value: Any) -> str:
    text = str(value or "").upper()
    if "LIMIT" in text:
        return "LIMIT"
    if "MARKET" in text:
        return "MARKET"
    return ""


MANAGER_CHARTS = {
    "UNFINISHED",
    "SWEEP",
    "PULLBACK",
    "EXTREME",
    "ICEBERG",
    "SCALP",
    "RESPONSIVE",
    "INTERDAY",
    "INTRADAY",
}


def chart_role(chart: str) -> str:
    """manager for a real row or its ADD. manual for any other named chart. Blank is nobody's."""
    text = str(chart or "").strip()
    base = text[:-4].strip() if text.endswith(" ADD") else text
    if base in MANAGER_CHARTS:
        return "manager"
    if text:
        return "manual"
    return ""


def _ticket_owner(row: dict[str, Any]) -> str:
    """The field on the ticket.

    A stored owner is kept. ZEUS PRIVATE is private even without the field.
    A ticket saved before the field existed is not rewritten here:
    an allow-list row reads as manager, FAST and any other named chart read as manual,
    and a blank chart reads as nobody.
    """
    explicit = str(row.get("owner") or "").strip().lower()
    if explicit in {"private", "manager", "manual"}:
        return explicit
    if "ZEUS PRIVATE" in str(row.get("note") or ""):
        return "private"
    role = chart_role(str(row.get("chart") or ""))
    if role:
        return role
    if str(row.get("who") or "").strip().lower() == "manual":
        return "manual"
    return ""


OWNED_NOTE = "Advice. The manager owns this ticket. Nothing was sent."
WIDER_NOTE = "Refused. The stop would be wider. Nothing was sent."


def manager_owns_ticket(ticket: int) -> bool:
    """True when this ticket is in signal_tickets.json for the manager.

    An explicit owner is kept. An old ticket with no owner field is the manager's
    only when the chart is on the allow-list. Manual, private, blank, and a ticket
    that is not in the file are not the manager's.
    """
    try:
        number = int(ticket or 0)
    except (TypeError, ValueError):
        return False
    if number <= 0:
        return False
    row = _load_tickets().get(str(number))
    if not isinstance(row, dict):
        return False
    if "owner" in row and str(row.get("owner") or "").strip():
        return str(row.get("owner")).strip().lower() == "manager"
    if "ZEUS PRIVATE" in str(row.get("note") or ""):
        return False
    return chart_role(str(row.get("chart") or "")) == "manager"


def stop_is_wider(side: str, entry: Any, current: Any, proposed: Any) -> bool:
    """True when the proposed stop is farther from the entry than the stop on the ticket now."""
    del side
    try:
        entry_n = float(entry)
        current_n = float(current)
        proposed_n = float(proposed)
    except (TypeError, ValueError):
        return False
    if current_n <= 0 or proposed_n <= 0:
        return False
    return abs(proposed_n - entry_n) > abs(current_n - entry_n) + 1e-9


def _refuse_seen(key: str, note: str) -> bool:
    """True the first time this ticket and reason are written."""
    import json
    from pathlib import Path
    from threading import Lock

    lock = getattr(_refuse_seen, "lock", None)
    if lock is None:
        lock = Lock()
        setattr(_refuse_seen, "lock", lock)
    path = Path("manager_refuse.json")
    with lock:
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            saved = {}
        if not isinstance(saved, dict):
            saved = {}
        if key in saved:
            return False
        saved[key] = note
        if len(saved) > 500:
            for old in list(saved)[: len(saved) - 500]:
                saved.pop(old, None)
        try:
            path.write_text(json.dumps(saved), encoding="utf-8")
        except OSError:
            pass
    return True


def note_owned(ticket: int, reason: str) -> None:
    """One line per ticket per reason. The sentence does not change."""
    try:
        number = int(ticket or 0)
    except (TypeError, ValueError):
        return
    if number <= 0 or not reason:
        return
    if not _refuse_seen(str(number) + "|" + str(reason), OWNED_NOTE):
        return
    _live_write({"event": "ADVICE", "ticket": number, "reason": str(reason), "note": OWNED_NOTE})


def refuse_wider(ticket: int, side: str, entry: Any, current: Any, proposed: Any) -> bool:
    """True when the stop is not sent. Logged once per ticket and the two prices."""
    if not stop_is_wider(side, entry, current, proposed):
        return False
    try:
        number = int(ticket or 0)
        current_n = float(current)
        proposed_n = float(proposed)
    except (TypeError, ValueError):
        return True
    key = "|".join(("wider", str(number), format(current_n, ".5f"), format(proposed_n, ".5f")))
    if number > 0 and _refuse_seen(key, WIDER_NOTE):
        _live_write({
            "event": "ADVICE",
            "ticket": number,
            "reason": "wider",
            "stop": current_n,
            "proposed": proposed_n,
            "note": WIDER_NOTE,
        })
    return True


def remember_ticket(row: dict[str, Any]) -> None:
    """A ticket Zeus opened. An older ticket is not added, so it is not given a made-up best price."""
    try:
        ticket = int(row.get("ticket") or 0)
    except (TypeError, ValueError):
        return
    if ticket <= 0:
        return
    data = _load_tickets()
    key = str(ticket)
    if key in data:
        return
    targets: list[float] = []
    for price in list(row.get("targets") or []) + [row.get("target")]:
        try:
            number = float(price)
        except (TypeError, ValueError):
            continue
        if number > 0 and number not in targets:
            targets.append(number)
    try:
        lot = float(row.get("lot"))
    except (TypeError, ValueError):
        lot = None
    if lot is not None and lot <= 0:
        lot = None
    data[key] = {
        "ticket": ticket,
        "symbol": str(row.get("symbol") or "").upper(),
        "chart": str(row.get("chart") or ""),
        "side": str(row.get("side") or ""),
        "entry": row.get("entry"),
        "stop": row.get("stop"),
        "targets": targets,
        "lot": lot,
        "order": _order_mode(row.get("order")),
        "who": str(row.get("who") or ""),
        "reason": str(row.get("reason") or ""),
        "note": str(row.get("note") or ""),
        "original_stop": row.get("original_stop") if row.get("original_stop") is not None else row.get("stop"),
        "market": str(row.get("market") or row.get("trend") or ""),
        "trend": str(row.get("trend") or row.get("market") or ""),
        "time": str(row.get("time") or row.get("at") or ""),
        "owner": _ticket_owner(row),
        "at": str(row.get("at") or ""),
        "favor": None,
        "adverse": None,
        "hit": [],
        "seen": False,
        "misses": 0,
        "closed": False,
        "tick_value": None,
        "tick_size": None,
        "book_play": str(row.get("book_play") or ""),
        "day_line": str(row.get("day_line") or ""),
        "target": row.get("target"),
    }
    if row.get("level") not in (None, ""):
        data[key]["level"] = row.get("level")
    if row.get("wick") not in (None, ""):
        data[key]["wick"] = row.get("wick")
    if row.get("zone") not in (None, ""):
        data[key]["zone"] = row.get("zone")
    _save_tickets(data, strict=True)


def stamp_rows(positions: list[dict[str, Any]]) -> None:
    """The row name next to a ticket. A saved chart, or the same stop and target still on the desk."""
    data = _load_tickets()
    try:
        from zeus3.v19.signals_engine import _load_state

        active = _load_state().get("active") or {}
    except Exception:
        active = {}
    if not isinstance(active, dict):
        active = {}
    for row in positions:
        try:
            key = str(int(row.get("ticket") or 0))
        except (TypeError, ValueError):
            continue
        saved = data.get(key)
        if isinstance(saved, dict) and saved.get("chart"):
            row["row"] = saved["chart"]
            continue
        symbol = str(row.get("symbol") or "").upper()
        side = str(row.get("side") or "").split()[0]
        try:
            stop = float(row.get("stop_loss") or 0)
        except (TypeError, ValueError):
            stop = 0.0
        try:
            target = float(row.get("take_profit") or 0)
        except (TypeError, ValueError):
            target = 0.0
        for name, held in active.items():
            if not isinstance(held, dict) or not str(name).startswith(symbol + "|"):
                continue
            if str(held.get("side") or "") != side:
                continue
            try:
                held_stop = float(held.get("stop") or 0)
            except (TypeError, ValueError):
                held_stop = 0.0
            try:
                held_target = float((held.get("targets") or [held.get("target")])[0] or 0)
            except (TypeError, ValueError, IndexError):
                held_target = 0.0
            stop_hit = stop > 0 and held_stop > 0 and abs(held_stop - stop) <= max(abs(stop) * 1e-4, 1e-4)
            target_hit = target > 0 and held_target > 0 and abs(held_target - target) <= max(abs(target) * 1e-4, 1e-4)
            if stop_hit or target_hit:
                row["row"] = str(held.get("chart") or str(name).split("|", 1)[-1])
                break


def _ticket_favor(saved: dict[str, Any], bid: float | None, ask: float | None) -> None:
    try:
        entry = float(saved.get("entry"))
    except (TypeError, ValueError):
        return
    side = str(saved.get("side") or "")
    if side == "BUY" and isinstance(bid, (int, float)) and not isinstance(bid, bool) and float(bid) > 0:
        moved = float(bid) - entry
    elif side == "SELL" and isinstance(ask, (int, float)) and not isinstance(ask, bool) and float(ask) > 0:
        moved = entry - float(ask)
    else:
        return
    favor = moved if moved > 0 else 0.0
    against = -moved if moved < 0 else 0.0
    try:
        prior = float(saved.get("favor")) if saved.get("favor") is not None else 0.0
    except (TypeError, ValueError):
        prior = 0.0
    if saved.get("favor") is None or favor > prior:
        saved["favor"] = round(favor, 5)
    try:
        worst = float(saved.get("adverse")) if saved.get("adverse") is not None else 0.0
    except (TypeError, ValueError):
        worst = 0.0
    if saved.get("adverse") is None or against > worst:
        saved["adverse"] = round(against, 5)


def _ticket_hits(saved: dict[str, Any], bid: float | None, ask: float | None) -> None:
    side = str(saved.get("side") or "")
    hit = [str(name) for name in (saved.get("hit") or [])]
    for index, price in enumerate(saved.get("targets") or []):
        name = f"TP{index + 1}"
        if name in hit:
            continue
        try:
            level = float(price)
        except (TypeError, ValueError):
            continue
        traded = False
        if side == "BUY" and isinstance(bid, (int, float)) and not isinstance(bid, bool):
            traded = float(bid) >= level
        elif side == "SELL" and isinstance(ask, (int, float)) and not isinstance(ask, bool):
            traded = float(ask) <= level
        if traded:
            hit.append(name)
    saved["hit"] = hit


CLOSE_WAIT_SECONDS = 600


def _deal_field(deal: Any, *names: str) -> Any:
    for name in names:
        if isinstance(deal, dict):
            if name in deal:
                return deal.get(name)
            continue
        if hasattr(deal, name):
            value = getattr(deal, name)
            if value is not None:
                return value
    return None


def _deal_side(deal: Any) -> str:
    """out is an exit. in is the fill. An entry deal is never an exit."""
    raw = _deal_field(deal, "entry")
    if isinstance(raw, str):
        text = raw.strip().lower()
        if text in {"out", "out_by", "1"}:
            return "out"
        if text in {"in", "0", "inout"}:
            return "in" if text != "inout" else ""
        return ""
    try:
        number = int(raw)
    except (TypeError, ValueError):
        return ""
    if number == 1:
        return "out"
    if number == 0:
        return "in"
    return ""


def _deal_number(deal: Any, *names: str) -> float | None:
    value = _deal_field(deal, *names)
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _deal_clock(deal: Any) -> str:
    raw = _deal_field(deal, "time")
    if raw in (None, ""):
        raw = _deal_field(deal, "time_msc")
        try:
            if raw not in (None, "") and float(raw) > 10_000_000_000:
                raw = float(raw) / 1000.0
        except (TypeError, ValueError):
            raw = None
    if isinstance(raw, datetime):
        moment = raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
        return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and float(raw) > 1_000_000_000:
            return datetime.fromtimestamp(float(raw), timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError, OSError):
        return ""
    text = str(raw or "").strip().replace("T", " ").replace("Z", "")
    if len(text) >= 19:
        return text[:19]
    return ""


def _deal_kind(deal: Any) -> str | None:
    try:
        reason = int(_deal_field(deal, "reason") or -1)
    except (TypeError, ValueError):
        reason = -1
    comment = str(_deal_field(deal, "comment") or "").lower()
    if reason == 4 or "sl" in comment:
        return "stop"
    if reason == 5 or "[tp" in comment or comment.startswith("tp"):
        return "target"
    if reason == 3:
        return "banked"
    return None


def exit_from_deals(deals: list[Any] | None, ticket: int) -> dict[str, Any]:
    """Exit deals only. Profit, swap, commission, and fees are summed. The price is the volume-weighted average.

    An entry deal is never used as the exit. No exit deal means the history is not ready.
    """
    empty = {
        "price": None,
        "dollars": None,
        "kind": None,
        "ready": False,
        "exit_count": 0,
        "fill_price": None,
        "fill_time": "",
        "exit_time": "",
    }
    try:
        wanted = int(ticket or 0)
    except (TypeError, ValueError):
        return empty
    if wanted <= 0:
        return empty
    exits = []
    entries = []
    for deal in deals or []:
        try:
            position_id = int(_deal_field(deal, "position_id", "position") or 0)
        except (TypeError, ValueError):
            continue
        if position_id != wanted:
            continue
        kind = _deal_side(deal)
        if kind == "out":
            exits.append(deal)
        elif kind == "in":
            entries.append(deal)
    if not exits:
        return empty
    weighted = 0.0
    volume = 0.0
    prices: list[float] = []
    dollars = 0.0
    last = None
    last_clock = ""
    for deal in exits:
        price = _deal_number(deal, "price")
        size = _deal_number(deal, "volume")
        if price is not None and price > 0:
            prices.append(price)
            if size is not None and size > 0:
                weighted += price * size
                volume += size
        for name in ("profit", "swap", "commission", "fee", "fees"):
            part = _deal_number(deal, name)
            if part is not None:
                dollars += part
        clock = _deal_clock(deal)
        if clock >= last_clock:
            last_clock = clock
            last = deal
    if volume > 0:
        exit_price = weighted / volume
    elif prices:
        exit_price = sum(prices) / len(prices)
    else:
        return empty
    fill_weighted = 0.0
    fill_volume = 0.0
    fill_prices: list[float] = []
    fill_time = ""
    for deal in entries:
        price = _deal_number(deal, "price")
        size = _deal_number(deal, "volume")
        if price is not None and price > 0:
            fill_prices.append(price)
            if size is not None and size > 0:
                fill_weighted += price * size
                fill_volume += size
        clock = _deal_clock(deal)
        if clock and (not fill_time or clock < fill_time):
            fill_time = clock
    fill_price = None
    if fill_volume > 0:
        fill_price = fill_weighted / fill_volume
    elif fill_prices:
        fill_price = sum(fill_prices) / len(fill_prices)
    return {
        "price": exit_price,
        "dollars": round(dollars, 2),
        "kind": _deal_kind(last) if last is not None else None,
        "ready": True,
        "exit_count": len(exits),
        "fill_price": None if fill_price is None else float(fill_price),
        "fill_time": fill_time,
        "exit_time": last_clock,
    }


def trade_context(row: dict[str, Any] | None, moment: datetime | None = None) -> dict[str, str]:
    """Trend, alignment, session, and book at this moment. Empty when that fact is not known. Nothing is blocked on it."""
    source = row if isinstance(row, dict) else {}
    trend = str(source.get("trend") or source.get("market") or "").strip().upper()
    if trend not in {"BULLISH", "BEARISH", "RANGE"}:
        trend = ""
    side = str(source.get("side") or "")
    align = "unknown"
    if trend and side in {"BUY", "SELL"}:
        try:
            from zeus3.v19.manager_book import alignment

            word = alignment(side, trend)
        except Exception:
            word = "unknown"
        align = {"with": "with", "counter": "against"}.get(word, "unknown")
    session = str(source.get("session") or "").strip()
    if not session:
        try:
            from zeus3.v19.session_clock import operational_session_key

            session = operational_session_key(moment or datetime.now(timezone.utc)) or ""
        except Exception:
            session = ""
    book = str(source.get("book") or "").strip().lower()
    if book not in {"defend", "against", "missing", "hitting", "quiet", "turned", "pushing"}:
        book = ""
    return {"trend": trend, "alignment": align, "session": session, "book": book, "reason": _context_reason(source, align)}


def book_word(kind: str, hit: str = "") -> str:
    """buyers, sellers, wall, flip, or none. This does not decide a trade."""
    text = str(kind or "").lower()
    who = str(hit or "").upper()
    if "flip" in text:
        return "flip"
    if text == "wall":
        return "wall"
    if who == "BUYERS" or text == "buyers":
        return "buyers"
    if who == "SELLERS" or text == "sellers":
        return "sellers"
    return "none"


def conviction_line(alignment: str, book: str) -> str:
    """Recorded when a row is ready. It does not refuse the trade and it does not change the size."""
    head = {"with": "with the M15", "against": "against the M15"}.get(str(alignment or ""), "M15 unknown")
    word = str(book or "none").strip().lower()
    if word not in {"buyers", "sellers", "wall", "flip", "none"}:
        word = "none"
    return head + ". " + word


def _context_reason(source: dict[str, Any], alignment: str) -> str:
    stored = str(source.get("conviction") or "").strip()
    if stored:
        return stored
    return conviction_line(alignment, str(source.get("book_line") or "none"))


def stamp_market(row: dict[str, Any], trend: str, book_line: str = "none") -> None:
    """Fill the market field from the M15 headline. The button, the note, and the row stay."""
    kept = {key: row.get(key) for key in ("button", "tradeable", "state", "late", "note", "chart")}
    word = str(trend or "").upper()
    if word not in {"BULLISH", "BEARISH", "RANGE"}:
        word = "unknown"
    side = str(row.get("side") or "")
    try:
        from zeus3.v19.manager_book import alignment

        mapped = {"with": "with", "counter": "against"}.get(alignment(side, word), "unknown")
    except Exception:
        mapped = "unknown"
    if word == "unknown" or side not in {"BUY", "SELL"}:
        mapped = "unknown"
    row["market"] = word
    row["alignment"] = mapped
    if kept.get("button") is True:
        row["conviction"] = conviction_line(mapped, book_line)
        row["book_line"] = book_word(book_line)
    for key, value in kept.items():
        row[key] = value


def _stamp_age(start: str, now: str) -> float | None:
    try:
        opened = datetime.strptime(str(start), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        current = datetime.strptime(str(now), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None
    return (current - opened).total_seconds()


def _close_kind(saved: dict[str, Any], info: dict[str, Any]) -> str:
    kind = str(info.get("kind") or "")
    if kind in {"stop", "target", "banked", "cancelled"}:
        return kind
    if str(saved.get("working") or "") == "limit":
        return "cancelled"
    try:
        price = float(info.get("price"))
        stop = float(saved.get("stop"))
        entry = float(saved.get("entry"))
    except (TypeError, ValueError):
        return "closed"
    side = str(saved.get("side") or "")
    if side == "BUY" and price <= stop:
        return "stop"
    if side == "SELL" and price >= stop:
        return "stop"
    for level in saved.get("targets") or []:
        try:
            target = float(level)
        except (TypeError, ValueError):
            continue
        if side == "BUY" and price >= target:
            return "target"
        if side == "SELL" and 0 < price <= target:
            return "target"
    if price != entry and ((side == "BUY" and price > entry) or (side == "SELL" and price < entry)):
        return "banked"
    return "closed"


def _write_close(saved: dict[str, Any], info: dict[str, Any], now: str) -> None:
    kind = _close_kind(saved, info)
    hit = [str(name) for name in (saved.get("hit") or [])]
    total = len(saved.get("targets") or [])
    which = _which(len(hit), total)
    try:
        entry = float(saved.get("entry"))
        stop_raw = saved.get("original_stop")
        if stop_raw is None:
            stop_raw = saved.get("stop")
        stop = float(stop_raw)
        risk = abs(entry - stop)
    except (TypeError, ValueError):
        entry = None
        risk = 0.0
    price = info.get("price")
    result_r = None
    try:
        if entry is not None and risk > 0 and price is not None:
            closed = float(price)
            reward = closed - entry if str(saved.get("side") or "") == "BUY" else entry - closed
            result_r = round(reward / risk, 4)
    except (TypeError, ValueError):
        result_r = None
    favor = saved.get("favor")
    favor_r = None
    if favor is not None and risk > 0:
        try:
            favor_r = round(float(favor) / risk, 2)
        except (TypeError, ValueError):
            favor_r = None
    adverse = saved.get("adverse")
    adverse_r = None
    if adverse is not None and risk > 0:
        try:
            adverse_r = round(float(adverse) / risk, 2)
        except (TypeError, ValueError):
            adverse_r = None
    favor_dollars = None
    if kind == "stop" and not hit and favor is not None:
        try:
            tick_value = float(saved.get("tick_value"))
            tick_size = float(saved.get("tick_size"))
            lot = float(saved.get("lot"))
            if tick_size > 0 and lot > 0:
                favor_dollars = round(float(favor) / tick_size * tick_value * lot, 2)
        except (TypeError, ValueError):
            favor_dollars = None
    against = _against_text(adverse, adverse_r)
    if info.get("gave_up"):
        note = "history not ready after retries"
    elif kind == "cancelled":
        note = "The limit was cancelled. It was not a fill."
    elif kind == "stop" and not hit and favor is None:
        note = "Stop. No target. How far it went was not measured. " + against
    elif kind == "stop" and not hit:
        note = "Stop. No target. Price went " + _favor_text(favor, favor_r) + " before it turned. " + against
    elif kind == "stop" and favor is None:
        note = "Stop. " + which + " had already traded. How far it went was not measured. " + against
    elif kind == "stop":
        note = "Stop. " + which + " had already traded. Price went " + _favor_text(favor, favor_r) + " before it turned. " + against
    elif kind == "target":
        note = "The broker closed it at " + which + ". " + against
    elif kind == "banked":
        note = "The ticket was banked. " + against
    elif price is None and info.get("broker_read"):
        went = "How far it went for you was not measured." if favor is None else "Price went " + _favor_text(favor, favor_r) + " in favor."
        note = "The ticket is gone. The broker history had no close price for this ticket. " + went + " " + against
    elif price is None:
        went = "How far it went for you was not measured." if favor is None else "Price went " + _favor_text(favor, favor_r) + " in favor."
        note = "The ticket is gone. The broker history was not read. " + went + " " + against
    else:
        note = "The broker closed the ticket. " + against
    line = {
        "event": "CLOSED",
        "order": kind,
        "fill": False if kind == "cancelled" else True,
        "symbol": saved.get("symbol"),
        "at": now,
        "chart": saved.get("chart"),
        "side": saved.get("side"),
        "entry": saved.get("entry"),
        "stop": saved.get("stop"),
        "original_stop": saved.get("original_stop") if saved.get("original_stop") is not None else saved.get("stop"),
        "ticket": saved.get("ticket"),
        "lot": saved.get("lot"),
        "which": which,
        "targets_hit": hit,
        "no_target": kind == "stop" and not hit,
        "price": price,
        "dollars": info.get("dollars"),
        "r": result_r,
        "target": saved.get("target"),
        "book_play": str(saved.get("book_play") or ""),
        "day_line": str(saved.get("day_line") or ""),
        "level": saved.get("level"),
        "wick": saved.get("wick"),
        "zone": saved.get("zone"),
        "fill_time": info.get("fill_time") or "",
        "fill_price": info.get("fill_price"),
        "exit_time": info.get("exit_time") or "",
        "favor": favor,
        "favor_r": favor_r,
        "adverse": adverse,
        "adverse_r": adverse_r,
        "broker_read": bool(info.get("broker_read")),
        "context": trade_context(saved),
        "note": note,
    }
    if kind == "stop" and favor is not None:
        line["favor_dollars"] = favor_dollars
    _live_write(line)


def note_tickets(symbol: str, positions: list[dict[str, Any]], bid: float | None, ask: float | None, deal: Any = None, now: str = "") -> None:
    """Remember how far a Zeus ticket went. A ticket that was already open is not in this file."""
    from datetime import datetime, timezone

    data = _load_tickets()
    if not data:
        return
    if not now:
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    open_ids: set[str] = set()
    changed = False
    for pos in positions:
        if not isinstance(pos, dict):
            continue
        if str(pos.get("symbol") or symbol) != symbol:
            continue
        try:
            key = str(int(pos.get("ticket") or 0))
        except (TypeError, ValueError):
            continue
        saved = data.get(key)
        if not isinstance(saved, dict) or saved.get("closed"):
            continue
        open_ids.add(key)
        saved["seen"] = True
        saved["misses"] = 0
        saved["working"] = "limit" if pos.get("working") == "limit" or "LIMIT" in str(pos.get("side") or "") else "position"
        if saved["working"] == "position":
            _ticket_favor(saved, bid, ask)
            _ticket_hits(saved, bid, ask)
        if pos.get("tick_value") is not None:
            saved["tick_value"] = pos.get("tick_value")
            saved["tick_size"] = pos.get("tick_size")
        changed = True
    for key, saved in list(data.items()):
        if not isinstance(saved, dict) or saved.get("closed") or str(saved.get("symbol") or "") != symbol:
            continue
        if key in open_ids or not saved.get("seen"):
            continue
        saved["misses"] = int(saved.get("misses") or 0) + 1
        changed = True
        if saved["misses"] < 2:
            continue
        info: dict[str, Any] = {}
        if callable(deal):
            try:
                found = deal(int(saved.get("ticket") or 0))
            except Exception:
                found = None
            if isinstance(found, dict):
                info = found
        ready = bool(info.get("ready"))
        limit_gone = str(saved.get("working") or "") == "limit" and info.get("broker_read") is True and not ready
        if limit_gone:
            info = dict(info)
            info["kind"] = "cancelled"
            info["ready"] = True
            info["price"] = None
            ready = True
        if not ready:
            since = str(saved.get("close_since") or now)
            saved["close_since"] = since
            age = _stamp_age(since, now)
            if age is None or age < CLOSE_WAIT_SECONDS:
                continue
            info = dict(info)
            info["gave_up"] = True
            info["price"] = None
            info["ready"] = True
        _write_close(saved, info, now)
        saved["closed"] = True
    if changed:
        _save_tickets(data)


def _mark_levels(
    state: dict[str, Any],
    symbol: str,
    bid: float | None,
    ask: float | None,
    now: str,
) -> None:
    if not _quote_ok(bid, ask):
        return
    engine = _engine()
    watches: dict[str, dict[str, Any]] = state.setdefault("level_watch", {})
    for watch in watches.values():
        if str(watch.get("symbol")) != symbol or watch.get("closed"):
            continue
        fact = watch.get("fact") if isinstance(watch.get("fact"), dict) else {}
        live_spread = round(abs(float(ask) - float(bid)), 5)
        for name in _forward_levels(watch, float(bid), float(ask)):
            n = None
            target = watch.get("target")
            multiple = None
            if name.startswith("TP"):
                n = int(name[2:])
                idx = n - 1
                held = watch.get("legs") or []
                if 0 <= idx < len(held):
                    target = held[idx].get("price")
                    multiple = held[idx].get("r")
            engine._append_level({
                "event": "LEVEL",
                "symbol": watch.get("symbol"),
                "at": now,
                "chart": watch.get("chart"),
                "reason": watch.get("reason"),
                "side": watch.get("side"),
                "entry": watch.get("entry"),
                "stop": watch.get("stop"),
                "risk": watch.get("risk"),
                "level": name,
                "n": n,
                "target": target,
                "r": multiple,
                "targets": watch.get("targets"),
                "bid": float(bid),
                "ask": float(ask),
                "spread": live_spread,
                "button": bool(watch.get("button")),
                "filled": False,
                "order": "not sent",
                "same_quote": name == "SAME",
                "day": fact.get("day"),
                "favor": watch.get("mfe"),
                "note": "The target and the stop printed on the same quote. Not a win and not a loss." if name == "SAME" else "Price printed this after the signal was shown. It is not a fill.",
            })
            finished = _finish_note(name, watch)
            _live_write({
                "event": name,
                "order": "price",
                "fill": False,
                "scored": False if name == "SAME" else True,
                "symbol": watch.get("symbol"),
                "at": now,
                "chart": watch.get("chart"),
                "side": watch.get("side"),
                "entry": watch.get("entry"),
                "stop": watch.get("stop"),
                "target": target,
                "targets": watch.get("targets"),
                "r": multiple,
                "which": finished.get("which"),
                "targets_hit": finished.get("targets_hit"),
                "no_target": finished.get("no_target"),
                "favor": finished.get("favor"),
                "favor_r": finished.get("favor_r"),
                "why": watch.get("why") or "",
                "day": fact.get("day"),
                "note": finished.get("note"),
            })


def _retire_replaced(state: dict[str, Any], symbol: str, chart: str, side: str, keep: str, now: str) -> None:
    """A new stop or a new price closes the old watch. The old line is not a win or a loss."""
    watches = state.setdefault("level_watch", {})
    shown = state.setdefault("shown_keys", {})
    for old_key, watch in list(watches.items()):
        if old_key == keep or not isinstance(watch, dict) or watch.get("closed"):
            continue
        if str(watch.get("symbol") or "") != symbol or str(watch.get("chart") or "") != chart or str(watch.get("side") or "") != side:
            continue
        watch["closed"] = True
        watch["replaced"] = True
        shown.pop(old_key, None)
        _live_write({
            "event": "REPLACED",
            "order": "replaced",
            "fill": False,
            "scored": False,
            "symbol": symbol,
            "at": now,
            "chart": chart,
            "side": side,
            "entry": watch.get("entry"),
            "stop": watch.get("stop"),
            "targets": watch.get("targets"),
            "which": "none",
            "note": "The stop or the price moved. This line is not a win or a loss.",
        })


_UNREAD: set[str] = set()


def note_unread(symbol: str, reason: str) -> None:
    """One line when a symbol could not be read. The same failure is not written again until it reads."""
    from datetime import datetime, timezone

    name = str(symbol or "").upper()
    if not name or name in _UNREAD:
        return
    text = " ".join(str(reason or "not read").split())
    if len(text) > 240:
        text = text[:240]
    _live_write({
        "event": "UNREAD",
        "order": "not read",
        "fill": False,
        "scored": False,
        "symbol": name,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "note": "This symbol was not read. No row is scored. " + text,
    })
    _UNREAD.add(name)


def note_read(symbol: str) -> None:
    """The symbol read again after a failed read. One line, not a trade."""
    from datetime import datetime, timezone

    name = str(symbol or "").upper()
    if name not in _UNREAD:
        return
    _live_write({
        "event": "READ",
        "order": "read",
        "fill": False,
        "scored": False,
        "symbol": name,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "note": "This symbol was read again.",
    })
    _UNREAD.discard(name)


def log_desk(
    state: dict[str, Any],
    symbol: str,
    rows: list[dict[str, Any]],
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    now: str,
) -> None:
    """Shown is not a result. A level is a price that printed later. It is not a fill."""
    engine = _engine()
    shown = state.setdefault("shown_keys", {})
    prior = dict(_BOOK_PRIOR.get(symbol) or {})
    saw_book = False
    ladder_now = False
    for row in rows:
        if not isinstance(row, dict) or not row.get("side") or row.get("entry") is None:
            continue
        try:
            entry = round(float(row["entry"]), 5)
            stop = round(float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop")), 5)
        except (TypeError, ValueError):
            continue
        chart = str(row.get("chart") or "")
        side = str(row.get("side") or "")
        target = row.get("target")
        try:
            target_num = None if target is None else float(target)
        except (TypeError, ValueError):
            target_num = None
        fact = book_fact(symbol, book, bid, ask, side, entry, target_num)
        saw_book = True
        ladder_now = int(fact.get("depth_rows") or 0) > 0
        book_extra = _entry_book(symbol, side, entry, prior, book, ladder_now) if chart in BOOK_CHARTS else {}
        prices: list[float] = []
        for price in list(row.get("targets") or []):
            try:
                prices.append(round(float(price), 5))
            except (TypeError, ValueError):
                continue
        if not prices and target_num is not None:
            prices = [round(target_num, 5)]
        prices = _on_side(side, entry, prices)
        risk = abs(entry - stop)
        legs = [
            {"n": i + 1, "price": price, "r": round(abs(price - entry) / risk, 2) if risk > 0 else None}
            for i, price in enumerate(prices)
        ]
        first_r = legs[0]["r"] if legs else row.get("r")
        second_r = legs[1]["r"] if len(legs) > 1 else None
        button = bool(row.get("button"))
        why = "" if button else str(row.get("button_reason") or row.get("note") or "").strip()
        chase = bool(row.get("chase_early") or row.get("chase"))
        unfinished_px = None
        moved = False
        if chart == "UNFINISHED":
            unfinished = row.get("limit_entry")
            if unfinished is None:
                unfinished = row.get("zone")
            if unfinished is None and isinstance(book, dict):
                unfinished = book.get("unfinished_low" if side == "BUY" else "unfinished_high")
            try:
                unfinished_px = round(float(unfinished), 5)
            except (TypeError, ValueError):
                unfinished_px = None
            remembered = state.setdefault("unfinished_lines", {})
            mark = symbol + "|" + side
            previous = remembered.get(mark)
            if unfinished_px is not None:
                try:
                    moved = previous is not None and abs(float(previous) - unfinished_px) > 1e-8
                except (TypeError, ValueError):
                    moved = False
                remembered[mark] = unfinished_px
        wall = row.get("wall")
        try:
            wall_px = round(float(wall), 5) if wall is not None else None
        except (TypeError, ValueError):
            wall_px = None
        try:
            wall_size = float(row.get("wall_size")) if row.get("wall_size") is not None else None
        except (TypeError, ValueError):
            wall_size = None
        key = "|".join((now[:10], symbol, chart, side, str(entry), str(stop)))
        if key not in shown:
            _retire_replaced(state, symbol, chart, side, key, now)
            shown[key] = now
            engine._append_level({
                "event": "SIGNAL",
                "symbol": symbol,
                "at": now,
                "time": row.get("time") or "",
                "chart": chart,
                "reason": row.get("reason") or "",
                "state": row.get("state") or "",
                "late": bool(row.get("late") or str(row.get("state") or "") == "LATE"),
                "side": side,
                "entry": entry,
                "stop": stop,
                "risk": round(risk, 5),
                "target": prices[0] if prices else target,
                "target2": prices[1] if len(prices) > 1 else None,
                "targets": prices,
                "legs": legs,
                "r": first_r,
                "r2": second_r,
                "button": button,
                "why": why,
                "note": "" if button else why,
                "chase": chase,
                "candle_loc": row.get("candle_loc"),
                "unfinished": unfinished_px,
                "line_moved": moved,
                "wall": wall_px,
                "wall_size": wall_size,
                "session": row.get("session") or "",
                **fact,
                **book_extra,
            })
            if prices:
                state.setdefault("level_watch", {})[key] = {
                    "symbol": symbol,
                    "chart": chart,
                    "reason": row.get("reason") or "",
                    "side": side,
                    "entry": entry,
                    "stop": stop,
                    "risk": round(risk, 5),
                    "target": prices[0],
                    "targets": prices,
                    "legs": legs,
                    "button": button,
                    "armed": False,
                    "closed": False,
                    "done": [],
                    "mfe": 0.0,
                    "why": str(row.get("note") or why or "").strip(),
                    "fact": {"day": fact.get("day")},
                }
            _live_write({
                "event": "SIGNAL",
                "order": "shown",
                "fill": False,
                "symbol": symbol,
                "at": now,
                "chart": chart,
                "side": side,
                "entry": entry,
                "stop": stop,
                "target": prices[0] if prices else None,
                "target2": prices[1] if len(prices) > 1 else None,
                "r": first_r,
                "r2": second_r,
                "day": fact.get("day"),
                "width": fact.get("width"),
                "button": button,
                "why": str(row.get("note") or why or "").strip(),
                "bid": fact.get("bid"),
                "ask": fact.get("ask"),
                "spread": fact.get("spread"),
                "delta_5s": fact.get("delta_5s"),
                "delta_60s": fact.get("delta_60s"),
                "agree": fact.get("agree"),
                "depth_rows": fact.get("depth_rows"),
                "thick_bid": fact.get("thick_bid"),
                "thick_bid_size": fact.get("thick_bid_size"),
                "thick_ask": fact.get("thick_ask"),
                "thick_ask_size": fact.get("thick_ask_size"),
                "mbo": book_extra.get("mbo"),
                "at_bid": book_extra.get("at_bid"),
                "at_ask": book_extra.get("at_ask"),
                "at_wall": book_extra.get("at_wall"),
                "at_pulled": book_extra.get("at_pulled"),
                "reason": str(row.get("reason") or ""),
                "hitting": engine.who_hitting(book if isinstance(book, dict) else None),
                "targets": prices,
                "dom": _dom_block(symbol, chart, side, entry, prior, book, ladder_now, book_extra),
                "note": "The signal was shown. This is not a fill.",
            })
    if saw_book:
        _remember_ladder(symbol, ladder_now)
    _mark_levels(state, symbol, bid, ask, now)
