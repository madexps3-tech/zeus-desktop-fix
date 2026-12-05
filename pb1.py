"""Private account. Not an FTMO book. Gold is the measured book. Bitcoin is the weekend test."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROWS = {("RESPONSIVE", "RESPONSIVE"), ("UNFINISHED", "REVISIT")}
BANK = 0.90
NZ = ZoneInfo("Pacific/Auckland")
# min stop, then the distance that protects the open lot. Gold's $2. Bitcoin's $20.
SPECS = {
    "XAUUSD": ("GOLD", 2.0, 2.0),
    "BTCUSD": ("BITCOIN", 20.0, 20.0),
    "XAGUSD": ("SILVER", 0.20, 0.20),
    "NAS100": ("NASDAQ", 20.0, 20.0),
    "EURUSD": ("EURO", 0.0020, 0.0020),
    "USDJPY": ("USDJPY", 0.20, 0.20),
    "WTI": ("OIL", 0.20, 0.20),
    "NG-C": ("GAS", 0.05, 0.05),
    "GER40": ("DAX", 20.0, 20.0),
}

_GUARD = threading.Lock()
_HOST: Any = None
_THREAD: threading.Thread | None = None


def _file() -> Path:
    return Path.cwd() / "private_book.json"


def default_config() -> dict[str, Any]:
    return {
        "armed": False,
        "risk_pct": 1.0,
        "max_open": 7,
        "symbols": ["XAUUSD"],
        "hours": True,
        "sent": {},
        "log": [],
    }


def load_config() -> dict[str, Any]:
    cfg = default_config()
    try:
        found = json.loads(_file().read_text(encoding="utf-8"))
    except Exception:
        return cfg
    if isinstance(found, dict):
        cfg.update(found)
    cfg["armed"] = bool(cfg.get("armed"))
    try:
        cfg["risk_pct"] = float(cfg.get("risk_pct") or 0)
    except (TypeError, ValueError):
        cfg["risk_pct"] = 0.0
    try:
        cfg["max_open"] = max(1, int(cfg.get("max_open") or 2))
    except (TypeError, ValueError):
        cfg["max_open"] = 2
    picked = [str(name).upper() for name in (cfg.get("symbols") or []) if str(name).upper() in SPECS]
    cfg["symbols"] = picked or ["XAUUSD"]
    cfg["hours"] = bool(cfg.get("hours", True))
    sent = cfg.get("sent")
    cfg["sent"] = sent if isinstance(sent, dict) else {}
    cfg["log"] = list(cfg.get("log") or [])[-40:]
    return cfg


def store_config(cfg: dict[str, Any]) -> None:
    cfg["log"] = list(cfg.get("log") or [])[-40:]
    _file().write_text(json.dumps(cfg), encoding="utf-8")


def say(cfg: dict[str, Any], line: str) -> None:
    previous = list(cfg.get("log") or [])
    if previous and previous[-1].endswith("  " + line):
        return
    stamp = datetime.now(NZ).strftime("%H:%M:%S")
    previous.append(stamp + "  " + line)
    cfg["log"] = previous[-40:]


def stop_distance(entry: float, stop: float) -> float:
    return abs(float(entry) - float(stop))


def bank_price(side: str, entry: float, target: float) -> float | None:
    """Ninety percent of the way from the entry to the first target."""
    entry = float(entry)
    target = float(target)
    if side == "BUY" and target <= entry:
        return None
    if side == "SELL" and target >= entry:
        return None
    if side not in {"BUY", "SELL"}:
        return None
    return entry + (target - entry) * BANK


def order_plan(
    side: str,
    entry: float,
    stop: float,
    bid: float | None,
    ask: float | None,
) -> tuple[str | None, float | None]:
    """Limit at the signal while it is still there. If price is already better, take that. Never pay up."""
    if side == "BUY" and ask is not None:
        if float(ask) <= float(stop):
            return None, None
        if float(entry) < float(ask):
            return "BUY_LIMIT", float(entry)
        return "MARKET_BUY", None
    if side == "SELL" and bid is not None:
        if float(bid) >= float(stop):
            return None, None
        if float(entry) > float(bid):
            return "SELL_LIMIT", float(entry)
        return "MARKET_SELL", None
    return None, None


def clock_applies(symbol: str) -> bool:
    """The 6pm to 3am window is gold's. Bitcoin made half its week outside it."""
    return symbol != "BTCUSD"


def in_hours(moment: datetime | None = None) -> bool:
    """6pm to 3am, New Zealand. The gold week lived in that window."""
    moment = moment or datetime.now(NZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=NZ)
    else:
        moment = moment.astimezone(NZ)
    return moment.hour >= 18 or moment.hour < 3


def row_ok(row: dict[str, Any], min_stop: float) -> bool:
    chart = str(row.get("chart") or "")
    reason = str(row.get("reason") or "")
    if (chart, reason) not in ROWS:
        return False
    if not row.get("tradeable") or not row.get("button"):
        return False
    if str(row.get("state") or "") in {"LATE", "OPEN"} or row.get("late"):
        return False
    if str(row.get("side") or "") not in {"BUY", "SELL"}:
        return False
    try:
        entry = float(row.get("entry"))
        stop = float(row.get("risk_stop") or row.get("stop"))
        target = float((row.get("targets") or [row.get("target")])[0])
    except (TypeError, ValueError, IndexError):
        return False
    if stop_distance(entry, stop) + 1e-9 < float(min_stop):
        return False
    return bank_price(str(row.get("side")), entry, target) is not None


def choose(rows: list[dict[str, Any]], min_stop: float) -> dict[str, Any] | None:
    for row in rows:
        if row_ok(row, min_stop):
            return row
    return None


def may_add(positions: list[dict[str, Any]], max_open: int) -> bool:
    """Another lot only when every open trade is already protected, and the cap allows it."""
    if len(positions) >= max_open:
        return False
    return all(bool(row.get("protected")) for row in positions)


def _pending(cfg: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    found = cfg.setdefault("pending", {})
    rows = found.get(symbol)
    if not isinstance(rows, list):
        rows = []
    found[symbol] = rows
    return rows


def _ticket(result: Any) -> int | None:
    if not isinstance(result, dict):
        return None
    execution = result.get("execution") if isinstance(result.get("execution"), dict) else result
    broker = execution.get("broker_result") if isinstance(execution, dict) else None
    if not isinstance(broker, dict):
        return None
    raw = broker.get("order_id")
    if raw in {None, ""}:
        raw = broker.get("order")
    try:
        ticket = int(raw)
