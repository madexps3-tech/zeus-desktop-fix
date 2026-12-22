"""Append the book and the open-ticket state. This file does not send an order."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SYMBOLS = ("XAUUSD", "BTCUSD", "NAS100", "WTI")
_LAST: dict[str, tuple[float, str]] = {}
_LADDER_LAST: dict[str, tuple[float, str]] = {}
_LADDER_REASON: dict[str, str] = {}
_LADDER_HELD: dict[str, list[dict[str, Any]]] = {}
_WATCHED = 0.0
_SEEN: set[str] = set()
_BOT_MAGIC = {22004021, 22004023, 22004024}
_STEP = {"XAUUSD": 0.5, "BTCUSD": 25.0, "NAS100": 15.0, "WTI": 0.15}


def _watch_due() -> bool:
    """The other three pairs are read about once a minute, not on every poll."""
    global _WATCHED
    now = datetime.now(timezone.utc).timestamp()
    if now - _WATCHED < 60:
        return False
    _WATCHED = now
    return True


def _path() -> Path:
    return Path.cwd() / "state_tape.jsonl"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _bar(bar: dict[str, Any], name: str) -> float | None:
    if name == "open":
        return _num(bar.get("open", bar.get("o")))
    if name == "high":
        return _num(bar.get("high", bar.get("h")))
    if name == "low":
        return _num(bar.get("low", bar.get("l")))
    return _num(bar.get("close", bar.get("c")))


def _structure_level(side: str, entry: float, stop: float, bars: list[dict[str, Any]], before: datetime | None = None) -> float | None:
    """The high or low already between the entry and the stop. Later bars are not included."""
    found: list[float] = []
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        if before is not None:
            stamp = _when(bar.get("time"))
            if stamp is None or stamp > before:
                continue
        if side == "SELL":
            high = _bar(bar, "high")
            if high is not None and entry < high < stop:
                found.append(high)
        elif side == "BUY":
            low = _bar(bar, "low")
            if low is not None and stop < low < entry:
                found.append(low)
    if not found:
        return None
    return max(found) if side == "SELL" else min(found)


def _structure_state(side: str, close: float | None, level: float | None) -> tuple[str, bool]:
    if level is None:
        if side == "SELL":
            return "no high inside the stop was on the chart at the signal, so a pause is not a break", False
        if side == "BUY":
            return "no low inside the stop was on the chart at the signal, so a pause is not a break", False
        return "no structure level", False
    if side == "SELL":
        if close is not None and close > level:
            return f"closed back through the high that was there at the signal, {level}", True
        return f"the high from the signal, {level}, has not been closed back through", False
    if close is not None and close < level:
        return f"closed back through the low that was there at the signal, {level}", True
    return f"the low from the signal, {level}, has not been closed back through", False


def _book(side: str, book: dict[str, Any]) -> tuple[str, bool]:
    short = _num(book.get("delta_5s"))
    long = _num(book.get("delta_60s"))
    if short is None or long is None:
        return "book not in the file", False
    if side == "SELL":
        if short > 0 and long > 0:
            return "buyers are hitting", True
        if short < 0 and long < 0:
            return "book still with the sell", False
        return "the 5-second and the 60-second do not agree", False
    if short < 0 and long < 0:
        return "sellers are hitting", True
    if short > 0 and long > 0:
        return "book still with the buy", False
    return "the 5-second and the 60-second do not agree", False


def _level(side: str, target: float | None, bars: list[dict[str, Any]]) -> tuple[str, bool]:
    if target is None:
        return "no target on the ticket", False
    window = [bar for bar in bars if isinstance(bar, dict)][-8:]
    if not window:
        return "no target check yet", False
    close = _bar(window[-1], "close")
    if side == "SELL":
        touched = any((_bar(bar, "low") or 1e18) <= target for bar in window)
        rejected = touched and close is not None and close > target
    else:
        touched = any((_bar(bar, "high") or 0) >= target for bar in window)
        rejected = touched and close is not None and close < target
    if rejected:
        return "target was hit and price closed back through it", True
    if touched:
        return "target was touched", False
    return "target is still ahead", False


def _ticket(position: dict[str, Any], bid: float | None, ask: float | None, bars: list[dict[str, Any]], book: dict[str, Any]) -> dict[str, Any]:
    side = str(position.get("side") or "")
    entry = _num(position.get("price_open"))
    stop = _num(position.get("stop_loss"))
    target = _num(position.get("take_profit"))
    price = ask if side == "SELL" else bid
    risk = abs(entry - stop) if entry is not None and stop not in (None, 0.0) else 0.0
    favorable = None
    done = None
    if entry is not None and price is not None and risk > 0:
        favorable = (entry - price) / risk if side == "SELL" else (price - entry) / risk
    if entry is not None and price is not None and target is not None:
        span = (entry - target) if side == "SELL" else (target - entry)
        if span > 0:
            moved = (entry - price) if side == "SELL" else (price - entry)
            done = moved / span
    closed_close = None
    if len(bars) >= 2 and isinstance(bars[-2], dict):
        closed_close = _bar(bars[-2], "close")
    elif bars and isinstance(bars[-1], dict):
        closed_stamp = _when(bars[-1].get("time"))
        if closed_stamp is not None and (datetime.now(timezone.utc) - closed_stamp).total_seconds() >= 60:
            closed_close = _bar(bars[-1], "close")
    level = _structure_level(side, entry, stop, bars, _when((bars[-1] if bars else {}).get("time"))) if entry is not None and stop not in (None, 0.0) else None
    swing, swing_turned = _structure_state(side, closed_close, level) if side in {"BUY", "SELL"} else ("no side", False)
    book_text, book_turned = _book(side, book) if side in {"BUY", "SELL"} else ("no side", False)
    level_text, _level_turned = _level(side, target, bars) if side in {"BUY", "SELL"} else ("no side", False)
    decision = "Bank" if swing_turned and book_turned else "Hold"
    far = ""
    if favorable is not None and target is not None and entry is not None and risk > 0:
        planned = abs(target - entry) / risk
        far = f" {favorable:.1f}R of a {planned:.1f}R target."
    elif favorable is not None:
        far = f" {favorable:.1f}R."
    line = f"{side.title() if side else 'Ticket'}. {swing[0].upper() + swing[1:]}. {book_text[0].upper() + book_text[1:]}. {level_text[0].upper() + level_text[1:]}.{far} {decision}. Not an order."
    return {
        "ticket": position.get("ticket"),
        "chart": position.get("chart"),
        "side": side,
        "entry": entry,
        "stop": stop,
        "target": target,
        "r": None if favorable is None else round(favorable, 2),
        "done": None if done is None else round(done, 2),
        "swing": swing,
        "book": book_text,
        "level": level_text,
        "decision": decision,
        "line": line,
    }


def _fingerprint(book: dict[str, Any], bid: float | None, ask: float | None) -> str:
    parts = [
        book.get("delta_5s"),
        book.get("delta_60s"),
        book.get("poc"),
        book.get("vah"),
        book.get("val"),
        book.get("unfinished_high"),
        book.get("unfinished_low"),
        book.get("size_pulled"),
        None if bid is None else round(bid, 2),
        None if ask is None else round(ask, 2),
    ]
    return json.dumps(parts, default=str)


def _due(symbol: str, fingerprint: str, now: float) -> bool:
    previous = _LAST.get(symbol)
    if previous is None:
        return True
    stamp, seen = previous
    if now - stamp < 15:
        return False
    if fingerprint == seen and now - stamp < 60:
        return False
    return True


def _append(row: dict[str, Any]) -> None:
    with _path().open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, default=str) + "\n")


def _ladder_levels(symbol: str, book: dict[str, Any], bid: float | None, ask: float | None) -> list[dict[str, Any]]:
    """Each price the rule can see, with the bid size and the ask size. Not a second copy of every packet."""
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return []
    if float(bid) <= 0 or float(ask) <= 0:
        return []
    try:
        from zeus3.v19.signals_engine import align_ladder
    except Exception:
        return []
    aligned = align_ladder(symbol, book, float(bid), float(ask))
    levels: list[dict[str, Any]] = []
    for level in aligned.get("levels") or []:
        if not isinstance(level, dict):
            continue
        price = _num(level.get("price"))
        if price is None:
            continue
        bid_size = _num(level.get("bid_contracts")) or 0.0
        ask_size = _num(level.get("ask_contracts")) or 0.0
        levels.append({"p": round(price, 5), "b": bid_size, "a": ask_size})
    return levels


def _ladder_fingerprint(levels: list[dict[str, Any]]) -> str:
    return json.dumps(levels, default=str)


def _write_ladder(
    symbol: str,
    bid: float | None,
    ask: float | None,
    levels: list[dict[str, Any]],
    reason: str,
    chart: str | None = None,
) -> None:
    _LADDER_HELD[symbol] = levels
    row: dict[str, Any] = {
        "event": "LADDER",
        "symbol": symbol,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "reason": reason,
        "bid": bid,
        "ask": ask,
        "levels": levels,
    }
    if chart:
        row["chart"] = chart
    _append(row)


def note_click(symbol: str, bid: float | None = None, ask: float | None = None, chart: str | None = None) -> None:
    """The ladder at the click. The last one read is the book that was on the screen."""
    levels = list(_LADDER_HELD.get(symbol) or [])
    _write_ladder(symbol, bid, ask, levels, "clicked", chart)


def _ladder_sample(symbol: str, book: dict[str, Any], bid: float | None, ask: float | None) -> None:
    levels = _ladder_levels(symbol, book, bid, ask)
    fingerprint = _ladder_fingerprint(levels)
    now = datetime.now(timezone.utc).timestamp()
    previous = _LADDER_LAST.get(symbol)
    if previous is not None:
        stamp, seen = previous
        if now - stamp < 15 or fingerprint == seen:
            _LADDER_HELD[symbol] = levels
            return
    _LADDER_LAST[symbol] = (now, fingerprint)
    _write_ladder(symbol, bid, ask, levels, "The ladder changed.")


def _ladder_signals(
    symbol: str,
    rows: list[dict[str, Any]],
    book: dict[str, Any],
    bid: float | None,
    ask: float | None,
) -> None:
    levels = _ladder_levels(symbol, book, bid, ask)
    _LADDER_HELD[symbol] = levels
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = _signal_key(symbol, row)
        if key is None:
            continue
        refused = str(row.get("book_refused") or "")
        if refused:
            reason = "refused: " + refused
        elif row.get("button"):
            reason = "shown"
        else:
            reason = "shown without a button"
        if _LADDER_REASON.get(key) == reason:
            continue
        _LADDER_REASON[key] = reason
        if len(_LADDER_REASON) > 2000:
            _LADDER_REASON.pop(next(iter(_LADDER_REASON)))
        _write_ladder(symbol, bid, ask, levels, reason, str(row.get("chart") or "") or None)


def _market(symbol: str, bid: float | None, ask: float | None, book: dict[str, Any], trades: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "event": "STATE",
        "symbol": symbol,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "bid": bid,
        "ask": ask,
        "delta_5s": book.get("delta_5s"),
        "delta_60s": book.get("delta_60s"),
        "vah": book.get("vah"),
        "poc": book.get("poc"),
        "val": book.get("val"),
        "unfinished_high": book.get("unfinished_high"),
        "unfinished_low": book.get("unfinished_low"),
        "size_pulled": bool(book.get("size_pulled")),
        "trades": trades,
    }


def _round(symbol: str, value: float | None) -> float | None:
    if value is None:
        return None
    step = _STEP.get(symbol, 0.01)
    return round(round(value / step) * step, 5)


def _signal_key(symbol: str, row: dict[str, Any]) -> str | None:
    side = str(row.get("side") or "")
    entry = _num(row.get("entry"))
    if side not in {"BUY", "SELL"} or entry is None:
        return None
    stop = _num(row.get("stop"))
    prices = row.get("targets") if isinstance(row.get("targets"), list) else []
    first = _num(prices[0]) if prices else None
    target = first if first is not None else _num(row.get("target"))
    return "|".join([
        symbol,
        str(row.get("chart") or ""),
        side,
        str(_round(symbol, entry)),
        str(_round(symbol, stop)),
        str(_round(symbol, target)),
    ])


def _already_open(store: dict[str, Any], symbol: str, row: dict[str, Any]) -> bool:
    """The same entry and stop are one shadow. A later target number is not a new trade."""
    side = str(row.get("side") or "")
    chart = str(row.get("chart") or "")
    entry = _round(symbol, _num(row.get("entry")))
    stop = _round(symbol, _num(row.get("stop")))
    for trade in (store.get("open") or {}).values():
        if trade.get("symbol") != symbol or str(trade.get("chart") or "") != chart:
            continue
        if str(trade.get("side") or "") != side:
            continue
        if _round(symbol, _num(trade.get("entry"))) == entry and _round(symbol, _num(trade.get("stop"))) == stop:
            return True
    return False


def _taken_how(position: dict[str, Any]) -> str:
    try:
        magic = int(position.get("magic") or 0)
    except (TypeError, ValueError):
        magic = 0
    return "auto" if magic in _BOT_MAGIC else "manual"


def _match(symbol: str, row: dict[str, Any], positions: list[dict[str, Any]]) -> dict[str, Any] | None:
    side = str(row.get("side") or "")
    entry = _num(row.get("entry"))
    stop = _num(row.get("stop"))
    if entry is None or side not in {"BUY", "SELL"}:
        return None
    band = abs(entry - stop) if stop not in (None, 0.0) else abs(entry) * 0.001
    band = max(band, _STEP.get(symbol, 0.01))
    best = None
    gap = None
    for position in positions:
        if str(position.get("side") or "") != side:
            continue
        fill = _num(position.get("price_open"))
        if fill is None:
            continue
        distance = abs(fill - entry)
        if distance <= band and (gap is None or distance < gap):
            best = position
            gap = distance
    return best


def _keep_signals(
    symbol: str,
    rows: list[dict[str, Any]],
    positions: list[dict[str, Any]],
    bid: float | None,
    ask: float | None,
    bars: list[dict[str, Any]],
    book: dict[str, Any],
) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = _signal_key(symbol, row)
        if key is None or key in _SEEN:
            continue
        _SEEN.add(key)
        position = _match(symbol, row, positions)
        how = _taken_how(position) if position is not None else "not taken"
        state = str(row.get("state") or "")
        kept.append({
            "event": "SIGNAL",
            "symbol": symbol,
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "chart": row.get("chart"),
            "side": row.get("side"),
            "entry": _num(row.get("entry")),
            "stop": _num(row.get("stop")),
            "target": _num(row.get("target")),
            "r": row.get("r"),
            "state": state,
            "tradeable": row.get("tradeable"),
            "taken": how,
            "ticket": None if position is None else position.get("ticket"),
            "line": str(row.get("note") or "")[:240],
        })
    for position in positions:
        if not isinstance(position, dict):
            continue
        ticket = str(position.get("ticket") or "")
        mark = symbol + "|open|" + ticket
        if not ticket or mark in _SEEN:
            continue
        _SEEN.add(mark)
        how = _taken_how(position)
        kept.append({
            "event": "SIGNAL_OPEN",
            "symbol": symbol,
            "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            "taken": how,
            "ticket": position.get("ticket"),
            "side": position.get("side"),
            "entry": _num(position.get("price_open")),
            "stop": _num(position.get("stop_loss")),
            "target": _num(position.get("take_profit")),
            "line": _ticket(position, bid, ask, bars, book).get("line"),
        })
    return kept


def _store_path() -> Path:
    return Path.cwd() / "state_shadow.json"


def _load_store() -> dict[str, Any]:
    path = _store_path()
    if not path.is_file():
        return {"open": {}, "done": [], "seen": [], "last": {}}
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"open": {}, "done": [], "seen": [], "last": {}}
    if not isinstance(found, dict):
        return {"open": {}, "done": [], "seen": [], "last": {}}
    found.setdefault("open", {})
    found.setdefault("done", [])
    found.setdefault("seen", [])
    found.setdefault("last", {})
    return found


def _save_store(store: dict[str, Any]) -> None:
    path = _store_path()
    path.write_text(json.dumps(store), encoding="utf-8")


def _when(value: Any) -> datetime | None:
    text = str(value or "").replace("T", " ")[:19]
    if len(text) < 19:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _hit_stop(side: str, stop: float, bar: dict[str, Any]) -> bool:
    if side == "BUY":
        low = _bar(bar, "low")
        return low is not None and low <= stop
    high = _bar(bar, "high")
    return high is not None and high >= stop


def _hit_price(side: str, price: float, bar: dict[str, Any]) -> bool:
    if side == "BUY":
        high = _bar(bar, "high")
        return high is not None and high >= price
    low = _bar(bar, "low")
    return low is not None and low <= price


def _r_from(side: str, entry: float, price: float, risk: float) -> float:
    moved = (price - entry) if side == "BUY" else (entry - price)
    return moved / risk


def _targets_of(row: dict[str, Any]) -> list[float]:
    found: list[float] = []
    prices = row.get("targets") if isinstance(row.get("targets"), list) else []
    for price in prices:
        number = _num(price)
        if number is not None and number > 0:
            found.append(number)
    one = _num(row.get("target"))
    if one is not None and one > 0 and all(abs(one - price) > 1e-9 for price in found):
        found.append(one)
    side = str(row.get("side") or "")
    if side == "BUY":
        return sorted(found)
    return sorted(found, reverse=True)


def _finish(trade: dict[str, Any], status: str, price: float, when: str, reason: str) -> None:
    risk = float(trade["risk"])
    trade["status"] = status
    trade["exit"] = round(price, 5)
    trade["exit_at"] = when
    trade["exit_r"] = round(_r_from(trade["side"], float(trade["entry"]), price, risk), 2)
    trade["reason"] = reason
    trade["line"] = f"{trade['side'].title()} {trade['chart']}. {reason} {trade['exit_r']}R. Shadow, not a broker fill. Spread is not taken off."


def _walk(trade: dict[str, Any], bars: list[dict[str, Any]], book: dict[str, Any], book_ok: bool) -> list[dict[str, Any]]:
    """The signal stop is the only stop. A 1R line is not used. Bank only when the swing and the book have both turned."""
    events: list[dict[str, Any]] = []
    if trade.get("protected"):
        trade["protected"] = False
        trade["working_stop"] = trade.get("stop")
        trade["decision"] = "Hold"
    start = _when(trade.get("from_bar")) or _when(trade.get("opened"))
    last = _when(trade.get("last_bar"))
    ordered = []
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        stamp = _when(bar.get("time"))
        if stamp is None or start is None or stamp < start:
            continue
        ordered.append((stamp, bar))
    ordered.sort(key=lambda item: item[0])
    if not ordered:
        return events
    newest = ordered[-1][0]
    fresh = []
    for stamp, bar in ordered:
        if last is not None and stamp < last:
            continue
        if last is not None and stamp == last and stamp != newest:
            continue
        fresh.append((stamp, bar))
    side = trade["side"]
    entry = float(trade["entry"])
    risk = float(trade["risk"])
    seen_low = _num(trade.get("seen_low"))
    seen_high = _num(trade.get("seen_high"))
    for index, (stamp, bar) in enumerate(fresh):
        when = stamp.strftime("%Y-%m-%d %H:%M:%S")
        trade["last_bar"] = when
        stop = float(trade["stop"])
        trade["working_stop"] = stop
        aim = _num(trade.get("aim"))
        signal_bar = start is not None and stamp == start
        if signal_bar:
            low = _bar(bar, "low")
            high = _bar(bar, "high")
            stop_hit = False
            if side == "BUY" and low is not None and seen_low is not None and low < seen_low - 1e-9 and low <= stop:
                stop_hit = True
            if side == "SELL" and high is not None and seen_high is not None and high > seen_high + 1e-9 and high >= stop:
                stop_hit = True
            aim_hit = False
            if aim is not None:
                if side == "BUY" and high is not None and seen_high is not None and high > seen_high + 1e-9 and high >= aim:
                    aim_hit = True
                if side == "SELL" and low is not None and seen_low is not None and low < seen_low - 1e-9 and low <= aim:
                    aim_hit = True
        else:
            stop_hit = _hit_stop(side, stop, bar)
            aim_hit = aim is not None and _hit_price(side, aim, bar)
        if stop_hit:
            _finish(trade, "stop", stop, when, "Stop printed first." if aim_hit else "Stop printed.")
            events.append({"event": "SHADOW_EXIT", **trade})
            return events
        high = _bar(bar, "high")
        low = _bar(bar, "low")
        favorable = None
        if side == "BUY" and high is not None:
            favorable = (high - entry) / risk
        if side == "SELL" and low is not None:
            favorable = (entry - low) / risk
        if favorable is not None:
            trade["mfe_r"] = round(max(float(trade.get("mfe_r") or 0), favorable), 2)
        if low is not None:
            seen_low = low
            trade["seen_low"] = low
        if high is not None:
            seen_high = high
            trade["seen_high"] = high
        close = _bar(bar, "close")
        came_back = False
        if close is not None and risk > 0 and float(trade.get("mfe_r") or 0) >= 1:
            moved = (close - entry) if side == "BUY" else (entry - close)
            came_back = moved <= risk * 0.25
        latest = index == len(fresh) - 1
        if "structure" not in trade:
            trade["structure"] = _structure_level(side, entry, stop, bars, start)
        level = _num(trade.get("structure"))
        closed_close = close
        closed_turned = False
        swing = "the level from the signal has not been closed back through"
        if latest and len(ordered) >= 2:
            closed_stamp, closed_bar = ordered[-2]
            closed_close = _bar(closed_bar, "close")
            swing, closed_turned = _structure_state(side, closed_close, level)
            when = closed_stamp.strftime("%Y-%m-%d %H:%M:%S")
        elif not latest:
            swing, closed_turned = _structure_state(side, close, level)
        else:
            swing, closed_turned = _structure_state(side, None, level)
        book_text, flipped = _book(side, book) if latest and book_ok else ("the book was not on this bar", False)
        trade["swing"] = swing
        trade["book"] = book_text
        if latest and book_ok and closed_turned and flipped and closed_close is not None and not _hit_stop(side, stop, ordered[-2][1]):
            _finish(trade, "bank", closed_close, when, f"Bank. A closed bar went back through the level from the signal and the book flipped. {swing[0].upper() + swing[1:]}. {book_text[0].upper() + book_text[1:]}.")
            events.append({"event": "SHADOW_EXIT", **trade})
            return events
        if aim_hit and aim is not None:
            rest = [price for price in trade.get("targets") or [] if (price > aim if side == "BUY" else price < aim)]
            if not rest:
                _finish(trade, "target", float(aim), when, "The last target printed. The state had not banked.")
                events.append({"event": "SHADOW_EXIT", **trade})
                return events
            trade["aim"] = rest[0]
            decision = "Aim"
            if closed_turned:
                line = f"{side.title()} {trade['chart']}. A target printed. Price has closed back through the level from the signal, but the book has not flipped, so the aim moves to {rest[0]}. The signal stop stays. Not an order."
            else:
                line = f"{side.title()} {trade['chart']}. A target printed. The level from the signal has not been closed back through, so the aim moves to {rest[0]}. The signal stop stays. Not an order."
        elif not latest:
            continue
        elif flipped and not closed_turned:
            decision = "Stay"
            line = f"{side.title()} {trade['chart']}. The book has turned. {swing[0].upper() + swing[1:]}, so it stays. The signal stop is not moved. Not an order."
        elif closed_turned and not flipped:
            decision = "Stay"
            line = f"{side.title()} {trade['chart']}. {swing[0].upper() + swing[1:]}. The book has not flipped, so it stays. The signal stop is not moved. Not an order."
        elif came_back:
            decision = "Stay"
            line = f"{side.title()} {trade['chart']}. Price is back at the entry. {swing[0].upper() + swing[1:]}. The signal stop is not moved. Not an order."
        else:
            if side == "SELL":
                earlier = _bar(ordered[-2][1], "low") if len(ordered) >= 2 else None
                pace = "Still making a new low." if low is not None and earlier is not None and low <= earlier else "Not making a new low."
            else:
                earlier = _bar(ordered[-2][1], "high") if len(ordered) >= 2 else None
                pace = "Still making a new high." if high is not None and earlier is not None and high >= earlier else "Not making a new high."
            decision = "Stay"
            line = f"{side.title()} {trade['chart']}. {pace} {swing[0].upper() + swing[1:]}. {book_text[0].upper() + book_text[1:]}. The signal stop stays. Not an order."
        if line != trade.get("line"):
            trade["decision"] = decision
            trade["line"] = line
            events.append({"event": "SHADOW", "symbol": trade["symbol"], "chart": trade["chart"], "side": side, "entry": entry, "stop": stop, "aim": trade.get("aim"), "mfe_r": trade.get("mfe_r"), "decision": decision, "line": line})
    return events


def _shadows(symbol: str, rows: list[dict[str, Any]], bars: list[dict[str, Any]], book: dict[str, Any]) -> list[dict[str, Any]]:
    store = _load_store()
    for key in store.get("seen") or []:
        _SEEN.add(str(key))
    now = datetime.now(timezone.utc)
    previous = _when((store.get("last") or {}).get(symbol))
    gap = previous is not None and (now - previous).total_seconds() > 180
    book_ok = _num(book.get("delta_5s")) is not None and _num(book.get("delta_60s")) is not None
    events: list[dict[str, Any]] = []
    if gap:
        missing = int((now - previous).total_seconds() // 60) if previous is not None else 0
        events.append({
            "event": "GAP",
            "symbol": symbol,
            "at": now.strftime("%Y-%m-%d %H:%M:%S"),
            "minutes": missing,
            "line": f"The desk was not recording for about {missing} minutes. Bars in that gap can still score a stop or a target. The book from those minutes was not saved, so only the newest bar can bank.",
        })
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = _signal_key(symbol, row)
        if key is None:
            continue
        mark = "shadow|" + key
        if mark in _SEEN or mark in (store.get("open") or {}) or _already_open(store, symbol, row):
            continue
        entry = _num(row.get("entry"))
        stop = _num(row.get("stop"))
        targets = _targets_of(row)
        side = str(row.get("side") or "")
        if entry is None or stop is None or entry == stop or side not in {"BUY", "SELL"} or not targets:
            continue
        _SEEN.add(mark)
        store["seen"].append(mark)
        opened = now.strftime("%Y-%m-%d %H:%M:%S")
        formed = None
        for bar in bars:
            if isinstance(bar, dict) and _when(bar.get("time")) is not None:
                formed = bar
        formed_at = _when(formed.get("time")) if formed is not None else None
        late = None
        if formed is not None:
            close = _bar(formed, "close")
            aim = targets[0]
            through_stop = close is not None and ((side == "BUY" and close <= stop) or (side == "SELL" and close >= stop))
            if through_stop and _hit_price(side, aim, formed):
                late = "The bar already here has closed through the stop, and the target is on it. No shadow. The stop is first."
            elif _hit_price(side, aim, formed):
                late = "The target was already on the bar when the signal was seen. No shadow win."
            elif through_stop:
                late = "Price had already closed through the stop when the signal was seen. No shadow."
        trade = {
            "symbol": symbol,
            "chart": row.get("chart"),
            "side": side,
            "entry": entry,
            "stop": stop,
            "working_stop": stop,
            "targets": targets,
            "aim": targets[0],
            "structure": _structure_level(side, entry, stop, bars, formed_at),
            "risk": abs(entry - stop),
            "opened": opened,
            "from_bar": formed_at.strftime("%Y-%m-%d %H:%M:%S") if formed_at is not None else opened,
            "last_bar": formed_at.strftime("%Y-%m-%d %H:%M:%S") if formed_at is not None else opened,
            "seen_low": None if formed is None else _bar(formed, "low"),
            "seen_high": None if formed is None else _bar(formed, "high"),
            "mfe_r": 0,
            "protected": False,
            "status": "late" if late else "open",
            "decision": "Late" if late else "Hold",
            "line": late or f"{side.title()} {row.get('chart')}. Watching the price and the book from the signal price {entry}. Stop stays {stop}. Aim {targets[0]}. Not a broker fill. Spread is not taken off.",
        }
        if late:
            store["done"].append(trade)
            events.append({"event": "SHADOW_LATE", **trade})
        else:
            store["open"][mark] = trade
            events.append({"event": "SHADOW_OPEN", **trade})
    still = {}
    for mark, trade in list((store.get("open") or {}).items()):
        if trade.get("symbol") != symbol:
            still[mark] = trade
            continue
        walked = _walk(trade, bars, book, book_ok)
        events.extend(walked)
        if trade.get("status") == "open":
            still[mark] = trade
        else:
            store["done"].append(trade)
    for mark, trade in (store.get("open") or {}).items():
        if trade.get("symbol") != symbol:
            still.setdefault(mark, trade)
    store["open"] = still
    store["done"] = list(store.get("done") or [])[-300:]
    store["seen"] = list(_SEEN)[-2000:]
    store["last"][symbol] = now.strftime("%Y-%m-%d %H:%M:%S")
    _save_store(store)
    for trade in store["open"].values():
        if trade.get("symbol") == symbol and trade.get("line"):
            events.append({"event": "SHADOW_NOW", "line": trade["line"], "decision": trade.get("decision"), "symbol": symbol})
    return events


def record(
    symbol: str,
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
    bars: list[dict[str, Any]] | None,
    positions: list[dict[str, Any]] | None,
    rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Save this pair, and a book line for the other three when their file is there."""
    book = book if isinstance(book, dict) else {}
    bars = bars if isinstance(bars, list) else []
    positions = positions if isinstance(positions, list) else []
    rows = rows if isinstance(rows, list) else []
    shown: list[dict[str, Any]] = []
    if symbol in SYMBOLS:
        shown = [_ticket(row, bid, ask, bars, book) for row in positions if isinstance(row, dict)]
        now = datetime.now(timezone.utc).timestamp()
        fingerprint = _fingerprint(book, bid, ask)
        if _due(symbol, fingerprint, now):
            _LAST[symbol] = (now, fingerprint)
            _append(_market(symbol, bid, ask, book, shown))
        for item in _keep_signals(symbol, rows, positions, bid, ask, bars, book):
            _append(item)
        _ladder_signals(symbol, rows, book, bid, ask)
        _ladder_sample(symbol, book, bid, ask)
        for item in _shadows(symbol, rows, bars, book):
            if item.get("event") != "SHADOW_NOW":
                _append(item)
            if item.get("line"):
                shown.append({"line": item["line"], "decision": item.get("decision") or item.get("status")})
    _others(symbol)
    if shown:
        return shown
    if symbol in SYMBOLS:
        return [{"line": "No open ticket. Shown signals are kept. Not an order.", "decision": "Hold"}]
    return []


def _others(current: str) -> None:
    try:
        from gold_shadow.mbo_book import MBO_ROOT, _roots
    except Exception:
        return
    now = datetime.now(timezone.utc).timestamp()
    for symbol in SYMBOLS:
        if symbol == current:
            continue
        root = MBO_ROOT.get(symbol)
        if not root:
            continue
        newest = None
        for folder in _roots():
            path = folder / f"zeus_mbo_{root}.json"
            if path.is_file() and (newest is None or path.stat().st_mtime > newest.stat().st_mtime):
                newest = path
        if newest is None:
            continue
        try:
            raw = json.loads(newest.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        fingerprint = _fingerprint(raw, _num(raw.get("bid")), _num(raw.get("ask")))
        if not _due(symbol, fingerprint, now):
            continue
        _LAST[symbol] = (now, fingerprint)
        _append(_market(symbol, _num(raw.get("bid")), _num(raw.get("ask")), raw, []))


def _escape(value: Any) -> str:
    text = str(value or "")
    return text.replace("&", "\u0026amp;").replace("<", "\u0026lt;").replace(">", "\u0026gt;")


def page() -> str:
    """A plain page of what has been recorded. It does not send."""
    store = _load_store()
    open_rows = list((store.get("open") or {}).values())
    done = list(store.get("done") or [])[-40:]
    tape = _path()
    recent: list[str] = []
    if tape.is_file():
        recent = tape.read_text(encoding="utf-8").splitlines()[-30:]

    def block(title: str, rows: list[dict[str, Any]]) -> str:
        if not rows:
            return f"<h2>{title}</h2><p>None.</p>"
        lines = []
        for row in rows:
            lines.append(
                "<p><b>" + _escape(row.get("symbol")) + " " + _escape(row.get("chart")) + " " + _escape(row.get("side"))
                + "</b> " + _escape(row.get("status") or row.get("decision"))
                + "<br>" + _escape(row.get("line"))
                + "<br>entry " + _escape(row.get("entry"))
                + " stop " + _escape(row.get("working_stop") or row.get("stop"))
                + " aim " + _escape(row.get("aim"))
                + " best " + _escape(row.get("mfe_r")) + "R"
                + " result " + _escape(row.get("exit_r")) + "</p>"
            )
        return f"<h2>{title}</h2>" + "".join(lines)

    body = "".join([
        "<h1>ZEUS state record</h1>",
        "<p>This page does not send an order. A shadow is the signal price, not a broker fill. The spread is not taken off. It does not use the 1R or 2R stop. The swing is the high or low that was already between the entry and the stop when the signal printed. A later pause does not replace it. A return to the entry is a stay. It banks only when price closes back through that level and both book clocks have flipped. Value high, value low and the point of control are not that level. A stop on the same bar as the target is counted first. Minutes the desk was closed are a gap. The book in a gap was not saved, so those minutes are not given a bank.</p>",
        "<p>Still not recorded: the book from before this version was running, any minute the desk and the computer were off, and a real broker fill. Those cannot be reconstructed.</p>",
        block("Open shadows", open_rows),
        block("Finished or refused", list(reversed(done))),
        "<h2>Last lines in the file</h2>",
        "".join("<p>" + _escape(line[:500]) + "</p>" for line in recent) or "<p>No file yet.</p>",
        "<p><a href=\"/v19/state.pdf\">Download the PDF</a></p>",
    ])
    return (
        "<!doctype html><html><head><meta charset=\"utf-8\"><title>ZEUS state</title>"
        "<style>body{margin:0;background:#071019;color:#e7eef5;font-family:sans-serif}"
        "header{display:flex;gap:10px;align-items:center;padding:10px 14px;background:#08131c;border-bottom:1px solid #24384c}"
        "header a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}"
        "header a.here{color:#67d6a3}main{max-width:820px;margin:24px}"
        "a{color:#69b8ff}</style></head><body>"
        "<header><span>ZEUS</span>"
        "<a href=\"/v19/private\">Private</a>"
        "<a href=\"/v19/signals\">Desk</a>"
        "<a href=\"/v19/gold\">Gold</a>"
        "<a href=\"/v19/ftmo\">FTMO</a>"
        "<a class=\"here\" href=\"/v19/state\">Record</a>"
        "</header><main>" + body + "</main></body></html>"
    )


def pdf() -> bytes:
    """A simple text PDF of the same record."""
    store = _load_store()
    lines = [
        "ZEUS state record. This is not an order.",
        "Shadow fill is the signal price. Spread is not taken off.",
        "Same bar: the stop is first. Bank needs the swing and both clocks.",
        "A gap means the desk was closed. Those minutes have no book.",
        "",
    ]
    for trade in (store.get("open") or {}).values():
        lines.append("OPEN " + str(trade.get("line") or ""))
    for trade in list(store.get("done") or [])[-30:]:
        lines.append("DONE " + str(trade.get("line") or ""))
    if len(lines) == 5:
        lines.append("Nothing recorded yet.")
    pages = [lines[index:index + 42] for index in range(0, len(lines), 42)] or [[]]
    objects: list[bytes] = []
    kids = []
    font_id = 3 + len(pages) * 2
    for index, page_lines in enumerate(pages):
        page_id = 3 + index * 2
        content_id = page_id + 1
        kids.append(f"{page_id} 0 R".encode())
        text = ["BT /F1 9 Tf 48 760 Td 14 TL"]
        for line in page_lines:
            safe = str(line).replace("\\", " ").replace("(", " ").replace(")", " ")[:110]
            text.append(f"({safe}) Tj T*")
        text.append("ET")
        stream = "\n".join(text).encode("latin-1", "replace")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {content_id} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>".encode())
        objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    # rebuild with catalog and pages first
    catalog = b"<< /Type /Catalog /Pages 2 0 R >>"
    pages_obj = b"<< /Type /Pages /Kids [" + b" ".join(kids) + b"] /Count " + str(len(pages)).encode() + b" >>"
    body_objects = [catalog, pages_obj, *objects]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(body_objects, start=1):
        offsets.append(len(out))
        out.extend(f"{number} 0 obj\n".encode())
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(body_objects)+1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(f"trailer << /Size {len(body_objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode())
    return bytes(out)
