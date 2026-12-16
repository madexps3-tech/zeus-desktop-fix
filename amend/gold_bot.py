"""Gold push and gold extreme, on two terminals. This page sends. The wall and the 60-second book do not."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_FILE = Path.cwd() / "gold_bot.json"
MAGIC = {"one": 22004023, "two": 22004024}
FLOOR = 2.0


def _blank(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "armed": False,
        "push": True,
        "extreme": False,
        "risk_unit": "usd",
        "risk": 50.0,
        "max_unit": "usd",
        "max_loss": 500.0,
        "start_balance": 0.0,
        "killed": False,
        "login": None,
        "server": "",
        "terminal_path": "",
        "folder": "",
        "pending": None,
        "equity": 0.0,
        "quiet_until": 0.0,
        "log": [],
    }


def load() -> dict[str, Any]:
    cfg = {"terminals": {"one": _blank("Terminal 1"), "two": _blank("Terminal 2")}}
    try:
        found = json.loads(_FILE.read_text(encoding="utf-8"))
    except Exception:
        return cfg
    if not isinstance(found, dict):
        return cfg
    saved = found.get("terminals") if isinstance(found.get("terminals"), dict) else {}
    for key, name in (("one", "Terminal 1"), ("two", "Terminal 2")):
        row = saved.get(key) if isinstance(saved.get(key), dict) else {}
        base = _blank(name)
        base.update(row)
        base["name"] = name
        cfg["terminals"][key] = base
    return cfg


def store(cfg: dict[str, Any]) -> None:
    _FILE.write_text(json.dumps(cfg), encoding="utf-8")


def say(term: dict[str, Any], text: str) -> bool:
    log = term.get("log")
    if not isinstance(log, list):
        log = []
        term["log"] = log
    if log and log[-1] == text:
        return False
    log.append(text)
    del log[:-30]
    return True


def note_error(text: str) -> None:
    with _LOCK:
        cfg = load()
        changed = False
        for term in cfg["terminals"].values():
            if say(term, "Gold pass stopped. " + text):
                changed = True
        if changed:
            store(cfg)


def floor_of(term: dict[str, Any]) -> float | None:
    start = float(term.get("start_balance") or 0)
    loss = float(term.get("max_loss") or 0)
    if start <= 0 or loss <= 0:
        return None
    if str(term.get("max_unit") or "usd") == "pct":
        return round(start - start * loss / 100.0, 2)
    return round(start - loss, 2)


def stake_of(term: dict[str, Any], equity: float) -> float:
    risk = float(term.get("risk") or 0)
    if risk <= 0:
        return 0.0
    if str(term.get("risk_unit") or "usd") == "pct":
        base = float(term.get("start_balance") or 0) or equity
        return base * risk / 100.0
    return risk


def _num(row: dict[str, Any], *names: str) -> float | None:
    for name in names:
        try:
            value = float(row.get(name))
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return None


def _target(side: str, entry: float, stop: float, multiple: float) -> float | None:
    risk = abs(entry - stop)
    if risk + 1e-9 < FLOOR:
        return None
    sign = 1.0 if side == "BUY" else -1.0
    return entry + sign * multiple * risk


def pass_all(host: Any) -> None:
    with _LOCK:
        cfg = load()
        changed = False
        for key, term in cfg["terminals"].items():
            if _one(host, key, term):
                changed = True
        if changed:
            store(cfg)


def _one(host: Any, key: str, term: dict[str, Any]) -> bool:
    dirty = False

    def note(text: str) -> None:
        nonlocal dirty
        if say(term, text):
            dirty = True

    if not term.get("armed") or term.get("killed"):
        return False
    pin = {
        "login": term.get("login"),
        "server": term.get("server") or "",
        "terminal_path": term.get("terminal_path") or "",
        "folder": term.get("folder") or "",
    }
    if not pin["terminal_path"] or not pin["login"] or not pin["server"]:
        note(term["name"] + " has no login. Nothing sent.")
        return dirty
    from zeus3.v19.private_book import _SideBook, _ticket

    link = _SideBook(pin)
    try:
        account = link.account()
        bid, ask = link.quote("XAUUSD")
    except Exception as exc:
        note(term["name"] + " did not answer. " + str(exc))
        return dirty
    equity = float(account.get("equity") or account.get("balance") or 0)
    if equity <= 0:
        note(term["name"] + " has no balance yet.")
        return dirty
    shown = round(equity, 2)
    if float(term.get("equity") or 0) != shown:
        term["equity"] = shown
        dirty = True
    if float(term.get("start_balance") or 0) <= 0:
        term["start_balance"] = round(equity, 2)
        dirty = True
    floor = floor_of(term)
    if floor is not None and equity <= floor:
        term["killed"] = True
        term["armed"] = False
        _cancel(link, term)
        note(term["name"] + " is at the loss floor " + format(floor, ".2f") + ". It is off until you reset.")
        return True
    magic = MAGIC[key]
    try:
        positions = [row for row in link.positions("XAUUSD") if int(row.get("magic") or 0) == magic]
    except Exception as exc:
        note(term["name"] + " could not read positions. " + str(exc))
        return dirty
    pending = term.get("pending") if isinstance(term.get("pending"), dict) else None
    if positions:
        term["quiet_until"] = 0
        broken = _inside_fill(positions)
        if broken:
            for row in broken:
                link.close_ticket(int(row.get("ticket") or 0), row)
            if pending:
                _cancel(link, term)
            note(term["name"] + " closed the fill. Under $1 was left to the stop. That is not a trade.")
            term["quiet_until"] = time.time() + 25
            return True
        if pending:
            _cancel(link, term)
            note(term["name"] + " has a trade open. The working limit was cancelled.")
            return True
        return dirty
    rows, failed = _rows(host, term)
    if failed:
        return True
    if pending:
        if not _limit_still(term, pending, bid, ask, rows):
            _cancel(link, term)
            note(term["name"] + " cancelled the extreme limit. Price left, or the swing changed.")
            pending = None
        else:
            alive = None
            try:
                alive = link.order_open(int(pending.get("ticket") or 0))
            except Exception:
                alive = None
            if alive is False:
                term["pending"] = None
                note(term["name"] + " the extreme limit is no longer working.")
                pending = None
            else:
                return dirty
    if time.time() < float(term.get("quiet_until") or 0):
        return dirty
    row = _choose(rows or [], term, bid, ask)
    if row is None:
        return dirty
    side = str(row.get("side") or "")
    stop = _num(row, "risk_stop", "stop")
    entry = _num(row, "entry", "limit_entry")
    if stop is None or entry is None or side not in {"BUY", "SELL"}:
        return dirty
    chart = str(row.get("chart") or "")
    market = chart == "PUSH"
    price = (ask if side == "BUY" else bid) if market else entry
    if not isinstance(price, (int, float)):
        return dirty
    if not market:
        if side == "BUY" and isinstance(ask, (int, float)) and float(entry) >= float(ask):
            note(term["name"] + " did not send the extreme. Price is already through the limit.")
            return True
        if side == "SELL" and isinstance(bid, (int, float)) and float(entry) <= float(bid):
            note(term["name"] + " did not send the extreme. Price is already through the limit.")
            return True
    multiple = 2.0 if market else 5.0
    target = _target(side, float(price), stop, multiple)
    if target is None:
        note(term["name"] + " did not send. The stop is inside $2.")
        return True
    amount = stake_of(term, equity)
    if amount <= 0:
        note(term["name"] + " has no risk set.")
        return True
    kind = ("MARKET_BUY" if side == "BUY" else "MARKET_SELL") if market else ("BUY_LIMIT" if side == "BUY" else "SELL_LIMIT")
    try:
        result = link.send(
            "XAUUSD",
            "XAUUSD",
            kind,
            None if market else entry,
            stop,
            target,
            amount / equity * 100.0,
            float(price),
            magic,
            force_market=market,
        )
    except Exception as exc:
        note(term["name"] + " was not sent. " + str(exc))
        return True
    blockers = [str(item) for item in ((result or {}).get("blockers") or []) if item] if isinstance(result, dict) else ["the broker did not answer"]
    if not isinstance(result, dict) or blockers or not result.get("submitted"):
        why = " · ".join(blockers) if blockers else "the broker did not accept"
        note(term["name"] + " was refused by the broker. " + why)
        return True
    ticket = _ticket(result)
    if market:
        term["quiet_until"] = time.time() + 25
    elif ticket:
        term["pending"] = {"ticket": ticket, "entry": entry, "side": side, "stop": stop}
    else:
        term["quiet_until"] = time.time() + 25
        note(term["name"] + " the limit was accepted but it has no ticket.")
    word = "MARKET" if market else "LIMIT"
    note(word + " " + term["name"] + " " + side + " " + chart + " at " + format(float(price), ".2f") + " risk $" + format(amount, ".2f"))
    return True


def _inside_fill(positions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A fill with under $1 left to the stop is the bad one. A normal $2 stop stays."""
    broken = []
    for row in positions:
        opened = _num(row, "price_open")
        held = _num(row, "stop_loss")
        if opened is None or held is None:
            continue
        if abs(opened - held) + 1e-9 < 1.0:
            broken.append(row)
    return broken


def _limit_still(term: dict[str, Any], pending: dict[str, Any], bid: float | None, ask: float | None, rows: list[dict[str, Any]] | None) -> bool:
    if not term.get("extreme"):
        return False
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)):
        return True
    mid = (float(bid) + float(ask)) / 2.0
    try:
        entry = float(pending.get("entry"))
    except (TypeError, ValueError):
        return False
    if abs(mid - entry) > FLOOR + 1e-9:
        return False
    if rows is None:
        return True
    side = str(pending.get("side") or "")
    current = None
    for row in rows:
        if str(row.get("chart") or "") != "EXTREME" or str(row.get("side") or "") != side:
            continue
        current = _num(row, "entry", "limit_entry")
        break
    if current is None:
        return False
    return abs(current - entry) <= 0.02


def _cancel(link: Any, term: dict[str, Any]) -> None:
    pending = term.get("pending") if isinstance(term.get("pending"), dict) else None
    term["pending"] = None
    if not pending:
        return
    try:
        link.cancel(int(pending.get("ticket") or 0))
    except Exception:
        pass


def _rows(host: Any, term: dict[str, Any]) -> tuple[list[dict[str, Any]] | None, bool]:
    from zeus3.v19.signals_page import _payload

    try:
        payload = _payload("XAUUSD", "M1", host, scan=True)
    except Exception as exc:
        say(term, "Gold could not be read. " + str(exc))
        return None, True
    rows = payload.get("rows") if isinstance(payload, dict) else None
    return (list(rows) if isinstance(rows, list) else []), False


def _choose(rows: list[dict[str, Any]], term: dict[str, Any], bid: float | None, ask: float | None) -> dict[str, Any] | None:
    if term.get("push"):
        for row in rows:
            if str(row.get("chart") or "") == "PUSH" and row.get("button") and row.get("side") in {"BUY", "SELL"}:
                return row
    return None


def _public(term: dict[str, Any]) -> dict[str, Any]:
    floor = floor_of(term)
    pending = term.get("pending") if isinstance(term.get("pending"), dict) else None
    return {
        "name": term.get("name"),
        "armed": bool(term.get("armed")),
        "push": bool(term.get("push")),
        "extreme": bool(term.get("extreme")),
        "risk_unit": "pct" if term.get("risk_unit") == "pct" else "usd",
        "risk": float(term.get("risk") or 0),
        "max_unit": "pct" if term.get("max_unit") == "pct" else "usd",
        "max_loss": float(term.get("max_loss") or 0),
        "start_balance": float(term.get("start_balance") or 0),
        "equity": float(term.get("equity") or 0),
        "floor": floor,
        "killed": bool(term.get("killed")),
        "login": term.get("login"),
        "server": term.get("server") or "",
        "terminal_path": term.get("terminal_path") or "",
        "folder": term.get("folder") or "",
        "pending": bool(pending),
        "log": list(term.get("log") or [])[-12:],
    }


def render_page() -> str:
    return """<!doctype html><html><head><meta charset="utf-8"><title>ZEUS Gold</title>
<meta name="viewport" content="width=device-width,initial-scale=1">
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:8px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line);flex-wrap:wrap}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800;border:1px solid #34506a;border-radius:6px;padding:6px 10px}
a.here{border-color:var(--good);color:var(--good)}
.brand{font-weight:900;letter-spacing:.14em;border:0;padding:0;margin-right:6px;color:var(--text)}
.rules{padding:10px 16px 0;color:var(--muted);font-size:13px;max-width:980px}
main{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px}
label{display:block;color:var(--muted);font-size:12px;margin:10px 0 4px}
input,button,select{background:#10202e;color:var(--text);border:1px solid #34506a;border-radius:6px;padding:8px 10px;font-weight:700}
button.on{border-color:var(--good);color:var(--good)}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}
.muted{color:var(--muted)} .bad{color:var(--bad)}
pre{font:12px Consolas,monospace;white-space:pre-wrap}
@media(max-width:900px){main{grid-template-columns:1fr}}
</style></head><body>
<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a href="/v19/signals">Desk</a>
  <a class="here" href="/v19/gold">Gold</a>
</header>
<p class="rules">This page sends on the login you pick. Push is a market and the broker target is 2R. Extreme is a limit at the unfinished swing, only while price is inside $2, and the broker target is 5R. The stop is not moved. A wall and the 60-second line do not block these two. Each card is its own terminal, its own risk, and its own loss floor. The floor does not trail. Off sends nothing.</p>
<main id="board"></main>
<script>
let state={terminals:{}};
let identities=[];
function money(n){return n==null||n===""||Number(n)===0?"—":"$"+Number(n).toFixed(2)}
function esc(s){return String(s==null?"":s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/"/g,"&quot;")}
function card(key, term){
  const login=esc(term.login||"—")+" @ "+esc(term.server||"no login");
  const opts=identities.map((row,i)=>`<option value="${i}">${esc(row.login)} @ ${esc(row.server)}</option>`).join("");
  return `<section class="card" data-key="${key}">
    <h2>${esc(term.name||key)}</h2>
    <button type="button" class="arm ${term.armed?"on":""}">${term.armed?"ON":"OFF"}</button>
    <p class="muted">${login}${term.killed?' · <span class="bad">STOPPED AT THE FLOOR</span>':""}${term.pending?" · limit working":""}</p>
    <div class="row">
      <label><input type="checkbox" class="push" ${term.push?"checked":""}> Push</label>
      <label><input type="checkbox" class="extreme" ${term.extreme?"checked":""}> Extreme</label>
    </div>
    <label>LOGIN</label>
    <select class="login"><option value="">Pick a terminal</option>${opts}</select>
    <label>RISK. A percent is of the reset balance, not of later profits.</label>
    <div class="row">
      <button type="button" class="unit" data-unit="usd">FIXED $</button>
      <button type="button" class="unit" data-unit="pct">PERCENT</button>
      <input class="risk" value="${term.risk||0}">
    </div>
    <label>MAX LOSS FROM THE RESET BALANCE. IT DOES NOT TRAIL.</label>
    <div class="row">
      <button type="button" class="maxunit" data-unit="usd">$</button>
      <button type="button" class="maxunit" data-unit="pct">%</button>
      <input class="max" value="${term.max_loss||0}">
    </div>
    <p class="muted">Balance ${money(term.equity)} · reset ${money(term.start_balance)} · floor ${term.floor==null?"off":money(term.floor)}</p>
    <button type="button" class="reset">RESET</button>
    <button type="button" class="save">SAVE</button>
    <pre>${esc((term.log||[]).join("\\n"))}</pre>
  </section>`;
}
function read(card){
  const picked=identities[Number(card.querySelector(".login").value)];
  return {
    armed: card.querySelector(".arm").classList.contains("on"),
    push: card.querySelector(".push").checked,
    extreme: card.querySelector(".extreme").checked,
    risk_unit: card.querySelector(".unit.on")?.dataset.unit||"usd",
    risk: Number(card.querySelector(".risk").value),
    max_unit: card.querySelector(".maxunit.on")?.dataset.unit||"usd",
    max_loss: Number(card.querySelector(".max").value),
    login: picked&&picked.login?Number(picked.login):null,
    server: picked&&picked.server||"",
    terminal_path: picked&&picked.terminal_path||"",
    reset: card.dataset.reset==="1"
  };
}
async function paint(){
  const terms=state.terminals||{};
  document.getElementById("board").innerHTML=["one","two"].map(key=>card(key, terms[key]||{name:key,log:[]})).join("");
  document.querySelectorAll(".card").forEach(box=>{
    const term=(state.terminals||{})[box.dataset.key]||{};
    const login=box.querySelector(".login");
    identities.forEach((row,i)=>{
      if(String(row.login)===String(term.login)&&String(row.server)===String(term.server)&&String(row.terminal_path)===String(term.terminal_path)) login.value=String(i);
    });
    box.querySelectorAll(".unit").forEach(btn=>btn.classList.toggle("on", btn.dataset.unit===(term.risk_unit||"usd")));
    box.querySelectorAll(".maxunit").forEach(btn=>btn.classList.toggle("on", btn.dataset.unit===(term.max_unit||"usd")));
    box.querySelector(".arm").onclick=()=>{ box.querySelector(".arm").classList.toggle("on"); save(); };
    box.querySelectorAll(".push,.extreme").forEach(el=>el.onchange=()=>save());
    box.querySelector(".login").onchange=()=>save();
    box.querySelectorAll(".unit,.maxunit").forEach(btn=>btn.onclick=()=>{ btn.parentElement.querySelectorAll("button").forEach(b=>b.classList.remove("on")); btn.classList.add("on"); save(); });
    box.querySelector(".risk").onchange=()=>save();
    box.querySelector(".max").onchange=()=>save();
    box.querySelector(".reset").onclick=()=>{ box.dataset.reset="1"; save(); };
    box.querySelector(".save").onclick=()=>save();
  });
}
async function save(){
  const terminals={};
  document.querySelectorAll(".card").forEach(box=>{ terminals[box.dataset.key]=read(box); box.dataset.reset=""; });
  const r=await fetch("/api/v19/gold",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({terminals})});
  state=await r.json();
  paint();
}
async function tick(){
  try{
    const j=await (await fetch("/api/v19/system/terminal-identities")).json();
    identities=(j.terminal_identities||[]).filter(row=>row.probe_ok||row.current_runtime);
  }catch(e){}
  try{ state=await (await fetch("/api/v19/gold")).json(); }catch(e){}
  const tag=document.activeElement&&document.activeElement.tagName;
  if(!tag || !["INPUT","SELECT"].includes(tag)) paint();
}
tick();
setInterval(tick, 5000);
</script></body></html>"""


async def gold_state(host: Any, request: Any) -> Any:
    from aiohttp import web
    from zeus3.v19.private_book import _ensure

    _ensure(host)
    cfg = load()
    return web.json_response({"ok": True, "terminals": {key: _public(row) for key, row in cfg["terminals"].items()}})


async def gold_save(host: Any, request: Any) -> Any:
    from aiohttp import web
    from zeus3.v19.private_book import _ensure

    _ensure(host)
    try:
        body = await request.json()
    except Exception:
        body = {}
    sent = body.get("terminals") if isinstance(body, dict) else {}
    with _LOCK:
        cfg = load()
        for key in ("one", "two"):
            incoming = sent.get(key) if isinstance(sent, dict) and isinstance(sent.get(key), dict) else None
            if not incoming:
                continue
            term = cfg["terminals"][key]
            term["armed"] = bool(incoming.get("armed")) and not term.get("killed")
            term["push"] = bool(incoming.get("push"))
            term["extreme"] = bool(incoming.get("extreme"))
            term["risk_unit"] = "pct" if incoming.get("risk_unit") == "pct" else "usd"
            term["max_unit"] = "pct" if incoming.get("max_unit") == "pct" else "usd"
            try:
                term["risk"] = float(incoming.get("risk") or 0)
                term["max_loss"] = float(incoming.get("max_loss") or 0)
            except (TypeError, ValueError):
                pass
            if incoming.get("login") and incoming.get("terminal_path") and incoming.get("server"):
                term["login"] = incoming.get("login")
                term["server"] = str(incoming.get("server") or "")
                term["terminal_path"] = str(incoming.get("terminal_path") or "")
            if incoming.get("reset"):
                term["killed"] = False
                term["start_balance"] = 0.0
                term["armed"] = bool(incoming.get("armed"))
                say(term, term["name"] + " was reset. The floor is taken from the next balance.")
        store(cfg)
    return await gold_state(host, request)
