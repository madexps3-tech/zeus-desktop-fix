def _pass(host: Any, cfg: dict[str, Any]) -> None:
    route, link, bound = _book(host, cfg)
    if route == "block" or link is None:
        say(cfg, private_block(cfg, bound))
        return
    try:
        account = link.account()
    except Exception as exc:
        say(cfg, "The personal terminal did not answer. " + str(exc))
        return
    if route == "side":
        if not _same_pin(cfg.get("private_login"), account):
            say(cfg, "The personal terminal login changed. Nothing sent.")
            return
    balance = float(account.get("balance") or 0)
    if balance <= 0:
        say(cfg, "No broker balance yet.")
        return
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
            _protect(link, cfg, symbol, link.positions(symbol))
            continue
        _one(host, link, cfg, symbol, risk)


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
    cfg = load_config()
    route, link, bound = _book(host, cfg)
    account = dict(bound)
    route_error = ""
    if link is not None and route == "side":
        try:
            account = link.account()
        except Exception as exc:
            route_error = str(exc)
            pin = cfg.get("private_login") or {}
            account = {
                "login": pin.get("login"),
                "server": pin.get("server"),
                "balance": None,
                "folder": pin.get("folder"),
                "terminal_path": pin.get("terminal_path"),
            }
    balance = float(account.get("balance") or 0)
    risk = float(cfg.get("risk_pct") or 0)
    positions = []
    if link is not None:
        try:
            for symbol in cfg["symbols"]:
                for row in link.positions(symbol):
                    row["name"] = SPECS[symbol][0]
                    positions.append(row)
        except Exception as exc:
            route_error = route_error or str(exc)
    challenge = challenge_decision(cfg, bound)
    return {
        "ok": True,
        "armed": cfg["armed"],
        "risk_pct": risk,
        "max_open": cfg["max_open"],
        "symbols": cfg["symbols"],
        "choices": [{"symbol": key, "label": spec[0]} for key, spec in SPECS.items()],
        "hours": cfg["hours"],
        "vps": cfg["vps"],
        "sierra": [sierra_status(symbol) for symbol in cfg["symbols"]],
        "session_open": in_hours(),
        "account": account,
        "attached": bound,
        "route": route,
        "route_error": route_error,
        "challenge_risk": _challenge_risk(),
        "challenge_clear": challenge is None and bool(cfg.get("challenge_login")),
        "private_login": cfg.get("private_login"),
        "challenge_login": cfg.get("challenge_login"),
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
      <button id="vpsbtn" onclick="toggleVps()">VPS OFF</button>
      <p class="muted" id="sierra">VPS is off. Turn it on only on the computer that stays on with Sierra.</p>
      <p class="muted">Both can run. Leave this window on the challenge login. The private book connects to the personal terminal itself and uses the percent below. The challenge auto uses the risk on the AUTO page. Those two risks are not shared. Private does not use the FTMO daily limit, the 10% floor, or the four-day rule. Off sends nothing.</p>
      <p class="muted">A responsive row, or an unfinished revisit. A limit is used while the signal price is still there. If price is already better, it is a market order sized from that price, so the percent risk does not grow. A stop order is refused. If that row is no longer valid, a resting limit is cancelled. The target is 90% of the first target. Another lot is allowed only after the open one is protected. Gold protects at $2 and will not take a stop under $2. Bitcoin protects at $20 and will not take a stop under $20.</p>
      <label>TERMINALS</label>
      <div id="terms" class="muted">Looking for MetaTrader.</div>
      <label>SYMBOLS</label>
      <div id="pairs"></div>
      <label><input id="hours" type="checkbox" checked> 6pm to 3am New Zealand. Gold and the other symbols wait. Bitcoin does not.</label>
      <input id="vps" type="checkbox" hidden>
      <label>RISK, PERCENT OF THE PERSONAL ACCOUNT</label>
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
function folderOf(path){const bits=String(path||"").replaceAll("\\","/").split("/").filter(Boolean);return bits.length>1?bits[bits.length-2]:(bits[0]||"")}
function sameLogin(a,b){return !!(a&&b&&String(a.login)===String(b.login)&&String(a.server||"")===String(b.server||""))}
function formBody(armed){
  return {
    armed: armed==null?!!(state&&state.armed):armed,
    symbols:[...document.querySelectorAll("[data-symbol]:checked")].map(x=>x.dataset.symbol),
    hours: document.getElementById("hours").checked,
    vps: document.getElementById("vps").checked,
    risk_pct: Number(document.getElementById("risk").value),
    max_open: Number(document.getElementById("max").value)
  };
}
function job(row){
  const pin=state&&state.private_login, chal=state&&state.challenge_login, who={login:row.login,server:row.server};
  if(row.current_runtime&&sameLogin(who,chal)) return "IN USE · CHALLENGE AUTO";
  if(row.current_runtime&&sameLogin(who,pin)) return "IN USE · PRIVATE BOOK";
  if(!row.current_runtime&&sameLogin(who,pin)) return "PRIVATE BOOK · own connection";
  if(!row.current_runtime&&sameLogin(who,chal)) return "CHALLENGE PIN · use this login for the challenge auto";
  if(row.current_runtime) return "IN USE · not assigned";
  return "OPEN · not trading";
}
async function terminals(){
  const box=document.getElementById("terms");
  let rows=[];
  try{
    const r=await fetch("/api/v19/system/terminal-identities");
    const j=await r.json();
    rows=(j.terminal_identities||[]).filter(row=>row.probe_ok||row.current_runtime);
  }catch(e){ rows=[]; }
  const extra=rows.length>3?" More than three are open. Three are shown.":"";
  rows=rows.slice(0,3);
  if(!rows.length){box.textContent="No MetaTrader answered. Open one and log in."+extra;return}
  box.innerHTML=rows.map(row=>{
    const folder=folderOf(row.terminal_path);
    const who=(row.login||"—")+" @ "+(row.server||"—");
    const use=row.current_runtime?"":`<button type="button" data-use="${row.terminal_path||""}">USE THIS LOGIN</button>`;
    return `<div class="pair"><div><b>${who}</b><div class="muted">${folder} · ${job(row)} · ${money(row.balance)}</div></div><div>${use}<button type="button" data-role="private" data-login="${row.login||""}" data-server="${row.server||""}" data-path="${row.terminal_path||""}">PRIVATE</button> <button type="button" data-role="challenge" data-login="${row.login||""}" data-server="${row.server||""}" data-path="${row.terminal_path||""}">CHALLENGE</button></div></div>`;
  }).join("")+`<div class="muted">${extra}</div>`;
  box.querySelectorAll("[data-role]").forEach(btn=>btn.onclick=()=>assign(btn.dataset.role,btn));
  box.querySelectorAll("[data-use]").forEach(btn=>btn.onclick=()=>useLogin(btn.dataset.use));
}
async function assign(role, btn){
  const body=formBody(null);
  body.assign={role, login:Number(btn.dataset.login), server:btn.dataset.server, terminal_path:btn.dataset.path, folder:folderOf(btn.dataset.path)};
  const r=await fetch("/api/v19/private",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  state=await r.json();
  await refresh();
}
async function useLogin(path){
  if(!path) return;
  if(!confirm("Zeus will use this login and leave the other one until you switch back. Stops already at the broker stay there. Private still sends only on the personal login.")) return;
  const r=await fetch("/api/v19/system/switch-account",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({owner_approved:true,terminal_path:path})});
  const j=await r.json();
  if(j.ok===false){document.getElementById("terms").textContent=j.message||"The switch was refused.";return}
  await refresh();
}
async function refresh(){
  const r=await fetch("/api/v19/private");
  state=await r.json();
  document.getElementById("arm").textContent=state.armed?"ON":"OFF";
  document.getElementById("arm").className=state.armed?"good":"muted";
  const btn=document.getElementById("armbtn");
  btn.textContent=state.armed?"PRIVATE ON":"PRIVATE OFF";
  btn.className=state.armed?"on":"";
  const vps=document.getElementById("vpsbtn");
  vps.textContent=state.vps?"VPS ON":"VPS OFF";
  vps.className=state.vps?"on":"";
  const feed=(state.sierra||[]).map(row=>row.symbol+" "+(row.live?"live":"not writing")).join(" · ");
  document.getElementById("sierra").textContent=state.vps
    ?(feed?("This machine stays on. "+feed+". Private sends only while that file is live."):"This machine stays on. No Sierra file yet.")
    :"VPS is off. Turn it on only on the computer that stays on with Sierra. It does not rent a computer.";
  if(!document.getElementById("pairs").childElementCount){
    document.getElementById("pairs").innerHTML=(state.choices||[]).map(p=>`<div class="pair"><b>${p.label}</b><input type="checkbox" data-symbol="${p.symbol}" ${state.symbols.includes(p.symbol)?"checked":""}></div>`).join("");
  }
  if(document.activeElement!==document.getElementById("risk") && document.activeElement!==document.getElementById("max")){
    document.getElementById("risk").value=state.risk_pct;
    document.getElementById("max").value=state.max_open;
    document.getElementById("hours").checked=!!state.hours;
    document.getElementById("vps").checked=!!state.vps;
  }
  const acct=state.account||{};
  const clock=state.hours?(state.session_open?"Gold is inside 6pm to 3am. Bitcoin is not on this clock.":"Gold is waiting until 6pm. Bitcoin is not on this clock."):"Clock off. Every ticked symbol trades when its market is open.";
  const who=acct.login?acct.login+" @ "+(acct.server||""):"no personal login";
  const chal=state.challenge_risk||{};
  const chalText=chal.unit==="pct"?chal.risk+"% of the challenge account":"$"+money(chal.risk)+" on the challenge account, max $"+money(chal.max_risk);
  const both=!state.challenge_login?"Mark the FTMO login as Challenge if it should run beside this book.":(state.challenge_clear?"Challenge auto can run in this window. Private uses the other terminal.":"Use the challenge login in this window if you want both. Private will not send on it.");
  const err=state.route_error?(" "+state.route_error):"";
  document.getElementById("money").textContent=who+" · personal balance "+money(acct.balance)+" · one loss "+money(state.one_loss)+" · private risk "+state.risk_pct+"% · challenge risk "+chalText+" · "+both+err+" · "+clock;
  const rows=state.positions||[];
  document.getElementById("open").innerHTML=rows.length?rows.map(p=>`<tr><td>${p.name||p.symbol}</td><td>${p.side}</td><td>${p.volume}</td><td>${p.protected?"AT ENTRY":"OPEN RISK"}</td><td>${money(p.profit)}</td></tr>`).join(""):"<tr><td class='muted'>Nothing open on the selected symbols.</td></tr>";
  document.getElementById("log").textContent=(state.log||[]).join("\n")||"Quiet.";
  await terminals();
}
async function save(armed){
  const body=formBody(armed);
  const r=await fetch("/api/v19/private",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  state=await r.json();
  await refresh();
}
function arm(){save(!(state&&state.armed))}
function toggleVps(){
  document.getElementById("vps").checked=!(state&&state.vps);
  save(state&&state.armed);
}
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
        assign = body.get("assign")
        if isinstance(assign, dict):
            role = str(assign.get("role") or "")
            chosen = _pin(assign)
            if chosen is None or role not in {"private", "challenge", "off"}:
                return web.json_response({"ok": False, "message": "pick a logged-in terminal"}, status=400)
            if role == "private":
                cfg["private_login"] = chosen
                if _same_pin(cfg.get("challenge_login"), chosen):
                    cfg["challenge_login"] = None
                say(cfg, "Personal login is " + str(chosen["login"]) + ".")
            elif role == "challenge":
                cfg["challenge_login"] = chosen
                if _same_pin(cfg.get("private_login"), chosen):
                    cfg["private_login"] = None
                say(cfg, "Challenge login is " + str(chosen["login"]) + ". Private will not send there.")
            else:
                if _same_pin(cfg.get("private_login"), chosen):
                    cfg["private_login"] = None
                if _same_pin(cfg.get("challenge_login"), chosen):
                    cfg["challenge_login"] = None
                say(cfg, "Cleared " + str(chosen["login"]) + ".")
        cfg["armed"] = bool(body.get("armed"))
        if cfg["armed"] and not cfg.get("private_login"):
            cfg["armed"] = False
            say(cfg, "Pick the personal login before Private can turn on.")
        cfg["symbols"] = [str(name).upper() for name in (body.get("symbols") or []) if str(name).upper() in SPECS]
        cfg["hours"] = bool(body.get("hours"))
        was_vps = bool(cfg.get("vps"))
        cfg["vps"] = bool(body.get("vps"))
        if cfg["vps"] != was_vps:
            say(cfg, "VPS is " + ("on. Sierra must stay open on this machine." if cfg["vps"] else "off."))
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
