"""The confirmed desk. A refused row has no button. A shown row is not a win."""

from __future__ import annotations

from typing import Any

_PUSH_HELD: dict[str, dict[str, Any]] = {}
ORDER_CHARTS = {"EXTREME", "RESPONSIVE", "PUSH", "SCALP", "SWING", "ICEBERG", "LEAVE"}
AUTO_CHARTS = {"RESPONSIVE", "PUSH", "LEAVE", "EXTREME"}
RETIRED_CHARTS = {"INTRADAY", "INTERDAY", "UNFINISHED", "PRIOR", "BALANCE"}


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
    "The 5-second and the 60-second do not agree.",
}
_SELL_BLOCK = {
    "Price is pushing up.",
    "Wall below. Not a sell.",
    "Buy coming. Not an order yet.",
    "Price is chopping. Not a trade.",
    "The 5-second and the 60-second do not agree.",
}


def line_blocks(side: str, line: str) -> str:
    """The sentence that keeps this side's button off. No sentence means the book was not read."""
    if side == "BUY" and line in _BUY_BLOCK:
        return line
    if side == "SELL" and line in _SELL_BLOCK:
        return line
    return ""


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
    return {
        "line": book_line(view),
        "kind": "missing" if not view.get("have") else str(view.get("kind") or ""),
        "hit": "" if not view.get("have") else str(view.get("hit") or ""),
        "delta_5s": source.get("delta_5s"),
        "delta_60s": source.get("delta_60s"),
        "thick_bid": view.get("thick_bid"),
        "thick_bid_size": view.get("thick_bid_size"),
        "thick_ask": view.get("thick_ask"),
        "thick_ask_size": view.get("thick_ask_size"),
        "path_thin": thin,
    }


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
    if str(row.get("state") or "") not in {"OPEN", "LATE", "SHOWN"}:
        row["state"] = "SHOWN"
    note = str(row.get("note") or "")
    if text not in note:
        row["note"] = (note + " " + text).strip()


def _put(rows: list[dict[str, Any]], made: dict[str, Any]) -> None:
    chart = str(made.get("chart") or "")
    for index, row in enumerate(rows):
        if str(row.get("chart") or "") == chart:
            rows[index] = made
            return
    rows.append(made)


def _extreme(
    symbol: str,
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
    market: str,
) -> dict[str, Any]:
    engine = _engine()
    high = _price(book, "unfinished_high")
    low = _price(book, "unfinished_low")
    if high is None and low is None:
        return engine._wait("EXTREME", "No unfinished price in the file. Not a trade.", market)
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return engine._wait("EXTREME", "No live price. Not a trade.", market)
    mid = (float(bid) + float(ask)) / 2.0
    view = _saved_view(symbol, book, bid, ask)
    line = book_line(view)
    held = str((book or {}).get("_held_line") or "")
    at_high = _at_extreme(symbol, mid, high)
    at_low = _at_extreme(symbol, mid, low)
    if at_high and at_low:
        if high is not None and low is not None and abs(mid - float(high)) <= abs(mid - float(low)):
            at_low = False
        else:
            at_high = False
    if not at_high and not at_low:
        if str(market).upper() == "RANGE" and not line:
            return engine._wait("EXTREME", "Price is chopping. Not a trade.", market)
        if high is not None and high > mid and line in {
            "Sell coming. Not an order yet.",
            "Price is pushing down.",
        }:
            row = engine._wait("EXTREME", "Sell coming. Not an order yet.", market)
            row["book_line"] = "Sell coming. Not an order yet."
            return row
        if low is not None and low < mid and line in {
            "Buy coming. Not an order yet.",
            "Price is pushing up.",
        }:
            row = engine._wait("EXTREME", "Buy coming. Not an order yet.", market)
            row["book_line"] = "Buy coming. Not an order yet."
            return row
        waiting = engine._wait("EXTREME", "Waiting for the unfinished high or the unfinished low. Not a trade.", market)
        if line:
            waiting["note"] = line
            waiting["book_line"] = line
        return waiting
    side = "SELL" if at_high else "BUY"
    level = float(high if side == "SELL" else low)
    pad = max(float(spread or 0.0), float(engine.PIP.get(symbol, 0.0) or 0.0))
    entry = float(bid if side == "SELL" else ask)
    stop = level + pad if side == "SELL" else level - pad
    magnets = [
        _price(book, "poc"),
        _price(book, "val") if side == "SELL" else _price(book, "vah"),
        low if side == "SELL" else high,
    ]
    risk = abs(entry - stop)
    targets: list[float] = []
    for price in magnets:
        if price is None or risk <= 0:
            continue
        if side == "SELL" and float(price) >= entry:
            continue
        if side == "BUY" and float(price) <= entry:
            continue
        if abs(float(price) - entry) / risk + 1e-9 < engine.BUTTON_R:
            continue
        if any(abs(float(price) - kept) <= pad for kept in targets):
            continue
        targets.append(round(float(price), 5))
    targets.sort(reverse=(side == "SELL"))
    coming = "Sell coming. Not an order yet." if side == "SELL" else "Buy coming. Not an order yet."
    order_line = "Sell. Price is pushing down." if side == "SELL" else "Buy. Price is pushing up."
    flipped = (side == "SELL" and held == "Price is pushing down.") or (
        side == "BUY" and held == "Price is pushing up."
    )
    button = False
    if _minimum(symbol, entry, stop):
        text = "The stop is under the minimum. Not a trade."
    elif not targets:
        text = "The first target is under 1.5R. Not a trade."
    elif not flipped:
        text = line or coming
        if "Not a buy" not in text and "Not a sell" not in text and "coming" not in text and "Not a trade" not in text:
            text = coming
    else:
        chosen = targets[0]
        for price in targets[1:]:
            if engine._path_thin(view, side, entry, float(price)):
                chosen = price
        text = order_line
        button = True
        if chosen != targets[0]:
            targets = [chosen] + [price for price in targets if price != chosen]
    target = targets[0] if targets else None
    ratio = None if target is None or risk <= 0 else round(abs(float(target) - entry) / risk, 2)
    return {
        "chart": "EXTREME",
        "side": side,
        "reason": "EXTREME",
        "r": ratio,
        "decision": "—",
        "note": text,
        "book_line": text,
        "state": "READY" if button else "SHOWN",
        "tradeable": button,
        "button": button,
        "auto_order": button,
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "risk_stop": round(stop, 5),
        "target": None if target is None else round(float(target), 5),
        "targets": targets,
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
        if chart == "ICEBERG" and symbol not in engine.ICE_ONLY:
            _refuse(row, "Iceberg is only gold, oil, Nasdaq, and natural gas.")
            continue
        if row.get("late") or row.get("missed") or str(row.get("state") or "") == "LATE":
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
        risk = abs(entry - stop)
        reward = abs(target - entry)
        if _minimum(symbol, entry, stop):
            _refuse(row, "The stop is under the minimum. Not a trade.")
            continue
        floor = engine.SCALP_R if chart == "SCALP" else engine.BUTTON_R
        if risk <= 0 or reward / risk + 1e-9 < floor:
            _refuse(row, "The first target is under 1R. Not a trade." if chart == "SCALP" else "The first target is under 1.5R. Not a trade.")
            continue
        past_far = False
        if chart == "RESPONSIVE":
            far = float(engine.AUTO_STOP.get(symbol, (0.0, 0.0))[1] or 0.0)
            if far > 0 and reward > far + 1e-9:
                past_far = True
                extra = "The first target is past this symbol's far distance. The button stays. Auto does not send."
                note = str(row.get("note") or "")
                if "far distance" not in note:
                    row["note"] = (note + " " + extra).strip()
            if extreme_live and str((extreme or {}).get("side") or "") != str(row.get("side") or ""):
                _refuse(row, "The other side is still pushing. Not an order.")
                continue
            if (
                extreme_live
                and isinstance(extreme, dict)
                and str(extreme.get("side") or "") == str(row.get("side") or "")
                and extreme.get("entry") is not None
                and _near(symbol, float(extreme["entry"]), entry)
            ):
                _refuse(row, "The extreme row has this price. Not an order.")
                continue
            if row.get("high_risk") and "Bank the first target." not in str(row.get("note") or ""):
                row["note"] = (str(row.get("note") or "") + " Bank the first target.").strip()
        if already_sent(symbol, chart, str(row.get("side") or ""), entry):
            _refuse(row, "The same signal was already sent.")
            continue
        row["button"] = True
        row["auto_order"] = (not past_far) and chart in AUTO_CHARTS
    if isinstance(extreme, dict) and extreme.get("button") and extreme.get("entry") is not None:
        if already_sent(symbol, "EXTREME", str(extreme.get("side") or ""), float(extreme["entry"])):
            _refuse(extreme, "The same signal was already sent.")
    live = str(book.get("_live_line") or "") if isinstance(book, dict) else ""
    confirmed = str(book.get("_held_line") or "") if isinstance(book, dict) else ""
    for row in rows:
        chart = str(row.get("chart") or "")
        if chart not in ORDER_CHARTS or not row.get("button"):
            continue
        side = str(row.get("side") or "")
        if confirmed:
            blocked = line_blocks(side, confirmed)
        elif live:
            blocked = line_blocks(side, live) or "The book is changing. Not an order yet."
        else:
            blocked = ""
        if blocked in {"Price is pushing up.", "Price is pushing down."} or (
            not confirmed and live in {"Price is pushing up.", "Price is pushing down."}
        ):
            row["auto_order"] = False
            extra = "Price is pushing. The button stays. This can be a reentry. Auto does not send."
            note = str(row.get("note") or "")
            if "This can be a reentry." not in note:
                row["note"] = (note + " " + extra).strip()
            continue
        if blocked:
            _refuse(row, blocked)
    rows[:] = [row for row in rows if str(row.get("chart") or "") not in RETIRED_CHARTS]


def log_desk(
    state: dict[str, Any],
    symbol: str,
    rows: list[dict[str, Any]],
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    now: str,
) -> None:
    """Shown is not a result. Auto is the paper order. The book is the line, not a zero."""
    engine = _engine()
    shown = state.setdefault("shown_keys", {})
    autos = state.setdefault("auto_keys", {})
    auto_open: dict[str, dict[str, Any]] = state.setdefault("auto_open", {})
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
        key = "|".join((now[:10], symbol, chart, side, str(entry), str(stop)))
        if key not in shown:
            shown[key] = now
            engine._append({
                "event": "SHOWN",
                "book": "shown",
                "symbol": symbol,
                "at": now,
                "chart": chart,
                "side": side,
                "entry": entry,
                "stop": stop,
                "target": target,
                "r": row.get("r"),
                "note": row.get("note") or "",
                "button": bool(row.get("button")),
                **fact,
            })
        if not row.get("auto_order"):
            continue
        if key in autos:
            opened = auto_open.get(key)
            if isinstance(opened, dict):
                opened["book_last"] = fact
            continue
        autos[key] = now
        stored = {
            "symbol": symbol,
            "chart": chart,
            "reason": row.get("reason"),
            "side": side,
            "entry": entry,
            "stop": stop,
            "target": target,
            "targets": row.get("targets"),
            "r": row.get("r"),
            "time": str(row.get("time") or now),
            "opened": now,
            "market": str(row.get("market") or "").strip() or "not read",
            "book_last": fact,
        }
        auto_open[key] = stored
        engine._append({
            "event": "AUTO",
            "book": "auto",
            "order": "paper",
            "symbol": symbol,
            "at": now,
            **{name: stored[name] for name in ("chart", "side", "entry", "stop", "target", "r")},
            **fact,
        })
