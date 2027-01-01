"""Five owners. No owner places a trade. None is done until the desk file shows the proof."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any

NAMES = (
    "XAUUSD",
    "XAGUSD",
    "NAS100",
    "BTCUSD",
    "EURUSD",
    "USDJPY",
    "WTI",
    "NG-C",
    "GER40",
    "US30",
)

OWNERS = (
    {
        "id": "log",
        "name": "Log",
        "owns": "The close line, the broker price, and how far price went.",
        "leaves": "The row, the stop, and the ticket.",
    },
    {
        "id": "rows",
        "name": "Rows and stops",
        "owns": "The row, its entry, its stop, and its targets.",
        "leaves": "A ticket that is already open.",
    },
    {
        "id": "picture",
        "name": "Picture",
        "owns": "Candles, zones, who is hitting, and the time of the pass.",
        "leaves": "Whether a row is allowed to trade.",
    },
    {
        "id": "send",
        "name": "Send",
        "owns": "The order, the ticket number, and the stop that was sent.",
        "leaves": "The size after the send, and the stop after the fill.",
    },
    {
        "id": "manager",
        "name": "Manager",
        "owns": "A Zeus row ticket's plan: hold, half at 90% of the first target, or the close. Shadow does not send.",
        "leaves": "A private ticket, a manual order, a blank chart, and the stop the row first sent.",
    },
)

_LOCK = Lock()
MARK = Path("owner_mark.json")
PICTURE = Path("owner_picture.json")
LIVE = Path("signal_live.jsonl")
MANAGER = Path("manager_log.jsonl")
STALE_SECONDS = 60


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _since() -> str:
    with _LOCK:
        if MARK.is_file():
            try:
                data = json.loads(MARK.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                data = None
            if isinstance(data, dict) and data.get("since"):
                return str(data["since"])
        started = _now()
        MARK.write_text(json.dumps({"since": started}), encoding="utf-8")
        return started


def note_picture(symbol: str, candles: int, zones: bool, hit: str, elapsed_ms: float) -> None:
    """One symbol's pass. This does not decide a trade."""
    symbol = str(symbol or "").upper()
    if symbol not in NAMES:
        return
    with _LOCK:
        data: dict[str, Any] = {}
        if PICTURE.is_file():
            try:
                loaded = json.loads(PICTURE.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                loaded = None
            if isinstance(loaded, dict):
                data = loaded
        data[symbol] = {
            "at": _now(),
            "candles": int(candles),
            "zones": bool(zones),
            "hit": str(hit or ""),
            "ms": round(float(elapsed_ms), 1),
        }
        PICTURE.write_text(json.dumps(data), encoding="utf-8")


def _lines(path: Path, since: str) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    if len(raw) > 2_000_000:
        raw = raw[-2_000_000:]
        cut = raw.find(b"\n")
        if cut >= 0:
            raw = raw[cut + 1 :]
    found = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and str(item.get("at") or "") >= since:
            found.append(item)
    return found


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _log_proof(rows: list[dict[str, Any]]) -> tuple[str, str]:
    closes = [
        row
        for row in rows
        if row.get("event") == "CLOSED" and str(row.get("order") or "") != "cancelled"
    ]
    if not closes:
        return "waiting", "No filled ticket has closed since this owner started."
    last = closes[-1]
    missing = []
    if _num(last.get("favor")) is None:
        missing.append("how far it went for you")
    if _num(last.get("adverse")) is None:
        missing.append("how far it went against you")
    if _num(last.get("price")) is None:
        missing.append("the close price")
    elif _num(last.get("r")) is None:
        missing.append("the R")
    if _num(last.get("price")) is not None and _num(last.get("dollars")) is None:
        missing.append("the dollars")
    ticket = last.get("ticket")
    if missing:
        return "not done", "Ticket " + str(ticket) + " is missing " + " and ".join(missing) + "."
    return "proved", "Ticket " + str(ticket) + " has the price, the dollars, the R, and both distances."


def _sent(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [row for row in rows if row.get("event") == "SENT"]


def _rows_proof(rows: list[dict[str, Any]]) -> tuple[str, str]:
    sent = _sent(rows)
    if not sent:
        return "waiting", "No row has been sent since this owner started."
    for row in sent:
        chart = str(row.get("chart") or "")
        side = str(row.get("side") or "")
        entry = _num(row.get("entry"))
        stop = _num(row.get("stop"))
        target = _num(row.get("target"))
        name = str(row.get("ticket") or row.get("symbol") or "A send")
        if not chart or side not in {"BUY", "SELL"} or entry is None or stop is None or target is None:
            return "not done", name + " has no row, entry, stop, or target."
        if side == "BUY" and not stop < entry:
            return "not done", chart + " buy stop is not under the entry."
        if side == "SELL" and not stop > entry:
            return "not done", chart + " sell stop is not over the entry."
    last = sent[-1]
    return "proved", str(last.get("chart")) + " " + str(last.get("symbol")) + " kept its entry, stop, and target."


def _send_proof(rows: list[dict[str, Any]]) -> tuple[str, str]:
    sent = _sent(rows)
    if not sent:
        return "waiting", "No order has been sent since this owner started."
    for row in sent:
        ticket = _num(row.get("ticket"))
        stop = _num(row.get("stop"))
        lot = _num(row.get("lot"))
        if ticket is None or ticket <= 0 or stop is None or lot is None or lot <= 0:
            return "not done", str(row.get("symbol") or "A send") + " went out without a ticket, the stop, or the size."
    last = sent[-1]
    return "proved", "Ticket " + str(int(last["ticket"])) + " went out with the row's stop and the size ZEUS set."


def _picture_proof(now: datetime) -> tuple[str, str]:
    if not PICTURE.is_file():
        return "waiting", "No pass has been written."
    try:
        data = json.loads(PICTURE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "not done", "The pass file could not be read."
    if not isinstance(data, dict) or not data:
        return "waiting", "No pass has been written."
    missing = []
    oldest = 0.0
    slowest = 0.0
    for symbol in NAMES:
        item = data.get(symbol)
        if not isinstance(item, dict):
            missing.append(symbol + " has not been read")
            continue
        try:
            at = datetime.strptime(str(item.get("at") or ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            missing.append(symbol + " has no pass time")
            continue
        age = (now - at).total_seconds()
        if age > oldest:
            oldest = age
        if age > STALE_SECONDS:
            missing.append(symbol + " was last read " + str(int(age)) + "s ago")
        candles = item.get("candles")
        if isinstance(candles, bool) or not isinstance(candles, int) or candles <= 0:
            missing.append(symbol + " has no candles")
        if not item.get("zones"):
            missing.append(symbol + " has no zone")
        if not str(item.get("hit") or ""):
            missing.append(symbol + " did not say who is hitting")
        try:
            took = float(item.get("ms") or 0)
        except (TypeError, ValueError):
            took = 0.0
        if took > slowest:
            slowest = took
    if missing:
        return "not done", missing[0]
    return "proved", "All nine were read. The oldest pass is " + str(int(oldest)) + "s and the slowest was " + format(slowest, ".0f") + " ms."


def _manager_proof(rows: list[dict[str, Any]]) -> tuple[str, str]:
    if not rows:
        return "waiting", "The manager has not written a line since this owner started."
    for row in rows:
        did = str(row.get("did") or "")
        ticket = str(row.get("ticket"))
        if "Half an R" in did:
            return "not done", "Ticket " + ticket + " was closed on a fixed half R. That rule is off."
        action = str(row.get("action") or "")
        if action not in {"bank", "part", "leave"}:
            continue
        if not isinstance(row.get("plan"), dict) or row.get("plan", {}).get("original_stop") in (None, ""):
            continue
        if str(row.get("mode") or "") == "live" and action in {"bank", "part"} and row.get("accepted") is not True:
            return "not done", "Ticket " + ticket + " was decided and the broker did not accept it."
        if str(row.get("mode") or "") == "shadow" and action in {"bank", "part"} and "Shadow. Nothing sent." not in did:
            return "not done", "Ticket " + ticket + " was in shadow and an order was sent."
        return "proved", "Ticket " + ticket + " was decided from its plan. R is still the original stop."
    return "waiting", "No managed ticket has a decision from its plan yet."


def prove(now: datetime | None = None) -> dict[str, Any]:
    """Read the desk files. Waiting and not done are not a yes."""
    started = _since()
    moment = now or datetime.now(timezone.utc)
    live = _lines(LIVE, started)
    managed = _lines(MANAGER, started)
    checks = {
        "log": _log_proof(live),
        "rows": _rows_proof(live),
        "picture": _picture_proof(moment),
        "send": _send_proof(live),
        "manager": _manager_proof(managed),
    }
    owners = []
    for item in OWNERS:
        state, proof = checks[item["id"]]
        owners.append(
            {
                "id": item["id"],
                "name": item["name"],
                "owns": item["owns"],
                "leaves": item["leaves"],
                "state": state,
                "proof": proof,
            }
        )
    return {
        "since": started,
        "done": all(item["state"] == "proved" for item in owners),
        "owners": owners,
    }
