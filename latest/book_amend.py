"""The book gate and the gold ladder scalp. A missing ladder is not an empty bid."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

GATED = {"PUSH", "INTERDAY", "INTRADAY", "PULLBACK", "RESPONSIVE", "UNFINISHED", "EXTREME", "LEAVE", "SWEEP", "SCALP", "ICEBERG"}
BOOK_DEFEND = {"UNFINISHED", "EXTREME", "SWEEP", "PULLBACK"}
BOOK_VETO = {"RESPONSIVE", "PUSH", "INTERDAY", "INTRADAY"}
SCALP_STOP = (0.50, 2.0)
SCALP_TARGET = (2.0, 5.0)
SCALP_R = 1.5


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if float(value) <= 0:
        return None
    return float(value)


def _view(symbol: str, book: dict[str, Any] | None, bid: float | None, ask: float | None) -> dict[str, Any]:
    from zeus3.v19.signals_engine import depth_state

    return depth_state(symbol, book, bid, ask)


def _rows(view: dict[str, Any]) -> list[tuple[float, float, float]]:
    found = []
    for row in view.get("rows") or []:
        try:
            found.append((float(row[0]), float(row[1]), float(row[2])))
        except (TypeError, ValueError, IndexError):
            continue
    return found


def _band(symbol: str, spread: float) -> float:
    from zeus3.v19.signals_engine import PIP

    step = float(PIP.get(symbol, 0.0) or 0.0) * 5.0
    return max(float(spread or 0.0) * 2.0, step, 1e-9)


def _near(rows: list[tuple[float, float, float]], price: float, band: float, index: int) -> float:
    return sum(row[index] for row in rows if abs(row[0] - price) <= band + 1e-9)


def _max_size(rows: list[tuple[float, float, float]], index: int) -> float:
    if not rows:
        return 0.0
    return max(row[index] for row in rows)


def _next(rows: list[tuple[float, float, float]], side: str, mark: float) -> tuple[float, float] | None:
    if side == "BUY":
        ahead = [row for row in rows if row[0] > mark and row[2] > 0]
        if not ahead:
            return None
        pick = min(ahead, key=lambda row: row[0])
        return pick[0], pick[2]
    ahead = [row for row in rows if row[0] < mark and row[1] > 0]
    if not ahead:
        return None
    pick = max(ahead, key=lambda row: row[0])
    return pick[0], pick[1]


_PREV: dict[str, dict[float, tuple[float, float]]] = {}


def _previous(symbol: str) -> dict[float, tuple[float, float]]:
    return _PREV.get(symbol) or {}


def _remember(symbol: str, rows: list[tuple[float, float, float]]) -> None:
    _PREV[symbol] = {round(row[0], 5): (row[1], row[2]) for row in rows}


def _old_size(symbol: str, price: float, band: float, index: int) -> float:
    """Live rows are (price, bid, ask). The remembered pair is (bid, ask)."""
    slot = index - 1
    if slot not in (0, 1):
        return 0.0
    total = 0.0
    for old, sizes in _previous(symbol).items():
        if abs(old - price) <= band + 1e-9:
            total += float(sizes[slot])
    return total


def _pulled(symbol: str, price: float, band: float, index: int, size: float) -> bool:
    old = _old_size(symbol, price, band, index)
    return old > 0 and size + 1e-9 < old * 0.7


def _scalp_band(symbol: str) -> tuple[tuple[float, float], tuple[float, float]]:
    """Gold stays 0.50 to 2 and 2 to 5. The other pairs use the same proportions."""
    from zeus3.v19.signals_engine import BE_MOVE

    base = float(BE_MOVE.get(symbol, 0.0) or 0.0)
    if base <= 0:
        return (0.0, 0.0), (0.0, 0.0)
    return (base * 0.25, base), (base, base * 2.5)


def wall_scalp(
    symbol: str,
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
) -> dict[str, Any]:
    """The wall is the order. The point of control is not. No wall means no scalp."""
    from zeus3.v19.signals_engine import PIP, _wait, align_ladder

    stop_band, target_band = _scalp_band(symbol)
    if stop_band[1] <= 0:
        return _wait("SCALP", "No scalp distance is set for this symbol. Not a trade.", "")
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return _wait("SCALP", "No live price. Not a trade.", "")
    if float(bid) <= 0 or float(ask) <= 0:
        return _wait("SCALP", "No live price. Not a trade.", "")
    aligned = align_ladder(symbol, book, float(bid), float(ask))
    if not aligned.get("shown"):
        if aligned.get("reason") == "BASIS_TOO_WIDE":
            return _wait("SCALP", "The futures price and this price are too far apart. Not a trade.", "")
        return _wait("SCALP", "No ladder on this price. Not a trade.", "")
    view = _view(symbol, book, bid, ask)
    if not view.get("have"):
        return _wait("SCALP", "No ladder on this price. Not a trade.", "")
    kind = str(view.get("kind") or "")
    hit = str(view.get("hit") or "")
    if kind == "split":
        return _wait("SCALP", "The 5-second and the 60-second do not agree. Not a trade.", "")
    buy = hit == "SELLERS" and kind == "wall" and _num(view.get("thick_bid")) is not None
    sell = hit == "BUYERS" and kind == "wall" and _num(view.get("thick_ask")) is not None
    if kind in {"flip_up", "flip_down"} or (hit and kind != "wall"):
        return _wait("SCALP", "The size at the wall has pulled. Not a trade.", "")
    if not buy and not sell:
        return _wait("SCALP", "Nothing is being hit at a thick price. Not a trade.", "")
    side = "BUY" if buy else "SELL"
    entry = float(ask) if side == "BUY" else float(bid)
    wall = float(view["thick_bid"] if side == "BUY" else view["thick_ask"])
    pad = max(float(spread or 0.0), float(PIP.get(symbol, 0.0) or 0.0))
    stop = wall - pad if side == "BUY" else wall + pad
    risk = abs(entry - stop)
    if risk + 1e-9 < stop_band[0]:
        return _wait("SCALP", "The stop is under the minimum for this symbol. Not a trade.", "")
    if risk > stop_band[1] + 1e-9:
        return _wait("SCALP", "The stop is over the maximum for this symbol. Not this row.", "")
    target = _num(view.get("thick_ask") if side == "BUY" else view.get("thick_bid"))
    if target is None or (side == "BUY" and target <= entry) or (side == "SELL" and target >= entry):
        return _wait("SCALP", "No thick price is in range. Not a trade.", "")
    reward = abs(target - entry)
    if reward + 1e-9 < target_band[0]:
        return _wait("SCALP", "The next thick price is too close. Not a trade.", "")
    if reward > target_band[1] + 1e-9:
        return _wait("SCALP", "The next thick price is too far. Not a trade.", "")
    multiple = reward / risk if risk > 0 else 0.0
    if multiple + 1e-9 < SCALP_R:
        return _wait("SCALP", "The target is under 1.5R. Not a trade.", "")
    return {
        "chart": "SCALP",
        "side": side,
        "reason": "SCALP",
        "entry": round(entry, 5),
        "stop": round(stop, 5),
        "risk_stop": round(stop, 5),
        "target": round(target, 5),
        "targets": [round(target, 5)],
        "r": round(multiple, 2),
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "tradeable": True,
        "button": True,
        "state": "READY",
        "market": "",
        "book_scalp": True,
        "note": (
            f"SCALP {side}. The wall at {round(wall, 5)} is being hit and the size is still there. "
            f"Stop {round(stop, 5)}. Target {round(target, 5)} {multiple:.2f}R. "
            "The whole trade comes off at that price."
        ),
    }


def gold_scalp(
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
) -> dict[str, Any]:
    """Gold only. The wall is the order. The point of control is not."""
    return wall_scalp("XAUUSD", book, bid, ask, spread)


def _covers(rows: list[tuple[float, float, float]], price: float, band: float) -> bool:
    """The ladder reached this price. A stop outside the book is not an empty offer."""
    if not rows:
        return False
    low = min(row[0] for row in rows)
    high = max(row[0] for row in rows)
    return low - band <= float(price) <= high + band


def _wick_block(symbol: str, side: str, stop: float, rows: list[tuple[float, float, float]], mark: float, band: float) -> str:
    index = 1 if side == "BUY" else 2
    if not _covers(rows, stop, band):
        return ""
    size = _near(rows, stop, band, index)
    if size <= 0:
        return "The bid behind the stop is empty. Not a trade." if side == "BUY" else "The offer behind the stop is empty. Not a trade."
    if _pulled(symbol, stop, band, index, size):
        return "The bid behind the stop is being pulled. Not a trade." if side == "BUY" else "The offer behind the stop is being pulled. Not a trade."
    nxt = _next(rows, side, mark)
    if nxt is None:
        return ""
    price, amount = nxt
    cap = _max_size(rows, 2 if side == "BUY" else 1)
    if cap <= 0 or amount + 1e-9 < cap * 0.5:
        return ""
    if _pulled(symbol, price, band, 2 if side == "BUY" else 1, amount):
        return ""
    return "A thick offer is the next price. Not a trade." if side == "BUY" else "A thick bid is the next price. Not a trade."


def book_state(side: str, view: dict[str, Any], book: dict[str, Any] | None) -> str:
    """defend, against, quiet, or missing. The same rule on every symbol.

    A buy is defended while the bids are staying or the offers are pulling.
    It is against when sellers are hitting and the bids are coming off.
    A sell is the other way around.
    """
    if not isinstance(view, dict) or not view.get("have"):
        return "missing"
    kind = str(view.get("kind") or "")
    hit = str(view.get("hit") or "")
    pulled = bool(book.get("size_pulled")) if isinstance(book, dict) else False
    if side == "BUY":
        if kind == "flip_down" or (hit == "SELLERS" and pulled):
            return "against"
        offers_pulling = kind == "flip_up"
        bids_staying = bool(view.get("thick_bid")) and kind in {"wall", "quiet", "hitting"} and not (hit == "SELLERS" and pulled)
        if offers_pulling or bids_staying:
            return "defend"
        return "quiet"
    if side == "SELL":
        if kind == "flip_up" or (hit == "BUYERS" and pulled):
            return "against"
        bids_pulling = kind == "flip_down"
        offers_staying = bool(view.get("thick_ask")) and kind in {"wall", "quiet", "hitting"} and not (hit == "BUYERS" and pulled)
        if bids_pulling or offers_staying:
            return "defend"
        return "quiet"
    return "quiet"


def _against_text(side: str) -> str:
    if side == "BUY":
        return "Sellers are hitting and the bids are coming off. The limit is off."
    return "Buyers are lifting and the offers are coming off. The limit is off."


def gate_reason(
    symbol: str,
    row: dict[str, Any],
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
) -> str:
    """The book defends a limit, or it only refuses a swing. It does not invent the price."""
    chart = str(row.get("chart") or "")
    side = str(row.get("side") or "")
    if chart not in GATED or side not in {"BUY", "SELL"} or not row.get("button"):
        return ""
    source = book if isinstance(book, dict) else {}
    view = _view(symbol, source, bid, ask)
    state = book_state(side, view, source)
    if chart in BOOK_VETO:
        return _against_text(side) if state == "against" else ""
    if chart == "LEAVE":
        if state == "missing":
            return ""
        rows = _rows(view)
        edge_name = "vah" if side == "BUY" else "val"
        edge = _num(source.get(edge_name))
        if edge is None or not rows:
            return ""
        index = 2 if side == "BUY" else 1
        size = _near(rows, float(edge), _band(symbol, spread), index)
        cap = _max_size(rows, index)
        if cap > 0 and size + 1e-9 >= cap * 0.5:
            return "The wall is still there. Price has not left."
        return ""
    if chart == "SWEEP":
        if source.get("size_pulled") and not source.get("sweep_consumed"):
            return "A pull is not a sweep. Not a trade."
        if not source.get("sweep_consumed"):
            return "Size has not traded through. Not a sweep."
    if chart == "ICEBERG" or chart == "SCALP":
        return _against_text(side) if state == "against" else ""
    if state == "missing":
        return "The book is not on this price. Not a trade."
    if state == "against":
        return _against_text(side)
    if state != "defend":
        return "The book is not defending that price. Not a trade."
    return ""


def apply_gates(
    symbol: str,
    rows: list[dict[str, Any]],
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    spread: float,
) -> None:
    from zeus3.v19.desk_rules import _refuse

    for row in rows:
        if not isinstance(row, dict):
            continue
        reason = gate_reason(symbol, row, book, bid, ask, spread)
        if not reason:
            continue
        row["book_refused"] = reason
        row["button_reason"] = reason
        _refuse(row, reason)
    view = _view(symbol, book if isinstance(book, dict) else {}, bid, ask)
    _remember(symbol, _rows(view))


def destination_line(
    trend: str,
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
    session_high: float | None,
    session_low: float | None,
) -> str:
    """Words only. It does not turn a button off."""
    text = str(trend or "")
    down = "down" in text and "not trending" not in text
    up = "up" in text and "not trending" not in text
    bid_px = _num(bid)
    ask_px = _num(ask)
    source = book if isinstance(book, dict) else {}
    lows = [
        ("unfinished low", _num(source.get("unfinished_low"))),
        ("value low", _num(source.get("val"))),
        ("session low", _num(session_low)),
    ]
    highs = [
        ("unfinished high", _num(source.get("unfinished_high"))),
        ("value high", _num(source.get("vah"))),
        ("session high", _num(session_high)),
    ]

    def nearest(names: list[tuple[str, float | None]], below: float | None, above: float | None) -> str:
        priced = [(name, price) for name, price in names if price is not None]
        if not priced or below is None or above is None:
            return ""
        if down or (not up and not down and below is not None):
            pass
        still = [(name, price) for name, price in priced if price < below - 1e-9]
        passed = [(name, price) for name, price in priced if price >= below - 1e-9]
        still.sort(key=lambda item: below - item[1])
        passed.sort(key=lambda item: item[1] - below)
        if not still and not passed:
            return ""
        if still and (not passed or (below - still[0][1]) <= (passed[0][1] - below)):
            name, price = still[0]
            return f"Next down is the {name} {price:.2f}."
        name, price = passed[0]
        if still:
            nxt, nxt_price = still[0]
            return f"The {name} {price:.2f} has already printed. Next down is the {nxt} {nxt_price:.2f}."
        return f"The {name} {price:.2f} has already printed. No price is left below."

    def nearest_up(names: list[tuple[str, float | None]]) -> str:
        priced = [(name, price) for name, price in names if price is not None]
        if not priced or ask_px is None:
            return ""
        still = [(name, price) for name, price in priced if price > ask_px + 1e-9]
        passed = [(name, price) for name, price in priced if price <= ask_px + 1e-9]
        still.sort(key=lambda item: item[1] - ask_px)
        passed.sort(key=lambda item: ask_px - item[1])
        if still and (not passed or (still[0][1] - ask_px) <= (ask_px - passed[0][1])):
            name, price = still[0]
            return f"Next up is the {name} {price:.2f}."
        if not passed:
            return ""
        name, price = passed[0]
        if still:
            nxt, nxt_price = still[0]
            return f"The {name} {price:.2f} has already printed. Next up is the {nxt} {nxt_price:.2f}."
        return f"The {name} {price:.2f} has already printed. No price is left above."

    if down and bid_px is not None:
        line = nearest(lows, bid_px, bid_px)
        return line or "No next price is below."
    if up and ask_px is not None:
        line = nearest_up(highs)
        return line or "No next price is above."
    parts = []
    if ask_px is not None:
        above = nearest_up(highs)
        if above:
            parts.append(above)
    if bid_px is not None:
        below = nearest(lows, bid_px, bid_px)
        if below:
            parts.append(below)
    return " ".join(parts) if parts else "No next price is on the chart."
