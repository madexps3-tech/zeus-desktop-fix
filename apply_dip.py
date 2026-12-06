"""Add the dip record to the research log. Safe to run twice."""
from pathlib import Path
import sys

path = Path(sys.argv[1] if len(sys.argv) > 1 else "signals_engine.py")
text = path.read_text(encoding="utf-8")
if "def _path_extremes(" in text and "def _track_dip(" in text and '"dip_r"' in text:
    print("Dip record is already in the research log.")
    raise SystemExit(0)

block = '''
def _path_extremes(row: dict[str, Any], bars: list[dict[str, Any]]) -> dict[str, Any]:
    """How far a trade went for it, against it, and how far it fell back from the best price."""
    later = [bar for bar in bars if _time(bar) >= str(row.get("time") or "")]
    try:
        entry = float(row["entry"])
        stop = float(row.get("stop") if row.get("stop") is not None else row.get("risk_stop"))
    except (TypeError, ValueError, KeyError):
        return {}
    risk = abs(entry - stop)
    buy = row.get("side") == "BUY"
    peak = 0.0
    mfe = 0.0
    mae = 0.0
    dip = 0.0
    back = False
    for bar in later:
        high = _num(bar, "high")
        low = _num(bar, "low")
        favorable = (high - entry) if buy else (entry - low)
        adverse = (entry - low) if buy else (high - entry)
        worst = (low - entry) if buy else (entry - high)
        if peak > 0:
            dip = max(dip, peak - worst)
            if worst <= 0:
                back = True
        mfe = max(mfe, favorable)
        mae = max(mae, adverse)
        peak = max(peak, favorable)
    mfe = max(mfe, float(row.get("mfe") or 0.0))
    mae = max(mae, float(row.get("mae") or 0.0))
    dip = max(dip, float(row.get("dip") or 0.0))
    back = back or bool(row.get("back_to_entry"))

    def as_r(move: float) -> float | None:
        if risk <= 0:
            return None
        return round(move / risk, 3)

    return {
        "mfe": round(mfe, 5),
        "mae": round(mae, 5),
        "dip": round(max(dip, 0.0), 5),
        "mfe_r": as_r(mfe),
        "mae_r": as_r(mae),
        "dip_r": as_r(max(dip, 0.0)),
        "back_to_entry": back,
        "reached_1r": bool(as_r(mfe) is not None and as_r(mfe) >= 1.0),
        "reached_2r": bool(as_r(mfe) is not None and as_r(mfe) >= 2.0),
        "through_half_r": bool(as_r(mae) is not None and as_r(mae) >= 0.5),
    }


def _track_dip(state: dict[str, Any], symbol: str, bid: float | None, ask: float | None) -> None:
    """The live price, so a dip is kept even if the old bars roll off the chart."""
    if not isinstance(bid, (int, float)) or isinstance(bid, bool):
        return
    if not isinstance(ask, (int, float)) or isinstance(ask, bool):
        return
    for row in (state.get("if_open") or {}).values():
        if str(row.get("symbol")) != symbol or row.get("entry") is None:
            continue
        try:
            entry = float(row["entry"])
        except (TypeError, ValueError):
            continue
        buy = row.get("side") == "BUY"
        favorable = (float(bid) - entry) if buy else (entry - float(ask))
        adverse = (entry - float(bid)) if buy else (float(ask) - entry)
        now_fav = favorable
        peak = float(row.get("peak") or 0.0)
        if peak > now_fav:
            row["dip"] = round(max(float(row.get("dip") or 0.0), peak - now_fav), 5)
            if now_fav <= 0:
                row["back_to_entry"] = True
        row["mfe"] = round(max(float(row.get("mfe") or 0.0), favorable), 5)
        row["mae"] = round(max(float(row.get("mae") or 0.0), adverse), 5)
        row["peak"] = round(max(peak, favorable), 5)


'''

anchor = "def _score_path("
if anchor not in text:
    print("The research file is not the expected one. Nothing was changed.")
    raise SystemExit(1)
text = text.replace(anchor, block + anchor, 1)
old_market = '''        market = str(row.get("market") or "").strip() or "not read"
        _append({
            "event": result, "book": summary_name, "symbol": symbol, "at": hit or now,
            "chart": chart, "reason": row.get("reason"), "side": row.get("side"),
            "entry": row.get("entry"), "stop": row.get("stop"), "target": row.get("target"),
            "targets": row.get("targets"), "r": row.get("r"), "be": be_result, "mfe": mfe,
'''
new_market = '''        market = str(row.get("market") or "").strip() or "not read"
        extremes = _path_extremes(row, _bars_for(row, bars_by_chart))
        _append({
            "event": result, "book": summary_name, "symbol": symbol, "at": hit or now,
            "chart": chart, "reason": row.get("reason"), "side": row.get("side"),
            "entry": row.get("entry"), "stop": row.get("stop"), "target": row.get("target"),
            "targets": row.get("targets"), "r": row.get("r"), "be": be_result, "mfe": extremes.get("mfe", mfe),
            "mae": extremes.get("mae"), "dip": extremes.get("dip"),
            "mfe_r": extremes.get("mfe_r"), "mae_r": extremes.get("mae_r"), "dip_r": extremes.get("dip_r"),
            "back_to_entry": extremes.get("back_to_entry"),
            "reached_1r": extremes.get("reached_1r"), "reached_2r": extremes.get("reached_2r"),
            "through_half_r": extremes.get("through_half_r"),
'''
if old_market not in text:
    print("Could not find the result line. Nothing was changed.")
    raise SystemExit(1)
text = text.replace(old_market, new_market, 1)
old_finish = '    _finish(state, "if_open", "if_taken", bars_by_chart, symbol, now)'
new_finish = '    _track_dip(state, symbol, bid, ask)\n' + old_finish
if old_finish not in text:
    print("Could not find the open-row check. Nothing was changed.")
    raise SystemExit(1)
text = text.replace(old_finish, new_finish, 1)
path.write_text(text, encoding="utf-8")
print("Dip record added.")
