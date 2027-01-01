"""Additive recovered-V1 candidate -> existing ZEUS V3 native DEMO executor.

No direct MetaTrader5 module, no MT5 polling, no Sierra bridge changes, no
recreation of the unknown original upstream five-family generator.
This bridge ONLY consumes independently timestamped original V1 setup events.
Never put source_snapshot_json from a later revision into this bridge and call
it original pretrade evidence.

Important: the shipping integrated World Brain V0.6 has BLOCKED research states.
They MUST remain blocked until a separate validated World Brain producer is
installed and has earned AUTO_ELIGIBLE. This adapter does not grant authority.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
from typing import Any, Mapping

from zeus3.contracts.broker import BrokerEnvironment
from zeus3.contracts.market_data import Timeframe

SEVEN = frozenset(("XAUUSD", "XAGUSD", "NAS100", "BTCUSD", "EURUSD", "USDJPY", "WTI"))
FAMILIES = frozenset((
    "HTF_TREND_CONTINUATION", "LIQUIDITY_REVERSAL", "ZONE_REACTION",
    "COUNTERTREND_LIQUIDITY_REVERSAL", "STRUCTURE_CONTINUATION", "RANGE_REVERSION",
))
STRATEGY_ID = "ZEUS_V1_TC_INTRADAY_RECOVERED"
APPROVED_STAGES = frozenset(("WATCH", "ARMED", "CONFIRMED", "READY", "ENTRY_ACTIVE"))
CONFIRMED_STAGES = frozenset(("ARMED", "CONFIRMED", "READY", "ENTRY_ACTIVE"))


def _parse_utc(raw: str) -> datetime:
    ts = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if ts.tzinfo is None:
        raise ValueError("timestamp missing UTC offset")
    return ts.astimezone(timezone.utc)


def _num(v: Any) -> float:
    n = float(v)
    if not math.isfinite(n) or n <= 0:
        raise ValueError("nonpositive/nonfinite price")
    return n


def decision_gate(event: Mapping[str, Any], *, now: datetime, bid: float, ask: float,
                  quote_timestamp: datetime, allow_watch_zone: bool = True) -> dict:
    """Recovered Virtual Lab admission shape; no invented family classifier.

    WAIT remains nonexecuting; WATCH needs an explicit zone and valid broker quote.
    This is only preflight; physical V3 risk and order gates still decide.
    """
    blockers: list[str] = []
    symbol = str(event.get("canonical_symbol") or "").upper()
    family = str(event.get("setup_family") or "").upper()
    side = str(event.get("direction") or "").upper()
    stage = str(event.get("stage") or "").upper()
    permission = str(event.get("permission") or "").upper()
    if symbol not in SEVEN: blockers.append("CANONICAL_SYMBOL_NOT_IN_SEVEN")
    if family not in FAMILIES: blockers.append("ORIGINAL_FAMILY_NOT_RECOGNIZED")
    if side not in ("BUY", "SELL"): blockers.append("BUY_SELL_NOT_PRESENT")
    # Legacy V1 Virtual Lab admitted some directional WATCH+zone candidates
    # *before* a Trade Coach briefing was READY. Treat this only as the
    # explicit EARLY_ZONE_DEMO lane, never as a fully confirmed live signal.
    early_zone = (stage == "WATCH" and isinstance(event.get("entry_zone"), Mapping)
                  and allow_watch_zone and permission in ("WAIT", "READY", ""))
    if permission in ("OBSERVE", "PASS", "REJECTED") or (permission == "WAIT" and not early_zone):
        blockers.append("BRIEFING_WAIT_UNLESS_V1_EARLY_ZONE_DEMO")
    if stage not in APPROVED_STAGES: blockers.append("ORIGINAL_STAGE_NOT_ELIGIBLE")
    try:
        age = (now - _parse_utc(str(event["generated_at_utc"]))).total_seconds()
        if age < 0 or age > 15: blockers.append("SIGNAL_STALE_OR_FUTURE")
    except Exception: blockers.append("SIGNAL_TIMESTAMP_INVALID")
    try:
        quote_age = (now - quote_timestamp.astimezone(timezone.utc)).total_seconds()
        if quote_age < 0 or quote_age > 5: blockers.append("BROKER_QUOTE_STALE")
    except Exception: blockers.append("BROKER_QUOTE_TIME_INVALID")
    if not (0 < bid <= ask): blockers.append("BROKER_BID_ASK_INVALID")
    try:
        entry = float(ask if side == "BUY" else bid)
        stop = _num(event["stop"])
        target = _num(event["target"])
        if (side == "BUY" and not stop < entry < target) or (side == "SELL" and not target < entry < stop):
            blockers.append("BROKER_EXECUTION_GEOMETRY_INVALID")
    except Exception:
        entry,stop,target=0.0,0.0,0.0
        blockers.append("ENTRY_STOP_TARGET_MISSING_OR_INVALID")
    try:
        score = float(event.get("score"))
        if score < 30 or not math.isfinite(score): blockers.append("V1_SCORE_BELOW_30")
    except Exception: blockers.append("V1_SCORE_MISSING")
    zone = event.get("entry_zone")
    if zone is not None:
        try:
            low, high = float(zone["low"]), float(zone["high"])
            if not (0 < low <= high) or not (low <= entry <= high):
                blockers.append("QUOTE_OUTSIDE_OR_INVALID_ZONE")
        except Exception: blockers.append("ENTRY_ZONE_INVALID")
    elif stage not in CONFIRMED_STAGES:
        blockers.append("WATCH_WITHOUT_ENTRY_ZONE")
    else:
        try:
            original = _num(event["planned_entry"])
            risk = abs(original-stop)
            if risk <= 0 or (side == "BUY" and entry < original-0.35*risk) or (
                    side == "SELL" and entry > original+0.35*risk):
                blockers.append("BEYOND_V1_ADVERSE_DRIFT_0_35R")
        except Exception: blockers.append("PLANNED_ENTRY_MISSING")
    if stage == "WATCH" and not allow_watch_zone: blockers.append("WATCH_ZONE_MODE_DISABLED")
    if not str(event.get("original_setup_id") or "").strip(): blockers.append("ORIGINAL_SETUP_ID_MISSING")
    if not str(event.get("generator_source_sha256") or "").strip():
        blockers.append("UPSTREAM_GENERATOR_PROVENANCE_MISSING")
    if not str(event.get("rule_hash") or "").strip(): blockers.append("RULE_HASH_MISSING")
    return {"status":"READY" if not blockers else "BLOCKED", "blockers":list(dict.fromkeys(blockers)),
            "symbol":symbol, "family":family, "direction":side, "entry":entry, "stop":stop, "target":target,
            "entry_lane":"V1_EARLY_ZONE_DEMO" if early_zone else "V1_CONFIRMED_DEMO"}


def v1_source_dispatch_id(event: Mapping[str, Any]) -> str:
    """Stable original setup identity; never derived from rolling quote time."""
    fields=("original_setup_id", "generator_source_sha256", "rule_hash",
            "canonical_symbol", "direction", "timeframe", "source_bar_timestamp")
    if any(event.get(k) in (None, "") for k in fields):
        raise ValueError("V1_IDENTITY_SOURCE_FIELDS_MISSING")
    identity={k:event[k] for k in fields}
    return "V1-"+hashlib.sha256(json.dumps(identity,sort_keys=True,
                                          separators=(",",":")).encode()).hexdigest()


class V1DemoExecutionBridge:
    """Call from a SINGLE server-owner loop; not a new worker or MT5 client.

    Required explicit source manifest is maintained separately from current V3
    research data. For demo auto: runtime must already have BOTH canonical
    World Brain AUTO_ELIGIBLE and owner risk/promotion/strategy authorization.
    No gate is rewritten here. Keeping model and execution separated prevents
    a reconstructed or retrospective V1 label from silently trading.
    """
    def __init__(self, *, expected_login: int, expected_server: str,
                 generator_sha256: str, allow_watch_zone: bool = True):
        if expected_login <= 0 or not expected_server.strip() or len(generator_sha256) != 64:
            raise ValueError("exact demo login/server and original generator SHA-256 required")
        self.expected_login=int(expected_login)
        self.expected_server=expected_server.strip()
        self.generator_sha256=generator_sha256.lower()
        self.allow_watch_zone=allow_watch_zone

    def _identity_blockers(self, runtime: Any) -> list[str]:
        try:
            account = runtime.worker.account_snapshot()  # existing V3 worker - no extra MT5 polling
            out=[]
            if account.environment != BrokerEnvironment.DEMO: out.append("BOUND_ACCOUNT_NOT_DEMO")
            if account.login != self.expected_login or account.server != self.expected_server:
                out.append("BOUND_ACCOUNT_IDENTITY_MISMATCH")
            if not account.trade_allowed: out.append("BROKER_TRADE_NOT_ALLOWED")
            return out
        except Exception as exc:
            return [f"ACCOUNT_IDENTITY_UNAVAILABLE:{type(exc).__name__}"]

    def evaluate(self, runtime: Any, event: Mapping[str,Any], *, now: datetime | None = None) -> dict:
        now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        blockers=self._identity_blockers(runtime)
        if str(event.get("generator_source_sha256") or "").lower() != self.generator_sha256:
            blockers.append("UNRECOVERED_OR_MISMATCHED_UPSTREAM_GENERATOR")
        symbol=str(event.get("canonical_symbol") or "").upper()
        # Existing V3 cached quote ONLY. No new MT5 subscriptions and no broker worker polling.
        try:
            q=runtime.core.quote(symbol)
            bid=float(q.bid); ask=float(q.ask)
            quote_time=q.broker_timestamp_utc
        except Exception:
            bid=0.0; ask=0.0; quote_time=datetime.fromtimestamp(0, timezone.utc)
            blockers.append("V3_EXISTING_QUOTE_NOT_AVAILABLE")
        pre=decision_gate(event,now=now,bid=bid,ask=ask,quote_timestamp=quote_time,
                          allow_watch_zone=self.allow_watch_zone)
        blockers.extend(pre["blockers"])
        try:
            source_decision_id=v1_source_dispatch_id(event)
        except (ValueError, TypeError, KeyError):
            source_decision_id=None
            blockers.append("V1_SOURCE_DECISION_ID_INVALID")
        try:
            wb=runtime.world_brain.snapshot(symbol)
            if wb.get("data_status") != "FRESH": blockers.append("V3_WORLD_BRAIN_NOT_FRESH")
            if wb.get("execution_authority") != "AUTO_ELIGIBLE":
                blockers.append("V3_WORLD_BRAIN_NOT_AUTO_ELIGIBLE")
            if wb.get("research_flags"): blockers.append("V3_WORLD_BRAIN_RESEARCH_FLAGS")
            if source_decision_id is None or wb.get("decision_id") != source_decision_id:
                blockers.append("V1_CANONICAL_DECISION_ID_MISMATCH")
            plan=wb.get("auto_proposal")
            if not isinstance(plan, Mapping) or (
                str(plan.get("symbol") or "").upper()!=symbol or
                str(plan.get("direction") or "").upper()!=str(event.get("direction") or "").upper() or
                str(plan.get("timeframe") or "").upper()!=str(event.get("timeframe") or "").upper() or
                str(plan.get("horizon_lane") or "").upper()!="INTRADAY" or
                str(plan.get("strategy_id") or "").upper()!=STRATEGY_ID or
                _num(plan.get("stop"))!=_num(event.get("stop")) or
                tuple(_num(v) for v in (plan.get("targets") or ()))!=(_num(event.get("target")),)
            ):
                blockers.append("V1_CANONICAL_PROPOSAL_MISMATCH")
        except Exception:
            blockers.append("V1_CANONICAL_PROPOSAL_UNAVAILABLE")
        try:
            policy=runtime.execution_acceptance_policy.load()
            if not policy.acceptance_armed: blockers.append("V3_ACCEPTANCE_NOT_ARMED")
            from .independent_v1_authority import v1_demo_promotion_blockers
            blockers.extend(v1_demo_promotion_blockers(runtime, symbol))
            # Risk is owned and explicitly adjustable in V3. 2%/6% are
            # application defaults, NOT a hard-coded V1 strategy ceiling.
            # The native V3 executor rechecks *actual broker-rounded risk*
            # atomically against these caps and current account exposure.
            configured=float(runtime.execution_acceptance_policy.requested_risk_pct(
                lane="INTRADAY",canonical_symbol=symbol))
            max_single=float(policy.max_single_trade_risk_pct)
            max_total=float(policy.max_total_open_unprotected_risk_pct)
            default_risk=float(getattr(policy, "default_trade_risk_pct", configured))
            if not all(math.isfinite(v) for v in (configured,max_single,max_total,default_risk)):
                blockers.append("OWNER_RISK_POLICY_NONFINITE")
            elif not (0 < default_risk <= max_single <= max_total <= 100):
                blockers.append("OWNER_RISK_CAPS_INVALID")
            elif not (0 < configured <= max_single):
                blockers.append("REQUESTED_RISK_EXCEEDS_OWNER_SINGLE_CAP")
            if not runtime.strategy_portfolio.rules().get(f"{STRATEGY_ID}::{symbol}"):
                blockers.append("RECOVERED_V1_STRATEGY_PERMISSION_MISSING")
            else:
                rule=runtime.strategy_portfolio.rules()[f"{STRATEGY_ID}::{symbol}"]
                if rule.mode.value != "EXECUTE":blockers.append("RECOVERED_V1_STRATEGY_NOT_EXECUTE")
                if "INTRADAY" not in rule.enabled_horizons:blockers.append("INTRADAY_HORIZON_NOT_ENABLED")
                if str(event.get("timeframe") or "") not in rule.enabled_timeframes:
                    blockers.append("TIMEFRAME_NOT_ENABLED")
        except Exception as exc: blockers.append(f"V3_RISK_PERMISSION_MISSING:{type(exc).__name__}")
        try:
            t=Timeframe(str(event.get("timeframe") or "").upper())
        except Exception:
            t=None;blockers.append("UNSUPPORTED_TIMEFRAME")
        # Unique, immutable signal key; NOT generated from each repeated quote/tick.
        key=source_decision_id
        return {**pre,"status":"READY" if not blockers else "BLOCKED", "blockers":list(dict.fromkeys(blockers)),
                "dispatch_key":key,"timeframe":t,"strategy_id":STRATEGY_ID,"broker_writes":0}

    def tick(self, runtime: Any, event: Mapping[str,Any], *, now: datetime | None = None) -> dict:
        """Advice only. A ready V1 event does not call the native broker path."""
        verdict=self.evaluate(runtime,event,now=now)
        if verdict["status"]!="READY":
            return verdict
        return {
            **verdict,
            "status": "ADVICE",
            "advice": "The V1 bridge does not send. Only the desk auto sends. Nothing was sent.",
            "broker_writes": 0,
        }
