"""Read the new logs. It does not send and it does not change a ticket.

Real closes are CLOSED lines in signal_live.jsonl. Paper results are PAPER lines
in signal_paper.jsonl. The old WIN and LOSS lines are not read.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

LIVE_LOG = Path("signal_live.jsonl")
PAPER_LOG = Path("signal_paper.jsonl")
EMPTY = "no results yet"


def _rows(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    found: list[dict[str, Any]] = []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict):
            found.append(row)
    return found


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number != number:
        return None
    return number


def _real(row: dict[str, Any]) -> bool:
    if str(row.get("event") or "") != "CLOSED":
        return False
    if row.get("fill") is False:
        return False
    if str(row.get("order") or "") == "cancelled":
        return False
    return True


def _paper(row: dict[str, Any]) -> bool:
    return str(row.get("event") or "") == "PAPER"


def _chart(row: dict[str, Any]) -> str:
    name = str(row.get("chart") or "").strip()
    return name or "unknown"


def _alignment(row: dict[str, Any]) -> str:
    context = row.get("context")
    word = ""
    if isinstance(context, dict):
        word = str(context.get("alignment") or "").strip().lower()
    if word in {"with", "against", "unknown"}:
        return word
    return "unknown"


def _reached(row: dict[str, Any], paper: bool) -> bool:
    """1R in favor before the stop, or an exit that itself paid 1R. A missing measure is not a yes."""
    favor = _number(row.get("mfe_r") if paper else row.get("favor_r"))
    if favor is not None and favor >= 1.0:
        return True
    result = _number(row.get("r"))
    return result is not None and result >= 1.0


def _group(rows: list[dict[str, Any]], key: str, paper: bool) -> list[tuple[str, int, float | None, int]]:
    buckets: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        name = _chart(row) if key == "chart" else _alignment(row)
        buckets.setdefault(name, []).append(row)
    lines: list[tuple[str, int, float | None, int]] = []
    for name in sorted(buckets):
        group = buckets[name]
        scores = [number for number in (_number(row.get("r")) for row in group) if number is not None]
        average = None if not scores else sum(scores) / len(scores)
        reached = sum(1 for row in group if _reached(row, paper))
        lines.append((name, len(group), average, reached))
    return lines


def _average(value: float | None) -> str:
    if value is None:
        return "unknown"
    return format(round(value, 2), ".2f")


def _section(title: str, rows: list[tuple[str, int, float | None, int]]) -> list[str]:
    if not rows:
        return [title, EMPTY]
    lines = [title]
    for name, count, average, reached in rows:
        lines.append(
            name
            + "  count "
            + str(count)
            + "  average R "
            + _average(average)
            + "  reached 1R before the stop "
            + str(reached)
        )
    return lines


def render(live: list[dict[str, Any]] | None = None, paper: list[dict[str, Any]] | None = None) -> str:
    """Text for the rows already loaded. Nothing is written."""
    closes = [row for row in (live or []) if _real(row)]
    results = [row for row in (paper or []) if _paper(row)]
    if not closes and not results:
        return EMPTY
    lines: list[str] = []
    lines.extend(_section("Real closes by chart", _group(closes, "chart", False)))
    lines.extend(_section("Real closes by alignment", _group(closes, "alignment", False)))
    lines.extend(_section("Paper by chart", _group(results, "chart", True)))
    lines.extend(_section("Paper by alignment", _group(results, "alignment", True)))
    return "\n".join(lines)


def main() -> None:
    text = render(_rows(LIVE_LOG), _rows(PAPER_LOG))
    print(text)


if __name__ == "__main__":
    main()
