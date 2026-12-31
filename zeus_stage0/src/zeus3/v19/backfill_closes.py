"""Fill old CLOSED lines that have no price. A line that already has a price is left as it is.

Run it from the ZEUS folder, with the terminal logged in:

    runtime\\python\\python.exe -m zeus3.v19.backfill_closes
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable


def _has_price(row: dict[str, Any]) -> bool:
    price = row.get("price")
    if price in (None, ""):
        return False
    try:
        return float(price) > 0
    except (TypeError, ValueError):
        return False


def backfill_lines(lines: list[str], deals_for: Callable[[int], list[Any] | None]) -> list[str]:
    """Rewrite CLOSED lines whose price is null. deals_for returns None when that ticket could not be read."""
    from zeus3.v19.desk_rules import exit_from_deals

    out: list[str] = []
    for raw in lines:
        text = raw.strip()
        if not text:
            out.append(raw if raw.endswith("\n") else raw)
            continue
        try:
            row = json.loads(text)
        except json.JSONDecodeError:
            out.append(text)
            continue
        if not isinstance(row, dict) or row.get("event") != "CLOSED" or _has_price(row):
            out.append(text)
            continue
        try:
            ticket = int(row.get("ticket") or 0)
        except (TypeError, ValueError):
            ticket = 0
        if ticket <= 0:
            out.append(text)
            continue
        deals = deals_for(ticket)
        if not isinstance(deals, list):
            out.append(text)
            continue
        found = exit_from_deals(deals, ticket)
        if not found.get("ready") or found.get("price") is None:
            out.append(text)
            continue
        row["price"] = found["price"]
        row["dollars"] = found.get("dollars")
        if found.get("fill_price") is not None:
            row["fill_price"] = found["fill_price"]
        if found.get("fill_time"):
            row["fill_time"] = found["fill_time"]
        if found.get("exit_time"):
            row["exit_time"] = found["exit_time"]
        if found.get("kind") and str(row.get("order") or "") in {"", "closed"}:
            row["order"] = found["kind"]
        try:
            entry = float(row.get("entry"))
            stop_raw = row.get("original_stop")
            if stop_raw is None:
                stop_raw = row.get("stop")
            stop = float(stop_raw)
            risk = abs(entry - stop)
            if risk > 0:
                closed = float(found["price"])
                reward = closed - entry if str(row.get("side") or "") == "BUY" else entry - closed
                row["r"] = round(reward / risk, 4)
        except (TypeError, ValueError):
            pass
        out.append(json.dumps(row, default=str))
    return out


def _mt5_deals(ticket: int) -> list[Any] | None:
    try:
        import MetaTrader5 as mt5
    except Exception:
        return None
    try:
        if not mt5.initialize():
            return None
    except Exception:
        return None
    try:
        deals = mt5.history_deals_get(position=int(ticket))
    except Exception:
        return None
    if deals is None:
        return None
    return list(deals)


def backfill_file(path: Path, deals_for: Callable[[int], list[Any] | None] | None = None) -> int:
    """Returns how many null prices were filled. Existing prices are not written over."""
    if not path.is_file():
        return 0
    lines = path.read_text(encoding="utf-8").splitlines()
    reader = deals_for or _mt5_deals
    updated = backfill_lines(lines, reader)
    filled = 0
    for before, after in zip(lines, updated):
        if before != after:
            filled += 1
    if filled:
        path.write_text("\n".join(updated) + ("\n" if updated else ""), encoding="utf-8")
    return filled


def main() -> None:
    path = Path("signal_live.jsonl")
    filled = backfill_file(path)
    print(json.dumps({"file": str(path), "filled": filled}))


if __name__ == "__main__":
    main()
