from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import multiprocessing as mp
import os
from threading import RLock
from typing import Any
from uuid import uuid4

from zeus3.broker.mt5_adapter import DirectMetaTrader5Adapter
from zeus3.broker.mt5_worker import MT5ReadWorker
from zeus3.contracts.broker import (
    BrokerAccountSnapshot,
    BrokerPendingOrderSnapshot,
    BrokerPositionSnapshot,
    BrokerQuote,
    BrokerSymbolCatalogEntry,
    BrokerSymbolSpec,
)
from zeus3.contracts.market_data import Timeframe


class MT5WorkerProcessError(RuntimeError):
    pass


class MT5WorkerTimeout(MT5WorkerProcessError):
    pass


@dataclass(frozen=True)
class MT5WorkerConfig:
    profile_id: str
    terminal_path: str | None = None
    portable: bool = False
    initialize_timeout_ms: int = 60_000
    expected_login: int | None = None
    expected_server: str | None = None
    expected_company: str | None = None

    def __post_init__(self) -> None:
        if not self.profile_id.strip():
            raise ValueError("profile_id is required")
        if self.expected_login is not None and int(self.expected_login) <= 0:
            raise ValueError("expected_login must be positive")
        if int(self.initialize_timeout_ms) < 1_000 or int(self.initialize_timeout_ms) > 300_000:
            raise ValueError("initialize_timeout_ms must be between 1000 and 300000")


def verify_account_identity(account: BrokerAccountSnapshot, config: MT5WorkerConfig) -> None:
    if config.expected_login is not None and int(account.login) != int(config.expected_login):
        raise MT5WorkerProcessError(
            f"MT5 login mismatch for {config.profile_id}: expected {config.expected_login}, got {account.login}"
        )
    if config.expected_server is not None and account.server != config.expected_server:
        raise MT5WorkerProcessError(
            f"MT5 server mismatch for {config.profile_id}: expected {config.expected_server!r}, got {account.server!r}"
        )
    if config.expected_company is not None and account.company != config.expected_company:
        raise MT5WorkerProcessError(
            f"MT5 company mismatch for {config.profile_id}: expected {config.expected_company!r}, got {account.company!r}"
        )


def dispatch_read_request(worker: MT5ReadWorker, op: str, payload: dict[str, Any]) -> Any:
    if op == "health":
        health = dict(worker.health())
        health["pid"] = os.getpid()
        health["read_only"] = True
        return health
    if op == "account_snapshot":
        return worker.account_snapshot()
    if op == "positions_snapshot":
        return worker.positions_snapshot()
    if op == "orders_snapshot":
        return worker.orders_snapshot()
    if op == "symbol_catalog":
        return worker.symbol_catalog()
    if op == "symbol_catalog_entries":
        return worker.symbol_catalog_entries()
    if op == "symbol_spec":
        return worker.symbol_spec(str(payload["broker_symbol"]))
    if op == "quote":
        return worker.quote(str(payload["broker_symbol"]))
    if op == "bars":
        return worker.bars(
            str(payload["broker_symbol"]),
            Timeframe(str(payload["timeframe"])),
            count=int(payload["count"]),
        )
    if op == "bars_range":
        start = datetime.fromisoformat(str(payload["start_utc"]).replace("Z", "+00:00"))
        end = datetime.fromisoformat(str(payload["end_utc"]).replace("Z", "+00:00"))
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("bars_range timestamps must be timezone-aware")
        return worker.bars_range(
            str(payload["broker_symbol"]),
            Timeframe(str(payload["timeframe"])),
            start_utc=start.astimezone(timezone.utc),
            end_utc=end.astimezone(timezone.utc),
        )
    if op == "order_send":
        return _send_on_connected_terminal(worker, dict(payload.get("request") or {}))
    if op == "place_order":
        return _place_on_connected_terminal(worker, payload)
    raise ValueError(f"unsupported read-worker operation: {op}")


def _send_on_connected_terminal(worker: MT5ReadWorker, request: dict[str, Any]) -> dict[str, Any]:
    """Send on the terminal that already has the prices. A second link is refused by MetaTrader."""
    mt5 = worker._ready()
    symbol = str(request.get("symbol") or "")
    info = mt5.symbol_info(symbol) if symbol else None
    if symbol and info is None:
        raise RuntimeError(symbol + " is not on this terminal.")
    if symbol:
        try:
            mt5.symbol_select(symbol, True)
        except Exception:
            pass
        digits = int(getattr(info, "digits", 2) or 2)
        point = float(getattr(info, "point", 0) or 0)
        for key in ("price", "sl", "tp"):
            if request.get(key) not in {None, ""}:
                request[key] = round(float(request[key]), digits)
        if float(request.get("tp") or 0) <= 0:
            request.pop("tp", None)
        if float(request.get("sl") or 0) <= 0:
            request.pop("sl", None)
        tick = mt5.symbol_info_tick(symbol)
        if tick is not None and point > 0 and "deviation" in request:
            spread = abs(float(getattr(tick, "ask", 0) or 0) - float(getattr(tick, "bid", 0) or 0))
            request["deviation"] = max(int(request.get("deviation") or 0), int(spread / point * 3), 100)
    invalid_fill = int(getattr(mt5, "TRADE_RETCODE_INVALID_FILL", 10030))
    invalid_request = int(getattr(mt5, "TRADE_RETCODE_INVALID", 10013))
    done = {
        int(getattr(mt5, "TRADE_RETCODE_DONE", 10009)),
        int(getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010)),
        int(getattr(mt5, "TRADE_RETCODE_PLACED", 10008)),
    }
    deal = int(request.get("action") or 0) == int(getattr(mt5, "TRADE_ACTION_DEAL", 1))
    modes: list[int | None] = [None]
    if deal:
        fok = int(getattr(mt5, "ORDER_FILLING_FOK", 0))
        ioc = int(getattr(mt5, "ORDER_FILLING_IOC", 1))
        ret = int(getattr(mt5, "ORDER_FILLING_RETURN", 2))
        flags = int(getattr(info, "filling_mode", 0) or 0) if info is not None else 0
        execution = int(getattr(info, "trade_exemode", -1) or -1) if info is not None else -1
        market = int(getattr(mt5, "SYMBOL_TRADE_EXECUTION_MARKET", -99991))
        if execution == market:
            modes = []
            if flags & int(getattr(mt5, "SYMBOL_FILLING_IOC", 2)):
                modes.append(ioc)
            if flags & int(getattr(mt5, "SYMBOL_FILLING_FOK", 1)):
                modes.append(fok)
            modes.extend([ioc, fok])
        else:
            modes = [ret, ioc, fok]
        unique: list[int | None] = []
        for mode in modes:
            if mode not in unique:
                unique.append(mode)
        modes = unique or [ioc, fok, ret]
    last = None
    for mode in modes:
        trial = dict(request)
        if mode is not None:
            trial["type_filling"] = int(mode)
        last = mt5.order_send(trial)
        if last is None:
            continue
        code = int(getattr(last, "retcode", -1))
        if code in done or code not in {invalid_fill, invalid_request}:
            break
    if last is None:
        raise RuntimeError("The broker did not answer. " + str(mt5.last_error()))
    return {
        "retcode": int(getattr(last, "retcode", -1)),
        "comment": str(getattr(last, "comment", "") or ""),
        "order": int(getattr(last, "order", 0) or 0),
        "deal": int(getattr(last, "deal", 0) or 0),
        "volume": float(getattr(last, "volume", 0) or request.get("volume") or 0),
    }


def _place_on_connected_terminal(worker: MT5ReadWorker, payload: dict[str, Any]) -> dict[str, Any]:
    """A new order on the same link as the chart. The lot comes from that account."""
    mt5 = worker._ready()
    account = mt5.account_info()
    if account is None:
        raise RuntimeError("MT5 account_info failed: " + str(mt5.last_error()))
    symbol = str(payload.get("symbol") or "")
    info = mt5.symbol_info(symbol)
    if info is None:
        raise RuntimeError(symbol + " is not on this terminal.")
    try:
        mt5.symbol_select(symbol, True)
    except Exception:
        pass
    side = "BUY" if "BUY" in str(payload.get("order_type") or "").upper() else "SELL"
    raw_kind = str(payload.get("order_type") or "").upper()
    stop_entry = "STOP" in raw_kind and "LIMIT" not in raw_kind
    if stop_entry and not payload.get("gold_chase"):
        raise RuntimeError("A stop entry is not sent. Nothing was sent.")
    kind = "STOP" if stop_entry else ("LIMIT" if "LIMIT" in raw_kind else "MARKET")
    stop = float(payload.get("stop") or 0)
    if stop <= 0:
        raise RuntimeError("STOP LOSS REQUIRED")
    tick = mt5.symbol_info_tick(symbol)
    if tick is None:
        raise RuntimeError("No live price. Nothing was sent.")
    market = float(tick.ask if side == "BUY" else tick.bid)
    entry = market if kind == "MARKET" or payload.get("entry") in {None, ""} else float(payload.get("entry"))
    order_type = mt5.ORDER_TYPE_BUY if side == "BUY" else mt5.ORDER_TYPE_SELL
    loss = mt5.order_calc_profit(order_type, symbol, 1.0, float(entry), float(stop))
    if loss is None:
        raise RuntimeError("Could not size the order. Nothing was sent.")
    loss = abs(float(loss))
    equity = float(getattr(account, "equity", 0) or getattr(account, "balance", 0) or 0)
    risk_pct = float(payload.get("risk_pct") or 0)
    step = float(getattr(info, "volume_step", 0) or 0)
    minimum = float(getattr(info, "volume_min", 0) or 0)
    if loss <= 0 or equity <= 0 or risk_pct <= 0 or step <= 0:
        raise RuntimeError("Could not size the order. Nothing was sent.")
    count = int((equity * risk_pct / 100.0) / loss / step)
    volume = round(count * step, 8)
    if minimum > 0 and volume + 1e-12 < minimum:
        raise RuntimeError("The risk is below this terminal's minimum lot. Nothing was sent.")
    target = float(payload.get("target") or 0)
    if kind == "MARKET":
        request = {
            "action": int(getattr(mt5, "TRADE_ACTION_DEAL", 1)),
            "symbol": symbol,
            "volume": volume,
            "type": int(order_type),
            "price": market,
            "sl": float(stop),
            "tp": target,
            "deviation": 100,
            "magic": 22004021,
            "comment": "ZEUS",
            "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
        }
    else:
        if kind == "STOP":
            pending_name = "ORDER_TYPE_BUY_STOP" if side == "BUY" else "ORDER_TYPE_SELL_STOP"
            pending_default = 4 if side == "BUY" else 5
        else:
            pending_name = "ORDER_TYPE_BUY_LIMIT" if side == "BUY" else "ORDER_TYPE_SELL_LIMIT"
            pending_default = 2 if side == "BUY" else 3
        pending = int(getattr(mt5, pending_name, pending_default))
        request = {
            "action": int(getattr(mt5, "TRADE_ACTION_PENDING", 5)),
            "symbol": symbol,
            "volume": volume,
            "type": pending,
            "price": float(entry),
            "sl": float(stop),
            "tp": target,
            "magic": 22004021,
            "comment": "ZEUS",
            "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
            "type_filling": int(getattr(mt5, "ORDER_FILLING_RETURN", 2)),
        }
    sent = _send_on_connected_terminal(worker, request)
    # 10008 is a limit MetaTrader has placed. 10009 and 10010 are a market fill.
    ok = int(sent["retcode"]) in {10009, 10010, 10008}
    comment = sent["comment"] or ("The broker refused it (" + str(sent["retcode"]) + ").")
    return {
        "submitted": ok,
        "volume": volume,
        "broker_writes": 1 if ok else 0,
        "broker_result": {"comment": comment, "order_id": sent["order"]},
        "blockers": [] if ok else [comment],
    }


def _worker_main(connection: Any, config_payload: dict[str, Any]) -> None:
    config = MT5WorkerConfig(**config_payload)
    worker: MT5ReadWorker | None = None
    try:
        adapter = DirectMetaTrader5Adapter.create(
            terminal_path=config.terminal_path,
            portable=config.portable,
            initialize_timeout_ms=config.initialize_timeout_ms,
        )
        worker = MT5ReadWorker(profile_id=config.profile_id, adapter=adapter)
        account = worker.account_snapshot()
        verify_account_identity(account, config)
        connection.send(
            {
                "startup": True,
                "ok": True,
                "profile_id": config.profile_id,
                "account": account,
                "pid": os.getpid(),
            }
        )

        while True:
            request = connection.recv()
            request_id = str(request.get("request_id") or "")
            op = str(request.get("op") or "")
            payload = request.get("payload")
            payload = dict(payload) if isinstance(payload, dict) else {}

            if op == "shutdown":
                connection.send({"request_id": request_id, "ok": True, "result": {"stopped": True}})
                return

            try:
                result = dispatch_read_request(worker, op, payload)
                connection.send({"request_id": request_id, "ok": True, "result": result})
            except Exception as exc:
                connection.send(
                    {
                        "request_id": request_id,
                        "ok": False,
                        "error_type": type(exc).__name__,
                        "error": str(exc),
                    }
                )
    except Exception as exc:
        try:
            connection.send(
                {
                    "startup": True,
                    "ok": False,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
            )
        except Exception:
            pass
    finally:
        if worker is not None:
            try:
                worker.close()
            except Exception:
                pass
        try:
            connection.close()
        except Exception:
            pass


class SubprocessMT5ReadClient:
    """Owned subprocess client for one MT5 terminal/profile."""

    def __init__(
        self,
        config: MT5WorkerConfig,
        *,
        request_timeout_seconds: float = 3.0,
        startup_timeout_seconds: float | None = None,
        bar_request_timeout_seconds: float = 8.0,
        catalog_request_timeout_seconds: float = 8.0,
        mp_context: str = "spawn",
    ) -> None:
        self.config = config
        self.profile_id = config.profile_id
        self.request_timeout_seconds = max(0.1, float(request_timeout_seconds))
        minimum_startup = float(config.initialize_timeout_ms) / 1000.0 + 5.0
        self.startup_timeout_seconds = max(
            minimum_startup,
            float(startup_timeout_seconds) if startup_timeout_seconds is not None else minimum_startup,
        )
        self.bar_request_timeout_seconds = max(
            self.request_timeout_seconds,
            float(bar_request_timeout_seconds),
        )
        self.catalog_request_timeout_seconds = max(
            self.request_timeout_seconds,
            float(catalog_request_timeout_seconds),
        )
        self.mp_context = mp_context
        self._lock = RLock()
        self._connection: Any = None
        self._process: Any = None

    @property
    def pid(self) -> int | None:
        process = self._process
        return int(process.pid) if process is not None and process.pid else None

    def start(self) -> BrokerAccountSnapshot:
        with self._lock:
            if self._process is not None and self._process.is_alive():
                return self.account_snapshot()

            ctx = mp.get_context(self.mp_context)
            parent, child = ctx.Pipe(duplex=True)
            process = ctx.Process(
                target=_worker_main,
                args=(child, asdict(self.config)),
                name=f"ZEUS3-MT5-{self.profile_id}",
                daemon=True,
            )
            process.start()
            child.close()
            self._connection = parent
            self._process = process

            if not parent.poll(self.startup_timeout_seconds):
                self._terminate_owned()
                raise MT5WorkerTimeout(
                    f"MT5 worker startup timed out for profile {self.profile_id}"
                )
            startup = parent.recv()
            if not startup.get("ok"):
                error = f"{startup.get('error_type')}: {startup.get('error')}"
                self._terminate_owned()
                raise MT5WorkerProcessError(
                    f"MT5 worker failed startup for {self.profile_id}: {error}"
                )
            account = startup.get("account")
            if not isinstance(account, BrokerAccountSnapshot):
                self._terminate_owned()
                raise MT5WorkerProcessError("MT5 worker startup returned invalid account snapshot")
            return account

    def _terminate_owned(self) -> None:
        process = self._process
        connection = self._connection
        self._process = None
        self._connection = None
        try:
            if connection is not None:
                connection.close()
        except Exception:
            pass
        if process is not None and process.is_alive():
            process.terminate()
            process.join(timeout=1.0)

    def _request(
        self,
        op: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_seconds: float | None = None,
    ) -> Any:
        with self._lock:
            if self._process is None or not self._process.is_alive() or self._connection is None:
                self.start()
            assert self._connection is not None
            assert self._process is not None

            request_id = str(uuid4())
            self._connection.send(
                {
                    "request_id": request_id,
                    "op": op,
                    "payload": dict(payload or {}),
                }
            )
            timeout = (
                self.request_timeout_seconds
                if timeout_seconds is None
                else max(0.1, float(timeout_seconds))
            )
            if not self._connection.poll(timeout):
                # The worker may still complete this MT5 call later. Do not leave
                # an uncorrelated stale response in the Pipe for the next command.
                self._terminate_owned()
                raise MT5WorkerTimeout(
                    f"MT5 worker request timed out after {timeout:.2f}s: "
                    f"profile={self.profile_id} op={op}"
                )
            response = self._connection.recv()
            if str(response.get("request_id") or "") != request_id:
                raise MT5WorkerProcessError("MT5 worker response correlation mismatch")
            if not response.get("ok"):
                raise MT5WorkerProcessError(
                    f"{response.get('error_type')}: {response.get('error')}"
                )
            return response.get("result")

    def health(self) -> dict[str, Any]:
        return dict(self._request("health"))

    def account_snapshot(self) -> BrokerAccountSnapshot:
        result = self._request("account_snapshot")
        if not isinstance(result, BrokerAccountSnapshot):
            raise MT5WorkerProcessError("invalid account snapshot response")
        return result

    def positions_snapshot(self) -> tuple[BrokerPositionSnapshot, ...]:
        return tuple(self._request("positions_snapshot"))

    def orders_snapshot(self) -> tuple[BrokerPendingOrderSnapshot, ...]:
        return tuple(self._request("orders_snapshot"))

    def symbol_catalog(self) -> tuple[str, ...]:
        return tuple(
            str(x)
            for x in self._request(
                "symbol_catalog",
                timeout_seconds=self.catalog_request_timeout_seconds,
            )
        )

    def symbol_catalog_entries(self) -> tuple[BrokerSymbolCatalogEntry, ...]:
        result = self._request(
            "symbol_catalog_entries",
            timeout_seconds=self.catalog_request_timeout_seconds,
        )
        rows = tuple(result)
        if not all(isinstance(row, BrokerSymbolCatalogEntry) for row in rows):
            raise MT5WorkerProcessError("invalid symbol catalog metadata response")
        return rows

    def symbol_spec(self, broker_symbol: str) -> BrokerSymbolSpec:
        result = self._request(
            "symbol_spec",
            {"broker_symbol": broker_symbol},
            timeout_seconds=self.catalog_request_timeout_seconds,
        )
        if not isinstance(result, BrokerSymbolSpec):
            raise MT5WorkerProcessError("invalid symbol spec response")
        return result

    def quote(self, broker_symbol: str) -> BrokerQuote:
        result = self._request("quote", {"broker_symbol": broker_symbol})
        if not isinstance(result, BrokerQuote):
            raise MT5WorkerProcessError("invalid quote response")
        return result

    def bars(self, broker_symbol: str, timeframe: Timeframe, *, count: int) -> tuple[dict[str, Any], ...]:
        return tuple(
            dict(row)
            for row in self._request(
                "bars",
                {
                    "broker_symbol": broker_symbol,
                    "timeframe": timeframe.value,
                    "count": int(count),
                },
                timeout_seconds=self.bar_request_timeout_seconds,
            )
        )

    def bars_range(
        self,
        broker_symbol: str,
        timeframe: Timeframe,
        *,
        start_utc: datetime,
        end_utc: datetime,
    ) -> tuple[dict[str, Any], ...]:
        if start_utc.tzinfo is None or end_utc.tzinfo is None:
            raise ValueError("bars_range timestamps must be timezone-aware")
        return tuple(
            dict(row)
            for row in self._request(
                "bars_range",
                {
                    "broker_symbol": broker_symbol,
                    "timeframe": timeframe.value,
                    "start_utc": start_utc.astimezone(timezone.utc).isoformat(),
                    "end_utc": end_utc.astimezone(timezone.utc).isoformat(),
                },
                timeout_seconds=self.bar_request_timeout_seconds,
            )
        )

    def order_send(self, request: dict[str, Any]) -> dict[str, Any]:
        result = self._request("order_send", {"request": dict(request)}, timeout_seconds=8.0)
        if not isinstance(result, dict):
            raise MT5WorkerProcessError("invalid order response")
        return result

    def place_order(self, payload: dict[str, Any]) -> dict[str, Any]:
        result = self._request("place_order", dict(payload), timeout_seconds=8.0)
        if not isinstance(result, dict):
            raise MT5WorkerProcessError("invalid order response")
        return result

    def close(self) -> None:
        with self._lock:
            if self._process is None:
                return
            try:
                if self._process.is_alive() and self._connection is not None:
                    request_id = str(uuid4())
                    self._connection.send(
                        {"request_id": request_id, "op": "shutdown", "payload": {}}
                    )
                    if self._connection.poll(1.0):
                        self._connection.recv()
            except Exception:
                pass

            process = self._process
            connection = self._connection
            self._process = None
            self._connection = None

            try:
                if connection is not None:
                    connection.close()
            except Exception:
                pass

            if process is not None:
                process.join(timeout=2.0)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=1.0)

    def __enter__(self) -> "SubprocessMT5ReadClient":
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
