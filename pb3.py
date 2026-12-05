    risk = float(cfg.get("risk_pct") or 0)
    if risk <= 0:
        say(cfg, "Risk is not set.")
        return
    symbols = [name for name in (cfg.get("symbols") or []) if name in SPECS]
    if not symbols:
        say(cfg, "No symbol is selected.")
        return
    outside = bool(cfg.get("hours")) and not in_hours()
    if outside:
        say(cfg, "Outside 6pm to 3am New Zealand. Gold waits. Bitcoin does not.")
    for symbol in symbols:
        if outside and clock_applies(symbol):
            from zeus3.v19.signals_page import _positions

            _protect(host, cfg, symbol, _positions(host, symbol))
            continue
        _one(host, cfg, symbol, risk)


def _loop() -> None:
    import time

    while True:
        host = _HOST
        cfg = load_config()
        if host is not None and cfg.get("armed"):
            with _GUARD:
                fresh = load_config()
                if fresh.get("armed"):
                    try:
                        _pass(host, fresh)
                    except Exception as exc:
                        say(fresh, "Stopped this pass. " + str(exc))
                    store_config(fresh)
        time.sleep(20)


def view(host: Any) -> dict[str, Any]:
    from zeus3.v19.signals_page import _account, _positions

    cfg = load_config()
    account = _account(host) if host is not None else {}
    balance = float(account.get("balance") or 0)
    risk = float(cfg.get("risk_pct") or 0)
    positions = []
    if host is not None:
        for symbol in cfg["symbols"]:
            for row in _positions(host, symbol):
                row["name"] = SPECS[symbol][0]
                positions.append(row)
    return {
        "ok": True,
        "armed": cfg["armed"],
        "risk_pct": risk,
        "max_open": cfg["max_open"],
        "symbols": cfg["symbols"],
        "choices": [{"symbol": key, "label": spec[0]} for key, spec in SPECS.items()],
        "hours": cfg["hours"],
        "session_open": in_hours(),
        "account": account,
        "one_loss": balance * risk / 100.0 if balance and risk else 0,
        "positions": positions,
        "can_add": may_add(positions, int(cfg["max_open"]) * max(1, len(cfg["symbols"]))),
        "log": list(cfg.get("log") or [])[-12:],
    }


def render_page() -> str:
    return r"""<!doctype html><html><head><meta charset="utf-8"><title>ZEUS Private</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:14px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}
h1{font-size:16px;margin:0;letter-spacing:.08em}
main{display:grid;grid-template-columns:380px 1fr;gap:12px;padding:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;margin-bottom:12px}
label{display:block;color:var(--muted);font-size:12px;margin:10px 0 4px}
input,button{background:#10202e;color:var(--text);border:1px solid #34506a;border-radius:6px;padding:8px 10px;font-weight:700}
button.on{border-color:var(--good);color:var(--good)}
.pair{display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-top:1px solid #1a2c3c}
.risks{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.risks button{font-size:12px}
.muted{color:var(--muted)} .good{color:var(--good)}
#log{font:12px Consolas,monospace;white-space:pre-wrap}
table{width:100%;border-collapse:collapse;font:12px Consolas,monospace}
td{padding:6px;border-top:1px solid #1a2c3c}
</style></head><body>
<header>
  <a href="/v19/chart">CHART</a>
  <a href="/v19/signals">SIGNALS</a>
  <a href="/v19/auto">AUTO</a>
  <a href="/v19/ftmo">FTMO</a>
  <h1>PRIVATE</h1><span class="muted" id="arm">OFF</span>
</header>
<main>
  <section>
    <div class="card">
      <button id="armbtn" onclick="arm()">PRIVATE OFF</button>
      <p class="muted">Your own account. This page does not use the FTMO daily limit, the 10% floor, or the four-day rule. Off sends nothing. It trades the MetaTrader account that is logged in on this machine. On a VPS, that machine is the VPS.</p>
      <p class="muted">A responsive row, or an unfinished revisit. The entry is a limit at the signal price, so a worse fill cannot increase the risk. If that row is no longer valid, the limit is cancelled. It is not chased with a stop or a market order. The target is 90% of the first target. Another lot is allowed only after the open one is protected. Gold protects at $2 and will not take a stop under $2. Bitcoin protects at $20 and will not take a stop under $20.</p>
      <label>SYMBOLS</label>
      <div id="pairs"></div>
      <label><input id="hours" type="checkbox" checked> 6pm to 3am New Zealand. Gold only. Bitcoin is not on this clock.</label>
      <label>RISK, PERCENT OF THIS ACCOUNT</label>
      <input id="risk" value="1">
      <div class="risks">
        <button type="button" onclick="setRisk(0.5)">0.5%</button>
        <button type="button" onclick="setRisk(1)">1%</button>
        <button type="button" onclick="setRisk(2)">2%</button>
        <button type="button" onclick="setRisk(3)">3%</button>
        <button type="button" onclick="setRisk(5)">5%</button>
        <button type="button" onclick="setRisk(7)">7%</button>
      </div>
      <label>MAX OPEN LOTS, PER SYMBOL</label>
      <input id="max" value="7">
      <button onclick="save()">SAVE</button>
      <div class="muted" id="money"></div>
    </div>
  </section>
  <section>
    <div class="card">
      <div class="muted">OPEN</div>
      <table id="open"></table>
    </div>
    <div class="card">
      <div class="muted">WHAT PRIVATE DID</div>
      <div id="log">Quiet.</div>
    </div>
  </section>
</main>
<script>
let state=null;
function money(n){return n==null?"—":Number(n).toLocaleString(undefined,{maximumFractionDigits:0})}
function setRisk(n){document.getElementById("risk").value=n}
async function refresh(){
  const r=await fetch("/api/v19/private");
  state=await r.json();
  document.getElementById("arm").textContent=state.armed?"ON":"OFF";
  document.getElementById("arm").className=state.armed?"good":"muted";
  const btn=document.getElementById("armbtn");
  btn.textContent=state.armed?"PRIVATE ON":"PRIVATE OFF";
  btn.className=state.armed?"on":"";
  if(!document.getElementById("pairs").childElementCount){
    document.getElementById("pairs").innerHTML=(state.choices||[]).map(p=>`<div class="pair"><b>${p.label}</b><input type="checkbox" data-symbol="${p.symbol}" ${state.symbols.includes(p.symbol)?"checked":""}></div>`).join("");
  }
  if(document.activeElement!==document.getElementById("risk") && document.activeElement!==document.getElementById("max")){
    document.getElementById("risk").value=state.risk_pct;
    document.getElementById("max").value=state.max_open;
    document.getElementById("hours").checked=!!state.hours;
  }
  const acct=state.account||{};
  const clock=state.hours?(state.session_open?"Gold is inside 6pm to 3am. Bitcoin is not on this clock.":"Gold is waiting until 6pm. Bitcoin is not on this clock."):"Clock off. Every ticked symbol trades when its market is open.";
  document.getElementById("money").textContent="Balance "+money(acct.balance)+" · one loss "+money(state.one_loss)+" · "+clock;
  const rows=state.positions||[];
  document.getElementById("open").innerHTML=rows.length?rows.map(p=>`<tr><td>${p.name||p.symbol}</td><td>${p.side}</td><td>${p.volume}</td><td>${p.protected?"AT ENTRY":"OPEN RISK"}</td><td>${money(p.profit)}</td></tr>`).join(""):"<tr><td class='muted'>Nothing open on the selected symbols.</td></tr>";
  document.getElementById("log").textContent=(state.log||[]).join("\n")||"Quiet.";
}
async function save(armed){
  const symbols=[...document.querySelectorAll("[data-symbol]:checked")].map(x=>x.dataset.symbol);
  const body={
    armed: armed==null?!!(state&&state.armed):armed,
    symbols,
    hours: document.getElementById("hours").checked,
    risk_pct: Number(document.getElementById("risk").value),
    max_open: Number(document.getElementById("max").value)
  };
  const r=await fetch("/api/v19/private",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  state=await r.json();
  await refresh();
}
function arm(){save(!(state&&state.armed))}
refresh();
setInterval(refresh, 3000);
</script></body></html>"""


async def private_state(host: Any, request: Any) -> Any:
    from aiohttp import web

    _ensure(host)
    return web.json_response(view(host))


async def private_save(host: Any, request: Any) -> Any:
    from aiohttp import web

    _ensure(host)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "message": "bad json"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "message": "bad json"}, status=400)
    with _GUARD:
        cfg = load_config()
        cfg["armed"] = bool(body.get("armed"))
        cfg["symbols"] = [str(name).upper() for name in (body.get("symbols") or []) if str(name).upper() in SPECS]
        cfg["hours"] = bool(body.get("hours"))
        if not cfg["symbols"]:
            return web.json_response({"ok": False, "message": "pick a symbol"}, status=400)
        try:
            cfg["risk_pct"] = float(body.get("risk_pct") or 0)
            cfg["max_open"] = max(1, int(body.get("max_open") or 2))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "message": "risk must be a number"}, status=400)
        if cfg["risk_pct"] < 0:
            return web.json_response({"ok": False, "message": "risk must be a number"}, status=400)
        say(cfg, "Saved. Private is " + ("on." if cfg["armed"] else "off."))
        store_config(cfg)
    return web.json_response(view(host))
