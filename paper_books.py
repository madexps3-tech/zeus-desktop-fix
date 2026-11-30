"""Paper logs only. Nothing here sends an order.

The fill is the broker bid or ask. The futures book only decides.
A stale quote writes nothing.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATE = Path.cwd() / "paper_books.json"
GOLD = 100.0
RUNS = {"XAUUSD", "EURUSD", "USDJPY"}
BOOKS = ("bank4", "flow6", "flowhalf")
SCRATCH = "ftmo-scratch-1"
NAMES = {
    "bank4": "Bank $4",
    "flow6": "Book, back to $2 after $6",
    "flowhalf": "Book, half the best",
    "oldrange": "Old range, far target",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _load() -> dict[str, Any]:
    if not STATE.is_file():
        return {}
    try:
        payload = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _save(state: dict[str, Any]) -> None:
    STATE.write_text(json.dumps(state), encoding="utf-8")


def _scratch(state: dict[str, Any]) -> bool:
    """The old FTMO results are dropped once. The compare book is left as it is."""
    if state.get("ftmo_scratch") == SCRATCH:
        return False
    state["ftmo"] = _empty()["ftmo"]
    state["taken"] = [
        row for row in (state.get("taken") or [])
        if not str(row.get("book") or "").startswith("ftmo")
    ]
    state["ftmo_scratch"] = SCRATCH
    return True


def _empty() -> dict[str, Any]:
    ftmo = {}
    for name in BOOKS:
        ftmo[name] = {"balance": 50000.0, "day": "", "day_start": 50000.0, "day_pnl": 0.0, "stopped": False, "open": None}
    return {"taken": [], "open": {}, "ftmo": ftmo, "runs": [], "seen_runs": []}


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _flow(side: str, book: dict[str, Any] | None) -> str:
    book = book if isinstance(book, dict) else {}
    delta = _num(book.get("delta_60s"))
    if delta is None:
        return "missing"
    if delta == 0:
        return "quiet"
    if (side == "BUY" and delta > 0) or (side == "SELL" and delta < 0):
        return "pushing"
    return "turned"


def _profit(side: str, entry: float, bid: float, ask: float) -> float:
    return (bid - entry) if side == "BUY" else (entry - ask)


def _stopped(side: str, stop: float, bid: float, ask: float) -> bool:
    return bid <= stop if side == "BUY" else ask >= stop


def _hit(side: str, price: float, bid: float, ask: float) -> bool:
    return bid >= price if side == "BUY" else ask <= price


def _levels(pools: list[dict[str, Any]], book: dict[str, Any] | None, bid: float, ask: float) -> tuple[list[float], list[float]]:
    mid = (bid + ask) / 2
    span = max(abs(mid) * 0.02, 1.0)
    highs: list[float] = []
    lows: list[float] = []

    def add(bucket: list[float], price: Any) -> None:
        value = _num(price)
        if value is None or value <= 0 or abs(value - mid) > span:
            return
        if any(abs(value - kept) <= abs(mid) * 1e-6 for kept in bucket):
            return
        bucket.append(value)

    for pool in pools or []:
        if not isinstance(pool, dict):
            continue
        kind = str(pool.get("kind") or "")
        if kind == "RANGE":
            add(highs, pool.get("high"))
            add(lows, pool.get("low"))
        elif kind == "HIGH":
            add(highs, pool.get("price"))
        elif kind == "LOW":
            add(lows, pool.get("price"))
    if isinstance(book, dict):
        add(highs, book.get("unfinished_high"))
        add(lows, book.get("unfinished_low"))
    return highs, lows


def _qualify(row: dict[str, Any], bid: float, ask: float) -> dict[str, Any] | None:
    if str(row.get("chart") or "") != "RESPONSIVE":
        return None
    side = str(row.get("side") or "")
    if side not in {"BUY", "SELL"} or row.get("target_passed"):
        return None
    try:
        stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        target = float((row.get("targets") or [row.get("target")])[0])
    except (TypeError, ValueError, IndexError):
        return None
    fill = ask if side == "BUY" else bid
    if fill <= 0 or stop <= 0:
        return None
    if side == "BUY" and not (stop < fill and target > fill):
        return None
    if side == "SELL" and not (stop > fill and target < fill):
        return None
    risk = abs(fill - stop)
    if risk + 1e-9 < 2 or risk - 1e-9 > 8:
        return None
    market = str(row.get("market") or "").upper()
    if market == "RANGE" and (abs(target - fill) + 1e-9 < risk or abs(target - fill) > 8 + 1e-9):
        return None
    return {"side": side, "fill": fill, "stop": stop, "target": target, "risk": risk, "market": market or "not read"}


def _close_trade(trade: dict[str, Any], reason: str, price: float, when: str) -> dict[str, Any]:
    side = str(trade["side"])
    entry = float(trade["entry"])
    move = (price - entry) if side == "BUY" else (entry - price)
    lot = float(trade.get("lot") or 1.0)
    dollars = round(move * GOLD * lot, 2)
    return {
        "time": trade.get("time"),
        "closed": when,
        "book": trade.get("book"),
        "market": trade.get("market"),
        "side": side,
        "entry": round(entry, 5),
        "stop": trade.get("stop"),
        "target": trade.get("target"),
        "risk": trade.get("risk"),
        "exit": round(price, 5),
        "why": reason,
        "move": round(move, 5),
        "lot": lot,
        "dollars": dollars,
        "order": "no",
    }


def _watch_one(trade: dict[str, Any], bid: float, ask: float, book: dict[str, Any] | None, when: str) -> dict[str, Any] | None:
    side = str(trade["side"])
    entry = float(trade["entry"])
    stop = float(trade["stop"])
    target = float(trade["target"])
    risk = float(trade["risk"])
    name = str(trade["book"])
    profit = _profit(side, entry, bid, ask)
    best = max(float(trade.get("best") or 0.0), profit)
    trade["best"] = best
    trade["flow"] = _flow(side, book)
    if _stopped(side, stop, bid, ask):
        fill = min(stop, bid) if side == "BUY" else max(stop, ask)
        return _close_trade(trade, "Stop", fill, when)
    if name == "bank4" and profit + 1e-9 >= 4:
        return _close_trade(trade, "Bank $4", entry + 4 if side == "BUY" else entry - 4, when)
    if name == "flow6":
        if trade["flow"] == "turned":
            return _close_trade(trade, "Book turned", bid if side == "BUY" else ask, when)
        if best + 1e-9 >= 6 and profit <= 2 + 1e-9:
            return _close_trade(trade, "Back to $2", bid if side == "BUY" else ask, when)
    if name == "flowhalf":
        if profit + 1e-9 >= 2 and trade["flow"] in {"quiet", "turned", "missing"}:
            return _close_trade(trade, "Book closed", bid if side == "BUY" else ask, when)
        if best + 1e-9 >= risk and profit <= best / 2 + 1e-9:
            return _close_trade(trade, "Gave back half", bid if side == "BUY" else ask, when)
        if trade["flow"] == "pushing" and _hit(side, target, bid, ask):
            return _close_trade(trade, "Target", target, when)
    if name == "oldrange" and _hit(side, target, bid, ask):
        return _close_trade(trade, "Far target", target, when)
    return None


def _lot(balance: float, risk: float) -> float:
    if risk <= 0 or balance <= 0:
        return 0.0
    return (balance * 0.005) / (risk * GOLD)


def _open_trade(name: str, found: dict[str, Any], when: str, lot: float) -> dict[str, Any]:
    return {
        "book": name,
        "time": when,
        "market": found["market"],
        "side": found["side"],
        "entry": found["fill"],
        "stop": found["stop"],
        "target": found["target"],
        "risk": found["risk"],
        "best": 0.0,
        "flow": "",
        "lot": lot,
        "order": "no",
    }


def _roll_day(book: dict[str, Any], day: str) -> None:
    if book.get("day") == day:
        return
    book["day"] = day
    book["day_start"] = float(book.get("balance") or 50000.0)
    book["day_pnl"] = 0.0
    book["stopped"] = False


def update_paper(
    symbol: str,
    rows: list[dict[str, Any]],
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
    bars: list[dict[str, Any]] | None,
    pools: list[dict[str, Any]] | None,
    stale: bool,
) -> None:
    if stale or not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)):
        return
    if isinstance(bid, bool) or isinstance(ask, bool) or float(bid) <= 0 or float(ask) <= 0:
        return
    bid = float(bid)
    ask = float(ask)
    state = _load() or _empty()
    if _scratch(state):
        _save(state)
    state.setdefault("taken", [])
    state.setdefault("open", {})
    state.setdefault("runs", [])
    state.setdefault("seen_runs", [])
    ftmo = state.setdefault("ftmo", _empty()["ftmo"])
    when = _now()
    day = when[:10]
    if symbol == "XAUUSD":
        for name in list(BOOKS) + ["oldrange"]:
            trade = (state.get("open") or {}).get(name)
            if not isinstance(trade, dict):
                continue
            closed = _watch_one(trade, bid, ask, book, when)
            if closed is None:
                continue
            state["taken"].append(closed)
            state["open"].pop(name, None)
            if name not in BOOKS:
                continue
            account = ftmo.setdefault(name, _empty()["ftmo"][name])
            _roll_day(account, day)
            if isinstance(account.get("open"), dict) and account["open"].get("time") == trade.get("time"):
                cash = _close_trade(account["open"], closed["why"], float(closed["exit"]), when)
                account["balance"] = round(float(account.get("balance") or 50000.0) + float(cash["dollars"]), 2)
                account["day_pnl"] = round(float(account.get("day_pnl") or 0.0) + float(cash["dollars"]), 2)
                account["open"] = None
                cash["balance"] = account["balance"]
                cash["book"] = "ftmo " + name
                state["taken"].append(cash)
                start = float(account.get("day_start") or account["balance"])
                if account["day_pnl"] <= -0.025 * start:
                    account["stopped"] = True
        found = None
        for row in rows or []:
            found = _qualify(row, bid, ask)
            if found is not None:
                break
        if found is not None:
            stop_id = round(float(found["stop"]), 2)
            seen = state.setdefault("stops", [])
            key = day + "|" + found["side"] + "|" + str(stop_id)
            if key not in seen:
                if any(isinstance((state.get("open") or {}).get(name), dict) for name in BOOKS):
                    found = None
                else:
                    opened = False
                    for name in BOOKS:
                        state["open"][name] = _open_trade(name, found, when, 1.0)
                        opened = True
                        account = ftmo.setdefault(name, _empty()["ftmo"][name])
                        _roll_day(account, day)
                        start = float(account.get("day_start") or 50000.0)
                        if account.get("stopped") or isinstance(account.get("open"), dict):
                            continue
                        lot = _lot(float(account.get("balance") or 50000.0), float(found["risk"]))
                        risk_dollars = lot * float(found["risk"]) * GOLD
                        if float(account.get("day_pnl") or 0.0) - risk_dollars <= -0.025 * start:
                            account["stopped"] = True
                            continue
                        account["open"] = _open_trade(name, found, when, round(lot, 4))
                    if opened:
                        seen.append(key)
        old = None
        for row in rows or []:
            item = row.get("old_range") if isinstance(row, dict) else None
            if isinstance(item, dict):
                old = item
                break
        if isinstance(old, dict) and not isinstance(state.get("open", {}).get("oldrange"), dict):
            try:
                side = str(old.get("side") or "")
                stop = float(old.get("stop"))
                target = float(old.get("target"))
            except (TypeError, ValueError):
                side = ""
                stop = target = 0.0
            fill = ask if side == "BUY" else bid
            risk = abs(fill - stop) if fill > 0 and stop > 0 else 0.0
            valid = side in {"BUY", "SELL"} and risk + 1e-9 >= 2 and (
                (side == "BUY" and stop < fill and target > fill) or (side == "SELL" and stop > fill and target < fill)
            )
            far = abs(target - fill) > 8 + 1e-9 or abs(target - fill) + 1e-9 < risk
            if valid and far:
                seen = state.setdefault("stops", [])
                key = day + "|OLD|" + side + "|" + str(round(stop, 2))
                if key not in seen:
                    state["open"]["oldrange"] = _open_trade("oldrange", {
                        "side": side,
                        "fill": fill,
                        "stop": stop,
                        "target": target,
                        "risk": risk,
                        "market": "RANGE",
                    }, when, 1.0)
                    seen.append(key)
        for name in BOOKS:
            account = ftmo.setdefault(name, _empty()["ftmo"][name])
            _roll_day(account, day)
            live = account.get("open")
            if not isinstance(live, dict):
                account["floating"] = 0.0
                continue
            floating = _profit(str(live["side"]), float(live["entry"]), bid, ask) * GOLD * float(live.get("lot") or 0.0)
            account["floating"] = round(floating, 2)
            start = float(account.get("day_start") or 50000.0)
            if float(account.get("day_pnl") or 0.0) + floating <= -0.025 * start:
                cash = _close_trade(live, "Day stop", bid if live["side"] == "BUY" else ask, when)
                account["balance"] = round(float(account.get("balance") or 50000.0) + float(cash["dollars"]), 2)
                account["day_pnl"] = round(float(account.get("day_pnl") or 0.0) + float(cash["dollars"]), 2)
                account["open"] = None
                account["floating"] = 0.0
                account["stopped"] = True
                cash["balance"] = account["balance"]
                state["taken"].append({**cash, "book": "ftmo " + name})
    if symbol in RUNS:
        _watch_runs(state, symbol, bid, ask, book, bars or [], pools or [], when)
    _save(state)


def _watch_runs(
    state: dict[str, Any],
    symbol: str,
    bid: float,
    ask: float,
    book: dict[str, Any] | None,
    bars: list[dict[str, Any]],
    pools: list[dict[str, Any]],
    when: str,
) -> None:
    word = _flow("BUY", book)
    highs, lows = _levels(pools, book, bid, ask)
    closed = [bar for bar in bars if isinstance(bar, dict) and bar.get("high") is not None]
    if len(closed) >= 2:
        bar = closed[-2]
        try:
            high = float(bar["high"])
            low = float(bar["low"])
            close = float(bar["close"])
            stamp = str(bar.get("time") or when)
        except (TypeError, ValueError):
            high = low = close = 0.0
            stamp = ""
        day = when[:10]
        if high > 0 and word == "turned":
            for level in highs:
                if high > level and close < level:
                    key = "|".join((day, symbol, "SELL", str(round(level, 5))))
                    if key not in state["seen_runs"]:
                        state["seen_runs"].append(key)
                        state["runs"].append({
                            "time": stamp[:19].replace("T", " "),
                            "symbol": symbol,
                            "side": "SELL",
                            "level": round(level, 5),
                            "poke": round(high - level, 5),
                            "entry": round(bid, 5),
                            "stop": round(high, 5),
                            "result": "Open",
                            "order": "no",
                        })
        if low > 0 and _flow("SELL", book) == "turned":
            for level in lows:
                if low < level and close > level:
                    key = "|".join((day, symbol, "BUY", str(round(level, 5))))
                    if key not in state["seen_runs"]:
                        state["seen_runs"].append(key)
                        state["runs"].append({
                            "time": stamp[:19].replace("T", " "),
                            "symbol": symbol,
                            "side": "BUY",
                            "level": round(level, 5),
                            "poke": round(level - low, 5),
                            "entry": round(ask, 5),
                            "stop": round(low, 5),
                            "result": "Open",
                            "order": "no",
                        })
    for row in state["runs"]:
        if row.get("symbol") != symbol or row.get("result") != "Open":
            continue
        side = str(row.get("side") or "")
        try:
            entry = float(row["entry"])
            stop = float(row["stop"])
            poke = float(row["poke"])
        except (TypeError, ValueError):
            continue
        target = entry - poke if side == "SELL" else entry + poke
        if _stopped(side, stop, bid, ask):
            row["result"] = "Stop"
        elif _hit(side, target, bid, ask):
            row["result"] = "Snap"


def paper_view() -> dict[str, Any]:
    state = _load() or _empty()
    if _scratch(state):
        _save(state)
    return state


def _page(title: str, body: str) -> str:
    return """<!doctype html><html><head><meta charset="utf-8"><title>""" + title + """</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88;--warn:#e9c66b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:14px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}
h1{font-size:22px;margin:16px 0 8px}
main{padding:16px 20px;max-width:1100px}
.muted{color:var(--muted)} .warn{color:var(--warn)} .good{color:var(--good)} .bad{color:var(--bad)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;margin:12px 0}
table{width:100%;border-collapse:collapse;font:12px Consolas,monospace}
th{color:var(--muted);text-align:left;font-size:11px;padding:8px}
td{padding:8px;border-top:1px solid #1a2c3c}
</style></head><body>
<header>
  <a href="/v19/signals">SIGNALS</a>
  <a href="/v19/bank">BANK</a>
  <a href="/v19/compare">COMPARE</a>
  <a href="/v19/ftmo">FTMO</a>
  <a href="/v19/run">STOP RUN</a>
  <span class="warn">Paper only. Nothing on this page sends an order.</span>
</header>
<main>
""" + body + """
</main></body></html>"""


def render_compare_page() -> str:
    state = paper_view()
    rows = []
    for row in reversed(list(state.get("taken") or [])):
        if str(row.get("book") or "").startswith("ftmo"):
            continue
        tone = "good" if float(row.get("dollars") or 0) > 0 else "bad"
        rows.append(
            "<tr><td>" + str(row.get("time") or "") + "</td><td>" + NAMES.get(str(row.get("book")), str(row.get("book")))
            + "</td><td>" + str(row.get("market") or "") + "</td><td>" + str(row.get("side") or "")
            + "</td><td>" + str(row.get("entry") or "") + "</td><td>" + str(row.get("stop") or "")
            + "</td><td>" + str(row.get("why") or "") + "</td><td class=\"" + tone + "\">$"
            + format(float(row.get("dollars") or 0), ".2f") + "</td></tr>"
        )
    open_rows = []
    for name, trade in (state.get("open") or {}).items():
        if isinstance(trade, dict):
            open_rows.append("<div>" + NAMES.get(name, name) + " " + str(trade.get("side")) + " from " + str(round(float(trade.get("entry") or 0), 2)) + " · best $" + format(float(trade.get("best") or 0), ".2f") + "</div>")
    body = (
        "<h1>Gold compare</h1>"
        "<p class=\"muted\">The same gold responsive entry on three exits, plus the old range rule on its own. "
        "One lot. A dollar of gold is $100. A buy is filled at the ask and a sell at the bid. "
        "The old book is only the range trade the $8 rule refuses. The far target stays, and the other three are not opened on it. "
        "The $2 bank page is not this table. Nothing is sent.</p>"
        "<div class=\"card\">" + ("".join(open_rows) or "No open paper trade.") + "</div>"
        "<table><tr><th>Time</th><th>Book</th><th>Market</th><th>Side</th><th>Entry</th><th>Stop</th><th>Why</th><th>1 lot</th></tr>"
        + ("".join(rows) or "<tr><td colspan=\"8\" class=\"muted\">No closed paper trade yet. A line is written only while the gold quote is live.</td></tr>")
        + "</table>"
    )
    return _page("ZEUS Compare", body)


def render_ftmo_page() -> str:
    state = paper_view()
    cards = []
    for name in BOOKS:
        account = (state.get("ftmo") or {}).get(name) or {}
        closed = float(account.get("balance") or 50000.0)
        floating = float(account.get("floating") or 0.0)
        equity = closed + floating
        live = account.get("open") if isinstance(account.get("open"), dict) else None
        text = "No open trade."
        if live:
            text = (
                str(live.get("side")) + " " + str(round(float(live.get("entry") or 0), 2))
                + " · lot " + str(live.get("lot"))
                + " · open " + format(floating, ".2f")
            )
        tone = "good" if equity >= 50000 else "bad"
        stopped = " Day stopped at 2.5%." if account.get("stopped") else ""
        cards.append(
            "<div class=\"card\"><b>" + NAMES.get(name, name) + "</b><div class=\"" + tone + "\">$"
            + format(equity, ".2f") + "</div><div class=\"muted\">Closed $" + format(closed, ".2f")
            + ". " + text + stopped + "</div></div>"
        )
    rows = []
    for row in reversed(list(state.get("taken") or [])):
        if not str(row.get("book") or "").startswith("ftmo"):
            continue
        dollars = float(row.get("dollars") or 0)
        tone = "good" if dollars > 0 else "bad"
        book = str(row.get("book") or "").replace("ftmo ", "", 1)
        rows.append(
            "<tr><td>" + str(row.get("closed") or row.get("time") or "") + "</td><td>"
            + NAMES.get(book, book) + "</td><td>" + str(row.get("side") or "")
            + "</td><td>" + str(row.get("entry") or "") + "</td><td>" + str(row.get("exit") or "")
            + "</td><td>" + str(row.get("why") or "") + "</td><td>" + str(row.get("lot") or "")
            + "</td><td class=\"" + tone + "\">$" + format(dollars, ".2f")
            + "</td><td>$" + format(float(row.get("balance") or 0), ".2f") + "</td></tr>"
        )
    body = (
        "<h1>FTMO paper</h1>"
        "<p class=\"muted\">Started again at $50,000. 0.5% a trade. One gold trade. The day stops at 2.5%, and the open trade counts. "
        "The number on the card is the account now, closed result plus the open trade. "
        "Each closed trade is one line, with the balance after it. Nothing is sent.</p>"
        + "".join(cards)
        + "<table><tr><th>Closed</th><th>Book</th><th>Side</th><th>Entry</th><th>Exit</th><th>Why</th><th>Lot</th><th>P/L</th><th>Balance</th></tr>"
        + ("".join(rows) or "<tr><td colspan=\"9\" class=\"muted\">No closed trade yet. The account is $50,000.</td></tr>")
        + "</table>"
        + "<script>setTimeout(function(){location.reload()},5000)</script>"
    )
    return _page("ZEUS FTMO", body)


def render_run_page() -> str:
    state = paper_view()
    rows = []
    for row in reversed(list(state.get("runs") or [])):
        rows.append(
            "<tr><td>" + str(row.get("time") or "") + "</td><td>" + str(row.get("symbol") or "")
            + "</td><td>" + str(row.get("side") or "") + "</td><td>" + str(row.get("level") or "")
            + "</td><td>" + str(row.get("poke") or "") + "</td><td>" + str(row.get("entry") or "")
            + "</td><td>" + str(row.get("result") or "") + "</td></tr>"
        )
    body = (
        "<h1>Stop run</h1>"
        "<p class=\"muted\">Gold, euro, and yen. One line when the price trades through a saved high or low, "
        "the close comes back through it, and the 60-second book has turned. The same run is written once.</p>"
        "<table><tr><th>Time</th><th>Symbol</th><th>Side</th><th>Level</th><th>Poke</th><th>Fill</th><th>Result</th></tr>"
        + ("".join(rows) or "<tr><td colspan=\"7\" class=\"muted\">No run yet.</td></tr>")
        + "</table>"
    )
    return _page("ZEUS Stop run", body)
