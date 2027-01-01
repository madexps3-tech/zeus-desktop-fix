"""Stage 4. The desk records the market. It does not block a trade or change a size."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from zeus3.v19.desk_rules import conviction_line, stamp_market
from zeus3.v19.manager_book import MANAGER_MODE, alignment, publish_trend
from zeus3.v19.market_brief import note_actor, who_line, write_brief
from zeus3.v19.signals_engine import AUTO_STOP, note_paper, note_placed


def _live(tmp: Path) -> list[dict]:
    path = tmp / "signal_live.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_a_brief_is_written_once_per_session_and_a_missing_book_is_unknown(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    london = datetime(2026, 12, 31, 8, 30, tzinfo=timezone.utc)
    later = london + timedelta(minutes=20)
    york = datetime(2026, 12, 31, 14, 0, tzinfo=timezone.utc)
    publish_trend("XAUUSD", "BULLISH", "2026-12-31 08:30:00")
    book = {"fresh": True, "poc": 100.0, "levels": [{"price": 100, "bid_contracts": 10, "ask_contracts": 4}]}
    first = write_brief("XAUUSD", london, 100.0, True, book)
    again = write_brief("XAUUSD", later, 130.0, True, book)
    assert first["session"] == "London"
    assert again["lines"] == first["lines"]
    assert again["at"] == first["at"]
    assert first["lines"]["moved"] == "unknown"
    stored = json.loads((tmp_path / "market_brief.json").read_text(encoding="utf-8"))
    weekly = stored["XAUUSD"]["weekly"]["lines"]
    publish_trend("XAUUSD", "BULLISH", "2026-12-31 14:00:00")
    note_actor("XAUUSD", "flip_up", "", york)
    second = write_brief("XAUUSD", york, 102.0, True, {"fresh": True, "poc": 102.0})
    assert second["session"] == "New York"
    assert second["lines"]["moved"] == "Price is up 1.0R."
    assert second["lines"]["who"] == "flip"
    assert second["lines"]["where"].startswith("Near the point of control")
    assert "with that move" in second["lines"]["where"]
    assert second["lines"]["outlook"] == "The M15 swing is up and the book is with it."
    kept = json.loads((tmp_path / "market_brief.json").read_text(encoding="utf-8"))
    assert kept["XAUUSD"]["weekly"]["lines"] == weekly
    assert kept["XAUUSD"]["weekly"]["key"] == first["weekly"]
    quiet = write_brief("NAS100", york, 20000.0, True, {"fresh": True, "poc": 20000.0})
    assert quiet["lines"]["who"] == "no one confirmed"
    missing = write_brief("XAGUSD", london, 30.0, True, None)
    assert missing["lines"]["who"] == "unknown"
    assert missing["lines"]["where"] == "unknown"
    assert missing["lines"]["outlook"] == "unknown"
    old = york - timedelta(minutes=6)
    note_actor("WTI", "flip_down", "", old)
    assert who_line("WTI", {"fresh": True}, york) == "no one confirmed"


def test_alignment_matches_the_manager_and_a_row_is_not_hidden() -> None:
    assert alignment("BUY", "BULLISH") == "with"
    assert alignment("SELL", "BEARISH") == "with"
    assert alignment("BUY", "BEARISH") == "counter"
    assert alignment("BUY", "RANGE") == "range"
    row = {
        "chart": "UNFINISHED",
        "side": "BUY",
        "button": True,
        "tradeable": True,
        "state": "READY",
        "note": "From 100 the stop stays 98.",
        "market": "BEARISH",
    }
    waiting = {"chart": "SCALP", "side": "SELL", "button": False, "tradeable": False, "state": "WAIT", "note": "Not a trade."}
    rows = [row, waiting]
    stamp_market(row, "BULLISH", "buyers")
    stamp_market(waiting, "unknown", "none")
    assert rows[0]["chart"] == "UNFINISHED"
    assert rows[1]["chart"] == "SCALP"
    assert row["button"] is True
    assert row["tradeable"] is True
    assert row["state"] == "READY"
    assert row["note"] == "From 100 the stop stays 98."
    assert row["market"] == "BULLISH"
    assert row["alignment"] == "with"
    assert row["conviction"] == "with the M15. buyers"
    assert waiting["button"] is False
    assert waiting["market"] == "unknown"
    assert waiting["alignment"] == "unknown"
    assert "conviction" not in waiting
    bear = {"chart": "LEAVE", "side": "BUY", "button": True, "note": "stays"}
    stamp_market(bear, "BEARISH", "wall")
    assert bear["alignment"] == "against"
    assert bear["button"] is True
    assert bear["conviction"] == conviction_line("against", "wall")
    assert alignment("BUY", "BEARISH") == "counter"


def test_sent_and_paper_carry_the_reason_and_nothing_is_blocked(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    note_placed({
        "who": "manual",
        "symbol": "XAUUSD",
        "chart": "UNFINISHED",
        "side": "BUY",
        "entry": 100,
        "stop": 98,
        "target": 104,
        "ticket": 44,
        "order": "MARKET",
        "market": "BULLISH",
        "book_line": "buyers",
        "owner": "manual",
    })
    sent = [row for row in _live(tmp_path) if row.get("event") == "SENT"]
    assert len(sent) == 1
    assert sent[0]["context"]["reason"] == "with the M15. buyers"
    assert sent[0]["context"]["alignment"] == "with"
    note_paper("XAUUSD", [{
        "chart": "UNFINISHED",
        "button": True,
        "side": "SELL",
        "entry": 100,
        "stop": 102,
        "target": 96,
        "targets": [96],
        "market": "BULLISH",
        "book_line": "sellers",
    }], [], 100.0, 100.2, "2026-12-31 08:40:00")
    paper = [json.loads(line) for line in (tmp_path / "signal_paper.jsonl").read_text(encoding="utf-8").splitlines()]
    assert paper[0]["context"]["reason"] == "against the M15. sellers"
    assert paper[0]["context"]["alignment"] == "against"
    page = Path("/workspace/zeus_build/src/zeus3/v19/signals_page.py").read_text(encoding="utf-8")
    assert 'id="brief"' in page
    assert "r.alignment" in page
    assert MANAGER_MODE == "shadow"
    assert AUTO_STOP["XAUUSD"] == (2.0, 8.0)
