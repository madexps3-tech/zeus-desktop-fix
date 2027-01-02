from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import asyncio
from contextlib import suppress
from dataclasses import asdict
import json
from datetime import datetime, timezone
import os
import hashlib
from pathlib import Path
import socket
import threading
from time import monotonic
import webbrowser

from aiohttp import web

from zeus3.broker.terminal_discovery import (
    MT5TerminalDiscoveryError,
    discover_running_mt5_terminals,
    probe_mt5_terminal_identity,
    probe_running_mt5_terminal_identities,
    select_running_mt5_terminal_interactive,
)
from zeus3.chart.runtime import ChartHostRuntime
from zeus3.chart.web import ChartWebApp
from zeus3.contracts.market_data import Timeframe
from zeus3.v19.command_v19_frontend import HTML as COMMAND_HTML
from zeus3.v19.journal_v19_frontend import HTML as JOURNAL_HTML
from zeus3.v19.manual_chart_v19_frontend import HTML as MANUAL_HTML
from zeus3.v19.research_v19_frontend import HTML as RESEARCH_HTML
from zeus3.v19.risk_v19_frontend import HTML as RISK_HTML
from zeus3.v19.strategies_v19_frontend import HTML as STRATEGIES_HTML
from zeus3.v19.system_v19_frontend import HTML as SYSTEM_HTML
from zeus3.v19.trade_desk_v19_frontend import HTML as TRADE_DESK_HTML
from zeus3.v19.world_brain_v19_frontend import HTML as WORLD_BRAIN_HTML, PLUGIN_CONTRACT
from zeus3.v19.v1_engines_frontend import HTML as V1_ENGINES_HTML
from zeus3.v19.v1_mirror_supervisor import V1MirrorSupervisor
from zeus3.v19.world_brain_bridge import V19WorldBrainBridge
from zeus3.v19.integrated_world_brain_producer import IntegratedWorldBrainProducer, CACHED_TIMEFRAMES
from zeus3.legacy_adapters.world_brain_research_v06 import SEVEN_MARKETS
from zeus3.market_data.subscriptions import SubscriptionPriority
from zeus3.market_data.scheduler import ReadKind
from zeus3.v19.native_auto_dispatcher import V19NativeAutoDispatcher
from zeus3.v19.session_clock import session_clock_snapshot
from zeus3.v19.trailing_runtime import V19TrailingManager
from zeus3.v19.system_runtime import V19TerminalPreferenceStore
from zeus3.v19.physical_acceptance import V19PhysicalAcceptanceVerifier
from zeus3.legacy_adapters.hephaestus_status import hephaestus_read_only_status
from zeus3.legacy_adapters.hephaestus_update import stage_v19_update_bytes
from zeus3.research.management_challenger import CHALLENGERS, ManagementResearchConfig
from zeus3.research.management_replay import (
    EPISODE_SCHEMA,
    SIERRA_SCHEMA,
    ManagementReplayLoader,
)
from zeus3.v19.research_ruleset_freeze import ResearchRulesetFreezeStore
from zeus3.research.integrity import ResearchWriterBusyError


class V19WebApp(ChartWebApp):
    """Separate V1.9 owner UI server over the proven V1.8.1 backend runtime."""

    def __init__(self, runtime: ChartHostRuntime) -> None:
        print("Preparing the server.", flush=True)
        super().__init__(runtime)
        self.trailing = V19TrailingManager()
        # Stage-8 V1 management uses the existing physical V3 broker bridge.
        # Explicit owner flag PLUS exact DEMO binding and existing management
        # authority are all required; default remains disabled.
        self.v1_mirror_supervisor = V1MirrorSupervisor(
            enabled=os.environ.get('ZEUS_V1_MIRROR_OWNER_ACTIVATION', '0') == '1')
        self._v1_mirror_last_tick = {'status':'BLOCKED',
            'blockers':['V1_MIRROR_OWNER_ACTIVATION_OFF'], 'broker_writes':0}
        self.ruleset_freezes = ResearchRulesetFreezeStore(
            root=self.runtime.journey_episode.path.parent,
        )
        self.terminal_preferences = V19TerminalPreferenceStore()
        self.physical_acceptance = V19PhysicalAcceptanceVerifier()
        self.legacy_world_brain_bridge = V19WorldBrainBridge()
        self.native_auto = V19NativeAutoDispatcher(
            self.legacy_world_brain_bridge
        )
        # The research brain starts after the page is already answering.
        # A large journal must not keep the window closed.
        self.integrated_brain = None
        brain_start_error = None
        self._v1_demo_last_tick = {'status':'BLOCKED', 'blockers':['V1_DEMO_OWNER_AUTO_OFF'], 'broker_writes':0}
        self._brain_task: asyncio.Task[None] | None = None
        self._brain_last_tick: dict | None = (
            None if brain_start_error is None else
            {'status': 'RESEARCH_PRODUCER_FAIL_CLOSED', 'error': brain_start_error, 'broker_writes': 0}
        )
        self._trailing_task: asyncio.Task[None] | None = None
        self._trailing_last_tick: dict | None = None
        self._native_auto_task: asyncio.Task[None] | None = None
        self._native_auto_last_tick: dict | None = None
        self._boot_task: asyncio.Task[None] | None = None
        self._terminal_probe_lock = threading.RLock()
        self._terminal_probe_cache_paths: tuple[str, ...] = ()
        self._terminal_probe_cache_rows: tuple[dict, ...] = ()
        self._terminal_probe_cache_monotonic = 0.0
        self._runtime_switching = False
        self._runtime_switch_lock = asyncio.Lock()
        self._runtime_use_lock = asyncio.Lock()
        self._last_runtime_switch: dict | None = None
        print("Server is prepared.", flush=True)

    def _new_integrated_brain(self, runtime: ChartHostRuntime) -> IntegratedWorldBrainProducer:
        """Scope persistent research memory to the actual bound MT5 account.

        The original Sierra adapter stays attached to each ChartHostRuntime.
        No account's price areas may carry into another account on hot switch.
        """
        try:
            account = runtime.worker.account_snapshot()
            if not int(account.login) or not str(account.server).strip():
                raise ValueError('unbound MT5 account')
            identity = (int(account.login), str(account.server),
                        str(runtime.worker.config.terminal_path or ''))
        except Exception:
            # Unbound/test runtime gets ephemeral, non-shareable memory, never
            # a reusable account journal. All trade permissions remain blocked.
            identity = ('ACCOUNT_UNVERIFIED_SESSION', id(runtime), os.getpid())
        scope = hashlib.sha256(repr(identity).encode('utf-8')).hexdigest()[:20]
        # Seven original source-verified V1 rules appear in the existing
        # owner's strategy matrix as SHADOW, never EXECUTE by default.
        from zeus3.v19.v1_strategy_owner_registry import ensure_shadow_rules
        ensure_shadow_rules(runtime)
        return IntegratedWorldBrainProducer(
            runtime,
            journal_root=runtime.journey_episode.path.parent / 'v19_integrated_world_brain' / scope,
            bridge=self.legacy_world_brain_bridge,
        )

    @staticmethod
    def _reset_brain_to_wait(runtime: ChartHostRuntime) -> None:
        """Account switch fails closed even if persistent UI state was fresh."""
        for symbol in SEVEN_MARKETS:
            old = runtime.world_brain.snapshot(symbol)
            missing = runtime.world_brain.missing_state(symbol)
            missing['sequence'] = int(old.get('sequence') or 0) + 1
            missing['execution_reason'] = 'Account switched; awaiting new account-bound World Brain evidence.'
            missing['reason_codes'] = ['WORLD_BRAIN_ACCOUNT_SWITCH_RESET']
            runtime.update_world_brain_state(missing)

    async def _trailing_loop(self) -> None:
        while True:
            try:
                async with self._runtime_use_lock:
                    if self._runtime_switching:
                        await asyncio.sleep(0.05)
                        continue
                    runtime = self.runtime
                    self._trailing_last_tick = await asyncio.to_thread(
                        self.trailing.tick, runtime
                    )
                    # Same single-owner loop; no competing MT5 client/task.
                    self._v1_mirror_last_tick = await asyncio.to_thread(
                        self.v1_mirror_supervisor.tick, runtime)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._trailing_last_tick = {
                    "schema_version": "ZEUS3_V19_TRAILING_V0_1",
                    "evaluated": 0,
                    "results": [],
                    "broker_writes": 0,
                    "loop_error": f"{type(exc).__name__}: {exc}",
                }
            await asyncio.sleep(1.0)

    async def _native_auto_loop(self) -> None:
        while True:
            try:
                async with self._runtime_use_lock:
                    if self._runtime_switching:
                        await asyncio.sleep(0.05)
                        continue
                    runtime = self.runtime
                    self._native_auto_last_tick = await asyncio.to_thread(
                        self.native_auto.tick,
                        runtime,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._native_auto_last_tick = {
                    "status": "ERROR_FAIL_CLOSED",
                    "blockers": [
                        f"NATIVE_AUTO_LOOP:{type(exc).__name__}:{exc}"
                    ],
                    "broker_writes": 0,
                }
            await asyncio.sleep(1.0)

    def _subscribe_world_brain_reads(self) -> None:
        """Observe the existing V3 seven-market feeds; NEVER add MT5 reads.

        UniverseActiveEventMonitor owns the shared M1/M5/M15/H1/H4/D1
        warm-up and recent-bar scheduler tasks. ActiveChart adds its own
        high-priority subscriptions. A World Brain reader must not register
        competing broker tasks on the single serialised MT5 worker.
        Missing/stale feeds remain visible in World Brain cache diagnostics;
        they do not trigger unbounded retry reads or trading permission.
        """
        return None

    async def _integrated_brain_loop(self) -> None:
        while True:
            try:
                # _runtime_use_lock also serializes account/runtime replacement.
                async with self._runtime_use_lock:
                    if self._runtime_switching:
                        await asyncio.sleep(0.05)
                        continue
                    if self.integrated_brain is None:
                        self._brain_last_tick = {'status': 'RESEARCH_PRODUCER_NOT_BOUND', 'broker_writes': 0}
                        await asyncio.sleep(0.05)
                        continue
                    result = await asyncio.to_thread(self.integrated_brain.tick)
                    self._brain_last_tick = {
                        'status': result['status'],
                        'as_of_utc': result['as_of_utc'],
                        'research_revision': result['research_revision'],
                        'sierra_evidence': result['sierra_evidence'],
                        'broker_writes': 0,
                    }
                    # Same server-owner loop *after* the existing research
                    # projection is published. This is a separate, source-pinned
                    # V1 DEMO path; default blocked. V0.6 research never
                    # manufactures BUY/SELL or broker authority.
                    runtime = self.runtime
                    # A failed orphaned-proposal crash scrub must block ALL V1
                    # broker handoffs, even though the research reader may run.
                    recovery_error = getattr(self, '_v1_crash_recovery_error', None)
                    owner = (None if recovery_error is not None else
                             getattr(self.integrated_brain, 'v1_auto_orchestrator', None))
                    if recovery_error is not None:
                        self._v1_demo_last_tick = {
                            'status': 'BLOCKED',
                            'blockers': ['V1_CANONICAL_CRASH_RECOVERY_NOT_VERIFIED'],
                            'broker_writes': 0,
                        }
                    elif owner is not None:
                        self._v1_demo_last_tick = await asyncio.to_thread(
                            owner.tick, runtime, self.integrated_brain.last_v1_rc3 or {},
                            self.integrated_brain.last_v1_market_quotes)
                        if isinstance(self._v1_demo_last_tick,dict):
                            self._v1_demo_last_tick.setdefault('capture_cycle_id',
                                self.integrated_brain.last_v1_market_quotes.get('capture_cycle_id'))
                    else:
                        self._v1_demo_last_tick = {
                            'status':'BLOCKED','blockers':['V1_OWNER_DEMO_ENTRY_NOT_INITIALIZED'],
                            'broker_writes':0}

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._brain_last_tick = {
                    'status': 'FAIL_CLOSED',
                    'error': f'{type(exc).__name__}: {exc}',
                    'broker_writes': 0,
                }
            # Research and original V1 signals consume the EXISTING V3 cache;
            # they never create another MT5 subscription. Five-second cadence
            # reduces sampling blind spots while retaining the strict five-second
            # BROKER quote execution veto (stale ticks remain blocked).
            await asyncio.sleep(5.0)

    @staticmethod
    def _scrub_orphaned_v1_demo_authority(runtime: ChartHostRuntime) -> int:
        """Fail closed after a crash mid-V1 proposal/MT5 handoff.

        Canonical World Brain states are persisted by the original V3 store.
        A process crash skips the per-tick finally restoration, so startup
        must revoke ONLY V1-owned transient proposal states before the
        existing native AUTO worker can examine anything from disk.
        """
        cleaned = 0
        for symbol in SEVEN_MARKETS:
            stored = runtime.world_brain.snapshot(symbol)
            if stored.get('state_source') != 'ORIGINAL_V1_RC3_DEMO_STRATEGY_PROPOSAL_NOT_V06_RESEARCH':
                continue
            restored = dict(stored)
            restored.update({
                'sequence': int(stored.get('sequence') or 0) + 1,
                'timestamp_utc': datetime.now(timezone.utc).isoformat(),
                'execution_authority': 'BLOCKED',
                'execution_reason': 'Recovered interrupted original V1 DEMO handoff: order outcome unknown.',
                'auto_proposal': None,
                'decision_id': None,
                'research_flags': list(dict.fromkeys([
                    *(stored.get('research_context_flags_before_v1') or []),
                    'V1_INTERRUPTED_BROKER_RESULT_RECONCILIATION_REQUIRED',
                ])),
                'state_source': 'V1_DEMO_CRASH_RECOVERY_NO_AUTO_AUTHORITY',
                'reason_codes': ['V1_ORPHANED_TRANSIENT_AUTHORITY_REVOKED'],
                'broker_writes': 0,
            })
            runtime.update_world_brain_state(restored)
            cleaned += 1
        return cleaned

    async def on_startup(self, app: web.Application) -> None:
        await super().on_startup(app)
        print("The page is accepting.", flush=True)
        self._boot_task = asyncio.create_task(self._boot_after_open(), name="v19-boot")

    async def _boot_after_open(self) -> None:
        """Research and the auto loops start after the chart has had the feed."""
        await asyncio.sleep(45)
        try:
            self.integrated_brain = await asyncio.to_thread(self._new_integrated_brain, self.runtime)
            self._brain_last_tick = None
        except Exception as exc:
            self.integrated_brain = None
            self._brain_last_tick = {
                'status': 'RESEARCH_PRODUCER_FAIL_CLOSED',
                'error': f'{type(exc).__name__}: {exc}',
                'broker_writes': 0,
            }
        try:
            self._v1_crash_recovery_count = await asyncio.to_thread(
                self._scrub_orphaned_v1_demo_authority, self.runtime)
            self._v1_crash_recovery_error = None
        except Exception as exc:
            self._v1_crash_recovery_error = f'{type(exc).__name__}: {exc}'
            self._v1_demo_last_tick = {
                'status': 'BLOCKED',
                'blockers': ['V1_CANONICAL_CRASH_RECOVERY_NOT_VERIFIED'],
                'broker_writes': 0,
            }
        try:
            from gold_shadow.hunt import start as start_shadow_hunt
            start_shadow_hunt()
        except Exception:
            pass
        if self.integrated_brain is not None:
            try:
                self._subscribe_world_brain_reads()
                self._brain_task = asyncio.create_task(
                    self._integrated_brain_loop(), name='v19-integrated-world-brain',
                )
            except Exception as exc:
                self._brain_last_tick = {'status': 'RESEARCH_PRODUCER_FAIL_CLOSED',
                                         'error': f'{type(exc).__name__}: {exc}',
                                         'broker_writes': 0}
        self._trailing_task = asyncio.create_task(
            self._trailing_loop(), name="v19-server-trailing"
        )
        if self._v1_crash_recovery_error is None:
            self._native_auto_task = asyncio.create_task(
                self._native_auto_loop(), name="v19-native-auto-dispatcher"
            )
        else:
            self._native_auto_last_tick = {
                'status': 'BLOCKED',
                'blockers': ['V1_ORPHANED_CANONICAL_EXECUTION_STATE_UNVERIFIED'],
                'broker_writes': 0,
            }
        print("Research is loaded.", flush=True)

    async def on_cleanup(self, app: web.Application) -> None:
        if self._brain_task is not None:
            self._brain_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._brain_task
            self._brain_task = None
        if self._trailing_task is not None:
            self._trailing_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._trailing_task
            self._trailing_task = None
        if self._native_auto_task is not None:
            self._native_auto_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._native_auto_task
            self._native_auto_task = None
        await super().on_cleanup(app)

    async def build_info(self, request: web.Request) -> web.Response:
        candidates = (
            Path.cwd() / "BUILD_INFO.json",
            Path(__file__).resolve().parents[3] / "BUILD_INFO.json",
        )
        row: dict = {}
        source = None
        for candidate in candidates:
            try:
                if candidate.is_file():
                    row = json.loads(candidate.read_text(encoding="utf-8-sig"))
                    source = str(candidate)
                    break
            except Exception:
                continue
        source_head = str(
            row.get("source_head_sha")
            or row.get("git_sha")
            or os.environ.get("ZEUS_BUILD_SHA")
            or "DEV"
        )
        return web.json_response(
            {
                "ok": True,
                "build": {
                    "source_head_sha": source_head,
                    "short_sha": source_head[:8] if source_head != "DEV" else "DEV",
                    "run_number": row.get("run_number"),
                    "built_at_utc": row.get("built_at_utc"),
                    "release_level": row.get("release_level"),
                    "source": source,
                },
                "broker_writes": 0,
            }
        )

    async def native_auto_snapshot(self, request: web.Request) -> web.Response:
        snapshot = await asyncio.to_thread(
            self.native_auto.snapshot,
            self.runtime,
        )
        return web.json_response(
            {
                "ok": True,
                "native_auto": {
                    **snapshot,
                    "server_loop": {
                        "running": (
                            self._native_auto_task is not None
                            and not self._native_auto_task.done()
                        ),
                        "last_tick": self._native_auto_last_tick,
                    },
                },
                "broker_writes": 0,
            }
        )

    async def owner_order_submit(self, request: web.Request) -> web.Response:
        """One HTTP request for the owner low-latency broker path."""
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            symbol = str(body.get("symbol") or "XAUUSD").upper().strip()
            timeframe = Timeframe(str(body.get("timeframe") or "M5").upper())
            entry_raw = body.get("entry")
            entry = (
                None
                if entry_raw in {None, ""}
                else float(entry_raw)
            )
            stop = float(body["stop"])
            targets = tuple(float(x) for x in (body.get("targets") or ()))
            raw_target_specs = body.get("target_specs")
            if raw_target_specs is None:
                raw_target_specs = []
            if not isinstance(raw_target_specs, list):
                raise ValueError("target_specs must be a list")
            target_specs = tuple(
                {
                    "kind": str(row.get("kind") or "").upper().strip(),
                    "value": float(row.get("value")),
                }
                for row in raw_target_specs
                if isinstance(row, dict)
            )
            risk_raw = body.get("requested_risk_pct")
            requested_risk = (
                None if risk_raw in {None, ""} else float(risk_raw)
            )
            order_type = str(body["order_type"]).upper().strip()
            horizon_lane = str(body.get("horizon_lane") or "INTRADAY").upper()
            owner_note = str(
                body.get("owner_note")
                or f"ZEUS V3 V1.9 FAST OWNER ORDER {order_type}"
            )
            if body.get("matched") is False:
                return web.json_response(
                    {
                        "ok": False,
                        "submitted": False,
                        "message": "No terminal match. Nothing sent.",
                    }
                )
            from zeus3.v19.signals_page import _hand_level_done

            pair = str(body.get("pair") or symbol).upper()
            if _hand_level_done(pair, body):
                return web.json_response(
                    {
                        "ok": False,
                        "submitted": False,
                        "message": "That level is done.",
                    }
                )

            payload = await asyncio.to_thread(
                self.runtime.execute_owner_order_clean,
                symbol=symbol,
                timeframe=timeframe,
                order_type=order_type,
                requested_entry=entry,
                stop=stop,
                targets=targets,
                target_specs=target_specs,
                requested_risk_pct=requested_risk,
                horizon_lane=horizon_lane,
                owner_note=owner_note,
            )
            try:
                from zeus3.v19.signals_engine import note_placed, remember_receipt

                execution = payload.get("execution") if isinstance(payload, dict) else {}
                broker = execution.get("broker_result") if isinstance(execution, dict) else {}
                plan = execution.get("plan") if isinstance(execution, dict) and isinstance(execution.get("plan"), dict) else {}
                ticket = 0
                sources = (
                    execution if isinstance(execution, dict) else {},
                    broker if isinstance(broker, dict) else {},
                    payload if isinstance(payload, dict) else {},
                )
                for source in sources:
                    for key in ("position_id", "position", "ticket", "deal", "order", "order_id"):
                        try:
                            number = int(source.get(key) or 0)
                        except (TypeError, ValueError):
                            number = 0
                        if number > 0:
                            ticket = number
                            break
                    if ticket > 0:
                        break
                volume = plan.get("volume")
                if volume in (None, "") and isinstance(execution, dict):
                    volume = execution.get("volume")
                if payload.get("submitted") or ticket:
                    note = owner_note.upper()
                    if "SIGNALS PAGE" in note or note.startswith("GOLD ADD"):
                        remember_receipt(symbol, ticket, volume, order_type)
                    else:
                        side = "BUY" if "BUY" in order_type else ("SELL" if "SELL" in order_type else "")
                        note_placed({
                            "who": "manual",
                            "symbol": symbol,
                            "chart": "FAST" if "FAST" in note else "",
                            "side": side,
                            "order": order_type,
                            "entry": entry,
                            "stop": stop,
                            "targets": list(targets),
                            "target": targets[0] if targets else None,
                            "ticket": ticket,
                            "lot": volume,
                            "note": owner_note,
                            "owner": "manual",
                        })
            except Exception:
                pass
            return web.json_response({"ok": True, **payload})
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def owner_manual_live_management(
        self, request: web.Request
    ) -> web.Response:
        try:
            row = await asyncio.to_thread(
                self.runtime.owner_manual_live_management_snapshot
            )
            return web.json_response(
                {"ok": True, "live_management": row, "broker_writes": 0}
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=503,
            )

    async def reset_owner_manual_dd_lock(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            row = await asyncio.to_thread(
                self.runtime.reset_owner_manual_dd_lock
            )
            return web.json_response(
                {"ok": True, "account_dd_reset": row, "broker_writes": 0}
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def trailing_snapshot(self, request: web.Request) -> web.Response:
        payload = self.trailing.snapshot()
        payload["server_loop"] = {
            "running": self._trailing_task is not None and not self._trailing_task.done(),
            "last_tick": self._trailing_last_tick,
        }
        return web.json_response({"ok": True, "trailing": payload, "broker_writes": 0})

    async def trade_desk_management_history(
        self, request: web.Request
    ) -> web.Response:
        payload = await asyncio.to_thread(
            self.runtime.physical_management_history_snapshot
        )
        return web.json_response(
            {
                "ok": True,
                "management_history": payload,
                "broker_writes": 0,
            }
        )

    async def configure_trailing(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            locks = body.get("achieved_r_locks") or ()
            if not isinstance(locks, list):
                raise ValueError(
                    "achieved_r_locks must be a list of [trigger_r, lock_r] pairs"
                )
            row = await asyncio.to_thread(
                self.trailing.configure,
                plan_id=str(body["plan_id"]),
                mode=str(body["mode"]),
                achieved_r_locks=locks,
            )
            return web.json_response(
                {"ok": True, "trail_policy": row, "broker_writes": 0}
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def arm_trailing(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            row = await asyncio.to_thread(
                self.trailing.arm,
                plan_id=str(body["plan_id"]),
                armed=bool(body.get("armed")),
            )
            return web.json_response(
                {"ok": True, "trail_policy": row, "broker_writes": 0}
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def update_v3_risk_settings(self, request: web.Request) -> web.Response:
        """V1.9 owner-risk editor over the existing acceptance-policy contract."""
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            current = self.runtime.execution_acceptance_policy.load()
            correlated_raw = body.get("max_correlated_bucket_risk_pct")
            loss_guard_touched = (
                "max_daily_loss_pct" in body
                or "max_account_drawdown_pct" in body
            )
            daily_loss_raw = (
                current.max_daily_loss_pct
                if "max_daily_loss_pct" not in body
                else body.get("max_daily_loss_pct")
            )
            drawdown_raw = (
                current.max_account_drawdown_pct
                if "max_account_drawdown_pct" not in body
                else body.get("max_account_drawdown_pct")
            )
            profit_stop_touched = "daily_profit_stop_pct" in body
            profit_stop_raw = (
                current.daily_profit_stop_pct
                if not profit_stop_touched
                else body.get("daily_profit_stop_pct")
            )
            row = await asyncio.to_thread(
                self.runtime.update_execution_acceptance_controls,
                default_trade_risk_pct=float(body["default_trade_risk_pct"]),
                max_single_trade_risk_pct=float(body["max_single_trade_risk_pct"]),
                max_total_open_unprotected_risk_pct=float(
                    body["max_total_open_unprotected_risk_pct"]
                ),
                max_correlated_bucket_risk_pct=(
                    None
                    if correlated_raw in {None, ""}
                    else float(correlated_raw)
                ),
                set_correlated_bucket_cap=(
                    "max_correlated_bucket_risk_pct" in body
                ),
                lane_risk_pct=(
                    None
                    if "lane_risk_pct" not in body
                    else {
                        str(k): float(v)
                        for k, v in (body.get("lane_risk_pct") or {}).items()
                    }
                ),
                symbol_risk_pct=(
                    None
                    if "symbol_risk_pct" not in body
                    else {
                        str(k): float(v)
                        for k, v in (body.get("symbol_risk_pct") or {}).items()
                    }
                ),
                set_risk_controls=True,
                max_daily_loss_pct=(
                    None
                    if daily_loss_raw in {None, ""}
                    else float(daily_loss_raw)
                ),
                max_account_drawdown_pct=(
                    None
                    if drawdown_raw in {None, ""}
                    else float(drawdown_raw)
                ),
                set_loss_guards=loss_guard_touched,
                daily_profit_stop_pct=(
                    None
                    if profit_stop_raw in {None, ""}
                    else float(profit_stop_raw)
                ),
                set_daily_profit_stop=profit_stop_touched,
            )
            return web.json_response({"ok": True, **row, "broker_writes": 0})
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def physical_acceptance_snapshot(self, request: web.Request) -> web.Response:
        symbol = request.query.get("symbol")
        try:
            snapshot = await asyncio.to_thread(
                self.physical_acceptance.snapshot,
                self.runtime,
                None if symbol in {None, ""} else str(symbol).upper(),
            )
            audit = await asyncio.to_thread(
                self.physical_acceptance.snapshot_audit
            )
            return web.json_response(
                {
                    "ok": True,
                    "physical_acceptance": snapshot,
                    "acceptance_audit": audit,
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=503,
            )

    async def create_physical_acceptance_checkpoint(
        self, request: web.Request
    ) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            checkpoint = await asyncio.to_thread(
                self.physical_acceptance.create_restart_checkpoint,
                self.runtime,
                (
                    None
                    if body.get("symbol") in {None, ""}
                    else str(body.get("symbol")).upper()
                ),
            )
            return web.json_response(
                {
                    "ok": True,
                    "checkpoint": checkpoint,
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def verify_physical_acceptance_restart(
        self, request: web.Request
    ) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            verification = await asyncio.to_thread(
                self.physical_acceptance.verify_restart,
                self.runtime,
                str(body["checkpoint_id"]),
                (
                    None
                    if body.get("symbol") in {None, ""}
                    else str(body.get("symbol")).upper()
                ),
            )
            return web.json_response(
                {
                    "ok": True,
                    "restart_verification": verification,
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )


    async def record_physical_acceptance_outage(
        self, request: web.Request
    ) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            row = await asyncio.to_thread(
                self.physical_acceptance.record_outage_scenario,
                scenario=str(body["scenario"]),
                passed=bool(body.get("passed")),
                evidence=str(body.get("evidence") or ""),
                unexpected_broker_writes=int(
                    body.get("unexpected_broker_writes") or 0
                ),
            )
            matrix = await asyncio.to_thread(
                self.physical_acceptance.outage_matrix_status
            )
            return web.json_response(
                {
                    "ok": True,
                    "outage_result": row,
                    "outage_matrix": matrix,
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    def _terminal_identity_snapshot(
        self,
        discovered_paths: tuple[str, ...],
        *,
        force: bool = False,
        max_age_seconds: float = 30.0,
    ) -> tuple[dict, ...]:
        current_path = str(self.runtime.worker.config.terminal_path or "")
        current_account = self.runtime.worker.account_snapshot()
        current_environment = getattr(
            current_account.environment,
            "value",
            str(current_account.environment),
        )
        # The active runtime is authoritative and must remain visible even if
        # Windows process discovery is temporarily incomplete/unavailable.
        paths = tuple(
            dict.fromkeys(
                [
                    *(str(Path(x)) for x in discovered_paths if str(x).strip()),
                    *([str(Path(current_path))] if current_path else []),
                ]
            )
        )
        current_norm = os.path.normcase(os.path.normpath(current_path))
        now = monotonic()

        active_row = {
            "terminal_path": current_path,
            "probe_ok": True,
            "current_runtime": True,
            "connection_state": "ACTIVE",
            "login": int(current_account.login),
            "server": str(current_account.server),
            "company": current_account.company,
            "environment": str(current_environment),
            "trade_allowed": current_account.trade_allowed,
            "balance": current_account.balance,
            "equity": current_account.equity,
            "profile_id": str(current_account.profile_id),
            "broker_writes": 0,
        }

        with self._terminal_probe_lock:
            if (
                not force
                and paths == self._terminal_probe_cache_paths
                and self._terminal_probe_cache_rows
                and (now - self._terminal_probe_cache_monotonic)
                <= float(max_age_seconds)
            ):
                # Never cache the active login/server identity. A user can
                # change account inside MT5 while ZEUS is running; surface that
                # drift immediately while retaining cached non-active probes.
                rows: list[dict] = []
                found_active = False
                for cached in self._terminal_probe_cache_rows:
                    row = dict(cached)
                    if os.path.normcase(
                        os.path.normpath(str(row.get("terminal_path") or ""))
                    ) == current_norm:
                        row = dict(active_row)
                        found_active = True
                    rows.append(row)
                if current_path and not found_active:
                    rows.append(dict(active_row))
                return tuple(rows)

        rows_by_path: dict[str, dict] = {}
        probe_paths: list[str] = []
        for path in paths:
            norm = os.path.normcase(os.path.normpath(path))
            if norm == current_norm:
                rows_by_path[path] = dict(active_row)
            else:
                probe_paths.append(path)

        # Identity probes spawn isolated read-only MT5 subprocesses. Probe
        # non-active terminals concurrently so one slow/broken terminal cannot
        # freeze the whole account selector.
        if probe_paths:
            workers = max(1, min(4, len(probe_paths)))
            with ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="zeus-mt5-probe",
            ) as pool:
                future_map = {
                    pool.submit(probe_mt5_terminal_identity, path): path
                    for path in probe_paths
                }
                for future in as_completed(future_map):
                    path = future_map[future]
                    try:
                        row = dict(future.result())
                    except Exception as exc:
                        row = {
                            "terminal_path": path,
                            "probe_ok": False,
                            "error": f"{type(exc).__name__}: {exc}",
                            "broker_writes": 0,
                        }
                    row["current_runtime"] = False
                    row["connection_state"] = (
                        "AVAILABLE" if bool(row.get("probe_ok")) else "UNAVAILABLE"
                    )
                    rows_by_path[path] = row

        rows = tuple(
            dict(
                rows_by_path.get(
                    path,
                    {
                        "terminal_path": path,
                        "probe_ok": False,
                        "current_runtime": False,
                        "connection_state": "UNAVAILABLE",
                        "error": "identity probe returned no row",
                        "broker_writes": 0,
                    },
                )
            )
            for path in paths
        )
        with self._terminal_probe_lock:
            self._terminal_probe_cache_paths = paths
            self._terminal_probe_cache_rows = tuple(dict(x) for x in rows)
            self._terminal_probe_cache_monotonic = monotonic()
        return tuple(dict(x) for x in rows)

    async def terminal_identities_snapshot(
        self, request: web.Request
    ) -> web.Response:
        discovery_error = None
        try:
            terminals = await asyncio.to_thread(discover_running_mt5_terminals)
        except Exception as exc:
            terminals = ()
            discovery_error = f"{type(exc).__name__}: {exc}"
        try:
            force = str(request.query.get("force") or "").strip().lower() in {
                "1",
                "true",
                "yes",
            }
            rows = await asyncio.to_thread(
                self._terminal_identity_snapshot,
                tuple(terminals),
                force=force,
            )
            active = next(
                (dict(row) for row in rows if bool(row.get("current_runtime"))),
                {},
            )
            return web.json_response(
                {
                    "ok": True,
                    "terminal_identities": list(rows),
                    "count": len(rows),
                    "current_terminal_path": str(
                        self.runtime.worker.config.terminal_path or ""
                    ),
                    "account": {
                        "login": active.get("login"),
                        "server": active.get("server"),
                        "company": active.get("company"),
                        "environment": active.get("environment"),
                        "trade_allowed": active.get("trade_allowed"),
                    },
                    "runtime_switching": bool(self._runtime_switching),
                    "last_runtime_switch": self._last_runtime_switch,
                    "terminal_discovery_error": discovery_error,
                    "selector_source": "RUNNING_MT5_TERMINALS_PARALLEL_IDENTITY_PROBE",
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=503,
            )

    @web.middleware
    async def _runtime_switch_guard(
        self,
        request: web.Request,
        handler,
    ) -> web.StreamResponse:
        if self._runtime_switching:
            return web.json_response(
                {
                    "ok": False,
                    "message": "MT5 account switch in progress; broker/runtime APIs are temporarily fail-closed",
                    "runtime_switching": True,
                    "broker_writes": 0,
                },
                status=503,
            )
        return await handler(request)

    def _subscribe_current_runtime_bus(self) -> None:
        self._subscription = self.runtime.bus.subscribe(
            "phase3-websocket",
            self._event_callback,
            max_coalesced_keys=256,
            max_critical_backlog=1024,
        )

    async def switch_active_mt5_account(
        self,
        request: web.Request,
    ) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            selected_path = str(Path(str(body.get("terminal_path") or "").strip()))
            if not selected_path:
                raise ValueError("terminal_path is required")

            async with self._runtime_switch_lock:
                self._runtime_switching = True
                try:
                    terminals = await asyncio.to_thread(
                        discover_running_mt5_terminals
                    )
                    identities = await asyncio.to_thread(
                        self._terminal_identity_snapshot,
                        tuple(terminals),
                        force=True,
                    )
                    wanted = os.path.normcase(os.path.normpath(selected_path))
                    selected = next(
                        (
                            dict(row)
                            for row in identities
                            if os.path.normcase(
                                os.path.normpath(
                                    str(row.get("terminal_path") or "")
                                )
                            )
                            == wanted
                        ),
                        None,
                    )
                    if selected is None:
                        raise ValueError(
                            "selected terminal is not in the current running MT5 identity set"
                        )
                    if not bool(selected.get("probe_ok")):
                        raise RuntimeError(
                            "selected MT5 identity probe failed: "
                            + str(selected.get("error") or "unknown error")
                        )

                    old_runtime = self.runtime
                    old_account = await asyncio.to_thread(
                        old_runtime.worker.account_snapshot
                    )
                    old_path = str(old_runtime.worker.config.terminal_path or "")
                    old_identity = {
                        "login": int(old_account.login),
                        "server": str(old_account.server),
                        "company": old_account.company,
                        "terminal_path": old_path,
                    }
                    same_connection = bool(
                        os.path.normcase(os.path.normpath(old_path)) == wanted
                        and int(selected["login"]) == int(old_account.login)
                        and str(selected["server"]) == str(old_account.server)
                    )
                    if same_connection:
                        row = await asyncio.to_thread(
                            self.terminal_preferences.save,
                            selected_path,
                            discovered_paths=terminals,
                            expected_login=int(selected["login"]),
                            expected_server=str(selected["server"]),
                            expected_company=selected.get("company"),
                        )
                        result = {
                            "switched": False,
                            "already_active": True,
                            "account": selected,
                            "terminal_preference": row,
                            "broker_writes": 0,
                        }
                        self._last_runtime_switch = dict(result)
                        return web.json_response({"ok": True, **result})

                    old_positions = await asyncio.to_thread(
                        old_runtime.worker.positions_snapshot
                    )
                    old_orders = await asyncio.to_thread(
                        old_runtime.worker.orders_snapshot
                    )
                    exposure_count = len(old_positions) + len(old_orders)
                    if (
                        exposure_count > 0
                        and body.get("acknowledge_open_exposure") is not True
                    ):
                        raise PermissionError(
                            "current MT5 account has open positions/pending orders; "
                            "explicit acknowledge_open_exposure=true is required because "
                            "ZEUS management will leave that account during the switch"
                        )

                    async with self._runtime_use_lock:
                        disarm = await asyncio.to_thread(
                            old_runtime.prepare_mt5_account_switch
                        )
                        if self._subscription is not None:
                            try:
                                old_runtime.bus.unsubscribe(self._subscription)
                            except Exception:
                                pass
                            self._subscription = None

                        await asyncio.to_thread(old_runtime.close)

                        new_runtime = None
                        try:
                            new_runtime = await asyncio.to_thread(
                                ChartHostRuntime.bootstrap,
                                terminal_path=selected_path,
                                expected_login=int(selected["login"]),
                                expected_server=str(selected["server"]),
                                expected_company=selected.get("company"),
                            )
                        except Exception as switch_exc:
                            rollback_error = None
                            try:
                                rollback = await asyncio.to_thread(
                                    ChartHostRuntime.bootstrap,
                                    terminal_path=old_path,
                                    expected_login=int(old_identity["login"]),
                                    expected_server=str(old_identity["server"]),
                                    expected_company=old_identity.get("company"),
                                )
                                self.runtime = rollback
                                self._reset_brain_to_wait(rollback)
                                try:
                                    self.integrated_brain = self._new_integrated_brain(rollback)
                                    self._subscribe_world_brain_reads()
                                except Exception as brain_exc:
                                    self.integrated_brain = None
                                    self._brain_last_tick = {'status': 'FAIL_CLOSED',
                                        'error': f'{type(brain_exc).__name__}: {brain_exc}',
                                        'broker_writes': 0}
                                self._subscribe_current_runtime_bus()
                            except Exception as rollback_exc:
                                rollback_error = (
                                    f"{type(rollback_exc).__name__}: {rollback_exc}"
                                )
                                self.runtime = old_runtime
                            raise RuntimeError(
                                "MT5_ACCOUNT_SWITCH_FAILED"
                                + (
                                    " · previous connection restored"
                                    if rollback_error is None
                                    else " · ROLLBACK_FAILED_RESTART_ZEUS · "
                                    + rollback_error
                                )
                                + " · target error "
                                + f"{type(switch_exc).__name__}: {switch_exc}"
                            ) from switch_exc

                        self.runtime = new_runtime
                        self._reset_brain_to_wait(new_runtime)
                        self._brain_last_tick = {'status': 'ACCOUNT_SWITCH_RESET_WAIT', 'broker_writes': 0}
                        try:
                            self.integrated_brain = self._new_integrated_brain(new_runtime)
                            self._subscribe_world_brain_reads()
                        except Exception as brain_exc:
                            self.integrated_brain = None
                            self._brain_last_tick = {'status': 'FAIL_CLOSED',
                                'error': f'{type(brain_exc).__name__}: {brain_exc}',
                                'broker_writes': 0}
                        self._subscribe_current_runtime_bus()

                    preference_error = None
                    try:
                        preference = await asyncio.to_thread(
                            self.terminal_preferences.save,
                            selected_path,
                            discovered_paths=terminals,
                            expected_login=int(selected["login"]),
                            expected_server=str(selected["server"]),
                            expected_company=selected.get("company"),
                        )
                    except Exception as exc:
                        preference = self.terminal_preferences.load()
                        preference_error = f"{type(exc).__name__}: {exc}"
                    with self._terminal_probe_lock:
                        self._terminal_probe_cache_paths = ()
                        self._terminal_probe_cache_rows = ()
                        self._terminal_probe_cache_monotonic = 0.0

                    new_account = await asyncio.to_thread(
                        self.runtime.worker.account_snapshot
                    )
                    result = {
                        "switched": True,
                        "already_active": False,
                        "previous_account": old_identity,
                        "account": {
                            "login": int(new_account.login),
                            "server": str(new_account.server),
                            "company": new_account.company,
                            "environment": getattr(
                                new_account.environment,
                                "value",
                                str(new_account.environment),
                            ),
                            "terminal_path": str(
                                self.runtime.worker.config.terminal_path or ""
                            ),
                        },
                        "previous_exposure_count": exposure_count,
                        "disarm": disarm,
                        "startup_connection_gate": dict(
                            self.runtime._startup_connection_gate
                        ),
                        "terminal_preference": preference,
                        "terminal_preference_error": preference_error,
                        "required_next_steps": [
                            "BIND ACCOUNT",
                            "ARM TRADING",
                            "MANUAL or AUTO",
                        ],
                        "broker_writes": 0,
                    }
                    self._last_runtime_switch = dict(result)
                    return web.json_response({"ok": True, **result})
                finally:
                    self._runtime_switching = False
        except Exception as exc:
            return web.json_response(
                {
                    "ok": False,
                    "message": f"{type(exc).__name__}: {exc}",
                    "broker_writes": 0,
                },
                status=400,
            )

    async def system_snapshot(self, request: web.Request) -> web.Response:
        account = await asyncio.to_thread(self.runtime.worker.account_snapshot)
        discovery_error = None
        try:
            terminals = await asyncio.to_thread(discover_running_mt5_terminals)
        except Exception as exc:
            terminals = ()
            discovery_error = f"{type(exc).__name__}: {exc}"
        identities = await asyncio.to_thread(
            self._terminal_identity_snapshot,
            tuple(terminals),
        )
        preference = await asyncio.to_thread(
            self.terminal_preferences.snapshot,
            current_terminal_path=str(self.runtime.worker.config.terminal_path or ""),
            discovered_paths=terminals,
        )
        physical = await asyncio.to_thread(self.runtime.physical_execution_snapshot)
        positions = await asyncio.to_thread(self.runtime.worker.positions_snapshot)
        pending_orders = await asyncio.to_thread(self.runtime.worker.orders_snapshot)
        runtime_health = await asyncio.to_thread(self.runtime.health)
        sierra_health = asdict(self.runtime.sierra_journey.health())
        universe_health = dict(runtime_health.get("universe_active_event_monitor") or {})
        continuity_health = dict(runtime_health.get("runtime_continuity") or {})
        market_runtime_status = dict(runtime_health.get("market_runtime_status") or {})
        mapped = self.runtime.mapped_catalog()
        probe_symbol = (
            str(mapped[0].get("canonical_symbol") or "").upper()
            if mapped
            else ""
        )
        try:
            news_health = (
                await asyncio.to_thread(
                    self.runtime.news_risk_snapshot,
                    probe_symbol,
                )
                if probe_symbol
                else {"state": "UNAVAILABLE_NO_MAPPED_SYMBOL"}
            )
        except Exception as exc:
            news_health = {
                "state": "UNAVAILABLE",
                "error": f"{type(exc).__name__}: {exc}",
            }
        system_health = {}
        if probe_symbol:
            try:
                acceptance = await asyncio.to_thread(
                    self.runtime.execution_acceptance_snapshot,
                    probe_symbol,
                )
                system_health = dict(acceptance.get("system_health") or {})
            except Exception as exc:
                system_health = {
                    "read_error": f"{type(exc).__name__}: {exc}"
                }
        environment = getattr(account.environment, "value", str(account.environment))
        return web.json_response(
            {
                "ok": True,
                "system": {
                    "current_terminal_path": str(
                        self.runtime.worker.config.terminal_path or ""
                    ),
                    "account": {
                        "login": int(account.login),
                        "server": str(account.server),
                        "company": account.company,
                        "environment": environment,
                        "trade_allowed": account.trade_allowed,
                        "balance": account.balance,
                        "equity": account.equity,
                    },
                    "terminal_preference": preference,
                    "terminal_identities": list(identities),
                    "terminal_discovery_error": discovery_error,
                    "physical_execution": physical,
                    "current_exposure": {
                        "positions": len(positions),
                        "pending_orders": len(pending_orders),
                        "total": len(positions) + len(pending_orders),
                    },
                    "runtime_switching": bool(self._runtime_switching),
                    "last_runtime_switch": self._last_runtime_switch,
                    "data_sources": {
                        "probe_symbol": probe_symbol or None,
                        "market_runtime_status": market_runtime_status,
                        "runtime_continuity": continuity_health,
                        "universe_monitor": universe_health,
                        "sierra_journey": sierra_health,
                        "news": news_health,
                        "execution_system_health": system_health,
                        "websocket_clients": len(self.clients),
                        "browser_http_server": "RUNNING_THIS_RESPONSE",
                        "lifecycle_reconciler": (
                            "AVAILABLE"
                            if physical.get("bridge_initialized")
                            else "LAZY_NOT_INITIALIZED"
                        ),
                    },
                    "switch_semantics": (
                        "OWNER_CONFIRMED_HOT_SWITCH_DISARM_REBUILD_"
                        "REBIND_REARM_WITH_IDENTITY_PIN"
                    ),
                    "broker_writes": 0,
                },
                "broker_writes": 0,
            }
        )

    async def update_terminal_preference(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            if bool(body.get("clear")):
                row = await asyncio.to_thread(self.terminal_preferences.clear)
                terminals = await asyncio.to_thread(discover_running_mt5_terminals)
            else:
                terminals = await asyncio.to_thread(discover_running_mt5_terminals)
                identities = await asyncio.to_thread(
                    self._terminal_identity_snapshot,
                    tuple(terminals),
                    force=True,
                )
                selected_path = str(Path(str(body["terminal_path"])))
                selected = next(
                    (
                        dict(item)
                        for item in identities
                        if os.path.normcase(os.path.normpath(str(item.get("terminal_path") or "")))
                        == os.path.normcase(os.path.normpath(selected_path))
                    ),
                    None,
                )
                if selected is None:
                    raise ValueError(
                        "selected terminal is not in the current running MT5 identity set"
                    )
                if not bool(selected.get("probe_ok")):
                    raise RuntimeError(
                        "selected MT5 terminal identity probe failed: "
                        + str(selected.get("error") or "unknown error")
                    )
                row = await asyncio.to_thread(
                    self.terminal_preferences.save,
                    selected_path,
                    discovered_paths=terminals,
                    expected_login=int(selected["login"]),
                    expected_server=str(selected["server"]),
                    expected_company=(
                        None
                        if selected.get("company") in {None, ""}
                        else str(selected.get("company"))
                    ),
                )
            snapshot = await asyncio.to_thread(
                self.terminal_preferences.snapshot,
                current_terminal_path=str(self.runtime.worker.config.terminal_path or ""),
                discovered_paths=terminals,
            )
            return web.json_response(
                {
                    "ok": True,
                    "terminal_preference": row,
                    "system_terminal_state": snapshot,
                    "runtime_switched": False,
                    "restart_required": bool(
                        snapshot.get("restart_required_for_change")
                    ),
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def hephaestus_status(self, request: web.Request) -> web.Response:
        try:
            payload = await asyncio.to_thread(hephaestus_read_only_status)
            return web.json_response(
                {"ok": True, "hephaestus": payload, "broker_writes": 0}
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=503,
            )


    async def hephaestus_stage_update(self, request: web.Request) -> web.Response:
        """Verify/stage a Hephaestus ZIP without mutating the running install."""
        try:
            reader = await request.multipart()
            owner_approved = False
            package_bytes = bytearray()
            original_name = "ZEUS_UPDATE.zip"
            async for part in reader:
                if part.name == "owner_approved":
                    owner_approved = (
                        (await part.text()).strip().lower()
                        in {"1", "true", "yes", "approved"}
                    )
                    continue
                if part.name != "package":
                    continue
                original_name = Path(part.filename or original_name).name
                while True:
                    chunk = await part.read_chunk(size=1024 * 1024)
                    if not chunk:
                        break
                    package_bytes.extend(chunk)
                    if len(package_bytes) > 128 * 1024 * 1024:
                        raise ValueError("Hephaestus update ZIP exceeds 128 MiB")
            if not owner_approved:
                raise PermissionError("explicit owner approval is required")

            staged = await asyncio.to_thread(
                stage_v19_update_bytes,
                bytes(package_bytes),
                original_name=original_name,
            )
            return web.json_response(
                {
                    "ok": True,
                    "hephaestus_stage": staged,
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def causal_journal_snapshot(self, request: web.Request) -> web.Response:
        """Read exact recorded Journey/Sierra causal rows after hash-chain validation."""
        try:
            limit = max(1, min(int(request.query.get("limit") or 200), 500))
            symbol_raw = str(request.query.get("symbol") or "").upper().strip()
            symbol_filter = symbol_raw or None
            episode_rows, episode_issues = await asyncio.to_thread(
                ManagementReplayLoader._read_chain,
                self.runtime.journey_episode.path,
                expected_schema=EPISODE_SCHEMA,
            )
            sierra_rows, sierra_issues = await asyncio.to_thread(
                ManagementReplayLoader._read_chain,
                self.runtime.sierra_journey.path,
                expected_schema=SIERRA_SCHEMA,
            )
            if episode_issues or sierra_issues:
                issues = [
                    asdict(row)
                    for row in (*episode_issues, *sierra_issues)
                ]
                return web.json_response(
                    {
                        "ok": False,
                        "message": "causal journal chain validation failed",
                        "issues": issues,
                        "broker_writes": 0,
                    },
                    status=409,
                )

            def scoped(rows: tuple[dict, ...]) -> list[dict]:
                out = [
                    dict(row)
                    for row in rows
                    if symbol_filter is None
                    or str(row.get("canonical_symbol") or "").upper() == symbol_filter
                ]
                return out[-limit:]

            return web.json_response(
                {
                    "ok": True,
                    "causal_journal": {
                        "journey_episode_records": scoped(episode_rows),
                        "sierra_journey_records": scoped(sierra_rows),
                        "journey_record_count": len(episode_rows),
                        "sierra_record_count": len(sierra_rows),
                        "symbol_filter": symbol_filter,
                        "integrity": "HASH_CHAIN_VERIFIED",
                        "candidate_history": "UNAVAILABLE_NOT_RECONSTRUCTED",
                        "authority": "HISTORICAL_REPLAY_ONLY_NO_EXECUTION",
                        "broker_writes": 0,
                    },
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def research_snapshot(self, request: web.Request) -> web.Response:
        episode = asdict(self.runtime.journey_episode.health())
        sierra = asdict(self.runtime.sierra_journey.health())
        freezes = await asyncio.to_thread(self.ruleset_freezes.snapshot)
        return web.json_response(
            {
                "ok": True,
                "research": {
                    "cohort_scope": "FULL_IDENTITY_LINKED_JOURNEY_JOURNAL",
                    "symbol_filtering": "WIRED_EXACT_RECORDED_CANONICAL_SYMBOL",
                    "timeframe_filtering": "WIRED_EXACT_RECORDED_EPISODE_ORIGIN_TIMEFRAME",
                    "challengers": list(CHALLENGERS),
                    "journey_episode_health": episode,
                    "sierra_journey_health": sierra,
                    "ruleset_freeze": "WIRED_IMMUTABLE_SNAPSHOT_V0_1",
                    "ruleset_freezes": freezes,
                    "authority": "RESEARCH_SHADOW_ONLY_NO_EXECUTION",
                    "broker_writes": 0,
                },
                "broker_writes": 0,
            }
        )

    async def freeze_management_ruleset(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            partial_raw = body.get("first_destination_partial_fraction")
            locks_raw = body.get("achieved_r_locks") or ()
            if not isinstance(locks_raw, list):
                raise ValueError("achieved_r_locks must be a list of [trigger_r, lock_r] pairs")
            config = ManagementResearchConfig(
                first_destination_partial_fraction=(
                    None
                    if partial_raw in {None, ""}
                    else float(partial_raw)
                ),
                achieved_r_locks=tuple(
                    (float(row[0]), float(row[1]))
                    for row in locks_raw
                ),
            )
            config.validate()
            symbol_filter = (
                None
                if body.get("canonical_symbol") in {None, ""}
                else str(body.get("canonical_symbol")).upper().strip()
            )
            timeframe_filter = (
                None
                if body.get("origin_timeframe") in {None, ""}
                else str(body.get("origin_timeframe")).upper().strip()
            )
            manifest = await asyncio.to_thread(
                self.ruleset_freezes.freeze,
                episode_journal=self.runtime.journey_episode.path,
                sierra_journal=self.runtime.sierra_journey.path,
                config=config,
                canonical_symbol=symbol_filter,
                origin_timeframe=timeframe_filter,
            )
            return web.json_response(
                {
                    "ok": True,
                    "ruleset_freeze": manifest,
                    "broker_writes": 0,
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def run_management_replay(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            if body.get("owner_approved") is not True:
                raise PermissionError("explicit owner approval is required")
            freeze_id = str(body.get("ruleset_freeze_id") or "").strip()
            symbol_filter = (
                None
                if body.get("canonical_symbol") in {None, ""}
                else str(body.get("canonical_symbol")).upper().strip()
            )
            timeframe_filter = (
                None
                if body.get("origin_timeframe") in {None, ""}
                else str(body.get("origin_timeframe")).upper().strip()
            )
            manifest = None
            if freeze_id:
                manifest, run = await asyncio.to_thread(
                    self.ruleset_freezes.replay,
                    freeze_id,
                )
                ruleset_source = "IMMUTABLE_RULESET_FREEZE"
                evidence_status = "FROZEN_REPRODUCIBLE_RESEARCH"
            else:
                run = await asyncio.to_thread(
                    ManagementReplayLoader().run,
                    episode_journal=self.runtime.journey_episode.path,
                    sierra_journal=self.runtime.sierra_journey.path,
                    canonical_symbol=symbol_filter,
                    origin_timeframe=timeframe_filter,
                )
                ruleset_source = "LIVE_UNFROZEN_DEFAULT_CONFIG"
                evidence_status = "EXPLORATORY_UNFROZEN_NON_PROMOTABLE"
            return web.json_response(
                {
                    "ok": True,
                    "replay": {
                        "cohort_scope": "FULL_IDENTITY_LINKED_JOURNEY_JOURNAL",
                        "symbol_filtering": (
                            manifest.get("symbol_filtering")
                            if manifest is not None
                            else (
                                "ALL_RECORDED_SYMBOLS"
                                if symbol_filter is None
                                else f"EXACT_RECORDED_CANONICAL_SYMBOL:{symbol_filter}"
                            )
                        ),
                        "timeframe_filtering": (
                            manifest.get("timeframe_filtering")
                            if manifest is not None
                            else (
                                "ALL_RECORDED_ORIGIN_TIMEFRAMES"
                                if timeframe_filter is None
                                else f"EXACT_RECORDED_ORIGIN_TIMEFRAME:{timeframe_filter}"
                            )
                        ),
                        "ruleset_source": ruleset_source,
                        "evidence_status": evidence_status,
                        "promotion_eligible_from_this_replay": False,
                        "ruleset_freeze_id": (
                            None if manifest is None else manifest["freeze_id"]
                        ),
                        "ruleset_manifest_hash": (
                            None if manifest is None else manifest["manifest_hash"]
                        ),
                        "summary_rows": [asdict(row) for row in run.summaries],
                        "result_rows": [asdict(row) for row in run.results],
                        "issues": [asdict(row) for row in run.issues],
                        "result_count": len(run.results),
                        "authority": run.authority,
                        "broker_writes": int(run.broker_writes),
                    },
                    "broker_writes": int(run.broker_writes),
                }
            )
        except Exception as exc:
            return web.json_response(
                {"ok": False, "message": f"{type(exc).__name__}: {exc}"},
                status=400,
            )

    async def index(self, request: web.Request) -> web.Response:
        return web.Response(text=MANUAL_HTML, content_type="text/html")

    async def trade_desk_page(self, request: web.Request) -> web.Response:
        return web.Response(text=TRADE_DESK_HTML, content_type="text/html")

    async def strategy_portfolio_snapshot(self, request: web.Request) -> web.Response:
        """V3 owner-matrix display includes the recovered V1 strategy ID."""
        from zeus3.v19.v1_strategy_owner_registry import owner_portfolio_snapshot
        try:
            async with self._runtime_use_lock:
                payload = await asyncio.to_thread(owner_portfolio_snapshot, self.runtime)
            return web.json_response({'ok':True,'strategy_portfolio':payload,'broker_writes':0})
        except Exception as exc:
            return web.json_response({'ok':False,'message':f'{type(exc).__name__}: {exc}'},status=503)

    async def update_strategy_portfolio(self, request: web.Request) -> web.Response:
        """Explicit owner action; V1 can never execute on a funded account."""
        from zeus3.v19.v1_strategy_owner_registry import owner_replace_portfolio
        try:
            body = await request.json()
            if body.get('owner_approved') is not True:
                raise PermissionError('explicit owner approval is required')
            rules = body.get('rules')
            if not isinstance(rules,list):
                raise ValueError('rules list is required')
            async with self._runtime_use_lock:
                payload = await asyncio.to_thread(owner_replace_portfolio,self.runtime,rules)
            return web.json_response({'ok':True,'strategy_portfolio':payload,'broker_writes':0})
        except Exception as exc:
            return web.json_response({'ok':False,'message':f'{type(exc).__name__}: {exc}'},status=400)

    async def set_v1_engine_a_demo_promotion(self, request: web.Request) -> web.Response:
        """Separate persisted owner approval for recovered V1; DEMO ONLY.

        Disabling always allowed. Enabling never arms global native authority,
        Risk Guardian, or a symbol's strategy matrix by itself.
        """
        from zeus3.v19.v1_strategy_owner_registry import original_source_ok
        from zeus3.v19.v1_demo_execution_bridge import STRATEGY_ID
        try:
            body = await request.json()
            if body.get('owner_approved') is not True:
                raise PermissionError('OWNER_CONFIRMATION_REQUIRED')
            if not isinstance(body.get('enabled'), bool):
                raise ValueError('enabled boolean is required')
            enable = body['enabled']
            async with self._runtime_use_lock:
                if enable:
                    if os.environ.get('ZEUS_V1_DEMO_AUTO') != '1' or not original_source_ok():
                        raise PermissionError('V1_DEMO_SOURCE_OR_BUILD_NOT_VERIFIED')
                    physical = await asyncio.to_thread(self.runtime.physical_execution_snapshot)
                    if (str(physical.get('environment') or '').upper() != 'DEMO'
                            or physical.get('binding_matches_current_account') is not True):
                        raise PermissionError('V1_EXACT_OWNER_DEMO_BINDING_REQUIRED')
                    binding = self.runtime.execution_acceptance_binding.load()
                    if not binding or not binding.get('login') or not binding.get('server'):
                        raise PermissionError('V1_EXACT_DEMO_LOGIN_SERVER_REQUIRED')
                policy = self.runtime.execution_acceptance_policy.set_v1_engine_a_demo_promoted(enable)
            return web.json_response({'ok':True,'strategy_id':STRATEGY_ID,
                 'v1_engine_a_demo_promoted':policy.v1_engine_a_demo_promoted,
                 'journey_auto_promoted':policy.journey_auto_promoted,'broker_writes':0})
        except Exception as exc:
            return web.json_response({'ok':False,'message':f'{type(exc).__name__}: {exc}'},status=400)

    async def strategy_portfolio_page(self, request: web.Request) -> web.Response:
        return web.Response(text=STRATEGIES_HTML, content_type="text/html")

    async def shadow_book_page(self, request: web.Request) -> web.Response:
        from zeus3.v19.shadow_book_page import render
        return web.Response(text=render(), content_type="text/html")

    async def shadow_book_snapshot(self, request: web.Request) -> web.Response:
        from gold_shadow.hunt import latest
        return web.json_response(latest())

    async def research_page(self, request: web.Request) -> web.Response:
        return web.Response(text=RESEARCH_HTML, content_type="text/html")

    async def command_page(self, request: web.Request) -> web.Response:
        return web.Response(text=COMMAND_HTML, content_type="text/html")

    async def journal_page(self, request: web.Request) -> web.Response:
        return web.Response(text=JOURNAL_HTML, content_type="text/html")

    async def risk_page(self, request: web.Request) -> web.Response:
        return web.Response(text=RISK_HTML, content_type="text/html")

    async def system_page(self, request: web.Request) -> web.Response:
        return web.Response(text=SYSTEM_HTML, content_type="text/html")

    async def v1_engines_page(self, request: web.Request) -> web.Response:
        """Separate read-only view; original nine V3 navigation contracts untouched."""
        return web.Response(text=V1_ENGINES_HTML, content_type="text/html")

    async def v1_engines_snapshot(self, request: web.Request) -> web.Response:
        """Read already-produced V1 A/B data; never poll broker or place orders."""
        from zeus3.v19.v1_rc3_strategy_lanes import V1_RC3_SHA256
        producer = self.integrated_brain
        # Stable completed-cycle bundle. Producer runs in a worker thread;
        # reading its mutable mid-pass lane fields caused mixed quote/WAIT
        # reports on Windows even when both feeds were individually healthy.
        completed = (getattr(producer,'last_completed_v1_cycle',None)
                     if producer is not None else None)
        seen = completed if isinstance(completed,dict) else (
            getattr(producer,'last_v1_rc3',None)
            if producer is not None and not hasattr(producer,'last_completed_v1_cycle') else None)
        if not isinstance(seen, dict):
            seen = {'status': 'NOT_RUNNING', 'markets': {}}
        native = self._native_auto_last_tick
        demo_last = dict(getattr(self, '_v1_demo_last_tick',
                                {'status': 'NOT_RUNNING', 'broker_writes': 0}))
        owner = getattr(producer, 'v1_auto_orchestrator', None) if producer is not None else None
        if not bool(getattr(owner, 'enabled', False)):
            demo_display = 'BLOCKED'
        elif demo_last.get('status') == 'SUBMITTED':
            demo_display = 'DEMO_SUBMITTED_AWAIT_BROKER_RECONCILIATION'
        elif demo_last.get('status') == 'NO_ELIGIBLE_V1_DEMO_SIGNAL':
            demo_display = 'ARMED_NO_ELIGIBLE_SIGNAL'
        elif demo_last.get('status') == 'BLOCKED':
            demo_display = 'ARMED_BLOCKED_BY_SAFETY_GATE'
        elif demo_last.get('status') == 'NOT_RUNNING':
            demo_display = 'ARMED_AWAITING_EVALUATION'
        else:
            demo_display = 'ERROR_OR_UNKNOWN'
        # Reuse the already-produced Sierra observation; this GET does not
        # poll Sierra, start a second bridge, or imply that stale/unknown flow
        # is suitable as a trading confirmation.
        _flow = ((seen.get('sierra_evidence') if isinstance(seen,dict) else None)
                 or ((self._brain_last_tick or {}).get('sierra_evidence') if completed is None and
                     (producer is None or not hasattr(producer,'last_completed_v1_cycle')) else None) or {})
        if not isinstance(_flow, dict):
            _flow = {}
        flow_health = {}
        for symbol in SEVEN_MARKETS:
            entry = _flow.get(symbol) or {}
            if not isinstance(entry, dict):
                entry = {}
            flow_health[symbol] = {
                'state': str(entry.get('state') or 'UNKNOWN'),
                'verified_live': entry.get('verified_live') is True,
                'fresh': entry.get('fresh') is True,
                'market_data_lag_seconds': entry.get('market_data_lag_seconds'),
                'decision_time_orderflow_qualified': False,
            }
        return web.json_response({
            'ok': True,
            'schema': 'ZEUS_V3_V1_AB_READONLY_RC3',
            'producer_status': seen.get('status', 'OBSERVING' if seen.get('markets') else 'NO_SIGNALS'),
            'as_of_utc': seen.get('as_of_utc'),
            'capture_cycle_id': seen.get('capture_cycle_id'),
            'completed_cycle_diagnostics': seen.get('completed_cycle_diagnostics'),
            'original_v1_stage_transitions': seen.get('source_transition_history') or [],
            'markets': seen.get('markets') or {},
            'pipeline_timing': seen.get('pipeline_timing'),
            'shadow_forward': getattr(producer, 'last_v1_shadow',
                                       {'status':'NOT_RUNNING','broker_writes':0}),
            'v1_broker_management': dict(getattr(self, '_v1_mirror_last_tick',
                                              {'status':'NOT_RUNNING','broker_writes':0})),
            'v1_demo_entry': demo_last,
            'engine_a_demo_auto': demo_display,
            'engine_b_execution_authority': False,
            'native_auto_status': native.get('status') if isinstance(native, dict) else 'NOT_EVALUATED',
            'original_source_sha256': V1_RC3_SHA256,
            'sierra_status': 'CACHED_SOURCE_HEALTH_ONLY_NOT_EXECUTION_EVIDENCE',
            'sierra_cached_source_health': flow_health,
            'account_binding': 'VERIFY_IN_V3_SYSTEM',
            'producer_errors': seen.get('reason') or (self._brain_last_tick or {}).get('error'),
            'broker_writes': 0,
        })

    async def world_brain_page(self, request: web.Request) -> web.Response:
        return web.Response(text=WORLD_BRAIN_HTML, content_type="text/html")

    async def session_clock(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "session_clock": session_clock_snapshot(),
                "broker_writes": 0,
            }
        )

    async def world_brain_snapshot(self, request: web.Request) -> web.Response:
        symbol = str(request.query.get("symbol") or "").upper().strip()
        if not symbol:
            active = self.runtime.active
            symbol = (
                active.canonical_symbol
                if active is not None
                else "XAUUSD"
            )
        canonical = await asyncio.to_thread(
            self.runtime.world_brain_snapshot,
            symbol,
        )
        legacy_bridge = await asyncio.to_thread(
            self.legacy_world_brain_bridge.snapshot
        )
        state = dict(canonical.get("state") or {})
        return web.json_response(
            {
                "ok": True,
                "world_brain": {
                    **PLUGIN_CONTRACT,
                    "status": state.get("data_status", "DATA_MISSING"),
                    "canonical_state_integrated": True,
                    "canonical_symbol": symbol,
                    "state": state,
                    "health": canonical.get("health") or {},
                    "integrated_producer": self._brain_last_tick or {"status": "STARTING"},
                    "plugin_connected": bool(
                        state.get("data_status")
                        not in {"DATA_MISSING", "FAULT", None}
                    ),
                    "legacy_plugin_bridge": legacy_bridge,
                    "authority": (
                        "CANONICAL_WORLD_BRAIN_STATE_NO_DIRECT_BROKER_WRITES"
                    ),
                    "broker_writes": 0,
                },
                "broker_writes": 0,
            }
        )

    async def signals_page(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import render_signals_page

        return web.Response(text=render_signals_page(), content_type="text/html")

    async def manager_page(self, request: web.Request) -> web.Response:
        from zeus3.v19.manager_book import render

        return web.Response(text=render(), content_type="text/html")

    async def signals_snapshot(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_snapshot

        return await signals_snapshot(self, request)

    async def signals_taken(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_taken

        return await signals_taken(self, request)

    async def signals_sweep_note(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_sweep_note

        return await signals_sweep_note(self, request)

    async def signals_positions(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_positions

        return await signals_positions(self, request)

    async def signals_manage(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_manage

        return await signals_manage(self, request)

    async def signals_manager_mode(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_manager_mode

        return await signals_manager_mode(self, request)

    async def signals_ticket(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_ticket

        return await signals_ticket(self, request)

    async def signals_ice(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_ice

        return await signals_ice(self, request)

    async def signals_scalp(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_scalp

        return await signals_scalp(self, request)

    async def signals_risk(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_risk

        return await signals_risk(self, request)

    async def signals_switch(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_switch

        return await signals_switch(self, request)

    async def signals_symbols(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_symbols

        return await signals_symbols(self, request)

    async def signals_priority(self, request: web.Request) -> web.Response:
        from zeus3.v19.signals_page import signals_priority

        return await signals_priority(self, request)

    async def state_page(self, request: web.Request) -> web.Response:
        from zeus3.v19.state_tape import page

        return web.Response(text=page(), content_type="text/html")

    async def state_pdf(self, request: web.Request) -> web.Response:
        from zeus3.v19.state_tape import pdf

        return web.Response(body=pdf(), content_type="application/pdf")

    async def private_page(self, request: web.Request) -> web.Response:
        from zeus3.v19.private_book import render_page

        return web.Response(text=render_page(), content_type="text/html")

    async def private_state(self, request: web.Request) -> web.Response:
        from zeus3.v19.private_book import private_state

        return await private_state(self, request)

    async def private_save(self, request: web.Request) -> web.Response:
        from zeus3.v19.private_book import private_save

        return await private_save(self, request)

    async def gold_page(self, request: web.Request) -> web.Response:
        from zeus3.v19.gold_bot import render_page

        return web.Response(text=render_page(), content_type="text/html")

    async def gold_state(self, request: web.Request) -> web.Response:
        from zeus3.v19.gold_bot import gold_state

        return await gold_state(self, request)

    async def gold_save(self, request: web.Request) -> web.Response:
        from zeus3.v19.gold_bot import gold_save

        return await gold_save(self, request)

    def application(self) -> web.Application:
        app = super().application()
        # Hephaestus update ZIPs are verified before staging; allow the
        # browser to send a bounded patch/full package to this local server.
        app._client_max_size = 128 * 1024 * 1024
        app.router.add_get("/v19/chart", self.index)
        app.router.add_get("/v19/trade-desk", self.trade_desk_page)
        app.router.add_get("/v19/world-brain", self.world_brain_page)
        app.router.add_get("/v19/v1-engines", self.v1_engines_page)
        app.router.add_get("/api/v19/v1-engines", self.v1_engines_snapshot)
        app.router.add_get("/v19/strategies", self.strategy_portfolio_page)
        app.router.add_get("/v19/shadow", self.shadow_book_page)
        app.router.add_get("/v19/signals", self.signals_page)
        app.router.add_get("/v19/manager", self.manager_page)
        app.router.add_get("/v19/state", self.state_page)
        app.router.add_get("/v19/state.pdf", self.state_pdf)
        app.router.add_get("/api/v19/signals", self.signals_snapshot)
        app.router.add_post("/api/v19/signals/taken", self.signals_taken)
        app.router.add_post("/api/v19/signals/sweep-note", self.signals_sweep_note)
        app.router.add_get("/api/v19/signals/positions", self.signals_positions)
        app.router.add_post("/api/v19/signals/manage", self.signals_manage)
        app.router.add_post("/api/v19/signals/manager-mode", self.signals_manager_mode)
        app.router.add_post("/api/v19/signals/ticket", self.signals_ticket)
        app.router.add_post("/api/v19/signals/ice", self.signals_ice)
        app.router.add_post("/api/v19/signals/scalp", self.signals_scalp)
        app.router.add_post("/api/v19/signals/risk", self.signals_risk)
        app.router.add_post("/api/v19/signals/switch", self.signals_switch)
        app.router.add_post("/api/v19/signals/symbols", self.signals_symbols)
        app.router.add_post("/api/v19/signals/priority", self.signals_priority)
        app.router.add_get("/v19/private", self.private_page)
        app.router.add_get("/v19/gold", self.gold_page)
        app.router.add_get("/api/v19/gold", self.gold_state)
        app.router.add_post("/api/v19/gold", self.gold_save)
        app.router.add_get("/api/v19/private", self.private_state)
        app.router.add_post("/api/v19/private", self.private_save)
        app.router.add_get("/api/v19/shadow-book", self.shadow_book_snapshot)
        app.router.add_post('/api/v19/engine-a/demo-promotion', self.set_v1_engine_a_demo_promotion)
        app.router.add_get("/v19/research", self.research_page)
        app.router.add_get("/v19/command", self.command_page)
        app.router.add_get("/v19/journal", self.journal_page)
        app.router.add_get("/v19/risk", self.risk_page)
        app.router.add_get("/v19/system", self.system_page)
        app.router.add_get("/api/v19/build-info", self.build_info)
        app.router.add_get("/api/v19/session-clock", self.session_clock)
        app.router.add_get("/api/v19/world-brain", self.world_brain_snapshot)
        app.router.add_get("/api/v19/native-auto", self.native_auto_snapshot)
        app.router.add_post("/api/v19/owner-order/submit", self.owner_order_submit)
        app.router.add_get(
            "/api/v19/owner-manual/live-management",
            self.owner_manual_live_management,
        )
        app.router.add_post(
            "/api/v19/owner-manual/reset-dd-lock",
            self.reset_owner_manual_dd_lock,
        )
        app.router.add_get("/api/v19/trailing", self.trailing_snapshot)
        app.router.add_get(
            "/api/v19/trade-desk-management-history",
            self.trade_desk_management_history,
        )
        app.router.add_get("/api/v19/research", self.research_snapshot)
        app.router.add_get("/api/v19/journal/causal", self.causal_journal_snapshot)
        app.router.add_get("/api/v19/hephaestus", self.hephaestus_status)
        app.router.add_post("/api/v19/hephaestus/stage", self.hephaestus_stage_update)
        app.router.add_get("/api/v19/system", self.system_snapshot)
        app.router.add_get(
            "/api/v19/system/terminal-identities",
            self.terminal_identities_snapshot,
        )
        app.router.add_post(
            "/api/v19/system/switch-account",
            self.switch_active_mt5_account,
        )
        app.router.add_post("/api/v19/system/terminal-preference", self.update_terminal_preference)
        app.router.add_get("/api/v19/physical-acceptance", self.physical_acceptance_snapshot)
        app.router.add_post("/api/v19/physical-acceptance/checkpoint", self.create_physical_acceptance_checkpoint)
        app.router.add_post("/api/v19/physical-acceptance/verify-restart", self.verify_physical_acceptance_restart)
        app.router.add_post("/api/v19/physical-acceptance/outage", self.record_physical_acceptance_outage)
        app.router.add_post("/api/v19/research/management-replay", self.run_management_replay)
        app.router.add_post("/api/v19/research/ruleset-freeze", self.freeze_management_ruleset)
        app.router.add_post("/api/v19/trailing/configure", self.configure_trailing)
        app.router.add_post("/api/v19/trailing/arm", self.arm_trailing)
        app.middlewares.append(self._runtime_switch_guard)
        return app


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="ZEUS V3 V1.9 isolated final UI development server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8783)
    p.add_argument("--terminal-path", default=None)
    p.add_argument("--open-browser", action="store_true")
    return p


def main() -> int:
    args = _parser().parse_args()
    configured_terminal = (
        args.terminal_path
        or os.environ.get("ZEUS3_MT5_TERMINAL_PATH")
        or None
    )
    expected_login = None
    expected_server = None
    expected_company = None
    try:
        if configured_terminal:
            selected_terminal = select_running_mt5_terminal_interactive(
                explicit_path=configured_terminal,
            )
        else:
            discovered_terminals = discover_running_mt5_terminals()
            preference_store = V19TerminalPreferenceStore()
            preference = preference_store.load()
            preferred_terminal = preference_store.preferred_running(
                discovered_terminals
            )
            if preferred_terminal is not None:
                selected_terminal = preferred_terminal
                expected_login = preference.get("expected_login")
                expected_server = preference.get("expected_server")
                expected_company = preference.get("expected_company")
            else:
                selected_terminal = select_running_mt5_terminal_interactive(
                    discovered_paths=discovered_terminals,
                )
    except MT5TerminalDiscoveryError as exc:
        print(f"MT5 terminal selection failed: {exc}")
        return 2

    try:
        runtime = ChartHostRuntime.bootstrap(
            terminal_path=selected_terminal,
            expected_login=expected_login,
            expected_server=expected_server,
            expected_company=expected_company,
        )
    except ResearchWriterBusyError as exc:
        print("ZEUS V3 V1.9 research writer lock blocked startup.")
        print(str(exc))
        print("Close the other ZEUS research runtime before starting another writer.")
        return 3
    # The one-minute feed is already read once a second. Waking every 5ms only heats the machine.
    runtime.market_runtime.loop_sleep_seconds = 0.25
    mapped = runtime.mapped_catalog()
    if not mapped:
        runtime.close()
        raise RuntimeError("No broker markets mapped for V1.9 UI")

    print("ZEUS V3 V1.9 FINAL UI DEVELOPMENT")
    print("V1.8.1 stable source remains frozen separately.")
    print(f"MT5 terminal: {runtime.worker.config.terminal_path}")
    print(f"Mapped markets: {len(mapped)}")
    print("Market-data rest: 0.25s")
    print("Loading the desk. The window waits for this.")
    from zeus3.v19.signals_page import render_signals_page
    render_signals_page()
    bound = None
    chosen = args.port
    last_bind: OSError | None = None
    for port in range(int(args.port), int(args.port) + 8):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind((args.host, port))
            sock.listen(128)
        except OSError as exc:
            last_bind = exc
            sock.close()
            print(f"Port {port} was not taken. {exc}")
            continue
        bound = sock
        chosen = port
        break
    if bound is None:
        print("ZEUS could not take a port. The window cannot open.")
        if last_bind is not None:
            print(last_bind)
        return 4
    Path("zeus_port.txt").write_text(str(chosen), encoding="utf-8")
    print(f"Listening on http://{args.host}:{chosen}/v19/signals")
    print("The window can open now.")

    if args.open_browser:
        threading.Timer(
            1.0,
            lambda: webbrowser.open(f"http://{args.host}:{chosen}/v19/private"),
        ).start()

    web.run_app(
        V19WebApp(runtime).application(),
        sock=bound,
        host=None,
        port=None,
        print=None,
        handle_signals=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
