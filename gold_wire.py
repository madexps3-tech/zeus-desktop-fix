from pathlib import Path

root = Path(".")
web = root / "src" / "zeus3" / "v19" / "web.py"
text = web.read_text(encoding="utf-8")
nl = "\r\n" if "\r\n" in text else "\n"
if "def gold_page" not in text:
    method = (
        "    async def gold_page(self, request: web.Request) -> web.Response:" + nl
        + "        from zeus3.v19.gold_bot import render_page" + nl
        + "        return web.Response(text=render_page(), content_type='text/html')" + nl + nl
        + "    async def gold_state(self, request: web.Request) -> web.Response:" + nl
        + "        from zeus3.v19.gold_bot import gold_state" + nl
        + "        return await gold_state(self, request)" + nl + nl
        + "    async def gold_save(self, request: web.Request) -> web.Response:" + nl
        + "        from zeus3.v19.gold_bot import gold_save" + nl
        + "        return await gold_save(self, request)" + nl + nl
    )
    marker = "    def application(self) -> web.Application:"
    if marker not in text:
        raise SystemExit("Could not add the gold page.")
    text = text.replace(marker, method + marker, 1)
    print("Gold handler added.", flush=True)
if 'add_get("/v19/gold"' not in text and "add_get('/v19/gold'" not in text:
    old = 'app.router.add_get("/v19/private", self.private_page)'
    if old not in text:
        old = "app.router.add_get('/v19/private', self.private_page)"
    if old not in text:
        old = 'app.router.add_get("/v19/signals", self.signals_page)'
    if old not in text:
        raise SystemExit("Could not find a route to attach Gold.")
    text = text.replace(
        old,
        old + nl + '        app.router.add_get("/v19/gold", self.gold_page)'
        + nl + '        app.router.add_get("/api/v19/gold", self.gold_state)'
        + nl + '        app.router.add_post("/api/v19/gold", self.gold_save)',
        1,
    )
    print("Gold route added.", flush=True)
else:
    print("Gold route already present.", flush=True)
web.write_bytes(text.encode("utf-8"))
shell = root / "src" / "zeus3" / "v19" / "shell.py"
if shell.exists():
    nav = shell.read_text(encoding="utf-8")
    if "/v19/gold" not in nav:
        snl = "\r\n" if "\r\n" in nav else "\n"
        placed = False
        for needle in (
            '("Desk", "/v19/signals"),',
            '("SIGNALS", "/v19/signals"),',
            '("Signals", "/v19/signals"),',
        ):
            if needle in nav:
                nav = nav.replace(needle, needle + snl + '    ("Gold", "/v19/gold"),', 1)
                placed = True
                break
        if placed:
            shell.write_bytes(nav.encode("utf-8"))
            print("Gold tab added.", flush=True)
        else:
            print("Gold page is wired. The side tab was left as it was.", flush=True)
print("Gold wire done.", flush=True)
