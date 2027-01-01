from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
from threading import RLock
from typing import Any, Iterable, Mapping



SCHEMA_VERSION = "ZEUS3_V19_TRAILING_V0_1"
FIXED_DISTANCE_TRAIL = "FIXED_DISTANCE_TRAIL"
STRUCTURAL_SWING_TRAIL = "STRUCTURAL_SWING_TRAIL"
ACHIEVED_R_PROTECTION = "ACHIEVED_R_PROTECTION"
DESTINATION_AWARE_TRAIL = "DESTINATION_AWARE_TRAIL"
SIERRA_WEAKENING_STRUCTURAL_TRAIL = "SIERRA_WEAKENING_STRUCTURAL_TRAIL"
PRICE_SIERRA_AUCTION_FAILURE_EXIT = "PRICE_SIERRA_AUCTION_FAILURE_EXIT"
OWNER_CUSTOM_TRAIL = "OWNER_CUSTOM_TRAIL"
TRAIL_MODES = (
    FIXED_DISTANCE_TRAIL,
    STRUCTURAL_SWING_TRAIL,
    ACHIEVED_R_PROTECTION,
    DESTINATION_AWARE_TRAIL,
    SIERRA_WEAKENING_STRUCTURAL_TRAIL,
    PRICE_SIERRA_AUCTION_FAILURE_EXIT,
    OWNER_CUSTOM_TRAIL,
)
AUTO_EXECUTION_ELIGIBLE = {ACHIEVED_R_PROTECTION}
SHADOW_ONLY = {
    FIXED_DISTANCE_TRAIL,
    STRUCTURAL_SWING_TRAIL,
    DESTINATION_AWARE_TRAIL,
    SIERRA_WEAKENING_STRUCTURAL_TRAIL,
    PRICE_SIERRA_AUCTION_FAILURE_EXIT,
    OWNER_CUSTOM_TRAIL,
}
OPEN_STATUSES = {"OPEN", "PARTIALLY_FILLED"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _finite(value: Any) -> float | None:
    if value in {None, ""}:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _normalize_side(value: Any) -> str | None:
    side = str(value or "").upper().strip()
    if side in {"BUY", "LONG"}:
        return "LONG"
    if side in {"SELL", "SHORT"}:
        return "SHORT"
    return None


def _validate_locks(rows: Iterable[Iterable[Any]]) -> tuple[tuple[float, float], ...]:
    out: list[tuple[float, float]] = []
    previous_trigger = float("-inf")
    previous_lock = float("-inf")
    for raw in rows:
        pair = tuple(raw)
        if len(pair) != 2:
            raise ValueError("each achieved-R lock must be [trigger_r, lock_r]")
        trigger = _finite(pair[0])
        lock = _finite(pair[1])
        if trigger is None or lock is None:
            raise ValueError("achieved-R trigger/lock values must be finite")
        if trigger <= 0:
            raise ValueError("achieved-R trigger must be > 0")
        if lock >= trigger:
            raise ValueError("achieved-R lock must remain below its trigger")
        if trigger <= previous_trigger:
            raise ValueError("achieved-R triggers must be strictly increasing")
        if lock < previous_lock:
            raise ValueError("achieved-R locks must never loosen as triggers rise")
        previous_trigger = trigger
        previous_lock = lock
        out.append((trigger, lock))
    return tuple(out)


def _command_id(plan_id: str, trigger_r: float, lock_r: float) -> str:
    raw = f"{SCHEMA_VERSION}|{plan_id}|{trigger_r:.12g}|{lock_r:.12g}"
    return "V19TRAIL-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:28]


@dataclass(frozen=True)
class TrailEvaluation:
    plan_id: str
    mode: str
    status: str
    current_r: float | None = None
    trigger_r: float | None = None
    lock_r: float | None = None
    proposed_stop: float | None = None
    broker_writes: int = 0
    reason: str | None = None
    command_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "mode": self.mode,
            "status": self.status,
            "current_r": self.current_r,
            "trigger_r": self.trigger_r,
            "lock_r": self.lock_r,
            "proposed_stop": self.proposed_stop,
            "broker_writes": self.broker_writes,
            "reason": self.reason,
            "command_id": self.command_id,
        }


class V19TrailingManager:
    """Persistent V1.9 trailing policy over the proven lifecycle management path.

    Only deterministic achieved-R protection is auto-write eligible in V0.1.
    Structural and destination-aware modes remain persisted research/shadow
    selections until separately promoted by evidence. This class never creates
    an alternative MT5 writer; broker writes go through the existing lifecycle
    coordinator with deterministic command ids and MANAGEMENT_AUTO authority.
    """

    def __init__(self, *, root: Path | str | None = None) -> None:
        if root is None:
            if os.name == "nt":
                base = Path(
                    os.environ.get(
                        "LOCALAPPDATA",
                        Path.home() / "AppData" / "Local",
                    )
                )
                root_path = base / "ZEUS_2_0" / "alpha4"
            else:
                root_path = Path(
                    os.environ.get(
                        "ZEUS2_DATA_HOME",
                        Path.home() / ".zeus2" / "alpha4",
                    )
                )
        else:
            root_path = Path(root)
        self.root = root_path
        self.state_dir = root_path / "state"
        self.audit_dir = root_path / "audit"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.audit_dir.mkdir(parents=True, exist_ok=True)
        self.state_path = self.state_dir / "v19_trailing_management.json"
        self.audit_path = self.audit_dir / "v19_trailing_management.jsonl"
        self._lock = RLock()
        self._state = self._load()

    def _load(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"schema_version": SCHEMA_VERSION, "plans": {}}
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return {"schema_version": SCHEMA_VERSION, "plans": {}}
        plans = raw.get("plans") if isinstance(raw, Mapping) else None
        return {
            "schema_version": SCHEMA_VERSION,
            "plans": dict(plans) if isinstance(plans, Mapping) else {},
        }

    def _save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._state, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(self.state_path)

    def _audit(self, event: str, payload: Mapping[str, Any]) -> None:
        previous_hash = None
        if self.audit_path.is_file():
            try:
                last = self.audit_path.read_text(encoding="utf-8-sig").splitlines()[-1]
                previous_hash = json.loads(last).get("record_hash")
            except Exception:
                previous_hash = "AUDIT_TAIL_UNREADABLE"
        record = {
            "schema_version": SCHEMA_VERSION,
            "recorded_at_utc": _now(),
            "event": str(event),
            "previous_record_hash": previous_hash,
            **dict(payload),
        }
        canonical = json.dumps(record, sort_keys=True, separators=(",", ":"))
        record["record_hash"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        with self.audit_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "schema_version": SCHEMA_VERSION,
                "auto_execution_eligible_modes": sorted(AUTO_EXECUTION_ELIGIBLE),
                "shadow_only_modes": sorted(SHADOW_ONLY),
                "plans": json.loads(json.dumps(self._state["plans"])),
                "broker_writes": 0,
            }

    def configure(
        self,
        *,
        plan_id: str,
        mode: str,
        achieved_r_locks: Iterable[Iterable[Any]] = (),
    ) -> dict[str, Any]:
        pid = str(plan_id or "").strip()
        if not pid:
            raise ValueError("plan_id is required")
        mode_key = str(mode or "").upper().strip()
        if mode_key not in TRAIL_MODES:
            raise ValueError(f"unsupported trailing mode: {mode_key}")
        locks = _validate_locks(achieved_r_locks)
        if mode_key == ACHIEVED_R_PROTECTION and not locks:
            raise ValueError("ACHIEVED_R_PROTECTION requires an explicit owner R-lock ladder")
        if mode_key in SHADOW_ONLY and locks:
            raise ValueError("achieved-R locks are only valid for ACHIEVED_R_PROTECTION")
        with self._lock:
            old = dict(self._state["plans"].get(pid) or {})
            row = {
                "plan_id": pid,
                "mode": mode_key,
                "achieved_r_locks": [list(x) for x in locks],
                "armed": False,
                "execution_status": (
                    "OWNER_CONFIGURED_EXECUTABLE"
                    if mode_key in AUTO_EXECUTION_ELIGIBLE
                    else "SHADOW_ONLY_UNVALIDATED"
                ),
                "applied_step_indexes": [],
                "missed_step_indexes": [],
                "failed_step_indexes": [],
                "last_evaluation": None,
                "last_management_result": None,
                "updated_at_utc": _now(),
            }
            if (
                old.get("mode") == mode_key
                and old.get("achieved_r_locks") == row["achieved_r_locks"]
            ):
                row["applied_step_indexes"] = list(old.get("applied_step_indexes") or [])
                row["missed_step_indexes"] = list(old.get("missed_step_indexes") or [])
                row["failed_step_indexes"] = list(old.get("failed_step_indexes") or [])
            self._state["plans"][pid] = row
            self._save()
            self._audit(
                "TRAIL_POLICY_CONFIGURED",
                {
                    "plan_id": pid,
                    "mode": mode_key,
                    "achieved_r_locks": row["achieved_r_locks"],
                    "armed": False,
                    "broker_writes": 0,
                },
            )
            return dict(row)

    def arm(self, *, plan_id: str, armed: bool) -> dict[str, Any]:
        pid = str(plan_id or "").strip()
        with self._lock:
            row = self._state["plans"].get(pid)
            if not isinstance(row, dict):
                raise KeyError(f"trailing policy is not configured for plan {pid}")
            if bool(armed) and str(row.get("mode")) in SHADOW_ONLY:
                raise PermissionError("selected trailing mode is SHADOW_ONLY_UNVALIDATED")
            row["armed"] = bool(armed)
            row["updated_at_utc"] = _now()
            self._save()
            self._audit(
                "TRAIL_POLICY_ARMED" if armed else "TRAIL_POLICY_DISARMED",
                {"plan_id": pid, "mode": row.get("mode"), "broker_writes": 0},
            )
            return dict(row)

    @staticmethod
    def _authority_effective(bridge: Any) -> bool:
        snap = bridge.authority_snapshot(refresh=True)
        if not isinstance(snap, Mapping):
            return False
        if bool(snap.get("live_physical_lock")):
            return False
        if "management_effective" in snap:
            return bool(snap.get("management_effective"))
        commercial = snap.get("commercial")
        if isinstance(commercial, Mapping):
            lanes = commercial.get("lanes")
        else:
            lanes = snap.get("lanes")
        row = lanes.get("MANAGEMENT_AUTO") if isinstance(lanes, Mapping) else None
        return bool(row.get("effective")) if isinstance(row, Mapping) else False

    @staticmethod
    def _lifecycle(runtime: Any, plan_id: str) -> dict[str, Any]:
        payload = runtime.reconcile_physical_plan(str(plan_id))
        row = payload.get("lifecycle") if isinstance(payload, Mapping) else None
        if not isinstance(row, Mapping):
            raise RuntimeError("reconciliation did not return lifecycle truth")
        return dict(row)

    def _record_eval(
        self,
        pid: str,
        evaluation: TrailEvaluation,
        *,
        management: Mapping[str, Any] | None = None,
    ) -> None:
        with self._lock:
            row = self._state["plans"].get(pid)
            if not isinstance(row, dict):
                return
            row["last_evaluation"] = evaluation.to_dict()
            if management is not None:
                row["last_management_result"] = dict(management)
            row["updated_at_utc"] = _now()
            self._save()

    def evaluate_plan(self, runtime: Any, plan_id: str) -> TrailEvaluation:
        pid = str(plan_id or "").strip()
        with self._lock:
            cfg = dict(self._state["plans"].get(pid) or {})
        if not cfg:
            return TrailEvaluation(pid, "UNCONFIGURED", "UNCONFIGURED", reason="NO_TRAIL_POLICY")
        mode = str(cfg.get("mode") or "")
        if not bool(cfg.get("armed")):
            ev = TrailEvaluation(pid, mode, "DISARMED", reason="OWNER_TRAIL_POLICY_NOT_ARMED")
            self._record_eval(pid, ev)
            return ev
        if mode in SHADOW_ONLY:
            ev = TrailEvaluation(pid, mode, "SHADOW_ONLY", reason="MODE_NOT_PROMOTED_FOR_AUTO_EXECUTION")
            self._record_eval(pid, ev)
            return ev

        lifecycle = self._lifecycle(runtime, pid)
        status = str(lifecycle.get("status") or "").upper()
        if status not in OPEN_STATUSES:
            ev = TrailEvaluation(pid, mode, "NO_OPEN_POSITION", reason=f"LIFECYCLE_{status or 'UNKNOWN'}")
            self._record_eval(pid, ev)
            return ev

        fill = _finite(lifecycle.get("fill_price"))
        initial_stop = _finite(lifecycle.get("initial_stop"))
        current_stop = _finite(lifecycle.get("current_stop"))
        side = _normalize_side(lifecycle.get("side"))
        symbol = str(lifecycle.get("canonical_symbol") or "").upper().strip()
        if fill is None or initial_stop is None or side is None or not symbol:
            ev = TrailEvaluation(
                pid,
                mode,
                "BLOCKED_TRUTH_INCOMPLETE",
                reason="FILL_INITIAL_STOP_SIDE_OR_SYMBOL_UNAVAILABLE",
            )
            self._record_eval(pid, ev)
            return ev
        risk = abs(fill - initial_stop)
        if risk <= 0:
            ev = TrailEvaluation(pid, mode, "BLOCKED_TRUTH_INCOMPLETE", reason="INITIAL_RISK_DISTANCE_INVALID")
            self._record_eval(pid, ev)
            return ev

        quote = runtime.quote_snapshot(symbol, ensure_fresh=True)
        exit_price = _finite(quote.get("bid" if side == "LONG" else "ask"))
        if exit_price is None:
            ev = TrailEvaluation(pid, mode, "BLOCKED_QUOTE_UNAVAILABLE", reason="EXECUTION_SIDE_QUOTE_UNAVAILABLE")
            self._record_eval(pid, ev)
            return ev
        current_r = (exit_price - fill) / risk if side == "LONG" else (fill - exit_price) / risk

        locks = tuple((float(a), float(b)) for a, b in (cfg.get("achieved_r_locks") or ()))
        applied = {int(x) for x in (cfg.get("applied_step_indexes") or ())}
        missed = {int(x) for x in (cfg.get("missed_step_indexes") or ())}
        failed = {int(x) for x in (cfg.get("failed_step_indexes") or ())}
        reached_failed = [
            (idx, trigger, lock)
            for idx, (trigger, lock) in enumerate(locks)
            if current_r >= trigger and idx in failed
        ]
        if reached_failed:
            idx, trigger_r, lock_r = reached_failed[-1]
            ev = TrailEvaluation(
                pid,
                mode,
                "FAILED_STEP_LATCHED_OWNER_ACTION_REQUIRED",
                current_r=current_r,
                trigger_r=trigger_r,
                lock_r=lock_r,
                reason="PREVIOUS_MANAGEMENT_FAILURE_OR_UNKNOWN_AFTER_ATTEMPT",
            )
            self._record_eval(pid, ev)
            return ev
        eligible = [
            (idx, trigger, lock)
            for idx, (trigger, lock) in enumerate(locks)
            if current_r >= trigger
            and idx not in applied
            and idx not in missed
            and idx not in failed
        ]
        if not eligible:
            ev = TrailEvaluation(
                pid,
                mode,
                "NO_NEW_TRIGGER",
                current_r=current_r,
                reason="NO_UNAPPLIED_R_LOCK_REACHED",
            )
            self._record_eval(pid, ev)
            return ev

        idx, trigger_r, lock_r = eligible[-1]
        proposed = fill + lock_r * risk if side == "LONG" else fill - lock_r * risk
        baseline = current_stop if current_stop is not None else initial_stop
        plain = "BUY" if side == "LONG" else "SELL"
        raw_ticket = lifecycle.get("broker_position_id") or lifecycle.get("ticket") or lifecycle.get("position_id") or 0
        try:
            owned_id = int(raw_ticket or 0)
        except (TypeError, ValueError):
            owned_id = 0
        from zeus3.v19.desk_rules import manager_owns_ticket, note_owned, refuse_wider

        if owned_id > 0 and manager_owns_ticket(owned_id):
            note_owned(owned_id, "trail")
            ev = TrailEvaluation(
                pid,
                mode,
                "ADVICE",
                current_r=current_r,
                trigger_r=trigger_r,
                lock_r=lock_r,
                proposed_stop=proposed,
                broker_writes=0,
                reason="MANAGER_OWNS_TICKET",
            )
            self._record_eval(pid, ev)
            return ev
        if refuse_wider(owned_id, plain, fill, baseline, proposed):
            ev = TrailEvaluation(
                pid,
                mode,
                "REFUSED_WIDER",
                current_r=current_r,
                trigger_r=trigger_r,
                lock_r=lock_r,
                proposed_stop=proposed,
                broker_writes=0,
                reason="STOP_WOULD_BE_WIDER",
            )
            self._record_eval(pid, ev)
            return ev
        tightens = proposed > baseline if side == "LONG" else proposed < baseline
        if not tightens:
            with self._lock:
                row = self._state["plans"][pid]
                done = set(int(x) for x in row.get("applied_step_indexes") or ())
                done.update(j for j, _, _ in eligible if j <= idx)
                row["applied_step_indexes"] = sorted(done)
                self._save()
            ev = TrailEvaluation(
                pid,
                mode,
                "ALREADY_PROTECTED",
                current_r=current_r,
                trigger_r=trigger_r,
                lock_r=lock_r,
                proposed_stop=proposed,
                reason="BROKER_STOP_ALREADY_EQUAL_OR_TIGHTER",
            )
            self._record_eval(pid, ev)
            return ev

        valid_now = proposed < exit_price if side == "LONG" else proposed > exit_price
        if not valid_now:
            with self._lock:
                row = self._state["plans"][pid]
                gone = set(int(x) for x in row.get("missed_step_indexes") or ())
                gone.add(idx)
                row["missed_step_indexes"] = sorted(gone)
                self._save()
            ev = TrailEvaluation(
                pid,
                mode,
                "MISSED_TRIGGER_FAIL_CLOSED",
                current_r=current_r,
                trigger_r=trigger_r,
                lock_r=lock_r,
                proposed_stop=proposed,
                reason="PRICE_ALREADY_THROUGH_PROPOSED_STOP",
            )
            self._record_eval(pid, ev)
            self._audit("TRAIL_TRIGGER_MISSED", {**ev.to_dict(), "broker_writes": 0})
            return ev

        bridge = runtime._ensure_physical_execution_bridge(require_acceptance_armed=False)
        if not self._authority_effective(bridge):
            ev = TrailEvaluation(
                pid,
                mode,
                "WAITING_MANAGEMENT_AUTHORITY",
                current_r=current_r,
                trigger_r=trigger_r,
                lock_r=lock_r,
                proposed_stop=proposed,
                reason="MANAGEMENT_AUTO_NOT_AUTHORIZED",
            )
            self._record_eval(pid, ev)
            return ev

        command_id = _command_id(pid, trigger_r, lock_r)
        result = bridge.manage(
            command_id=command_id,
            plan_id=pid,
            action="MODIFY_POSITION",
            stop_loss=proposed,
            reason=f"V19_TRAIL:{mode}:TRIGGER_{trigger_r:g}R_LOCK_{lock_r:g}R",
        )
        writes = int(result.get("broker_writes") or 0)
        ok = bool(result.get("ok"))
        duplicate = bool(result.get("duplicate"))
        status_out = "APPLIED" if ok else "MANAGEMENT_FAILED_NO_AUTO_RETRY"
        if ok:
            with self._lock:
                row = self._state["plans"][pid]
                done = set(int(x) for x in row.get("applied_step_indexes") or ())
                done.update(j for j, _, _ in eligible if j <= idx)
                row["applied_step_indexes"] = sorted(done)
                self._save()
        else:
            with self._lock:
                row = self._state["plans"][pid]
                latched = set(int(x) for x in row.get("failed_step_indexes") or ())
                latched.add(idx)
                row["failed_step_indexes"] = sorted(latched)
                self._save()
        ev = TrailEvaluation(
            pid,
            mode,
            status_out,
            current_r=current_r,
            trigger_r=trigger_r,
            lock_r=lock_r,
            proposed_stop=proposed,
            broker_writes=writes,
            reason=(
                "DUPLICATE_CONFIRMED_SUCCESS"
                if duplicate and ok
                else str(result.get("reason") or "")
            ),
            command_id=command_id,
        )
        self._record_eval(pid, ev, management=result)
        self._audit(
            "TRAIL_MANAGEMENT_RESULT",
            {**ev.to_dict(), "management_ok": ok, "duplicate": duplicate},
        )
        return ev

    def tick(self, runtime: Any) -> dict[str, Any]:
        with self._lock:
            plan_ids = [
                str(pid)
                for pid, row in self._state["plans"].items()
                if isinstance(row, Mapping) and bool(row.get("armed"))
            ]
        results: list[dict[str, Any]] = []
        broker_writes = 0
        for pid in plan_ids:
            try:
                row = self.evaluate_plan(runtime, pid)
            except Exception as exc:
                cfg = self._state["plans"].get(pid) or {}
                row = TrailEvaluation(
                    pid,
                    str(cfg.get("mode") or "UNKNOWN"),
                    "EVALUATION_ERROR_FAIL_CLOSED",
                    reason=f"{type(exc).__name__}: {exc}",
                )
                self._record_eval(pid, row)
                self._audit(
                    "TRAIL_EVALUATION_ERROR",
                    {**row.to_dict(), "broker_writes": 0},
                )
            results.append(row.to_dict())
            broker_writes += int(row.broker_writes)
        return {
            "schema_version": SCHEMA_VERSION,
            "evaluated": len(results),
            "results": results,
            "broker_writes": broker_writes,
        }


__all__ = [
    "ACHIEVED_R_PROTECTION",
    "AUTO_EXECUTION_ELIGIBLE",
    "FIXED_DISTANCE_TRAIL",
    "DESTINATION_AWARE_TRAIL",
    "SCHEMA_VERSION",
    "SHADOW_ONLY",
    "SIERRA_WEAKENING_STRUCTURAL_TRAIL",
    "PRICE_SIERRA_AUCTION_FAILURE_EXIT",
    "OWNER_CUSTOM_TRAIL",
    "STRUCTURAL_SWING_TRAIL",
    "TRAIL_MODES",
    "TrailEvaluation",
    "V19TrailingManager",
]
