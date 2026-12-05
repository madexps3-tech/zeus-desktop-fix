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
        import inspect

        kwargs = {
            "symbol": broker or symbol,
            "timeframe": Timeframe.M1,
            "order_type": kind,
            "requested_entry": planned,
            "stop": float(stop),
            "targets": (float(target),),
            "target_specs": (),
            "requested_risk_pct": float(risk),
            "horizon_lane": "INTRADAY",
            "owner_note": "ZEUS PRIVATE " + symbol,
        }
        fn = self.host.runtime.execute_owner_order_clean
        try:
            if "private_account" in inspect.signature(fn).parameters:
                kwargs["private_account"] = True
        except (TypeError, ValueError):
            pass
        return fn(**kwargs)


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


