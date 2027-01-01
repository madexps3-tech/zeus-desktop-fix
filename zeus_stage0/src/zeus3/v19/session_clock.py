from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class SessionSpec:
    key: str
    label: str
    timezone_name: str
    open_local: time
    close_local: time


SESSION_SPECS = (
    SessionSpec("SYDNEY", "Sydney", "Australia/Sydney", time(8, 0), time(17, 0)),
    SessionSpec("TOKYO", "Tokyo", "Asia/Tokyo", time(9, 0), time(18, 0)),
    SessionSpec("LONDON", "London", "Europe/London", time(8, 0), time(17, 0)),
    SessionSpec("NEW_YORK", "New York", "America/New_York", time(8, 0), time(17, 0)),
)


_SESSION_BY_KEY = {spec.key: spec for spec in SESSION_SPECS}


def active_session_keys_at(value: datetime | int | float) -> tuple[str, ...]:
    """Return DST-aware operational sessions active at one instant."""
    if isinstance(value, datetime):
        now = value
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now_utc = now.astimezone(timezone.utc)
    else:
        now_utc = datetime.fromtimestamp(float(value), tz=timezone.utc)

    active: list[str] = []
    for spec in SESSION_SPECS:
        zone = ZoneInfo(spec.timezone_name)
        local_now = now_utc.astimezone(zone)
        opened, closed = _session_window_for_local_date(spec, local_now)
        if _is_trading_weekday(local_now) and opened <= local_now < closed:
            active.append(spec.key)
    return tuple(active)


def operational_session_key(value: datetime | int | float) -> str:
    """Choose the execution/research phase owner for one instant.

    Later-opening centres take precedence during overlaps. This makes the
    operational phase switch to London at the London open even while Tokyo is
    still trading, and to New York at the New York open while London remains
    open. Sydney is kept distinct before Tokyo opens.
    """
    active = set(active_session_keys_at(value))
    if "NEW_YORK" in active:
        return "NEW_YORK"
    if "LONDON" in active:
        return "LONDON"
    if "TOKYO" in active:
        return "ASIA"
    if "SYDNEY" in active:
        return "SYDNEY"
    return "OFF_SESSION"


def operational_session_date(value: datetime | int | float) -> str | None:
    """Local calendar date for the chosen operational session."""
    key = operational_session_key(value)
    source_key = "TOKYO" if key == "ASIA" else key
    spec = _SESSION_BY_KEY.get(source_key)
    if spec is None:
        return None
    if isinstance(value, datetime):
        now = value
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now_utc = now.astimezone(timezone.utc)
    else:
        now_utc = datetime.fromtimestamp(float(value), tz=timezone.utc)
    return now_utc.astimezone(ZoneInfo(spec.timezone_name)).date().isoformat()


def trading_day_key(value: datetime | int | float) -> str:
    """FX/Gold trading day keyed to the DST-aware 17:00 New York rollover.

    The interval from 17:00 New York on one weekday through the next 17:00 is
    labelled by the following local calendar date. This aligns the intraday
    PDH/PDL grouping with the standard FX/metals daily rollover rather than
    midnight UTC.
    """
    if isinstance(value, datetime):
        now = value
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        now_utc = now.astimezone(timezone.utc)
    else:
        now_utc = datetime.fromtimestamp(float(value), tz=timezone.utc)
    ny = now_utc.astimezone(ZoneInfo("America/New_York"))
    day = ny.date()
    if ny.time() >= time(17, 0):
        day += timedelta(days=1)
    return day.isoformat()


def _fmt_delta(delta: timedelta) -> str:
    seconds = max(0, int(delta.total_seconds()))
    hours, remainder = divmod(seconds, 3600)
    minutes = remainder // 60
    return f"{hours}h {minutes:02d}m"


def _session_window_for_local_date(spec: SessionSpec, local_now: datetime, day_offset: int = 0):
    zone = ZoneInfo(spec.timezone_name)
    day = (local_now + timedelta(days=day_offset)).date()
    opened = datetime.combine(day, spec.open_local, tzinfo=zone)
    closed = datetime.combine(day, spec.close_local, tzinfo=zone)
    if closed <= opened:
        closed += timedelta(days=1)
    return opened, closed


def _is_trading_weekday(dt: datetime) -> bool:
    return dt.weekday() < 5


def _next_open(spec: SessionSpec, now_utc: datetime) -> datetime:
    zone = ZoneInfo(spec.timezone_name)
    local_now = now_utc.astimezone(zone)
    for offset in range(0, 8):
        opened, _ = _session_window_for_local_date(spec, local_now, offset)
        if not _is_trading_weekday(opened):
            continue
        if opened > local_now:
            return opened
    raise RuntimeError(f"could not resolve next {spec.label} open")


def session_clock_snapshot(now_utc: datetime | None = None) -> dict:
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)

    rows: list[dict] = []
    active_keys: list[str] = []
    for spec in SESSION_SPECS:
        zone = ZoneInfo(spec.timezone_name)
        local_now = now.astimezone(zone)
        opened, closed = _session_window_for_local_date(spec, local_now)
        open_today = _is_trading_weekday(local_now) and opened <= local_now < closed
        if open_today:
            active_keys.append(spec.key)
            elapsed = local_now - opened
            remaining = closed - local_now
            next_open = _next_open(spec, closed.astimezone(timezone.utc))
            state = "OPEN"
            status_text = f"OPEN · {_fmt_delta(elapsed)} IN"
            secondary_text = f"CLOSES IN {_fmt_delta(remaining)}"
        else:
            next_open = _next_open(spec, now)
            state = "CLOSED"
            status_text = f"OPENS IN {_fmt_delta(next_open.astimezone(timezone.utc) - now)}"
            secondary_text = f"NEXT {next_open.strftime('%a %H:%M')} LOCAL"

        rows.append(
            {
                "key": spec.key,
                "label": spec.label,
                "timezone": spec.timezone_name,
                "local_time": local_now.strftime("%H:%M:%S"),
                "local_date": local_now.strftime("%Y-%m-%d"),
                "open_local": spec.open_local.strftime("%H:%M"),
                "close_local": spec.close_local.strftime("%H:%M"),
                "state": state,
                "status_text": status_text,
                "secondary_text": secondary_text,
                "next_open_utc": next_open.astimezone(timezone.utc).isoformat(),
                "dst_aware": True,
            }
        )

    upcoming = sorted(
        (
            (
                datetime.fromisoformat(row["next_open_utc"]),
                row["label"],
            )
            for row in rows
            if row["state"] != "OPEN"
        ),
        key=lambda x: x[0],
    )
    next_open_summary = None
    if upcoming:
        when, label = upcoming[0]
        next_open_summary = {
            "label": label,
            "opens_in": _fmt_delta(when - now),
            "next_open_utc": when.isoformat(),
        }

    if "LONDON" in active_keys and "NEW_YORK" in active_keys:
        phase = "LONDON / NEW YORK OVERLAP"
    elif "LONDON" in active_keys:
        phase = "LONDON"
    elif "NEW_YORK" in active_keys:
        phase = "NEW YORK"
    elif "TOKYO" in active_keys:
        phase = "TOKYO / ASIA"
    elif "SYDNEY" in active_keys:
        phase = "SYDNEY / ASIA"
    else:
        phase = "BETWEEN PRIMARY SESSIONS"

    return {
        "schema_version": "ZEUS3_V19_SESSION_CLOCK_V0_1",
        "captured_at_utc": now.isoformat(),
        "phase": phase,
        "active_sessions": active_keys,
        "sessions": rows,
        "next_open": next_open_summary,
        "session_definition_note": (
            "Operational reference windows: Sydney 08:00-17:00 local, "
            "Tokyo 09:00-18:00 local, London 08:00-17:00 local, "
            "New York 08:00-17:00 local. IANA timezone/DST aware."
        ),
        "broker_writes": 0,
    }


__all__ = [
    "SESSION_SPECS",
    "SessionSpec",
    "active_session_keys_at",
    "operational_session_date",
    "operational_session_key",
    "trading_day_key",
    "session_clock_snapshot",
]
