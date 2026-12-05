"""Private account. Not an FTMO book. Gold is the measured book. Bitcoin is the weekend test."""

from __future__ import annotations

import json
import os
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
        "private_login": None,
        "challenge_login": None,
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
    cfg["private_login"] = _pin(cfg.get("private_login"))
    cfg["challenge_login"] = _pin(cfg.get("challenge_login"))
    if _same_pin(cfg["private_login"], cfg["challenge_login"] or {}):
        cfg["challenge_login"] = None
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


def _pin(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    try:
        login = int(raw.get("login") or 0)
    except (TypeError, ValueError):
        return None
    server = str(raw.get("server") or "")
    if login <= 0 or not server:
        return None
    return {
        "login": login,
        "server": server,
        "terminal_path": str(raw.get("terminal_path") or ""),
        "folder": str(raw.get("folder") or ""),
    }


def _same_pin(pin: dict[str, Any] | None, bound: dict[str, Any]) -> bool:
    if not pin or not bound.get("login"):
        return False
    try:
        same_login = int(pin["login"]) == int(bound["login"])
    except (TypeError, ValueError):
        return False
    return same_login and str(pin.get("server") or "") == str(bound.get("server") or "")


def _same_path(left: str, right: str) -> bool:
    if not left or not right:
        return True
    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(os.path.normpath(right))


def private_block(cfg: dict[str, Any], bound: dict[str, Any]) -> str | None:
    """Private sends only on the pinned personal login. The challenge login is refused."""
    if not bound.get("login"):
        return "No login on the attached terminal. Nothing sent."
    if _same_pin(cfg.get("challenge_login"), bound):
        return "This login is the challenge account. Private will not send."
    pin = cfg.get("private_login")
    if not isinstance(pin, dict):
        return "Pick the personal login first. Nothing sent."
    if not _same_pin(pin, bound):
        return (
            "Attached login is "
            + str(bound.get("login"))
            + ", not personal "
            + str(pin.get("login"))
            + ". Nothing sent."
        )
    if not _same_path(str(pin.get("terminal_path") or ""), str(bound.get("terminal_path") or "")):
        return "This login is open in a different MetaTrader folder. Nothing sent."
    return None


def _bound(host: Any) -> dict[str, Any]:
    empty: dict[str, Any] = {
        "login": None,
        "server": "",
        "company": None,
        "balance": None,
        "equity": None,
        "terminal_path": "",
        "folder": "",
    }
    if host is None:
        return empty
    try:
        truth = host.runtime.core.broker_truth.get(host.runtime.worker.profile_id)
        account = getattr(truth, "account", None)
        path = str(host.runtime.worker.config.terminal_path or "")
    except Exception:
        return empty
    if account is None:
        return empty
    folder = Path(path).parent.name if path else ""
    balance = getattr(account, "balance", None)
    equity = getattr(account, "equity", None)
    try:
        login = int(getattr(account, "login", 0) or 0)
    except (TypeError, ValueError):
        login = 0
    return {
        "login": login or None,
        "server": str(getattr(account, "server", "") or ""),
        "company": getattr(account, "company", None),
        "balance": None if balance is None else float(balance),
        "equity": None if equity is None else float(equity),
        "terminal_path": path,
        "folder": folder,
    }


def _book_positions(host: Any, symbol: str) -> list[dict[str, Any]]:
    from zeus3.v19.signals_page import _broker_protected, _positions

    rows = _positions(host, symbol)
    for row in rows:
        row["protected"] = _broker_protected(row)
    return rows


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


