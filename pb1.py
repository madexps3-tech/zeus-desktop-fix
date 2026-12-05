"""Private account. Not an FTMO book. Gold is the measured book. Bitcoin is the weekend test."""

from __future__ import annotations

import json
import math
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
        "vps": False,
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
    cfg["vps"] = bool(cfg.get("vps"))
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


def book_route(cfg: dict[str, Any], bound: dict[str, Any]) -> str:
    """Host when this window is the personal login. Side when that login is another terminal."""
    pin = cfg.get("private_login")
    if not isinstance(pin, dict):
        return "block"
    same_path = _same_path(str(pin.get("terminal_path") or ""), str(bound.get("terminal_path") or ""))
    same = _same_pin(pin, bound) and same_path
    if same:
        return "host"
    if same_path:
        return "block"
    if str(pin.get("terminal_path") or ""):
        return "side"
    return "block"


def challenge_decision(cfg: dict[str, Any], bound: dict[str, Any]) -> str | None:
    """The challenge auto stays on its own login. It never sends on the private one."""
    private = cfg.get("private_login")
    pin = cfg.get("challenge_login")
    on_private = _same_pin(private, bound) and _same_path(
        str(private.get("terminal_path") or "") if isinstance(private, dict) else "",
        str(bound.get("terminal_path") or ""),
    )
    if isinstance(pin, dict):
        on_challenge = _same_pin(pin, bound) and _same_path(
            str(pin.get("terminal_path") or ""),
            str(bound.get("terminal_path") or ""),
        )
        if on_challenge:
            return None
        if on_private:
            return "This login is the private book. The challenge auto will not send here."
        return (
            "Challenge auto is pinned to "
            + str(pin.get("login"))
            + ". This window is on "
            + str(bound.get("login") or "no login")
            + ". Nothing sent."
        )
    if on_private:
        return "This login is the private book. The challenge auto will not send here."
    return None


def vps_block(enabled: bool, live: bool) -> str | None:
    """On only when they say this machine stays on. A quiet Sierra file sends nothing."""
    if not enabled or live:
        return None
    return "VPS is on and Sierra is not writing on this machine. Nothing sent."


def sierra_status(symbol: str) -> dict[str, Any]:
    try:
        from zeus3.v19.signals_page import _read_raw

        raw = _read_raw(symbol)
    except Exception as exc:
        return {"symbol": symbol, "live": False, "age_seconds": None, "reason": str(exc)}
    if not isinstance(raw, dict):
        return {"symbol": symbol, "live": False, "age_seconds": None, "reason": "No Sierra file on this machine."}
    try:
        age = float(raw.get("_age"))
    except (TypeError, ValueError):
        age = 999.0
    live = age <= 20
    return {
        "symbol": symbol,
        "live": live,
        "age_seconds": round(age, 1),
        "reason": "Sierra is writing." if live else "Sierra file is old. Leave Sierra open on this machine.",
    }


def challenge_block(host: Any) -> str | None:
    return challenge_decision(load_config(), _bound(host))


def _challenge_risk() -> dict[str, Any]:
    try:
        raw = json.loads((Path.cwd() / "zeus_auto.json").read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    unit = "pct" if str(raw.get("unit")) == "pct" else "usd"
    try:
        risk = float(raw.get("risk") or 0)
    except (TypeError, ValueError):
        risk = 0.0
    try:
        cap = float(raw.get("max_risk") or 0)
    except (TypeError, ValueError):
        cap = 0.0
    return {"armed": bool(raw.get("armed")), "unit": unit, "risk": risk, "max_risk": cap}


def _floor_step(volume: float, step: float) -> float:
    if step <= 0:
        return float(volume)
    count = math.floor((float(volume) + 1e-12) / float(step))
    return round(count * float(step), 8)


def _terminal_main(conn: Any, terminal_path: str, login: int, server: str) -> None:
    """One MetaTrader terminal in this process. The window keeps the other."""
    try:
        from zeus2.execution.mt5_native import MetaTrader5Native
        from zeus2.execution.orders import OrderRecord, OrderType
    except Exception as exc:
        conn.send({"ok": False, "error": str(exc)})
        return
    native = MetaTrader5Native()
    if not native.initialize(path=str(terminal_path)):
        conn.send({"ok": False, "error": "Could not open that MetaTrader."})
        return
    try:
        identity = native.account_identity()
        if int(identity.login) != int(login) or str(identity.server) != str(server):
            conn.send({"ok": False, "error": "That terminal is " + str(identity.login) + ", not " + str(login) + "."})
            return
        conn.send({"ok": True})
        while True:
            request = conn.recv()
            if not isinstance(request, dict) or request.get("op") == "shutdown":
                conn.send({"ok": True, "result": {"closed": True}})
                break
            try:
                conn.send({"ok": True, "result": _terminal_op(native, str(request.get("op") or ""), dict(request.get("payload") or {}), OrderRecord, OrderType)})
            except Exception as exc:
                conn.send({"ok": False, "error": str(exc)})
    except EOFError:
        pass
    finally:
        try:
            native.shutdown()
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


def _terminal_symbol(native: Any, symbol: str) -> str:
    name = str(symbol or "").upper()
    info = native.mt5.symbol_info(name)
    if info is not None:
        if not getattr(info, "visible", True):
            native.mt5.symbol_select(name, True)
        return name
    rows = native.mt5.symbols_get() or ()
    for row in rows:
        broker = str(getattr(row, "name", "") or "")
        if broker.upper().startswith(name):
            native.mt5.symbol_select(broker, True)
            return broker
    raise RuntimeError(name + " is not on this terminal.")


def _terminal_op(native: Any, op: str, payload: dict[str, Any], order_record: Any, order_type: Any) -> dict[str, Any]:
    mt5 = native.mt5
    if op == "account":
        info = mt5.account_info()
        if info is None:
            raise RuntimeError("No account on that terminal.")
        return {
            "login": int(info.login),
            "server": str(info.server),
            "company": str(getattr(info, "company", "") or ""),
            "balance": float(info.balance),
            "equity": float(info.equity),
        }
    symbol = str(payload.get("symbol") or "")
    if op == "quote":
        broker = _terminal_symbol(native, symbol)
        quote = native.quote(broker)
        return {"bid": float(quote.bid), "ask": float(quote.ask), "broker": broker}
    if op == "positions":
        broker = _terminal_symbol(native, symbol)
        found = []
        for row in mt5.positions_get(symbol=broker) or ():
            side = "BUY" if int(getattr(row, "type", 1)) == 0 else "SELL"
            entry = float(getattr(row, "price_open", 0) or 0)
            stop = float(getattr(row, "sl", 0) or 0)
            protected = stop > 0 and entry > 0 and (stop <= entry if side == "SELL" else stop >= entry)
            found.append({
                "ticket": int(row.ticket),
                "side": side,
                "volume": float(row.volume),
                "price_open": entry,
                "stop_loss": stop,
                "profit": float(getattr(row, "profit", 0) or 0),
                "symbol": symbol,
                "protected": protected,
            })
        return {"rows": found}
    if op == "alive":
        found = mt5.orders_get(ticket=int(payload.get("ticket") or 0))
        return {"alive": bool(found)}
    if op == "cancel":
        result = native.cancel_pending(int(payload.get("ticket") or 0))
        return {"ok": bool(result.success), "reason": str(result.comment or "")}
    if op == "protect":
        result = native.modify_position(int(payload.get("ticket") or 0), stop_loss=float(payload.get("stop")), take_profit=None)
        return {"ok": bool(result.success), "reason": str(result.comment or "")}
    if op != "send":
        raise RuntimeError("Unknown terminal request.")
    broker = _terminal_symbol(native, symbol)
    quote = native.quote(broker)
    bid, ask = float(quote.bid), float(quote.ask)
    side = str(payload.get("side") or "")
    kind, planned = order_plan(side, float(payload.get("entry")), float(payload.get("stop")), bid, ask)
    if kind is None or planned is None and kind not in {"MARKET_BUY", "MARKET_SELL"}:
        raise RuntimeError("Price is through the stop. Nothing sent.")
    if kind in {"BUY_STOP", "SELL_STOP"}:
        raise RuntimeError("PRIVATE_WILL_NOT_CHASE")
    info = mt5.symbol_info(broker)
    digits = int(getattr(info, "digits", 2) or 2)
    entry = ask if kind == "MARKET_BUY" else bid if kind == "MARKET_SELL" else round(float(planned), digits)
    stop = round(float(payload.get("stop")), digits)
    target = round(float(payload.get("target")), digits)
    account = mt5.account_info()
    equity = float(getattr(account, "equity", 0) or 0)
    risk_pct = float(payload.get("risk_pct") or 0)
    loss = native.order_calc_loss_per_lot(broker, side, float(entry), float(stop))
    if loss <= 0 or equity <= 0 or risk_pct <= 0:
        raise RuntimeError("Could not size the order on that account.")
    limits = native.volume_limits(broker)
    volume = _floor_step((equity * risk_pct / 100.0) / loss, float(limits.step))
    if volume < float(limits.minimum):
        raise RuntimeError("The risk is below this terminal's minimum lot.")
    if volume > float(limits.maximum):
        volume = float(limits.maximum)
    chosen = {
        "MARKET_BUY": order_type.MARKET_BUY,
        "MARKET_SELL": order_type.MARKET_SELL,
        "BUY_LIMIT": order_type.BUY_LIMIT,
        "SELL_LIMIT": order_type.SELL_LIMIT,
    }.get(kind)
    if chosen is None:
        raise RuntimeError("PRIVATE_WILL_NOT_CHASE")
    order = order_record(
        order_id="private",
        lane_id="PRIVATE",
        provider_id="PRIVATE",
        source_message_id="private",
        symbol=symbol,
        order_type=chosen,
        volume=float(volume),
        entry_price=float(entry),
        stop_loss=float(stop),
        take_profits=(float(target),),
    )
    result = native.send_new_order(order, broker, magic=22004021, comment="ZEUS PRIVATE", take_profit=float(target))
    ticket = int(result.order_id or 0)
    return {
        "submitted": bool(result.success),
        "blockers": [] if result.success else [str(result.comment or "the broker did not accept")],
        "execution": {"broker_result": {"order_id": ticket}},
        "word": "LIMIT" if planned is not None else "MARKET",
    }


_SIDE_LOCK = threading.Lock()
_SIDE: dict[str, Any] = {"proc": None, "conn": None, "key": None}


def _side_close() -> None:
    proc = _SIDE.get("proc")
    conn = _SIDE.get("conn")
    _SIDE["proc"] = None
    _SIDE["conn"] = None
    _SIDE["key"] = None
    if conn is not None:
        try:
            conn.send({"op": "shutdown"})
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass
    if proc is not None:
        proc.join(timeout=2)
        if proc.is_alive():
            proc.terminate()


def _side_rpc(pin: dict[str, Any], op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    import multiprocessing as mp

    key = (str(pin.get("terminal_path") or ""), int(pin.get("login") or 0), str(pin.get("server") or ""))
    if not key[0] or key[1] <= 0 or not key[2]:
        raise RuntimeError("The personal login is not pinned to a terminal.")
    with _SIDE_LOCK:
        proc = _SIDE.get("proc")
