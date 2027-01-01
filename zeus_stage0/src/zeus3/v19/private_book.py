"""Private account. Not an FTMO book. Gold is the measured book. Bitcoin is the weekend test."""

from __future__ import annotations

import json
import math
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROWS = {
    ("RESPONSIVE", "RESPONSIVE"),
    ("PUSH", "PUSH"),
    ("LEAVE", "LEAVE"),
    ("EXTREME", "EXTREME"),
}
PICK_ROWS = ("RESPONSIVE", "PUSH", "LEAVE", "EXTREME")
# Unfinished, interday and responsive are the gold book. Intraday is not.
GOLD_ROWS = ("UNFINISHED", "INTERDAY", "RESPONSIVE")
# Bitcoin keeps the four desk rows and adds Interday and Unfinished. Unfinished is sent only when that box is ticked.
BTC_ROWS = ("RESPONSIVE", "INTERDAY", "UNFINISHED", "PUSH", "LEAVE", "EXTREME")
GOLD_BOT = ("UNFINISHED", "INTERDAY")
GOLD_CHASE = GOLD_ROWS
CHASE = 0.50
CHASE_CAP = 1.00


AUTO_ROWS = ("UNFINISHED", "SWEEP", "PULLBACK", "EXTREME", "ICEBERG", "SCALP", "RESPONSIVE", "SWING")
LIMIT_ROWS = {"UNFINISHED", "SWEEP", "PULLBACK", "SCALP", "ICEBERG", "RESPONSIVE"}


def rows_for(symbol: str) -> tuple[str, ...]:
    if symbol == "XAUUSD":
        base = GOLD_ROWS + ("EXTREME",)
    elif symbol == "BTCUSD":
        base = BTC_ROWS
    else:
        base = PICK_ROWS
    found: list[str] = []
    for name in tuple(base) + AUTO_ROWS:
        if name not in found:
            found.append(name)
    return tuple(found)


def set_symbol_row(symbol: str, row: str, on: bool) -> dict[str, list[str]]:
    """One auto for one symbol. Gold on does not turn Bitcoin on."""
    symbol = str(symbol or "").upper()
    row = str(row or "").upper()
    if symbol not in SPECS or row not in rows_for(symbol):
        raise ValueError("unknown symbol or row")
    with _GUARD:
        cfg = load_config()
        current = [name for name in ((cfg.get("symbol_rows") or {}).get(symbol) or []) if name in rows_for(symbol)]
        if on and row not in current:
            current.append(row)
        if not on:
            current = [name for name in current if name != row]
        cfg.setdefault("symbol_rows", {})[symbol] = current
        cfg["symbols"] = [name for name, rows in cfg["symbol_rows"].items() if rows]
        store_config(cfg)
        return cfg["symbol_rows"]
BANK = 0.90
MIN_R = 1.5
MAIN_MAGIC = 22004021
# The 50% button already on the desk. One half banks. The other half is the remainder.
HALF = 50.0
NZ = ZoneInfo("Pacific/Auckland")
# min stop, then the distance that protects the open lot. Gold's $2. Bitcoin's $50.
SPECS = {
    "XAUUSD": ("GOLD", 2.0, 2.0),
    "BTCUSD": ("BITCOIN", 50.0, 50.0),
    "XAGUSD": ("SILVER", 0.20, 0.20),
    "NAS100": ("NASDAQ", 20.0, 20.0),
    "EURUSD": ("EURO", 0.0020, 0.0020),
    "USDJPY": ("USDJPY", 0.20, 0.20),
    "WTI": ("OIL", 0.20, 0.20),
    "NG-C": ("GAS", 0.05, 0.05),
    "GER40": ("DAX", 20.0, 20.0),
    "US30": ("US30", 20.0, 20.0),
}

_GUARD = threading.Lock()
_HOST: Any = None
_THREAD: threading.Thread | None = None
_NEWS: Any = None


def _file() -> Path:
    return Path.cwd() / "private_book.json"


def default_config() -> dict[str, Any]:
    return {
        "armed": False,
        "risk_pct": 1.0,
        "risk_unit": "pct",
        "risk_usd": 100.0,
        "compound": False,
        "base_balance": 0.0,
        "news": False,
        "responsive": False,
        "max_open": 7,
        "daily_loss_pct": 3.0,
        "max_loss_usd": 0.0,
        "symbols": ["XAUUSD"],
        "symbol_rows": {"XAUUSD": ["RESPONSIVE"]},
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
    try:
        cfg["daily_loss_pct"] = float(cfg.get("daily_loss_pct") if cfg.get("daily_loss_pct") is not None else 3)
    except (TypeError, ValueError):
        cfg["daily_loss_pct"] = 3.0
    if cfg["daily_loss_pct"] < 0:
        cfg["daily_loss_pct"] = 0.0
    if cfg["daily_loss_pct"] > 100:
        cfg["daily_loss_pct"] = 100.0
    try:
        cfg["max_loss_usd"] = float(cfg.get("max_loss_usd") or 0)
    except (TypeError, ValueError):
        cfg["max_loss_usd"] = 0.0
    if cfg["max_loss_usd"] < 0:
        cfg["max_loss_usd"] = 0.0
    saved_rows = found.get("symbol_rows") if isinstance(found, dict) else None
    if not isinstance(saved_rows, dict):
        saved_rows = {"XAUUSD": ["RESPONSIVE"]} if cfg.get("responsive") else {}
    clean_rows = {}
    for symbol in SPECS:
        picked = saved_rows.get(symbol) or []
        if isinstance(picked, str):
            picked = [picked]
        clean_rows[symbol] = [name for name in picked if name in rows_for(symbol)]
    cfg["symbol_rows"] = clean_rows
    cfg["symbols"] = [symbol for symbol, rows in clean_rows.items() if rows]
    cfg["hours"] = bool(cfg.get("hours", True))
    cfg["vps"] = bool(cfg.get("vps"))
    cfg["responsive"] = bool(cfg.get("responsive"))
    cfg["compound"] = bool(cfg.get("compound"))
    unit = str(cfg.get("risk_unit") or "pct")
    cfg["risk_unit"] = unit if unit in {"pct", "usd"} else "pct"
    try:
        cfg["risk_usd"] = float(cfg.get("risk_usd") or 0)
    except (TypeError, ValueError):
        cfg["risk_usd"] = 0.0
    try:
        cfg["base_balance"] = float(cfg.get("base_balance") or 0)
    except (TypeError, ValueError):
        cfg["base_balance"] = 0.0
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
    """Send on the terminal that is connected. The login marked Challenge is refused."""
    if not bound.get("login"):
        return "No login on the attached terminal. Nothing sent."
    if _same_pin(cfg.get("challenge_login"), bound):
        return "This login is the challenge account. Private will not send."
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
    """The connected terminal. A login marked Challenge is not used."""
    if not bound.get("login"):
        return "block"
    if _same_pin(cfg.get("challenge_login"), bound):
        return "block"
    return "host"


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


def _pipe_dead(text: str) -> bool:
    raw = str(text or "")
    return "IPC" in raw or "-10004" in raw or "No IPC" in raw or "not connected" in raw.lower()


def _terminal_is_running(terminal_path: str) -> bool:
    exe = str(terminal_path or "").strip()
    if not exe or os.name != "nt":
        return False
    import subprocess

    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        (
            "$rows=Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\" "
            "| Select-Object -ExpandProperty ExecutablePath"
        ),
    ]
    try:
        proc = subprocess.run(command, capture_output=True, text=True, timeout=8, check=False)
    except Exception:
        return False
    wanted = os.path.normcase(exe)
    for line in (proc.stdout or "").splitlines():
        if os.path.normcase(line.strip()) == wanted:
            return True
    return False


def _close_terminal(terminal_path: str) -> None:
    """Stop one MetaTrader process. Any other terminal64.exe is left running."""
    exe = str(terminal_path or "").strip()
    if not exe or os.name != "nt":
        return
    import subprocess

    safe = exe.replace("'", "''")
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-Command",
        (
            f"$target='{safe}'; "
            "Get-CimInstance Win32_Process -Filter \"Name='terminal64.exe'\" | "
            "Where-Object { $_.ExecutablePath -and ($_.ExecutablePath -ieq $target) } | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
        ),
    ]
    try:
        subprocess.run(command, capture_output=True, text=True, timeout=8, check=False)
    except Exception:
        return


def _start_terminal(terminal_path: str) -> None:
    exe = str(terminal_path or "").strip()
    if not exe or not os.path.isfile(exe):
        return
    if _terminal_is_running(exe):
        return
    import subprocess

    subprocess.Popen([exe], close_fds=True)


_CLOSED_AT: dict[str, float] = {}


def _attach(native: Any, terminal_path: str, login: int, server: str) -> bool:
    """Connect to this folder only, and only if that account is the one that was pinned."""
    try:
        native.shutdown()
    except Exception:
        pass
    opened = False
    try:
        opened = bool(native.initialize(path=str(terminal_path), timeout=15000))
    except TypeError:
        try:
            opened = bool(native.initialize(path=str(terminal_path)))
        except Exception:
            opened = False
    except Exception:
        opened = False
    if not opened:
        return False
    try:
        info = native.mt5.account_info()
    except Exception:
        info = None
    if info is None:
        try:
            native.shutdown()
        except Exception:
            pass
        return False
    got_login = int(getattr(info, "login", 0) or 0)
    got_server = str(getattr(info, "server", "") or "")
    if int(login or 0) > 0 and (got_login != int(login) or (server and got_server != str(server))):
        try:
            native.shutdown()
        except Exception:
            pass
        return False
    return True


def _revive(native: Any, terminal_path: str, login: int = 0, server: str = "") -> bool:
    """Reattach to the pinned terminal. Close and reopen that one only if the pipe is still dead."""
    import time

    path = str(terminal_path or "").strip()
    if not path:
        return False
    if _attach(native, path, login, server):
        return True
    key = os.path.normcase(os.path.normpath(path))
    now = time.time()
    if now - _CLOSED_AT.get(key, 0) > 120:
        _CLOSED_AT[key] = now
        _close_terminal(path)
        time.sleep(1)
        _start_terminal(path)
    for _ in range(4):
        if _attach(native, path, login, server):
            return True
        time.sleep(3)
    return False


def _terminal_main(conn: Any, terminal_path: str, login: int, server: str) -> None:
    """One MetaTrader terminal in this process. The window keeps the other."""
    try:
        from zeus2.execution.mt5_native import MetaTrader5Native
        from zeus2.execution.orders import OrderRecord, OrderType
    except Exception as exc:
        conn.send({"ok": False, "error": str(exc)})
        return
    native = MetaTrader5Native()
    if not native.initialize(path=str(terminal_path)) and not _revive(native, terminal_path, login, server):
        conn.send({"ok": False, "error": "Could not open that MetaTrader."})
        return
    try:
        identity = native.account_identity()
    except Exception as exc:
        if not _pipe_dead(str(exc)) or not _revive(native, terminal_path, login, server):
            conn.send({"ok": False, "error": str(exc)})
            return
        try:
            identity = native.account_identity()
        except Exception as exc:
            conn.send({"ok": False, "error": str(exc)})
            return
    try:
        if int(identity.login) != int(login) or str(identity.server) != str(server):
            conn.send({"ok": False, "error": "That terminal is " + str(identity.login) + ", not " + str(login) + "."})
            return
        conn.send({"ok": True})
        while True:
            request = conn.recv()
            if not isinstance(request, dict) or request.get("op") == "shutdown":
                conn.send({"ok": True, "result": {"closed": True}})
                break
            op = str(request.get("op") or "")
            payload = dict(request.get("payload") or {})
            try:
                result = _terminal_op(native, op, payload, OrderRecord, OrderType)
                reason = str(result.get("reason") or "") if isinstance(result, dict) else ""
                if _pipe_dead(reason):
                    if _revive(native, terminal_path, login, server):
                        result = _terminal_op(native, op, payload, OrderRecord, OrderType)
                    else:
                        conn.send({"ok": False, "error": "That terminal did not come back on login " + str(login) + ". The order was not changed."})
                        continue
                conn.send({"ok": True, "result": result})
            except Exception as exc:
                if _pipe_dead(str(exc)) and _revive(native, terminal_path, login, server):
                    try:
                        conn.send({"ok": True, "result": _terminal_op(native, op, payload, OrderRecord, OrderType)})
                        continue
                    except Exception as again:
                        exc = again
                elif _pipe_dead(str(exc)):
                    exc = RuntimeError("That terminal did not come back on login " + str(login) + ". The order was not changed.")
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


def _refuse_open_stop(mt5: Any, ticket: int, proposed: Any) -> str:
    """A wider stop is not sent. Empty means this stop may go."""
    from zeus3.v19.desk_rules import refuse_wider

    rows = None
    try:
        if callable(getattr(mt5, "positions_get", None)):
            rows = mt5.positions_get(ticket=int(ticket))
    except Exception:
        rows = None
    if not rows:
        try:
            if callable(getattr(mt5, "orders_get", None)):
                rows = mt5.orders_get(ticket=int(ticket))
        except Exception:
            rows = None
    if not rows:
        return ""
    row = rows[0]
    try:
        current = float(getattr(row, "sl", 0) or 0)
        entry = float(getattr(row, "price_open", 0) or 0)
        kind = int(getattr(row, "type", 0) or 0)
        proposed_n = float(proposed)
    except (TypeError, ValueError):
        return ""
    side = "BUY" if kind % 2 == 0 else "SELL"
    if refuse_wider(int(ticket), side, entry, current, proposed_n):
        return "Refused. The stop would be wider. Nothing was sent."
    return ""


def _trade_full(native: Any, info: Any) -> bool:
    try:
        mode = int(getattr(info, "trade_mode", -1))
    except (TypeError, ValueError):
        return False
    full = int(getattr(native.mt5, "SYMBOL_TRADE_MODE_FULL", 4))
    return mode == full


def _terminal_symbol(native: Any, symbol: str) -> str:
    """The exact name only when that name can open a trade. Otherwise the full one, such as USDJPY+."""
    name = str(symbol or "").upper()
    exact = native.mt5.symbol_info(name)
    if exact is not None and _trade_full(native, exact):
        if not getattr(exact, "visible", True):
            native.mt5.symbol_select(name, True)
        return name
    found: list[str] = []
    for row in native.mt5.symbols_get() or ():
        broker = str(getattr(row, "name", "") or "")
        upper = broker.upper()
        if not upper.startswith(name) or upper == name:
            continue
        if _trade_full(native, row):
            found.append(broker)
    if found:
        plus = name + "+"
        chosen = next((item for item in found if item.upper() == plus), None)
        if chosen is None:
            chosen = sorted(found, key=lambda item: (len(item), item.upper()))[0]
        native.mt5.symbol_select(chosen, True)
        return chosen
    if exact is not None:
        raise RuntimeError(name + " is on this terminal but trading is not full.")
    raise RuntimeError(name + " is not on this terminal.")


def _terminal_op(native: Any, op: str, payload: dict[str, Any], order_record: Any, order_type: Any) -> dict[str, Any]:
    mt5 = native.mt5
    if op == "account":
        info = mt5.account_info()
        if info is None:
            raise RuntimeError("No account on that terminal. " + str(mt5.last_error()))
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
                "take_profit": float(getattr(row, "tp", 0) or 0),
                "profit": float(getattr(row, "profit", 0) or 0),
                "symbol": symbol,
                "magic": int(getattr(row, "magic", 0) or 0),
                "protected": protected,
            })
        return {"rows": found}
    if op == "alive":
        found = mt5.orders_get(ticket=int(payload.get("ticket") or 0))
        if found is None and _pipe_dead(str(mt5.last_error())):
            raise RuntimeError(str(mt5.last_error()))
        return {"alive": bool(found)}
    if op == "cancel":
        result = native.cancel_pending(int(payload.get("ticket") or 0))
        return {"ok": bool(result.success), "reason": str(result.comment or "")}
    if op == "close":
        result = native.close_position(
            int(payload.get("ticket") or 0),
            symbol=_terminal_symbol(native, str(payload.get("symbol") or "")),
            side=str(payload.get("side") or ""),
            volume=float(payload.get("volume") or 0),
            magic=int(payload.get("magic") or MAIN_MAGIC),
            comment="ZEUS BANK",
        )
        return {"ok": bool(result.success), "reason": str(result.comment or "")}
    if op == "partial":
        result = native.close_position(
            int(payload.get("ticket") or 0),
            symbol=_terminal_symbol(native, str(payload.get("symbol") or "")),
            side=str(payload.get("side") or ""),
            volume=float(payload.get("volume") or 0),
            magic=int(payload.get("magic") or MAIN_MAGIC),
            comment="ZEUS REST",
        )
        return {"ok": bool(result.success), "reason": str(result.comment or "")}
    if op == "aim":
        stop = payload.get("stop")
        refused = _refuse_open_stop(mt5, int(payload.get("ticket") or 0), stop)
        if refused:
            return {"ok": False, "reason": refused}
        result = native.modify_position(
            int(payload.get("ticket") or 0),
            stop_loss=float(stop) if isinstance(stop, (int, float)) and not isinstance(stop, bool) and float(stop) > 0 else None,
            take_profit=float(payload.get("target")),
        )
        return {"ok": bool(result.success), "reason": str(result.comment or "")}
    if op == "protect":
        refused = _refuse_open_stop(mt5, int(payload.get("ticket") or 0), payload.get("stop"))
        if refused:
            return {"ok": False, "reason": refused}
        result = native.modify_position(int(payload.get("ticket") or 0), stop_loss=float(payload.get("stop")), take_profit=None)
        return {"ok": bool(result.success), "reason": str(result.comment or "")}
    if op == "modify":
        refused = _refuse_open_stop(mt5, int(payload.get("ticket") or 0), payload.get("stop"))
        if refused:
            return {"ok": False, "reason": refused}
        result = native.modify_pending(
            int(payload.get("ticket") or 0),
            price=float(payload.get("price")),
            stop_loss=float(payload.get("stop")),
            take_profit=float(payload.get("target")),
        )
        return {"ok": bool(result.success), "reason": str(result.comment or "")}
    if op != "send":
        raise RuntimeError("Unknown terminal request.")
    broker = _terminal_symbol(native, symbol)
    quote = native.quote(broker)
    bid, ask = float(quote.bid), float(quote.ask)
    side = str(payload.get("side") or "")
    if side == "BUY" and float(ask) <= float(payload.get("stop")):
        raise RuntimeError("Price is through the stop. Nothing sent.")
    if side == "SELL" and float(bid) >= float(payload.get("stop")):
        raise RuntimeError("Price is through the stop. Nothing sent.")
    magic = int(payload.get("magic") or MAIN_MAGIC)
    if payload.get("gold_chase"):
        raw_targets = payload.get("targets") if isinstance(payload.get("targets"), list) else []
        if payload.get("target") is not None:
            raw_targets = list(raw_targets) + [payload.get("target")]
        kind, planned, why = gold_chase_plan(
            side,
            float(payload.get("entry") or 0),
            float(payload.get("stop")),
            bid,
            ask,
            raw_targets,
        )
        if kind is None:
            raise RuntimeError(why or "Nothing sent.")
    elif magic in {22004023, 22004024}:
        kind, planned, why = gold_order_kind(
            side,
            float(payload.get("entry") or 0),
            float(payload.get("stop")),
            bid,
            ask,
            bool(payload.get("force_market")),
        )
        if kind is None:
            raise RuntimeError(why or "Nothing sent.")
    elif payload.get("force_market") and side in {"BUY", "SELL"}:
        kind = "MARKET_SELL" if side == "SELL" else "MARKET_BUY"
        planned = None
    else:
        kind, planned = order_plan(side, float(payload.get("entry")), float(payload.get("stop")), bid, ask)
    if kind is None or planned is None and kind not in {"MARKET_BUY", "MARKET_SELL"}:
        raise RuntimeError("Price is through the stop. Nothing sent.")
    if kind in {"BUY_STOP", "SELL_STOP"} and not payload.get("gold_chase"):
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
        "BUY_STOP": order_type.BUY_STOP,
        "SELL_STOP": order_type.SELL_STOP,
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
    result = native.send_new_order(order, broker, magic=int(payload.get("magic") or MAIN_MAGIC), comment=str(payload.get("comment") or "ZEUS PRIVATE"), take_profit=float(target))
    ticket = int(result.order_id or 0)
    return {
        "submitted": bool(result.success),
        "blockers": [] if result.success else [str(result.comment or "the broker did not accept")],
        "execution": {"broker_result": {"order_id": ticket}},
        "word": "LIMIT" if planned is not None else "MARKET",
    }


_SIDE_LOCK = threading.Lock()
_SIDES: dict[tuple, dict[str, Any]] = {}


def _side_close(key: tuple | None = None) -> None:
    keys = [key] if key is not None else list(_SIDES)
    for item in keys:
        slot = _SIDES.pop(item, None)
        if slot is None:
            continue
        proc = slot.get("proc")
        conn = slot.get("conn")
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
        slot = _SIDES.get(key)
        proc = None if slot is None else slot.get("proc")
        if slot is None or proc is None or not proc.is_alive():
            for old in list(_SIDES):
                if old[0] == key[0] and old != key:
                    _side_close(old)
            _side_close(key)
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
            slot = {"proc": proc, "conn": parent}
            _SIDES[key] = slot
        conn = slot["conn"]
        conn.send({"op": op, "payload": payload or {}})
        if not conn.poll(90):
            _side_close(key)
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

    def close_ticket(self, ticket: int, row: dict[str, Any]) -> bool:
        from zeus3.v19.signals_page import _ticket_by_volume

        self.last_error = ""
        try:
            result = _ticket_by_volume(self.host, int(ticket), "CLOSE", None, None, None)
        except Exception as exc:
            self.last_error = str(exc)
            return False
        management = result.get("management") if isinstance(result, dict) else {}
        if isinstance(management, dict) and management.get("ok"):
            return True
        self.last_error = str(management.get("reason") or "") if isinstance(management, dict) else ""
        return False

    def aim(self, ticket: int, stop: float, target: float) -> bool:
        from zeus3.v19.signals_page import _ticket_by_volume

        self.last_error = ""
        try:
            result = _ticket_by_volume(self.host, int(ticket), "MODIFY_POSITION", None, stop if stop > 0 else None, [target])
        except Exception as exc:
            self.last_error = str(exc)
            return False
        management = result.get("management") if isinstance(result, dict) else {}
        if isinstance(management, dict) and management.get("ok"):
            return True
        self.last_error = str(management.get("reason") or "") if isinstance(management, dict) else ""
        return False

    def partial(self, ticket: int, row: dict[str, Any], percent: float) -> bool:
        from zeus3.v19.signals_page import _ticket_by_volume

        self.last_error = ""
        try:
            result = _ticket_by_volume(self.host, int(ticket), "PARTIAL", float(percent), None, None)
        except Exception as exc:
            self.last_error = str(exc)
            return False
        management = result.get("management") if isinstance(result, dict) else {}
        if isinstance(management, dict) and management.get("ok"):
            return True
        self.last_error = str(management.get("reason") or "") if isinstance(management, dict) else ""
        return False

    def modify(self, ticket: int, price: float, stop: float, target: float) -> bool:
        self.last_error = ""
        from zeus3.v19.signals_page import _execution_mt5

        mt5 = _execution_mt5(self.host)
        if mt5 is None:
            self.last_error = "MetaTrader is not connected."
            return False
        refused = _refuse_open_stop(mt5, int(ticket), stop)
        if refused:
            self.last_error = refused
            return False
        try:
            result = mt5.order_send({
                "action": int(getattr(mt5, "TRADE_ACTION_MODIFY", 7)),
                "order": int(ticket),
                "price": float(price),
                "sl": float(stop),
                "tp": float(target),
            })
        except Exception as exc:
            self.last_error = str(exc)
            return False
        if result is None:
            self.last_error = str(mt5.last_error())
            return False
        code = getattr(result, "retcode", None)
        if code not in {10009, 10008}:
            self.last_error = str(getattr(result, "comment", "") or code or "")
            return False
        return True

    def protect(self, symbol: str, row: dict[str, Any]) -> tuple[bool, str]:
        from zeus3.v19.signals_page import _ticket_by_volume

        result = _ticket_by_volume(self.host, int(row.get("ticket") or 0), "BREAK_EVEN", None, None, None)
        management = result.get("management") if isinstance(result, dict) else {}
        if isinstance(management, dict) and management.get("ok"):
            return True, ""
        why = str(management.get("reason") or "") if isinstance(management, dict) else ""
        return False, why

    def send(self, symbol: str, broker: str, kind: str, planned: float | None, stop: float, target: float, risk: float, signal_entry: float = 0, magic: int = MAIN_MAGIC, chase: bool = False, targets: list[float] | None = None) -> dict[str, Any]:
        from zeus3.contracts.market_data import Timeframe

        note = "ZEUS PRIVATE " + symbol
        if chase:
            note = "GOLD CHASE " + note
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
            owner_note=note,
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

    def close_ticket(self, ticket: int, row: dict[str, Any]) -> bool:
        self.last_error = ""
        try:
            live = _side_rpc(self.pin, "close", {
                "ticket": int(ticket),
                "symbol": str(row.get("symbol") or ""),
                "side": str(row.get("side") or ""),
                "volume": float(row.get("volume") or 0),
                "magic": int(row.get("magic") or MAIN_MAGIC),
            })
        except Exception as exc:
            self.last_error = str(exc)
            return False
        self.last_error = str(live.get("reason") or "")
        return bool(live.get("ok"))

    def aim(self, ticket: int, stop: float, target: float) -> bool:
        self.last_error = ""
        try:
            live = _side_rpc(self.pin, "aim", {
                "ticket": int(ticket),
                "stop": float(stop or 0),
                "target": float(target),
            })
        except Exception as exc:
            self.last_error = str(exc)
            return False
        self.last_error = str(live.get("reason") or "")
        return bool(live.get("ok"))

    def partial(self, ticket: int, row: dict[str, Any], percent: float) -> bool:
        self.last_error = ""
        volume = float(row.get("volume") or 0) * float(percent) / 100.0
        if volume <= 0:
            self.last_error = "No volume to split."
            return False
        try:
            live = _side_rpc(self.pin, "partial", {
                "ticket": int(ticket),
                "symbol": str(row.get("symbol") or ""),
                "side": str(row.get("side") or ""),
                "volume": volume,
            })
        except Exception as exc:
            self.last_error = str(exc)
            return False
        self.last_error = str(live.get("reason") or "")
        return bool(live.get("ok"))

    def modify(self, ticket: int, price: float, stop: float, target: float) -> bool:
        self.last_error = ""
        try:
            live = _side_rpc(self.pin, "modify", {
                "ticket": int(ticket),
                "price": float(price),
                "stop": float(stop),
                "target": float(target),
            })
        except Exception as exc:
            self.last_error = str(exc)
            return False
        self.last_error = str(live.get("reason") or "")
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

    def send(self, symbol: str, broker: str, kind: str, planned: float | None, stop: float, target: float, risk: float, signal_entry: float = 0, magic: int = MAIN_MAGIC, force_market: bool = False, chase: bool = False, targets: list[float] | None = None) -> dict[str, Any]:
        return _side_rpc(self.pin, "send", {
            "symbol": symbol,
            "entry": float(signal_entry),
            "stop": float(stop),
            "target": float(target),
            "side": "BUY" if "BUY" in str(kind) else "SELL",
            "risk_pct": float(risk),
            "magic": int(magic),
            "force_market": bool(force_market),
            "gold_chase": bool(chase),
            "targets": [float(price) for price in (targets or [])],
            "comment": "ZEUS GOLD" if int(magic) in {22004023, 22004024} else "ZEUS PRIVATE",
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


def quick_bank_due(side: str, entry: float, stop: float, price: float) -> bool:
    """Responsive and extreme bank the whole trade after one stop. Unfinished does not."""
    try:
        risk = abs(float(entry) - float(stop))
        mark = float(price)
        entry_px = float(entry)
    except (TypeError, ValueError):
        return False
    if risk <= 0 or side not in {"BUY", "SELL"}:
        return False
    favorable = (mark - entry_px) if side == "BUY" else (entry_px - mark)
    return favorable + 1e-9 >= risk


def extreme_buffer_stop(
    symbol: str,
    side: str,
    entry: float,
    original_stop: float,
    price: float,
    bid: float | None,
    ask: float | None,
    current_stop: float,
) -> float | None:
    """After one original stop in favor, the open extreme locks the small buffer. None means the stop stays."""
    from zeus3.v19.signals_engine import break_even_price

    try:
        risk = abs(float(entry) - float(original_stop))
        mark = float(price)
        entry_px = float(entry)
    except (TypeError, ValueError):
        return None
    if risk <= 0 or side not in {"BUY", "SELL"}:
        return None
    favorable = (mark - entry_px) if side == "BUY" else (entry_px - mark)
    if favorable + 1e-9 < risk:
        return None
    locked, _why = break_even_price(symbol, side, entry_px, bid, ask, current_stop)
    return locked


def r_multiple(symbol: str, chart: str) -> float | None:
    """Gold push banks 2R. Gold extreme banks 5R. Every other row stays on the 90% bank."""
    if symbol != "XAUUSD":
        return None
    if chart == "PUSH":
        return 2.0
    if chart == "EXTREME":
        return 5.0
    return None


def r_price(side: str, entry: float, stop: float, multiple: float) -> float | None:
    risk = abs(float(entry) - float(stop))
    if risk <= 0 or side not in {"BUY", "SELL"}:
        return None
    sign = 1.0 if side == "BUY" else -1.0
    return float(entry) + sign * float(multiple) * risk


def gold_r_decision(side: str, price: float, entry: float, stop: float, multiple: float, saw: bool) -> dict[str, Any]:
    """The target is the fixed R. The stop is not moved. A stop after 1R is the test's 1R book."""
    risk = abs(float(entry) - float(stop))
    if risk <= 0 or side not in {"BUY", "SELL"}:
        return {"do": "none"}
    sign = 1.0 if side == "BUY" else -1.0
    one = float(entry) + sign * risk
    target = float(entry) + sign * float(multiple) * risk
    if side == "BUY":
        if float(price) + 1e-9 >= target:
            return {"do": "bank"}
        if float(price) <= float(stop) + 1e-9 and saw:
            return {"do": "book1"}
        if float(price) + 1e-9 >= one:
            return {"do": "mark"}
    else:
        if float(price) <= target + 1e-9:
            return {"do": "bank"}
        if float(price) + 1e-9 >= float(stop) and saw:
            return {"do": "book1"}
        if float(price) <= one + 1e-9:
            return {"do": "mark"}
    return {"do": "none"}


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


def _reached(side: str, price: float, level: float) -> bool:
    if side == "BUY":
        return float(price) + 1e-9 >= float(level)
    if side == "SELL":
        return float(price) <= float(level) + 1e-9
    return False


def unfinished_ahead(side: str, price: float, book: dict[str, Any] | None) -> float | None:
    """The unfinished high for a buy, or the unfinished low for a sell. Yesterday is not this."""
    key = "unfinished_high" if side == "BUY" else "unfinished_low"
    try:
        level = float((book or {}).get(key))
    except (TypeError, ValueError):
        return None
    if side == "BUY" and level > float(price):
        return level
    if side == "SELL" and 0 < level < float(price):
        return level
    return None


def past_first(side: str, first: float, level: float | None) -> float | None:
    """The next high or low counts only when it is past the first target. A closer price is not the remainder."""
    try:
        further = float(level)
        target = float(first)
    except (TypeError, ValueError):
        return None
    if side == "BUY" and further > target:
        return further
    if side == "SELL" and 0 < further < target:
        return further
    return None


def _wall_banks(
    symbol: str,
    side: str,
    entry: float,
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
    first: float | None,
) -> bool:
    """A wall banks only a ticket already in profit, and only once 90% of the first target is reached."""
    try:
        mark = float(first)
        live = float(bid if side == "BUY" else ask)
        opened = float(entry)
    except (TypeError, ValueError):
        return False
    if mark <= 0 or live <= 0:
        return False
    in_profit = (side == "BUY" and live > opened) or (side == "SELL" and live < opened)
    if not in_profit:
        return False
    bank = bank_price(side, opened, mark)
    if bank is None or not _reached(side, live, bank):
        return False
    from zeus3.v19.desk_rules import manage_target

    return manage_target(symbol, side, opened, bid, ask, book).get("do") == "bank"


def remainder_decision(
    side: str,
    price: float,
    entry: float,
    first: float,
    line: str,
    thin: bool,
    unfinished: float | None,
    already: bool,
) -> dict[str, Any]:
    """At 90% of the first target, keep half only while the path is thin and the book is with it.

    The clock is not read. A wall banks the rest only when the ticket is already in profit and 90% of the first target is reached. Before that, the stop is the exit.
    """
    from zeus3.v19.desk_rules import line_blocks

    if side not in {"BUY", "SELL"}:
        return {"do": "none"}
    if already:
        if line and line_blocks(side, line):
            return {"do": "bank"}
        if unfinished is not None and thin:
            return {"do": "aim", "at": float(unfinished)}
        return {"do": "none"}
    bank = bank_price(side, entry, first)
    if bank is None or not _reached(side, price, bank):
        return {"do": "none"}
    blocked = bool(line) and bool(line_blocks(side, line))
    if unfinished is not None and thin and not blocked:
        return {"do": "keep", "at": float(unfinished), "partial": HALF}
    return {"do": "bank"}


def gold_order_kind(
    side: str,
    entry: float,
    stop: float,
    bid: float | None,
    ask: float | None,
    force_market: bool,
) -> tuple[str | None, float | None, str]:
    """Push is a market. Extreme stays a limit. Through the limit, or a stop inside $2, is not an order."""
    if side not in {"BUY", "SELL"}:
        return None, None, "Not a trade."
    if side == "BUY" and ask is not None and float(ask) <= float(stop):
        return None, None, "Price is through the stop. Nothing sent."
    if side == "SELL" and bid is not None and float(bid) >= float(stop):
        return None, None, "Price is through the stop. Nothing sent."
    if force_market:
        live = ask if side == "BUY" else bid
        if live is None or abs(float(live) - float(stop)) + 1e-9 < 2.0:
            return None, None, "The stop is inside $2. Nothing sent."
        return ("MARKET_BUY" if side == "BUY" else "MARKET_SELL"), None, ""
    if abs(float(entry) - float(stop)) + 1e-9 < 2.0:
        return None, None, "The stop is inside $2. Nothing sent."
    if side == "BUY" and (ask is None or float(ask) <= float(entry)):
        return None, None, "Price is already through the limit. Nothing sent."
    if side == "SELL" and (bid is None or float(bid) >= float(entry)):
        return None, None, "Price is already through the limit. Nothing sent."
    return ("BUY_LIMIT" if side == "BUY" else "SELL_LIMIT"), float(entry), ""


def further_target(row: dict[str, Any]) -> float | None:
    """The target after the first one. Unfinished leaves the rest for this price."""
    raw = row.get("targets")
    if not isinstance(raw, list) or len(raw) < 2:
        return None
    try:
        first = float(raw[0])
        nxt = float(raw[1])
    except (TypeError, ValueError):
        return None
    side = str(row.get("side") or "")
    if side == "BUY" and nxt > first:
        return nxt
    if side == "SELL" and 0 < nxt < first:
        return nxt
    return None


def _signal_closed(row: dict[str, Any]) -> bool:
    """Enter only after the signal minute has closed. A missing time is already a closed bar."""
    raw = row.get("time") or row.get("bar_time") or row.get("stamp")
    if not raw:
        return True
    text = str(raw).strip().replace("Z", "+00:00")
    when = None
    try:
        when = datetime.fromisoformat(text)
    except ValueError:
        try:
            when = datetime.strptime(text[:16], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)
        except ValueError:
            return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return when.astimezone(timezone.utc) + timedelta(minutes=1) <= datetime.now(timezone.utc)


def gold_chase_plan(
    side: str,
    entry: float,
    stop: float,
    bid: float | None,
    ask: float | None,
    targets: list[float] | None = None,
) -> tuple[str | None, float | None, str]:
    """Market once price has traded $0.50 toward the target. Not a stop, and not a pullback limit.

    The stop stays where it was set. A later price is still a market while the first target
    or the next one pays 1.5R from that price back to the stop. The first target printing,
    or the stop printing, is a miss. A price that has run is not a miss by itself.
    """
    from zeus3.v19.signals_engine import either_pays

    try:
        entry_f = float(entry)
        stop_f = float(stop)
        bid_f = float(bid)
        ask_f = float(ask)
    except (TypeError, ValueError):
        return None, None, ""
    ordered: list[float] = []
    for raw in targets or []:
        try:
            price = float(raw)
        except (TypeError, ValueError):
            continue
        if price > 0:
            ordered.append(price)
    if side == "BUY":
        if bid_f <= stop_f:
            return None, None, "through the stop"
        first = ordered[0] if ordered else None
        if first is not None and ask_f >= first:
            return None, None, "the first target has printed"
        if ask_f < entry_f + CHASE:
            return None, None, ""
        if ordered and either_pays("BUY", ask_f, stop_f, ordered[:2]):
            return "MARKET_BUY", None, ""
        if not ordered and ask_f <= entry_f + CHASE_CAP:
            return "MARKET_BUY", None, ""
        return None, None, "under 1.5R"
    if side == "SELL":
        if bid_f >= stop_f:
            return None, None, "through the stop"
        first = ordered[0] if ordered else None
        if first is not None and bid_f <= first:
            return None, None, "the first target has printed"
        if bid_f > entry_f - CHASE:
            return None, None, ""
        if ordered and either_pays("SELL", bid_f, stop_f, ordered[:2]):
            return "MARKET_SELL", None, ""
        if not ordered and bid_f >= entry_f - CHASE_CAP:
            return "MARKET_SELL", None, ""
        return None, None, "under 1.5R"
    return None, None, ""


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
    """The 6pm to 3am window is gold's. Bitcoin is not on this clock."""
    return symbol != "BTCUSD"


def in_hours(moment: datetime | None = None) -> bool:
    """6pm to 3am, New Zealand."""
    moment = moment or datetime.now(NZ)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=NZ)
    else:
        moment = moment.astimezone(NZ)
    return moment.hour >= 18 or moment.hour < 3


def signal_entry(row: dict[str, Any]) -> float | None:
    """The price the limit was built at. The live price is not the order."""
    raw = row.get("limit_entry")
    if raw is None:
        raw = row.get("entry")
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def first_target(row: dict[str, Any]) -> float | None:
    raw = row.get("targets")
    if isinstance(raw, list) and raw:
        raw = raw[0]
    else:
        raw = row.get("target")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def row_ok(row: dict[str, Any], min_stop: float) -> bool:
    """Valid from the signal price. A live price that has run toward the target does not cancel it."""
    chart = str(row.get("chart") or "")
    reason = str(row.get("reason") or "")
    if chart == "UNFINISHED":
        if row.get("button") is not True and not row.get("chase_early"):
            return False
    elif chart in LIMIT_ROWS or chart == "EXTREME":
        if row.get("button") is not True:
            return False
    elif chart in GOLD_BOT:
        if reason in {"", "NO_SIGNAL", "WAIT"}:
            return False
    elif chart in {"SWEEP", "PULLBACK", "SCALP", "ICEBERG"}:
        if row.get("button") is not True:
            return False
    elif (chart, reason) not in ROWS:
        return False
    if row.get("book_refused") or (row.get("button") is False and not (chart == "UNFINISHED" and row.get("chase_early"))):
        return False
    if str(row.get("state") or "") == "OPEN" or str(row.get("reason") or "") == "OPEN":
        return False
    if str(row.get("side") or "") not in {"BUY", "SELL"}:
        return False
    if row.get("target_passed") or row.get("hit"):
        return False
    note = (str(row.get("note") or "") + " " + str(row.get("button_reason") or "")).lower()
    if "stop" in note and ("through" in note or "traded" in note):
        return False
    interday = chart == "INTERDAY"
    late = bool(row.get("late")) or str(row.get("state") or "") == "LATE"
    under_live = "under" in note and "not an order" in note
    if chart in LIMIT_ROWS and ("not a trade" in note or "not an order" in note):
        return False
    if late and chart in LIMIT_ROWS:
        return False
    if late and chart not in GOLD_CHASE and not under_live and not interday:
        return False
    if chart not in GOLD_CHASE and not interday and not row.get("tradeable"):
        return False
    entry = signal_entry(row)
    target = first_target(row)
    try:
        stop = float(row.get("risk_stop") or row.get("stop"))
    except (TypeError, ValueError):
        return False
    if entry is None or target is None:
        return False
    risk = stop_distance(entry, stop)
    if risk + 1e-9 < float(min_stop):
        return False
    levels = [target]
    nxt = further_target(row)
    if nxt is not None:
        levels.append(float(nxt))
    if not any(abs(level - entry) / risk + 1e-9 >= MIN_R for level in levels):
        return False
    return bank_price(str(row.get("side")), entry, target) is not None


def choose(rows: list[dict[str, Any]], min_stop: float) -> dict[str, Any] | None:
    for row in rows:
        if row_ok(row, min_stop):
            return row
    return None


def lane_of(chart: str) -> str:
    return "INTERDAY" if str(chart) == "INTERDAY" else "BOOK"


def lane_cap(chart: str) -> int:
    """Two in one direction for responsive and unfinished. One for interday."""
    return 1 if lane_of(chart) == "INTERDAY" else 2


def _tags(cfg: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    found = cfg.setdefault("tags", {})
    rows = found.get(symbol)
    if not isinstance(rows, list):
        rows = []
    found[symbol] = rows
    return rows


def _sync_tags(cfg: dict[str, Any], symbol: str, positions: list[dict[str, Any]]) -> None:
    live = {int(row.get("ticket") or 0) for row in positions}
    _tags(cfg, symbol)[:] = [row for row in _tags(cfg, symbol) if int(row.get("ticket") or 0) in live]


def same_direction(cfg: dict[str, Any], symbol: str, side: str, chart: str, positions: list[dict[str, Any]]) -> int:
    """Open lots plus working limits, in this direction and this lane."""
    _sync_tags(cfg, symbol, positions)
    lane = lane_of(chart)
    tagged = {
        int(row.get("ticket") or 0)
        for row in _tags(cfg, symbol)
        if str(row.get("side") or "") == side and lane_of(str(row.get("chart") or "")) == lane
    }
    untagged = 0
    known = {int(row.get("ticket") or 0) for row in _tags(cfg, symbol)}
    if lane == "BOOK":
        untagged = sum(
            1 for row in positions
            if str(row.get("side") or "") == side and int(row.get("ticket") or 0) not in known
        )
    waiting = sum(
        1 for row in _pending(cfg, symbol)
        if str(row.get("side") or "") == side and lane_of(str(row.get("chart") or "")) == lane
    )
    return len(tagged) + untagged + waiting


def daily_loss_note(cfg: dict[str, Any], equity: float) -> str | None:
    """Stop new orders when the day is down by the percent, or by the dollar amount. Zero is off.

    The first read of a day only marks that equity. An open ticket is not closed here.
    """
    try:
        limit = float(cfg.get("daily_loss_pct") or 0)
    except (TypeError, ValueError):
        limit = 0.0
    try:
        dollars = float(cfg.get("max_loss_usd") or 0)
    except (TypeError, ValueError):
        dollars = 0.0
    if equity <= 0 or (limit <= 0 and dollars <= 0):
        return None
    day = datetime.now(NZ).date().isoformat()
    start = cfg.get("day_equity")
    if str(cfg.get("day_key") or "") != day or isinstance(start, bool) or not isinstance(start, (int, float)) or float(start) <= 0:
        cfg["day_key"] = day
        cfg["day_equity"] = float(equity)
        cfg["day_killed"] = False
        return None
    if cfg.get("day_killed"):
        return "Daily loss already hit for " + day + ". New orders stay off until the next New Zealand day. Open tickets stay on their stop."
    down = (float(start) - float(equity)) / float(start) * 100.0
    lost = float(start) - float(equity)
    hit_pct = limit > 0 and down + 1e-9 >= limit
    hit_usd = dollars > 0 and lost + 1e-9 >= dollars
    if not hit_pct and not hit_usd:
        return None
    cfg["day_killed"] = True
    if hit_usd and not hit_pct:
        why = "$" + format(lost, ".0f") + " of the " + day + " open"
    else:
        why = format(down, ".2f") + "% of the " + day + " open"
    return "Daily loss " + why + ". New orders stop. Working limits are cancelled. Open tickets stay on their stop."


def risk_stake(cfg: dict[str, Any], balance: float) -> tuple[float, str]:
    """Percent of the account, a fixed dollar amount, or that percent compounded on the live balance."""
    if str(cfg.get("risk_unit") or "pct") == "usd":
        try:
            dollars = float(cfg.get("risk_usd") or 0)
        except (TypeError, ValueError):
            return 0.0, ""
        if dollars <= 0 or balance <= 0 or dollars > balance:
            return 0.0, ""
        return dollars / balance * 100.0, "$" + format(dollars, ".0f")
    try:
        pct = float(cfg.get("risk_pct") or 0)
    except (TypeError, ValueError):
        return 0.0, ""
    if pct <= 0 or balance <= 0:
        return 0.0, ""
    label = format(pct, ".2f").rstrip("0").rstrip(".") + "%"
    if cfg.get("compound"):
        return pct, label + " compounding"
    base = float(cfg.get("base_balance") or 0)
    if base <= 0:
        base = balance
    dollars = base * pct / 100.0
    if dollars <= 0 or dollars > balance:
        return 0.0, ""
    return dollars / balance * 100.0, label + " of " + format(base, ".0f")


def news_block(symbol: str) -> str | None:
    """No new order from 30 minutes before a high-impact release until 2 hours after."""
    global _NEWS
    try:
        from zeus3.chart.news_risk import NewsRiskService
    except Exception:
        return None
    try:
        if _NEWS is None:
            _NEWS = NewsRiskService(background=True)
        snap = _NEWS.snapshot(symbol)
    except Exception:
        return None
    for item in list(snap.get("upcoming_events") or []):
        if str(item.get("impact") or "").upper() != "HIGH":
            continue
        try:
            seconds = float(item.get("seconds_from_now") or item.get("seconds") or 0)
        except (TypeError, ValueError):
            continue
        if -7200 <= seconds <= 1800:
            name = str(item.get("name") or "High impact news")
            return name + ". No new order from 30 minutes before until 2 hours after."
    return None


def _pending(cfg: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    found = cfg.setdefault("pending", {})
    rows = found.get(symbol)
    if not isinstance(rows, list):
        rows = []
    found[symbol] = rows
    return rows


def _working_limits(link: Any, cfg: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
    """A limit counts only while MetaTrader still has that order. Every symbol uses this."""
    working = []
    for item in _pending(cfg, symbol):
        try:
            ticket = int(item.get("ticket") or 0)
        except (TypeError, ValueError):
            continue
        if ticket <= 0:
            continue
        try:
            alive = link.order_open(ticket)
        except Exception:
            alive = None
        if alive is True:
            working.append(item)
    return working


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


def _modify_pending(host: Any, ticket: int, price: float, stop: float, target: float) -> bool:
    from zeus3.v19.signals_page import _execution_mt5

    mt5 = _execution_mt5(host)
    if mt5 is None:
        return False
    try:
        result = mt5.order_send({
            "action": int(getattr(mt5, "TRADE_ACTION_MODIFY", 7)),
            "order": int(ticket),
            "price": float(price),
            "sl": float(stop),
            "tp": float(target),
        })
    except Exception:
        return False
    code = getattr(result, "retcode", None)
    return code in {10009, 10008}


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


def identity(row: dict[str, Any]) -> str:
    entry = signal_entry(row) or 0.0
    return str(row.get("chart")) + "|" + str(row.get("side")) + "|" + format(entry, ".2f")


def _match_pending(rows: list[dict[str, Any]], item: dict[str, Any], min_stop: float) -> dict[str, Any] | None:
    mark = str(item.get("id") or item.get("mark") or "")
    for row in rows:
        if row_ok(row, min_stop) and identity(row) == mark:
            return row
    return None


def mark_of(row: dict[str, Any]) -> str:
    return identity(row)


def _ensure(host: Any) -> None:
    global _HOST, _THREAD
    _HOST = host
    with _GUARD:
        if _THREAD is not None and _THREAD.is_alive():
            return
        _THREAD = threading.Thread(target=_loop, name="zeus-private", daemon=True)
        _THREAD.start()


def _levels(row: dict[str, Any], symbol: str = "") -> tuple[float, float, float] | None:
    entry = signal_entry(row)
    target = first_target(row)
    try:
        stop = float(row.get("risk_stop") or row.get("stop"))
    except (TypeError, ValueError):
        return None
    if entry is None or target is None:
        return None
    side = str(row.get("side") or "")
    multiple = r_multiple(symbol, str(row.get("chart") or ""))
    bank = r_price(side, entry, stop, multiple) if multiple is not None else bank_price(side, entry, target)
    if bank is None:
        return None
    return entry, stop, bank


def _adopt(cfg: dict[str, Any], symbol: str, item: dict[str, Any], positions: list[dict[str, Any]]) -> None:
    """A limit that is no longer working may have filled. Keep it on its lane."""
    known = {int(row.get("ticket") or 0) for row in _tags(cfg, symbol)}
    for pos in positions:
        ticket = int(pos.get("ticket") or 0)
        if ticket <= 0 or ticket in known:
            continue
        if str(pos.get("side") or "") != str(item.get("side") or ""):
            continue
        _tags(cfg, symbol).append({
            "ticket": ticket,
            "side": str(item.get("side") or ""),
            "chart": str(item.get("chart") or ""),
            "first": item.get("first"),
            "further": item.get("further"),
            "wick_half": bool(item.get("wick_half")),
            "remainder": False,
            "green": False,
            "peak": 0.0,
        })
        return


def _push_only(symbol: str, chart: str, blocked: str) -> str:
    """A gold wall or a clock disagreement does not cancel gold push. Extreme reads the book and comes off."""
    from zeus3.v19.desk_rules import gold_note_only

    if gold_note_only(symbol, str(chart), blocked):
        return ""
    return blocked


def _extreme_market(symbol: str, side: str, entry: float, stop: float, target: float | None, bid: float | None, ask: float | None) -> bool:
    """A market fill only while price is inside the floor and that fill is still at least 1.5R. Otherwise the limit stays."""
    from zeus3.v19.signals_engine import AUTO_STOP, BUTTON_R

    floor = float(AUTO_STOP.get(symbol, (0.0, 0.0))[0] or 0.0)
    live = bid if side == "SELL" else ask
    if not isinstance(live, (int, float)) or isinstance(live, bool) or floor <= 0 or target is None:
        return False
    if abs(float(live) - float(entry)) > floor + 1e-9:
        return False
    risk = abs(float(live) - float(stop))
    if risk <= 0:
        return False
    return abs(float(target) - float(live)) / risk + 1e-9 >= BUTTON_R


def _sweep(link: Any, cfg: dict[str, Any], symbol: str, rows: list[dict[str, Any]], min_stop: float, positions: list[dict[str, Any]], line: str = "") -> list[dict[str, Any]]:
    """A resting limit is moved when the signal price changes. If the book line turns against it, it is cancelled."""
    from zeus3.v19.desk_rules import line_blocks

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
            _adopt(cfg, symbol, item, positions)
            continue
        chart = str(item.get("chart") or "")
        if symbol == "XAUUSD" and chart in GOLD_CHASE:
            missed = False
            try:
                bid, ask = link.quote(symbol)
                stop_px = float(item.get("stop"))
                side = str(item.get("side") or "")
                missed = (side == "BUY" and float(bid) <= stop_px) or (side == "SELL" and float(bid) >= stop_px)
            except Exception:
                missed = False
            if missed:
                try:
                    removed = link.cancel(ticket)
                except Exception:
                    removed = False
                if removed:
                    say(cfg, SPECS[symbol][0] + " chase cancelled. The stop traded first.")
                    continue
        blocked = _push_only(symbol, chart, line_blocks(str(item.get("side") or ""), line))
        if blocked:
            try:
                removed = link.cancel(ticket)
            except Exception:
                removed = False
            if removed:
                say(cfg, SPECS[symbol][0] + " limit cancelled. " + blocked)
                continue
            if item.get("warn") != "stuck":
                item["warn"] = "stuck"
                say(cfg, SPECS[symbol][0] + " limit is still working. " + blocked)
            kept.append(item)
            continue
        match = _match_pending(rows, item, min_stop)
        if match is None:
            try:
                removed = link.cancel(ticket)
            except Exception:
                removed = False
            if removed:
                say(cfg, SPECS[symbol][0] + " limit cancelled. The setup is gone.")
                continue
            if item.get("warn") != "stuck":
                item["warn"] = "stuck"
                say(cfg, SPECS[symbol][0] + " limit is still remembered. Zeus will cancel it when MetaTrader answers.")
        else:
            levels = _levels(match, symbol)
            if levels is not None:
                entry, stop, bank = levels
                changed = (
                    abs(entry - float(item.get("entry") or 0)) > 1e-6
                    or abs(stop - float(item.get("stop") or 0)) > 1e-6
                    or abs(bank - float(item.get("target") or 0)) > 1e-6
                )
                if changed:
                    if link.modify(ticket, entry, stop, bank):
                        item["entry"] = entry
                        item["stop"] = stop
                        item["target"] = bank
                        item.pop("warn", None)
                        say(cfg, SPECS[symbol][0] + " limit moved to " + format(entry, ".2f") + ".")
                    else:
                        why = str(getattr(link, "last_error", "") or "")
                        dead = "IPC" in why or "-10004" in why or "not connected" in why.lower()
                        try:
                            removed = (not dead) and link.cancel(ticket)
                        except Exception as exc:
                            removed = False
                            why = why or str(exc)
                            dead = True
                        if removed:
                            say(cfg, SPECS[symbol][0] + " limit cancelled. It could not be moved, so it was not left working.")
                            continue
                        if item.get("warn") != "stuck":
                            item["warn"] = "stuck"
                            if dead:
                                say(cfg, SPECS[symbol][0] + " limit is still remembered. Zeus will move it or cancel it when MetaTrader answers.")
                            else:
                                say(cfg, SPECS[symbol][0] + " limit is still in the terminal. It could not be moved. Cancel it there.")
        kept.append(item)
    cfg.setdefault("pending", {})[symbol] = kept
    return kept


def _tend(link: Any, cfg: dict[str, Any], symbol: str, book: dict[str, Any], bid: float | None, ask: float | None, positions: list[dict[str, Any]]) -> None:
    """The bot's own open lot. Half can stay for the unfinished high or low. The stop stays. The clock is not read."""
    from zeus3.v19.desk_rules import book_line
    from zeus3.v19.signals_engine import BUTTON_R, depth_state, next_past

    tags = {int(row.get("ticket") or 0): row for row in _tags(cfg, symbol)}
    label = SPECS[symbol][0]
    view = depth_state(symbol, book, bid, ask)
    line = book_line(view)
    for pos in positions:
        try:
            ticket = int(pos.get("ticket") or 0)
            entry = float(pos.get("price_open"))
            price = float(bid if str(pos.get("side") or "") == "BUY" else ask)
        except (TypeError, ValueError):
            continue
        tag = tags.get(ticket)
        if tag is None:
            continue
        side = str(pos.get("side") or "")
        try:
            first = float(tag.get("first"))
        except (TypeError, ValueError):
            first = 0.0
        level, _kind = next_past(side, first, book, symbol)
        level = past_first(side, first, level)
        try:
            stop_px = float(pos.get("stop_loss") or 0)
        except (TypeError, ValueError):
            stop_px = 0.0
        risk = abs(entry - stop_px)
        if level is not None and risk > 0 and abs(float(level) - entry) / risk + 1e-9 < BUTTON_R:
            level = None
        thin = False
        if level is not None and view.get("have"):
            from zeus3.v19.signals_engine import _path_thin

            thin = _path_thin(view, side, price, level)
        chart = str(tag.get("chart") or "")
        if chart in {"RESPONSIVE", "EXTREME"}:
            if risk > 0 and quick_bank_due(side, entry, stop_px, price):
                try:
                    closed = link.close_ticket(ticket, pos)
                except Exception:
                    closed = False
                if closed:
                    say(cfg, label + " " + chart.lower() + " banked. One stop.")
            continue
        if symbol == "XAUUSD" and chart == "UNFINISHED" and tag.get("wick_half"):
            if first > 0 and risk > 0:
                half_px = entry + 0.5 * (first - entry) if side == "BUY" else entry - 0.5 * (entry - first)
                if not tag.get("remainder"):
                    if _reached(side, price, half_px):
                        try:
                            split = link.partial(ticket, pos, HALF)
                        except Exception:
                            split = False
                        if not split:
                            say(cfg, label + " unfinished is halfway. Half could not be closed.")
                        else:
                            tag["remainder"] = True
                            lock = entry + risk if side == "BUY" else entry - risk
                            try:
                                aimed = link.aim(ticket, lock, first)
                            except Exception:
                                aimed = False
                            if aimed:
                                say(cfg, label + " unfinished half off halfway. The stop is at +1R. The rest is for " + format(first, ".2f") + ".")
                            else:
                                say(cfg, label + " unfinished half off halfway. The stop could not be moved to +1R.")
                            if _reached(side, price, first):
                                try:
                                    closed = link.close_ticket(ticket, pos)
                                except Exception:
                                    closed = False
                                if closed:
                                    say(cfg, label + " unfinished rest off at the first target.")
                elif _reached(side, price, first):
                    try:
                        closed = link.close_ticket(ticket, pos)
                    except Exception:
                        closed = False
                    if closed:
                        say(cfg, label + " unfinished rest off at the first target.")
            continue
        if symbol == "XAUUSD" and chart in GOLD_BOT:
            if first > 0 and _reached(side, price, first):
                further = None
                try:
                    nxt = float(tag.get("further"))
                    if side == "BUY" and nxt > float(first):
                        further = nxt
                    if side == "SELL" and 0 < nxt < float(first):
                        further = nxt
                except (TypeError, ValueError):
                    further = None
                if chart == "INTERDAY" or further is None or tag.get("remainder"):
                    if chart == "UNFINISHED" and tag.get("remainder"):
                        try:
                            stop_now = float(pos.get("stop_loss") or 0)
                        except (TypeError, ValueError):
                            stop_now = 0.0
                        if further is not None and abs(stop_now - entry) > 1e-6:
                            try:
                                link.aim(ticket, entry, further)
                            except Exception:
                                pass
                        continue
                    try:
                        closed = link.close_ticket(ticket, pos)
                    except Exception:
                        closed = False
                    if closed:
                        say(cfg, label + " " + chart.lower() + " off at the first target.")
                    continue
                try:
                    split = link.partial(ticket, pos, HALF)
                except Exception:
                    split = False
                if not split:
                    say(cfg, label + " unfinished reached the first target. Half could not be closed.")
                    continue
                tag["remainder"] = True
                try:
                    aimed = link.aim(ticket, entry, further)
                except Exception:
                    aimed = False
                if aimed:
                    say(cfg, label + " unfinished half off. The stop is at the fill. The rest is for " + format(further, ".2f") + ".")
                else:
                    say(cfg, label + " unfinished half off. The stop could not be moved to the fill.")
            continue
        if symbol == "BTCUSD" and chart in {"RESPONSIVE", "INTERDAY"} and risk > 0:
            if chart == "INTERDAY" and first > 0 and _reached(side, price, first):
                try:
                    closed = link.close_ticket(ticket, pos)
                except Exception:
                    closed = False
                if closed:
                    say(cfg, label + " interday off at the first target.")
                continue
            favorable = (price - entry) if side == "BUY" else (entry - price)
            if not tag.get("locked") and favorable + 1e-9 >= 2.0 * risk:
                lock = entry + risk if side == "BUY" else entry - risk
                improves = (side == "BUY" and lock > stop_px + 1e-6) or (side == "SELL" and (stop_px <= 0 or lock < stop_px - 1e-6))
                if not improves:
                    tag["locked"] = True
                else:
                    keep = float(first) if first else lock
                    try:
                        aimed = link.aim(ticket, lock, keep)
                    except Exception:
                        aimed = False
                    if aimed:
                        tag["locked"] = True
                        say(cfg, label + " " + chart.lower() + " has been 2R. The stop is at +1R.")
                    else:
                        say(cfg, label + " " + chart.lower() + " has been 2R. The stop could not be moved to +1R.")
            continue
        if symbol == "BTCUSD" and chart == "UNFINISHED" and first > 0:
            bank_px = bank_price(side, entry, first)
            if bank_px is not None and _reached(side, price, bank_px):
                try:
                    closed = link.close_ticket(ticket, pos)
                except Exception:
                    closed = False
                if closed:
                    say(cfg, label + " unfinished off at 90% of the first target.")
            continue
        if chart == "RESPONSIVE" and risk > 0:
            favorable = (price - entry) if side == "BUY" else (entry - price)
            if not tag.get("locked") and favorable + 1e-9 >= 3.0 * risk:
                lock = entry + risk if side == "BUY" else entry - risk
                improves = (side == "BUY" and lock > stop_px + 1e-6) or (side == "SELL" and (stop_px <= 0 or lock < stop_px - 1e-6))
                if not improves:
                    tag["locked"] = True
                else:
                    keep = float(first) if first else lock
                    try:
                        aimed = link.aim(ticket, lock, keep)
                    except Exception:
                        aimed = False
                    if aimed:
                        tag["locked"] = True
                        say(cfg, label + " responsive has been 3R. The stop is at +1R.")
                    else:
                        say(cfg, label + " responsive has been 3R. The stop could not be moved to +1R.")
            continue
        if chart == "EXTREME" and not tag.get("extreme_be"):
            try:
                stored = float(tag.get("risk_stop") or 0)
            except (TypeError, ValueError):
                stored = 0.0
            if stored <= 0 and stop_px > 0 and (
                (side == "BUY" and stop_px < entry) or (side == "SELL" and stop_px > entry)
            ):
                tag["risk_stop"] = stop_px
                stored = stop_px
            origin = stored if stored > 0 else stop_px
            locked = extreme_buffer_stop(symbol, side, entry, origin, price, bid, ask, stop_px) if origin > 0 else None
            if locked is not None:
                keep = float(first) if first > 0 else float(pos.get("take_profit") or locked)
                try:
                    aimed = link.aim(ticket, locked, keep)
                except Exception:
                    aimed = False
                if aimed:
                    tag["extreme_be"] = True
                    say(cfg, label + " extreme stop is at the entry.")
        multiple = r_multiple(symbol, chart)
        if multiple is not None:
            stop_for_r = stop_px
            if chart == "EXTREME":
                try:
                    stored = float(tag.get("risk_stop") or 0)
                except (TypeError, ValueError):
                    stored = 0.0
                if stored > 0:
                    stop_for_r = stored
            decision = gold_r_decision(side, price, entry, stop_for_r, multiple, bool(tag.get("saw_1r")))
            if decision.get("do") == "mark":
                tag["saw_1r"] = True
                continue
            if decision.get("do") == "book1":
                if not tag.get("scored"):
                    tag["scored"] = 1
                    say(cfg, label + " reached 1R and then the stop. The test books 1R. The stop was not moved.")
                continue
            if decision.get("do") == "bank":
                try:
                    closed = link.close_ticket(ticket, pos)
                except Exception:
                    closed = False
                if closed:
                    say(cfg, label + " banked " + format(multiple, ".0f") + "R.")
                continue
            continue
        decision = remainder_decision(side, price, entry, first, line, thin, level, bool(tag.get("remainder")))
        if decision.get("do") != "bank" and _wall_banks(symbol, side, entry, bid, ask, book, first):
            decision = {"do": "bank"}
        if decision.get("do") == "bank":
            try:
                closed = link.close_ticket(ticket, pos)
            except Exception:
                closed = False
            if closed:
                say(cfg, label + " banked. The rest was not kept.")
            continue
        if decision.get("do") == "keep":
            try:
                split = link.partial(ticket, pos, float(decision.get("partial") or HALF))
            except Exception:
                split = False
            if not split:
                say(cfg, label + " reached the first target. Half could not be closed, so the remainder was not left.")
                continue
            tag["remainder"] = True
            try:
                stop = float(pos.get("stop_loss") or 0)
                link.aim(ticket, stop, float(decision.get("at")))
            except Exception:
                pass
            say(cfg, label + " banked half. The rest stays for " + format(float(decision.get("at")), ".2f") + ".")
            continue
        if decision.get("do") == "aim":
            try:
                stop = float(pos.get("stop_loss") or 0)
                current = float(pos.get("take_profit") or 0)
                aim_at = float(decision.get("at"))
            except (TypeError, ValueError):
                continue
            if abs(current - aim_at) <= 1e-6:
                continue
            try:
                moved = link.aim(ticket, stop, aim_at)
            except Exception:
                moved = False
            if moved:
                say(cfg, label + " remainder stays for " + format(aim_at, ".2f") + ".")
            continue



def _desk_has(symbol: str) -> bool:
    """The signals page is on this symbol, so it owns the order. Private does not send a second one."""
    try:
        text = Path("signals_open.txt").read_text(encoding="utf-8").split()
        stamp = float(text[1])
    except (OSError, ValueError, IndexError):
        return False
    return text[0] == symbol and (datetime.now(timezone.utc).timestamp() - stamp) < 20


def _price_left(symbol: str, side: str, entry: float | None, stop: Any, bid: Any, ask: Any, targets: Any) -> bool:
    """Do not open a limit that is already dead. Price still on the way to the limit is the order."""
    if entry is None or side not in {"BUY", "SELL"}:
        return True
    try:
        live = float(bid if side == "SELL" else ask)
        entry_f = float(entry)
    except (TypeError, ValueError):
        return True
    if live <= 0 or entry_f <= 0:
        return True
    try:
        stop_f = float(stop) if stop not in (None, "") else 0.0
    except (TypeError, ValueError):
        stop_f = 0.0
    if stop_f > 0 and ((side == "BUY" and live <= stop_f) or (side == "SELL" and live >= stop_f)):
        return True
    first = None
    for raw in list(targets or []):
        try:
            price = float(raw)
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        if side == "BUY" and price > entry_f and (first is None or price < first):
            first = price
        if side == "SELL" and price < entry_f and (first is None or price > first):
            first = price
    if first is None:
        return False
    if side == "BUY":
        return live >= first
    return live <= first


def _write_live(event: str, symbol: str, row: dict[str, Any], ticket: str, clocks: dict[str, Any]) -> None:
    """A real broker change. A shown row is not written here."""
    from zeus3.v19.signals_engine import note_live, stop_kind_of

    try:
        entry = float(row.get("entry") or 0)
        stop = float(row.get("stop") or 0)
        target = float(row.get("target") or 0)
        further = row.get("further")
    except (TypeError, ValueError):
        entry = stop = target = 0.0
        further = None
    risk = abs(entry - stop)
    chart = str(row.get("chart") or row.get("switch") or "")
    targets = [price for price in (target, further) if isinstance(price, (int, float)) and not isinstance(price, bool) and float(price) > 0]
    note_live(
        {
            "event": event,
            "who": "machine",
            "symbol": symbol,
            "chart": chart,
            "side": row.get("side") or "",
            "entry": entry or None,
            "stop": stop or None,
            "target": target or None,
            "targets": targets,
            "r": round(abs(target - entry) / risk, 2) if risk > 0 and target else None,
            "ticket": ticket,
            "order": event,
            "switch": row.get("switch") or chart,
            "stop_kind": stop_kind_of(symbol, chart, entry, stop),
            "delta_5s": clocks.get("delta_5s"),
            "delta_60s": clocks.get("delta_60s"),
            "hit": clocks.get("hit"),
            "note": "broker",
        }
    )


def _watch_outcomes(cfg: dict[str, Any], symbol: str, positions: list[dict[str, Any]], bid: Any, ask: Any, book: dict[str, Any] | None) -> None:
    """Fill, target, stop, or cancel. The first look only remembers what is already there."""
    from zeus3.v19.signals_engine import who_hitting

    slot = cfg.setdefault("watch", {})
    prev = slot.get(symbol) if isinstance(slot.get(symbol), dict) else None
    tags = {}
    for row in _tags(cfg, symbol):
        try:
            tags[str(int(row.get("ticket") or 0))] = row
        except (TypeError, ValueError):
            continue
    pending = {}
    for row in _pending(cfg, symbol):
        try:
            pending[str(int(row.get("ticket") or 0))] = row
        except (TypeError, ValueError):
            continue
    now: dict[str, dict[str, Any]] = {}
    for pos in positions:
        try:
            ticket = str(int(pos.get("ticket") or 0))
        except (TypeError, ValueError):
            continue
        if ticket == "0":
            continue
        tag = tags.get(ticket) or {}
        now[ticket] = {
            "kind": "position",
            "side": str(pos.get("side") or tag.get("side") or ""),
            "chart": str(tag.get("chart") or ""),
            "entry": pos.get("price_open"),
            "stop": pos.get("stop_loss") or tag.get("stop"),
            "target": tag.get("first") or pos.get("take_profit"),
            "further": tag.get("further"),
            "switch": str(tag.get("chart") or ""),
        }
    for ticket, item in pending.items():
        if ticket == "0" or ticket in now:
            continue
        now[ticket] = {
            "kind": "limit",
            "side": str(item.get("side") or ""),
            "chart": str(item.get("chart") or ""),
            "entry": item.get("entry"),
            "stop": item.get("stop"),
            "target": item.get("first") or item.get("target"),
            "further": item.get("further"),
            "switch": str(item.get("chart") or ""),
        }
    if not isinstance(prev, dict):
        slot[symbol] = now
        return
    clocks = {
        "delta_5s": (book or {}).get("delta_5s") if isinstance(book, dict) else None,
        "delta_60s": (book or {}).get("delta_60s") if isinstance(book, dict) else None,
        "hit": who_hitting(book),
    }
    fresh = [ticket for ticket, row in now.items() if ticket not in prev and row.get("kind") == "position"]
    used: set[str] = set()
    for ticket, old in prev.items():
        if ticket in now:
            if old.get("kind") == "limit" and now[ticket].get("kind") == "position":
                _write_live("FILL", symbol, now[ticket], ticket, clocks)
            continue
        if old.get("kind") == "limit":
            side = str(old.get("side") or "")
            pair = next((item for item in fresh if item not in used and str(now[item].get("side") or "") == side), "")
            if pair:
                used.add(pair)
                _write_live("FILL", symbol, now[pair], pair, clocks)
            else:
                _write_live("CANCEL", symbol, old, ticket, clocks)
            continue
        side = str(old.get("side") or "")
        try:
            live = float(bid if side == "BUY" else ask)
            stop = float(old.get("stop") or 0)
            first = float(old.get("target") or 0)
            further = float(old.get("further") or 0)
        except (TypeError, ValueError):
            live = stop = first = further = 0.0
        event = "CLOSED"
        if side == "BUY" and stop > 0 and live <= stop:
            event = "STOP"
        elif side == "SELL" and stop > 0 and live >= stop:
            event = "STOP"
        elif side == "BUY" and further > first > 0 and live >= further:
            event = "TP2"
        elif side == "SELL" and 0 < further < first and live <= further:
            event = "TP2"
        elif side == "BUY" and first > 0 and live >= first:
            event = "TP1"
        elif side == "SELL" and first > 0 and live <= first:
            event = "TP1"
        _write_live(event, symbol, old, ticket, clocks)
    slot[symbol] = now


def _one(host: Any, link: Any, cfg: dict[str, Any], symbol: str, risk: float, risk_label: str, send: bool = True) -> None:
    from zeus3.v19.signals_page import _payload

    label, min_stop, _protect_at = SPECS[symbol]
    positions = list(link.positions(symbol))
    _sync_tags(cfg, symbol, positions)
    try:
        payload = _payload(symbol, "M1", host, scan=True)
    except Exception as exc:
        say(cfg, label + " could not be read. " + str(exc))
        try:
            bid, ask = link.quote(symbol)
        except Exception:
            bid, ask = None, None
        _watch_outcomes(cfg, symbol, positions, bid, ask, None)
        return
    feed = payload.get("feed") or {}
    rows = list(payload.get("rows") or [])
    spoken = str((payload.get("ladder") or {}).get("act") or "")
    depth = payload.get("depth_book") if isinstance(payload.get("depth_book"), dict) else {}
    try:
        bid, ask = link.quote(symbol)
    except Exception:
        quote = payload.get("quote") if isinstance(payload.get("quote"), dict) else {}
        bid, ask = quote.get("bid"), quote.get("ask")
    if feed.get("market") == "OPEN":
        _sweep(link, cfg, symbol, rows, min_stop, positions, spoken)
        _tend(link, cfg, symbol, depth, bid, ask, positions)
    _watch_outcomes(cfg, symbol, positions, bid, ask, depth)
    if not send:
        return
    if cfg.get("vps"):
        status = sierra_status(symbol)
        blocked = vps_block(True, bool(status.get("live")))
        if blocked:
            say(cfg, label + ". " + blocked)
            return
    if cfg.get("news"):
        blocked = news_block(symbol)
        if blocked:
            say(cfg, label + ". " + blocked)
            return
    if feed.get("market") != "OPEN":
        say(cfg, label + " feed is " + str(feed.get("market") or "not open") + ".")
        return
    if _desk_has(symbol):
        return
    allowed = [name for name in ((cfg.get("symbol_rows") or {}).get(symbol) or []) if name in rows_for(symbol)]
    if not allowed:
        return
    kept = _working_limits(link, cfg, symbol)
    if len(positions) + len(kept) >= int(cfg.get("max_open") or 1):
        say(cfg, label + " has " + str(len(positions)) + " open and " + str(len(kept)) + " working limits. The limit is " + str(int(cfg.get("max_open") or 1)) + ". No new order.")
        return
    bid, ask = link.quote(symbol)
    sent = cfg.setdefault("sent", {})
    done = sent.get(symbol)
    if isinstance(done, str):
        done = [done]
    elif not isinstance(done, list):
        done = []
    working = {str(item.get("id") or item.get("mark") or "") for item in kept}
    busy = {str(item.get("chart") or "") for item in _tags(cfg, symbol)}
    busy.update(str(item.get("chart") or "") for item in kept)
    row = None
    for candidate in rows:
        chart = str(candidate.get("chart") or "")
        if chart not in allowed:
            continue
        same_way = any(
            str(item.get("side") or "").startswith(str(candidate.get("side") or ""))
            for item in list(positions) + list(kept)
            if str(candidate.get("side") or "") in {"BUY", "SELL"}
        )
        if same_way:
            continue
        if symbol == "BTCUSD" and chart == "UNFINISHED" and not candidate.get("tradeable") and not candidate.get("chase_early"):
            continue
        eaten = chart == "ICEBERG" and str(candidate.get("ice_order") or "") == "market"
        if chart in LIMIT_ROWS and chart in busy:
            continue
        if chart in LIMIT_ROWS and not eaten and _price_left(symbol, str(candidate.get("side") or ""), signal_entry(candidate), candidate.get("risk_stop") or candidate.get("stop"), bid, ask, candidate.get("targets") or [candidate.get("target")]):
            continue
        if chart == "EXTREME" and not candidate.get("market_on") and _price_left(symbol, str(candidate.get("side") or ""), signal_entry(candidate), candidate.get("risk_stop") or candidate.get("stop"), bid, ask, candidate.get("targets") or [candidate.get("target")]):
            continue
        if chart in {"EXTREME", "UNFINISHED"} and ("UNFINISHED" if chart == "EXTREME" else "EXTREME") in busy:
            other_name = "UNFINISHED" if chart == "EXTREME" else "EXTREME"
            other = next((item for item in rows if str(item.get("chart") or "") == other_name), None)
            try:
                here = float(signal_entry(candidate) or 0)
                there = float(signal_entry(other) or 0) if isinstance(other, dict) else 0.0
                gap = abs(float(candidate.get("stop") or here) - here)
            except (TypeError, ValueError):
                here = there = gap = 0.0
            if here > 0 and there > 0 and str((other or {}).get("side") or "") == str(candidate.get("side") or "") and abs(here - there) <= max(gap, 1e-6):
                continue
        if not row_ok(candidate, min_stop):
            continue
        mark = mark_of(candidate)
        if mark in done or mark in working:
            continue
        row = candidate
        break
    if row is None:
        say(cfg, "Looking. No new " + label.lower() + " row.")
        return
    levels = _levels(row, symbol)
    if levels is None:
        return
    entry, stop, bank = levels
    side_name = str(row.get("side") or "")
    chart_name = str(row.get("chart") or "")
    chase = False
    chase_targets: list[float] = []
    if chase:
        first_px = first_target(row)
        next_px = further_target(row)
        if first_px is not None:
            chase_targets.append(float(first_px))
        if next_px is not None:
            chase_targets.append(float(next_px))
        kind, planned, why = gold_chase_plan(side_name, entry, stop, bid, ask, chase_targets)
        if kind is None:
            mark = mark_of(row)
            if why in {"through the stop", "the first target has printed"}:
                say(cfg, label + " " + chart_name.lower() + " missed. " + why.capitalize() + ".")
                done.append(mark)
                sent[symbol] = done[-40:]
            else:
                waits = cfg.setdefault("chase_wait", {})
                if waits.get(symbol) != mark:
                    waits[symbol] = mark
                    if why == "under 1.5R":
                        say(cfg, label + " " + chart_name.lower() + " is waiting. Neither target pays 1.5R from this price.")
                    else:
                        say(cfg, label + " " + chart_name.lower() + " is waiting. Price has not traded $0.50 toward the target.")
            return
    else:
        from zeus3.v19.signals_engine import either_pays, who_hitting

        flow = payload.get("flow") if isinstance(payload.get("flow"), dict) else {}
        book = dict(depth)
        book.setdefault("delta_5s", flow.get("delta_5s"))
        book.setdefault("delta_60s", flow.get("delta_60s"))
        hit = who_hitting(book)
        agrees = (side_name == "BUY" and hit == "BUYERS") or (side_name == "SELL" and hit == "SELLERS")
        targets: list[float] = []
        for raw in list(row.get("targets") or []) + [row.get("target"), bank]:
            try:
                price = float(raw)
            except (TypeError, ValueError):
                continue
            if price > 0 and price not in targets:
                targets.append(price)
        try:
            live = float(ask if side_name == "BUY" else bid)
            pays = either_pays(side_name, live, float(stop), targets)
        except (TypeError, ValueError):
            pays = False
        eaten = chart_name == "ICEBERG" and str(row.get("ice_order") or "") == "market"
        if chart_name == "EXTREME" and row.get("market_on") and agrees and pays:
            kind = "MARKET_BUY" if side_name == "BUY" else "MARKET_SELL"
            planned = None
        elif eaten:
            if not (agrees and pays):
                say(cfg, label + " iceberg was eaten. The market stays off until who is hitting agrees and 1.5R is still there.")
                return
            kind = "MARKET_BUY" if side_name == "BUY" else "MARKET_SELL"
            planned = None
        elif chart_name in LIMIT_ROWS or chart_name == "EXTREME":
            kind = "BUY_LIMIT" if side_name == "BUY" else "SELL_LIMIT" if side_name == "SELL" else None
            planned = float(entry) if kind else None
        else:
            kind, planned = order_plan(side_name, entry, stop, bid, ask)
        why = ""
    if kind is None:
        say(cfg, label + " is already through the stop. Nothing sent.")
        return
    if chase and chart_name == "UNFINISHED":
        target_out = further_target(row) or first_target(row) or bank
    elif chase and chart_name == "RESPONSIVE":
        target_out = first_target(row) or bank
    elif chase:
        target_out = first_target(row) or bank
    else:
        target_out = bank
    try:
        result = link.send(
            symbol,
            str(payload.get("broker") or symbol),
            kind,
            planned,
            stop,
            target_out,
            risk,
            entry,
            chase=chase,
            targets=chase_targets if chase else None,
        )
    except Exception as exc:
        text = str(exc)
        if chase and ("through the stop" in text or "first target has printed" in text):
            say(cfg, label + " " + chart_name.lower() + " missed. " + text)
            mark = mark_of(row)
            done.append(mark)
            sent[symbol] = done[-40:]
            return
        say(cfg, label + " was not sent. " + text)
        return
    blockers = []
    if isinstance(result, dict):
        blockers = [str(item) for item in (result.get("blockers") or []) if item]
    if blockers:
        say(cfg, label + " blocked. " + " · ".join(blockers))
        return
    mark = mark_of(row)
    done.append(mark)
    sent[symbol] = done[-40:]
    ticket = _ticket(result)
    first_px = float(first_target(row) or entry)
    further_px = further_target(row)
    if ticket and planned is not None:
        _pending(cfg, symbol).append({
            "id": mark,
            "mark": mark,
            "ticket": ticket,
            "side": str(row.get("side")),
            "chart": str(row.get("chart")),
            "entry": planned,
            "stop": stop,
            "target": target_out,
            "first": first_px,
            "further": further_px,
            "wick_half": bool(row.get("wick_half")),
        })
    if ticket and planned is None:
        _tags(cfg, symbol).append({
            "ticket": ticket,
            "side": str(row.get("side")),
            "chart": str(row.get("chart")),
            "first": first_px,
            "further": further_px,
            "remainder": False,
            "wick_half": bool(row.get("wick_half")),
            "green": False,
            "peak": 0.0,
        })
    word = "STOP" if "STOP" in str(kind) else ("LIMIT" if planned is not None else "MARKET")
    shown = float(planned) if planned is not None else float(entry)
    say(cfg, word + " " + label + " " + str(row.get("side")) + " " + str(row.get("chart")) + " at " + format(shown, ".2f") + " risk " + risk_label)
    try:
        from zeus3.v19.signals_engine import note_placed, stop_kind_of, who_hitting

        flow = payload.get("flow") if isinstance(payload.get("flow"), dict) else {}
        both = [first_px]
        if further_px:
            both.append(float(further_px))
        note_placed({
            "who": "machine",
            "symbol": symbol,
            "chart": row.get("chart"),
            "side": row.get("side"),
            "reason": row.get("reason"),
            "entry": entry,
            "stop": stop,
            "target": both[0] if both else bank,
            "targets": both,
            "ticket": ticket,
            "order": word,
            "switch": chart_name,
            "stop_kind": stop_kind_of(symbol, str(row.get("chart") or chart_name), entry, stop),
            "hit": who_hitting(flow),
            "delta_5s": flow.get("delta_5s"),
            "delta_60s": flow.get("delta_60s"),
            "r": row.get("r"),
            "note": "ZEUS PRIVATE",
            "owner": "private",
            "original_stop": stop,
            "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        })
    except Exception as exc:
        say(cfg, label + " order is on. " + str(exc))


def _cancel_working(link: Any, cfg: dict[str, Any], symbols: list[str]) -> None:
    """The daily kill pulls working limits. An open ticket is not in this list."""
    for symbol in symbols:
        kept = []
        for item in list(_pending(cfg, symbol)):
            try:
                ticket = int(item.get("ticket") or 0)
            except (TypeError, ValueError):
                ticket = 0
            if ticket <= 0:
                continue
            try:
                removed = link.cancel(ticket)
            except Exception:
                removed = False
            if removed:
                say(cfg, SPECS[symbol][0] + " limit cancelled. The daily loss is hit.")
            else:
                kept.append(item)
        cfg.setdefault("pending", {})[symbol] = kept


def _pass(host: Any, cfg: dict[str, Any]) -> None:
    bound = _bound(host) if host is not None else _bound(None)
    if bound.get("login") and not _same_pin(cfg.get("challenge_login"), bound):
        cfg["private_login"] = {
            "login": bound.get("login"),
            "server": str(bound.get("server") or ""),
            "terminal_path": str(bound.get("terminal_path") or ""),
            "folder": str(bound.get("folder") or ""),
        }
    route, link, bound = _book(host, cfg)
    if route == "block" or link is None:
        say(cfg, private_block(cfg, bound) or "Private is not on a personal login.")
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
    equity = float(account.get("equity") or balance)
    if balance <= 0:
        say(cfg, "No broker balance yet.")
        return
    risk, risk_label = risk_stake(cfg, balance)
    if risk <= 0:
        say(cfg, "Risk is not set.")
        return
    symbols = [name for name in (cfg.get("symbols") or []) if name in SPECS]
    killed = daily_loss_note(cfg, equity)
    if killed:
        say(cfg, killed)
        _cancel_working(link, cfg, symbols)
    if not symbols:
        say(cfg, "No symbol is selected.")
        return
    for symbol in symbols:
        _one(host, link, cfg, symbol, risk, risk_label, send=not killed)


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
        if host is not None:
            try:
                from zeus3.v19.gold_bot import note_error, pass_all

                pass_all(host)
            except Exception as exc:
                try:
                    note_error(str(exc))
                except Exception:
                    pass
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
    risk, risk_label = risk_stake(cfg, balance if balance > 0 else float(cfg.get("base_balance") or 0) or 1.0)
    one_loss = balance * risk / 100.0 if balance and risk else 0
    positions = []
    if link is not None:
        try:
            for symbol in cfg["symbols"]:
                for row in link.positions(symbol):
                    row["name"] = SPECS[symbol][0]
                    positions.append(row)
                for item in (cfg.get("pending") or {}).get(symbol) or []:
                    positions.append({
                        "name": SPECS[symbol][0],
                        "symbol": symbol,
                        "side": str(item.get("side") or "") + " LIMIT",
                        "volume": "working",
                        "profit": "placed",
                        "protected": False,
                    })
        except Exception as exc:
            route_error = route_error or str(exc)
    challenge = challenge_decision(cfg, bound)
    return {
        "ok": True,
        "armed": cfg["armed"],
        "risk_pct": float(cfg.get("risk_pct") or 0),
        "risk_unit": cfg.get("risk_unit") or "pct",
        "risk_usd": float(cfg.get("risk_usd") or 0),
        "compound": bool(cfg.get("compound")),
        "risk_label": risk_label,
        "news": bool(cfg.get("news")),
        "responsive": bool(cfg.get("responsive")),
        "max_open": cfg["max_open"],
        "daily_loss_pct": float(cfg.get("daily_loss_pct") or 0),
        "max_loss_usd": float(cfg.get("max_loss_usd") or 0),
        "day_equity": cfg.get("day_equity"),
        "day_killed": bool(cfg.get("day_killed")),
        "symbols": cfg["symbols"],
        "symbol_rows": cfg.get("symbol_rows") or {},
        "pick_rows": list(PICK_ROWS),
        "pick_by_symbol": {key: list(rows_for(key)) for key in SPECS},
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
        "one_loss": one_loss,
        "positions": positions,
        "can_add": len(positions) < int(cfg["max_open"]) * max(1, len(cfg["symbols"])),
        "log": list(cfg.get("log") or [])[-12:],
    }


def render_page() -> str:
    return r"""<!doctype html><html><head><meta charset="utf-8"><title>ZEUS Private</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:8px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800;border:1px solid #34506a;border-radius:6px;padding:6px 10px}
a.here{border-color:var(--good);color:var(--good)}
.brand{font-weight:900;letter-spacing:.14em;border:0;padding:0;margin-right:6px;color:var(--text)}
h1{font-size:16px;margin:0;letter-spacing:.08em}
main{display:grid;grid-template-columns:380px 1fr;gap:12px;padding:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;margin-bottom:12px}
label{display:block;color:var(--muted);font-size:12px;margin:10px 0 4px}
input,button{background:#10202e;color:var(--text);border:1px solid #34506a;border-radius:6px;padding:8px 10px;font-weight:700}
button.on{border-color:var(--good);color:var(--good)}
.pair{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:6px 0;border-top:1px solid #1a2c3c}
.pair b{min-width:72px}
.rows{display:flex;flex-wrap:wrap;gap:8px;font-size:11px}
.risks{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.risks button{font-size:12px}
.muted{color:var(--muted)} .good{color:var(--good)}
#log{font:12px Consolas,monospace;white-space:pre-wrap}
table{width:100%;border-collapse:collapse;font:12px Consolas,monospace}
td{padding:6px;border-top:1px solid #1a2c3c}
</style></head><body>
<header>
  <span class="brand">ZEUS</span>
  <a id="tabprivate" class="here" href="/v19/private">Private</a>
  <a href="/v19/signals">Desk</a>
  <a href="/v19/gold">Gold</a>
  <a href="/v19/ftmo">FTMO</a>
  <span class="muted" id="arm">OFF</span>
</header>
<main>
  <section>
    <div class="card" id="privatecard">
      <button id="armbtn" onclick="arm()">PRIVATE OFF</button>
      <button id="vpsbtn" onclick="toggleVps()">VPS OFF</button>
      <p class="muted" id="sierra">VPS is off. Turn it on only on the computer that stays on with Sierra.</p>
      <p class="muted">Each symbol has its own switches. Gold unfinished on does not turn Bitcoin unfinished on. The seven autos are Unfinished, Sweep, Pullback, Extreme, Iceberg, Scalp, and Responsive. Off sends nothing on that symbol. A row that says it is not a trade is not sent. One working order: the old ticket has to cancel before a new one is sent, and if the cancel fails nothing new is sent. The stop is the further of the minimum and the candle next to the entry. Gold's $2 is that minimum, not the stop. The stop is not pulled back inside the wick. The first target or the second must still pay 1.5R from that stop, or there is no order. The third target is not used. A scalp whose stop is wider than its band is not a scalp. Unfinished is one limit while price is at the high or low. If that line moves, the old limit is cancelled and the new one is placed with the stop moved. A limit is not sent once price has left. Pullback is one limit with the trend. A rising day buys the low and does not sell it. A falling day sells the high. A balance day is not a pullback. No market and no chase. Extreme is one order. Its market stays off until who is hitting agrees and 1.5R is still there from the live price. Iceberg is one limit while the iceberg is there, and one market when it is eaten, only if who is hitting agrees and 1.5R remains. Responsive is one limit. A trend day keeps that fade off. The 5-second and 60-second clocks are written down. They do not decide. Who is hitting does. The page you are looking at owns that symbol for a few seconds so this book does not send a second ticket. Interday is still the gold row that can take the market after price has traded $0.50 toward the target, and only while 1.5R remains.</p>
      <label>TERMINALS</label>
      <div id="terms" class="muted">Looking for MetaTrader.</div>
      <label>SYMBOLS. TICK THE ROW THAT SYMBOL MAY TRADE.</label>
      <div id="pairs"></div>
      <label><input id="news" type="checkbox"> Do not trade high impact news. No new order from 30 minutes before until 2 hours after. Starts off.</label>
      <input id="vps" type="checkbox" hidden>
      <label>RISK</label>
      <div class="risks">
        <button type="button" id="unitPct" onclick="setUnit('pct')">PERCENT</button>
        <button type="button" id="unitUsd" onclick="setUnit('usd')">FIXED $</button>
        <button type="button" id="unitCompound" onclick="setCompound()">COMPOUND</button>
      </div>
      <input id="risk" value="1">
      <div class="risks">
        <button type="button" onclick="setRisk(0.5)">0.5%</button>
        <button type="button" onclick="setRisk(1)">1%</button>
        <button type="button" onclick="setRisk(2)">2%</button>
        <button type="button" onclick="setRisk(3)">3%</button>
        <button type="button" onclick="setRisk(5)">5%</button>
        <button type="button" onclick="setRisk(7)">7%</button>
        <button type="button" onclick="setRisk(50)">$50</button>
        <button type="button" onclick="setRisk(100)">$100</button>
      </div>
      <label>MAX OPEN LOTS, PER SYMBOL</label>
      <input id="max" value="7">
      <label>DAILY LOSS KILL, PERCENT OF THE DAY OPEN. 0 IS OFF. OPEN TICKETS STAY.</label>
      <input id="daily" value="3">
      <label>DAILY LOSS KILL, DOLLARS FROM THE DAY OPEN. 0 IS OFF. EITHER ONE STOPS NEW ORDERS.</label>
      <input id="dailyusd" value="0">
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
function money(n){return n==null?"—":Number(n).toLocaleString(undefined,{maximumFractionDigits:0})}
function folderOf(path){const bits=String(path||"").replaceAll("\\","/").split("/").filter(Boolean);return bits.length>1?bits[bits.length-2]:(bits[0]||"")}
function sameLogin(a,b){return !!(a&&b&&String(a.login)===String(b.login)&&String(a.server||"")===String(b.server||""))}
function setRisk(n){
  state=state||{};
  document.getElementById("risk").value=n;
  state.risk_unit=n>=50?"usd":"pct";
  state.compound=false;
  save(state.armed);
}
function applyUnit(unit){
  state=state||{};
  const box=document.getElementById("risk");
  const compound=unit==="compound";
  const next=unit==="usd"?"usd":"pct";
  if(next==="usd" && state.risk_unit!=="usd") box.value=state.risk_usd>0?state.risk_usd:100;
  if(next!=="usd" && state.risk_unit==="usd") box.value=state.risk_pct>0?state.risk_pct:1;
  state.risk_unit=next;
  state.compound=compound;
  save(state.armed);
}
function setUnit(unit){ applyUnit(unit); }
function setCompound(){ applyUnit("compound"); }
function formBody(armed){
  const unit=(state&&state.risk_unit)==="usd"?"usd":"pct";
  const box=Number(document.getElementById("risk").value);
  const symbol_rows={};
  document.querySelectorAll("[data-row]:checked").forEach(x=>{
    const symbol=x.dataset.symbol;
    (symbol_rows[symbol]=symbol_rows[symbol]||[]).push(x.dataset.row);
  });
  return {
    armed: armed==null?!!(state&&state.armed):armed,
    symbols:Object.keys(symbol_rows),
    symbol_rows:symbol_rows,
    news: document.getElementById("news").checked,
    responsive: (symbol_rows.XAUUSD||[]).indexOf("RESPONSIVE")>=0,
    vps: document.getElementById("vps").checked,
    risk_unit: unit,
    compound: unit==="pct" && !!(state&&state.compound),
    risk_pct: unit==="pct"?box:Number(state&&state.risk_pct||1),
    risk_usd: unit==="usd"?box:Number(state&&state.risk_usd||0),
    max_open: Number(document.getElementById("max").value),
    daily_loss_pct: Number(document.getElementById("daily").value),
    max_loss_usd: Number(document.getElementById("dailyusd").value)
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
  const want=(state.choices||[]).map(p=>((((state.pick_by_symbol||{})[p.symbol])||state.pick_rows||[]).join(","))).join("|");
  if(document.getElementById("pairs").dataset.rows!==want){
    document.getElementById("pairs").dataset.rows=want;
    const names={RESPONSIVE:"Responsive",PUSH:"Push",LEAVE:"Leave",EXTREME:"Extreme",UNFINISHED:"Unfinished",INTERDAY:"Interday",INTRADAY:"Intraday",SWEEP:"Sweep",PULLBACK:"Pullback",ICEBERG:"Iceberg",SCALP:"Scalp"};
    document.getElementById("pairs").innerHTML=(state.choices||[]).map(p=>{
      const on=new Set(((state.symbol_rows||{})[p.symbol])||[]);
      const rows=((state.pick_by_symbol||{})[p.symbol])||state.pick_rows||[];
      const boxes=rows.map(row=>`<label><input type="checkbox" data-symbol="${p.symbol}" data-row="${row}" ${on.has(row)?"checked":""}> ${names[row]||row}</label>`).join("");
      return `<div class="pair"><b>${p.label}</b><span class="rows">${boxes}</span></div>`;
    }).join("");
  }
  if(document.activeElement!==document.getElementById("risk") && document.activeElement!==document.getElementById("max") && document.activeElement!==document.getElementById("daily") && document.activeElement!==document.getElementById("dailyusd")){
    const usd=state.risk_unit==="usd";
    document.getElementById("risk").value=usd?state.risk_usd:state.risk_pct;
    document.getElementById("max").value=state.max_open;
    document.getElementById("daily").value=state.daily_loss_pct;
    document.getElementById("dailyusd").value=state.max_loss_usd||0;
    document.getElementById("news").checked=!!state.news;
    document.getElementById("vps").checked=!!state.vps;
  }
  document.getElementById("arm").textContent=state.armed?"ON":"OFF";
  document.getElementById("arm").className=state.armed?"good":"muted";
  document.getElementById("unitPct").className=state.risk_unit!=="usd"&&!state.compound?"on":"";
  document.getElementById("unitUsd").className=state.risk_unit==="usd"?"on":"";
  document.getElementById("unitCompound").className=state.compound?"on":"";
  const acct=state.account||{};
  const clock="Every ticked symbol trades when its market is open.";
  const news=state.news?" High-impact news is blocked from 30 minutes before until 2 hours after.":" High-impact news is allowed.";
  const who=acct.login?acct.login+" @ "+(acct.server||""):"no personal login";
  const chal=state.challenge_risk||{};
  const chalText=chal.unit==="pct"?chal.risk+"% of the challenge account":"$"+money(chal.risk)+" on the challenge account, max $"+money(chal.max_risk);
  const both=!state.challenge_login?"Mark the FTMO login as Challenge if it should run beside this book.":(state.challenge_clear?"Challenge auto can run in this window. Private uses the other terminal.":"Use the challenge login in this window if you want both. Private will not send on it.");
  const err=state.route_error?(" "+state.route_error):"";
  const kill=state.day_killed?" Daily loss is hit. New orders are stopped.":"";
  document.getElementById("money").textContent=who+" · personal balance "+money(acct.balance)+" · one loss "+money(state.one_loss)+" · "+(state.risk_label||"risk not set")+kill+" · daily kill "+state.daily_loss_pct+"% or $"+(state.max_loss_usd||0)+" · challenge risk "+chalText+" · "+both+err+" · "+clock+news;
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
window.addEventListener("hashchange", refresh);
refresh();
setInterval(refresh, 3000);
</script></body></html>"""


def _live_balance(host: Any, cfg: dict[str, Any]) -> float:
    route, link, bound = _book(host, cfg)
    if link is None:
        return float(bound.get("balance") or 0)
    return float(link.account().get("balance") or 0)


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
        incoming = body.get("symbol_rows") if isinstance(body.get("symbol_rows"), dict) else {}
        clean_rows = {}
        for symbol in SPECS:
            picked = incoming.get(symbol) or []
            if isinstance(picked, str):
                picked = [picked]
            clean_rows[symbol] = [str(name).upper() for name in picked if str(name).upper() in rows_for(symbol)]
        cfg["symbol_rows"] = clean_rows
        cfg["symbols"] = [symbol for symbol, rows in clean_rows.items() if rows]
        cfg["responsive"] = "RESPONSIVE" in clean_rows.get("XAUUSD", [])
        cfg["hours"] = bool(body.get("hours"))
        cfg["news"] = bool(body.get("news"))
        was_vps = bool(cfg.get("vps"))
        cfg["vps"] = bool(body.get("vps"))
        if cfg["vps"] != was_vps:
            say(cfg, "VPS is " + ("on. Sierra must stay open on this machine." if cfg["vps"] else "off."))
        try:
            cfg["risk_pct"] = float(body.get("risk_pct") or 0)
            cfg["risk_usd"] = float(body.get("risk_usd") or 0)
            cfg["max_open"] = max(1, int(body.get("max_open") or 2))
            previous_kill = float(cfg.get("daily_loss_pct") or 0)
            previous_usd = float(cfg.get("max_loss_usd") or 0)
            cfg["daily_loss_pct"] = float(body.get("daily_loss_pct") if body.get("daily_loss_pct") is not None else 3)
            cfg["max_loss_usd"] = float(body.get("max_loss_usd") if body.get("max_loss_usd") is not None else 0)
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "message": "risk must be a number"}, status=400)
        if cfg["daily_loss_pct"] < 0 or cfg["daily_loss_pct"] > 100:
            return web.json_response({"ok": False, "message": "the daily loss has to be from 0 to 100"}, status=400)
        if cfg["max_loss_usd"] < 0:
            return web.json_response({"ok": False, "message": "the dollar daily loss has to be zero or more"}, status=400)
        if cfg["daily_loss_pct"] != previous_kill or cfg["max_loss_usd"] != previous_usd or (cfg["daily_loss_pct"] <= 0 and cfg["max_loss_usd"] <= 0):
            cfg["day_killed"] = False
        unit = str(body.get("risk_unit") or "pct")
        cfg["risk_unit"] = unit if unit in {"pct", "usd"} else "pct"
        cfg["compound"] = bool(body.get("compound")) and cfg["risk_unit"] == "pct"
        if cfg["risk_unit"] == "usd" and cfg["risk_usd"] <= 0:
            return web.json_response({"ok": False, "message": "the fixed amount has to be above zero"}, status=400)
        if cfg["risk_pct"] < 0:
            return web.json_response({"ok": False, "message": "risk must be a number"}, status=400)
        if cfg["risk_unit"] == "pct" and not cfg["compound"]:
            try:
                account = _live_balance(host, cfg)
            except Exception:
                account = 0.0
            if account > 0:
                cfg["base_balance"] = account
        say(cfg, "Saved. Private is " + ("on." if cfg["armed"] else "off."))
        store_config(cfg)
    return web.json_response(view(host))
