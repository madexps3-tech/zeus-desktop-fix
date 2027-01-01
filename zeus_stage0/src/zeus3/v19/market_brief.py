"""One brief per symbol per session. It does not send and it does not size a trade."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BRIEF = Path("market_brief.json")
ACTORS = Path("market_actors.json")
ACTOR_SECONDS = 300
SESSIONS = {"ASIA": "Asia", "LONDON": "London", "NEW_YORK": "New York"}


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data), encoding="utf-8")


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _when(text: str) -> datetime | None:
    try:
        return datetime.strptime(str(text or ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def note_actor(symbol: str, kind: str, pulled: str, now: datetime | None = None) -> None:
    """Remember a raw-ladder flip or a named pull for five minutes. A quiet read only drops old ones."""
    name = str(symbol or "").upper()
    if not name:
        return
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    event = ""
    if kind in {"flip_up", "flip_down"}:
        event = "flip"
    elif pulled == "bid":
        event = "buyers"
    elif pulled == "ask":
        event = "sellers"
    data = _load(ACTORS)
    rows = [item for item in (data.get(name) or []) if isinstance(item, dict)]
    if event:
        rows.append({"at": _stamp(moment), "event": event})
    kept = []
    for item in rows:
        when = _when(str(item.get("at") or ""))
        if when is not None and (moment - when).total_seconds() <= ACTOR_SECONDS:
            kept.append(item)
    data[name] = kept
    try:
        _save(ACTORS, data)
    except OSError:
        pass


def who_line(symbol: str, book: Any, now: datetime | None = None) -> str:
    """The book that moved it. Missing is unknown. A quiet book is not a guess."""
    from zeus3.v19.manager_book import book_stale

    if book_stale(book):
        return "unknown"
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    latest = ""
    latest_at: datetime | None = None
    for item in _load(ACTORS).get(str(symbol or "").upper()) or []:
        if not isinstance(item, dict):
            continue
        when = _when(str(item.get("at") or ""))
        if when is None or (moment - when).total_seconds() > ACTOR_SECONDS:
            continue
        if latest_at is None or when >= latest_at:
            latest_at = when
            latest = str(item.get("event") or "")
    if latest in {"flip", "buyers", "sellers", "wall"}:
        return latest
    return "no one confirmed"


def _floor(symbol: str) -> float:
    try:
        from zeus3.v19.signals_engine import stop_floor

        floor = float(stop_floor(symbol))
    except Exception:
        return 0.0
    return floor if floor > 0 else 0.0


def _moved(symbol: str, price: float | None, previous: float | None, bars: bool) -> str:
    if not bars or price is None or previous is None:
        return "unknown"
    floor = _floor(symbol)
    if floor <= 0:
        return "unknown"
    change = float(price) - float(previous)
    size = abs(change) / floor
    if size < 0.05:
        return "Price is flat."
    way = "up" if change > 0 else "down"
    return "Price is " + way + " " + format(round(size, 1), ".1f") + "R."


def _where(symbol: str, price: float | None, book: Any, trend: str, moved: str) -> str:
    from zeus3.v19.manager_book import book_stale

    if book_stale(book) or price is None or not isinstance(book, dict):
        return "unknown"
    names = (
        ("poc", "the point of control"),
        ("vah", "the value high"),
        ("val", "the value low"),
        ("unfinished_high", "the unfinished high"),
        ("unfinished_low", "the unfinished low"),
        ("bid_wall", "the bid wall"),
        ("ask_wall", "the ask wall"),
    )
    found: list[tuple[float, str]] = []
    for key, label in names:
        try:
            level = float(book.get(key))
        except (TypeError, ValueError):
            continue
        if level > 0:
            found.append((abs(float(price) - level), label))
    floor = _floor(symbol)
    if not found or floor <= 0:
        return "unknown"
    found.sort()
    distance, label = found[0]
    place = "Near " + label if distance <= floor + 1e-9 else "Not near " + label
    if moved in {"unknown", "Price is flat."}:
        lean = "The M15 read on that move is unknown."
    elif trend == "BULLISH" and "up" in moved:
        lean = "The M15 is with that move."
    elif trend == "BEARISH" and "down" in moved:
        lean = "The M15 is with that move."
    elif trend in {"BULLISH", "BEARISH"}:
        lean = "The M15 is against that move."
    else:
        lean = "The M15 read on that move is unknown."
    return place + ". " + lean


def _outlook(trend: str, who: str, book_missing: bool, bars: bool) -> str:
    if book_missing or not bars:
        return "unknown"
    if trend == "BULLISH" and who in {"buyers", "flip"}:
        return "The M15 swing is up and the book is with it."
    if trend == "BEARISH" and who in {"sellers", "flip"}:
        return "The M15 swing is down and the book is with it."
    if trend == "BULLISH" and who == "sellers":
        return "The M15 swing is up and the book is against it."
    if trend == "BEARISH" and who == "buyers":
        return "The M15 swing is down and the book is against it."
    if trend == "BULLISH":
        return "The M15 swing is up."
    if trend == "BEARISH":
        return "The M15 swing is down."
    if trend == "RANGE":
        return "The M15 swing is a range."
    return "unknown"


def _lines(symbol: str, price: float | None, previous: float | None, bars: bool, book: Any, trend: str, moment: datetime) -> dict[str, str]:
    from zeus3.v19.manager_book import book_stale

    if isinstance(book, dict):
        book = dict(book)
    who = who_line(symbol, book, moment)
    moved = _moved(symbol, price, previous, bars)
    missing = book_stale(book)
    return {
        "moved": moved,
        "who": who,
        "where": _where(symbol, price, book, trend, moved) if bars and not missing else "unknown",
        "outlook": _outlook(trend, who, missing, bars),
    }


def write_brief(symbol: str, moment: datetime, price: float | None, bars: bool, book: Any) -> dict[str, Any]:
    """Write this session once. The weekly brief stays until the next week."""
    from zeus3.v19.manager_book import read_trend
    from zeus3.v19.session_clock import operational_session_date, operational_session_key

    name = str(symbol or "").upper()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    key = operational_session_key(moment)
    label = SESSIONS.get(key, "")
    day = operational_session_date(moment) or ""
    session_key = key + "|" + day if label and day else ""
    trend = read_trend(name, moment)
    data = _load(BRIEF)
    row = data.get(name) if isinstance(data.get(name), dict) else {}
    session = row.get("session") if isinstance(row.get("session"), dict) else {}
    weekly = row.get("weekly") if isinstance(row.get("weekly"), dict) else {}
    if session_key and session.get("key") == session_key:
        shown = session
    elif not session_key:
        shown = session
    else:
        previous = session.get("price") if isinstance(session.get("price"), (int, float)) and not isinstance(session.get("price"), bool) else None
        lines = _lines(name, price, previous, bars, book, trend, moment)
        shown = {
            "key": session_key,
            "name": label,
            "at": _stamp(moment),
            "price": float(price) if isinstance(price, (int, float)) and not isinstance(price, bool) and float(price) > 0 else None,
            "lines": lines,
        }
        session = shown
    week = str(moment.isocalendar()[0]) + "-W" + format(moment.isocalendar()[1], "02d")
    if not weekly or weekly.get("key") != week:
        if shown.get("lines"):
            weekly = {"key": week, "at": _stamp(moment), "lines": dict(shown["lines"])}
        elif not weekly:
            weekly = {}
    data[name] = {"session": session, "weekly": weekly}
    try:
        _save(BRIEF, data)
    except OSError:
        pass
    lines = shown.get("lines") if isinstance(shown.get("lines"), dict) else {}
    return {
        "session": str(shown.get("name") or ""),
        "at": str(shown.get("at") or ""),
        "lines": {
            "moved": str(lines.get("moved") or "unknown"),
            "who": str(lines.get("who") or "unknown"),
            "where": str(lines.get("where") or "unknown"),
            "outlook": str(lines.get("outlook") or "unknown"),
        },
        "weekly": weekly.get("key") or "",
    }
