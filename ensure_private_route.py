"""Make sure the private page has a route. Safe to run twice."""
from pathlib import Path
import sys

path = Path(sys.argv[1] if len(sys.argv) > 1 else "web.py")
text = path.read_text(encoding="utf-8")
if 'add_get("/v19/private"' in text or "add_get('/v19/private'" in text:
    print("Private route is already there.")
    raise SystemExit(0)
nl = "\r\n" if "\r\n" in text else "\n"
methods = (
    "    async def private_page(self, request: web.Request) -> web.Response:" + nl
    + "        from zeus3.v19.private_book import render_page" + nl
    + nl
    + "        return web.Response(text=render_page(), content_type=\"text/html\")" + nl
    + nl
    + "    async def private_state(self, request: web.Request) -> web.Response:" + nl
    + "        from zeus3.v19.private_book import private_state" + nl
    + nl
    + "        return await private_state(self, request)" + nl
    + nl
    + "    async def private_save(self, request: web.Request) -> web.Response:" + nl
    + "        from zeus3.v19.private_book import private_save" + nl
    + nl
    + "        return await private_save(self, request)" + nl
    + nl
)
anchor = "    def application(self) -> web.Application:" + nl
routes = (
    '        app.router.add_get("/v19/signals", self.signals_page)' + nl
    + '        app.router.add_get("/v19/private", self.private_page)' + nl
    + '        app.router.add_get("/api/v19/private", self.private_state)' + nl
    + '        app.router.add_post("/api/v19/private", self.private_save)' + nl
)
signal_route = '        app.router.add_get("/v19/signals", self.signals_page)' + nl
if anchor not in text or signal_route not in text:
    print("Could not find the page list. Private was not added.")
    raise SystemExit(1)
text = text.replace(anchor, methods + anchor, 1)
text = text.replace(signal_route, routes, 1)
path.write_text(text, encoding="utf-8")
print("Private route added.")
