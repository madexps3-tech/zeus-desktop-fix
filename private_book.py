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
        if _SIDE.get("key") != key or proc is None or not proc.is_alive():
            _side_close()
            ctx = mp.get_context("spawn")
            parent, child = ctx.Pipe(duplex=True)
            proc = ctx.Process(
                target=_terminal_main,
                args=(child, key[0], key[1], key[2]),
                name="zeus-private-terminal",
                daemon=True,
            )
            proc.start()
            child.close()
            if not parent.poll(60):
                proc.terminate()
                parent.close()
                raise RuntimeError("The personal terminal did not answer.")
            ready = parent.recv()
            if not ready.get("ok"):
                proc.terminate()
                parent.close()
                raise RuntimeError(str(ready.get("error") or "The personal terminal refused the login."))
            _SIDE["proc"] = proc
            _SIDE["conn"] = parent
            _SIDE["key"] = key
        conn = _SIDE["conn"]
        conn.send({"op": op, "payload": payload or {}})
        if not conn.poll(30):
            _side_close()
            raise RuntimeError("The personal terminal stopped answering.")
        reply = conn.recv()
    if not reply.get("ok"):
        raise RuntimeError(str(reply.get("error") or "The personal terminal refused the order."))
    result = reply.get("result")
    return result if isinstance(result, dict) else {}


class _HostBook:
    def __init__(self, host: Any) -> None:
        self.host = host

    def account(self) -> dict[str, Any]:
        return _bound(self.host)

    def quote(self, symbol: str) -> tuple[float | None, float | None]:
        from zeus3.v19.signals_page import _broker_quote

        return _broker_quote(self.host, symbol)

    def positions(self, symbol: str) -> list[dict[str, Any]]:
        return _book_positions(self.host, symbol)

    def order_open(self, ticket: int) -> bool | None:
        from zeus3.v19.signals_page import _execution_mt5

        mt5 = _execution_mt5(self.host)
        if mt5 is None:
            return None
        try:
            return bool(mt5.orders_get(ticket=int(ticket)))
        except Exception:
            return None

    def cancel(self, ticket: int) -> bool:
        return _cancel_pending(self.host, int(ticket))

    def protect(self, symbol: str, row: dict[str, Any]) -> tuple[bool, str]:
        from zeus3.v19.signals_page import _ticket_by_volume

        result = _ticket_by_volume(self.host, int(row.get("ticket") or 0), "BREAK_EVEN", None, None, None)
        management = result.get("management") if isinstance(result, dict) else {}
        if isinstance(management, dict) and management.get("ok"):
            return True, ""
        why = str(management.get("reason") or "") if isinstance(management, dict) else ""
        return False, why

    def send(self, symbol: str, broker: str, kind: str, planned: float | None, stop: float, target: float, risk: float, signal_entry: float = 0) -> dict[str, Any]:
        from zeus3.contracts.market_data import Timeframe

        return self.host.runtime.execute_owner_order_clean(
            symbol=broker or symbol,
            timeframe=Timeframe.M1,
            order_type=kind,
            requested_entry=planned,
            stop=float(stop),
            targets=(float(target),),
            target_specs=(),
            requested_risk_pct=float(risk),
            horizon_lane="INTRADAY",
            owner_note="ZEUS PRIVATE " + symbol,
            private_account=True,
        )


class _SideBook:
    def __init__(self, pin: dict[str, Any]) -> None:
        self.pin = pin

    def account(self) -> dict[str, Any]:
        live = _side_rpc(self.pin, "account")
        live["terminal_path"] = self.pin.get("terminal_path")
        live["folder"] = self.pin.get("folder")
        return live

    def quote(self, symbol: str) -> tuple[float | None, float | None]:
        live = _side_rpc(self.pin, "quote", {"symbol": symbol})
        return live.get("bid"), live.get("ask")

    def positions(self, symbol: str) -> list[dict[str, Any]]:
        live = _side_rpc(self.pin, "positions", {"symbol": symbol})
        rows = live.get("rows")
        return rows if isinstance(rows, list) else []

    def order_open(self, ticket: int) -> bool | None:
        try:
            live = _side_rpc(self.pin, "alive", {"ticket": int(ticket)})
        except Exception:
            return None
        return bool(live.get("alive"))

    def cancel(self, ticket: int) -> bool:
        live = _side_rpc(self.pin, "cancel", {"ticket": int(ticket)})
        return bool(live.get("ok"))

    def protect(self, symbol: str, row: dict[str, Any]) -> tuple[bool, str]:
        from zeus3.v19.signals_engine import break_even_price

        bid, ask = self.quote(symbol)
        try:
            entry = float(row.get("price_open"))
        except (TypeError, ValueError):
            return False, "No entry on that ticket."
        price, why = break_even_price(symbol, str(row.get("side") or ""), entry, bid, ask, row.get("stop_loss"))
        if price is None:
            return False, why
        live = _side_rpc(self.pin, "protect", {"ticket": int(row.get("ticket") or 0), "stop": float(price)})
        return bool(live.get("ok")), str(live.get("reason") or "")

    def send(self, symbol: str, broker: str, kind: str, planned: float | None, stop: float, target: float, risk: float, signal_entry: float = 0) -> dict[str, Any]:
        return _side_rpc(self.pin, "send", {
            "symbol": symbol,
            "entry": float(signal_entry),
            "stop": float(stop),
            "target": float(target),
            "side": "BUY" if "BUY" in str(kind) else "SELL",
            "risk_pct": float(risk),
        })


def _book(host: Any, cfg: dict[str, Any]) -> tuple[str, Any, dict[str, Any]]:
    bound = _bound(host) if host is not None else _bound(None)
    route = book_route(cfg, bound)
    if route == "side":
        return route, _SideBook(cfg["private_login"]), bound
    if route == "host":
        return route, _HostBook(host), bound
    return route, None, bound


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
    except (TypeError, ValueError):
        return None
    return ticket if ticket > 0 else None


def _cancel_pending(host: Any, ticket: int) -> bool:
    from zeus3.v19.signals_page import _execution_mt5

    mt5 = _execution_mt5(host)
    if mt5 is None:
        return False
    try:
        result = mt5.order_send({"action": int(getattr(mt5, "TRADE_ACTION_REMOVE", 8)), "order": int(ticket)})
    except Exception:
        return False
    code = getattr(result, "retcode", None)
    return code in {10009, 10008}


def _still_valid(rows: list[dict[str, Any]], mark: str, min_stop: float) -> bool:
    for row in rows:
        if row_ok(row, min_stop) and mark_of(row) == mark:
            return True
    return False


def mark_of(row: dict[str, Any]) -> str:
    stop = float(row.get("risk_stop") or row.get("stop") or 0)
    entry = float(row.get("entry") or 0)
    return str(row.get("chart")) + "|" + str(row.get("side")) + "|" + format(entry, ".2f") + "|" + format(stop, ".2f")


def _ensure(host: Any) -> None:
    global _HOST, _THREAD
    _HOST = host
    with _GUARD:
        if _THREAD is not None and _THREAD.is_alive():
            return
        _THREAD = threading.Thread(target=_loop, name="zeus-private", daemon=True)
        _THREAD.start()


def _protect(link: Any, cfg: dict[str, Any], symbol: str, positions: list[dict[str, Any]]) -> None:
    protect_at = float(SPECS[symbol][2])
    bid, ask = link.quote(symbol)
    if bid is None or ask is None:
        return
    for row in positions:
        if row.get("protected"):
            continue
        try:
            entry = float(row.get("price_open"))
        except (TypeError, ValueError):
            continue
        side = str(row.get("side") or "")
        favorable = (float(bid) - entry) if side == "BUY" else (entry - float(ask))
        if favorable + 1e-9 < protect_at:
            continue
        ok, why = link.protect(symbol, row)
        if ok:
            row["protected"] = True
            say(cfg, SPECS[symbol][0] + " stop moved to the entry.")
        else:
            say(cfg, "Could not protect " + SPECS[symbol][0] + ". " + why)


def _sweep(link: Any, cfg: dict[str, Any], symbol: str, rows: list[dict[str, Any]], min_stop: float) -> list[dict[str, Any]]:
    """A resting limit is cancelled once its row is no longer valid."""
    kept = []
    for item in list(_pending(cfg, symbol)):
        try:
            ticket = int(item.get("ticket") or 0)
        except (TypeError, ValueError):
            ticket = 0
        if ticket <= 0:
            continue
        alive = link.order_open(ticket)
        if alive is False:
            continue
        if not _still_valid(rows, str(item.get("mark") or ""), min_stop):
            if link.cancel(ticket):
                say(cfg, SPECS[symbol][0] + " limit cancelled. The row is no longer valid.")
                continue
        kept.append(item)
    cfg.setdefault("pending", {})[symbol] = kept
    return kept


def _one(host: Any, link: Any, cfg: dict[str, Any], symbol: str, risk: float) -> None:
    from zeus3.v19.signals_page import _payload

    label, min_stop, _protect_at = SPECS[symbol]
    positions = link.positions(symbol)
    _protect(link, cfg, symbol, positions)
    if cfg.get("vps"):
        status = sierra_status(symbol)
        blocked = vps_block(True, bool(status.get("live")))
        if blocked:
            say(cfg, label + ". " + blocked)
            return
    positions = link.positions(symbol)
    if not may_add(positions, int(cfg.get("max_open") or 2)):
        if positions and not all(bool(row.get("protected")) for row in positions):
            say(cfg, label + " is not protected. No new lot.")
        else:
            say(cfg, label + " is already at the cap. No new lot.")
        return
    try:
        payload = _payload(symbol, "M1", host, scan=True)
    except Exception as exc:
        say(cfg, label + " could not be read. " + str(exc))
        return
    feed = payload.get("feed") or {}
    if feed.get("market") != "OPEN":
        say(cfg, label + " feed is " + str(feed.get("market") or "not open") + ".")
        return
    rows = list(payload.get("rows") or [])
    if _sweep(link, cfg, symbol, rows, min_stop):
        say(cfg, label + " limit is working. No second order until it fills or the row is cancelled.")
        return
    bid, ask = link.quote(symbol)
    row = None
    sent = cfg.setdefault("sent", {})
    done = sent.get(symbol)
    if isinstance(done, str):
        done = [done]
    elif not isinstance(done, list):
        done = []
    for candidate in rows:
        if not row_ok(candidate, min_stop):
            continue
        if mark_of(candidate) in done:
            continue
        row = candidate
        break
    if row is None:
        say(cfg, "Looking. No new " + label.lower() + " responsive or unfinished row.")
        return
    mark = mark_of(row)
    entry = float(row.get("entry"))
    target = float((row.get("targets") or [row.get("target")])[0])
    bank = bank_price(str(row.get("side")), entry, target)
    if bank is None:
        return
    kind, planned = order_plan(str(row.get("side")), entry, float(row.get("risk_stop") or row.get("stop")), bid, ask)
    if kind is None:
        say(cfg, label + " is already through the stop. Nothing sent.")
        return
    try:
        result = link.send(
            symbol,
            str(payload.get("broker") or symbol),
            kind,
            planned,
            float(row.get("risk_stop") or row.get("stop")),
            bank,
            risk,
            entry,
        )
    except Exception as exc:
        say(cfg, label + " was not sent. " + str(exc))
        return
    blockers = []
    if isinstance(result, dict):
        blockers = [str(item) for item in (result.get("blockers") or []) if item]
    if blockers:
        say(cfg, label + " blocked. " + " · ".join(blockers))
        return
    done.append(mark)
    sent[symbol] = done[-40:]
    ticket = _ticket(result)
    if ticket:
        _pending(cfg, symbol).append({"mark": mark, "ticket": ticket})
    word = "LIMIT" if planned is not None else "MARKET"
    say(cfg, word + " " + label + " " + str(row.get("side")) + " at " + format(entry, ".2f") + " risk " + format(risk, ".2f") + "%")


def _pass(host: Any, cfg: dict[str, Any]) -> None:
    route, link, bound = _book(host, cfg)
    if route == "block" or link is None:
        say(cfg, private_block(cfg, bound))
        return
    try:
        account = link.account()
    except Exception as exc:
        say(cfg, "The personal terminal did not answer. " + str(exc))
        return
    if route == "side":
        if not _same_pin(cfg.get("private_login"), account):
            say(cfg, "The personal terminal login changed. Nothing sent.")
            return
    balance = float(account.get("balance") or 0)
    if balance <= 0:
        say(cfg, "No broker balance yet.")
        return
    risk = float(cfg.get("risk_pct") or 0)
    if risk <= 0:
        say(cfg, "Risk is not set.")
        return
    symbols = [name for name in (cfg.get("symbols") or []) if name in SPECS]
    if not symbols:
        say(cfg, "No symbol is selected.")
        return
    outside = bool(cfg.get("hours")) and not in_hours()
    if outside:
        say(cfg, "Outside 6pm to 3am New Zealand. Gold waits. Bitcoin does not.")
    for symbol in symbols:
        if outside and clock_applies(symbol):
            _protect(link, cfg, symbol, link.positions(symbol))
            continue
        _one(host, link, cfg, symbol, risk)


def _loop() -> None:
    import time

    while True:
        host = _HOST
        cfg = load_config()
        if host is not None and cfg.get("armed"):
            with _GUARD:
                fresh = load_config()
                if fresh.get("armed"):
                    try:
                        _pass(host, fresh)
                    except Exception as exc:
                        say(fresh, "Stopped this pass. " + str(exc))
                    store_config(fresh)
        time.sleep(20)


def view(host: Any) -> dict[str, Any]:
    cfg = load_config()
    route, link, bound = _book(host, cfg)
    account = dict(bound)
    route_error = ""
    if link is not None and route == "side":
        try:
            account = link.account()
        except Exception as exc:
            route_error = str(exc)
            pin = cfg.get("private_login") or {}
            account = {
                "login": pin.get("login"),
                "server": pin.get("server"),
                "balance": None,
                "folder": pin.get("folder"),
                "terminal_path": pin.get("terminal_path"),
            }
    balance = float(account.get("balance") or 0)
    risk = float(cfg.get("risk_pct") or 0)
    positions = []
    if link is not None:
        try:
            for symbol in cfg["symbols"]:
                for row in link.positions(symbol):
                    row["name"] = SPECS[symbol][0]
                    positions.append(row)
        except Exception as exc:
            route_error = route_error or str(exc)
    challenge = challenge_decision(cfg, bound)
    return {
        "ok": True,
        "armed": cfg["armed"],
        "risk_pct": risk,
        "max_open": cfg["max_open"],
        "symbols": cfg["symbols"],
        "choices": [{"symbol": key, "label": spec[0]} for key, spec in SPECS.items()],
        "hours": cfg["hours"],
        "vps": cfg["vps"],
        "sierra": [sierra_status(symbol) for symbol in cfg["symbols"]],
        "session_open": in_hours(),
        "account": account,
        "attached": bound,
        "route": route,
        "route_error": route_error,
        "challenge_risk": _challenge_risk(),
        "challenge_clear": challenge is None and bool(cfg.get("challenge_login")),
        "private_login": cfg.get("private_login"),
        "challenge_login": cfg.get("challenge_login"),
        "one_loss": balance * risk / 100.0 if balance and risk else 0,
        "positions": positions,
        "can_add": may_add(positions, int(cfg["max_open"]) * max(1, len(cfg["symbols"]))),
        "log": list(cfg.get("log") or [])[-12:],
    }


def render_page() -> str:
    return r"""<!doctype html><html><head><meta charset="utf-8"><title>ZEUS Private</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header,h1{font-size:16px;margin:0;letter-spacing:.08em}
.appbar{display:flex;gap:8px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--line);background:#071019;position:sticky;top:0}
.brand{font-weight:900;letter-spacing:.16em;margin-right:10px}
.tab{background:#10202e;color:#c5d4e2;border:1px solid #34506a;border-radius:6px;padding:8px 16px;font-weight:800}
.tab.on{color:#fff;border-color:var(--good)}
#frame{display:none;border:0;background:#071019;width:100%;height:calc(100vh - 49px)}
body.framed main{display:none}
body.framed #frame{display:block}
main{display:grid;grid-template-columns:380px 1fr;gap:12px;padding:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;margin-bottom:12px}
label{display:block;color:var(--muted);font-size:12px;margin:10px 0 4px}
input,button{background:#10202e;color:var(--text);border:1px solid #34506a;border-radius:6px;padding:8px 10px;font-weight:700}
button.on{border-color:var(--good);color:var(--good)}
.pair{display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-top:1px solid #1a2c3c}
.risks{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.risks button{font-size:12px}
.muted{color:var(--muted)} .good{color:var(--good)}
#log{font:12px Consolas,monospace;white-space:pre-wrap}
table{width:100%;border-collapse:collapse;font:12px Consolas,monospace}
td{padding:6px;border-top:1px solid #1a2c3c}
</style></head><body>
<header class="appbar">
  <span class="brand">ZEUS</span>
  <button type="button" class="tab on" id="tab-private" onclick="showTab('private')">Private</button>
  <button type="button" class="tab" id="tab-desk" onclick="showTab('desk')">Desk</button>
  <button type="button" class="tab" id="tab-ftmo" onclick="showTab('ftmo')">FTMO</button>
  <span class="muted" id="arm">OFF</span>
</header>
<iframe id="frame" title="ZEUS"></iframe>
<main>
  <section>
    <div class="card">
      <button id="armbtn" onclick="arm()">PRIVATE OFF</button>
      <button id="vpsbtn" onclick="toggleVps()">VPS OFF</button>
      <p class="muted" id="sierra">VPS is off. Turn it on only on the computer that stays on with Sierra.</p>
      <details>
        <summary>How this book trades</summary>
        <p class="muted">Both can run. Leave this window on the challenge login. The private book connects to the personal terminal itself and uses the percent below. The challenge auto uses the risk on the AUTO page. Those two risks are not shared. Private does not use the FTMO daily limit, the 10% floor, or the four-day rule. Off sends nothing.</p>
        <p class="muted">A responsive row, or an unfinished revisit. A limit is used while the signal price is still there. If price is already better, it is a market order sized from that price, so the percent risk does not grow. A stop order is refused. If that row is no longer valid, a resting limit is cancelled. The target is 90% of the first target. Another lot is allowed only after the open one is protected. Gold protects at $2 and will not take a stop under $2. Bitcoin protects at $20 and will not take a stop under $20.</p>
      </details>
      <label>TERMINALS</label>
      <div id="terms" class="muted">Looking for MetaTrader.</div>
      <label>SYMBOLS</label>
      <div id="pairs"></div>
      <label><input id="hours" type="checkbox" checked> 6pm to 3am New Zealand. Gold and the other symbols wait. Bitcoin does not.</label>
      <input id="vps" type="checkbox" hidden>
      <label>RISK, PERCENT OF THE PERSONAL ACCOUNT</label>
      <input id="risk" value="1">
      <div class="risks">
        <button type="button" onclick="setRisk(0.5)">0.5%</button>
        <button type="button" onclick="setRisk(1)">1%</button>
        <button type="button" onclick="setRisk(2)">2%</button>
        <button type="button" onclick="setRisk(3)">3%</button>
        <button type="button" onclick="setRisk(5)">5%</button>
        <button type="button" onclick="setRisk(7)">7%</button>
      </div>
      <label>MAX OPEN LOTS, PER SYMBOL</label>
      <input id="max" value="7">
      <button onclick="save()">SAVE</button>
      <div class="muted" id="money"></div>
    </div>
  </section>
  <section>
    <div class="card">
      <div class="muted">OPEN</div>
      <table id="open"></table>
    </div>
    <div class="card">
      <div class="muted">WHAT PRIVATE DID</div>
      <div id="log">Quiet.</div>
    </div>
  </section>
</main>
<script>
let state=null;
function showTab(name){
  document.querySelectorAll(".tab").forEach(btn=>btn.classList.toggle("on", btn.id==="tab-"+name));
  const frame=document.getElementById("frame");
  if(name==="private"){
    document.body.classList.remove("framed");
    return;
  }
  document.body.classList.add("framed");
  const src=name==="desk"?"/v19/signals":"/v19/ftmo";
  if(frame.getAttribute("src")!==src) frame.src=src;
  frame.onload=function(){
    try{
      const doc=frame.contentDocument;
      if(!doc) return;
      doc.querySelectorAll("header").forEach(el=>{el.style.display="none"});
    }catch(e){}
  };
}
function money(n){return n==null?"—":Number(n).toLocaleString(undefined,{maximumFractionDigits:0})}
function setRisk(n){document.getElementById("risk").value=n}
function folderOf(path){const bits=String(path||"").replaceAll("\\","/").split("/").filter(Boolean);return bits.length>1?bits[bits.length-2]:(bits[0]||"")}
function sameLogin(a,b){return !!(a&&b&&String(a.login)===String(b.login)&&String(a.server||"")===String(b.server||""))}
function formBody(armed){
  return {
    armed: armed==null?!!(state&&state.armed):armed,
    symbols:[...document.querySelectorAll("[data-symbol]:checked")].map(x=>x.dataset.symbol),
    hours: document.getElementById("hours").checked,
    vps: document.getElementById("vps").checked,
    risk_pct: Number(document.getElementById("risk").value),
    max_open: Number(document.getElementById("max").value)
  };
}
function job(row){
  const pin=state&&state.private_login, chal=state&&state.challenge_login, who={login:row.login,server:row.server};
  if(row.current_runtime&&sameLogin(who,chal)) return "IN USE · CHALLENGE AUTO";
  if(row.current_runtime&&sameLogin(who,pin)) return "IN USE · PRIVATE BOOK";
  if(!row.current_runtime&&sameLogin(who,pin)) return "PRIVATE BOOK · own connection";
  if(!row.current_runtime&&sameLogin(who,chal)) return "CHALLENGE PIN · use this login for the challenge auto";
  if(row.current_runtime) return "IN USE · not assigned";
  return "OPEN · not trading";
}
async function terminals(){
  const box=document.getElementById("terms");
  let rows=[];
  try{
    const r=await fetch("/api/v19/system/terminal-identities");
    const j=await r.json();
    rows=(j.terminal_identities||[]).filter(row=>row.probe_ok||row.current_runtime);
  }catch(e){ rows=[]; }
  const extra=rows.length>3?" More than three are open. Three are shown.":"";
  rows=rows.slice(0,3);
  if(!rows.length){box.textContent="No MetaTrader answered. Open one and log in."+extra;return}
  box.innerHTML=rows.map(row=>{
    const folder=folderOf(row.terminal_path);
    const who=(row.login||"—")+" @ "+(row.server||"—");
    const use=row.current_runtime?"":`<button type="button" data-use="${row.terminal_path||""}">USE THIS LOGIN</button>`;
    return `<div class="pair"><div><b>${who}</b><div class="muted">${folder} · ${job(row)} · ${money(row.balance)}</div></div><div>${use}<button type="button" data-role="private" data-login="${row.login||""}" data-server="${row.server||""}" data-path="${row.terminal_path||""}">PRIVATE</button> <button type="button" data-role="challenge" data-login="${row.login||""}" data-server="${row.server||""}" data-path="${row.terminal_path||""}">CHALLENGE</button></div></div>`;
  }).join("")+`<div class="muted">${extra}</div>`;
  box.querySelectorAll("[data-role]").forEach(btn=>btn.onclick=()=>assign(btn.dataset.role,btn));
  box.querySelectorAll("[data-use]").forEach(btn=>btn.onclick=()=>useLogin(btn.dataset.use));
}
async function assign(role, btn){
  const body=formBody(null);
  body.assign={role, login:Number(btn.dataset.login), server:btn.dataset.server, terminal_path:btn.dataset.path, folder:folderOf(btn.dataset.path)};
  const r=await fetch("/api/v19/private",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  state=await r.json();
  await refresh();
}
async function useLogin(path){
  if(!path) return;
  if(!confirm("Zeus will use this login and leave the other one until you switch back. Stops already at the broker stay there. Private still sends only on the personal login.")) return;
  const r=await fetch("/api/v19/system/switch-account",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({owner_approved:true,terminal_path:path})});
  const j=await r.json();
  if(j.ok===false){document.getElementById("terms").textContent=j.message||"The switch was refused.";return}
  await refresh();
}
async function refresh(){
  const r=await fetch("/api/v19/private");
  state=await r.json();
  document.getElementById("arm").textContent=state.armed?"ON":"OFF";
  document.getElementById("arm").className=state.armed?"good":"muted";
  const btn=document.getElementById("armbtn");
  btn.textContent=state.armed?"PRIVATE ON":"PRIVATE OFF";
  btn.className=state.armed?"on":"";
  const vps=document.getElementById("vpsbtn");
  vps.textContent=state.vps?"VPS ON":"VPS OFF";
  vps.className=state.vps?"on":"";
  const feed=(state.sierra||[]).map(row=>row.symbol+" "+(row.live?"live":"not writing")).join(" · ");
  document.getElementById("sierra").textContent=state.vps
    ?(feed?("This machine stays on. "+feed+". Private sends only while that file is live."):"This machine stays on. No Sierra file yet.")
    :"VPS is off. Turn it on only on the computer that stays on with Sierra. It does not rent a computer.";
  if(!document.getElementById("pairs").childElementCount){
    document.getElementById("pairs").innerHTML=(state.choices||[]).map(p=>`<div class="pair"><b>${p.label}</b><input type="checkbox" data-symbol="${p.symbol}" ${state.symbols.includes(p.symbol)?"checked":""}></div>`).join("");
  }
  if(document.activeElement!==document.getElementById("risk") && document.activeElement!==document.getElementById("max")){
    document.getElementById("risk").value=state.risk_pct;
    document.getElementById("max").value=state.max_open;
    document.getElementById("hours").checked=!!state.hours;
    document.getElementById("vps").checked=!!state.vps;
  }
  const acct=state.account||{};
  const clock=state.hours?(state.session_open?"Gold is inside 6pm to 3am. Bitcoin is not on this clock.":"Gold is waiting until 6pm. Bitcoin is not on this clock."):"Clock off. Every ticked symbol trades when its market is open.";
  const who=acct.login?acct.login+" @ "+(acct.server||""):"no personal login";
  const chal=state.challenge_risk||{};
  const chalText=chal.unit==="pct"?chal.risk+"% of the challenge account":"$"+money(chal.risk)+" on the challenge account, max $"+money(chal.max_risk);
  const both=!state.challenge_login?"Mark the FTMO login as Challenge if it should run beside this book.":(state.challenge_clear?"Challenge auto can run in this window. Private uses the other terminal.":"Use the challenge login in this window if you want both. Private will not send on it.");
  const err=state.route_error?(" "+state.route_error):"";
  document.getElementById("money").textContent=who+" · personal balance "+money(acct.balance)+" · one loss "+money(state.one_loss)+" · private risk "+state.risk_pct+"% · challenge risk "+chalText+" · "+both+err+" · "+clock;
  const rows=state.positions||[];
  document.getElementById("open").innerHTML=rows.length?rows.map(p=>`<tr><td>${p.name||p.symbol}</td><td>${p.side}</td><td>${p.volume}</td><td>${p.protected?"AT ENTRY":"OPEN RISK"}</td><td>${money(p.profit)}</td></tr>`).join(""):"<tr><td class='muted'>Nothing open on the selected symbols.</td></tr>";
  document.getElementById("log").textContent=(state.log||[]).join("\n")||"Quiet.";
  await terminals();
}
async function save(armed){
  const body=formBody(armed);
  const r=await fetch("/api/v19/private",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  state=await r.json();
  await refresh();
}
function arm(){save(!(state&&state.armed))}
function toggleVps(){
  document.getElementById("vps").checked=!(state&&state.vps);
  save(state&&state.armed);
}
refresh();
setInterval(refresh, 3000);
</script></body></html>"""


async def private_state(host: Any, request: Any) -> Any:
    from aiohttp import web

    _ensure(host)
    return web.json_response(view(host))


async def private_save(host: Any, request: Any) -> Any:
    from aiohttp import web

    _ensure(host)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "message": "bad json"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "message": "bad json"}, status=400)
    with _GUARD:
        cfg = load_config()
        assign = body.get("assign")
        if isinstance(assign, dict):
            role = str(assign.get("role") or "")
            chosen = _pin(assign)
            if chosen is None or role not in {"private", "challenge", "off"}:
                return web.json_response({"ok": False, "message": "pick a logged-in terminal"}, status=400)
            if role == "private":
                cfg["private_login"] = chosen
                if _same_pin(cfg.get("challenge_login"), chosen):
                    cfg["challenge_login"] = None
                say(cfg, "Personal login is " + str(chosen["login"]) + ".")
            elif role == "challenge":
                cfg["challenge_login"] = chosen
                if _same_pin(cfg.get("private_login"), chosen):
                    cfg["private_login"] = None
                say(cfg, "Challenge login is " + str(chosen["login"]) + ". Private will not send there.")
            else:
                if _same_pin(cfg.get("private_login"), chosen):
                    cfg["private_login"] = None
                if _same_pin(cfg.get("challenge_login"), chosen):
                    cfg["challenge_login"] = None
                say(cfg, "Cleared " + str(chosen["login"]) + ".")
        cfg["armed"] = bool(body.get("armed"))
        if cfg["armed"] and not cfg.get("private_login"):
            cfg["armed"] = False
            say(cfg, "Pick the personal login before Private can turn on.")
        cfg["symbols"] = [str(name).upper() for name in (body.get("symbols") or []) if str(name).upper() in SPECS]
        cfg["hours"] = bool(body.get("hours"))
        was_vps = bool(cfg.get("vps"))
        cfg["vps"] = bool(body.get("vps"))
        if cfg["vps"] != was_vps:
            say(cfg, "VPS is " + ("on. Sierra must stay open on this machine." if cfg["vps"] else "off."))
        if not cfg["symbols"]:
            return web.json_response({"ok": False, "message": "pick a symbol"}, status=400)
        try:
            cfg["risk_pct"] = float(body.get("risk_pct") or 0)
            cfg["max_open"] = max(1, int(body.get("max_open") or 2))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "message": "risk must be a number"}, status=400)
        if cfg["risk_pct"] < 0:
            return web.json_response({"ok": False, "message": "risk must be a number"}, status=400)
        say(cfg, "Saved. Private is " + ("on." if cfg["armed"] else "off."))
        store_config(cfg)
    return web.json_response(view(host))
