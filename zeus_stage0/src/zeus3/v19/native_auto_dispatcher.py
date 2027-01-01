from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping

from zeus3.contracts.market_data import Timeframe
from zeus3.v19.world_brain_bridge import V19WorldBrainBridge


STRATEGY_ID = "ZEUS3_JOURNEY_V1_1"
ENTER_POSTURES = {"ENTER", "ENTER_NOW"}
SUPPORTED_EVIDENCE = {"DIRECT", "SUPPORTED"}
HORIZON_LANES = {"SCALP", "INTRADAY", "SWING"}


def _price(value: Any) -> float | None:
    raw = value
    if isinstance(value, Mapping):
        raw = value.get("price")
    if raw in {None, ""}:
        return None
    try:
        out = float(raw)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) and out > 0 else None


def _destinations(value: Any) -> tuple[float, ...]:
    rows = value
    if isinstance(value, Mapping):
        rows = value.get("destinations") or value.get("targets") or ()
    if not isinstance(rows, (list, tuple)):
        return ()
    out: list[float] = []
    for row in rows:
        price = _price(row)
        if price is not None:
            out.append(price)
    return tuple(out)


def _evidence_state(value: Any) -> tuple[str, float]:
    if isinstance(value, Mapping):
        state = str(
            value.get("evidence_state")
            or value.get("state")
            or "UNKNOWN"
        ).upper().strip()
        raw_confidence = value.get("confidence")
        try:
            confidence = float(raw_confidence)
        except (TypeError, ValueError):
            confidence = 0.5
    else:
        state = str(value or "UNKNOWN").upper().strip()
        confidence = 0.5
    if not math.isfinite(confidence):
        confidence = 0.0
    return state, max(0.0, min(1.0, confidence))


class V19NativeAutoDispatcher:
    """Fail-closed World Brain -> promoted ZEUS native execution dispatcher.

    This class does not infer trading logic and does not arm authority. It only
    validates the external plugin handoff and, when every persisted promotion/
    strategy/authority gate is already satisfied, calls the runtime's native
    execution boundary.
    """

    def __init__(self, world_brain: V19WorldBrainBridge) -> None:
        self.world_brain = world_brain
        self._last: dict[str, Any] = {
            "status": "BLOCKED",
            "blockers": ["NATIVE_AUTO_NOT_EVALUATED"],
            "broker_writes": 0,
        }

    @staticmethod
    def _dispatch_key(
        *,
        plugin_version: str,
        generated_at_utc: str,
        symbol: str,
        timeframe: str,
        direction: str,
        stop: float,
        targets: tuple[float, ...],
        horizon_lane: str = "INTRADAY",
    ) -> str:
        payload = {
            "plugin_version": plugin_version,
            "generated_at_utc": generated_at_utc,
            "symbol": symbol,
            "timeframe": timeframe,
            "direction": direction,
            "stop": stop,
            "targets": list(targets),
            "horizon_lane": horizon_lane,
            "strategy_id": STRATEGY_ID,
        }
        raw = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
        )
        return "WB-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def evaluate(self, runtime: Any) -> dict[str, Any]:
        world = self.world_brain.snapshot()
        policy = runtime.execution_acceptance_policy.load()
        physical = runtime.physical_execution_snapshot()
        authority = dict(physical.get("authority") or {})
        blockers: list[str] = []

        if not policy.acceptance_armed:
            blockers.append("V3_ACCEPTANCE_ARM_OFF")
        if not policy.journey_auto_promoted:
            blockers.append("V3_JOURNEY_AUTO_NOT_PROMOTED")
        if not world.get("plugin_connected"):
            blockers.append("WORLD_BRAIN_NOT_CONNECTED")
        elif not world.get("fresh"):
            blockers.append("WORLD_BRAIN_STALE")

        outputs = dict(world.get("outputs") or {})
        horizon_lane = str(outputs.get("horizon_lane") or "INTRADAY").upper().strip()
        if horizon_lane not in HORIZON_LANES:
            blockers.append("WORLD_BRAIN_HORIZON_INVALID")
        if (
            str(physical.get("environment") or "").upper() != "DEMO"
            or not bool(physical.get("binding_matches_current_account"))
        ):
            blockers.append("V3_AUTO_DEMO_ACCOUNT_NOT_VERIFIED")
        posture = str(outputs.get("entry_posture") or "").upper().strip()
        if posture not in ENTER_POSTURES:
            blockers.append(
                "WORLD_BRAIN_ENTRY_POSTURE_NOT_ENTER"
                if posture
                else "WORLD_BRAIN_ENTRY_POSTURE_MISSING"
            )

        direction = str(
            outputs.get("directional_thesis") or ""
        ).upper().strip()
        if direction not in {"BUY", "SELL"}:
            blockers.append("WORLD_BRAIN_DIRECTION_INVALID")

        evidence_state, confidence = _evidence_state(
            outputs.get("confidence/evidence_state")
        )
        if evidence_state not in SUPPORTED_EVIDENCE:
            blockers.append(
                f"WORLD_BRAIN_EVIDENCE_NOT_SUPPORTED:{evidence_state}"
            )

        symbol = str(world.get("canonical_symbol") or "").upper().strip()
        timeframe_raw = str(world.get("timeframe") or "").upper().strip()
        if not symbol:
            blockers.append("WORLD_BRAIN_SYMBOL_MISSING")
        try:
            timeframe = Timeframe(timeframe_raw)
        except Exception:
            timeframe = None
            blockers.append("WORLD_BRAIN_TIMEFRAME_INVALID")

        stop = _price(outputs.get("invalidation"))
        if stop is None:
            blockers.append("WORLD_BRAIN_INVALIDATION_PRICE_MISSING")
        targets = _destinations(outputs.get("destination_map"))

        # PR115 source reconciliation: the plugin and canonical state must
        # contain the same immutable, source-identical proposal. The legacy
        # read-only V0.6 research state cannot authorise an order.
        decision_id = str(outputs.get("decision_id") or "").strip()
        if len(decision_id) < 8:
            blockers.append("WORLD_BRAIN_DECISION_ID_MISSING")
        try:
            canonical = runtime.world_brain.snapshot(symbol) if symbol else {}
        except Exception:
            canonical = {}
        if str(canonical.get("data_status") or "") != "FRESH":
            blockers.append("WORLD_BRAIN_CANONICAL_DATA_NOT_FRESH")
        if str(canonical.get("execution_authority") or "") != "AUTO_ELIGIBLE":
            blockers.append("WORLD_BRAIN_CANONICAL_NOT_AUTO_ELIGIBLE")
        if canonical.get("research_flags"):
            blockers.append("WORLD_BRAIN_CANONICAL_RESEARCH_ONLY")
        if not decision_id or str(canonical.get("decision_id") or "") != decision_id:
            blockers.append("WORLD_BRAIN_DECISION_ID_MISMATCH")
        plan = canonical.get("auto_proposal")
        if not isinstance(plan, Mapping):
            blockers.append("WORLD_BRAIN_CANONICAL_PROPOSAL_MISSING")
        elif (
            str(plan.get("direction") or "").upper() != direction
            or str(plan.get("symbol") or "").upper() != symbol
            or str(plan.get("timeframe") or "").upper() != timeframe_raw
            or str(plan.get("horizon_lane") or "").upper() != horizon_lane
            or _price(plan.get("stop")) != stop
            or _destinations(plan.get("targets")) != targets
        ):
            blockers.append("WORLD_BRAIN_CANONICAL_PROPOSAL_MISMATCH")

        rule = None
        if symbol:
            rule = runtime.strategy_portfolio.rules().get(
                f"{STRATEGY_ID}::{symbol}"
            )
        if rule is None:
            blockers.append("V3_NATIVE_STRATEGY_RULE_MISSING")
        elif rule.mode.value != "EXECUTE":
            blockers.append(
                f"V3_NATIVE_STRATEGY_NOT_EXECUTE:{rule.mode.value}"
            )
        else:
            if not rule.enabled_timeframes:
                blockers.append("V3_NATIVE_TIMEFRAME_SCOPE_NOT_EXPLICIT")
            elif (
                timeframe is not None
                and timeframe.value not in set(rule.enabled_timeframes)
            ):
                blockers.append("V3_NATIVE_TIMEFRAME_NOT_ENABLED")
            if not rule.enabled_horizons:
                blockers.append("V3_NATIVE_HORIZON_SCOPE_NOT_EXPLICIT")
            elif horizon_lane not in set(rule.enabled_horizons):
                blockers.append("V3_NATIVE_HORIZON_NOT_ENABLED")

        if not bool(authority.get("native_auto_effective")):
            blockers.append("V3_NATIVE_AUTO_AUTHORITY_OFF")

        generated = str(world.get("last_output_at_utc") or "")
        plugin_version = str(world.get("plugin_version") or "")
        dispatch_key = None
        if (
            symbol
            and timeframe is not None
            and direction in {"BUY", "SELL"}
            and stop is not None
            and generated
            and horizon_lane in HORIZON_LANES
        ):
            dispatch_key = self._dispatch_key(
                plugin_version=plugin_version,
                generated_at_utc=generated,
                symbol=symbol,
                timeframe=timeframe.value,
                direction=direction,
                stop=stop,
                targets=targets,
                horizon_lane=horizon_lane,
            )

        return {
            "status": "READY" if not blockers else "BLOCKED",
            "blockers": list(dict.fromkeys(blockers)),
            "strategy_id": STRATEGY_ID,
            "symbol": symbol or None,
            "timeframe": (
                None if timeframe is None else timeframe.value
            ),
            "direction": direction or None,
            "horizon_lane": horizon_lane,
            "decision_id": decision_id or None,
            "entry_posture": posture or None,
            "evidence_state": evidence_state,
            "confidence": confidence,
            "stop": stop,
            "targets": list(targets),
            "dispatch_key": dispatch_key,
            "world_brain": {
                "status": world.get("status"),
                "plugin_version": world.get("plugin_version"),
                "last_output_at_utc": world.get("last_output_at_utc"),
                "fresh": world.get("fresh"),
            },
            "strategy_rule": (
                None
                if rule is None
                else {
                    "mode": rule.mode.value,
                    "enabled_horizons": list(rule.enabled_horizons),
                    "enabled_timeframes": list(rule.enabled_timeframes),
                }
            ),
            "journey_auto_promoted": bool(
                policy.journey_auto_promoted
            ),
            "journey_live_auto_promoted": bool(
                getattr(policy, "journey_live_auto_promoted", False)
            ),
            "native_auto_authority_effective": bool(
                authority.get("native_auto_effective")
            ),
            "broker_writes": 0,
        }

    def tick(self, runtime: Any) -> dict[str, Any]:
        """Advice only. Acceptance can be armed. This path does not call the broker."""
        evaluated = self.evaluate(runtime)
        if evaluated["status"] != "READY":
            self._last = evaluated
            return dict(evaluated)
        advice = {
            **evaluated,
            "status": "ADVICE",
            "advice": "Native auto does not send. Only the desk auto sends. Nothing was sent.",
            "broker_writes": 0,
        }
        self._last = advice
        return dict(advice)

    def snapshot(self, runtime: Any) -> dict[str, Any]:
        current = self.evaluate(runtime)
        return {
            **current,
            "last_tick": dict(self._last),
            "authority": "PROMOTION_AND_RISK_GATED_NATIVE_AUTO",
            "broker_writes": 0,
        }


__all__ = [
    "ENTER_POSTURES",
    "STRATEGY_ID",
    "SUPPORTED_EVIDENCE",
    "V19NativeAutoDispatcher",
]
