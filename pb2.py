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


def _protect(host: Any, cfg: dict[str, Any], symbol: str, positions: list[dict[str, Any]]) -> None:
    from zeus3.v19.signals_page import _broker_quote, _ticket_by_volume

    protect_at = float(SPECS[symbol][2])
    bid, ask = _broker_quote(host, symbol)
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
        result = _ticket_by_volume(host, int(row.get("ticket") or 0), "BREAK_EVEN", None, None, None)
        management = result.get("management") if isinstance(result, dict) else {}
        if isinstance(management, dict) and management.get("ok"):
            row["protected"] = True
            say(cfg, SPECS[symbol][0] + " stop moved to the entry.")
        else:
            why = ""
            if isinstance(management, dict):
                why = str(management.get("reason") or "")
            say(cfg, "Could not protect " + SPECS[symbol][0] + ". " + why)


def _sweep(host: Any, cfg: dict[str, Any], symbol: str, rows: list[dict[str, Any]], min_stop: float) -> list[dict[str, Any]]:
    """A resting limit is cancelled once its row is no longer valid."""
    from zeus3.v19.signals_page import _execution_mt5

    kept = []
    mt5 = _execution_mt5(host)
    for item in list(_pending(cfg, symbol)):
        try:
            ticket = int(item.get("ticket") or 0)
        except (TypeError, ValueError):
            ticket = 0
        if ticket <= 0:
            continue
        alive = None
        if mt5 is not None:
            try:
                found = mt5.orders_get(ticket=ticket)
                alive = bool(found)
            except Exception:
                alive = None
        if alive is False:
            continue
        if not _still_valid(rows, str(item.get("mark") or ""), min_stop):
            if _cancel_pending(host, ticket):
                say(cfg, SPECS[symbol][0] + " limit cancelled. The row is no longer valid.")
                continue
        kept.append(item)
    cfg.setdefault("pending", {})[symbol] = kept
    return kept


def _one(host: Any, cfg: dict[str, Any], symbol: str, risk: float) -> None:
    from zeus3.contracts.market_data import Timeframe
    from zeus3.v19.signals_page import _payload

    label, min_stop, _protect_at = SPECS[symbol]
    positions = _book_positions(host, symbol)
    _protect(host, cfg, symbol, positions)
    positions = _book_positions(host, symbol)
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
    if _sweep(host, cfg, symbol, rows, min_stop):
        say(cfg, label + " limit is working. No second order until it fills or the row is cancelled.")
        return
    from zeus3.v19.signals_page import _broker_quote

    bid, ask = _broker_quote(host, symbol)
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
        result = host.runtime.execute_owner_order_clean(
            symbol=str(payload.get("broker") or symbol),
            timeframe=Timeframe.M1,
            order_type=kind,
            requested_entry=planned,
            stop=float(row.get("risk_stop") or row.get("stop")),
            targets=(bank,),
            target_specs=(),
            requested_risk_pct=risk,
            horizon_lane="INTRADAY",
            owner_note="ZEUS PRIVATE " + label + " " + str(row.get("chart") or ""),
            private_account=True,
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
    bound = _bound(host)
    blocked = private_block(cfg, bound)
    if blocked:
        say(cfg, blocked)
        return
    balance = float(bound.get("balance") or 0)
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
            _protect(host, cfg, symbol, _book_positions(host, symbol))
            continue
        _one(host, cfg, symbol, risk)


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


