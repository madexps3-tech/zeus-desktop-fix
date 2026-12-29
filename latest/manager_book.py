"""The open ticket only. It does not open a row and it does not read the day label."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from typing import Any

MANAGED = ("XAUUSD", "BTCUSD", "NAS100", "WTI")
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
)
LOG = Path("manager_log.jsonl")
STATE = Path("manager_state.json")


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


def _next_level(side: str, price: float, book: dict[str, Any] | None) -> tuple[float | None, str]:
    source = book if isinstance(book, dict) else {}
    if side == "BUY":
        names = (("unfinished", _num(source.get("unfinished_high"))), ("value", _num(source.get("vah"))))
    else:
        names = (("unfinished", _num(source.get("unfinished_low"))), ("value", _num(source.get("val"))))
    found = [(kind, level) for kind, level in names if level is not None and (level > price if side == "BUY" else level < price)]
    if not found:
        return None, ""
    found.sort(key=lambda item: item[1], reverse=(side == "SELL"))
    return found[0][1], found[0][0]


def _with_trade(side: str, state: str, hit: str) -> bool:
    if state == "against":
        return False
    if side == "BUY":
        return hit == "BUYERS" or state == "defend"
    return hit == "SELLERS" or state == "defend"


def _printed(side: str, level: float, bid: float | None, ask: float | None) -> bool:
    if side == "BUY" and bid is not None:
        return float(bid) >= level
    if side == "SELL" and ask is not None:
        return float(ask) <= level
    return False


def _is_add(chart: str) -> bool:
    text = str(chart or "")
    return text == "ADD" or text.endswith(" ADD")


def _stop_ahead(side: str, entry: float, stop: float) -> bool:
    """The stop is in profit. Sitting on the entry is not."""
    if side == "BUY":
        return stop > entry
    if side == "SELL":
        return stop < entry
    return False


def decide(
    side: str,
    entry: float,
    stop: float,
    target: float | None,
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
    state: str,
    hit: str,
    halved: bool,
    chart: str = "",
    hold: bool = False,
) -> tuple[str, str, float | None]:
    """bank, part, move, or leave. The price is the new target when the action is move."""
    live = bid if side == "BUY" else ask
    if live is None:
        return "leave", "No live price. The ticket stays.", None
    favor = (float(live) - entry) if side == "BUY" else (entry - float(live))
    ahead, _kind = _next_level(side, float(live), book)
    opposite = (side == "BUY" and hit == "SELLERS") or (side == "SELL" and hit == "BUYERS")
    hitting_next = bool(ahead is not None and opposite and state != "against")
    name = str(chart or "")
    if name == "SCALP" and target is not None and _printed(side, target, bid, ask):
        return "bank", "The thick price printed. The whole scalp came off.", None
    if favor > 0 and state == "against":
        if _is_add(name):
            return "bank", "The other side is hitting and the size came off. The third came off.", None
        return "bank", "The other side is hitting and the size came off. The ticket came off.", None
    if _is_add(name) and favor > 0 and hitting_next:
        return "bank", "The next level is being hit against the trade. The third came off.", ahead
    if hold and hitting_next:
        if _stop_ahead(side, entry, stop):
            return "leave", "The third is the one that comes off. The stop is in profit. The original stays.", None
        return "bank", "The next level is being hit against the trade. The stop is not in profit. The original came off.", None
    if favor > 0 and hitting_next and not halved:
        return "part", "The next level is being hit against the trade. Half off.", ahead
    if name != "SCALP" and target is not None and _printed(side, target, bid, ask) and _with_trade(side, state, hit):
        further, further_kind = _next_level(side, target, book)
        if further is not None and abs(further - target) > 1e-9:
            kind_name = "unfinished price" if further_kind == "unfinished" else "value edge"
            return "move", "That price printed and the book is still going. The rest is for the next " + kind_name + " " + format(further, ".5f") + ".", further
    if favor > 0 and hitting_next and halved:
        return "bank", "The next level is being hit against the trade again. The rest came off.", ahead
    return "leave", "Left. None of those.", None


def _result(saved: dict[str, Any], bid: float | None, ask: float | None) -> str:
    hit = [str(name) for name in (saved.get("hit") or [])]
    if not hit:
        return "Still open. No target."
    names = {"TP1": "the first target", "TP2": "the first and the second", "TP3": "all of them"}
    last = hit[-1]
    return "Still open. " + names.get(last, last) + " traded."


def tend(host: Any) -> None:
    from zeus3.v19.book_amend import book_state
    from zeus3.v19.desk_rules import _load_tickets
    from zeus3.v19.private_book import _HostBook
    from zeus3.v19.signals_engine import depth_state
    from zeus3.v19.signals_page import _payload, _positions

    saved = _load_tickets()
    memory = _load_state()
    link = _HostBook(host)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    for symbol in MANAGED:
        try:
            payload = _payload(symbol, "M1", host, True)
        except Exception:
            continue
        quote = payload.get("quote") if isinstance(payload.get("quote"), dict) else {}
        bid = _num(quote.get("bid"))
        ask = _num(quote.get("ask"))
        book = payload.get("depth_book") if isinstance(payload.get("depth_book"), dict) else {}
        view = depth_state(symbol, book, bid, ask)
        ready: list[dict[str, Any]] = []
        for pos in _positions(host, symbol):
            if str(pos.get("working") or "") != "position":
                continue
            try:
                ticket = int(pos.get("ticket") or 0)
            except (TypeError, ValueError):
                continue
            row = saved.get(str(ticket))
            if not isinstance(row, dict) or not row.get("chart"):
                continue
            side = _side(str(pos.get("side") or row.get("side") or ""))
            entry = _num(pos.get("price_open")) or _num(row.get("entry"))
            stop = _num(pos.get("stop_loss")) or _num(row.get("stop"))
            target = _num(pos.get("take_profit"))
            if target is None:
                targets = row.get("targets") or []
                target = _num(targets[0]) if targets else None
            if side not in {"BUY", "SELL"} or entry is None or stop is None:
                continue
            ready.append({
                "pos": pos,
                "ticket": ticket,
                "row": row,
                "side": side,
                "entry": entry,
                "stop": stop,
                "target": target,
            })
        held = {(item["side"]) for item in ready if _is_add(str(item["row"].get("chart") or ""))}
        ready.sort(key=lambda item: 0 if _is_add(str(item["row"].get("chart") or "")) else 1)
        for item in ready:
            pos = item["pos"]
            ticket = item["ticket"]
            row = item["row"]
            side = item["side"]
            entry = item["entry"]
            stop = item["stop"]
            target = item["target"]
            chart = str(row.get("chart") or "")
            state = book_state(side, view, book)
            hit = str(view.get("hit") or "")
            prior = memory.get(str(ticket)) if isinstance(memory.get(str(ticket)), dict) else {}
            action, why, level = decide(
                side, entry, stop, target, bid, ask, book, state, hit, bool(prior.get("halved")),
                chart, side in held and not _is_add(chart),
            )
            link.last_error = ""
            done = ""
            if action == "bank":
                if link.close_ticket(ticket, pos):
                    done = "Closed."
                else:
                    done = "The close was not accepted."
            elif action == "part":
                if link.partial(ticket, pos, 50):
                    prior["halved"] = True
                    done = "Half off."
                else:
                    done = "The half was not accepted."
            elif action == "move" and level is not None:
                if link.aim(ticket, float(stop), float(level)):
                    done = "The rest moved."
                else:
                    done = "The target was not moved."
            else:
                done = "Left."
            reason = str(getattr(link, "last_error", "") or "").strip()
            if reason and reason not in done:
                done = done + " " + reason
            text = why + " " + done
            if prior.get("last") == text:
                memory[str(ticket)] = prior
                continue
            prior["last"] = text
            memory[str(ticket)] = prior
            live = bid if side == "BUY" else ask
            favor = None
            favor_r = None
            if live is not None:
                favor = (float(live) - entry) if side == "BUY" else (entry - float(live))
                risk = abs(entry - stop)
                if risk > 0:
                    favor_r = round(favor / risk, 2)
                favor = round(favor, 5)
            _write({
                "at": now,
                "symbol": symbol,
                "row": row.get("chart"),
                "ticket": ticket,
                "side": side,
                "entry": entry,
                "stop": stop,
                "target": target,
                "targets": row.get("targets") or [],
                "result": _result(row, bid, ask),
                "favor": favor,
                "favor_r": favor_r,
                "profit": pos.get("profit"),
                "action": action,
                "did": text,
            })
    _save_state(memory)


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
        watched = symbol in MANAGED
        rows = grouped[symbol][-12:]
        body = []
        for item in reversed(rows):
            favor = item.get("favor")
            favor_r = item.get("favor_r")
            far = ""
            if favor is not None:
                far = format(float(favor), ".5f")
                if favor_r is not None:
                    far += " (" + format(float(favor_r), ".2f") + "R)"
            profit = item.get("profit")
            money = "" if profit in (None, "") else " · " + str(profit)
            body.append(
                "<p><b>" + escape(str(item.get("row") or "")) + " " + escape(str(item.get("ticket") or ""))
                + "</b> " + escape(str(item.get("side") or ""))
                + " · entry " + escape(str(item.get("entry") or ""))
                + " · stop " + escape(str(item.get("stop") or ""))
                + " · target " + escape(str(item.get("target") or ""))
                + "<br>" + escape(str(item.get("result") or ""))
                + (" · went " + escape(far) if far else "")
                + escape(money)
                + "<br>" + escape(str(item.get("did") or ""))
                + " · " + escape(str(item.get("at") or ""))
                + "</p>"
            )
        if not body:
            body.append("<p class='muted'>Nothing on this symbol yet.</p>")
        note = "The manager trades this one." if watched else "Shown only. The manager does not touch it."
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
<header><b>MANAGER</b><a href="/v19/signals">Desk</a><a href="/v19/manager">This log</a></header>
<main>""" + "".join(blocks) + "</main></body></html>"
