from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4
from threading import RLock
from time import monotonic
from typing import Any

from zeus3.broker.terminal_discovery import select_running_mt5_terminal
from zeus3.broker.worker_process import MT5WorkerConfig, SubprocessMT5ReadClient
from zeus3.chart.service import ChartProjectionService
from zeus3.chart.risk_planner import build_risk_plan
from zeus3.chart.trigger_timeline import ManualTriggerTimeline
from zeus3.chart.manual_alerts import ManualAlertEngine
from zeus3.chart.news_risk import NewsRiskService
from zeus3.chart.manual_journal import ManualTradeJournal
from zeus3.chart.trade_coach import TradeCoachEngine
from zeus3.legacy_adapters.sierra_flow import V3SierraFlowBridge
from zeus3.chart.open_trade_management import build_open_trade_management
from zeus3.contracts.events import EventEnvelope, EventType
from zeus3.contracts.market_data import Timeframe
from zeus3.core.event_bus import AsyncEventBus
from zeus3.instruments.live_mapping import build_runtime_mappings
from zeus3.market_data.clock import infer_feed_clock_offset
from zeus3.market_data.live_service import MarketDataCore
from zeus3.market_data.runtime import MarketDataRuntime
from zeus3.market_data.subscriptions import SubscriptionPriority
from zeus3.research.active_event_evidence import ActiveEventEvidenceRecorder
from zeus3.research.universe_active_event_monitor import UniverseActiveEventMonitor
from zeus3.research.trade_coach_evidence import TradeCoachEvidenceJournal
from zeus3.research.runtime_continuity import RuntimeContinuityMonitor
from zeus3.research.trade_coach_outcomes import TradeCoachOutcomeRecorder
from zeus3.research.strategy_shadow_ledger import V3StrategyShadowLedger
from zeus3.research.sierra_journey_evidence import SierraJourneyEvidenceRecorder
from zeus3.research.journey_engine import JourneyEngine
from zeus3.research.journey_episode import JourneyEpisodeTracker
from zeus3.research.integrity import (
    acquire_research_writer_lease,
    recover_research_generation,
)
from zeus3.legacy_adapters.trade_desk_projection import project_v3_trade_desk
from zeus3.legacy_adapters.execution_truth import (
    execution_risk_truth,
    scope_execution_truth_to_broker_account,
)
from zeus3.legacy_adapters.strategy_performance import broker_strategy_performance
from zeus3.execution.production_state import (
    V3ExecutionAcceptanceBindingStore,
    V3ExecutionAcceptancePolicy,
    V3ExecutionAcceptancePolicyStore,
    V3ExecutionEquityGuardStore,
    V3ExecutionIntentStore,
)
from zeus3.execution.scanner_policy import V3MarketScannerPolicyStore
from zeus3.execution.portfolio_candidates import V3PortfolioCandidateRegistry
from zeus3.execution.strategy_portfolio import V3StrategyPortfolioStore
from zeus3.execution.distance import trade_geometry_distance_truth
from zeus3.execution.order_semantics import (
    normalize_order_type,
    resolve_entry_for_order,
)
from zeus3.world_brain import WorldBrainStateStore
from zeus3.legacy_adapters.owner_manual_clean_bridge import (
    V3OwnerManualCleanBridge,
)
from zeus3.legacy_adapters.commercial_execution import (
    MANAGEMENT_PHRASE,
    NATIVE_AUTO_PHRASE,
    OWNER_MANUAL_PHRASE,
    V3CommercialExecutionBridge,
    disarm_persisted_execution_authority,
    persisted_management_history_snapshot,
)


@dataclass(frozen=True)
class ActiveChart:
    canonical_symbol: str
    timeframe: Timeframe


def _place_with_chart(worker: Any, symbol: str, order_type: str, entry: float | None, stop: float, specs: tuple[dict[str, Any], ...], risk_pct: float) -> dict[str, Any] | None:
    """Place on the chart's MetaTrader link. Starting a second link is what drops the first."""
    send = getattr(worker, "place_order", None)
    if not callable(send):
        return None
    target = 0.0
    for spec in specs:
        try:
            target = float(spec.get("value") or 0)
        except (TypeError, ValueError, AttributeError):
            continue
        if target > 0:
            break
    return send({
        "symbol": symbol,
        "order_type": order_type,
        "entry": entry,
        "stop": float(stop),
        "target": target,
        "risk_pct": float(risk_pct),
    })


class ChartHostRuntime:
    """Phase 3 read-only chart host over the accepted V3 data plane."""

    def __init__(
        self,
        *,
        worker: SubprocessMT5ReadClient,
        bus: AsyncEventBus,
        core: MarketDataCore,
        market_runtime: MarketDataRuntime,
        catalog: tuple[dict[str, Any], ...],
    ) -> None:
        self.worker = worker
        self.bus = bus
        self.core = core
        self.market_runtime = market_runtime
        self.catalog = catalog
        self._research_writer_lease = acquire_research_writer_lease()
        try:
            self._research_integrity = recover_research_generation(
                self._research_writer_lease
            )
        except Exception:
            self._research_writer_lease.release()
            raise
        self.projection = ChartProjectionService(core)
        self.trigger_timeline = ManualTriggerTimeline()
        self.manual_alerts = ManualAlertEngine()
        self.news_risk = NewsRiskService()
        self.manual_journal = ManualTradeJournal()
        self.trade_coach_evidence = TradeCoachEvidenceJournal()
        self.trade_coach = TradeCoachEngine(
            evidence_journal=self.trade_coach_evidence,
        )
        self.sierra_flow = V3SierraFlowBridge()
        self.runtime_continuity = RuntimeContinuityMonitor()
        self.trade_coach_outcomes = TradeCoachOutcomeRecorder()
        self.sierra_journey = SierraJourneyEvidenceRecorder()
        self.journey_episode = JourneyEpisodeTracker()
        self.journey_engine = JourneyEngine()
        self.execution_acceptance_policy = V3ExecutionAcceptancePolicyStore()
        self.execution_acceptance_binding = V3ExecutionAcceptanceBindingStore()
        # Manual-execution configuration cache is configuration truth only.
        # It is independent of broker/risk freshness and changes only when the
        # owner changes controls or account binding.
        self._owner_manual_policy_cache = self.execution_acceptance_policy.load()
        self._owner_manual_binding_cache = self.execution_acceptance_binding.load()
        self._owner_manual_authority_cache: dict[str, Any] = {
            "enabled": False,
            "binding": None,
        }
        self._startup_connection_gate: dict[str, Any] = {
            "checked": False,
            "binding_matches": False,
            "acceptance_reset": False,
        }
        self.execution_equity_guard = V3ExecutionEquityGuardStore()
        self.execution_intents = V3ExecutionIntentStore()
        self.market_scanner_policy = V3MarketScannerPolicyStore()
        self.portfolio_candidates = V3PortfolioCandidateRegistry()
        self.strategy_portfolio = V3StrategyPortfolioStore()
        self.strategy_shadow_ledger = V3StrategyShadowLedger()
        # Independent 24/7 strategy-shadow state. This must never reuse the
        # owner-visible chart Journey episode state across background symbols.
        self._strategy_shadow_coach = TradeCoachEngine()
        self._strategy_shadow_episode = JourneyEpisodeTracker(
            path=self.strategy_shadow_ledger.path.with_name(
                "strategy_journey_episode_24x7_shadow.jsonl"
            )
        )
        self._strategy_shadow_journey = JourneyEngine()
        self.world_brain = WorldBrainStateStore()
        self._physical_execution_bridge: V3CommercialExecutionBridge | None = None
        self._physical_execution_identity: tuple[int, str, str] | None = None
        self._owner_manual_clean_bridge: V3OwnerManualCleanBridge | None = None
        self._owner_manual_clean_identity: tuple[int, str, str] | None = None
        self._fast_broker_truth_dirty = False
        self._fast_owner_context_cache: dict[str, Any] | None = None
        self._fast_owner_pending_risk_pct = 0.0
        self._lock = RLock()
        self._active: ActiveChart | None = None
        self._active_tasks: tuple[str, ...] = ()
        self._trade_coach_outcome_tasks: dict[str, str] = {}
        self.evidence = ActiveEventEvidenceRecorder()
        self._evidence_subscriber_id = self.bus.subscribe(
            "active-event-evidence",
            self._on_evidence_event,
            max_coalesced_keys=64,
            max_critical_backlog=256,
        )
        self.universe_monitor = UniverseActiveEventMonitor(
            core=self.core,
            market_runtime=self.market_runtime,
            bus=self.bus,
            catalog=self.catalog,
            projection_observer=self._observe_strategy_shadow_projection,
        )
        # Persisted strategy rows may contain symbols outside the original
        # seven-market universe. Add them before the monitor starts.
        self.universe_monitor.ensure_symbols(
            rule.canonical_symbol
            for rule in self.strategy_portfolio.rules().values()
            if rule.mode.value != "OFF"
        )

    @classmethod
    def bootstrap(
        cls,
        *,
        terminal_path: str | None = None,
        expected_login: int | None = None,
        expected_server: str | None = None,
        expected_company: str | None = None,
    ) -> "ChartHostRuntime":
        selected = select_running_mt5_terminal(explicit_path=terminal_path)
        worker = SubprocessMT5ReadClient(
            MT5WorkerConfig(
                profile_id="PRIMARY_CHART",
                terminal_path=selected,
                expected_login=expected_login,
                expected_server=expected_server,
                expected_company=expected_company,
            )
        )
        worker.start()

        mappings, catalog = build_runtime_mappings(worker)
        mapped_quotes = []
        for row in catalog:
            if not row.get("mapped"):
                continue
            mapping = mappings[str(row["canonical_symbol"])]
            if not mapping.broker_symbol:
                continue
            try:
                mapped_quotes.append(worker.quote(mapping.broker_symbol))
            except Exception:
                continue
        calibration = infer_feed_clock_offset(mapped_quotes)

        bus = AsyncEventBus()
        core = MarketDataCore(
            worker=worker,
            mappings=mappings,
            publisher=bus.publish,
            broker_clock_offset_seconds=(
                calibration.offset_seconds if calibration.accepted else 0
            ),
        )
        runtime = MarketDataRuntime(
            core,
            loop_sleep_seconds=0.005,
            max_reads_per_cycle=8,
        )
        try:
            host = cls(
                worker=worker,
                bus=bus,
                core=core,
                market_runtime=runtime,
                catalog=catalog,
            )
        except Exception:
            try:
                runtime.stop()
            except Exception:
                pass
            try:
                bus.close()
            except Exception:
                pass
            try:
                worker.close()
            except Exception:
                pass
            raise
        # Fail closed on an account/terminal identity change before any
        # browser can re-enable manual/auto trading. The owner must explicitly
        # bind the new account and arm trading again.
        startup_account = worker.account_snapshot()
        startup_binding = host.execution_acceptance_binding.load()
        startup_terminal = str(worker.config.terminal_path or "")
        startup_binding_matches = bool(
            startup_binding
            and int(startup_binding.get("login") or 0) == int(startup_account.login)
            and str(startup_binding.get("server") or "") == str(startup_account.server)
            and str(startup_binding.get("terminal_path") or "") == startup_terminal
        )
        startup_policy = host.execution_acceptance_policy.load()
        startup_acceptance_reset = False
        if not startup_binding_matches and startup_policy.acceptance_armed:
            startup_policy = host.execution_acceptance_policy.set_acceptance_armed(False)
            startup_acceptance_reset = True
        with host._lock:
            host._owner_manual_policy_cache = startup_policy
            host._owner_manual_binding_cache = startup_binding
            host._owner_manual_authority_cache = {
                "enabled": False,
                "binding": None,
            }
            host._startup_connection_gate = {
                "checked": True,
                "binding_matches": startup_binding_matches,
                "acceptance_reset": startup_acceptance_reset,
                "login": int(startup_account.login),
                "server": str(startup_account.server),
                "terminal_path": startup_terminal,
            }

        # Journal process downtime explicitly before live scheduling resumes.
        # This never reconstructs missed events; it only records continuity truth.
        host.evidence.record_runtime_resume()
        host.universe_monitor.evidence.record_runtime_resume()
        host.evidence.record_runtime_heartbeat()
        host.universe_monitor.evidence.record_runtime_heartbeat()
        # Independent local heartbeat. This does not query MT5 and therefore
        # distinguishes PC/process continuity from market-data activity.
        host.runtime_continuity.start()
        # Read-only broker/account truth is part of the factual management
        # surface. Keep it on the single accepted MT5 worker/data plane.
        try:
            core.refresh_broker_truth()
        except Exception:
            pass
        runtime.add_broker_truth_watch(
            minimum_interval_seconds=1.0,
            task_id="BROKER_TRUTH_MANAGEMENT",
        )
        runtime.start()
        host.universe_monitor.start()
        return host

    @property
    def active(self) -> ActiveChart | None:
        with self._lock:
            return self._active

    def _point_size(self, symbol: str) -> float | None:
        try:
            spec = self.core.symbol_spec(symbol)
            point = getattr(spec, "point", None)
            if point is not None and float(point) > 0:
                return float(point)
        except Exception:
            pass
        return None

    def _enrich_research_context(self, payload: dict[str, Any]) -> dict[str, Any]:
        symbol = str(payload.get("canonical_symbol") or "").upper()
        if "news_risk" not in payload:
            payload["news_risk"] = self.news_risk.snapshot(symbol)

        sierra_direction = str(
            (payload.get("active_event") or {}).get("direction") or "NEUTRAL"
        )
        payload["sierra_flow"] = self.sierra_flow.snapshot(
            symbol,
            zeus_direction=sierra_direction,
        )
        active_event = dict(payload.get("active_event") or {})
        active_event["sierra_evidence_state"] = payload["sierra_flow"].get(
            "evidence_state",
            "SIERRA_UNAVAILABLE",
        )
        active_event["sierra_status"] = payload["sierra_flow"].get("state")
        payload["active_event"] = active_event
        return payload

    def _observe_trade_coach_research(self, payload: dict[str, Any]) -> None:
        payload["trade_coach"] = self.trade_coach.observe(payload)
        payload["journey_episode"] = self.journey_episode.observe(
            payload,
            payload["trade_coach"],
        )
        payload["journey_state"] = self.journey_engine.observe(
            payload,
            payload["trade_coach"],
        )
        case_id = self.trade_coach_outcomes.observe(
            payload,
            payload["trade_coach"],
            point_size=self._point_size(
                str(payload.get("canonical_symbol") or "")
            ),
        )
        payload["trade_coach_outcome_case_id"] = case_id
        if case_id is not None:
            self._sync_trade_coach_outcome_watches()

    def _record_projection(self, payload: dict[str, Any]) -> None:
        try:
            self._enrich_research_context(payload)
            if "trade_coach" not in payload:
                self._observe_trade_coach_research(payload)
            else:
                if "journey_episode" not in payload:
                    payload["journey_episode"] = self.journey_episode.observe(
                        payload,
                        payload["trade_coach"],
                    )
                if "journey_state" not in payload:
                    payload["journey_state"] = self.journey_engine.observe(
                        payload,
                        payload["trade_coach"],
                    )
            self.sierra_journey.observe(payload)
            self.evidence.record_runtime_heartbeat()
            self.evidence.observe(
                payload,
                point_size=self._point_size(str(payload.get("canonical_symbol") or "")),
            )
        except Exception as exc:
            self.evidence.note_error(exc)

    def _update_active_outcomes_with_recovery(self, symbol: str) -> None:
        rows = self.core.bars(symbol, Timeframe.M1, count=2000)
        self.evidence.update_outcomes(symbol, rows)
        window = self.evidence.required_history_window(symbol)
        if window is None:
            return

        start_utc, end_utc = window
        recovered_rows = self.core.refresh_bars_range(
            symbol,
            Timeframe.M1,
            start_utc=start_utc,
            end_utc=end_utc,
        )
        self.evidence.update_outcomes(symbol, recovered_rows)
        rows = self.core.bars(symbol, Timeframe.M1, count=2000)
        self.evidence.update_outcomes(symbol, rows)

    def _sync_trade_coach_outcome_watches(self) -> None:
        """Retain low-priority M1 evidence for unresolved non-universe cases.

        Active-chart and seven-market universe symbols already have an M1 data
        lane. Only unresolved cases outside those lanes receive a temporary
        15-second CONTEXT watch on the existing single scheduler/MT5 worker.
        """

        active = self.active
        active_symbol = None if active is None else active.canonical_symbol
        universe_symbols = {
            str(symbol).upper()
            for symbol in self.universe_monitor.symbols
        }
        unresolved = set(self.trade_coach_outcomes.unresolved_symbols())

        with self._lock:
            existing = dict(self._trade_coach_outcome_tasks)

        for symbol, task_id in existing.items():
            if (
                symbol not in unresolved
                or symbol == active_symbol
                or symbol in universe_symbols
            ):
                self.market_runtime.scheduler.remove(task_id)
                with self._lock:
                    self._trade_coach_outcome_tasks.pop(symbol, None)

        for symbol in sorted(unresolved):
            if (
                symbol == active_symbol
                or symbol in universe_symbols
            ):
                continue
            with self._lock:
                if symbol in self._trade_coach_outcome_tasks:
                    continue
            task_id = self.market_runtime.add_bars_watch(
                symbol,
                Timeframe.M1,
                priority=SubscriptionPriority.CONTEXT,
                minimum_interval_seconds=15.0,
                count=4,
                replace_cache=False,
                task_id=f"COACH_OUTCOME_M1:{symbol}",
            )
            with self._lock:
                self._trade_coach_outcome_tasks[symbol] = task_id

    def _update_trade_coach_outcomes_with_recovery(self, symbol: str) -> None:
        rows = self.core.bars(symbol, Timeframe.M1, count=2000)
        self.trade_coach_outcomes.update_outcomes(symbol, rows)
        window = self.trade_coach_outcomes.required_history_window(symbol)
        if window is None:
            self._sync_trade_coach_outcome_watches()
            return

        start_utc, end_utc = window
        recovered_rows = self.core.refresh_bars_range(
            symbol,
            Timeframe.M1,
            start_utc=start_utc,
            end_utc=end_utc,
        )
        self.trade_coach_outcomes.update_outcomes(symbol, recovered_rows)
        rows = self.core.bars(symbol, Timeframe.M1, count=2000)
        self.trade_coach_outcomes.update_outcomes(symbol, rows)
        self._sync_trade_coach_outcome_watches()

    def _on_evidence_event(self, event: EventEnvelope) -> None:
        timeframe = str((event.payload or {}).get("timeframe") or "")
        if timeframe != Timeframe.M1.value:
            return

        symbol = str(event.canonical_symbol or "").upper()
        if event.event_type is EventType.BAR_CLOSED:
            try:
                self._update_trade_coach_outcomes_with_recovery(symbol)
            except Exception as exc:
                self.trade_coach_outcomes.note_error(exc)

            active = self.active
            if active is not None and symbol == active.canonical_symbol:
                try:
                    self._update_active_outcomes_with_recovery(symbol)
                except Exception as exc:
                    self.evidence.note_error(exc)
            return

        active = self.active
        if (
            event.event_type is EventType.BAR_UPDATED
            and active is not None
            and symbol == active.canonical_symbol
        ):
            try:
                payload = self.projection.snapshot(
                    active.canonical_symbol,
                    active.timeframe,
                    count=420,
                )
                self._record_projection(payload)
            except Exception as exc:
                self.evidence.note_error(exc)

    def world_brain_snapshot(self, symbol: str) -> dict[str, Any]:
        return {
            "state": self.world_brain.snapshot(str(symbol).upper()),
            "health": self.world_brain.health(),
            "broker_writes": 0,
        }

    def update_world_brain_state(self, raw: dict[str, Any]) -> dict[str, Any]:
        return {
            "state": self.world_brain.update(dict(raw)),
            "health": self.world_brain.health(),
            "broker_writes": 0,
        }

    def mapped_catalog(self) -> tuple[dict[str, Any], ...]:
        return tuple(row for row in self.catalog if row.get("mapped"))

    def set_active(self, symbol: str, timeframe: Timeframe) -> ActiveChart:
        canonical = str(symbol).upper().strip()
        if not any(
            row.get("mapped") and row.get("canonical_symbol") == canonical
            for row in self.catalog
        ):
            raise RuntimeError(f"chart market is not mapped: {canonical}")

        # The universe shadow consumes this symbol's active-chart events/cache,
        # so suspend its duplicate polling before the high-priority chart lane
        # is primed.
        self.universe_monitor.set_active_chart_symbol(canonical)

        with self._lock:
            for task_id in self._active_tasks:
                self.market_runtime.scheduler.remove(task_id)

            # Prime cache synchronously before returning to the browser.
            self.core.refresh_symbol_spec(canonical)
            self.core.refresh_quote(canonical)
            self.core.refresh_bars(canonical, timeframe, count=420)

            # Fast Active Event is always based on M1, independent of the
            # timeframe the owner happens to be viewing.
            if timeframe is not Timeframe.M1:
                self.core.refresh_bars(canonical, Timeframe.M1, count=180)

            quote_task = self.market_runtime.add_quote_watch(
                canonical,
                priority=SubscriptionPriority.ACTIVE_CHART,
                minimum_interval_seconds=0.05,
                task_id=f"ACTIVE_CHART_QUOTE:{canonical}",
            )
            bars_task = self.market_runtime.add_bars_watch(
                canonical,
                timeframe,
                priority=SubscriptionPriority.ACTIVE_CHART,
                minimum_interval_seconds=1.00,
                count=4,
                replace_cache=False,
                task_id=f"ACTIVE_CHART_BARS:{canonical}:{timeframe.value}",
            )
            tasks = [quote_task, bars_task]
            if timeframe is not Timeframe.M1:
                event_task = self.market_runtime.add_bars_watch(
                    canonical,
                    Timeframe.M1,
                    priority=SubscriptionPriority.ACTIVE_CHART,
                    minimum_interval_seconds=1.00,
                    count=4,
                    replace_cache=False,
                    task_id=f"ACTIVE_EVENT_M1:{canonical}",
                )
                tasks.append(event_task)

            # Multi-resolution context is deliberately lower priority and
            # staggered so it cannot stampede the single MT5 worker after a
            # chart switch. M3 is derived from M1 and therefore has no MT5 task.
            context_plan = (
                (Timeframe.M5, 120, 5.0, 0.35),
                (Timeframe.M15, 120, 10.0, 0.70),
                (Timeframe.M30, 120, 15.0, 1.05),
                (Timeframe.H1, 120, 30.0, 1.40),
                (Timeframe.H4, 90, 60.0, 1.75),
                (Timeframe.D1, 60, 300.0, 2.10),
            )
            now = monotonic()
            for ctx_tf, warm_count, interval, delay in context_plan:
                if ctx_tf is timeframe:
                    continue

                warm_id = self.market_runtime.add_bars_watch(
                    canonical,
                    ctx_tf,
                    priority=SubscriptionPriority.CONTEXT,
                    minimum_interval_seconds=3600.0,
                    count=warm_count,
                    replace_cache=True,
                    one_shot=True,
                    task_id=f"EVENT_CONTEXT_WARM:{canonical}:{ctx_tf.value}",
                )
                self.market_runtime.scheduler.defer(
                    warm_id,
                    until_monotonic=now + delay,
                )
                tasks.append(warm_id)

                recent_id = self.market_runtime.add_bars_watch(
                    canonical,
                    ctx_tf,
                    priority=SubscriptionPriority.CONTEXT,
                    minimum_interval_seconds=interval,
                    count=4,
                    replace_cache=False,
                    task_id=f"EVENT_CONTEXT_RECENT:{canonical}:{ctx_tf.value}",
                )
                self.market_runtime.scheduler.defer(
                    recent_id,
                    until_monotonic=now + delay + 1.5,
                )
                tasks.append(recent_id)

            self._active_tasks = tuple(tasks)
            self._active = ActiveChart(canonical, timeframe)
            return self._active

    def _observe_strategy_shadow_projection(
        self,
        payload: dict[str, Any],
        *,
        source: str = "UNIVERSE_24X7_SHADOW",
    ) -> dict[str, Any]:
        """Run one projection through an independent multi-symbol Journey shadow.

        This is observational only. It never creates an execution intent and
        never writes to the broker.
        """
        shadow = dict(payload)
        symbol = str(shadow.get("canonical_symbol") or "").upper().strip()
        timeframe = str(shadow.get("timeframe") or "M5").upper().strip()
        if not symbol:
            return {"observed": False, "reason": "SYMBOL_MISSING", "broker_writes": 0}

        # Background projections do not pass through the visible chart's
        # research enrichment path, so add only current factual context needed
        # by the descriptive shadow chain.
        shadow["news_risk"] = self.news_risk.snapshot(symbol)
        shadow["world_brain"] = self.world_brain.snapshot(symbol)
        sierra_direction = str(
            (shadow.get("active_event") or {}).get("direction") or "NEUTRAL"
        )
        shadow["sierra_flow"] = self.sierra_flow.snapshot(
            symbol,
            zeus_direction=sierra_direction,
        )

        coach = self._strategy_shadow_coach.observe(shadow)
        shadow["trade_coach"] = coach
        episode = self._strategy_shadow_episode.observe(shadow, coach)
        if episode is None:
            return {
                "observed": False,
                "reason": "NO_ACTIVE_JOURNEY_EPISODE",
                "canonical_symbol": symbol,
                "broker_writes": 0,
            }
        shadow["journey_episode"] = episode
        journey = self._strategy_shadow_journey.observe(shadow, coach)
        shadow["journey_state"] = journey

        projected = project_v3_trade_desk(shadow).to_dict()
        candidate = dict(projected.get("candidate") or {})
        episode_id = str(projected.get("episode_id") or "")
        if not candidate or not episode_id:
            return {
                "observed": False,
                "reason": "NO_STRATEGY_CANDIDATE",
                "canonical_symbol": symbol,
                "broker_writes": 0,
            }

        strategy_id = str(
            candidate.get("strategy_id") or "ZEUS3_JOURNEY_V1_1"
        ).upper()
        rule = self.strategy_portfolio.ensure_rule(
            strategy_id=strategy_id,
            canonical_symbol=symbol,
            metadata={
                "registration_source": "V3_24X7_SHADOW_RUNTIME",
                "promotion_state": projected.get("promotion_state"),
            },
        )
        if rule.mode.value == "OFF":
            return {
                "observed": False,
                "reason": "STRATEGY_RULE_OFF",
                "strategy_id": strategy_id,
                "canonical_symbol": symbol,
                "broker_writes": 0,
            }
        if rule.enabled_timeframes and timeframe not in set(rule.enabled_timeframes):
            return {
                "observed": False,
                "reason": "SHADOW_TIMEFRAME_NOT_ENABLED",
                "strategy_id": strategy_id,
                "canonical_symbol": symbol,
                "broker_writes": 0,
            }
        horizon = "INTRADAY"
        if rule.enabled_horizons and horizon not in set(rule.enabled_horizons):
            return {
                "observed": False,
                "reason": "SHADOW_HORIZON_NOT_ENABLED",
                "strategy_id": strategy_id,
                "canonical_symbol": symbol,
                "broker_writes": 0,
            }

        row = self.strategy_shadow_ledger.observe(
            strategy_id=strategy_id,
            strategy_version=self.journey_engine.VERSION,
            canonical_symbol=symbol,
            episode_id=episode_id,
            timeframe=timeframe,
            horizon=horizon,
            direction=str(candidate.get("direction") or ""),
            decision_time_utc=str(
                candidate.get("created_at")
                or shadow.get("generated_at_utc")
                or ""
            ),
            entry=candidate.get("proposed_entry"),
            stop=candidate.get("proposed_stop"),
            targets=tuple(candidate.get("proposed_targets") or ()),
            management_rule_id=None,
            metadata={
                "observation_source": source,
                "strategy_mode": rule.mode.value,
                "promotion_state": projected.get("promotion_state"),
                "source_id": ((candidate.get("source") or {}).get("source_id")),
                "pf_authority": "OBSERVATIONAL_ONLY",
                "broker_writes": 0,
            },
        )
        return {
            "observed": True,
            "duplicate": bool(row.get("duplicate")),
            "strategy_id": strategy_id,
            "canonical_symbol": symbol,
            "episode_id": episode_id,
            "mode": rule.mode.value,
            "broker_writes": 0,
        }

    def chart_snapshot(self, symbol: str, timeframe: Timeframe, *, count: int = 420) -> dict[str, Any]:
        active = self.active
        if (
            active is None
            or active.canonical_symbol != str(symbol).upper()
            or active.timeframe is not timeframe
        ):
            self.set_active(symbol, timeframe)
        payload = self.projection.snapshot(symbol, timeframe, count=count)
        payload["trigger_timeline"] = self.trigger_timeline.observe(payload)
        payload["manual_alerts"] = self.manual_alerts.observe_snapshot(payload)
        payload["news_risk"] = self.news_risk.snapshot(str(symbol).upper())
        payload["world_brain"] = self.world_brain.snapshot(str(symbol).upper())
        self._record_projection(payload)
        # The Universe Monitor suspends duplicate polling for the active chart
        # symbol, so the visible chart becomes that symbol's 24/7 shadow feed.
        try:
            self._observe_strategy_shadow_projection(
                payload,
                source="ACTIVE_CHART_SHADOW_CONTINUITY",
            )
        except Exception as exc:
            self.evidence.note_error(exc)
        trade_desk_v3 = project_v3_trade_desk(payload).to_dict()
        trade_desk_v3["promotion_state"] = "JOURNEY_RESEARCH_SHADOW"
        trade_desk_v3["block_reasons"] = [
            (
                "V3_JOURNEY_AUTO_NOT_PROMOTED"
                if str(reason) == "V3_RESEARCH_NOT_PROMOTED_TO_DEMO"
                else str(reason)
            )
            for reason in (trade_desk_v3.get("block_reasons") or [])
        ]
        execution_contract = dict(trade_desk_v3.get("execution_contract") or {})
        execution_contract.update(
            {
                "one_platform_contract": True,
                "account_environment_is_metadata_only": True,
                "same_semantics_demo_live": True,
                "broker_write_boundary": "CLOSED_IN_THIS_BUILD",
            }
        )
        trade_desk_v3["execution_contract"] = execution_contract
        owner_risk_policy = self.execution_acceptance_policy.load()
        risk_contract = dict(trade_desk_v3.get("risk_contract") or {})
        risk_contract.update(
            {
                "default_trade_risk_pct": owner_risk_policy.default_trade_risk_pct,
                "max_single_trade_risk_pct": owner_risk_policy.max_single_trade_risk_pct,
                "max_total_open_risk_pct": owner_risk_policy.max_total_open_unprotected_risk_pct,
                "max_total_open_unprotected_risk_pct": owner_risk_policy.max_total_open_unprotected_risk_pct,
                "correlated_bucket_cap_pct": owner_risk_policy.max_correlated_bucket_risk_pct,
                "lane_risk_pct": dict(owner_risk_policy.lane_risk_pct or {}),
                "symbol_risk_pct": dict(owner_risk_policy.symbol_risk_pct or {}),
                "owner_adjustable": True,
            }
        )
        trade_desk_v3["risk_contract"] = risk_contract
        payload["trade_desk_v3"] = trade_desk_v3
        payload["execution_acceptance_contract"] = {
            "policy": owner_risk_policy.to_dict(),
            "binding": self.execution_acceptance_binding.load(),
            "scanner_policy": self.market_scanner_policy.load().to_dict(),
            "environment_semantics": "ACCOUNT_METADATA_ONLY_ONE_PLATFORM_CONTRACT",
            "broker_writes": 0,
        }
        try:
            broker_truth = self.core.broker_truth.get(self.worker.profile_id)
        except KeyError:
            broker_truth = self.core.refresh_broker_truth()
        risk_truth = execution_risk_truth()
        binding = self.execution_acceptance_binding.load()
        account_id = str((binding or {}).get("account_id") or "")
        scoped_chart_risk = scope_execution_truth_to_broker_account(
            risk_truth,
            account_login=int(broker_truth.account.login),
            account_server=str(broker_truth.account.server),
            broker_position_ids={
                int(row.ticket) for row in broker_truth.positions
            },
            broker_order_ids={
                int(row.ticket) for row in broker_truth.pending_orders
            },
        )
        payload["execution_acceptance_read"] = {
            "account": self._broker_account_dict(broker_truth.account),
            "positions": [
                self._broker_position_dict(row)
                for row in broker_truth.positions
            ],
            "pending_orders": [
                self._broker_order_dict(row)
                for row in broker_truth.pending_orders
            ],
            "risk_truth": risk_truth,
            "current_account_risk_scope": scoped_chart_risk,
            "bound_account_open_unprotected_risk_pct": (
                scoped_chart_risk.get("current_account_unprotected_risk_pct")
                if binding
                else None
            ),
            "recent_intents": self.execution_intents.recent(10),
            "broker_writes": 0,
        }
        payload["trade_coach_evidence"] = self.trade_coach_evidence.health()
        payload["trade_coach_outcomes"] = self.trade_coach_outcomes.health().__dict__
        payload["sierra_journey_evidence"] = self.sierra_journey.health().__dict__
        payload["journey_episode_evidence"] = self.journey_episode.health().__dict__
        payload["runtime_continuity"] = self.runtime_continuity.health().__dict__
        payload["evidence_recorder"] = self.evidence.health().__dict__
        payload["research_writer"] = self._research_writer_lease.snapshot()
        payload["research_integrity"] = dict(self._research_integrity)
        payload["universe_monitor"] = self.universe_monitor.health().__dict__
        payload["universe_symbols"] = list(self.universe_monitor.symbol_states())
        payload["universe_equivalence"] = self.universe_monitor.compare_active_snapshot(payload)
        payload["manual_journal"] = self.manual_journal.health()
        return payload

    def trade_desk_shadow_snapshot(
        self,
        symbol: str,
        timeframe: Timeframe = Timeframe.M5,
    ) -> dict[str, Any]:
        """Read-only V3 Journey projection into the existing Live Desk contract."""
        payload = self.chart_snapshot(
            str(symbol).upper(),
            timeframe,
            count=420,
        )
        return project_v3_trade_desk(payload).to_dict()

    def ensure_quote_fresh(
        self,
        symbol: str,
        *,
        max_poll_age_ms: float = 500.0,
    ) -> None:
        canonical = str(symbol).upper().strip()
        active = self.active
        if active is None or active.canonical_symbol != canonical:
            return

        status = self.market_runtime.runtime_status()
        if not bool(status.get("thread_alive")):
            self.market_runtime.start()

        poll_health = self.core.quote_poll_health(canonical)
        age = poll_health.get("last_success_age_ms")
        if age is None or float(age) > float(max_poll_age_ms):
            self.core.refresh_quote(canonical)

    def quote_snapshot(
        self,
        symbol: str,
        *,
        ensure_fresh: bool = False,
        max_poll_age_ms: float = 500.0,
    ) -> dict[str, Any]:
        canonical = str(symbol).upper().strip()
        if ensure_fresh:
            self.ensure_quote_fresh(
                canonical,
                max_poll_age_ms=max_poll_age_ms,
            )
        quote = self.core.quote(canonical)
        poll_health = self.core.quote_poll_health(canonical)
        alert_snapshot = self.manual_alerts.observe_quote(
            canonical_symbol=canonical,
            price=float(quote.midpoint),
            observed_at_utc=quote.received_at_utc.isoformat(),
        )
        return {
            "canonical_symbol": canonical,
            "broker_symbol": quote.broker_symbol,
            "bid": float(quote.bid),
            "ask": float(quote.ask),
            "midpoint": float(quote.midpoint),
            "spread": float(quote.ask - quote.bid),
            "sequence": int(quote.sequence),
            "broker_timestamp_utc": (
                quote.broker_timestamp_utc.isoformat()
                if quote.broker_timestamp_utc is not None
                else None
            ),
            "worker_received_at_utc": quote.received_at_utc.isoformat(),
            "health": quote.health.value,
            "cache_only": True,
            "broker_writes": 0,
            "poll_health": poll_health,
            "manual_alerts": alert_snapshot,
        }

    def bind_manual_plan_position(
        self,
        *,
        plan_id: str,
        ticket: int,
    ) -> dict[str, Any]:
        truth = self.core.broker_truth.get(self.worker.profile_id)
        position = next(
            (row for row in truth.positions if int(row.ticket) == int(ticket)),
            None,
        )
        if position is None:
            raise RuntimeError(f"broker position is not currently open: {ticket}")

        replay = self.manual_journal.plan(plan_id)
        plan_open = replay["open"]
        canonical = str(plan_open.get("canonical_symbol") or "").upper()
        mapping = self.core.mappings.get(canonical)
        expected_broker = getattr(mapping, "broker_symbol", None) if mapping else None
        if not expected_broker or str(expected_broker) != str(position.broker_symbol):
            raise RuntimeError(
                "manual plan symbol does not match the selected live broker position"
            )

        return self.manual_journal.bind_position(
            plan_id=plan_id,
            ticket=int(ticket),
            broker_symbol=position.broker_symbol,
        )

    def open_trade_management_snapshot(self, symbol: str) -> dict[str, Any]:
        canonical = str(symbol).upper().strip()
        mapping = self.core.mappings.get(canonical)
        if mapping is None or not mapping.execution_ready or not mapping.broker_symbol:
            raise RuntimeError(f"management market is not mapped: {canonical}")

        try:
            truth = self.core.broker_truth.get(self.worker.profile_id)
        except KeyError:
            truth = self.core.refresh_broker_truth()

        projection = self.projection.snapshot(canonical, self.active.timeframe if self.active and self.active.canonical_symbol == canonical else Timeframe.M5, count=420)
        positions = tuple(
            row for row in truth.positions
            if str(row.broker_symbol) == str(mapping.broker_symbol)
        )

        plan_lookup: dict[int, dict[str, Any]] = {}
        for position in positions:
            binding = self.manual_journal.binding_for_ticket(int(position.ticket))
            if binding is None:
                continue
            replay = self.manual_journal.plan(str(binding["plan_id"]))
            plan_lookup[int(position.ticket)] = {
                **binding,
                "plan_open": replay["open"],
            }

        return build_open_trade_management(
            canonical_symbol=canonical,
            broker_symbol=str(mapping.broker_symbol),
            positions=positions,
            quote=projection.get("quote") or {},
            current_decision=projection.get("manual_decision") or {},
            active_event=projection.get("active_event") or {},
            multi_resolution=projection.get("multi_resolution") or {},
            remaining_move=projection.get("remaining_move") or {},
            m1_bars=self.core.bars(canonical, Timeframe.M1, count=2000),
            plan_lookup=plan_lookup,
        )

    def mark_manual_plan(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        entry: float,
        stop: float,
        targets: tuple[float, ...] = (),
        risk_amount: float | None = None,
        account_balance: float | None = None,
        risk_pct: float | None = None,
        owner_note: str = "",
    ) -> dict[str, Any]:
        canonical = str(symbol).upper().strip()
        # Build a fresh read-only projection at the owner's mark time. This
        # does not submit an order or claim a fill.
        projection = self.chart_snapshot(canonical, timeframe, count=420)
        risk_plan = self.risk_plan(
            canonical,
            entry=entry,
            stop=stop,
            targets=targets,
            risk_amount=risk_amount,
            account_balance=account_balance,
            risk_pct=risk_pct,
        )
        resolved_pct = None
        if risk_pct is not None and float(risk_pct) > 0:
            resolved_pct = float(risk_pct)
        else:
            balance_used = risk_plan.get("account_balance_used")
            requested_amount = risk_plan.get("requested_risk_amount")
            if balance_used not in {None, 0, 0.0} and requested_amount is not None:
                resolved_pct = float(requested_amount) / float(balance_used) * 100.0
        risk_plan["requested_risk_pct"] = resolved_pct
        timeline = self.trigger_timeline.snapshot(projection)
        news = projection.get("news_risk") or self.news_risk.snapshot(canonical)
        return self.manual_journal.mark_plan(
            symbol=canonical,
            timeframe=timeframe.value,
            owner_note=owner_note,
            risk_plan=risk_plan,
            projection=projection,
            trigger_timeline=timeline,
            news_risk=news,
        )

    def manual_plan_list(
        self,
        symbol: str | None = None,
        *,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        return self.manual_journal.plans(
            canonical_symbol=(None if symbol is None else str(symbol).upper()),
            limit=limit,
        )

    def manual_plan_replay(self, plan_id: str) -> dict[str, Any]:
        return self.manual_journal.plan(plan_id)

    def append_manual_plan_event(
        self,
        plan_id: str,
        *,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self.manual_journal.append_owner_event(
            plan_id=plan_id,
            event_type=event_type,
            payload=payload,
        )

    def news_risk_snapshot(self, symbol: str) -> dict[str, Any]:
        canonical = str(symbol).upper().strip()
        if not any(
            row.get("mapped") and row.get("canonical_symbol") == canonical
            for row in self.catalog
        ):
            raise RuntimeError(f"news-risk market is not mapped: {canonical}")
        return self.news_risk.snapshot(canonical)

    def create_manual_alert(
        self,
        symbol: str,
        *,
        kind: str,
        label: str | None = None,
        level: float | None = None,
        lower: float | None = None,
        upper: float | None = None,
        direction: str = "ANY",
        one_shot: bool | None = None,
        cooldown_seconds: float = 30.0,
    ) -> dict[str, Any]:
        canonical = str(symbol).upper().strip()
        if not any(
            row.get("mapped") and row.get("canonical_symbol") == canonical
            for row in self.catalog
        ):
            raise RuntimeError(f"alert market is not mapped: {canonical}")
        initial_price = None
        if str(kind).upper().strip() == "LEVEL_CROSS":
            try:
                initial_price = float(self.core.quote(canonical).midpoint)
            except Exception:
                initial_price = None

        return self.manual_alerts.create(
            canonical_symbol=canonical,
            kind=kind,
            label=label,
            level=level,
            lower=lower,
            upper=upper,
            direction=direction,
            one_shot=one_shot,
            cooldown_seconds=cooldown_seconds,
            initial_price=initial_price,
        )

    def delete_manual_alert(self, alert_id: str) -> bool:
        return self.manual_alerts.delete(alert_id)

    def clear_manual_alerts(self, symbol: str | None = None) -> int:
        return self.manual_alerts.clear(canonical_symbol=symbol)

    def manual_alert_snapshot(self, symbol: str | None = None) -> dict[str, Any]:
        return self.manual_alerts.snapshot(canonical_symbol=symbol)

    def risk_plan(
        self,
        symbol: str,
        *,
        entry: float,
        stop: float,
        targets: tuple[float, ...] = (),
        risk_amount: float | None = None,
        account_balance: float | None = None,
        risk_pct: float | None = None,
    ) -> dict[str, Any]:
        canonical = str(symbol).upper().strip()
        if not any(
            row.get("mapped") and row.get("canonical_symbol") == canonical
            for row in self.catalog
        ):
            raise RuntimeError(f"risk-plan market is not mapped: {canonical}")

        try:
            spec = self.core.symbol_spec(canonical)
        except Exception:
            # Read-only refresh only; no broker write authority exists here.
            spec = self.core.refresh_symbol_spec(canonical)

        resolved_balance = account_balance
        balance_source = "OWNER_BALANCE_INPUT" if account_balance is not None else None
        if risk_amount is None and account_balance is None and risk_pct is not None:
            try:
                truth = self.core.broker_truth.get(self.worker.profile_id)
            except KeyError:
                truth = self.core.refresh_broker_truth()
            broker_balance = getattr(truth.account, "balance", None)
            if broker_balance is not None and float(broker_balance) > 0:
                resolved_balance = float(broker_balance)
                balance_source = "BROKER_ACCOUNT_BALANCE_AUTO"

        plan = build_risk_plan(
            canonical_symbol=canonical,
            entry=float(entry),
            stop=float(stop),
            targets=targets,
            risk_amount=risk_amount,
            account_balance=resolved_balance,
            risk_pct=risk_pct,
            symbol_spec=spec,
        )
        plan["account_balance_used"] = (
            None if resolved_balance is None else float(resolved_balance)
        )
        plan["risk_budget_source"] = (
            "OWNER_RISK_AMOUNT_OVERRIDE"
            if risk_amount is not None
            else balance_source
            if balance_source is not None
            else "UNRESOLVED"
        )
        return plan

    @staticmethod
    def _broker_account_dict(account: Any) -> dict[str, Any]:
        environment = getattr(account, "environment", None)
        return {
            "profile_id": getattr(account, "profile_id", None),
            "login": int(getattr(account, "login", 0) or 0),
            "server": str(getattr(account, "server", "") or ""),
            "company": getattr(account, "company", None),
            "environment": getattr(environment, "value", str(environment or "UNKNOWN")),
            "balance": getattr(account, "balance", None),
            "equity": getattr(account, "equity", None),
            "margin": getattr(account, "margin", None),
            "free_margin": getattr(account, "free_margin", None),
            "trade_allowed": getattr(account, "trade_allowed", None),
            "captured_at_utc": (
                getattr(account, "captured_at_utc", None).isoformat()
                if getattr(account, "captured_at_utc", None) is not None
                else None
            ),
        }

    @staticmethod
    def _broker_position_dict(row: Any) -> dict[str, Any]:
        return {
            "ticket": int(getattr(row, "ticket", 0) or 0),
            "broker_symbol": str(getattr(row, "broker_symbol", "") or ""),
            "type_code": int(getattr(row, "type_code", 0) or 0),
            "volume": float(getattr(row, "volume", 0.0) or 0.0),
            "price_open": getattr(row, "price_open", None),
            "price_current": getattr(row, "price_current", None),
            "stop_loss": getattr(row, "stop_loss", None),
            "take_profit": getattr(row, "take_profit", None),
            "profit": getattr(row, "profit", None),
            "swap": getattr(row, "swap", None),
            "magic": getattr(row, "magic", None),
            "comment": getattr(row, "comment", None),
        }

    @staticmethod
    def _broker_order_dict(row: Any) -> dict[str, Any]:
        return {
            "ticket": int(getattr(row, "ticket", 0) or 0),
            "broker_symbol": str(getattr(row, "broker_symbol", "") or ""),
            "type_code": int(getattr(row, "type_code", 0) or 0),
            "volume_initial": getattr(row, "volume_initial", None),
            "volume_current": getattr(row, "volume_current", None),
            "price_open": getattr(row, "price_open", None),
            "stop_loss": getattr(row, "stop_loss", None),
            "take_profit": getattr(row, "take_profit", None),
            "magic": getattr(row, "magic", None),
            "comment": getattr(row, "comment", None),
        }

    @staticmethod
    def _seconds_since_iso(value: str | None) -> float | None:
        if not value:
            return None
        try:
            at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if at.tzinfo is None:
                return None
            return max(
                0.0,
                (datetime.now(timezone.utc) - at.astimezone(timezone.utc)).total_seconds(),
            )
        except Exception:
            return None

    @classmethod
    def _account_money_truth(
        cls,
        account: Any,
        positions: list[dict[str, Any]],
        *,
        closed_today: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        balance = getattr(account, "balance", None)
        equity = getattr(account, "equity", None)
        margin = getattr(account, "margin", None)
        free_margin = getattr(account, "free_margin", None)
        floating_profit = sum(
            float(row.get("profit") or 0.0)
            for row in positions
        )
        floating_swap = sum(
            float(row.get("swap") or 0.0)
            for row in positions
        )
        margin_level_pct = None
        if margin is not None and float(margin) > 0 and equity is not None:
            margin_level_pct = float(equity) / float(margin) * 100.0
        captured = (
            getattr(account, "captured_at_utc", None).isoformat()
            if getattr(account, "captured_at_utc", None) is not None
            else None
        )
        return {
            "balance": balance,
            "equity": equity,
            "floating_profit": floating_profit,
            "floating_swap": floating_swap,
            "floating_net": floating_profit + floating_swap,
            "used_margin": margin,
            "free_margin": free_margin,
            "margin_level_pct": margin_level_pct,
            "realized_today": dict(closed_today or {}),
            "account_snapshot_at_utc": captured,
            "account_snapshot_age_seconds": cls._seconds_since_iso(captured),
            "source": "MT5_ACCOUNT_AND_POSITION_TRUTH_PLUS_LIFECYCLE_CLOSED_DEALS",
        }

    @staticmethod
    def _lifecycle_indexes(risk_truth: dict[str, Any]) -> tuple[dict[int, dict[str, Any]], dict[int, dict[str, Any]]]:
        by_position: dict[int, dict[str, Any]] = {}
        by_order: dict[int, dict[str, Any]] = {}
        for row in risk_truth.get("active_lifecycles") or ():
            position_id = row.get("broker_position_id")
            order_id = row.get("broker_order_id")
            if position_id is not None:
                by_position[int(position_id)] = dict(row)
            if order_id is not None:
                by_order[int(order_id)] = dict(row)
        return by_position, by_order

    def _canonical_for_broker_symbol(self, broker_symbol: Any) -> str:
        broker = str(broker_symbol or "").strip()
        if not broker:
            return ""
        folded = broker.casefold()
        for row in self.catalog:
            mapped = str(row.get("broker_symbol") or "").strip()
            if mapped and mapped.casefold() == folded:
                return str(row.get("canonical_symbol") or broker).upper()
        return broker.upper()

    def _direct_broker_object_risk_pct(
        self,
        row: dict[str, Any],
        *,
        account_equity: float | None,
        pending: bool = False,
    ) -> float | None:
        try:
            equity = float(account_equity or 0.0)
            entry = float(row.get("price_open") or 0.0)
            stop = float(row.get("stop_loss") or 0.0)
            volume = float(
                row.get("volume_current")
                if pending
                else row.get("volume")
                or 0.0
            )
        except (TypeError, ValueError):
            return None
        if equity <= 0 or entry <= 0 or stop <= 0 or volume <= 0:
            return None
        type_code = int(row.get("type_code") or 0)
        if pending:
            is_buy = type_code in {0, 2, 4, 6}
            is_sell = type_code in {1, 3, 5, 7}
        else:
            is_buy = type_code == 0
            is_sell = type_code == 1
        if not (is_buy or is_sell):
            return None
        # A stop already at/beyond entry has no remaining downside stop risk.
        if (is_buy and stop >= entry) or (is_sell and stop <= entry):
            return 0.0
        canonical = self._canonical_for_broker_symbol(row.get("broker_symbol"))
        if not canonical:
            return None
        try:
            spec = self.core.symbol_spec(canonical)
        except Exception:
            try:
                spec = self.core.refresh_symbol_spec(canonical)
            except Exception:
                return None
        try:
            tick_size = float(getattr(spec, "tick_size", 0.0) or 0.0)
            tick_value = float(getattr(spec, "tick_value", 0.0) or 0.0)
        except (TypeError, ValueError):
            return None
        if tick_size <= 0 or tick_value <= 0:
            return None
        cash_risk = abs(entry - stop) / tick_size * tick_value * volume
        return max(0.0, cash_risk / equity * 100.0)

    def _resolve_unmatched_broker_risk(
        self,
        scoped_risk: dict[str, Any],
        *,
        positions: list[dict[str, Any]],
        orders: list[dict[str, Any]],
        account_equity: float | None,
    ) -> dict[str, Any]:
        uncovered_positions = {
            int(x)
            for x in (scoped_risk.get("uncovered_broker_position_ids") or ())
        }
        uncovered_orders = {
            int(x)
            for x in (scoped_risk.get("uncovered_broker_order_ids") or ())
        }
        if not uncovered_positions and not uncovered_orders:
            return scoped_risk

        matched = sum(
            float(row.get("unprotected_risk_pct") or 0.0)
            for row in (scoped_risk.get("current_account_active_lifecycles") or ())
        )
        direct_rows: list[dict[str, Any]] = []
        unresolved: list[dict[str, Any]] = []
        direct_total = 0.0

        for row in positions:
            ticket = int(row.get("ticket") or 0)
            if ticket not in uncovered_positions:
                continue
            risk = self._direct_broker_object_risk_pct(
                row,
                account_equity=account_equity,
                pending=False,
            )
            item = {
                "ticket": ticket,
                "canonical_symbol": self._canonical_for_broker_symbol(
                    row.get("broker_symbol")
                ),
                "broker_symbol": row.get("broker_symbol"),
                "kind": "POSITION",
                "risk_pct": risk,
            }
            if risk is None:
                unresolved.append(item)
            else:
                direct_total += float(risk)
                direct_rows.append(item)

        for row in orders:
            ticket = int(row.get("ticket") or 0)
            if ticket not in uncovered_orders:
                continue
            risk = self._direct_broker_object_risk_pct(
                row,
                account_equity=account_equity,
                pending=True,
            )
            item = {
                "ticket": ticket,
                "canonical_symbol": self._canonical_for_broker_symbol(
                    row.get("broker_symbol")
                ),
                "broker_symbol": row.get("broker_symbol"),
                "kind": "PENDING_ORDER",
                "risk_pct": risk,
            }
            if risk is None:
                unresolved.append(item)
            else:
                direct_total += float(risk)
                direct_rows.append(item)

        out = dict(scoped_risk)
        out["unmatched_broker_risk_rows"] = direct_rows
        out["unmatched_broker_risk_unresolved"] = unresolved
        out["unmatched_broker_stop_risk_pct"] = round(direct_total, 8)
        if unresolved:
            out["current_account_unprotected_risk_pct"] = None
            out["resolution"] = (
                "UNRESOLVED_BROKER_OBJECT_WITHOUT_VALID_STOP_RISK"
            )
        else:
            total = matched + direct_total
            out["current_account_unprotected_risk_pct"] = round(total, 8)
            out["resolution"] = (
                "LIFECYCLE_PLUS_DIRECT_BROKER_STOP_RISK"
                if matched > 0
                else "DIRECT_BROKER_STOP_RISK"
            )
        return out

    @classmethod
    def _enrich_positions(
        cls,
        positions: list[dict[str, Any]],
        risk_truth: dict[str, Any],
    ) -> list[dict[str, Any]]:
        by_position, _ = cls._lifecycle_indexes(risk_truth)
        out: list[dict[str, Any]] = []
        for row in positions:
            item = dict(row)
            ticket = int(item.get("ticket") or 0)
            lifecycle = by_position.get(ticket)
            item["side"] = (
                "BUY" if int(item.get("type_code") or 0) == 0
                else "SELL" if int(item.get("type_code") or 0) == 1
                else "UNKNOWN"
            )
            item["canonical_symbol"] = (
                str(lifecycle.get("canonical_symbol") or "").upper()
                if lifecycle is not None
                else str(item.get("broker_symbol") or "").upper()
            )
            item["lifecycle"] = lifecycle
            item["planned_entry"] = None if lifecycle is None else lifecycle.get("requested_entry")
            item["preflight_entry"] = None if lifecycle is None else lifecycle.get("preflight_entry")
            item["fill_price"] = (
                item.get("price_open")
                if lifecycle is None or lifecycle.get("fill_price") is None
                else lifecycle.get("fill_price")
            )
            item["planned_stop"] = None if lifecycle is None else lifecycle.get("initial_stop")
            item["planned_targets"] = [] if lifecycle is None else list(lifecycle.get("take_profits") or ())
            item["requested_risk_pct"] = None if lifecycle is None else lifecycle.get("requested_risk_pct")
            item["actual_risk_pct"] = None if lifecycle is None else lifecycle.get("actual_risk_pct")
            item["cash_risk"] = None if lifecycle is None else lifecycle.get("cash_risk")
            item["slippage"] = None if lifecycle is None else lifecycle.get("slippage")
            item["origin"] = None if lifecycle is None else lifecycle.get("origin")
            item["source_key"] = None if lifecycle is None else lifecycle.get("source_key")
            item["reconciliation_state"] = (
                "UNMATCHED_BROKER_POSITION"
                if lifecycle is None
                else lifecycle.get("status")
            )
            item["discrepancies"] = [] if lifecycle is None else list(lifecycle.get("discrepancies") or ())
            item["created_at"] = None if lifecycle is None else lifecycle.get("created_at")
            item["trade_age_seconds"] = cls._seconds_since_iso(item["created_at"])
            item["last_reconciled_at"] = None if lifecycle is None else lifecycle.get("last_reconciled_at")
            item["reconciliation_age_seconds"] = (
                None if lifecycle is None else lifecycle.get("reconciliation_age_seconds")
            )
            out.append(item)
        return out

    @classmethod
    def _enrich_orders(
        cls,
        orders: list[dict[str, Any]],
        risk_truth: dict[str, Any],
    ) -> list[dict[str, Any]]:
        _, by_order = cls._lifecycle_indexes(risk_truth)
        out: list[dict[str, Any]] = []
        for row in orders:
            item = dict(row)
            lifecycle = by_order.get(int(item.get("ticket") or 0))
            item["canonical_symbol"] = (
                str(lifecycle.get("canonical_symbol") or "").upper()
                if lifecycle is not None
                else str(item.get("broker_symbol") or "").upper()
            )
            item["lifecycle"] = lifecycle
            item["planned_entry"] = None if lifecycle is None else lifecycle.get("requested_entry")
            item["preflight_entry"] = None if lifecycle is None else lifecycle.get("preflight_entry")
            item["slippage"] = None if lifecycle is None else lifecycle.get("slippage")
            item["requested_risk_pct"] = None if lifecycle is None else lifecycle.get("requested_risk_pct")
            item["actual_risk_pct"] = None if lifecycle is None else lifecycle.get("actual_risk_pct")
            item["origin"] = None if lifecycle is None else lifecycle.get("origin")
            item["source_key"] = None if lifecycle is None else lifecycle.get("source_key")
            item["reconciliation_state"] = (
                "UNMATCHED_BROKER_ORDER"
                if lifecycle is None
                else lifecycle.get("status")
            )
            item["discrepancies"] = [] if lifecycle is None else list(lifecycle.get("discrepancies") or ())
            out.append(item)
        return out

    @classmethod
    def _candidate_board(
        cls,
        *,
        portfolio: dict[str, Any],
        universe_rows: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        board: list[dict[str, Any]] = []
        for row in portfolio.get("active_candidates") or ():
            created = row.get("created_at_utc")
            board.append(
                {
                    "source_type": "PORTFOLIO_CANDIDATE",
                    "symbol": row.get("canonical_symbol"),
                    "horizon": row.get("horizon"),
                    "strategy_id": row.get("strategy_id"),
                    "timeframe": row.get("timeframe"),
                    "direction": row.get("direction"),
                    "episode_id": row.get("episode_id"),
                    "state": row.get("state"),
                    "requested_risk_pct": row.get("requested_risk_pct"),
                    "freshness_seconds": cls._seconds_since_iso(created),
                    "authority": "CANDIDATE_ONLY_BROKER_WRITE_GATE_CLOSED",
                    "blocker": None,
                }
            )
        for row in universe_rows:
            board.append(
                {
                    "source_type": "UNIVERSE_SHADOW_OBSERVATION",
                    "symbol": row.get("canonical_symbol"),
                    "horizon": None,
                    "strategy_id": "ACTIVE_EVENT_SHADOW",
                    "timeframe": "M1_FAST_SENSOR",
                    "direction": row.get("last_direction"),
                    "episode_id": None,
                    "state": row.get("last_event") or row.get("state"),
                    "requested_risk_pct": None,
                    "freshness_seconds": cls._seconds_since_iso(row.get("last_projection_at_utc")),
                    "authority": "SHADOW_OBSERVATION_NOT_EXECUTABLE_CANDIDATE",
                    "blocker": row.get("last_error"),
                }
            )
        return board

    def bind_execution_acceptance_account(
        self,
        *,
        account_id: str = "v3-primary",
    ) -> dict[str, Any]:
        account = self.worker.account_snapshot()
        previous = self.execution_acceptance_binding.load()
        terminal_path = str(self.worker.config.terminal_path or "")
        same_identity = bool(
            previous
            and int(previous.get("login") or 0) == int(account.login)
            and str(previous.get("server") or "") == str(account.server)
            and str(previous.get("terminal_path") or "") == terminal_path
        )
        acceptance_reset = False
        if not same_identity:
            current_policy = self.execution_acceptance_policy.load()
            if current_policy.acceptance_armed:
                self.execution_acceptance_policy.set_acceptance_armed(False)
                acceptance_reset = True

        row = self.execution_acceptance_binding.save(
            account_id=str(account_id),
            terminal_path=terminal_path,
            login=int(account.login),
            server=str(account.server),
            company=account.company,
            environment=getattr(account.environment, "value", str(account.environment)),
            account_trade_allowed=account.trade_allowed,
        )
        if hasattr(self, "_lock"):
            with self._lock:
                self._fast_owner_context_cache = None
                self._fast_owner_pending_risk_pct = 0.0
                self._fast_broker_truth_dirty = False
                self._owner_manual_binding_cache = dict(row)
                self._owner_manual_policy_cache = self.execution_acceptance_policy.load()
                self._owner_manual_authority_cache = {
                    "enabled": False,
                    "binding": None,
                }
                if self._owner_manual_clean_bridge is not None:
                    self._owner_manual_clean_bridge.close()
                    self._owner_manual_clean_bridge = None
                    self._owner_manual_clean_identity = None
        else:
            self._fast_owner_context_cache = None
            self._fast_owner_pending_risk_pct = 0.0
            self._fast_broker_truth_dirty = False
            self._owner_manual_binding_cache = dict(row)
            self._owner_manual_policy_cache = self.execution_acceptance_policy.load()
            self._owner_manual_authority_cache = {
                "enabled": False,
                "binding": None,
            }
        return {
            "binding": row,
            "same_identity_as_previous_binding": same_identity,
            "acceptance_reset_on_account_change": acceptance_reset,
            "acceptance_armed": self.execution_acceptance_policy.load().acceptance_armed,
            "production_contract": "ONE_PLATFORM_DEMO_LIVE_METADATA_ONLY",
            "broker_writes": 0,
        }

    def update_execution_acceptance_controls(
        self,
        *,
        acceptance_armed: bool | None = None,
        default_trade_risk_pct: float | None = None,
        max_single_trade_risk_pct: float | None = None,
        max_total_open_unprotected_risk_pct: float | None = None,
        max_correlated_bucket_risk_pct: float | None = None,
        set_correlated_bucket_cap: bool = False,
        lane_risk_pct: dict[str, float] | None = None,
        symbol_risk_pct: dict[str, float] | None = None,
        set_risk_controls: bool = False,
        max_daily_loss_pct: float | None = None,
        max_account_drawdown_pct: float | None = None,
        set_loss_guards: bool = False,
        daily_profit_stop_pct: float | None = None,
        set_daily_profit_stop: bool = False,
        account_id: str | None = None,
        kill_switch: bool | None = None,
    ) -> dict[str, Any]:
        policy = self.execution_acceptance_policy.load()
        if acceptance_armed is not None:
            if bool(acceptance_armed):
                account = self.worker.account_snapshot()
                binding = self.execution_acceptance_binding.load()
                terminal_path = str(self.worker.config.terminal_path or "")
                binding_matches = bool(
                    binding
                    and int(binding.get("login") or 0) == int(account.login)
                    and str(binding.get("server") or "") == str(account.server)
                    and str(binding.get("terminal_path") or "") == terminal_path
                )
                if not binding_matches:
                    raise RuntimeError(
                        "cannot arm acceptance until current broker account is explicitly bound"
                    )
            policy = self.execution_acceptance_policy.set_acceptance_armed(
                bool(acceptance_armed)
            )
        if set_risk_controls:
            policy = self.execution_acceptance_policy.set_risk_controls(
                default_trade_risk_pct=(
                    policy.default_trade_risk_pct
                    if default_trade_risk_pct is None
                    else float(default_trade_risk_pct)
                ),
                max_single_trade_risk_pct=(
                    policy.max_single_trade_risk_pct
                    if max_single_trade_risk_pct is None
                    else float(max_single_trade_risk_pct)
                ),
                max_total_open_unprotected_risk_pct=(
                    policy.max_total_open_unprotected_risk_pct
                    if max_total_open_unprotected_risk_pct is None
                    else float(max_total_open_unprotected_risk_pct)
                ),
                max_correlated_bucket_risk_pct=(
                    (
                        None
                        if max_correlated_bucket_risk_pct is None
                        else float(max_correlated_bucket_risk_pct)
                    )
                    if set_correlated_bucket_cap
                    else policy.max_correlated_bucket_risk_pct
                ),
                lane_risk_pct=(
                    dict(policy.lane_risk_pct or {})
                    if lane_risk_pct is None
                    else {str(k): float(v) for k, v in lane_risk_pct.items()}
                ),
                symbol_risk_pct=(
                    dict(policy.symbol_risk_pct or {})
                    if symbol_risk_pct is None
                    else {str(k): float(v) for k, v in symbol_risk_pct.items()}
                ),
            )
        if set_loss_guards:
            policy = self.execution_acceptance_policy.set_loss_guards(
                max_daily_loss_pct=max_daily_loss_pct,
                max_account_drawdown_pct=max_account_drawdown_pct,
            )
        if set_daily_profit_stop:
            policy = self.execution_acceptance_policy.set_daily_profit_stop(
                daily_profit_stop_pct
            )
        if account_id is not None and kill_switch is not None:
            policy = self.execution_acceptance_policy.set_kill_switch(
                str(account_id),
                bool(kill_switch),
            )
        if hasattr(self, "_lock"):
            with self._lock:
                self._fast_owner_context_cache = None
                self._owner_manual_policy_cache = policy
        else:
            self._fast_owner_context_cache = None
            self._owner_manual_policy_cache = policy
        return {
            "policy": policy.to_dict(),
            "broker_writes": 0,
        }

    def _ensure_physical_execution_bridge(
        self,
        *,
        require_acceptance_armed: bool,
        requested_risk_pct: float | None = None,
        account_snapshot: Any | None = None,
        binding_snapshot: dict[str, Any] | None = None,
        policy_snapshot: V3ExecutionAcceptancePolicy | None = None,
    ) -> V3CommercialExecutionBridge:
        account = (
            account_snapshot
            if account_snapshot is not None
            else self.worker.account_snapshot()
        )
        binding = (
            dict(binding_snapshot)
            if binding_snapshot is not None
            else self.execution_acceptance_binding.load()
        )
        terminal_path = str(self.worker.config.terminal_path or "")
        binding_matches = bool(
            binding
            and int(binding.get("login") or 0) == int(account.login)
            and str(binding.get("server") or "") == str(account.server)
            and str(binding.get("terminal_path") or "") == terminal_path
        )
        if not binding_matches:
            raise RuntimeError("V3_CURRENT_ACCOUNT_NOT_BOUND")
        policy = (
            policy_snapshot
            if policy_snapshot is not None
            else self.execution_acceptance_policy.load()
        )
        if require_acceptance_armed and not policy.acceptance_armed:
            raise RuntimeError("V3_ACCEPTANCE_ARM_OFF")
        identity = (int(account.login), str(account.server), terminal_path)
        with self._lock:
            if (
                self._physical_execution_bridge is not None
                and self._physical_execution_identity != identity
            ):
                try:
                    self._physical_execution_bridge.close()
                finally:
                    self._physical_execution_bridge = None
                    self._physical_execution_identity = None
            if self._physical_execution_bridge is None:
                self._physical_execution_bridge = V3CommercialExecutionBridge(
                    account_id=str((binding or {}).get("account_id") or "v3-primary"),
                    terminal_path=terminal_path,
                    expected_login=int(account.login),
                    expected_server=str(account.server),
                    expected_company=account.company,
                    environment=getattr(
                        account.environment,
                        "value",
                        str(account.environment),
                    ),
                    default_trade_risk_pct=float(
                        requested_risk_pct
                        if requested_risk_pct is not None
                        else policy.default_trade_risk_pct
                    ),
                    max_single_trade_risk_pct=float(
                        policy.max_single_trade_risk_pct
                    ),
                    max_total_open_risk_pct=float(
                        policy.max_total_open_unprotected_risk_pct
                    ),
                    max_correlated_bucket_risk_pct=(
                        policy.max_correlated_bucket_risk_pct
                    ),
                    max_daily_loss_pct=policy.max_daily_loss_pct,
                    max_account_drawdown_pct=policy.max_account_drawdown_pct,
                )
                self._physical_execution_identity = identity
            bridge = self._physical_execution_bridge
        bridge.sync_owner_risk(
            default_trade_risk_pct=float(
                requested_risk_pct
                if requested_risk_pct is not None
                else policy.default_trade_risk_pct
            ),
            max_single_trade_risk_pct=float(policy.max_single_trade_risk_pct),
            max_total_open_risk_pct=float(
                policy.max_total_open_unprotected_risk_pct
            ),
            max_correlated_bucket_risk_pct=policy.max_correlated_bucket_risk_pct,
            max_daily_loss_pct=policy.max_daily_loss_pct,
            max_account_drawdown_pct=policy.max_account_drawdown_pct,
        )
        return bridge

    def physical_execution_snapshot(self) -> dict[str, Any]:
        account = self.worker.account_snapshot()
        binding = self.execution_acceptance_binding.load()
        policy = self.execution_acceptance_policy.load()
        terminal_path = str(self.worker.config.terminal_path or "")
        binding_matches = bool(
            binding
            and int(binding.get("login") or 0) == int(account.login)
            and str(binding.get("server") or "") == str(account.server)
            and str(binding.get("terminal_path") or "") == terminal_path
        )
        environment = getattr(account.environment, "value", str(account.environment))
        base = {
            "binding_matches_current_account": binding_matches,
            "acceptance_armed": policy.acceptance_armed,
            "environment": environment,
            "live_physical_lock": str(environment).upper() not in {"DEMO", "LIVE"},
            "journey_auto_execution": "DISABLED",
            "manual_authorization_phrase": OWNER_MANUAL_PHRASE,
            "native_auto_authorization_phrase": NATIVE_AUTO_PHRASE,
            "management_authorization_phrase": MANAGEMENT_PHRASE,
            "bridge_initialized": self._physical_execution_bridge is not None,
            "broker_writes": 0,
        }
        if self._physical_execution_bridge is None:
            return base
        try:
            base["authority"] = self._physical_execution_bridge.authority_snapshot(
                refresh=False
            )
        except Exception as exc:
            base["authority_error"] = f"{type(exc).__name__}: {exc}"
        return base

    def physical_management_history_snapshot(self) -> dict[str, Any]:
        """Read persisted lifecycle/management truth without starting MT5."""
        try:
            return persisted_management_history_snapshot()
        except Exception as exc:
            return {
                "state": "UNAVAILABLE",
                "plans": [],
                "source": "PERSISTED_LIFECYCLE_AND_MANAGEMENT_COMMANDS",
                "reason": f"{type(exc).__name__}: {exc}",
                "mt5_worker_created": False,
                "broker_writes": 0,
            }

    def prepare_mt5_account_switch(self) -> dict[str, Any]:
        """Fail-closed local disarm before the runtime MT5 connection changes.

        This performs no broker order/position writes. It turns off new-entry
        acceptance and any initialized manual/auto/management authority, then
        closes the dedicated clean owner worker so no stale account process can
        survive the connection transition.
        """
        policy = self.execution_acceptance_policy.load()
        acceptance_was_armed = bool(policy.acceptance_armed)
        if acceptance_was_armed:
            policy = self.execution_acceptance_policy.set_acceptance_armed(False)
        # V1 demo promotion is account-bound and cannot survive an account switch.
        if bool(getattr(policy, 'v1_engine_a_demo_promoted', False)):
            policy = self.execution_acceptance_policy.set_v1_engine_a_demo_promoted(False)

        authority_results: dict[str, Any] = {}
        bridge = self._physical_execution_bridge
        if bridge is not None:
            for lane, setter in (
                ("OWNER_MANUAL", bridge.set_manual_authority),
                ("ZEUS_NATIVE_AUTO", bridge.set_native_auto_authority),
                ("MANAGEMENT_AUTO", bridge.set_management_authority),
            ):
                try:
                    authority_results[lane] = setter(enabled=False)
                except Exception as exc:
                    authority_results[lane] = {
                        "disabled": False,
                        "error": f"{type(exc).__name__}: {exc}",
                    }

        with self._lock:
            self._owner_manual_policy_cache = policy
            self._owner_manual_authority_cache = {
                "enabled": False,
                "binding": None,
            }
            self._fast_owner_context_cache = None
            self._fast_owner_pending_risk_pct = 0.0
            self._fast_broker_truth_dirty = False
            clean = self._owner_manual_clean_bridge
            self._owner_manual_clean_bridge = None
            self._owner_manual_clean_identity = None

        if clean is not None:
            try:
                clean.close()
            except Exception:
                pass

        current_binding = self.execution_acceptance_binding.load()
        persisted_authority = disarm_persisted_execution_authority(
            account_id=str((current_binding or {}).get("account_id") or "v3-primary"),
            reason="MT5_ACCOUNT_SWITCH",
        )

        return {
            "acceptance_was_armed": acceptance_was_armed,
            "acceptance_armed": False,
            "authority_results": authority_results,
            "clean_manual_worker_closed": clean is not None,
            "persisted_authority": persisted_authority,
            "broker_writes": 0,
            "state": "DISARMED_FOR_MT5_ACCOUNT_SWITCH",
        }

    def set_physical_execution_authority(
        self,
        *,
        lane: str,
        enabled: bool,
        confirmation_phrase: str | None = None,
    ) -> dict[str, Any]:
        lane_key = str(lane or "").upper().strip()
        if lane_key not in {"OWNER_MANUAL", "ZEUS_NATIVE_AUTO", "MANAGEMENT_AUTO"}:
            raise ValueError(
                "physical authority lane must be OWNER_MANUAL, ZEUS_NATIVE_AUTO or MANAGEMENT_AUTO"
            )
        bridge = self._ensure_physical_execution_bridge(
            require_acceptance_armed=bool(
                enabled and lane_key in {"OWNER_MANUAL", "ZEUS_NATIVE_AUTO"}
            ),
        )
        clean_manual_warmup: dict[str, Any] | None = None
        if lane_key == "OWNER_MANUAL":
            result = bridge.set_manual_authority(
                enabled=bool(enabled),
                confirmation_phrase=confirmation_phrase,
            )
            snap = dict(result.get("authority") or {})
            lane_row = dict(((snap.get("lanes") or {}).get("OWNER_MANUAL") or {}))
            with self._lock:
                self._owner_manual_authority_cache = {
                    "enabled": bool(lane_row.get("effective")),
                    "binding": (
                        None
                        if lane_row.get("binding") is None
                        else dict(lane_row.get("binding") or {})
                    ),
                }
            if bool(enabled) and bool(lane_row.get("effective")):
                try:
                    clean_manual_warmup = (
                        self._ensure_owner_manual_clean_bridge().warmup()
                    )
                except Exception as exc:
                    # Fail closed: do not leave MANUAL visually/effectively ON
                    # if its dedicated execution worker could not be prepared.
                    try:
                        bridge.set_manual_authority(enabled=False)
                    finally:
                        with self._lock:
                            self._owner_manual_authority_cache = {
                                "enabled": False,
                                "binding": None,
                            }
                            if self._owner_manual_clean_bridge is not None:
                                self._owner_manual_clean_bridge.close()
                                self._owner_manual_clean_bridge = None
                                self._owner_manual_clean_identity = None
                    raise RuntimeError(
                        "OWNER_MANUAL_CLEAN_WARMUP_FAILED: "
                        f"{type(exc).__name__}: {exc}"
                    ) from exc
        elif lane_key == "ZEUS_NATIVE_AUTO":
            policy = self.execution_acceptance_policy.load()
            if enabled and not policy.journey_auto_promoted:
                from zeus3.v19.independent_v1_authority import v1_demo_promotion_blockers
                v1_blockers = v1_demo_promotion_blockers(self)
                if v1_blockers:
                    raise PermissionError('V3_NATIVE_AUTO_NO_PROMOTED_STRATEGY:' + ','.join(v1_blockers))
            result = bridge.set_native_auto_authority(
                enabled=bool(enabled),
                confirmation_phrase=confirmation_phrase,
                live_promotion_approved=bool(
                    policy.journey_live_auto_promoted
                ),
            )
        else:
            result = bridge.set_management_authority(
                enabled=bool(enabled),
                confirmation_phrase=confirmation_phrase,
            )
        return {
            "lane": lane_key,
            "enabled": bool(enabled),
            "result": result,
            "clean_manual_warmup": clean_manual_warmup,
            "physical_execution": self.physical_execution_snapshot(),
            "broker_writes": 0,
        }

    def _fast_owner_account_risk_context(
        self,
        *,
        max_cache_age_seconds: float = 3.0,
        allow_direct_refresh: bool = True,
    ) -> dict[str, Any]:
        """Minimal current-account safety truth for the owner execution hot path.

        The Trade Desk acceptance refresh already reads exact account/position/
        pending-order truth. Reuse that snapshot for a few seconds rather than
        queueing another three read-worker MT5 RPCs in front of an owner click.
        Any successful local submit is immediately added as conservative pending
        risk until a broker refresh reconciles it. Final Commercial preflight and
        live authority/account checks still run immediately before MT5 order_send.
        """
        with self._lock:
            cached = (
                None
                if self._fast_owner_context_cache is None
                else dict(self._fast_owner_context_cache)
            )
            pending_local_risk = float(self._fast_owner_pending_risk_pct)
            force_refresh = bool(self._fast_broker_truth_dirty)

        now_mono = monotonic()
        cached_age = (
            None
            if cached is None
            else max(
                0.0,
                now_mono - float(cached.get("captured_monotonic") or 0.0),
            )
        )
        use_cache = bool(
            cached is not None
            and cached_age is not None
            and cached_age <= float(max_cache_age_seconds)
        )

        # Owner manual clicks are memory-only until the single Commercial MT5
        # worker RPC. Policy, binding, equity guard and broker risk were already
        # evaluated by the continuously refreshed acceptance snapshot.
        if use_cache and not allow_direct_refresh:
            policy = cached.get("policy")
            binding = cached.get("binding")
            if policy is None:
                return {
                    "policy": None,
                    "binding": binding,
                    "account": cached.get("account"),
                    "current_open_risk_pct": None,
                    "source": "OWNER_HOT_CACHE_INCOMPLETE",
                    "blockers": ["V3_OWNER_SAFETY_CACHE_INCOMPLETE"],
                }
            base_open = cached.get("current_open_risk_pct")
            current_open_risk = (
                None
                if base_open is None
                else float(base_open) + pending_local_risk
            )
            blockers = list(cached.get("blockers") or ())
            if (
                current_open_risk is not None
                and float(current_open_risk)
                > float(policy.max_total_open_unprotected_risk_pct) + 1e-9
                and "V3_TOTAL_OPEN_RISK_ALREADY_ABOVE_OWNER_CAP" not in blockers
            ):
                blockers.append("V3_TOTAL_OPEN_RISK_ALREADY_ABOVE_OWNER_CAP")
            return {
                "policy": policy,
                "binding": binding,
                "account": cached.get("account"),
                "account_id": str(cached.get("account_id") or ""),
                "binding_matches": bool(cached.get("binding_matches")),
                "kill_switch": bool(cached.get("kill_switch")),
                "equity_guard": dict(cached.get("equity_guard") or {}),
                "risk_truth": dict(cached.get("risk_truth") or {}),
                "scoped_risk": dict(cached.get("scoped_risk") or {}),
                "current_open_risk_pct": current_open_risk,
                "broker_truth_age_seconds": cached_age,
                "pending_local_risk_pct": pending_local_risk,
                "source": (
                    "TRADE_DESK_REFRESH_CACHE_PLUS_LOCAL_SUBMITS"
                    if force_refresh or pending_local_risk > 0
                    else "TRADE_DESK_REFRESH_CACHE"
                ),
                "blockers": blockers,
            }

        if not use_cache and not allow_direct_refresh:
            return {
                "policy": None if cached is None else cached.get("policy"),
                "binding": None if cached is None else cached.get("binding"),
                "account": None if cached is None else cached.get("account"),
                "account_id": "" if cached is None else str(cached.get("account_id") or ""),
                "binding_matches": False,
                "kill_switch": False,
                "equity_guard": {},
                "risk_truth": {},
                "scoped_risk": {},
                "current_open_risk_pct": None,
                "broker_truth_age_seconds": cached_age,
                "pending_local_risk_pct": pending_local_risk,
                "source": (
                    "OWNER_HOT_CACHE_MISSING"
                    if cached is None
                    else "OWNER_HOT_CACHE_STALE"
                ),
                "blockers": [
                    "V3_OWNER_BROKER_RISK_CACHE_MISSING"
                    if cached is None
                    else "V3_OWNER_BROKER_RISK_CACHE_STALE"
                ],
            }

        policy = self.execution_acceptance_policy.load()
        binding = self.execution_acceptance_binding.load()

        if use_cache:
            account = cached["account"]
            risk_truth = dict(cached.get("risk_truth") or {})
            scoped_risk = dict(cached.get("scoped_risk") or {})
            base_open = cached.get("current_open_risk_pct")
            current_open_risk = (
                None
                if base_open is None
                else float(base_open) + pending_local_risk
            )
            source = (
                "TRADE_DESK_REFRESH_CACHE_PLUS_LOCAL_SUBMITS"
                if force_refresh or pending_local_risk > 0
                else "TRADE_DESK_REFRESH_CACHE"
            )
            broker_truth_age = cached_age
        else:
            try:
                truth = (
                    self.core.refresh_broker_truth()
                    if force_refresh and allow_direct_refresh
                    else self.core.broker_truth.get(self.worker.profile_id)
                )
            except KeyError:
                if not allow_direct_refresh:
                    raise RuntimeError("V3_OWNER_BROKER_TRUTH_CACHE_MISSING")
                truth = self.core.refresh_broker_truth()

            account = truth.account
            captured = getattr(account, "captured_at_utc", None)
            broker_truth_age = (
                None
                if captured is None
                else max(
                    0.0,
                    (
                        datetime.now(timezone.utc)
                        - captured.astimezone(timezone.utc)
                    ).total_seconds(),
                )
            )
            stale_without_refresh = bool(
                broker_truth_age is None
                or broker_truth_age > float(max_cache_age_seconds)
            )
            if stale_without_refresh and allow_direct_refresh:
                truth = self.core.refresh_broker_truth()
                account = truth.account
                captured = getattr(account, "captured_at_utc", None)
                broker_truth_age = (
                    None
                    if captured is None
                    else max(
                        0.0,
                        (
                            datetime.now(timezone.utc)
                            - captured.astimezone(timezone.utc)
                        ).total_seconds(),
                    )
                )
                stale_without_refresh = bool(
                    broker_truth_age is None
                    or broker_truth_age > float(max_cache_age_seconds)
                )

            raw_positions = [
                self._broker_position_dict(row)
                for row in truth.positions
            ]
            raw_orders = [
                self._broker_order_dict(row)
                for row in truth.pending_orders
            ]
            risk_truth = execution_risk_truth()
            scoped_risk = scope_execution_truth_to_broker_account(
                risk_truth,
                account_login=int(account.login),
                account_server=str(account.server),
                broker_position_ids={
                    int(row.get("ticket") or 0)
                    for row in raw_positions
                    if int(row.get("ticket") or 0) > 0
                },
                broker_order_ids={
                    int(row.get("ticket") or 0)
                    for row in raw_orders
                    if int(row.get("ticket") or 0) > 0
                },
            )
            scoped_risk = self._resolve_unmatched_broker_risk(
                scoped_risk,
                positions=raw_positions,
                orders=raw_orders,
                account_equity=getattr(account, "equity", None),
            )
            terminal_path = str(self.worker.config.terminal_path or "")
            exact_binding = bool(
                binding
                and int(binding.get("login") or 0) == int(account.login)
                and str(binding.get("server") or "") == str(account.server)
                and str(binding.get("terminal_path") or "") == terminal_path
            )
            current_open_risk = (
                scoped_risk.get("current_account_unprotected_risk_pct")
                if exact_binding
                else None
            )
            source = (
                "DIRECT_BROKER_TRUTH_REFRESH"
                if allow_direct_refresh
                else "BACKGROUND_BROKER_TRUTH_CACHE"
            )
            with self._lock:
                self._fast_owner_context_cache = {
                    "captured_monotonic": monotonic(),
                    "account": account,
                    "risk_truth": dict(risk_truth),
                    "scoped_risk": dict(scoped_risk),
                    "current_open_risk_pct": current_open_risk,
                }
                self._fast_owner_pending_risk_pct = 0.0
                self._fast_broker_truth_dirty = False
            pending_local_risk = 0.0

        terminal_path = str(self.worker.config.terminal_path or "")
        binding_matches = bool(
            binding
            and int(binding.get("login") or 0) == int(account.login)
            and str(binding.get("server") or "") == str(account.server)
            and str(binding.get("terminal_path") or "") == terminal_path
        )
        account_id = str((binding or {}).get("account_id") or "")
        kill_switch = bool(
            account_id
            and (policy.account_kill_switches or {}).get(account_id, False)
        )

        identity = (
            f"{int(account.login)}|{str(account.server)}|"
            f"{str(account.company or '')}"
        )
        guard = self.execution_equity_guard.observe(
            account_id=account_id or "UNBOUND_CURRENT_ACCOUNT",
            identity=identity,
            equity=account.equity,
            max_daily_loss_pct=policy.max_daily_loss_pct,
            max_account_drawdown_pct=policy.max_account_drawdown_pct,
            daily_profit_stop_pct=policy.daily_profit_stop_pct,
        )
        reasons = set(guard.get("reasons") or ())
        blockers: list[str] = []
        if (
            not allow_direct_refresh
            and (
                broker_truth_age is None
                or float(broker_truth_age) > float(max_cache_age_seconds)
            )
        ):
            blockers.append("V3_OWNER_BROKER_TRUTH_CACHE_STALE")
        if not binding_matches:
            blockers.append("ACCOUNT_BINDING_MISMATCH_OR_MISSING")
        if account.trade_allowed is False:
            blockers.append("BROKER_ACCOUNT_TRADING_DISABLED")
        if not policy.acceptance_armed:
            blockers.append("V3_ACCEPTANCE_ARM_OFF")
        if kill_switch:
            blockers.append("V3_ACCOUNT_KILL_SWITCH")
        if "MAX_DAILY_ACCOUNT_LOSS_REACHED" in reasons:
            blockers.append("V3_MAX_DAILY_ACCOUNT_LOSS_REACHED")
        if "MAX_ACCOUNT_DRAWDOWN_REACHED" in reasons:
            blockers.append("V3_MAX_ACCOUNT_DRAWDOWN_REACHED")
        if "DAILY_PROFIT_ENTRY_STOP_REACHED" in reasons:
            blockers.append("V3_DAILY_PROFIT_STOP_REACHED")
        if current_open_risk is None:
            if scoped_risk.get("broker_exposure_present"):
                blockers.append(
                    "CURRENT_BROKER_EXPOSURE_WITHOUT_RESOLVABLE_STOP_RISK"
                )
            else:
                blockers.append("V3_ACCOUNT_RISK_SLOT_UNRESOLVED")
        elif (
            float(current_open_risk)
            > float(policy.max_total_open_unprotected_risk_pct) + 1e-9
        ):
            blockers.append("V3_TOTAL_OPEN_RISK_ALREADY_ABOVE_OWNER_CAP")

        return {
            "policy": policy,
            "binding": binding,
            "account": account,
            "account_id": account_id,
            "binding_matches": binding_matches,
            "kill_switch": kill_switch,
            "equity_guard": guard,
            "risk_truth": risk_truth,
            "scoped_risk": scoped_risk,
            "current_open_risk_pct": current_open_risk,
            "broker_truth_age_seconds": broker_truth_age,
            "pending_local_risk_pct": pending_local_risk,
            "source": source,
            "blockers": blockers,
        }

    def _ensure_owner_manual_clean_bridge(self) -> V3OwnerManualCleanBridge:
        with self._lock:
            binding = (
                None
                if self._owner_manual_binding_cache is None
                else dict(self._owner_manual_binding_cache)
            )
        if not binding:
            raise RuntimeError("V3_CURRENT_ACCOUNT_NOT_BOUND")
        terminal_path = str(self.worker.config.terminal_path or "")
        if str(binding.get("terminal_path") or "") != terminal_path:
            raise RuntimeError("V3_CURRENT_ACCOUNT_NOT_BOUND")
        login = int(binding.get("login") or 0)
        server = str(binding.get("server") or "")
        if login <= 0 or not server:
            raise RuntimeError("V3_CURRENT_ACCOUNT_NOT_BOUND")
        identity = (login, server, terminal_path)
        with self._lock:
            if (
                self._owner_manual_clean_bridge is not None
                and self._owner_manual_clean_identity != identity
            ):
                self._owner_manual_clean_bridge.close()
                self._owner_manual_clean_bridge = None
                self._owner_manual_clean_identity = None
            if self._owner_manual_clean_bridge is None:
                self._owner_manual_clean_bridge = V3OwnerManualCleanBridge(
                    account_id=str(binding.get("account_id") or "v3-primary"),
                    terminal_path=terminal_path,
                    expected_login=login,
                    expected_server=server,
                    expected_company=binding.get("company"),
                )
                self._owner_manual_clean_identity = identity
            return self._owner_manual_clean_bridge

    def _owner_manual_controls_snapshot(self) -> dict[str, Any]:
        with self._lock:
            policy = self._owner_manual_policy_cache
            binding = (
                None
                if self._owner_manual_binding_cache is None
                else dict(self._owner_manual_binding_cache)
            )
            authority = dict(self._owner_manual_authority_cache)
        if policy is None:
            raise RuntimeError("OWNER_MANUAL_POLICY_UNAVAILABLE")
        account_id = str((binding or {}).get("account_id") or "")
        kill_switch = bool(
            account_id
            and (policy.account_kill_switches or {}).get(account_id, False)
        )
        return {
            "acceptance_armed": bool(policy.acceptance_armed),
            "kill_switch": kill_switch,
            "binding": binding,
            "owner_manual_enabled": bool(authority.get("enabled")),
            "owner_manual_binding": (
                None
                if authority.get("binding") is None
                else dict(authority.get("binding") or {})
            ),
            "default_trade_risk_pct": float(policy.default_trade_risk_pct),
            "max_single_trade_risk_pct": float(policy.max_single_trade_risk_pct),
            "max_total_open_unprotected_risk_pct": float(
                policy.max_total_open_unprotected_risk_pct
            ),
            "max_daily_loss_pct": policy.max_daily_loss_pct,
            "daily_profit_stop_pct": policy.daily_profit_stop_pct,
            "max_account_drawdown_pct": policy.max_account_drawdown_pct,
        }

    def execute_owner_order_clean(
        self,
        *,
        symbol: str,
        timeframe: Timeframe,
        order_type: str,
        requested_entry: float | None,
        stop: float,
        targets: tuple[float, ...] = (),
        target_specs: tuple[dict[str, Any], ...] = (),
        requested_risk_pct: float | None = None,
        horizon_lane: str = "INTRADAY",
        owner_note: str = "",
        private_account: bool = False,
    ) -> dict[str, Any]:
        """V1.9 quick-ticket manual path; isolated from legacy execution layers."""
        started = monotonic()
        canonical = str(symbol).upper().strip()
        mapping = self.core.mappings.get(canonical)
        if (
            mapping is None
            or not mapping.execution_ready
            or not mapping.broker_symbol
        ):
            raise RuntimeError(f"broker mapping is not ready: {canonical}")

        raw_type = str(order_type or "").upper().strip()
        if "BUY" not in raw_type and "SELL" not in raw_type:
            raise ValueError("owner order type must identify BUY or SELL")
        stop_f = float(stop)
        if not math.isfinite(stop_f) or stop_f <= 0:
            raise ValueError("STOP LOSS REQUIRED")

        specs = tuple(dict(x) for x in target_specs if isinstance(x, dict))
        if not specs and targets:
            specs = tuple({"kind": "PRICE", "value": float(x)} for x in targets)
        if len(specs) > 5:
            raise ValueError("ZEUS Trade Desk supports TP1 through TP5")

        controls = self._owner_manual_controls_snapshot()
        if private_account:
            controls = dict(controls)
            asked = float(requested_risk_pct or 0.0)
            single = max(float(controls["max_single_trade_risk_pct"]), asked)
            controls["max_single_trade_risk_pct"] = single
            controls["max_total_open_unprotected_risk_pct"] = max(
                float(controls["max_total_open_unprotected_risk_pct"]),
                single * 9.0,
            )
            controls["max_daily_loss_pct"] = None
            controls["daily_profit_stop_pct"] = None
            controls["max_account_drawdown_pct"] = None
            controls["private_account"] = True
        risk_pct = (
            float(controls["default_trade_risk_pct"])
            if requested_risk_pct is None
            else float(requested_risk_pct)
        )
        if (
            risk_pct <= 0
            or risk_pct > float(controls["max_single_trade_risk_pct"])
        ):
            raise ValueError(
                "requested risk must be >0 and <= max single-trade risk"
            )

        broker_name = str(self._tradable_broker(canonical, str(mapping.broker_symbol)))
        chart_placed = _place_with_chart(self.worker, broker_name, raw_type, requested_entry, stop_f, specs, risk_pct)
        bridge_ready = monotonic()
        if chart_placed is not None:
            result = chart_placed
        else:
            bridge = self._ensure_owner_manual_clean_bridge()
            result = bridge.execute(
                canonical_symbol=canonical,
                broker_symbol=broker_name,
                order_type=raw_type,
                requested_entry=requested_entry,
                stop=stop_f,
                target_specs=specs,
                requested_risk_pct=risk_pct,
                controls=controls,
            )
        done = monotonic()
        submitted = bool(result.get("submitted"))
        blockers: list[str] = []
        if not submitted:
            broker = result.get("broker_result")
            if isinstance(broker, dict):
                comment = str(broker.get("comment") or "")
                if comment:
                    blockers.append(comment)
        return {
            "submitted": submitted,
            "stage": "OWNER_MANUAL_CLEAN_V1",
            "execution": result,
            "blockers": blockers,
            "broker_writes": int(result.get("broker_writes") or 0),
            "fast_path": True,
            "clean_manual_executor": True,
            "timings_ms": {
                "bridge_ready": round((bridge_ready - started) * 1000.0, 2),
                "worker_and_broker": round((done - bridge_ready) * 1000.0, 2),
                "total": round((done - started) * 1000.0, 2),
            },
        }

    def _tradable_broker(self, canonical: str, mapped: str) -> str:
        """The saved name only when it can open a trade. Otherwise the full one, such as XAUUSD+."""
        from zeus3.v19.signals_page import _TRY, _flat_name, _root_match

        def full(name: str) -> bool:
            try:
                spec = self.worker.symbol_spec(str(name))
            except Exception:
                return False
            try:
                return int(getattr(spec, "trade_mode", -1)) == 4
            except (TypeError, ValueError):
                return False

        for name in _TRY.get(str(canonical).upper(), ()):
            if full(name):
                return str(name)
        if full(mapped):
            return str(mapped)
        try:
            catalog = tuple(self.worker.symbol_catalog())
        except Exception:
            catalog = ()
        for name in catalog:
            if _root_match(str(canonical).upper(), _flat_name(str(name))) and full(str(name)):
                return str(name)
        return str(mapped)

    def owner_manual_live_management_snapshot(self) -> dict[str, Any]:
        """Direct MT5 read for live Trade Desk cards; never writes to broker."""
        bridge = self._ensure_owner_manual_clean_bridge()
        row = bridge.live_management_snapshot()
        return {
            **dict(row),
            "broker_writes": 0,
        }

    def reset_owner_manual_dd_lock(self) -> dict[str, Any]:
        bridge = self._ensure_owner_manual_clean_bridge()
        return bridge.reset_account_dd_lock()

    def execute_owner_order_fast(
        self,
        *,
        symbol: str,
        timeframe: Timeframe,
        order_type: str,
        requested_entry: float,
        stop: float,
        targets: tuple[float, ...] = (),
        target_specs: tuple[dict[str, Any], ...] = (),
        requested_risk_pct: float | None = None,
        horizon_lane: str = "INTRADAY",
        owner_note: str = "",
    ) -> dict[str, Any]:
        """Owner manual low-latency atomic execution path.

        The click path performs no synchronous chart quote refresh, lifecycle
        persistence, research work, candidate routing, or disk duplicate scan.
        Continuously refreshed broker/risk truth gates the request, then one
        priority Commercial-worker RPC performs live account authority, final
        broker quote, risk/lot/margin preflight and MT5 order_send.
        """
        started = monotonic()
        marks: dict[str, float] = {}

        canonical = str(symbol).upper().strip()
        mapping = self.core.mappings.get(canonical)
        if (
            mapping is None
            or not mapping.execution_ready
            or not mapping.broker_symbol
        ):
            raise RuntimeError(f"broker mapping is not ready: {canonical}")

        lane = str(horizon_lane or "INTRADAY").upper().strip()
        raw_order_type = str(order_type or "").upper().strip()
        direction = (
            "BUY"
            if "BUY" in raw_order_type
            else "SELL"
            if "SELL" in raw_order_type
            else ""
        )
        if direction not in {"BUY", "SELL"}:
            raise ValueError("owner order type must identify BUY or SELL")
        resolved_order_type = normalize_order_type(
            raw_order_type,
            direction=direction,
        )
        if resolved_order_type not in {
            "MARKET_BUY",
            "MARKET_SELL",
            "BUY_LIMIT",
            "SELL_LIMIT",
            "BUY_STOP",
            "SELL_STOP",
        }:
            raise ValueError("unsupported owner order type")

        stop_f = float(stop)
        if not math.isfinite(stop_f) or stop_f <= 0:
            raise ValueError("STOP LOSS REQUIRED")

        clean_targets = tuple(float(x) for x in targets)
        clean_target_specs = tuple(
            {
                "kind": str(row.get("kind") or "").upper().strip(),
                "value": float(row.get("value")),
            }
            for row in target_specs
            if isinstance(row, dict)
        )
        if len(clean_target_specs) > 5 or len(clean_targets) > 5:
            raise ValueError("ZEUS Trade Desk supports TP1 through TP5")
        for row in clean_target_specs:
            if row["kind"] not in {"PRICE", "R", "RR", "R_MULTIPLE"}:
                raise ValueError("target spec kind must be PRICE or R")
            if not math.isfinite(float(row["value"])) or float(row["value"]) <= 0:
                raise ValueError("target spec value must be greater than 0")

        # Never perform a slow broker-truth refresh inside an owner click. The
        # background broker-truth watch runs continuously; stale truth blocks
        # immediately rather than turning a click into a multi-second wait.
        account_context = self._fast_owner_account_risk_context(
            max_cache_age_seconds=3.0,
            allow_direct_refresh=False,
        )
        marks["account_risk_ready"] = monotonic()
        blockers = list(account_context.get("blockers") or ())
        if blockers:
            return {
                "submitted": False,
                "stage": "ACCOUNT_RISK_GATE",
                "blockers": blockers,
                "broker_writes": 0,
                "fast_path": True,
                "owner_atomic": True,
                "manual_journal": "EXCLUDED_FROM_HOT_PATH",
                "lifecycle": "EXCLUDED_FROM_HOT_PATH",
                "timings_ms": {
                    "quote": 0.0,
                    "account_risk": round(
                        (marks["account_risk_ready"] - started) * 1000.0,
                        2,
                    ),
                    "account_risk_source": account_context.get("source"),
                    "total": round((monotonic() - started) * 1000.0, 2),
                },
            }

        policy = account_context["policy"]
        risk_pct = (
            float(requested_risk_pct)
            if requested_risk_pct is not None
            else float(
                self.execution_acceptance_policy.requested_risk_pct(
                    lane=lane,
                    canonical_symbol=canonical,
                )
            )
        )
        if (
            risk_pct <= 0
            or risk_pct > float(policy.max_single_trade_risk_pct)
        ):
            raise ValueError(
                "V3 requested risk must be >0 and <= the owner-configured "
                f"single-trade cap ({policy.max_single_trade_risk_pct:g}%)"
            )

        current_open_risk = account_context.get("current_open_risk_pct")
        if current_open_risk is None:
            raise RuntimeError("V3_ACCOUNT_RISK_SLOT_UNRESOLVED")
        # Cheap early projection. Commercial repeats this using normalized
        # actual risk after broker lot-step sizing inside the atomic worker RPC.
        if (
            float(current_open_risk) + float(risk_pct)
            > float(policy.max_total_open_unprotected_risk_pct) + 1e-9
        ):
            return {
                "submitted": False,
                "stage": "ACCOUNT_RISK_GATE",
                "blockers": ["V3_PROJECTED_TOTAL_OPEN_RISK_ABOVE_OWNER_CAP"],
                "broker_writes": 0,
                "fast_path": True,
                "owner_atomic": True,
                "timings_ms": {
                    "quote": 0.0,
                    "account_risk": round(
                        (marks["account_risk_ready"] - started) * 1000.0,
                        2,
                    ),
                    "account_risk_source": account_context.get("source"),
                    "total": round((monotonic() - started) * 1000.0, 2),
                },
            }

        bridge = self._ensure_physical_execution_bridge(
            require_acceptance_armed=True,
            requested_risk_pct=risk_pct,
            account_snapshot=account_context["account"],
            binding_snapshot=account_context["binding"],
            policy_snapshot=policy,
        )
        marks["bridge_ready"] = monotonic()

        hot_intent_id = f"ownerfast:{uuid4().hex}"
        result = bridge.execute_owner_atomic(
            intent_id=hot_intent_id,
            canonical_symbol=canonical,
            broker_symbol=str(self._tradable_broker(canonical, str(mapping.broker_symbol))),
            order_type=resolved_order_type,
            requested_entry=float(requested_entry),
            stop=stop_f,
            targets=clean_targets,
            target_specs=clean_target_specs,
            requested_risk_pct=float(risk_pct),
            current_open_risk_pct=float(current_open_risk),
            max_single_trade_risk_pct=float(policy.max_single_trade_risk_pct),
            max_total_open_risk_pct=float(
                policy.max_total_open_unprotected_risk_pct
            ),
        )
        marks["broker_path_done"] = monotonic()

        broker_writes = int(result.get("broker_writes") or 0)
        submitted = bool(result.get("submitted"))
        route = next(
            iter(((result.get("stage7") or {}).get("routes") or ())),
            {},
        )
        preflight = dict(route.get("preflight") or {})
        if broker_writes > 0 and submitted:
            actual_risk = preflight.get("actual_risk_pct")
            local_risk_add = (
                max(float(risk_pct), float(actual_risk))
                if actual_risk is not None
                else float(risk_pct)
            )
            with self._lock:
                self._fast_broker_truth_dirty = True
                self._fast_owner_pending_risk_pct += local_risk_add

        broker_result = dict(route.get("broker_result") or {})
        broker_comment = str(
            (broker_result.get("broker_result") or {}).get("comment")
            if isinstance(broker_result.get("broker_result"), dict)
            else ""
        ).strip()
        route_reason = str(route.get("reason") or "").strip()
        return {
            "submitted": submitted,
            "stage": "BROKER_ACK",
            "plan": broker_result.get("plan"),
            "intent": {
                "intent_id": hot_intent_id,
                "persisted": False,
                "source_mode": "OWNER_MANUAL_ATOMIC",
            },
            "execution": result,
            "blockers": (
                []
                if submitted
                else [x for x in (route_reason, broker_comment) if x]
            ),
            "broker_writes": broker_writes,
            "fast_path": True,
            "owner_atomic": True,
            "manual_journal": "DISABLED_FOR_OWNER_HOT_PATH",
            "v3_intent_persistence": "DISABLED_FOR_OWNER_HOT_PATH",
            "lifecycle": "DEFERRED_BROKER_TRUTH_DIRECT_MANAGEMENT",
            "post_submit_reconciliation": "DEFERRED",
            "timings_ms": {
                # No redundant chart-worker quote call is performed. The final
                # live quote is part of Commercial atomic preflight.
                "quote": 0.0,
                "account_risk": round(
                    (marks["account_risk_ready"] - started) * 1000.0,
                    2,
                ),
                "account_risk_source": account_context.get("source"),
                "bridge_ready": round(
                    (marks["bridge_ready"] - marks["account_risk_ready"])
                    * 1000.0,
                    2,
                ),
                "risk_preflight_broker": round(
                    (marks["broker_path_done"] - marks["bridge_ready"])
                    * 1000.0,
                    2,
                ),
                "broker_ack": round(
                    (marks["broker_path_done"] - started) * 1000.0,
                    2,
                ),
                "total": round(
                    (marks["broker_path_done"] - started) * 1000.0,
                    2,
                ),
            },
        }

    def execute_native_auto_signal(
        self,
        *,
        dispatch_key: str,
        symbol: str,
        timeframe: Timeframe,
        direction: str,
        stop: float,
        targets: tuple[float, ...] = (),
        strategy_id: str = "ZEUS3_JOURNEY_V1_1",
        horizon_lane: str = "INTRADAY",
        confidence: float = 1.0,
        evidence_references: tuple[str, ...] = (),
        world_brain_generated_at_utc: str | None = None,
    ) -> dict[str, Any]:
        """Execute one already-promoted ZEUS-native signal through existing gates.

        This method performs no inference. The caller must supply a validated
        signal. Defense in depth still requires Journey promotion, exact
        strategy×symbol EXECUTE permission, current account/risk truth, native
        commercial authority, Risk Guardian and Commercial preflight.

        The stable dispatch key is also the Stage7 identity seed. Repeated ticks
        for the same external signal therefore cannot create a second order.
        """
        key = str(dispatch_key or "").strip()
        if len(key) < 8:
            raise ValueError("native auto dispatch_key must be stable and >=8 chars")
        canonical = str(symbol).upper().strip()
        side = str(direction or "").upper().strip()
        if side not in {"BUY", "SELL"}:
            raise ValueError("native auto direction must be BUY or SELL")
        sid = str(strategy_id or "").upper().strip()
        if not sid:
            raise ValueError("native auto strategy_id is required")
        lane = str(horizon_lane or "INTRADAY").upper().strip()

        policy = self.execution_acceptance_policy.load()
        blockers: list[str] = []
        world_brain = self.world_brain.snapshot(canonical)
        if str(world_brain.get("data_status") or "") != "FRESH":
            blockers.append(
                "WORLD_BRAIN_DATA_"
                + str(world_brain.get("data_status") or "MISSING")
            )
        if str(world_brain.get("execution_authority") or "") != "AUTO_ELIGIBLE":
            blockers.append("WORLD_BRAIN_NOT_AUTO_ELIGIBLE")
        if not policy.acceptance_armed:
            blockers.append("V3_ACCEPTANCE_ARM_OFF")
        journey_id = 'ZEUS3_JOURNEY_V1_1'
        from zeus3.v19.v1_demo_execution_bridge import STRATEGY_ID as v1_id
        if sid == journey_id:
            if not policy.journey_auto_promoted:
                blockers.append('V3_JOURNEY_AUTO_NOT_PROMOTED')
        elif sid == v1_id:
            from zeus3.v19.independent_v1_authority import v1_demo_promotion_blockers
            blockers.extend(v1_demo_promotion_blockers(self, canonical))
            # A temporary V1 proposal may only originate from the verified
            # source-pinned publisher, never the V0.6 research stream.
            plan = world_brain.get('auto_proposal')
            original = world_brain.get('v1_original_provenance')
            if not isinstance(plan, dict) or not isinstance(original, dict):
                blockers.append('V1_CANONICAL_PROVENANCE_MISSING')
            else:
                from zeus3.v19.v1_rc3_strategy_lanes import V1_RC3_SHA256
                try:
                    plan_stop = float(plan.get('stop'))
                    plan_targets = tuple(float(x) for x in (plan.get('targets') or ()))
                    prices_match = (math.isfinite(plan_stop) and plan_stop == float(stop)
                                    and all(math.isfinite(x) for x in plan_targets)
                                    and plan_targets == tuple(float(x) for x in targets))
                except (TypeError, ValueError, OverflowError):
                    prices_match = False
                if (plan.get('strategy_id') != sid
                        or plan.get('source_sha256') != V1_RC3_SHA256
                        or original.get('source_sha256') != V1_RC3_SHA256
                        or str(original.get('original_setup_id') or '') != str(plan.get('original_setup_id') or '')
                        or not str(plan.get('original_setup_id') or '')
                        or not str(plan.get('rule_hash') or '')
                        or str(plan.get('symbol') or '').upper() != canonical
                        or str(plan.get('direction') or '').upper() != side
                        or str(plan.get('timeframe') or '').upper() != timeframe.value
                        or str(plan.get('horizon_lane') or '').upper() != lane
                        or not prices_match
                        or world_brain.get('decision_id') != key):
                    blockers.append('V1_CANONICAL_PROVENANCE_MISMATCH')
            if world_brain.get('research_flags'):
                blockers.append('V1_RESEARCH_ONLY_STATE')
        else:
            blockers.append('V3_NATIVE_UNKNOWN_STRATEGY_DENIED')

        rules = self.strategy_portfolio.rules()
        rule_key = f"{sid}::{canonical}"
        rule = rules.get(rule_key)
        if rule is None:
            blockers.append("V3_NATIVE_STRATEGY_RULE_MISSING")
        elif rule.mode.value != "EXECUTE":
            blockers.append(
                f"V3_NATIVE_STRATEGY_NOT_EXECUTE:{rule.mode.value}"
            )
        else:
            if not rule.enabled_timeframes:
                blockers.append("V3_NATIVE_TIMEFRAME_SCOPE_NOT_EXPLICIT")
            elif timeframe.value not in set(rule.enabled_timeframes):
                blockers.append("V3_NATIVE_TIMEFRAME_NOT_ENABLED")
            if not rule.enabled_horizons:
                blockers.append("V3_NATIVE_HORIZON_SCOPE_NOT_EXPLICIT")
            elif lane not in set(rule.enabled_horizons):
                blockers.append("V3_NATIVE_HORIZON_NOT_ENABLED")

        # A broker attempt for this same deterministic signal is terminal.
        # This prevents a rejection/timeout loop from blindly resubmitting.
        for previous in self.execution_intents.recent(200):
            context = dict(previous.get("context") or {})
            if context.get("native_dispatch_key") != key:
                continue
            physical = previous.get("broker_write_result")
            if isinstance(physical, dict) and int(
                physical.get("broker_writes") or 0
            ) > 0:
                return {
                    "submitted": bool(
                        str(previous.get("status") or "").upper()
                        == "SUBMITTED"
                    ),
                    "duplicate_suppressed": True,
                    "dispatch_key": key,
                    "intent": previous,
                    "blockers": ["V3_NATIVE_DISPATCH_ALREADY_ATTEMPTED"],
                    "broker_writes": 0,
                    "native_auto": True,
                }

        if blockers:
            return {
                "submitted": False,
                "duplicate_suppressed": False,
                "dispatch_key": key,
                "blockers": blockers,
                "broker_writes": 0,
                "native_auto": True,
            }

        mapping = self.core.mappings.get(canonical)
        if (
            mapping is None
            or not mapping.execution_ready
            or not mapping.broker_symbol
        ):
            return {
                "submitted": False,
                "dispatch_key": key,
                "blockers": ["V3_NATIVE_BROKER_MAPPING_NOT_READY"],
                "broker_writes": 0,
                "native_auto": True,
            }

        quote = self.quote_snapshot(canonical, ensure_fresh=True)
        quote_age = self.core.freshness_seconds(canonical)
        if quote_age is None:
            return {
                "submitted": False,
                "dispatch_key": key,
                "blockers": ["V3_CURRENT_QUOTE_AGE_UNAVAILABLE"],
                "broker_writes": 0,
                "native_auto": True,
            }

        entry = float(quote["ask"] if side == "BUY" else quote["bid"])
        stop_f = float(stop)
        if side == "BUY" and stop_f >= entry:
            raise ValueError("native BUY invalidation must be below current Ask")
        if side == "SELL" and stop_f <= entry:
            raise ValueError("native SELL invalidation must be above current Bid")
        clean_targets = tuple(float(x) for x in targets)
        for target in clean_targets:
            if side == "BUY" and target <= entry:
                raise ValueError("native BUY destination must be above entry")
            if side == "SELL" and target >= entry:
                raise ValueError("native SELL destination must be below entry")

        account_context = self._fast_owner_account_risk_context()
        if account_context.get("blockers"):
            return {
                "submitted": False,
                "dispatch_key": key,
                "blockers": list(account_context["blockers"]),
                "broker_writes": 0,
                "native_auto": True,
            }

        risk_pct = float(
            self.execution_acceptance_policy.requested_risk_pct(
                lane=lane,
                canonical_symbol=canonical,
            )
        )
        bridge = self._ensure_physical_execution_bridge(
            require_acceptance_armed=True,
            requested_risk_pct=risk_pct,
        )
        authority = bridge.authority_snapshot(refresh=True)
        if not bool(authority.get("native_auto_effective")):
            return {
                "submitted": False,
                "dispatch_key": key,
                "blockers": ["V3_NATIVE_AUTO_AUTHORITY_OFF"],
                "broker_writes": 0,
                "native_auto": True,
            }

        # Native AUTO uses the existing NewsRiskService cache at order time.
        # Unlike the owner manual-plan lane, automatic strategies must not
        # infer "no high-impact news" from unavailable or stale calendar data.
        # A genuine high-impact restriction is passed unchanged to Risk Guardian.
        try:
            news = self.news_risk_snapshot(canonical)
            if not isinstance(news, dict) or news.get("fresh") is not True:
                news_error = "V3_NATIVE_NEWS_CALENDAR_NOT_FRESH"
            else:
                news_error = None
        except Exception:
            news = {}
            news_error = "V3_NATIVE_NEWS_CALENDAR_UNAVAILABLE"
        if news_error:
            return {
                "submitted": False,
                "dispatch_key": key,
                "blockers": [news_error],
                "broker_writes": 0,
                "native_auto": True,
            }
        news_hard_lock = bool(news.get("strict_high_impact_window"))

        dispatch_id = "NATIVE-" + hashlib.sha256(
            key.encode("utf-8")
        ).hexdigest()[:24]
        intent = self.execution_intents.create(
            episode_id=dispatch_id,
            origin_id=key,
            canonical_symbol=canonical,
            direction=side,
            entry=entry,
            stop=stop_f,
            targets=clean_targets,
            requested_risk_pct=risk_pct,
            order_type=f"MARKET_{side}",
            owner_note='ZEUS native auto promoted strategy signal',
            context={
                'source_mode': 'V1_ORIGINAL_DEMO' if sid == v1_id else 'JOURNEY_AUTO',
                "native_dispatch_key": key,
                "native_dispatch_id": dispatch_id,
                "strategy_id": sid,
                "timeframe": timeframe.value,
                "horizon_lane": lane,
                "confidence": float(confidence),
                "evidence_references": list(evidence_references),
                "world_brain_generated_at_utc": (
                    world_brain_generated_at_utc
                    or world_brain.get("timestamp_utc")
                ),
                "world_brain_sequence": world_brain.get("sequence"),
                "world_brain_thesis": world_brain.get("thesis"),
                "world_brain_execution_authority": world_brain.get("execution_authority"),
                'journey_auto_promoted': sid == journey_id and bool(policy.journey_auto_promoted),
                'v1_engine_a_demo_promoted': sid == v1_id and bool(policy.v1_engine_a_demo_promoted),
                "strategy_mode": "EXECUTE",
                "broker_writes": 0,
            },
        )

        result = bridge.execute_native_intent(
            intent_id=dispatch_id,
            canonical_symbol=canonical,
            direction=side,
            entry=entry,
            stop=stop_f,
            targets=clean_targets,
            order_type=f"MARKET_{side}",
            strategy_id=sid,
            horizon=lane,
            broker_symbol=str(
                quote.get("broker_symbol") or mapping.broker_symbol
            ),
            bid=float(quote["bid"]),
            ask=float(quote["ask"]),
            quote_age_seconds=float(quote_age),
            total_open_risk_pct=float(
                account_context["current_open_risk_pct"]
            ),
            news_hard_lock=news_hard_lock,
            confidence=float(confidence),
            chief_reason="ZEUS_NATIVE_PROMOTED_WORLD_BRAIN_ENTER",
        )
        broker_writes = int(result.get("broker_writes") or 0)
        submitted = bool(result.get("submitted"))
        stored = intent
        if broker_writes > 0:
            with self._lock:
                self._fast_broker_truth_dirty = True
            stored = self.execution_intents.record_physical_result(
                str(intent["intent_id"]),
                status="SUBMITTED" if submitted else "BROKER_REJECTED",
                result={
                    "execution": result,
                    "native_dispatch_key": key,
                },
                broker_writes=broker_writes,
            )
        return {
            "submitted": submitted,
            "duplicate_suppressed": False,
            "dispatch_key": key,
            "intent": stored,
            "execution": result,
            "blockers": (
                []
                if submitted
                else list(
                    ((result.get("guardian") or {}).get("reasons") or ())
                )
            ),
            "broker_writes": broker_writes,
            "native_auto": True,
        }

    def _physical_intent_context(
        self,
        intent_id: str,
    ) -> tuple[
        dict[str, Any],
        dict[str, Any],
        dict[str, Any],
        V3CommercialExecutionBridge,
    ]:
        intent = self.execution_intents.get(str(intent_id))
        if intent.get("broker_write_result") is not None:
            raise RuntimeError("V3_INTENT_ALREADY_HAS_PHYSICAL_RESULT")
        context = dict(intent.get("context") or {})
        original_blockers = list(context.get("preflight_blockers") or ())
        if original_blockers:
            raise RuntimeError(
                "V3_INTENT_WAS_PREPARED_WITH_BLOCKERS:"
                + ",".join(str(x) for x in original_blockers)
            )
        timeframe = Timeframe(str(context.get("timeframe") or "M5").upper())
        canonical = str(intent.get("canonical_symbol") or "").upper()
        acceptance = self.execution_acceptance_snapshot(canonical, timeframe)
        if acceptance.get("status") != "READY_FOR_PREFLIGHT_NO_BROKER_WRITE":
            raise RuntimeError(
                "V3_CURRENT_ACCEPTANCE_BLOCKED:"
                + ",".join(str(x) for x in (acceptance.get("blockers") or ()))
            )
        td = dict(acceptance.get("trade_desk") or {})
        source_mode = str(context.get("source_mode") or "JOURNEY_CANDIDATE").upper()
        if source_mode == "OWNER_MANUAL_PLAN":
            manual_plan_id = str(context.get("manual_plan_id") or "")
            if not manual_plan_id:
                raise RuntimeError("V3_MANUAL_PLAN_ID_MISSING")
            replay = self.manual_journal.plan(manual_plan_id)
            frozen_open = dict(replay.get("open") or {})
            if str(frozen_open.get("canonical_symbol") or "").upper() != canonical:
                raise RuntimeError("V3_MANUAL_PLAN_SYMBOL_CHANGED")
            expected_hash = str(context.get("manual_plan_record_hash") or "")
            current_hash = str(frozen_open.get("record_hash") or "")
            if not expected_hash or expected_hash != current_hash:
                raise RuntimeError("V3_MANUAL_PLAN_INTEGRITY_MISMATCH")
        else:
            current_episode = str(td.get("episode_id") or "")
            if current_episode != str(intent.get("episode_id") or ""):
                raise RuntimeError("V3_PREPARED_INTENT_EPISODE_IS_NO_LONGER_CURRENT")

        quote = self.quote_snapshot(canonical, ensure_fresh=True)
        quote_age = self.core.freshness_seconds(canonical)
        if quote_age is None:
            raise RuntimeError("V3_CURRENT_QUOTE_AGE_UNAVAILABLE")
        risk = dict(acceptance.get("risk_contract") or {})
        current_open = risk.get("current_unprotected_open_risk_pct")
        if current_open is None:
            raise RuntimeError("V3_CURRENT_ACCOUNT_RISK_UNRESOLVED")

        chart = self.chart_snapshot(canonical, timeframe, count=420)
        news = dict(chart.get("news_risk") or {})
        news_hard_lock = bool(
            news.get("strict_high_impact_window")
            and source_mode != "OWNER_MANUAL_PLAN"
        )
        bridge = self._ensure_physical_execution_bridge(
            require_acceptance_armed=True,
            requested_risk_pct=float(intent["requested_risk_pct"]),
        )
        physical = {
            "canonical_symbol": canonical,
            "direction": str(intent.get("direction") or ""),
            "entry": float(intent["entry"]),
            "stop": float(intent["stop"]),
            "targets": tuple(float(x) for x in (intent.get("targets") or ())),
            "order_type": str(intent.get("order_type") or ""),
            "strategy_id": str(
                context.get("strategy_id") or "ZEUS3_JOURNEY_V1_1"
            ),
            "horizon": str(context.get("horizon_lane") or "INTRADAY"),
            "broker_symbol": str(quote.get("broker_symbol") or ""),
            "bid": float(quote["bid"]),
            "ask": float(quote["ask"]),
            "quote_age_seconds": float(quote_age),
            "total_open_risk_pct": float(current_open),
            "news_hard_lock": news_hard_lock,
        }
        return intent, acceptance, physical, bridge

    def physical_preflight_intent(self, intent_id: str) -> dict[str, Any]:
        intent, acceptance, physical, bridge = self._physical_intent_context(
            str(intent_id)
        )
        result = bridge.preflight_owner_intent(
            intent_id=str(intent_id),
            **physical,
        )
        return {
            "intent_id": str(intent_id),
            "intent_hash": intent.get("intent_hash"),
            "preflight": result,
            "acceptance_status": acceptance.get("status"),
            "physical_execution": self.physical_execution_snapshot(),
            "broker_writes": 0,
        }

    def execute_physical_intent(
        self,
        intent_id: str,
        *,
        intent_hash: str,
        submit_approved: bool,
        direct_submit: bool = False,
    ) -> dict[str, Any]:
        if submit_approved is not True:
            raise PermissionError("explicit physical submit approval is required")
        intent = self.execution_intents.get(str(intent_id))
        if str(intent.get("intent_hash") or "") != str(intent_hash or ""):
            raise RuntimeError("V3_INTENT_HASH_MISMATCH")
        existing = self.execution_intents.physical_result(str(intent_id))
        if existing is not None:
            return {
                "intent_id": str(intent_id),
                "duplicate": True,
                "physical_result": existing,
                "broker_writes": 0,
            }

        preflight = None
        if not direct_submit:
            preflight = self.physical_preflight_intent(str(intent_id))
            if not bool((preflight.get("preflight") or {}).get("ok")):
                return {
                    "intent_id": str(intent_id),
                    "submitted": False,
                    "preflight": preflight,
                    "broker_writes": 0,
                }

        # V1.9 owner fast path deliberately skips the duplicate standalone
        # preflight request. execute_owner_intent still runs the current
        # Risk Guardian + Commercial broker preflight immediately before the
        # single broker submit.
        intent, acceptance, physical, bridge = self._physical_intent_context(
            str(intent_id)
        )
        result = bridge.execute_owner_intent(
            intent_id=str(intent_id),
            **physical,
        )
        broker_writes = int(result.get("broker_writes") or 0)
        submitted = bool(result.get("submitted"))
        if broker_writes > 0:
            with self._lock:
                self._fast_broker_truth_dirty = True
        reconciliation = None
        reconciliation_error = None
        if submitted:
            lifecycles = list(result.get("lifecycles") or ())
            if lifecycles:
                plan_id = lifecycles[0].get("plan_id")
                if plan_id:
                    try:
                        reconciliation = bridge.reconcile_plan(str(plan_id))
                    except Exception as exc:
                        reconciliation_error = f"{type(exc).__name__}: {exc}"

        if broker_writes > 0:
            status = "SUBMITTED" if submitted else "BROKER_REJECTED"
            stored = self.execution_intents.record_physical_result(
                str(intent_id),
                status=status,
                result={
                    "execution": result,
                    "reconciliation": reconciliation,
                    "reconciliation_error": reconciliation_error,
                },
                broker_writes=broker_writes,
            )
        else:
            stored = intent
        return {
            "intent_id": str(intent_id),
            "submitted": submitted,
            "execution": result,
            "reconciliation": reconciliation,
            "reconciliation_error": reconciliation_error,
            "intent": stored,
            "broker_writes": broker_writes,
            "fast_path": bool(direct_submit),
            "standalone_preflight_skipped": bool(direct_submit),
        }

    def manage_physical_trade(
        self,
        *,
        plan_id: str | None = None,
        ticket: int | None = None,
        pending: bool = False,
        action: str,
        partial_pct: float | None = None,
        stop_loss: float | None = None,
        take_profits: tuple[float, ...] = (),
        entry_price: float | None = None,
        reason: str | None = None,
        include_physical_snapshot: bool = True,
    ) -> dict[str, Any]:
        bridge = self._ensure_physical_execution_bridge(
            require_acceptance_armed=False,
        )
        if plan_id not in {None, ""}:
            result = bridge.manage(
                command_id=f"V3MGMT-{uuid4().hex}",
                plan_id=str(plan_id),
                action=str(action).upper(),
                partial_pct=partial_pct,
                stop_loss=stop_loss,
                take_profits=take_profits,
                entry_price=entry_price,
                reason=reason or "V3_OWNER_TRADE_DESK",
            )
        else:
            if ticket is None or int(ticket) <= 0:
                raise ValueError("management requires a ZEUS plan_id or exact broker ticket")
            result = bridge.manage_broker_object(
                ticket=int(ticket),
                pending=bool(pending),
                action=str(action).upper(),
                partial_pct=partial_pct,
                stop_loss=stop_loss,
                take_profits=take_profits,
                entry_price=entry_price,
                reason=reason or "V3_OWNER_DIRECT_BROKER_OBJECT",
                fast_ack=not include_physical_snapshot,
            )
        broker_writes = int(result.get("broker_writes") or 0)
        if broker_writes > 0:
            with self._lock:
                self._fast_broker_truth_dirty = True
        payload = {
            "management": result,
            "broker_writes": broker_writes,
        }
        if include_physical_snapshot:
            payload["physical_execution"] = self.physical_execution_snapshot()
        else:
            payload["physical_execution"] = {
                "state": "DEFERRED_FOR_FAST_MANAGEMENT_ACK",
                "broker_writes": 0,
            }
        return payload

    def reconcile_physical_plan(self, plan_id: str) -> dict[str, Any]:
        bridge = self._ensure_physical_execution_bridge(
            require_acceptance_armed=False,
        )
        row = bridge.reconcile_plan(str(plan_id))
        return {
            "lifecycle": row,
            "broker_writes": 0,
        }

    def strategy_portfolio_snapshot(self) -> dict[str, Any]:
        matrix = self.strategy_portfolio.snapshot()
        # Historical verified backfill remains in the append-only ledger, but
        # do not keep importing visible-chart Journey episode IDs after the
        # continuous 24/7 shadow cutover or one market opportunity can acquire
        # two unrelated shadow identities.
        journey_backfill = {
            "status": "DISABLED_AFTER_24X7_SHADOW_CUTOVER",
            "verified": True,
            "imported": 0,
            "pf_authority": "HISTORICAL_ROWS_RETAINED_NO_FORWARD_BACKFILL",
            "broker_writes": 0,
        }
        shadow = self.strategy_shadow_ledger.snapshot()
        broker = broker_strategy_performance()
        policy = self.execution_acceptance_policy.load()

        registered: dict[str, dict[str, Any]] = {
            "ZEUS3_JOURNEY_V1_1": {
                "strategy_id": "ZEUS3_JOURNEY_V1_1",
                "display_name": "ZEUS V3 Journey V1.1",
                "version": self.journey_engine.VERSION,
                "state": (
                    "EXECUTE_ELIGIBLE"
                    if policy.journey_auto_promoted
                    else "DEMO_ELIGIBLE_MANUAL_AUTO_BLOCKED"
                ),
                "manual_execution_eligible": True,
                "auto_execution_eligible": bool(policy.journey_auto_promoted),
                "auto_block_reason": (
                    None
                    if policy.journey_auto_promoted
                    else "V3_JOURNEY_AUTO_NOT_PROMOTED"
                ),
            }
        }
        for row in shadow.get("recent") or ():
            sid = str(row.get("strategy_id") or "").upper()
            if sid and sid not in registered:
                registered[sid] = {
                    "strategy_id": sid,
                    "display_name": sid,
                    "version": "UNAVAILABLE",
                    "state": "OBSERVATIONAL_SHADOW",
                    "manual_execution_eligible": False,
                    "auto_execution_eligible": False,
                    "auto_block_reason": "NO_EXECUTION_PROMOTION_EVIDENCE",
                }
        for row in broker.get("rows") or ():
            sid = str(row.get("strategy_id") or "").upper()
            if sid and sid not in registered:
                registered[sid] = {
                    "strategy_id": sid,
                    "display_name": sid,
                    "version": "UNAVAILABLE",
                    "state": "BROKER_HISTORY_REGISTERED",
                    "manual_execution_eligible": False,
                    "auto_execution_eligible": False,
                    "auto_block_reason": "NO_CURRENT_RUNTIME_PROMOTION_EVIDENCE",
                }

        mapped_symbols = sorted(
            {
                str(row.get("canonical_symbol") or "").upper()
                for row in self.catalog
                if row.get("mapped") and row.get("canonical_symbol")
            }
        )
        universe_states = {
            str(row.get("canonical_symbol") or "").upper(): dict(row)
            for row in self.universe_monitor.symbol_states()
        }
        matrix_rules = list(matrix.get("rules") or ())
        shadow_coverage: list[dict[str, Any]] = []
        for raw in matrix_rules:
            sid = str(raw.get("strategy_id") or "").upper()
            symbol = str(raw.get("canonical_symbol") or "").upper()
            mode = str(raw.get("mode") or "SHADOW").upper()
            state = universe_states.get(symbol)
            shadow_coverage.append(
                {
                    "strategy_id": sid,
                    "canonical_symbol": symbol,
                    "mode": mode,
                    "coverage": (
                        "OFF"
                        if mode == "OFF"
                        else "MAPPING_BLOCKED"
                        if state is None or not bool(state.get("mapped"))
                        else "CONTINUOUS_24X7"
                    ),
                    "monitor_state": (
                        None if state is None else state.get("state")
                    ),
                    "last_projection_at_utc": (
                        None if state is None else state.get("last_projection_at_utc")
                    ),
                    "projection_failures": (
                        None if state is None else state.get("projection_failures")
                    ),
                    "authority": "SHADOW_OBSERVE_ONLY_NO_BROKER_WRITES",
                    "broker_writes": 0,
                }
            )

        return {
            "registered_strategies": [
                registered[key] for key in sorted(registered)
            ],
            "mapped_symbols": mapped_symbols,
            "matrix": matrix,
            "journey_research_backfill": journey_backfill,
            "shadow_runtime": {
                "mode": "CONTINUOUS_24X7_INDEPENDENT_JOURNEY_SHADOW",
                "coverage": shadow_coverage,
                "monitor_health": self.universe_monitor.health().__dict__,
                "journey_episode_health": self._strategy_shadow_episode.health().__dict__,
                "authority": "OBSERVATIONAL_ONLY_NO_EXECUTION",
                "broker_writes": 0,
            },
            "shadow": shadow,
            "broker_performance": broker,
            "scanner_policy": self.market_scanner_policy.load().to_dict(),
            "truth_rules": {
                "new_strategy_default": "SHADOW",
                "shadow_pf": "UNAVAILABLE_UNLESS_FROZEN_TRADE_EQUIVALENT_OUTCOMES_EXIST",
                "overall_pf": "RECOMPUTED_FROM_UNDERLYING_CLOSED_R_NOT_AVERAGED",
                "unattributed_history": "EXCLUDED_FROM_STRATEGY_PF",
                "shadow_runtime": "CONTINUOUS_24X7_INDEPENDENT_JOURNEY_CHAIN",
                "shadow_forward_backfill": "DISABLED_TO_PREVENT_DUPLICATE_EPISODE_IDENTITIES",
            },
            "broker_writes": 0,
        }

    def update_strategy_portfolio(
        self,
        rules: list[dict[str, Any]],
    ) -> dict[str, Any]:
        current = self.strategy_portfolio_snapshot()
        registered_rows = {
            str(row.get("strategy_id") or "").upper(): dict(row)
            for row in current.get("registered_strategies") or ()
        }
        registered = set(registered_rows)
        mapped = set(current.get("mapped_symbols") or ())
        for raw in rules:
            sid = str(raw.get("strategy_id") or "").upper()
            symbol = str(raw.get("canonical_symbol") or "").upper()
            mode = str(raw.get("mode") or "SHADOW").upper()
            if sid not in registered:
                raise ValueError(
                    f"strategy is not registered in V3 runtime/evidence: {sid}"
                )
            if symbol not in mapped:
                raise ValueError(
                    f"symbol is not mapped in current V3 broker catalog: {symbol}"
                )
            if mode == "EXECUTE":
                registration = registered_rows[sid]
                if not bool(registration.get("auto_execution_eligible")):
                    raise PermissionError(
                        "strategy is not AUTO promotion-eligible: "
                        f"{sid} · "
                        + str(
                            registration.get("auto_block_reason")
                            or "NO_EXECUTION_PROMOTION_EVIDENCE"
                        )
                    )
                horizons = tuple(
                    str(x).upper().strip()
                    for x in (raw.get("enabled_horizons") or ())
                    if str(x).strip()
                )
                timeframes = tuple(
                    str(x).upper().strip()
                    for x in (raw.get("enabled_timeframes") or ())
                    if str(x).strip()
                )
                if not horizons:
                    raise ValueError(
                        f"EXECUTE requires explicit enabled_horizons for {sid}::{symbol}"
                    )
                if not timeframes:
                    raise ValueError(
                        f"EXECUTE requires explicit enabled_timeframes for {sid}::{symbol}"
                    )
        self.strategy_portfolio.replace(rules)
        self.universe_monitor.ensure_symbols(
            str(raw.get("canonical_symbol") or "").upper()
            for raw in rules
            if str(raw.get("mode") or "SHADOW").upper() != "OFF"
        )
        return self.strategy_portfolio_snapshot()

    def update_market_scanner_policy(
        self,
        raw: dict[str, Any],
    ) -> dict[str, Any]:
        policy = self.market_scanner_policy.replace(dict(raw))
        return {
            "scanner_policy": policy.to_dict(),
            "broker_writes": 0,
        }

    def execution_acceptance_snapshot(
        self,
        symbol: str,
        timeframe: Timeframe = Timeframe.M5,
    ) -> dict[str, Any]:
        canonical = str(symbol).upper().strip()
        account = self.worker.account_snapshot()
        binding = self.execution_acceptance_binding.load()
        policy = self.execution_acceptance_policy.load()
        risk_truth = execution_risk_truth()
        raw_positions = [
            self._broker_position_dict(row)
            for row in self.worker.positions_snapshot()
        ]
        raw_orders = [
            self._broker_order_dict(row)
            for row in self.worker.orders_snapshot()
        ]
        broker_truth_captured_monotonic = monotonic()
        positions = self._enrich_positions(raw_positions, risk_truth)
        orders = self._enrich_orders(raw_orders, risk_truth)
        for row in positions:
            if row.get("lifecycle") is None:
                row["canonical_symbol"] = self._canonical_for_broker_symbol(
                    row.get("broker_symbol")
                )
        for row in orders:
            if row.get("lifecycle") is None:
                row["canonical_symbol"] = self._canonical_for_broker_symbol(
                    row.get("broker_symbol")
                )
        account_money = self._account_money_truth(
            account,
            raw_positions,
            closed_today=risk_truth.get("closed_today"),
        )

        terminal_path = str(self.worker.config.terminal_path or "")
        binding_matches = bool(
            binding
            and int(binding.get("login") or 0) == int(account.login)
            and str(binding.get("server") or "") == str(account.server)
            and str(binding.get("terminal_path") or "") == terminal_path
        )
        account_id = str((binding or {}).get("account_id") or "")
        kill_switch = bool(
            account_id
            and (policy.account_kill_switches or {}).get(account_id, False)
        )
        scoped_risk = scope_execution_truth_to_broker_account(
            risk_truth,
            account_login=int(account.login),
            account_server=str(account.server),
            broker_position_ids={
                int(row.get("ticket") or 0)
                for row in raw_positions
                if int(row.get("ticket") or 0) > 0
            },
            broker_order_ids={
                int(row.get("ticket") or 0)
                for row in raw_orders
                if int(row.get("ticket") or 0) > 0
            },
        )
        scoped_risk = self._resolve_unmatched_broker_risk(
            scoped_risk,
            positions=raw_positions,
            orders=raw_orders,
            account_equity=getattr(account, "equity", None),
        )
        current_open_risk = (
            scoped_risk.get("current_account_unprotected_risk_pct")
            if binding_matches
            else None
        )
        observed_global_open_risk = float(
            risk_truth.get("total_unprotected_risk_pct") or 0.0
        )
        owner_total_cap = float(policy.max_total_open_unprotected_risk_pct)
        available_bound_account_risk = (
            None
            if current_open_risk is None
            else max(0.0, owner_total_cap - float(current_open_risk))
        )
        available_observed_global_risk = max(
            0.0,
            owner_total_cap - observed_global_open_risk,
        )

        legacy_equity_accounts = (
            (risk_truth.get("equity_guard") or {}).get("accounts") or {}
        )
        legacy_guard = (
            dict(legacy_equity_accounts.get(account_id) or {})
            if account_id
            else {}
        )
        identity = (
            f"{int(account.login)}|{str(account.server)}|"
            f"{str(account.company or '')}"
        )
        guard = self.execution_equity_guard.observe(
            account_id=account_id or "UNBOUND_CURRENT_ACCOUNT",
            identity=identity,
            equity=account.equity,
            max_daily_loss_pct=policy.max_daily_loss_pct,
            max_account_drawdown_pct=policy.max_account_drawdown_pct,
            daily_profit_stop_pct=policy.daily_profit_stop_pct,
        )
        daily_profit_pct = guard.get("daily_profit_pct")
        profit_stop_hit = (
            "DAILY_PROFIT_ENTRY_STOP_REACHED"
            in set(guard.get("reasons") or ())
        )
        daily_loss_hit = (
            "MAX_DAILY_ACCOUNT_LOSS_REACHED"
            in set(guard.get("reasons") or ())
        )
        drawdown_hit = (
            "MAX_ACCOUNT_DRAWDOWN_REACHED"
            in set(guard.get("reasons") or ())
        )

        projection = self.chart_snapshot(canonical, timeframe, count=420)
        trade_desk = projection.get("trade_desk_v3") or project_v3_trade_desk(
            projection
        ).to_dict()
        candidate = dict(trade_desk.get("candidate") or {})
        # Strategy-shadow recording is centralized in
        # _observe_strategy_shadow_projection(). Do not write the visible-chart
        # Journey episode here or the same market opportunity can be counted
        # twice under two different episode identities.
        distance_truth = None
        if candidate.get("proposed_entry") is not None:
            point_size = self._point_size(canonical)
            quote = dict(projection.get("quote") or {})
            direction = str(candidate.get("direction") or "").upper()
            current_price = (
                quote.get("bid")
                if direction == "BUY"
                else quote.get("ask")
                if direction == "SELL"
                else quote.get("mid")
            )
            distance_truth = trade_geometry_distance_truth(
                canonical_symbol=canonical,
                direction=direction,
                entry=float(candidate["proposed_entry"]),
                stop=(
                    None
                    if candidate.get("proposed_stop") is None
                    else float(candidate["proposed_stop"])
                ),
                targets=tuple(candidate.get("proposed_targets") or ()),
                current_price=(
                    None if current_price is None else float(current_price)
                ),
                point_size=point_size,
            )
        portfolio_snapshot = self.portfolio_candidates.snapshot()
        universe_rows = list(self.universe_monitor.symbol_states())
        candidate_board = self._candidate_board(
            portfolio=portfolio_snapshot,
            universe_rows=universe_rows,
        )
        universe_health = self.universe_monitor.health().__dict__
        news_state = dict(projection.get("news_risk") or {})
        sierra_state = dict(projection.get("sierra_flow") or {})
        quote_age = self.core.freshness_seconds(canonical)
        reconciliation_ages = [
            float(row["reconciliation_age_seconds"])
            for row in (
                scoped_risk.get("current_account_active_lifecycles") or ()
            )
            if row.get("reconciliation_age_seconds") is not None
        ]
        oldest_reconciliation_age = (
            max(reconciliation_ages) if reconciliation_ages else None
        )
        binding_health = {
            "matched": binding_matches,
            "account_id": account_id or None,
            "profile_id": getattr(account, "profile_id", None),
            "terminal_path": terminal_path,
            "login": int(account.login),
            "server": str(account.server),
            "company": account.company,
            "environment": getattr(
                account.environment,
                "value",
                str(account.environment),
            ),
            "trade_allowed": account.trade_allowed,
            "status": (
                "BOUND_MATCH"
                if binding_matches and account.trade_allowed is not False
                else "BOUND_BUT_TRADING_DISABLED"
                if binding_matches
                else "BINDING_MISMATCH_OR_MISSING"
            ),
        }
        system_health = {
            "account_snapshot_age_seconds": account_money.get(
                "account_snapshot_age_seconds"
            ),
            "quote_freshness_seconds": quote_age,
            "universe_continuity_status": universe_health.get(
                "continuity_status"
            ),
            "universe_stale_symbols": list(
                universe_health.get("stale_symbols") or ()
            ),
            "news_state": news_state.get("state"),
            "news_fresh": news_state.get("fresh"),
            "news_age_seconds": news_state.get("age_seconds"),
            "sierra_evidence_state": sierra_state.get("evidence_state"),
            "sierra_fresh": sierra_state.get("fresh"),
            "sierra_age_seconds": sierra_state.get("age_seconds"),
            "sierra_source": sierra_state.get("source"),
            "sierra_contract": sierra_state.get("contract"),
            "oldest_active_reconciliation_age_seconds": oldest_reconciliation_age,
            "page_refresh_is_not_health": True,
        }
        blockers: list[str] = []
        if not binding_matches:
            blockers.append("ACCOUNT_BINDING_MISMATCH_OR_MISSING")
        if account.trade_allowed is False:
            blockers.append("BROKER_ACCOUNT_TRADING_DISABLED")
        if not policy.acceptance_armed:
            blockers.append("V3_ACCEPTANCE_ARM_OFF")
        if kill_switch:
            blockers.append("V3_ACCOUNT_KILL_SWITCH")
        if daily_loss_hit:
            blockers.append("V3_MAX_DAILY_ACCOUNT_LOSS_REACHED")
        if drawdown_hit:
            blockers.append("V3_MAX_ACCOUNT_DRAWDOWN_REACHED")
        if profit_stop_hit:
            blockers.append("V3_DAILY_PROFIT_STOP_REACHED")
        if current_open_risk is None:
            if scoped_risk.get("broker_exposure_present"):
                blockers.append(
                    "CURRENT_BROKER_EXPOSURE_WITHOUT_RESOLVABLE_STOP_RISK"
                )
            else:
                blockers.append("V3_ACCOUNT_RISK_SLOT_UNRESOLVED")
        elif float(current_open_risk) > float(policy.max_total_open_unprotected_risk_pct) + 1e-9:
            blockers.append("V3_TOTAL_OPEN_RISK_ALREADY_ABOVE_OWNER_CAP")

        with self._lock:
            self._fast_owner_context_cache = {
                "captured_monotonic": broker_truth_captured_monotonic,
                "account": account,
                "policy": policy,
                "binding": None if binding is None else dict(binding),
                "account_id": account_id,
                "binding_matches": binding_matches,
                "kill_switch": kill_switch,
                "equity_guard": dict(guard),
                "blockers": list(blockers),
                "risk_truth": dict(risk_truth),
                "scoped_risk": dict(scoped_risk),
                "current_open_risk_pct": current_open_risk,
            }
            # This acceptance snapshot has just read current broker account,
            # positions and pending orders. It is therefore the reconciliation
            # point for any conservative local risk reserved after owner submit.
            self._fast_owner_pending_risk_pct = 0.0
            self._fast_broker_truth_dirty = False

        return {
            "status": "READY_FOR_PREFLIGHT_NO_BROKER_WRITE"
            if not blockers
            else "BLOCKED",
            "blockers": blockers,
            "account": self._broker_account_dict(account),
            "account_money": account_money,
            "binding": binding,
            "binding_health": binding_health,
            "binding_matches_current_account": binding_matches,
            "positions": positions,
            "pending_orders": orders,
            "position_count": len(positions),
            "pending_order_count": len(orders),
            "risk_contract": {
                "default_trade_risk_pct": policy.default_trade_risk_pct,
                "max_single_trade_risk_pct": policy.max_single_trade_risk_pct,
                "max_total_open_risk_pct": policy.max_total_open_unprotected_risk_pct,
                "max_total_open_unprotected_risk_pct": policy.max_total_open_unprotected_risk_pct,
                "max_correlated_bucket_risk_pct": policy.max_correlated_bucket_risk_pct,
                "lane_risk_pct": dict(policy.lane_risk_pct or {}),
                "symbol_risk_pct": dict(policy.symbol_risk_pct or {}),
                "owner_adjustable": True,
                "current_unprotected_open_risk_pct": current_open_risk,
                "observed_global_unprotected_open_risk_pct": observed_global_open_risk,
                "available_bound_account_risk_pct": available_bound_account_risk,
                "available_observed_global_risk_pct": available_observed_global_risk,
                "current_account_risk_resolution": scoped_risk.get("resolution"),
                "current_account_active_lifecycle_count": scoped_risk.get(
                    "current_account_active_count"
                ),
                "foreign_active_lifecycle_count": scoped_risk.get(
                    "foreign_active_count"
                ),
                "legacy_identity_unresolved_active_count": scoped_risk.get(
                    "legacy_identity_unresolved_active_count"
                ),
                "stale_same_account_active_count": scoped_risk.get(
                    "stale_same_account_active_count"
                ),
                "uncovered_broker_position_ids": list(
                    scoped_risk.get("uncovered_broker_position_ids") or ()
                ),
                "uncovered_broker_order_ids": list(
                    scoped_risk.get("uncovered_broker_order_ids") or ()
                ),
                "gross_active_original_risk_pct": scoped_risk.get(
                    "current_account_gross_original_risk_pct"
                ),
                "released_risk_by_protection_pct": scoped_risk.get(
                    "current_account_released_risk_by_protection_pct"
                ),
                "unprotected_risk_by_symbol": dict(
                    scoped_risk.get(
                        "current_account_unprotected_risk_by_symbol"
                    ) or {}
                ),
                "unprotected_risk_by_origin": dict(
                    scoped_risk.get(
                        "current_account_unprotected_risk_by_origin"
                    ) or {}
                ),
                "lane_attribution": risk_truth.get("lane_attribution"),
                "method": risk_truth.get("method"),
                "risk_released_at_true_be": risk_truth.get(
                    "risk_released_at_true_be"
                ),
            },
            "scanner_policy": self.market_scanner_policy.load().to_dict(),
            "portfolio_candidates": portfolio_snapshot,
            "candidate_board": candidate_board,
            "scanner_runtime": {
                "universe_monitor": universe_health,
                "symbols": universe_rows,
                "current_candidate_emission": (
                    "ACTIVE_EVENT_SHADOW_MONITOR; SCALP/INTRADAY/SWING "
                    "ROUTER_POLICY_PRESENT; HORIZON-SPECIFIC ENTRY RULES "
                    "MUST BE VALIDATED PER STRATEGY"
                ),
                "broker_writes": 0,
            },
            "risk_truth": risk_truth,
            "current_account_risk_scope": scoped_risk,
            "acceptance_policy": policy.to_dict(),
            "account_guards": {
                "kill_switch": kill_switch,
                "max_daily_loss_pct": policy.max_daily_loss_pct,
                "max_account_drawdown_pct": policy.max_account_drawdown_pct,
                "daily_profit_stop_pct": policy.daily_profit_stop_pct,
                "daily_loss_pct": guard.get("daily_loss_pct"),
                "daily_profit_pct": daily_profit_pct,
                "peak_drawdown_pct": guard.get("peak_drawdown_pct"),
                "entry_blocked": guard.get("entry_blocked"),
                "reasons": list(guard.get("reasons") or ()),
                "v3_equity_guard": guard,
                "legacy_equity_guard_reference": legacy_guard,
                "day_start_equity": guard.get("day_start_equity"),
                "peak_equity": guard.get("peak_equity"),
                "current_equity": guard.get("last_equity"),
            },
            "system_health": system_health,
            "trade_desk": trade_desk,
            "distance_truth": distance_truth,
            "recent_intents": self.execution_intents.recent(50),
            "execution_history": {
                "intents": self.execution_intents.recent(50),
                "lifecycles": list(risk_truth.get("recent_lifecycles") or ())[:50],
                "closed_today": dict(risk_truth.get("closed_today") or {}),
                "broker_writes": 0,
            },
            "environment_semantics": (
                "DEMO_LIVE_ACCOUNT_METADATA_ONLY_ONE_PLATFORM_CONTRACT"
            ),
            "journey_auto_execution": "DISABLED_UNTIL_RESEARCH_PROMOTION",
            "broker_writes": 0,
        }

    def prepare_execution_intent(
        self,
        symbol: str,
        timeframe: Timeframe,
        *,
        requested_risk_pct: float | None = None,
        horizon_lane: str = "INTRADAY",
        owner_note: str = "",
        manual_plan_id: str | None = None,
        order_type: str | None = None,
    ) -> dict[str, Any]:
        canonical = str(symbol).upper().strip()
        policy = self.execution_acceptance_policy.load()
        lane = str(horizon_lane or "INTRADAY").upper().strip()
        source_mode = "OWNER_MANUAL_PLAN" if manual_plan_id else "JOURNEY_CANDIDATE"
        if requested_risk_pct is not None:
            explicit_risk = float(requested_risk_pct)
            if explicit_risk <= 0 or explicit_risk > float(policy.max_single_trade_risk_pct):
                raise ValueError(
                    "V3 requested risk must be >0 and <= the owner-configured "
                    f"single-trade cap ({policy.max_single_trade_risk_pct:g}%)"
                )

        projection = self.chart_snapshot(canonical, timeframe, count=420)
        td = projection.get("trade_desk_v3") or project_v3_trade_desk(
            projection
        ).to_dict()

        manual_context: dict[str, Any] = {}
        if manual_plan_id:
            replay = self.manual_journal.plan(str(manual_plan_id))
            frozen_open = dict(replay.get("open") or {})
            if str(frozen_open.get("canonical_symbol") or "").upper() != canonical:
                raise ValueError("selected manual plan does not match Trade Desk symbol")
            frozen_tf = str(frozen_open.get("timeframe") or timeframe.value).upper()
            if frozen_tf != timeframe.value:
                raise ValueError(
                    f"selected manual plan timeframe is {frozen_tf}, not {timeframe.value}"
                )
            frozen_risk = dict(frozen_open.get("risk_plan") or {})
            if str(frozen_risk.get("status") or "").upper() == "BLOCKED":
                raise RuntimeError(
                    "selected manual plan was frozen with blocked risk geometry: "
                    + "; ".join(str(x) for x in (frozen_risk.get("errors") or ()))
                )
            side = str(frozen_risk.get("side") or "").upper()
            if side not in {"LONG", "SHORT"}:
                raise RuntimeError("selected manual plan has no valid LONG/SHORT side")
            direction = "BUY" if side == "LONG" else "SELL"
            entry = frozen_risk.get("entry")
            stop = frozen_risk.get("stop")
            if entry is None or stop is None:
                raise RuntimeError("selected manual plan requires frozen entry and stop")
            targets = tuple(
                float(row.get("price"))
                for row in (frozen_risk.get("targets") or ())
                if isinstance(row, dict) and row.get("price") is not None
            )
            stored_pct = frozen_risk.get("requested_risk_pct")
            if stored_pct is None:
                bal = frozen_risk.get("account_balance_used")
                amt = frozen_risk.get("requested_risk_amount")
                if bal not in {None, 0, 0.0} and amt is not None:
                    stored_pct = float(amt) / float(bal) * 100.0
            risk_pct = (
                float(requested_risk_pct)
                if requested_risk_pct is not None
                else float(stored_pct)
                if stored_pct not in {None, ""}
                else self.execution_acceptance_policy.requested_risk_pct(
                    lane=lane,
                    canonical_symbol=canonical,
                )
            )
            strategy_id = "ZEUS3_OWNER_MANUAL_PLAN"
            episode_id = f"manual:{manual_plan_id}"
            origin_id = str(frozen_open.get("record_hash") or "") or None
            manual_decision = dict(frozen_open.get("manual_decision") or {})
            manual_context = {
                "manual_plan_id": str(manual_plan_id),
                "manual_plan_record_hash": frozen_open.get("record_hash"),
                "manual_plan_observed_at_utc": frozen_open.get("observed_at_utc"),
                "manual_plan_owner_note": frozen_open.get("owner_note"),
                "manual_decision_at_plan": manual_decision,
                "manual_plan_risk_plan": frozen_risk,
                "owner_manual_override": True,
                "owner_manual_context_state": manual_decision.get("state"),
                "owner_manual_context_headline": manual_decision.get("headline"),
            }
        else:
            candidate = dict(td.get("candidate") or {})
            if not candidate:
                raise RuntimeError("no active V3 Journey candidate to prepare")
            entry = candidate.get("proposed_entry")
            stop = candidate.get("proposed_stop")
            if entry is None or stop is None:
                raise RuntimeError("V3 Journey candidate requires entry and structural stop")
            targets = tuple(float(x) for x in (candidate.get("proposed_targets") or ()))
            direction = str(candidate.get("direction") or "").upper()
            if direction not in {"BUY", "SELL"}:
                raise RuntimeError("V3 Journey candidate direction must be BUY or SELL")
            strategy_id = str(
                candidate.get("strategy_id") or "ZEUS3_JOURNEY_V1_1"
            ).upper()
            episode_id = str(td.get("episode_id") or "")
            origin_id = td.get("origin_id")
            risk_pct = (
                self.execution_acceptance_policy.requested_risk_pct(
                    lane=lane,
                    canonical_symbol=canonical,
                )
                if requested_risk_pct is None
                else float(requested_risk_pct)
            )

        quote_ref = dict(projection.get("quote") or {})
        requested_entry = None if entry is None else float(entry)
        resolved_order_type = normalize_order_type(
            order_type,
            direction=direction,
        )
        explicit_order_type = str(order_type or "").upper().strip()
        if explicit_order_type:
            if quote_ref.get("bid") is None or quote_ref.get("ask") is None:
                raise RuntimeError("V3_CURRENT_BID_ASK_UNAVAILABLE_FOR_ORDER_TYPE")
            entry = resolve_entry_for_order(
                resolved_order_type,
                direction=direction,
                bid=float(quote_ref["bid"]),
                ask=float(quote_ref["ask"]),
                requested_entry=requested_entry,
            )
            entry_source = (
                "CURRENT_ASK"
                if resolved_order_type == "MARKET_BUY"
                else "CURRENT_BID"
                if resolved_order_type == "MARKET_SELL"
                else "FROZEN_PENDING_ENTRY"
            )
        else:
            if requested_entry is None:
                raise RuntimeError("V3_LEGACY_DECISION_ENTRY_REFERENCE_UNAVAILABLE")
            entry = requested_entry
            entry_source = "LEGACY_DECISION_ENTRY_REFERENCE"
        manual_context.update(
            {
                "execution_order_type": resolved_order_type,
                "plan_entry_reference": requested_entry,
                "execution_entry_reference": float(entry),
                "execution_entry_reference_source": entry_source,
            }
        )

        if risk_pct <= 0 or risk_pct > float(policy.max_single_trade_risk_pct):
            raise ValueError(
                "V3 requested risk must be >0 and <= the owner-configured "
                f"single-trade cap ({policy.max_single_trade_risk_pct:g}%)"
            )

        risk_plan = self.risk_plan(
            canonical,
            entry=float(entry),
            stop=float(stop),
            targets=targets,
            risk_pct=float(risk_pct),
        )

        acceptance = self.execution_acceptance_snapshot(canonical, timeframe)
        blockers = list(acceptance.get("blockers") or [])
        deferred_checks: list[str] = []
        actual_risk = risk_plan.get("actual_risk_pct")
        current_open = (
            (acceptance.get("risk_contract") or {}).get(
                "current_unprotected_open_risk_pct"
            )
        )
        if actual_risk is None:
            deferred_checks.append(
                "BROKER_ROUNDED_ACTUAL_RISK_TO_PHYSICAL_PREFLIGHT"
            )
            projected_trade_risk = float(risk_pct)
        else:
            projected_trade_risk = float(actual_risk)
            if projected_trade_risk > float(policy.max_single_trade_risk_pct) + 1e-9:
                blockers.append("V3_OWNER_SINGLE_TRADE_RISK_CAP_EXCEEDED")

        if current_open is not None:
            projected_total = float(current_open) + projected_trade_risk
            if projected_total > float(policy.max_total_open_unprotected_risk_pct) + 1e-9:
                blockers.append("V3_PROJECTED_OWNER_TOTAL_OPEN_RISK_CAP_EXCEEDED")
        else:
            projected_total = None

        news = projection.get("news_risk") or {}
        if str(news.get("state") or "").upper() in {"NEWS_STALE", "UNAVAILABLE"}:
            if source_mode == "OWNER_MANUAL_PLAN":
                deferred_checks.append("OWNER_MANUAL_NEWS_WARNING_NOT_ENTRY_BLOCKER")
            else:
                blockers.append("NEWS_TRUTH_NOT_FRESH")

        intent = self.execution_intents.create(
            episode_id=episode_id,
            origin_id=origin_id,
            canonical_symbol=canonical,
            direction=direction,
            entry=float(entry),
            stop=float(stop),
            targets=targets,
            requested_risk_pct=float(risk_pct),
            order_type=resolved_order_type,
            owner_note=owner_note,
            context={
                "source_mode": source_mode,
                "timeframe": timeframe.value,
                "horizon_lane": lane,
                "strategy_id": strategy_id,
                "execution_order_type": resolved_order_type,
                "execution_entry_reference_source": manual_context.get(
                    "execution_entry_reference_source"
                ),
                "risk_plan": risk_plan,
                "distance_truth": acceptance.get("distance_truth"),
                "preflight_blockers": list(dict.fromkeys(blockers)),
                "deferred_physical_checks": list(dict.fromkeys(deferred_checks)),
                "projected_total_open_risk_pct": projected_total,
                "news_risk": news,
                "trade_desk_status": td.get("status"),
                **manual_context,
                "broker_writes": 0,
            },
        )
        return {
            "intent": intent,
            "source_mode": source_mode,
            "manual_plan_id": manual_context.get("manual_plan_id"),
            "manual_context": manual_context,
            "order_type": resolved_order_type,
            "execution_entry_reference": float(entry),
            "risk_plan": risk_plan,
            "distance_truth": acceptance.get("distance_truth"),
            "preflight_blockers": list(dict.fromkeys(blockers)),
            "deferred_physical_checks": list(dict.fromkeys(deferred_checks)),
            "preflight_ready": not blockers,
            "projected_total_open_risk_pct": projected_total,
            "horizon_lane": lane,
            "owner_risk_policy": policy.to_dict(),
            "max_single_trade_risk_pct": policy.max_single_trade_risk_pct,
            "max_total_open_risk_pct": policy.max_total_open_unprotected_risk_pct,
            "broker_writes": 0,
        }

    def health(self) -> dict[str, Any]:
        active = self.active
        return {
            "read_only": True,
            "broker_writes": 0,
            "terminal_path": self.worker.config.terminal_path,
            "active": None if active is None else {
                "symbol": active.canonical_symbol,
                "timeframe": active.timeframe.value,
            },
            "market_runtime_status": self.market_runtime.runtime_status(),
            "market_runtime": [row.__dict__ for row in self.market_runtime.health()],
            "event_bus": [row.__dict__ for row in self.bus.health()],
            "active_event_evidence": self.evidence.health().__dict__,
            "research_writer": self._research_writer_lease.snapshot(),
            "research_integrity": dict(self._research_integrity),
            "manual_trade_journal": self.manual_journal.health(),
            "trade_coach_evidence": self.trade_coach_evidence.health(),
            "trade_coach_outcomes": self.trade_coach_outcomes.health().__dict__,
            "journey_engine": {
                "version": self.journey_engine.VERSION,
                "authority": "RESEARCH_SHADOW_ONLY_NO_EXECUTION",
                "broker_writes": 0,
            },
            "journey_episode": self.journey_episode.health().__dict__,
            "execution_acceptance": {
                "policy": self.execution_acceptance_policy.load().to_dict(),
                "binding": self.execution_acceptance_binding.load(),
                "recent_intents": len(self.execution_intents.recent(200)),
                "scanner_policy": self.market_scanner_policy.load().to_dict(),
                "portfolio_candidates": self.portfolio_candidates.snapshot(),
                "broker_writes": 0,
            },
            "runtime_continuity": self.runtime_continuity.health().__dict__,
            "startup_connection_gate": dict(self._startup_connection_gate),
            "universe_active_event_monitor": self.universe_monitor.health().__dict__,
            "universe_symbols": list(self.universe_monitor.symbol_states()),
            "worker": self.worker.health(),
        }

    def close(self) -> None:
        self.runtime_continuity.stop()
        with self._lock:
            outcome_tasks = tuple(self._trade_coach_outcome_tasks.values())
            self._trade_coach_outcome_tasks.clear()
        for task_id in outcome_tasks:
            self.market_runtime.scheduler.remove(task_id)
        self.universe_monitor.stop()
        self.market_runtime.stop()
        self.bus.unsubscribe(self._evidence_subscriber_id)
        self.evidence.close()
        self.bus.close()
        if self._owner_manual_clean_bridge is not None:
            try:
                self._owner_manual_clean_bridge.close()
            except Exception:
                pass
            self._owner_manual_clean_bridge = None
            self._owner_manual_clean_identity = None
        if self._physical_execution_bridge is not None:
            try:
                self._physical_execution_bridge.close()
            except Exception:
                pass
            self._physical_execution_bridge = None
            self._physical_execution_identity = None
        self._research_writer_lease.release()
        self.worker.close()
