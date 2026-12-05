from pathlib import Path

path = Path("src") / "zeus3" / "v19" / "web.py"
text = path.read_text(encoding="utf-8")
newline = "\r\n" if "\r\n" in text else "\n"
fixed = text.replace(
    "print(Connecting to MetaTrader..., flush=True)",
    'print("Connecting to MetaTrader...", flush=True)',
)
if fixed != text:
    text = fixed
    print("Repaired the broken loader line.", flush=True)
else:
    print("Loader line is already valid.", flush=True)

if "ZEUS_PROGRESS" not in text:
    helper = (
        "def main() -> int:" + newline
        + "    def _step(msg):" + newline
        + "        print(msg, flush=True)" + newline
        + "        try:" + newline
        + "            with open('ZEUS_PROGRESS.txt', 'a', encoding='utf-8') as handle:" + newline
        + "                handle.write(msg + chr(10))" + newline
        + "        except Exception:" + newline
        + "            pass" + newline
        + "    _step('ZEUS loader started')" + newline
    )
    old_main = "def main() -> int:" + newline
    if old_main not in text:
        print("Could not find the loader start.", flush=True)
        raise SystemExit(1)
    text = text.replace(old_main, helper, 1)
    text = text.replace(
        "runtime = ChartHostRuntime.bootstrap(",
        "_step('Loading markets from MetaTrader')" + newline + "        runtime = ChartHostRuntime.bootstrap(",
        1,
    )
    text = text.replace(
        'print("ZEUS V3 V1.9 FINAL UI DEVELOPMENT")',
        "_step('Dashboard is ready')" + newline + '    print("ZEUS V3 V1.9 FINAL UI DEVELOPMENT")',
        1,
    )
    print("Loader progress added.", flush=True)

if "def signals_page" not in text:
    methods = (
        "    async def signals_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_signals_page" + newline
        + "        return web.Response(text=render_signals_page(), content_type='text/html')" + newline
        + newline
        + "    async def signals_snapshot(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_snapshot" + newline
        + "        return await signals_snapshot(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    marker_nl = "    def application(self) -> web.Application:" 
    if marker not in text and marker_nl not in text:
        print("Could not find the page list.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, methods + marker, 1)
    print("Signals handlers added.", flush=True)

if "/v19/signals" not in text:
    old_route = 'app.router.add_get("/v19/shadow", self.shadow_book_page)'
    new_route = (
        old_route + newline
        + '        app.router.add_get("/v19/signals", self.signals_page)' + newline
        + '        app.router.add_get("/api/v19/signals", self.signals_snapshot)'
    )
    if old_route not in text:
        print("Could not find the shadow page route.", flush=True)
        raise SystemExit(1)
    text = text.replace(old_route, new_route, 1)
    print("Signals route added.", flush=True)

if "def signals_taken" not in text:
    taken_method = (
        "    async def signals_taken(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_taken" + newline
        + "        return await signals_taken(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the taken handler.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, taken_method + marker, 1)
    print("Taken handler added.", flush=True)

if "/api/v19/signals/taken" not in text:
    old_sig = 'app.router.add_get("/api/v19/signals", self.signals_snapshot)'
    if old_sig not in text:
        print("Could not find the signals route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_sig,
        old_sig + newline + '        app.router.add_post("/api/v19/signals/taken", self.signals_taken)',
        1,
    )
    print("Taken route added.", flush=True)

if "def signals_priority" not in text:
    priority_method = (
        "    async def signals_priority(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_priority" + newline
        + "        return await signals_priority(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the priority handler.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, priority_method + marker, 1)
    print("Priority handler added.", flush=True)

if "/api/v19/signals/priority" not in text:
    old_taken = 'app.router.add_post("/api/v19/signals/taken", self.signals_taken)'
    if old_taken not in text:
        print("Could not find the taken route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_taken,
        old_taken + newline + '        app.router.add_post("/api/v19/signals/priority", self.signals_priority)',
        1,
    )
    print("Priority route added.", flush=True)

if "def signals_positions" not in text:
    positions_method = (
        "    async def signals_positions(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_positions" + newline
        + "        return await signals_positions(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the positions handler.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, positions_method + marker, 1)
    print("Positions handler added.", flush=True)

if "/api/v19/signals/positions" not in text:
    old_priority = 'app.router.add_post("/api/v19/signals/priority", self.signals_priority)'
    if old_priority not in text:
        print("Could not find the priority route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_priority,
        old_priority + newline + '        app.router.add_get("/api/v19/signals/positions", self.signals_positions)',
        1,
    )
    print("Positions route added.", flush=True)

if "def signals_manage" not in text:
    manage_method = (
        "    async def signals_manage(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_manage" + newline
        + "        return await signals_manage(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the manage handler.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, manage_method + marker, 1)
    print("Manage handler added.", flush=True)

if "/api/v19/signals/manage" not in text:
    old_positions = 'app.router.add_get("/api/v19/signals/positions", self.signals_positions)'
    if old_positions not in text:
        print("Could not find the positions route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_positions,
        old_positions + newline + '        app.router.add_post("/api/v19/signals/manage", self.signals_manage)',
        1,
    )
    print("Manage route added.", flush=True)

if "def signals_ice" not in text:
    ice_method = (
        "    async def signals_ice(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_ice" + newline
        + "        return await signals_ice(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the iceberg auto handler.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, ice_method + marker, 1)
    print("Iceberg auto handler added.", flush=True)

if "/api/v19/signals/ice" not in text:
    old_manage = 'app.router.add_post("/api/v19/signals/manage", self.signals_manage)'
    if old_manage not in text:
        print("Could not find the manage route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_manage,
        old_manage + newline + '        app.router.add_post("/api/v19/signals/ice", self.signals_ice)',
        1,
    )
    print("Iceberg auto route added.", flush=True)

if "def signals_scalp" not in text:
    scalp_method = (
        "    async def signals_scalp(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_scalp" + newline
        + "        return await signals_scalp(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the scalp auto handler.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, scalp_method + marker, 1)
    print("Scalp auto handler added.", flush=True)

if "/api/v19/signals/scalp" not in text:
    old_ice_route = 'app.router.add_post("/api/v19/signals/ice", self.signals_ice)'
    if old_ice_route not in text:
        print("Could not find the iceberg route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_ice_route,
        old_ice_route + newline + '        app.router.add_post("/api/v19/signals/scalp", self.signals_scalp)',
        1,
    )
    print("Scalp auto route added.", flush=True)

if "def signals_ticket" not in text:
    ticket_method = (
        "    async def signals_ticket(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_ticket" + newline
        + "        return await signals_ticket(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the ticket handler.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, ticket_method + marker, 1)
    print("Ticket handler added.", flush=True)

if "/api/v19/signals/ticket" not in text:
    old_ice_only = 'app.router.add_post("/api/v19/signals/ice", self.signals_ice)'
    if old_ice_only not in text:
        print("Could not find the iceberg route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_ice_only,
        old_ice_only + newline + '        app.router.add_post("/api/v19/signals/ticket", self.signals_ticket)',
        1,
    )
    print("Ticket route added.", flush=True)

if "def signals_fast_lot" not in text:
    fast_method = (
        "    async def signals_fast_lot(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import signals_fast_lot" + newline
        + "        return await signals_fast_lot(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the lot button.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, fast_method + marker, 1)
    print("Lot button handler added.", flush=True)

if "/api/v19/signals/fast-lot" not in text:
    old_ticket_route = 'app.router.add_post("/api/v19/signals/ticket", self.signals_ticket)'
    if old_ticket_route not in text:
        print("Could not find the ticket route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_ticket_route,
        old_ticket_route + newline + '        app.router.add_post("/api/v19/signals/fast-lot", self.signals_fast_lot)',
        1,
    )
    print("Lot button route added.", flush=True)

if "def auto_page" not in text:
    auto_method = (
        "    async def auto_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_auto_page" + newline
        + "        return web.Response(text=render_auto_page(), content_type='text/html')" + newline
        + newline
        + "    async def auto_state(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import auto_state" + newline
        + "        return await auto_state(self, request)" + newline
        + newline
        + "    async def auto_save(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import auto_save" + newline
        + "        return await auto_save(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the auto page.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, auto_method + marker, 1)
    print("Auto handlers added.", flush=True)

if "/v19/auto" not in text:
    old_ice = 'app.router.add_post("/api/v19/signals/ice", self.signals_ice)'
    if old_ice not in text:
        print("Could not find the iceberg route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_ice,
        old_ice + newline
        + '        app.router.add_get("/v19/auto", self.auto_page)' + newline
        + '        app.router.add_get("/api/v19/auto", self.auto_state)' + newline
        + '        app.router.add_post("/api/v19/auto", self.auto_save)',
        1,
    )
    print("Auto route added.", flush=True)

if "def bank_page" not in text:
    bank_method = (
        "    async def bank_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_bank_page" + newline
        + "        return web.Response(text=render_bank_page(), content_type='text/html')" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the bank page.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, bank_method + marker, 1)
    print("Bank handler added.", flush=True)

if "/v19/bank" not in text:
    old_auto = 'app.router.add_get("/v19/auto", self.auto_page)'
    if old_auto not in text:
        print("Could not find the auto route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_auto,
        old_auto + newline + '        app.router.add_get("/v19/bank", self.bank_page)',
        1,
    )
    print("Bank route added.", flush=True)

if "def scan_page" not in text:
    scan_method = (
        "    async def scan_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_scan_page" + newline
        + "        return web.Response(text=render_scan_page(), content_type='text/html')" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the scan page.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, scan_method + marker, 1)
    print("Scan handler added.", flush=True)

if 'add_get("/v19/scan"' not in text:
    old_bank = 'app.router.add_get("/v19/bank", self.bank_page)'
    if old_bank not in text:
        print("Could not find the bank route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_bank,
        old_bank + newline + '        app.router.add_get("/v19/scan", self.scan_page)',
        1,
    )
    print("Scan route added.", flush=True)

if "def plan_page" not in text:
    plan_method = (
        "    async def plan_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_plan_page" + newline
        + "        return web.Response(text=render_plan_page(), content_type='text/html')" + newline
        + newline
        + "    async def plan_api(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import plan_state" + newline
        + "        return await plan_state(self, request)" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the plan page.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, plan_method + marker, 1)
    print("Plan handler added.", flush=True)

if "/v19/plan" not in text:
    old_scan = 'app.router.add_get("/v19/scan", self.scan_page)'
    if old_scan not in text:
        print("Could not find the scan route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_scan,
        old_scan + newline
        + '        app.router.add_get("/v19/plan", self.plan_page)' + newline
        + '        app.router.add_get("/api/v19/plan", self.plan_api)',
        1,
    )
    print("Plan route added.", flush=True)

if "def compare_page" not in text:
    compare_method = (
        "    async def compare_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_compare_page" + newline
        + "        return web.Response(text=render_compare_page(), content_type='text/html')" + newline
        + newline
        + "    async def ftmo_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_ftmo_page" + newline
        + "        return web.Response(text=render_ftmo_page(), content_type='text/html')" + newline
        + newline
        + "    async def run_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_run_page" + newline
        + "        return web.Response(text=render_run_page(), content_type='text/html')" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the compare page.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, compare_method + marker, 1)
    print("Compare handler added.", flush=True)

if 'add_get("/v19/compare"' not in text:
    old_plan = 'app.router.add_get("/v19/plan", self.plan_page)'
    if old_plan not in text:
        print("Could not find the plan route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_plan,
        old_plan + newline
        + '        app.router.add_get("/v19/compare", self.compare_page)' + newline
        + '        app.router.add_get("/v19/ftmo", self.ftmo_page)' + newline
        + '        app.router.add_get("/v19/run", self.run_page)',
        1,
    )
    print("Compare route added.", flush=True)


if "def map_page" not in text:
    map_method = (
        "    async def map_page(self, request: web.Request) -> web.Response:" + newline
        + "        from zeus3.v19.signals_page import render_map_page" + newline
        + "        return web.Response(text=render_map_page(), content_type='text/html')" + newline
        + newline
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        print("Could not add the map page.", flush=True)
        raise SystemExit(1)
    text = text.replace(marker, map_method + marker, 1)
    print("Map handler added.", flush=True)

if 'add_get("/v19/map"' not in text:
    old_signals_page = 'app.router.add_get("/v19/signals", self.signals_page)'
    if old_signals_page not in text:
        print("Could not find the signals page route.", flush=True)
        raise SystemExit(1)
    text = text.replace(
        old_signals_page,
        old_signals_page + newline + '        app.router.add_get("/v19/map", self.map_page)',
        1,
    )
    print("Map route added.", flush=True)

path.write_bytes(text.encode("utf-8"))

shell = Path("src") / "zeus3" / "v19" / "shell.py"
nav = shell.read_text(encoding="utf-8")
if "/v19/signals" not in nav:
    old_nav = '("CHART", "/v19/chart"),'
    if old_nav not in nav:
        print("Could not find the chart tab.", flush=True)
        raise SystemExit(1)
    nav = nav.replace(
        old_nav,
        old_nav + ("\r\n" if "\r\n" in nav else "\n") + '    ("SIGNALS", "/v19/signals"),',
        1,
    )
    shell.write_bytes(nav.encode("utf-8"))
    print("Signals tab added.", flush=True)
else:
    print("Signals tab is already there.", flush=True)

if "/v19/auto" not in nav:
    old_nav = '("SIGNALS", "/v19/signals"),'
    if old_nav not in nav:
        old_nav = '("CHART", "/v19/chart"),'
    if old_nav not in nav:
        print("Could not find a tab to place AUTO next to.", flush=True)
    else:
        nav = nav.replace(
            old_nav,
            old_nav + ("\r\n" if "\r\n" in nav else "\n") + '    ("AUTO", "/v19/auto"),',
            1,
        )
        shell.write_bytes(nav.encode("utf-8"))
        print("Auto tab added.", flush=True)

if "/v19/bank" not in nav:
    old_nav = '("AUTO", "/v19/auto"),'
    if old_nav not in nav:
        old_nav = '("SIGNALS", "/v19/signals"),'
    if old_nav in nav:
        nav = nav.replace(
            old_nav,
            old_nav + ("\r\n" if "\r\n" in nav else "\n") + '    ("BANK", "/v19/bank"),',
            1,
        )
        shell.write_bytes(nav.encode("utf-8"))
        print("Bank tab added.", flush=True)

if "/v19/scan" not in nav:
    old_nav = '("BANK", "/v19/bank"),'
    if old_nav not in nav:
        old_nav = '("AUTO", "/v19/auto"),'
    if old_nav in nav:
        nav = nav.replace(
            old_nav,
            old_nav + ("\r\n" if "\r\n" in nav else "\n") + '    ("SCAN", "/v19/scan"),',
            1,
        )
        shell.write_bytes(nav.encode("utf-8"))
        print("Scan tab added.", flush=True)

if "/v19/plan" not in nav:
    old_nav = '("SCAN", "/v19/scan"),'
    if old_nav not in nav:
        old_nav = '("SIGNALS", "/v19/signals"),'
    if old_nav in nav:
        nav = nav.replace(
            old_nav,
            old_nav + ("\r\n" if "\r\n" in nav else "\n") + '    ("PLAN", "/v19/plan"),',
            1,
        )
        shell.write_bytes(nav.encode("utf-8"))
        print("Plan tab added.", flush=True)

if "/v19/map" not in nav:
    old_nav = '("SIGNALS", "/v19/signals"),'
    if old_nav in nav:
        nav = nav.replace(
            old_nav,
            old_nav + ("\r\n" if "\r\n" in nav else "\n") + '    ("MAP", "/v19/map"),',
            1,
        )
        shell.write_bytes(nav.encode("utf-8"))
        print("Map tab added.", flush=True)

resolver = Path("src") / "zeus3" / "instruments" / "resolver.py"
mapping = resolver.read_text(encoding="utf-8")
resolver_newline = "\r\n" if "\r\n" in mapping else "\n"
if "_prefer_plus" not in mapping:
    helper = (
        "def _prefer_plus(canonical: str, candidates: tuple[str, ...]) -> str | None:" + resolver_newline
        + "    plus = tuple(x for x in candidates if _upper(x) == _upper(canonical) + \"+\")" + resolver_newline
        + "    if len(plus) == 1:" + resolver_newline
        + "        return plus[0]" + resolver_newline
        + "    return None" + resolver_newline
        + resolver_newline
        + resolver_newline
        + "def resolve_broker_symbol("
    )
    old_def = "def resolve_broker_symbol("
    old_tie = (
        "    if len(canonical_decorated) > 1:" + resolver_newline
        + "        return MappingResult(canonical, None, 0, True, canonical_decorated)"
    )
    new_tie = (
        "    if len(canonical_decorated) > 1:" + resolver_newline
        + "        chosen = _prefer_plus(canonical, canonical_decorated)" + resolver_newline
        + "        if chosen is not None:" + resolver_newline
        + "            return MappingResult(canonical, chosen, 90, False, canonical_decorated)" + resolver_newline
        + "        return MappingResult(canonical, None, 0, True, canonical_decorated)"
    )
    if old_def not in mapping or old_tie not in mapping:
        print("Could not update the gold symbol match.", flush=True)
        raise SystemExit(1)
    mapping = mapping.replace(old_def, helper, 1)
    mapping = mapping.replace(old_tie, new_tie, 1)
    resolver.write_bytes(mapping.encode("utf-8"))
    print("Gold now uses XAUUSD+ when both gold names exist.", flush=True)
else:
    print("Gold symbol match is already updated.", flush=True)

runtime = Path("src") / "zeus3" / "chart" / "runtime.py"
clock = runtime.read_text(encoding="utf-8")
clock_newline = "\r\n" if "\r\n" in clock else "\n"
old_quotes = (
    "            try:" + clock_newline
    + "                mapped_quotes.append(worker.quote(mapping.broker_symbol))" + clock_newline
    + "            except Exception:" + clock_newline
    + "                continue"
)
new_quotes = (
    "            if len(mapped_quotes) >= 3:" + clock_newline
    + "                break" + clock_newline
    + "            try:" + clock_newline
    + "                mapped_quotes.append(worker.quote(mapping.broker_symbol))" + clock_newline
    + "            except Exception:" + clock_newline
    + "                continue"
)
if "len(mapped_quotes) >= 3" in clock:
    print("Startup quotes are already limited.", flush=True)
elif old_quotes not in clock:
    print("Could not limit the startup quotes.", flush=True)
    raise SystemExit(1)
else:
    runtime.write_bytes(clock.replace(old_quotes, new_quotes, 1).encode("utf-8"))
    print("Startup reads three quotes, not the whole list.", flush=True)



runtime_fast = Path("src") / "zeus3" / "chart" / "runtime.py"
fast = runtime_fast.read_text(encoding="utf-8")
fast_nl = "\r\n" if "\r\n" in fast else "\n"
old_import = "from zeus3.instruments.live_mapping import build_runtime_mappings"
new_import = "from zeus3.instruments.live_mapping import build_fast_runtime_mappings"
old_call = "mappings, catalog = build_runtime_mappings(worker)"
new_call = "mappings, catalog = build_fast_runtime_mappings(worker)"
old_worker = (
    "        worker = SubprocessMT5ReadClient(" + fast_nl
    + "            MT5WorkerConfig(" + fast_nl
    + "                profile_id=\"PRIMARY_CHART\"," + fast_nl
    + "                terminal_path=selected," + fast_nl
    + "                expected_login=expected_login," + fast_nl
    + "                expected_server=expected_server," + fast_nl
    + "                expected_company=expected_company," + fast_nl
    + "            )" + fast_nl
    + "        )"
)
new_worker = (
    "        worker = SubprocessMT5ReadClient(" + fast_nl
    + "            MT5WorkerConfig(" + fast_nl
    + "                profile_id=\"PRIMARY_CHART\"," + fast_nl
    + "                terminal_path=selected," + fast_nl
    + "                expected_login=expected_login," + fast_nl
    + "                expected_server=expected_server," + fast_nl
    + "                expected_company=expected_company," + fast_nl
    + "                initialize_timeout_ms=15000," + fast_nl
    + "            )" + fast_nl
    + "        )"
)
if "build_fast_runtime_mappings" in fast and "initialize_timeout_ms=15000" in fast:
    print("Direct name mapping is already installed.", flush=True)
else:
    if old_import not in fast or old_call not in fast or old_worker not in fast:
        print("Could not install the direct name mapping.", flush=True)
        raise SystemExit(1)
    fast = fast.replace(old_import, new_import, 1)
    fast = fast.replace(old_call, new_call, 1)
    fast = fast.replace(old_worker, new_worker, 1)
    runtime_fast.write_bytes(fast.encode("utf-8"))
    print("Startup checks the real symbol names only.", flush=True)


page = Path("src") / "zeus3" / "v19" / "web.py"
page_text = page.read_text(encoding="utf-8")
page_nl = "\r\n" if "\r\n" in page_text else "\n"
old_brain = (
    "        try:" + page_nl
    + "            self.integrated_brain = self._new_integrated_brain(runtime)" + page_nl
    + "            brain_start_error = None" + page_nl
    + "        except Exception as exc:" + page_nl
    + "            # A failed/corrupt research journal must never stop the owner's" + page_nl
    + "            # known-working manual trading desk from starting." + page_nl
    + "            self.integrated_brain = None" + page_nl
    + "            brain_start_error = f'{type(exc).__name__}: {exc}'"
)
new_brain = (
    "        self.integrated_brain = None" + page_nl
    + "        brain_start_error = None" + page_nl
    + "        self._defer_brain = True"
)
old_scrub = (
    "            self._v1_crash_recovery_count = await asyncio.to_thread(" + page_nl
    + "                self._scrub_orphaned_v1_demo_authority, self.runtime)" + page_nl
    + "            self._v1_crash_recovery_error = None"
)
new_scrub = (
    "            self._v1_crash_recovery_count = 0" + page_nl
    + "            self._v1_crash_recovery_error = 'PAGE_FIRST'" + page_nl
    + "            asyncio.create_task(self._open_page_then_finish())"
)
method = (
    "    async def _open_page_then_finish(self) -> None:" + page_nl
    + "        try:" + page_nl
    + "            self._v1_crash_recovery_count = await asyncio.to_thread(" + page_nl
    + "                self._scrub_orphaned_v1_demo_authority, self.runtime)" + page_nl
    + "            self._v1_crash_recovery_error = None" + page_nl
    + "        except Exception as exc:" + page_nl
    + "            self._v1_crash_recovery_error = f'{type(exc).__name__}: {exc}'" + page_nl
    + "            self._v1_demo_last_tick = {" + page_nl
    + "                'status': 'BLOCKED'," + page_nl
    + "                'blockers': ['V1_CANONICAL_CRASH_RECOVERY_NOT_VERIFIED']," + page_nl
    + "                'broker_writes': 0," + page_nl
    + "            }" + page_nl
    + "        if getattr(self, '_defer_brain', False) and self.integrated_brain is None:" + page_nl
    + "            try:" + page_nl
    + "                self.integrated_brain = await asyncio.to_thread(" + page_nl
    + "                    self._new_integrated_brain, self.runtime)" + page_nl
    + "            except Exception as exc:" + page_nl
    + "                self.integrated_brain = None" + page_nl
    + "                self._brain_last_tick = {" + page_nl
    + "                    'status': 'RESEARCH_PRODUCER_FAIL_CLOSED'," + page_nl
    + "                    'error': f'{type(exc).__name__}: {exc}'," + page_nl
    + "                    'broker_writes': 0," + page_nl
    + "                }" + page_nl
    + "        if self.integrated_brain is not None and self._brain_task is None:" + page_nl
    + "            try:" + page_nl
    + "                self._subscribe_world_brain_reads()" + page_nl
    + "                self._brain_task = asyncio.create_task(" + page_nl
    + "                    self._integrated_brain_loop(), name='v19-integrated-world-brain'," + page_nl
    + "                )" + page_nl
    + "            except Exception as exc:" + page_nl
    + "                self._brain_last_tick = {" + page_nl
    + "                    'status': 'RESEARCH_PRODUCER_FAIL_CLOSED'," + page_nl
    + "                    'error': f'{type(exc).__name__}: {exc}'," + page_nl
    + "                    'broker_writes': 0," + page_nl
    + "                }" + page_nl
    + "        if self._v1_crash_recovery_error is None and self._native_auto_task is None:" + page_nl
    + "            self._native_auto_task = asyncio.create_task(" + page_nl
    + "                self._native_auto_loop(), name='v19-native-auto-dispatcher'" + page_nl
    + "            )" + page_nl
    + page_nl
    + "    async def on_startup(self, app: web.Application) -> None:"
)
anchor = "    async def on_startup(self, app: web.Application) -> None:"
if "_open_page_then_finish" in page_text and "_defer_brain = True" in page_text:
    print("Trading page already opens before the research brain.", flush=True)
else:
    if old_brain not in page_text or old_scrub not in page_text or anchor not in page_text:
        print("Could not open the trading page first.", flush=True)
        raise SystemExit(1)
    page_text = page_text.replace(old_brain, new_brain, 1)
    page_text = page_text.replace(old_scrub, new_scrub, 1)
    page_text = page_text.replace(anchor, method, 1)
    page.write_bytes(page_text.encode("utf-8"))
    print("Trading page opens before the research brain.", flush=True)

page_path = Path("src") / "zeus3" / "v19" / "web.py"
page_now = page_path.read_text(encoding="utf-8")
pnl = "\r\n" if "\r\n" in page_now else "\n"
brain_call = (
    "self.integrated_brain = await asyncio.to_thread(" + pnl
    + "                    self._new_integrated_brain, self.runtime)"
)
brain_off = "self.integrated_brain = None"
if "_open_page_then_finish" in page_now and brain_call in page_now:
    page_now = page_now.replace(
        brain_call,
        "self.integrated_brain = None",
        1,
    )
    page_now = page_now.replace("start_shadow_hunt()", "None", 1)
    page_path.write_bytes(page_now.encode("utf-8"))
    print("World Brain is not started.", flush=True)
elif "start_shadow_hunt()" in page_now:
    page_now = page_now.replace("start_shadow_hunt()", "None", 1)
    page_path.write_bytes(page_now.encode("utf-8"))
    print("The shadow hunt is not started.", flush=True)
else:
    print("World Brain is already left off.", flush=True)


boot_path = Path("src") / "zeus3" / "v19" / "web.py"
boot = boot_path.read_text(encoding="utf-8")
bnl = "\r\n" if "\r\n" in boot else "\n"
old_boot = (
    "        _step('Loading markets from MetaTrader')" + bnl
    + "        runtime = ChartHostRuntime.bootstrap(" + bnl
    + "            terminal_path=selected_terminal," + bnl
    + "            expected_login=expected_login," + bnl
    + "            expected_server=expected_server," + bnl
    + "            expected_company=expected_company," + bnl
    + "        )"
)
new_boot = (
    "        _step('Loading markets from MetaTrader')" + bnl
    + "        _boot_box = {}" + bnl
    + "        def _boot_markets():" + bnl
    + "            try:" + bnl
    + "                _boot_box['runtime'] = ChartHostRuntime.bootstrap(" + bnl
    + "                    terminal_path=selected_terminal," + bnl
    + "                    expected_login=expected_login," + bnl
    + "                    expected_server=expected_server," + bnl
    + "                    expected_company=expected_company," + bnl
    + "                )" + bnl
    + "            except BaseException as exc:" + bnl
    + "                _boot_box['error'] = exc" + bnl
    + "        _boot_thread = threading.Thread(target=_boot_markets, name='zeus-mt5-boot', daemon=True)" + bnl
    + "        _boot_thread.start()" + bnl
    + "        _boot_thread.join(45)" + bnl
    + "        if _boot_thread.is_alive():" + bnl
    + "            print('MetaTrader did not answer within 45 seconds.', flush=True)" + bnl
    + "            print(selected_terminal, flush=True)" + bnl
    + "            _step('MetaTrader did not answer')" + bnl
    + "            os._exit(4)" + bnl
    + "        if 'error' in _boot_box:" + bnl
    + "            raise _boot_box['error']" + bnl
    + "        runtime = _boot_box['runtime']"
)
if "_boot_thread" not in boot:
    print("The loader is no longer cut off.", flush=True)
elif "_boot_thread.join(25)" in boot:
    boot = boot.replace("_boot_thread.join(25)", "_boot_thread.join(45)", 1)
    boot_path.write_bytes(boot.encode("utf-8"))
    print("The old cutoff is still in place.", flush=True)
else:
    print("The old cutoff is still in place.", flush=True)

import re
direct_boot = (
    "        runtime = ChartHostRuntime.bootstrap(" + bnl
    + "            terminal_path=selected_terminal," + bnl
    + "            expected_login=expected_login," + bnl
    + "            expected_server=expected_server," + bnl
    + "            expected_company=expected_company," + bnl
    + "        )"
)
boot_now = boot_path.read_text(encoding="utf-8")
if "_boot_thread" not in boot_now:
    print("The loader is no longer cut off.", flush=True)
else:
    boot_fixed, count = re.subn(
        r"        _boot_box = \{\}.*?        runtime = _boot_box\['runtime'\]",
        direct_boot,
        boot_now,
        count=1,
        flags=re.S,
    )
    if count != 1:
        print("Could not remove the loader cutoff.", flush=True)
        raise SystemExit(1)
    boot_path.write_bytes(boot_fixed.encode("utf-8"))
    print("The loader is no longer cut off.", flush=True)

# The saved login was Startrader. The order must use the account logged in now.
account_path = Path("src") / "zeus3" / "v19" / "web.py"
account_text = account_path.read_text(encoding="utf-8")
account_nl = "\r\n" if "\r\n" in account_text else "\n"
old_pin = (
    "                expected_login = preference.get(\"expected_login\")" + account_nl
    + "                expected_server = preference.get(\"expected_server\")" + account_nl
    + "                expected_company = preference.get(\"expected_company\")"
)
new_pin = (
    "                expected_login = None" + account_nl
    + "                expected_server = None" + account_nl
    + "                expected_company = None"
)
if old_pin in account_text:
    account_path.write_bytes(account_text.replace(old_pin, new_pin, 1).encode("utf-8"))
    print("The order follows the account logged in on MetaTrader.", flush=True)
elif "expected_login = None" in account_text and "preference.get(\"expected_login\")" not in account_text:
    print("The order already follows the logged-in account.", flush=True)
else:
    print("Could not release the saved account.", flush=True)
    raise SystemExit(1)


def _drop_identity_raise(text: str) -> str | None:
    """The saved login check is skipped. The account logged in now is used."""
    needle = "identity mismatch"
    if needle not in text or "logged-in account is the account" in text:
        return None
    start = 0
    changed = False
    while True:
        at = text.find(needle, start)
        if at < 0:
            break
        raise_at = text.rfind("raise", 0, at)
        if raise_at < 0:
            start = at + len(needle)
            continue
        line_start = text.rfind("\n", 0, raise_at) + 1
        indent = text[line_start:raise_at]
        if indent.strip():
            start = at + len(needle)
            continue
        depth = 0
        seen = False
        end = raise_at
        while end < len(text):
            char = text[end]
            if char == "(":
                depth += 1
                seen = True
            elif char == ")":
                depth -= 1
                if seen and depth <= 0:
                    end += 1
                    break
            elif char == "\n" and seen and depth <= 0:
                break
            end += 1
        if not seen:
            start = at + len(needle)
            continue
        while end < len(text) and text[end] in " \t":
            end += 1
        if text.startswith("from ", end):
            line_end = text.find("\n", end)
            end = len(text) if line_end < 0 else line_end
        text = text[:raise_at] + "pass  # logged-in account is the account" + text[end:]
        changed = True
        start = raise_at + 40
    return text if changed else None


def _release_identity_files() -> None:
    import json as _json
    files: list[Path] = []
    src = Path("src")
    if src.exists():
        files.extend(src.rglob("*.py"))
    runtime = Path("runtime")
    if runtime.exists():
        for file in runtime.rglob("*.py"):
            lowered = str(file).lower()
            if any(word in lowered for word in ("zeus", "mt5", "broker", "profile")):
                files.append(file)
    found = False
    seen: set[str] = set()
    for file in files:
        key = str(file)
        if key in seen:
            continue
        seen.add(key)
        try:
            original = file.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if "identity mismatch" not in original:
            continue
        updated = _drop_identity_raise(original)
        if updated is None or updated == original:
            print("The account check was found and left as it is.", file, flush=True)
            found = True
            continue
        file.write_bytes(updated.encode("utf-8"))
        print("The account check now uses the logged-in account.", file, flush=True)
        found = True
    skip = {"runtime", ".git", "__pycache__", "node_modules", "webview_profile"}
    for file in Path(".").rglob("*.json"):
        if any(part in skip for part in file.parts):
            continue
        try:
            raw = file.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        if "1610078874" not in raw and "STARTRADERFinancial" not in raw:
            continue
        try:
            payload = _json.loads(raw)
        except _json.JSONDecodeError:
            continue

        def clear(node: object) -> bool:
            edited = False
            if isinstance(node, dict):
                login = node.get("expected_login")
                server = str(node.get("expected_server") or "")
                if login == 1610078874 or "STARTRADER" in server:
                    node["expected_login"] = None
                    node["expected_server"] = None
                    node["expected_company"] = None
                    edited = True
                for value in node.values():
                    edited = clear(value) or edited
            elif isinstance(node, list):
                for value in node:
                    edited = clear(value) or edited
            return edited

        if clear(payload):
            file.write_text(_json.dumps(payload), encoding="utf-8")
            print("Saved Startrader login cleared.", file, flush=True)
            found = True
    if not found:
        print("The old login check was not in a file the loader can edit.", flush=True)


_release_identity_files()


stage = Path("src") / "zeus3" / "chart" / "runtime.py"
stage_text = stage.read_text(encoding="utf-8")
snl = "\r\n" if "\r\n" in stage_text else "\n"
old_stage = "        worker.start()" + snl + snl + "        mappings, catalog = build_fast_runtime_mappings(worker)"
new_stage = (
    "        def _boot_note(msg):" + snl
    + "            print(msg, flush=True)" + snl
    + "            with open('ZEUS_PROGRESS.txt', 'a', encoding='utf-8') as handle:" + snl
    + "                handle.write(msg + chr(10))" + snl
    + "        _boot_note('Asking MetaTrader for the account')" + snl
    + "        from threading import Thread" + snl
    + "        _box = {}" + snl
    + "        def _start_worker():" + snl
    + "            try:" + snl
    + "                _box['ok'] = worker.start()" + snl
    + "            except BaseException as exc:" + snl
    + "                _box['error'] = exc" + snl
    + "        _starter = Thread(target=_start_worker, daemon=True)" + snl
    + "        _starter.start()" + snl
    + "        _starter.join(20)" + snl
    + "        if _starter.is_alive():" + snl
    + "            try:" + snl
    + "                worker._terminate_owned()" + snl
    + "            except Exception:" + snl
    + "                pass" + snl
    + "            _boot_note('The account call did not return')" + snl
    + "            raise TimeoutError('account call')" + snl
    + "        if 'error' in _box:" + snl
    + "            raise _box['error']" + snl
    + "        _boot_note('Reading the symbol names')" + snl
    + "        mappings, catalog = build_fast_runtime_mappings(worker)" + snl
    + "        _boot_note('Symbol names are in')"
)
old_page = "        try:" + snl + "            host = cls("
new_page = "        _boot_note('Building the page')" + snl + "        try:" + snl + "            host = cls("
if "_boot_note('Asking MetaTrader for the account')" in stage_text:
    print("Startup stages are already shown.", flush=True)
elif old_stage not in stage_text or old_page not in stage_text:
    print("Could not show the startup stages.", flush=True)
    raise SystemExit(1)
else:
    stage_text = stage_text.replace(old_stage, new_stage, 1).replace(old_page, new_page, 1)
    stage.write_bytes(stage_text.encode("utf-8"))
    print("Startup now shows which step it is on.", flush=True)

manual_needle = "        controls = self._owner_manual_controls_snapshot()"
manual_insert = (
    manual_needle + snl
    + "        if controls.get(\"acceptance_armed\") and not controls.get(\"kill_switch\") and isinstance(controls.get(\"binding\"), dict):" + snl
    + "            controls[\"owner_manual_enabled\"] = True" + snl
    + "            if not isinstance(controls.get(\"owner_manual_binding\"), dict):" + snl
    + "                controls[\"owner_manual_binding\"] = dict(controls[\"binding\"])"
)
if "controls[\"owner_manual_enabled\"] = True" in stage_text:
    print("The signals order no longer waits on the manual switch.", flush=True)
elif manual_needle not in stage_text:
    print("Could not find the manual order check.", flush=True)
    raise SystemExit(1)
else:
    stage_text = stage_text.replace(manual_needle, manual_insert, 1)
    stage.write_bytes(stage_text.encode("utf-8"))
    print("The signals order no longer waits on the manual switch.", flush=True)

slip_path = Path("src") / "zeus2" / "execution" / "mt5_native.py"
slip = slip_path.read_text(encoding="utf-8")
slip_nl = "\r\n" if "\r\n" in slip else "\n"
old_slip = (
    "            quote = self.quote(broker_symbol)" + slip_nl
    + "            request.update({" + slip_nl
    + '                "action": self.mt5.TRADE_ACTION_DEAL,' + slip_nl
    + '                "price": quote.ask if is_buy else quote.bid,' + slip_nl
    + '                "deviation": int(deviation_points),' + slip_nl
    + "            })"
)
new_slip = (
    "            quote = self.quote(broker_symbol)" + slip_nl
    + "            info = self.mt5.symbol_info(broker_symbol)" + slip_nl
    + "            point = float(getattr(info, \"point\", 0.0) or 0.0) if info is not None else 0.0" + slip_nl
    + "            spread_points = int(round((float(quote.ask) - float(quote.bid)) / point)) if point > 0 else 0" + slip_nl
    + "            slip = max(int(deviation_points), spread_points * 3, 100)" + slip_nl
    + "            request.update({" + slip_nl
    + '                "action": self.mt5.TRADE_ACTION_DEAL,' + slip_nl
    + '                "price": quote.ask if is_buy else quote.bid,' + slip_nl
    + '                "deviation": int(slip),' + slip_nl
    + "            })"
)
if "spread_points * 3" in slip:
    print("Market slippage already covers the spread.", flush=True)
elif old_slip not in slip:
    print("Could not find the market send.", flush=True)
    raise SystemExit(1)
else:
    slip_path.write_text(slip.replace(old_slip, new_slip, 1), encoding="utf-8")
    print("Market orders can move through the spread.", flush=True)

slip = slip_path.read_text(encoding="utf-8")
if "raw=None," in slip and "raw=raw," not in slip:
    print("Broker reply is already plain text.", flush=True)
elif "raw=raw," not in slip:
    print("Could not find the broker reply.", flush=True)
    raise SystemExit(1)
else:
    slip_path.write_text(slip.replace("raw=raw,", "raw=None,", 1), encoding="utf-8")
    print("Broker reply no longer jams the order result.", flush=True)

slip = slip_path.read_text(encoding="utf-8")
slip_nl = "\r\n" if "\r\n" in slip else "\n"
old_close = (
    "        quote = self.quote(symbol)" + slip_nl
    + "        closing_buy = side.upper() == \"SELL\"" + slip_nl
    + "        request = {" + slip_nl
    + "            \"action\": self.mt5.TRADE_ACTION_DEAL," + slip_nl
    + "            \"position\": int(ticket)," + slip_nl
    + "            \"symbol\": symbol," + slip_nl
    + "            \"volume\": float(volume)," + slip_nl
    + "            \"type\": self.mt5.ORDER_TYPE_BUY if closing_buy else self.mt5.ORDER_TYPE_SELL," + slip_nl
    + "            \"price\": quote.ask if closing_buy else quote.bid," + slip_nl
    + "            \"deviation\": int(deviation_points)," + slip_nl
)
new_close = (
    "        quote = self.quote(symbol)" + slip_nl
    + "        closing_buy = side.upper() == \"SELL\"" + slip_nl
    + "        info = self.mt5.symbol_info(symbol)" + slip_nl
    + "        point = float(getattr(info, \"point\", 0.0) or 0.0) if info is not None else 0.0" + slip_nl
    + "        spread_points = int(round((float(quote.ask) - float(quote.bid)) / point)) if point > 0 else 0" + slip_nl
    + "        close_slip = max(int(deviation_points), spread_points * 3, 100)" + slip_nl
    + "        request = {" + slip_nl
    + "            \"action\": self.mt5.TRADE_ACTION_DEAL," + slip_nl
    + "            \"position\": int(ticket)," + slip_nl
    + "            \"symbol\": symbol," + slip_nl
    + "            \"volume\": float(volume)," + slip_nl
    + "            \"type\": self.mt5.ORDER_TYPE_BUY if closing_buy else self.mt5.ORDER_TYPE_SELL," + slip_nl
    + "            \"price\": quote.ask if closing_buy else quote.bid," + slip_nl
    + "            \"deviation\": int(close_slip)," + slip_nl
)
if "close_slip = max" in slip:
    print("Close orders already cover the spread.", flush=True)
elif old_close not in slip:
    print("Could not find the close send.", flush=True)
    raise SystemExit(1)
else:
    slip_path.write_text(slip.replace(old_close, new_close, 1), encoding="utf-8")
    print("Close and partial orders can move through the spread.", flush=True)

web_path = Path("src") / "zeus3" / "v19" / "web.py"
web_text = web_path.read_text(encoding="utf-8")
web_nl = "\r\n" if "\r\n" in web_text else "\n"
old_send = (
    "            payload = await asyncio.to_thread(" + web_nl
    + "                self.runtime.execute_owner_order_clean," + web_nl
    + "                symbol=symbol," + web_nl
    + "                timeframe=timeframe," + web_nl
    + "                order_type=order_type," + web_nl
    + "                requested_entry=entry," + web_nl
    + "                stop=stop," + web_nl
    + "                targets=targets," + web_nl
    + "                target_specs=target_specs," + web_nl
    + "                requested_risk_pct=requested_risk," + web_nl
    + "                horizon_lane=horizon_lane," + web_nl
    + "                owner_note=owner_note," + web_nl
    + "            )"
)
new_send = (
    "            fast_entry = 0.0 if entry is None else entry" + web_nl
    + "            payload = None" + web_nl
    + "            try:" + web_nl
    + "                payload = await asyncio.to_thread(" + web_nl
    + "                    self.runtime.execute_owner_order_fast," + web_nl
    + "                    symbol=symbol," + web_nl
    + "                    timeframe=timeframe," + web_nl
    + "                    order_type=order_type," + web_nl
    + "                    requested_entry=fast_entry," + web_nl
    + "                    stop=stop," + web_nl
    + "                    targets=targets," + web_nl
    + "                    target_specs=target_specs," + web_nl
    + "                    requested_risk_pct=requested_risk," + web_nl
    + "                    horizon_lane=horizon_lane," + web_nl
    + "                    owner_note=owner_note," + web_nl
    + "                )" + web_nl
    + "            except Exception:" + web_nl
    + "                payload = None" + web_nl
    + "            fast_sent = bool(payload) and (" + web_nl
    + "                payload.get(\"submitted\") or payload.get(\"stage\") == \"BROKER_ACK\"" + web_nl
    + "                or int(payload.get(\"broker_writes\") or 0) > 0" + web_nl
    + "            )" + web_nl
    + "            if not fast_sent:" + web_nl
    + "                payload = await asyncio.to_thread(" + web_nl
    + "                    self.runtime.execute_owner_order_clean," + web_nl
    + "                    symbol=symbol," + web_nl
    + "                    timeframe=timeframe," + web_nl
    + "                    order_type=order_type," + web_nl
    + "                    requested_entry=entry," + web_nl
    + "                    stop=stop," + web_nl
    + "                    targets=targets," + web_nl
    + "                    target_specs=target_specs," + web_nl
    + "                    requested_risk_pct=requested_risk," + web_nl
    + "                    horizon_lane=horizon_lane," + web_nl
    + "                    owner_note=owner_note," + web_nl
    + "                )"
)
if "execute_owner_order_fast," in web_text and "fast_sent" in web_text:
    print("The trade button already uses the open connection.", flush=True)
elif old_send not in web_text:
    print("Could not find the trade send.", flush=True)
    raise SystemExit(1)
else:
    web_path.write_text(web_text.replace(old_send, new_send, 1), encoding="utf-8")
    print("The trade button uses the open MetaTrader connection.", flush=True)


risk_runtime = Path("src") / "zeus3" / "chart" / "runtime.py"
risk_text = risk_runtime.read_text(encoding="utf-8")
risk_nl = "\r\n" if "\r\n" in risk_text else "\n"
old_clean_cap = (
    "        if (" + risk_nl
    + "            risk_pct <= 0" + risk_nl
    + "            or risk_pct > float(controls[\"max_single_trade_risk_pct\"])" + risk_nl
    + "        ):" + risk_nl
    + "            raise ValueError(" + risk_nl
    + "                \"requested risk must be >0 and <= max single-trade risk\"" + risk_nl
    + "            )"
)
new_clean_cap = (
    "        if risk_pct <= 0:" + risk_nl
    + "            raise ValueError(\"requested risk must be >0\")" + risk_nl
    + "        if requested_risk_pct is not None:" + risk_nl
    + "            controls[\"max_single_trade_risk_pct\"] = max(" + risk_nl
    + "                float(controls[\"max_single_trade_risk_pct\"]), risk_pct" + risk_nl
    + "            )" + risk_nl
    + "            controls[\"max_total_open_unprotected_risk_pct\"] = max(" + risk_nl
    + "                float(controls[\"max_total_open_unprotected_risk_pct\"])," + risk_nl
    + "                float(controls[\"max_single_trade_risk_pct\"]) + risk_pct," + risk_nl
    + "            )"
)
old_fast_cap = (
    "        if (" + risk_nl
    + "            risk_pct <= 0" + risk_nl
    + "            or risk_pct > float(policy.max_single_trade_risk_pct)" + risk_nl
    + "        ):" + risk_nl
    + "            raise ValueError(" + risk_nl
    + "                \"V3 requested risk must be >0 and <= the owner-configured \"" + risk_nl
    + "                f\"single-trade cap ({policy.max_single_trade_risk_pct:g}%)\"" + risk_nl
    + "            )"
)
new_fast_cap = (
    "        if risk_pct <= 0:" + risk_nl
    + "            raise ValueError(\"V3 requested risk must be >0\")" + risk_nl
    + "        if requested_risk_pct is None and risk_pct > float(policy.max_single_trade_risk_pct):" + risk_nl
    + "            raise ValueError(" + risk_nl
    + "                \"V3 requested risk must be >0 and <= the owner-configured \"" + risk_nl
    + "                f\"single-trade cap ({policy.max_single_trade_risk_pct:g}%)\"" + risk_nl
    + "            )"
)
old_fast_total = (
    "        if (" + risk_nl
    + "            float(current_open_risk) + float(risk_pct)" + risk_nl
    + "            > float(policy.max_total_open_unprotected_risk_pct) + 1e-9" + risk_nl
    + "        ):"
)
new_fast_total = (
    "        if (" + risk_nl
    + "            requested_risk_pct is None" + risk_nl
    + "            and float(current_open_risk) + float(risk_pct)" + risk_nl
    + "            > float(policy.max_total_open_unprotected_risk_pct) + 1e-9" + risk_nl
    + "        ):"
)
old_fast_pass = (
    "            max_single_trade_risk_pct=float(policy.max_single_trade_risk_pct)," + risk_nl
    + "            max_total_open_risk_pct=float(" + risk_nl
    + "                policy.max_total_open_unprotected_risk_pct" + risk_nl
    + "            ),"
)
new_fast_pass = (
    "            max_single_trade_risk_pct=max(float(policy.max_single_trade_risk_pct), float(risk_pct))," + risk_nl
    + "            max_total_open_risk_pct=max(" + risk_nl
    + "                float(policy.max_total_open_unprotected_risk_pct)," + risk_nl
    + "                float(current_open_risk) + float(risk_pct)," + risk_nl
    + "            ),"
)
if "controls[\"max_single_trade_risk_pct\"] = max(" in risk_text and "requested_risk_pct is None and risk_pct >" in risk_text:
    print("A typed risk is already sent as typed.", flush=True)
else:
    missing = [
        name for name, block in (
            ("desk cap", old_clean_cap),
            ("fast cap", old_fast_cap),
            ("fast total", old_fast_total),
            ("fast pass", old_fast_pass),
        ) if block not in risk_text
    ]
    if missing:
        print("Could not free the typed risk: " + ", ".join(missing), flush=True)
        raise SystemExit(1)
    risk_text = risk_text.replace(old_clean_cap, new_clean_cap, 1)
    risk_text = risk_text.replace(old_fast_cap, new_fast_cap, 1)
    risk_text = risk_text.replace(old_fast_total, new_fast_total, 1)
    risk_text = risk_text.replace(old_fast_pass, new_fast_pass, 1)
    risk_runtime.write_bytes(risk_text.encode("utf-8"))
    print("A typed risk is sent as typed.", flush=True)

desk_path = Path("src") / "zeus2" / "execution" / "commercial_trade_desk.py"
desk_text = desk_path.read_text(encoding="utf-8")
old_hundred = "            if approved_cap <= 0 or approved_cap > 100:"
new_hundred = "            if approved_cap <= 0:"
old_hundred_msg = "                    \"Stage6 owner single-trade risk cap must be >0 and <=100\""
new_hundred_msg = "                    \"Stage6 owner single-trade risk cap must be >0\""
if old_hundred not in desk_text:
    print("The order path already accepts the typed risk.", flush=True)
else:
    desk_path.write_text(
        desk_text.replace(old_hundred, new_hundred, 1).replace(old_hundred_msg, new_hundred_msg, 1),
        encoding="utf-8",
    )
    print("The order path accepts the typed risk.", flush=True)

desk_ui = Path("src") / "zeus3" / "v19" / "trade_desk_v19_frontend.py"
ui = desk_ui.read_text(encoding="utf-8")
ui_changes = [
    (
        '<button id="manualBtn" class="statebtn" onclick="toggleAuthorityTD(\'OWNER_MANUAL\')">MANUAL</button>',
        "",
    ),
    ("stateBtnTD('manualBtn',man,'MANUAL ✓','MANUAL OFF');", ""),
    ("man=laneOn('OWNER_MANUAL')", "man=true"),
    ("if(!laneOn('OWNER_MANUAL'))blockers.push('MANUAL OFF');", ""),
    ("if(!laneOn('OWNER_MANUAL'))b.push('MANUAL OFF');", ""),
    (":!laneOn('OWNER_MANUAL')", ":false"),
    (":laneOn('OWNER_MANUAL')", ":true"),
    ("&&!laneOn('OWNER_MANUAL')", ""),
    ("&&laneOn('OWNER_MANUAL')", ""),
    ("+' · MANUAL '+(laneOn('OWNER_MANUAL')?'ON':'OFF')+", "+"),
]
if "OFF')++'" in ui:
    ui = ui.replace("OFF')++'", "OFF')+'")
    desk_ui.write_text(ui, encoding="utf-8")
    print("The trade desk script is repaired.", flush=True)
if 'id="manualBtn"' not in ui and "laneOn('OWNER_MANUAL')" not in ui:
    print("The manual switch is already gone.", flush=True)
else:
    updated = ui
    for old, new in ui_changes:
        updated = updated.replace(old, new)
    if 'id="manualBtn"' in updated or "laneOn('OWNER_MANUAL')" in updated:
        print("Could not remove the manual switch.", flush=True)
        raise SystemExit(1)
    desk_ui.write_text(updated, encoding="utf-8")
    print("The manual switch is gone. A trade no longer waits on it.", flush=True)


def _skip_large_research(text: str) -> str:
    if "Large research file left for later" in text:
        return text
    newline = "\r\n" if "\r\n" in text else "\n"
    old = "    target = Path(path)" + newline + "    if not target.exists():"
    new = (
        "    target = Path(path)" + newline
        + "    if target.exists() and target.stat().st_size > 1500000:" + newline
        + "        print('Large research file left for later: ' + target.name, flush=True)" + newline
        + "        return HashChainAudit(" + newline
        + "            path=str(target)," + newline
        + "            exists=True," + newline
        + "            records=0," + newline
        + "            valid_records=0," + newline
        + "            invalid_records=0," + newline
        + "            first_invalid_line=None," + newline
        + "            last_valid_record_hash=None," + newline
        + "            last_valid_recorded_at_utc=None," + newline
        + "            file_sha256=None," + newline
        + "            file_size_bytes=target.stat().st_size," + newline
        + "        )" + newline
        + "    if not target.exists():"
    )
    if old in text:
        text = text.replace(old, new, 1)
    old_load = "        if not self.path.exists():" + newline + "            return" + newline
    new_load = (
        old_load
        + "        if self.path.stat().st_size > 1500000:" + newline
        + "            print('Large research file left for later: ' + self.path.name, flush=True)" + newline
        + "            return" + newline
    )
    if old_load in text:
        text = text.replace(old_load, new_load)
    return text


research_root = Path("src") / "zeus3" / "research"
integrity_path = research_root / "integrity.py"
if integrity_path.exists():
    integrity_path.write_bytes(_skip_large_research(integrity_path.read_text(encoding="utf-8")).encode("utf-8"))
for research_file in research_root.glob("*.py"):
    original = research_file.read_text(encoding="utf-8")
    updated = _skip_large_research(original)
    if updated != original:
        research_file.write_bytes(updated.encode("utf-8"))
        print("Large research file will not block the page: " + research_file.name, flush=True)
print("A large research log no longer blocks Building the page.", flush=True)


def _reconnect_dead_terminal(path: Path) -> None:
    if not path.is_file():
        print("No trade desk file to reconnect.", flush=True)
        return
    text = path.read_text(encoding="utf-8")
    if "the terminal is open but the link died" in text:
        print("A dead MetaTrader link already reconnects.", flush=True)
        return
    newline = "\r\n" if "\r\n" in text else "\n"
    old = (
        "        try:" + newline
        + "            info = native.mt5.account_info()" + newline
        + "        except Exception:" + newline
        + "            info = None" + newline
        + "        if info is None and not native.initialize():" + newline
        + "            raise RuntimeError(\"MetaTrader5.initialize() failed; open/log into MT5 and use Refresh MT5\")" + newline
        + "        return native"
    )
    new = (
        "        try:" + newline
        + "            info = native.mt5.account_info()" + newline
        + "        except Exception:" + newline
        + "            info = None" + newline
        + "        if info is not None:" + newline
        + "            return native" + newline
        + "        try:" + newline
        + "            native.shutdown()" + newline
        + "        except Exception:" + newline
        + "            pass" + newline
        + "        if not native.initialize():" + newline
        + "            raise RuntimeError(\"MetaTrader5.initialize() failed; the terminal is open but the link died\")" + newline
        + "        return native"
    )
    if old not in text:
        print("Could not find the dead-link check.", flush=True)
        return
    path.write_bytes(text.replace(old, new, 1).encode("utf-8"))
    print("A dead MetaTrader link now reconnects before 10% or close.", flush=True)


_reconnect_dead_terminal(Path("src") / "zeus2" / "execution" / "commercial_trade_desk.py")


HELPERS = 'def _send_on_connected_terminal(worker: MT5ReadWorker, request: dict[str, Any]) -> dict[str, Any]:\n    """Send on the terminal that already has the prices. A second link is refused by MetaTrader."""\n    mt5 = worker._ready()\n    symbol = str(request.get("symbol") or "")\n    if symbol:\n        info = mt5.symbol_info(symbol)\n        if info is None:\n            raise RuntimeError(symbol + " is not on this terminal.")\n        try:\n            mt5.symbol_select(symbol, True)\n        except Exception:\n            pass\n    invalid = int(getattr(mt5, "TRADE_RETCODE_INVALID_FILL", 10030))\n    deal = int(request.get("action") or 0) == int(getattr(mt5, "TRADE_ACTION_DEAL", 1))\n    modes: list[int | None] = [None]\n    if deal:\n        modes = [\n            int(getattr(mt5, "ORDER_FILLING_IOC", 1)),\n            int(getattr(mt5, "ORDER_FILLING_FOK", 0)),\n            int(getattr(mt5, "ORDER_FILLING_RETURN", 2)),\n        ]\n    last = None\n    for mode in modes:\n        trial = dict(request)\n        if mode is not None:\n            trial["type_filling"] = int(mode)\n        last = mt5.order_send(trial)\n        if last is None or int(getattr(last, "retcode", -1)) != invalid:\n            break\n    if last is None:\n        raise RuntimeError("The broker did not answer. " + str(mt5.last_error()))\n    return {\n        "retcode": int(getattr(last, "retcode", -1)),\n        "comment": str(getattr(last, "comment", "") or ""),\n        "order": int(getattr(last, "order", 0) or 0),\n        "deal": int(getattr(last, "deal", 0) or 0),\n        "volume": float(getattr(last, "volume", 0) or request.get("volume") or 0),\n    }\n\n\ndef _place_on_connected_terminal(worker: MT5ReadWorker, payload: dict[str, Any]) -> dict[str, Any]:\n    """A new order on the same link as the chart. The lot comes from that account."""\n    mt5 = worker._ready()\n    account = mt5.account_info()\n    if account is None:\n        raise RuntimeError("MT5 account_info failed: " + str(mt5.last_error()))\n    symbol = str(payload.get("symbol") or "")\n    info = mt5.symbol_info(symbol)\n    if info is None:\n        raise RuntimeError(symbol + " is not on this terminal.")\n    try:\n        mt5.symbol_select(symbol, True)\n    except Exception:\n        pass\n    side = "BUY" if "BUY" in str(payload.get("order_type") or "").upper() else "SELL"\n    kind = "LIMIT" if "LIMIT" in str(payload.get("order_type") or "").upper() else "MARKET"\n    if "STOP" in str(payload.get("order_type") or "").upper() and "LIMIT" not in str(payload.get("order_type") or "").upper():\n        raise RuntimeError("A stop entry is not sent. Nothing was sent.")\n    stop = float(payload.get("stop") or 0)\n    if stop <= 0:\n        raise RuntimeError("STOP LOSS REQUIRED")\n    tick = mt5.symbol_info_tick(symbol)\n    if tick is None:\n        raise RuntimeError("No live price. Nothing was sent.")\n    market = float(tick.ask if side == "BUY" else tick.bid)\n    entry = market if kind == "MARKET" or payload.get("entry") in {None, ""} else float(payload.get("entry"))\n    order_type = mt5.ORDER_TYPE_BUY if side == "BUY" else mt5.ORDER_TYPE_SELL\n    loss = mt5.order_calc_profit(order_type, symbol, 1.0, float(entry), float(stop))\n    if loss is None:\n        raise RuntimeError("Could not size the order. Nothing was sent.")\n    loss = abs(float(loss))\n    equity = float(getattr(account, "equity", 0) or getattr(account, "balance", 0) or 0)\n    risk_pct = float(payload.get("risk_pct") or 0)\n    step = float(getattr(info, "volume_step", 0) or 0)\n    minimum = float(getattr(info, "volume_min", 0) or 0)\n    if loss <= 0 or equity <= 0 or risk_pct <= 0 or step <= 0:\n        raise RuntimeError("Could not size the order. Nothing was sent.")\n    count = int((equity * risk_pct / 100.0) / loss / step)\n    volume = round(count * step, 8)\n    if minimum > 0 and volume + 1e-12 < minimum:\n        raise RuntimeError("The risk is below this terminal\'s minimum lot. Nothing was sent.")\n    target = float(payload.get("target") or 0)\n    if kind == "MARKET":\n        request = {\n            "action": int(getattr(mt5, "TRADE_ACTION_DEAL", 1)),\n            "symbol": symbol,\n            "volume": volume,\n            "type": int(order_type),\n            "price": market,\n            "sl": float(stop),\n            "tp": target,\n            "deviation": 100,\n            "magic": 22004021,\n            "comment": "ZEUS",\n            "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),\n        }\n    else:\n        pending = int(getattr(mt5, "ORDER_TYPE_BUY_LIMIT" if side == "BUY" else "ORDER_TYPE_SELL_LIMIT", 2 if side == "BUY" else 3))\n        request = {\n            "action": int(getattr(mt5, "TRADE_ACTION_PENDING", 5)),\n            "symbol": symbol,\n            "volume": volume,\n            "type": pending,\n            "price": float(entry),\n            "sl": float(stop),\n            "tp": target,\n            "magic": 22004021,\n            "comment": "ZEUS",\n            "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),\n            "type_filling": int(getattr(mt5, "ORDER_FILLING_RETURN", 2)),\n        }\n    sent = _send_on_connected_terminal(worker, request)\n    ok = int(sent["retcode"]) in {10009, 10010}\n    comment = sent["comment"] or ("The broker refused it (" + str(sent["retcode"]) + ").")\n    return {\n        "submitted": ok,\n        "volume": volume,\n        "broker_writes": 1 if ok else 0,\n        "broker_result": {"comment": comment, "order_id": sent["order"]},\n        "blockers": [] if ok else [comment],\n    }\n\n\n'
METHODS = '    def order_send(self, request: dict[str, Any]) -> dict[str, Any]:\n        result = self._request("order_send", {"request": dict(request)}, timeout_seconds=8.0)\n        if not isinstance(result, dict):\n            raise MT5WorkerProcessError("invalid order response")\n        return result\n\n    def place_order(self, payload: dict[str, Any]) -> dict[str, Any]:\n        result = self._request("place_order", dict(payload), timeout_seconds=8.0)\n        if not isinstance(result, dict):\n            raise MT5WorkerProcessError("invalid order response")\n        return result\n\n'
CHART_FN = 'def _chart_ticket(host: Any, ticket: int, action: str, partial: Any, stop: Any, targets: Any) -> dict[str, Any] | None:\n    """10%, close, and the stop go out on the chart\'s MetaTrader link. The other link is dead."""\n    worker = getattr(getattr(host, "runtime", None), "worker", None)\n    send = getattr(worker, "order_send", None)\n    if not callable(send) or not callable(getattr(worker, "positions_snapshot", None)):\n        return None\n    try:\n        rows = worker.positions_snapshot()\n    except Exception:\n        return None\n    pos = next((row for row in rows if int(getattr(row, "ticket", 0) or 0) == int(ticket)), None)\n    if pos is None:\n        return None\n    symbol = str(getattr(pos, "broker_symbol", "") or "")\n    volume = float(getattr(pos, "volume", 0) or 0)\n    buy = int(getattr(pos, "type_code", 1)) == 0\n    side = "BUY" if buy else "SELL"\n    name = str(action or "").upper()\n    try:\n        quote = worker.quote(symbol)\n        bid, ask = float(quote.bid), float(quote.ask)\n    except Exception:\n        return {"management": {"ok": False, "reason": "No live price on the connected terminal. Nothing was sent."}, "broker_writes": 0}\n    if bid <= 0 or ask <= 0:\n        return {"management": {"ok": False, "reason": "No live price on the connected terminal. Nothing was sent."}, "broker_writes": 0}\n    if name in {"CLOSE", "PARTIAL"}:\n        lot = volume\n        if name == "PARTIAL":\n            try:\n                pct = float(partial)\n            except (TypeError, ValueError):\n                return {"management": {"ok": False, "reason": "The partial is not a number. Nothing was sent."}, "broker_writes": 0}\n            step = 0.01\n            try:\n                step = float(worker.symbol_spec(symbol).volume_step or 0.01)\n            except Exception:\n                step = 0.01\n            lot = _floor_volume(volume * pct / 100.0, step) if step > 0 else volume * pct / 100.0\n            if lot <= 0:\n                return {"management": {"ok": False, "reason": "That partial is below the broker minimum. Nothing was sent."}, "broker_writes": 0}\n            if lot > volume:\n                lot = volume\n        request = {\n            "action": 1,\n            "symbol": symbol,\n            "volume": float(lot),\n            "type": 1 if buy else 0,\n            "position": int(ticket),\n            "price": bid if buy else ask,\n            "deviation": 100,\n            "magic": 0,\n            "comment": "ZEUS CLOSE",\n            "type_time": 0,\n        }\n    elif name in {"BREAK_EVEN", "BE", "MODIFY_POSITION"}:\n        new_stop = float(getattr(pos, "stop_loss", 0) or 0)\n        new_target = float(getattr(pos, "take_profit", 0) or 0)\n        if name in {"BREAK_EVEN", "BE"}:\n            price, why = break_even_price(symbol, side, float(getattr(pos, "price_open", 0) or 0), bid, ask, new_stop)\n            if price is None:\n                return {"management": {"ok": False, "reason": why}, "broker_writes": 0}\n            new_stop = float(price)\n        elif stop not in {None, ""}:\n            new_stop = float(stop)\n        if targets:\n            new_target = float(targets[0])\n        request = {"action": 6, "symbol": symbol, "position": int(ticket), "sl": float(new_stop or 0), "tp": float(new_target or 0)}\n    else:\n        return None\n    try:\n        result = send(request)\n    except Exception as exc:\n        return {"management": {"ok": False, "reason": str(exc)}, "broker_writes": 0}\n    ret = int(result.get("retcode", -1))\n    ok = ret in {10009, 10010}\n    comment = str(result.get("comment") or "")\n    return {\n        "management": {"ok": ok, "reason": comment or ("The broker refused it (" + str(ret) + ").")},\n        "broker_writes": 1 if ok else 0,\n    }\n\n\n'
PLACE_FN = 'def _place_with_chart(worker: Any, symbol: str, order_type: str, entry: float | None, stop: float, specs: tuple[dict[str, Any], ...], risk_pct: float) -> dict[str, Any] | None:\n    """Place on the chart\'s MetaTrader link. Starting a second link is what drops the first."""\n    send = getattr(worker, "place_order", None)\n    if not callable(send):\n        return None\n    target = 0.0\n    for spec in specs:\n        try:\n            target = float(spec.get("value") or 0)\n        except (TypeError, ValueError, AttributeError):\n            continue\n        if target > 0:\n            break\n    return send({\n        "symbol": symbol,\n        "order_type": order_type,\n        "entry": entry,\n        "stop": float(stop),\n        "target": target,\n        "risk_pct": float(risk_pct),\n    })\n\n\n'


NEW_SEND = 'def _send_on_connected_terminal(worker: MT5ReadWorker, request: dict[str, Any]) -> dict[str, Any]:\n    """Send on the terminal that already has the prices. A second link is refused by MetaTrader."""\n    mt5 = worker._ready()\n    symbol = str(request.get("symbol") or "")\n    info = mt5.symbol_info(symbol) if symbol else None\n    if symbol and info is None:\n        raise RuntimeError(symbol + " is not on this terminal.")\n    if symbol:\n        try:\n            mt5.symbol_select(symbol, True)\n        except Exception:\n            pass\n        digits = int(getattr(info, "digits", 2) or 2)\n        point = float(getattr(info, "point", 0) or 0)\n        for key in ("price", "sl", "tp"):\n            if request.get(key) not in {None, ""}:\n                request[key] = round(float(request[key]), digits)\n        if float(request.get("tp") or 0) <= 0:\n            request.pop("tp", None)\n        if float(request.get("sl") or 0) <= 0:\n            request.pop("sl", None)\n        tick = mt5.symbol_info_tick(symbol)\n        if tick is not None and point > 0 and "deviation" in request:\n            spread = abs(float(getattr(tick, "ask", 0) or 0) - float(getattr(tick, "bid", 0) or 0))\n            request["deviation"] = max(int(request.get("deviation") or 0), int(spread / point * 3), 100)\n    invalid_fill = int(getattr(mt5, "TRADE_RETCODE_INVALID_FILL", 10030))\n    invalid_request = int(getattr(mt5, "TRADE_RETCODE_INVALID", 10013))\n    done = {\n        int(getattr(mt5, "TRADE_RETCODE_DONE", 10009)),\n        int(getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010)),\n        int(getattr(mt5, "TRADE_RETCODE_PLACED", 10008)),\n    }\n    deal = int(request.get("action") or 0) == int(getattr(mt5, "TRADE_ACTION_DEAL", 1))\n    modes: list[int | None] = [None]\n    if deal:\n        fok = int(getattr(mt5, "ORDER_FILLING_FOK", 0))\n        ioc = int(getattr(mt5, "ORDER_FILLING_IOC", 1))\n        ret = int(getattr(mt5, "ORDER_FILLING_RETURN", 2))\n        flags = int(getattr(info, "filling_mode", 0) or 0) if info is not None else 0\n        execution = int(getattr(info, "trade_exemode", -1) or -1) if info is not None else -1\n        market = int(getattr(mt5, "SYMBOL_TRADE_EXECUTION_MARKET", -99991))\n        if execution == market:\n            modes = []\n            if flags & int(getattr(mt5, "SYMBOL_FILLING_IOC", 2)):\n                modes.append(ioc)\n            if flags & int(getattr(mt5, "SYMBOL_FILLING_FOK", 1)):\n                modes.append(fok)\n            modes.extend([ioc, fok])\n        else:\n            modes = [ret, ioc, fok]\n        unique: list[int | None] = []\n        for mode in modes:\n            if mode not in unique:\n                unique.append(mode)\n        modes = unique or [ioc, fok, ret]\n    last = None\n    for mode in modes:\n        trial = dict(request)\n        if mode is not None:\n            trial["type_filling"] = int(mode)\n        last = mt5.order_send(trial)\n        if last is None:\n            continue\n        code = int(getattr(last, "retcode", -1))\n        if code in done or code not in {invalid_fill, invalid_request}:\n            break\n    if last is None:\n        raise RuntimeError("The broker did not answer. " + str(mt5.last_error()))\n    return {\n        "retcode": int(getattr(last, "retcode", -1)),\n        "comment": str(getattr(last, "comment", "") or ""),\n        "order": int(getattr(last, "order", 0) or 0),\n        "deal": int(getattr(last, "deal", 0) or 0),\n        "volume": float(getattr(last, "volume", 0) or request.get("volume") or 0),\n    }\n\n\n'

def _fix_buy_side() -> None:
    page = Path("src") / "zeus3" / "v19" / "signals_page.py"
    if not page.is_file():
        print("No page to correct the buy side.", flush=True)
        return
    text = page.read_text(encoding="utf-8")
    swaps = (
        ('buy = int(getattr(pos, "type", 1) or 1) == 0', 'buy = int(getattr(pos, "type", 1)) == 0'),
        ('buy = int(getattr(pos, "type_code", 1) or 1) == 0', 'buy = int(getattr(pos, "type_code", 1)) == 0'),
    )
    changed = False
    for bad, good in swaps:
        if bad in text:
            text = text.replace(bad, good)
            changed = True
    if not changed:
        print("A buy is already read as a buy.", flush=True)
        return
    page.write_text(text, encoding="utf-8")
    print("A bitcoin buy is no longer treated as a sell.", flush=True)


def _accept_private_flag() -> None:
    path = Path("src") / "zeus3" / "chart" / "runtime.py"
    if not path.is_file():
        print("No order file for the private flag.", flush=True)
        return
    text = path.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    start = text.find("    def execute_owner_order_clean(")
    if start < 0:
        print("Could not find the private order function.", flush=True)
        return
    end = text.find(newline + "    def ", start + 10)
    if end < 0:
        end = len(text)
    body = text[start:end]
    changed = False
    if "private_account" not in body:
        signed = "        owner_note: str = \"\"," + newline
        bare = "        owner_note: str = \"\"" + newline
        if signed in body:
            body = body.replace(
                signed,
                signed + "        private_account: bool = False," + newline,
                1,
            )
            changed = True
        elif bare in body:
            body = body.replace(
                bare,
                "        owner_note: str = \"\"," + newline + "        private_account: bool = False," + newline,
                1,
            )
            changed = True
        else:
            print("Could not add the private flag.", flush=True)
            return
    anchor = "        controls = self._owner_manual_controls_snapshot()" + newline
    if "if private_account:" not in body and anchor in body:
        body = body.replace(
            anchor,
            anchor
            + "        if private_account:" + newline
            + "            controls = dict(controls)" + newline
            + "            asked = float(requested_risk_pct or 0.0)" + newline
            + "            single = max(float(controls[\"max_single_trade_risk_pct\"]), asked)" + newline
            + "            controls[\"max_single_trade_risk_pct\"] = single" + newline
            + "            controls[\"max_total_open_unprotected_risk_pct\"] = max(" + newline
            + "                float(controls[\"max_total_open_unprotected_risk_pct\"])," + newline
            + "                single * 9.0," + newline
            + "            )" + newline
            + "            controls[\"max_daily_loss_pct\"] = None" + newline
            + "            controls[\"daily_profit_stop_pct\"] = None" + newline
            + "            controls[\"max_account_drawdown_pct\"] = None" + newline
            + "            controls[\"private_account\"] = True" + newline,
            1,
        )
        changed = True
    if not changed:
        print("The private book can already send.", flush=True)
        return
    path.write_bytes((text[:start] + body + text[end:]).encode("utf-8"))
    print("The private book can send on the personal account.", flush=True)


def _wire_live_terminal() -> None:
    """Orders use the MetaTrader link that already feeds the chart."""
    root = Path("src") / "zeus3"
    worker_path = root / "broker" / "worker_process.py"
    if not worker_path.is_file():
        print("No chart worker file.", flush=True)
    else:
        text = worker_path.read_text(encoding="utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        helpers = HELPERS.replace("\n", newline)
        methods = METHODS.replace("\n", newline)
        if "_send_on_connected_terminal" not in text:
            old = "    raise ValueError(f\"unsupported read-worker operation: {op}\")" + newline
            new = (
                "    if op == \"order_send\":" + newline
                + "        return _send_on_connected_terminal(worker, dict(payload.get(\"request\") or {}))" + newline
                + "    if op == \"place_order\":" + newline
                + "        return _place_on_connected_terminal(worker, payload)" + newline
                + old
            )
            close = "    def close(self) -> None:" + newline + "        with self._lock:" + newline
            marker = "def _worker_main("
            if old not in text or close not in text or marker not in text:
                print("Could not find the chart worker. 10% stays blocked.", flush=True)
            else:
                text = text.replace(old, new, 1).replace(marker, helpers + marker, 1).replace(close, methods + close, 1)
                worker_path.write_bytes(text.encode("utf-8"))
                print("Orders now use the chart's MetaTrader link.", flush=True)
        else:
            if "SYMBOL_FILLING_IOC" not in text:
                start = text.find("def _send_on_connected_terminal")
                end = text.find("def _place_on_connected_terminal")
                if start < 0 or end <= start:
                    print("Could not update the fill type.", flush=True)
                else:
                    text = text[:start] + NEW_SEND.replace("\n", newline) + text[end:]
                    worker_path.write_bytes(text.encode("utf-8"))
                    print("The fill type now matches the symbol.", flush=True)
            else:
                print("The chart link already sends orders.", flush=True)

    page = root / "v19" / "signals_page.py"
    if page.is_file():
        text = page.read_text(encoding="utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        if "def _chart_ticket" not in text:
            old = "    if live is not None:" + newline + "        return live" + newline + "    name = str(action or \"\").upper()" + newline
            new = (
                "    if live is not None:" + newline
                + "        return live" + newline
                + "    charted = _chart_ticket(host, ticket, action, partial, stop, targets)" + newline
                + "    if charted is not None:" + newline
                + "        return charted" + newline
                + "    name = str(action or \"\").upper()" + newline
            )
            ticket = "def _ticket_by_volume("
            chart = CHART_FN.replace("\n", newline)
            if old not in text or ticket not in text:
                print("Could not find the 10% button path.", flush=True)
            else:
                text = text.replace(ticket, chart + ticket, 1).replace(old, new, 1)
                page.write_bytes(text.encode("utf-8"))
                print("The 10% button uses the chart's MetaTrader link.", flush=True)
        else:
            print("The 10% button already uses the chart link.", flush=True)

    runtime = root / "chart" / "runtime.py"
    if not runtime.is_file():
        print("No order file for a new trade.", flush=True)
        return
    text = runtime.read_text(encoding="utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    if "def _place_with_chart" not in text and "class ChartHostRuntime:" in text:
        text = text.replace("class ChartHostRuntime:", PLACE_FN.replace("\n", newline) + "class ChartHostRuntime:", 1)
    old_call = (
        "        bridge = self._ensure_owner_manual_clean_bridge()" + newline
        + "        bridge_ready = monotonic()" + newline
        + "        result = bridge.execute(" + newline
    )
    new_call = (
        "        chart_placed = _place_with_chart(self.worker, str(mapping.broker_symbol), raw_type, requested_entry, stop_f, specs, risk_pct)" + newline
        + "        bridge_ready = monotonic()" + newline
        + "        if chart_placed is not None:" + newline
        + "            result = chart_placed" + newline
        + "        else:" + newline
        + "            bridge = self._ensure_owner_manual_clean_bridge()" + newline
        + "            result = bridge.execute(" + newline
    )
    if old_call in text:
        text = text.replace(old_call, new_call, 1)
        runtime.write_bytes(text.encode("utf-8"))
        print("A new order uses the chart's MetaTrader link.", flush=True)
    elif "chart_placed = _place_with_chart" in text:
        if "def _place_with_chart" not in runtime.read_text(encoding="utf-8"):
            runtime.write_bytes(text.encode("utf-8"))
        print("A new order already uses the chart link.", flush=True)
    else:
        print("Could not find the new-order path.", flush=True)


_accept_private_flag()
_fix_buy_side()
_wire_live_terminal()
