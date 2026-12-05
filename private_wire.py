from pathlib import Path

root = Path(".")
web = root / "src" / "zeus3" / "v19" / "web.py"
text = web.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in text else "\n"
if "def private_page" not in text:
    method = (
        "    async def private_page(self, request: web.Request) -> web.Response:" + nl
        + "        from zeus3.v19.private_book import render_page" + nl
        + "        return web.Response(text=render_page(), content_type='text/html')" + nl + nl
        + "    async def private_state(self, request: web.Request) -> web.Response:" + nl
        + "        from zeus3.v19.private_book import private_state" + nl
        + "        return await private_state(self, request)" + nl + nl
        + "    async def private_save(self, request: web.Request) -> web.Response:" + nl
        + "        from zeus3.v19.private_book import private_save" + nl
        + "        return await private_save(self, request)" + nl + nl
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        raise SystemExit("Could not add the private page.")
    text = text.replace(marker, method + marker, 1)
    print("Private handler added.", flush=True)
if 'add_get("/v19/private"' not in text:
    old = 'app.router.add_get("/v19/signals", self.signals_page)'
    if old not in text:
        raise SystemExit("Could not find the signals route.")
    text = text.replace(
        old,
        old + nl + '        app.router.add_get("/v19/private", self.private_page)'
        + nl + '        app.router.add_get("/api/v19/private", self.private_state)'
        + nl + '        app.router.add_post("/api/v19/private", self.private_save)',
        1,
    )
    print("Private route added.", flush=True)
web.write_bytes(text.encode("utf-8"))
shell = root / "src" / "zeus3" / "v19" / "shell.py"
nav = shell.read_text(encoding="utf-8")
if "/v19/private" not in nav and '("SIGNALS", "/v19/signals"),' in nav:
    snl = "\r\n" if "\r\n" in nav else "\n"
    nav = nav.replace(
        '("SIGNALS", "/v19/signals"),',
        '("SIGNALS", "/v19/signals"),' + snl + '    ("PRIVATE", "/v19/private"),',
        1,
    )
    shell.write_bytes(nav.encode("utf-8"))
    print("Private tab added.", flush=True)
order_path = root / "src" / "zeus3" / "chart" / "runtime.py"
if order_path.exists():
    order = order_path.read_text(encoding="utf-8")
    onl = "\r\n" if "\r\n" in order else "\n"
    if "private_account" not in order:
        old_sig = (
            '        owner_note: str = "",' + onl
            + "    ) -> dict[str, Any]:" + onl
            + '        """V1.9 quick-ticket manual path; isolated from legacy execution layers."""'
        )
        new_sig = (
            '        owner_note: str = "",' + onl
            + "        private_account: bool = False," + onl
            + "    ) -> dict[str, Any]:" + onl
            + '        """V1.9 quick-ticket manual path; isolated from legacy execution layers."""'
        )
        old_controls = "        controls = self._owner_manual_controls_snapshot()" + onl + "        risk_pct = ("
        new_controls = (
            "        controls = self._owner_manual_controls_snapshot()" + onl
            + "        if private_account:" + onl
            + "            controls = dict(controls)" + onl
            + "            asked = float(requested_risk_pct or 0.0)" + onl
            + '            single = max(float(controls["max_single_trade_risk_pct"]), asked)' + onl
            + '            controls["max_single_trade_risk_pct"] = single' + onl
            + '            controls["max_total_open_unprotected_risk_pct"] = max(' + onl
            + '                float(controls["max_total_open_unprotected_risk_pct"]),' + onl
            + "                single * 9.0," + onl
            + "            )" + onl
            + '            controls["max_daily_loss_pct"] = None' + onl
            + '            controls["daily_profit_stop_pct"] = None' + onl
            + '            controls["max_account_drawdown_pct"] = None' + onl
            + '            controls["private_account"] = True' + onl
            + "        risk_pct = ("
        )
        if old_sig in order and old_controls in order:
            order = order.replace(old_sig, new_sig, 1).replace(old_controls, new_controls, 1)
            order_path.write_bytes(order.encode("utf-8"))
            print("Private account can send its own risk.", flush=True)
        else:
            print("Could not allow the private account risk. The page will still open.", flush=True)
    else:
        flag = '            controls["private_account"] = True'
        if flag not in order:
            needle = '            controls["max_account_drawdown_pct"] = None'
            if needle in order:
                order = order.replace(needle, needle + onl + flag, 1)
                order_path.write_bytes(order.encode("utf-8"))
                print("Private orders are marked so a stop chase is refused.", flush=True)
            else:
                print("Could not mark private orders. The page will still open.", flush=True)
        else:
            print("Private account risk is already allowed.", flush=True)
executor = root / "src" / "zeus2" / "execution" / "owner_manual_executor.py"
if executor.exists():
    body = executor.read_text(encoding="utf-8")
    enl = "\r\n" if "\r\n" in body else "\n"
    if "PRIVATE_WILL_NOT_CHASE" not in body:
        found = (
            "        order_type, entry = self._resolved_order_type(" + enl
            + "            side=side," + enl
            + "            requested_market=requested_market," + enl
            + "            requested_entry=requested_entry," + enl
            + "            bid=bid," + enl
            + "            ask=ask," + enl
            + "        )"
        )
        guard = (
            found + enl
            + "        if bool(controls.get(\"private_account\")) and order_type in {OrderType.BUY_STOP, OrderType.SELL_STOP}:" + enl
            + "            raise ValueError(\"PRIVATE_WILL_NOT_CHASE\")"
        )
        if found in body:
            executor.write_bytes(body.replace(found, guard, 1).encode("utf-8"))
            print("A private order will not chase with a stop.", flush=True)
        else:
            print("Could not block a private stop chase. The page will still open.", flush=True)
auto = root / "src" / "zeus3" / "v19" / "signals_page.py"
if auto.exists():
    body = auto.read_text(encoding="utf-8")
    anl = "\r\n" if "\r\n" in body else "\n"
    if "challenge_block(host)" not in body:
        needle = "def _auto_pass(host: Any, cfg: dict[str, Any]) -> None:" + anl + "    account = _account(host)"
        guard = (
            "def _auto_pass(host: Any, cfg: dict[str, Any]) -> None:" + anl
            + "    from zeus3.v19.private_book import challenge_block" + anl
            + "    _challenge_blocked = challenge_block(host)" + anl
            + "    if _challenge_blocked:" + anl
            + "        _auto_say(cfg, _challenge_blocked)" + anl
            + "        return" + anl
            + "    account = _account(host)"
        )
        if needle in body:
            auto.write_bytes(body.replace(needle, guard, 1).encode("utf-8"))
            print("Challenge auto will not send on the private login.", flush=True)
        else:
            print("Could not separate the challenge auto. The private page will still open.", flush=True)
print("Private wire done.", flush=True)
