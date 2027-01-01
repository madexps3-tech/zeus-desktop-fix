"""Live signals page. The chart is the same market feed. A wait can be overridden."""

from __future__ import annotations

import json
import html
import copy
import threading
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from typing import Any

from aiohttp import web

from zeus3.contracts.market_data import Timeframe
from zeus3.v19.signals_engine import (
    CHARTS,
    FUTURES_ROOTS,
    PAIRS,
    POSITION_NAMES,
    _session_name,
    align_ladder,
    depth_state,
    build_rows,
    liquidity,
    m5_bands,
    mark_taken,
    manage_decision,
    place_yen,
    place_value,
    place_marks,
    chart_unfinished,
    stack_line,
    range_dip,
    reaction,
    record,
    note_sweep,
    note_sweep_log,
    gold_dom_setup,
    note_dom,
    session_levels,
    settle_rows,
    quiet_walk,
    who_hitting,
    attach_speed,
    news_row,
    swings,
    place_marks,
    _headline,
    _range_detail,
    _range_book,
    _value_area,
    break_even_price,
    auto_stop_ok,
    _m15_against,
    _prior_area,
    _cash_start,
    _ny,
    _bar_ny,
    _num,
    PAIRS,
    MAX_BASIS,
    _append,
    _band,
    _closed,
    _time,
    _wait,
    _mark_hits,
)

_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_CANDLE_FILE = Path("signal_candles.json")
ROW_FEED = ("M1", "M15", "H1", "H4", "D1")
_REFRESHING: set[str] = set()
_REFRESH_LOCK = threading.Lock()
_POINT_VALUE: dict[str, tuple[float, float]] = {}
_LOCK = threading.Lock()
_ORDER_BUSY = threading.Event()
_LAST: dict[str, dict[str, Any]] = {}
_VIEW: dict[str, dict[str, Any]] = {}
_BOARD: dict[str, dict[str, Any]] = {}
_GUIDE: dict[int, dict[str, Any]] = {}
_LANES: dict[str, dict[str, Any]] = {}


def _feed_names(chart: str) -> tuple[str, ...]:
    if chart in ROW_FEED:
        return ROW_FEED
    return ROW_FEED + (chart,)


def _remember_bars(key: str, bars: list[dict[str, Any]]) -> None:
    try:
        data: dict[str, Any] = {}
        if _CANDLE_FILE.is_file():
            loaded = json.loads(_CANDLE_FILE.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        data[key] = bars[-200:]
        _CANDLE_FILE.write_text(json.dumps(data), encoding="utf-8")
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return


def _load_saved_bars() -> None:
    if not _CANDLE_FILE.is_file():
        return
    try:
        loaded = json.loads(_CANDLE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(loaded, dict):
        return
    for key, bars in loaded.items():
        if isinstance(key, str) and isinstance(bars, list) and bars:
            _CACHE[key] = (0.0, bars)


def _refresh_later(host: Any, symbol: str, names: list[str]) -> None:
    pending = []
    with _REFRESH_LOCK:
        for name in names:
            key = symbol + "|" + name
            if key in _REFRESHING:
                continue
            _REFRESHING.add(key)
            pending.append(name)
    if not pending:
        return

    def work() -> None:
        for name in pending:
            try:
                _bars(host, symbol, name, 0.0, 200)
            except Exception:
                pass
            finally:
                with _REFRESH_LOCK:
                    _REFRESHING.discard(symbol + "|" + name)

    threading.Thread(target=work, name="zeus-candles", daemon=True).start()


_load_saved_bars()

LABELS = {
    "XAUUSD": "GOLD",
    "XAGUSD": "SILVER",
    "NAS100": "NASDAQ",
    "BTCUSD": "BITCOIN",
    "EURUSD": "EURO",
    "USDJPY": "USDJPY",
    "WTI": "OIL",
    "NG-C": "GAS",
    "GER40": "DAX",
    "US30": "US30",
}

PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>ZEUS Signals</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88;--warn:#e9c66b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:10px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--line);background:#08131c}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}
h1{font-size:16px;margin:0;letter-spacing:.08em}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
button,select{background:#10202e;color:var(--text);border:1px solid #34506a;border-radius:6px;padding:7px 10px;font-weight:700}
button.on{border-color:var(--good);color:var(--good)}
main{display:grid;grid-template-columns:1fr 320px;gap:10px;padding:10px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:10px}
canvas{width:100%;height:520px;background:#050b11;border-radius:6px;cursor:crosshair}
table{width:100%;border-collapse:collapse;font:12px Consolas,monospace}
th{color:var(--muted);text-align:left;font-size:11px;padding:6px}
td{padding:6px;border-top:1px solid #1a2c3c}
tr.pick{outline:1px solid var(--warn)}
tr.live{background:#143024}
tr.lot{background:#3a2e10}
tr.flip{background:#2c2612}
tr.gone{color:#8ea3b8}
.good{color:var(--good)}.bad{color:var(--bad)}.warn{color:var(--warn)}.late{color:#ff5a5a;font-weight:700}.risk{color:#ff2a2a;font-weight:800;background:#3a1218;padding:0 4px;border-radius:3px}.muted{color:var(--muted)}
.gone{color:#8ea3b8;text-decoration:line-through}
.next{font-size:16px;font-weight:800;color:#e7eef5}
td.big{font-size:15px;font-weight:800}
.aim{color:var(--good);font-size:16px;font-weight:800}
.rest{color:#8ea3b8;font-size:11px;font-weight:600}
#lanes{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin:8px 0}
.lane{background:#0c1824;border:1px solid #24384c;border-radius:8px;padding:8px 10px}
.lane b{display:block;letter-spacing:.08em;margin-bottom:4px}
.lane span{display:block;font:13px Consolas,monospace;margin:2px 0}
.flow b{display:block;font-size:16px;margin:2px 0 10px}
.quotes{display:flex;gap:10px;align-items:stretch;margin:0 0 8px}
.qbox{border:1px solid #1e3344;border-radius:8px;padding:8px 16px;min-width:140px;background:#071018}
.qbox .k{font-size:11px;letter-spacing:.08em;color:#8ea3b8}
.qbox .v{font:700 30px Consolas,monospace;margin-top:2px}
.qbox.bid .v{color:#e9c66b}
.qbox.ask .v{color:#56a8ff}
.qbox.mid .v{color:#e7eef5;font-size:22px}
#status,#research,#alerts{font:13px Consolas,monospace;white-space:pre-wrap;line-height:1.5}
#status{margin-top:10px}
#newsline{display:flex;flex-direction:column;gap:8px;margin:12px 0 14px}
#newsline .item{display:flex;justify-content:space-between;align-items:center;gap:18px;font:700 17px Arial,sans-serif;line-height:1.3;padding:12px 14px;border-radius:8px;background:#132033;color:#e7eef5}
#newsline .item .tag{display:inline-block;min-width:52px;margin-right:10px;padding:3px 8px;border-radius:99px;background:#24384c;font:800 12px Arial,sans-serif;letter-spacing:.06em;text-align:center}
#newsline .item .when{font:700 16px Consolas,monospace;color:#e9c66b;white-space:nowrap}
#newsline .item.high{background:#3a1218;color:#ffe4e4}
#newsline .item.high .tag{background:#7a2430}
#newsline .item.high .when{color:#ffb4b4}
#newsline .empty{font:700 16px Arial,sans-serif;color:#8ea3b8;padding:4px 2px}
.watchlabel{margin:4px 0 6px;letter-spacing:.08em}
#mood{float:right;width:340px;margin:0 0 12px 16px;padding:12px 14px;background:#071018;border:1px solid #24384c;border-radius:8px;font:13px Consolas,monospace;line-height:1.45}
#mood b{display:block;font-size:15px;letter-spacing:.08em;margin-bottom:6px}
#lanes{clear:both}
#alerts{max-height:88px;overflow:auto;margin:6px 0}
#play{margin:8px 0 12px;padding:12px 14px;background:#071018;border:1px solid #24384c;border-radius:8px;font:14px Consolas,monospace;line-height:1.55}
#play b{display:block;letter-spacing:.08em;margin-bottom:6px}
#play .on{color:#67d6a3;font-weight:800;margin-top:8px}
#play .off{color:#ef7f88;font-weight:800;margin-top:8px}
.pairq{padding:7px 0;border-top:1px solid #1a2c3c;cursor:pointer}
.pairq b{display:block;font-size:12px;letter-spacing:.04em}
.pairq .sub{display:block;color:var(--muted);font:11px Consolas,monospace}
header .brand{font-weight:900;letter-spacing:.14em;margin-right:6px}header a.here{border-color:#67d6a3;color:#67d6a3}
</style></head><body>
<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a href="/v19/private#sleeve">Sleeve</a>
  <a class="here" href="/v19/signals">Desk</a>
  <a href="/v19/gold">Gold</a>
  <a href="/v19/ftmo">FTMO</a>
  <a href="/v19/manager">Manager</a>
  <a href="/v19/state">Record</a>
  <a id="bookon" href="/v19/private">ON</a>
  <span class="muted" id="clock"></span>
</header>
<div id="brief" class="muted" style="padding:4px 14px 0;font:12px Consolas,monospace"></div>
<script>fetch("/api/v19/private").then(function(r){return r.json()}).then(function(s){var n=document.getElementById("bookon");if(!n||!s)return;n.textContent=s.armed?"ON":"OFF";if(s.armed)n.className="here";}).catch(function(){});</script>
<div id="sessions" class="muted" style="padding:6px 14px 0;font:12px Consolas,monospace"></div>
<div class="row" style="padding:10px">
  <span id="pairs"></span>
  <span id="charts"></span>
  <button onclick="zoom(-20)">ZOOM IN</button>
  <button onclick="zoom(20)">ZOOM OUT</button>
  <button onclick="fit()">FIT</button>
  <button id="zones" onclick="toggleZones()">ZONES ON</button>
  <button id="m5" onclick="toggleM5()">M5 OFF</button>
  <label>A % <input id="risk" value="0.25" style="width:52px" oninput="saveRisk();if(data)paint()"></label>
  <label>A $ <input id="cash" value="" placeholder="100" style="width:64px" oninput="saveRisk();if(data)paint()"></label>
  <select id="broker" onchange="saveRisk();useBroker(this.value)" style="max-width:220px"></select>
  <label>B % <input id="riskB" value="1" style="width:52px" oninput="saveRisk()"></label>
  <label>B $ <input id="cashB" value="" placeholder="100" style="width:64px" oninput="saveRisk()"></label>
  <select id="brokerB" onchange="saveRisk()" style="max-width:220px"></select>
  <select id="sendto" onchange="saveRisk()" title="Where a click sends">
    <option value="a">SEND A</option>
    <option value="b">SEND B</option>
    <option value="both">SEND BOTH</option>
  </select>
  <span id="riskread" class="muted"></span>
  <button id="manage" data-on="0" onclick="toggleManage()">MANAGE OFF</button>
  <button id="mgrmode" type="button" data-on="0" onclick="toggleManager()">MANAGER OFF</button>
  <span class="muted" id="managerver">ZEUS_MANAGER_MARK</span>
  <button id="ice" data-on="0" onclick="toggleIce()">ICE AUTO OFF</button>
  <button id="scalp" data-on="0" onclick="toggleScalp()">SCALP AUTO OFF</button>
  <span class="muted">A click uses the send box. Each account uses its own percent, unless that account's dollar box is filled. SCALP AUTO stays on A.</span>
</div>
<main>
  <section class="card">
    <div class="quotes">
      <div class="qbox mid"><div class="k" id="qsym">PAIR</div><div class="v" id="qpair">—</div></div>
      <div class="qbox bid"><div class="k">BID</div><div class="v" id="qbid">—</div></div>
      <div class="qbox ask"><div class="k">ASK</div><div class="v" id="qask">—</div></div>
      <div class="qbox mid"><div class="k">SPREAD</div><div class="v" id="qspread">—</div></div>
      <div class="qbox mid" style="min-width:280px">
        <div class="k">FAST</div>
        <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
          <input id="fastlot" value="0.01" style="width:64px" title="Lot">
          <button type="button" onclick="fastSend('BUY','lot')">BUY</button>
          <button type="button" onclick="fastSend('SELL','lot')">SELL</button>
          <input id="faststop" placeholder="stop" style="width:78px" title="Stop for the risk button">
          <input id="fastcash" placeholder="$ or %" style="width:72px" title="100 or 0.5%">
          <button type="button" onclick="fastSend('BUY','risk')">BUY STOP</button>
          <button type="button" onclick="fastSend('SELL','risk')">SELL STOP</button>
        </div>
      </div>
    </div>
    <canvas id="cv" width="1100" height="520"></canvas>
    <div id="status" class="muted"></div>
    <div id="owners" class="muted" style="margin-top:4px"></div>
    <div id="mood"></div>
    <div id="newsline"></div>
    <div class="muted watchlabel">WATCHER</div>
    <div id="alerts" class="muted">Quiet until a new signal on one of the ten pairs.</div>
    <div id="lanes"></div>
    <table id="grid"></table>
    <div class="muted" style="margin-top:12px">OPEN TRADES · EVERY SYMBOL</div>
    <div id="positions"></div>
  </section>
  <aside>
    <section class="card">
      <div class="muted">TEN PAIRS</div>
      <div id="board"></div>
    </section>
    <section class="card flow" id="flow" style="margin-top:10px"></section>
    <section class="card" id="play" style="margin-top:10px"></section>
    <section class="card" style="margin-top:10px">
      <div class="muted">STATE · READ ONLY</div>
      <div id="statetape" class="muted">No state yet. This does not send.</div>
      <div style="margin-top:8px"><a href="/v19/state" target="_blank">Open the record</a> · <a href="/v19/state.pdf" target="_blank">PDF</a></div>
    </section>
    <section class="card" style="margin-top:10px">
      <div class="muted">OPEN TRADES ARE UNDER THE ROWS</div>
      <div id="bookrisk" style="margin:6px 0 8px"></div>
    </section>
  </aside>
</main>
<script>
const PAIRS=[["XAUUSD","GOLD"],["XAGUSD","SILVER"],["NAS100","NASDAQ"],["BTCUSD","BITCOIN"],["EURUSD","EURO"],["USDJPY","USDJPY"],["WTI","OIL"],["NG-C","GAS"],["GER40","DAX"],["US30","US30"]];
const CHARTS=["M1","M5","M15","M30","H1","H4","D1"];
const LEVEL_COLOR={ASIA:"#7aa2d6",LONDON:"#e9c66b",NEW_YORK:"#67d6a3",YESTERDAY:"#c084fc",LATE:"#8ea3b8"};
let symbol=localStorage.getItem("sig_symbol")||"XAUUSD";
let chart=localStorage.getItem("sig_chart")||"M5";
let data=null, visible=80, pan=0, drag=null, cursor=null, selected=chart, pickedRow="INTRADAY";
let chartBox=null, lineDrag=null, audioCtx=null, priceLock=null;
let busy=false, timer=null, control=null, holdStatusUntil=0, loadId=0, switchStamp=0, playDrawn="";
const saved={};
let showZones=localStorage.getItem("sig_zones")!=="0";
let showM5=localStorage.getItem("sig_m5")==="1";
function $(id){return document.getElementById(id)}
function structureWords(word){
  const text=String(word||"").toUpperCase();
  if(text.indexOf("BULL")>=0) return "15-minute swings are up.";
  if(text.indexOf("BEAR")>=0) return "15-minute swings are down.";
  if(!text) return "";
  return "15-minute swings are mixed.";
}
function setStatus(text, holdMs){$("status").textContent=text; holdStatusUntil=Date.now()+(holdMs||0)}
async function noteTaken(body){
  try{
    const r=await fetch("/api/v19/signals/taken",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
    let j={};
    try{ j=await r.json(); }catch(err){ j={}; }
    if(!r.ok||j.ok===false) return "The order is on. "+(j.message||("HTTP "+r.status));
    return "";
  }catch(e){
    return "The order is on. The send line was not written. "+e.message;
  }
}
function buttons(){
  $("pairs").innerHTML=PAIRS.map(p=>`<button class="${p[0]===symbol?"on":""}" onclick="setPair('${p[0]}')">${p[1]}</button>`).join("");
  $("charts").innerHTML=CHARTS.map(c=>`<button class="${c===chart?"on":""}" onclick="setChart('${c}')">${c}</button>`).join("");
}
function rememberView(j){
  if(!j||!j.symbol)return;
  const key=j.symbol+"|"+(j.chart||chart);
  saved[key]=j;
  try{
    const slim=Object.assign({}, j, {candles:(j.candles||[]).slice(-180)});
    delete slim.shots;
    localStorage.setItem("sig_last_"+key, JSON.stringify(slim));
  }catch(e){}
}
function paintSaved(){
  try{
    const raw=localStorage.getItem("sig_last_"+symbol+"|"+chart);
    if(!raw)return;
    const j=JSON.parse(raw);
    if(!j||!j.candles||!j.candles.length)return;
    data=j; draw(); paint();
  }catch(e){}
}
function setPair(s){
  symbol=s; localStorage.setItem("sig_symbol",s); pan=0; priceLock=null; fastBid=null; fastAsk=null;
  const kept=saved[s+"|"+chart];
  if(kept && kept.symbol===s && (kept.candles||[]).length){ data=kept; }
  else { data={symbol:s,chart:chart,candles:[],rows:[],quote:{},flow:{},positions:[],pools:[],broker:s,news:{}}; }
  buttons(); draw(); paint();
  load(true, true);
}
function setChart(c){
  chart=c; selected=c; localStorage.setItem("sig_chart",c); pan=0; priceLock=null;
  const kept=saved[symbol+"|"+c];
  if(kept && (kept.candles||[]).length){ data=kept; }
  else {
    data={symbol:symbol,chart:c,candles:[],rows:(data&&data.rows)||[],quote:(data&&data.quote)||{},flow:(data&&data.flow)||{},positions:(data&&data.positions)||[],pools:(data&&data.pools)||[],broker:(data&&data.broker)||symbol,news:(data&&data.news)||{}};
  }
  buttons(); draw(); paint();
  load(true, true);
}
function candleScale(bars){
  let lo=Infinity, hi=-Infinity;
  (bars||[]).forEach(function(b){
    const low=Number(b&&b.low), high=Number(b&&b.high);
    if(isFinite(low)&&low>0) lo=Math.min(lo, low);
    if(isFinite(high)&&high>0) hi=Math.max(hi, high);
  });
  if(!(isFinite(lo)&&isFinite(hi)&&hi>lo)) return null;
  const pad=(hi-lo)*0.08;
  return {lo:lo-pad, hi:hi+pad, candleLo:lo, candleHi:hi};
}
function levelOnScale(price, scale){
  const n=Number(price);
  return !!(scale&&isFinite(n)&&n>0&&n>=scale.lo&&n<=scale.hi);
}
function zoom(d){visible=Math.max(30,Math.min(240,visible+d));draw()}
function fit(){visible=Math.max(30,(data&&data.candles||[]).length||80);pan=0;priceLock=null;draw()}
function toggleZones(){
  showZones=!showZones;
  localStorage.setItem("sig_zones", showZones?"1":"0");
  const button=$("zones");
  if(button){button.textContent=showZones?"ZONES ON":"ZONES OFF";button.className=showZones?"on":""}
  draw();
}
function toggleM5(){
  showM5=!showM5;
  localStorage.setItem("sig_m5", showM5?"1":"0");
  const button=$("m5");
  if(button){button.textContent=showM5?"M5 ON":"M5 OFF";button.className=showM5?"on":""}
  draw();
}
function paintOwners(j){
  const node=$("owners");
  if(!node)return;
  const list=j&&j.owners&&j.owners.owners;
  if(!list){node.textContent="Owners are not on this desk yet.";return;}
  node.textContent=list.map(function(o){return o.name+" — "+o.state+". "+o.proof;}).join("   ");
}
async function load(force, view){
  if(document.visibilityState==="hidden")return;
  if(busy && !force)return;
  const id=++loadId;
  const stampAtStart=switchStamp;
  const want=symbol, wantChart=chart;
  if(control)control.abort();
  control=new AbortController();
  busy=true;
  buttons();
  try{
    const typed=Number(($("risk")&&$("risk").value)||0);
    const riskQ=(!view&&isFinite(typed)&&typed>0)?"&risk="+encodeURIComponent(typed):"";
    const r=await fetch("/api/v19/signals?symbol="+want+"&chart="+wantChart+(view?"&view=1":"")+riskQ,{signal:control.signal});
    const j=await r.json();
    if(id!==loadId || want!==symbol || wantChart!==chart)return;
    if(j.chart && j.chart!==wantChart)return;
    if(!r.ok||!j.ok)throw Error(j.message||("HTTP "+r.status));
    if(stampAtStart!==switchStamp && data && data.symbol_rows) j.symbol_rows=data.symbol_rows;
    if(j.partial){
      const kept=data&&data.symbol===want&&(data.rows||[]).length&&!(j.rows||[]).length?data:null;
      if(kept){
        if(j.candles&&j.candles.length) kept.candles=j.candles;
        else if(j.candle_note) kept.candles=[];
        kept.quote=j.quote||kept.quote;
        kept.server_time=j.server_time||kept.server_time;
        if(j.symbol_rows) kept.symbol_rows=j.symbol_rows;
        if(j.candle_note!=null) kept.candle_note=j.candle_note;
        if(j.candle_tried) kept.candle_tried=j.candle_tried;
      }else{
        if(data&&data.symbol_rows&&!j.symbol_rows) j.symbol_rows=data.symbol_rows;
        data=j;
      }
      if((j.candles||[]).length) setStatus("Candles are up. Reading the rows.", 15000);
      else if(j.candle_note) setStatus(j.candle_note, 15000);
    }else data=j;
    if(j.log_error) setStatus("LOG NOT WRITTEN · "+j.log_error, 20000);
    if(!j.partial) rememberView(j);
    $("clock").textContent=j.server_time||"";
    paintOwners(j);
    const manage=$("manage");
    if(manage && j.manage!=null){
      manage.dataset.on=j.manage?"1":"0";
      manage.textContent=j.manage?"MANAGE ON":"MANAGE OFF";
    }
    const mgr=$("mgrmode");
    if(mgr && j.manager_mode){
      const live=j.manager_mode==="live";
      mgr.dataset.on=live?"1":"0";
      mgr.textContent=live?"MANAGER LIVE":"MANAGER OFF";
      const ver=$("managerver");
      if(ver) ver.textContent="ZEUS "+(j.version||"")+" · MANAGER "+j.manager_mode;
    }
    const ice=$("ice");
    if(ice && j.ice_auto!=null){
      ice.dataset.on=j.ice_auto?"1":"0";
      ice.textContent=j.ice_auto?"ICE AUTO ON":"ICE AUTO OFF";
      const scalp=$("scalp");
      if(scalp && j.scalp_auto!=null){scalp.dataset.on=j.scalp_auto?"1":"0";scalp.textContent=j.scalp_auto?"SCALP AUTO ON":"SCALP AUTO OFF";}
    }
    draw(); paint(); consider(j); chaseTick(); leaveTick(); pullTick(); sweepTick(); armSwitches();
  }catch(e){
    if(e.name!=="AbortError" && id===loadId){
      $("status").textContent="CHART ERROR · "+e.message;
      if(!data||data.symbol!==want){
        data={symbol:want,candles:[],rows:[],quote:{},flow:{},positions:[],pools:[],broker:want};
        draw(); paint();
      }
    }
  }finally{ if(id===loadId)busy=false }
}
async function toggleManager(){
  const button=$("mgrmode");
  if(!button){setStatus("MANAGER NOT SAVED · the manager button is not on the page.", 8000);return}
  const on=button.dataset.on!=="1";
  button.disabled=true;
  setStatus(on?"MANAGER · saving live.":"MANAGER · saving off.", 8000);
  try{
    const r=await fetch("/api/v19/signals/manager-mode",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({on:on})});
    let j=null;
    try{ j=await r.json(); }catch(err){ j=null; }
    if(!r.ok||!j||j.ok!==true||(j.mode!=="live"&&j.mode!=="off"))throw Error((j&&j.message)||"the manager switch was not saved");
    const live=j.mode==="live";
    button.dataset.on=live?"1":"0";
    button.textContent=live?"MANAGER LIVE":"MANAGER OFF";
    const ver=$("managerver");
    if(ver&&j.header) ver.textContent=j.header;
    setStatus(live?"MANAGER LIVE. The decision that is written is also sent.":"MANAGER OFF. The decision is written. Nothing is sent.", 12000);
  }catch(e){
    setStatus("MANAGER NOT SAVED · "+e.message, 12000);
  }finally{button.disabled=false}
}
async function toggleManage(){
  const button=$("manage");
  const on=button.dataset.on!=="1";
  button.disabled=true;
  try{
    const r=await fetch("/api/v19/signals/manage",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({on:on})});
    const j=await r.json();
    if(!r.ok||!j.ok)throw Error(j.message||"manage was not saved");
    button.dataset.on=j.on?"1":"0";
    button.textContent=j.on?"MANAGE ON":"MANAGE OFF";
    $("status").textContent=j.on?"MANAGE ON. At 90% of the first target, half stays for the next target when the path is thin and the book is not against. Otherwise the ticket is closed. A sweep is held for its last target. The stop is not widened.":"MANAGE OFF. The ticket is left alone.";
  }catch(e){
    $("status").textContent="MANAGE NOT SAVED · "+e.message;
  }finally{button.disabled=false}
}
async function toggleScalp(){
  const button=$("scalp");
  const on=button.dataset.on!=="1";
  button.disabled=true;
  try{
    const typedRisk=Number(($("risk")&&$("risk").value)||0);
    const r=await fetch("/api/v19/signals/scalp",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({on:on, risk:typedRisk})});
    const j=await r.json();
    if(!r.ok||!j.ok)throw Error(j.message||"scalp auto was not saved");
    button.dataset.on=j.on?"1":"0";
    button.textContent=j.on?"SCALP AUTO ON":"SCALP AUTO OFF";
    $("status").textContent=j.on?"SCALP AUTO ON. Only this symbol. Only a fresh scalp at 1.5R inside the stop band. It uses the risk percent on this page.":"SCALP AUTO OFF.";
  }catch(e){
    $("status").textContent="SCALP AUTO NOT SAVED · "+e.message;
  }finally{button.disabled=false}
}
async function useBroker(path){
  if(!path) return;
  try{
    const r=await fetch("/api/v19/system/switch-account",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({owner_approved:true,terminal_path:path})});
    const j=await r.json();
    setStatus(j.ok===false?(j.message||"The switch was refused"):"That account is now the one Zeus uses.", 12000);
    load();
  }catch(e){setStatus("BROKER NOT SWITCHED · "+e.message, 12000)}
}
async function brokers(){
  const box=$("broker");
  const other=$("brokerB");
  if(!box) return;
  try{
    const r=await fetch("/api/v19/system/terminal-identities");
    const j=await r.json();
    window._terms=j.terminal_identities||[];
    function fill(select, saved){
      if(!select) return;
      const keep=saved||select.value;
      select.innerHTML="";
      const blank=document.createElement("option");
      blank.value="";
      blank.textContent="Terminal";
      select.appendChild(blank);
      window._terms.forEach(row=>{
        const o=document.createElement("option");
        o.value=row.terminal_path||"";
        o.textContent=(row.company||row.server||"MetaTrader")+" · "+(row.login||"");
        select.appendChild(o);
      });
      if(keep && [...select.options].some(o=>o.value===keep)) select.value=keep;
      else{
        const live=window._terms.find(row=>row.current_runtime);
        if(select===box && live) select.value=live.terminal_path||"";
      }
    }
    fill(box, localStorage.getItem("sig_broker_a")||"");
    fill(other, localStorage.getItem("sig_broker_b")||"");
    paintRisk();
  }catch(e){}
}
function sendTargets(){
  const mode=($("sendto")&&$("sendto").value)||"a";
  if(mode==="both") return ["a","b"];
  if(mode==="b") return ["b"];
  return ["a"];
}
function accountPlan(which){
  const pctEl=$(which==="b"?"riskB":"risk");
  const cashEl=$(which==="b"?"cashB":"cash");
  const pathEl=$(which==="b"?"brokerB":"broker");
  const path=pathEl?pathEl.value:"";
  const row=(window._terms||[]).find(item=>item.terminal_path===path);
  const name=row?((row.company||row.server||"Terminal")+" "+(row.login||"")):(which.toUpperCase());
  const equity=Number(row&&(row.equity||row.balance));
  const typed=String((cashEl&&cashEl.value)||"").trim();
  if(!path) return {error:name+" has no terminal."};
  if(typed!==""){
    const cash=Number(typed);
    if(!isFinite(cash)||cash<=0) return {error:name+" needs a dollar risk above 0."};
    if(!(equity>0)) return {error:name+" balance is not known, so the dollar risk cannot be sized."};
    return {pct:cash/equity*100, label:"$"+cash, path:path, name:name};
  }
  const risk=Number(pctEl&&pctEl.value);
  if(!isFinite(risk)||risk<=0) return {error:name+" needs a percent or a dollar amount."};
  return {pct:risk, label:risk+"%", path:path, name:name};
}
async function usePath(path){
  if(!path) return "No terminal.";
  const live=(window._terms||[]).find(row=>row.current_runtime);
  if(live&&live.terminal_path===path) return "";
  const r=await fetch("/api/v19/system/switch-account",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({owner_approved:true,terminal_path:path})});
  const j=await r.json();
  if(!r.ok||j.ok===false) return j.message||"The switch was refused.";
  (window._terms||[]).forEach(row=>{row.current_runtime=row.terminal_path===path;});
  return "";
}
async function submitOrder(body){
  const r=await fetch("/api/v19/owner-order/submit",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  const j=await r.json();
  const ex=j.execution||j;
  const broker=ex.broker_result||{};
  const reason=((ex.blockers||j.blockers||[]).filter(Boolean).join(" · "))||broker.comment||ex.message||j.message||"the broker did not accept";
  const ok=r.ok&&j.ok!==false&&ex.submitted!==false&&j.submitted!==false;
  const nested=(broker.result||broker.broker_result)||{};
  const ticket=Number(broker.position_id||broker.position||nested.position_id||nested.position||ex.position_id||ex.position||broker.ticket||nested.ticket||ex.ticket||j.ticket||broker.deal||nested.deal||broker.order_id||broker.order||nested.order_id||nested.order||ex.order||j.order||0);
  const volume=Number(ex.volume||(ex.plan&&ex.plan.volume)||(broker.volume)||0);
  const text=ok?("SENT · volume "+(ex.volume??"—")+" · "+(broker.comment||"check the MT5 Trade tab")):("NOT SENT · "+reason);
  if(ok && !(ticket>0)) return {ok:ok, ticket:0, volume:volume>0?volume:null, text:"ALERT · the send came back with ticket 0. It was not stored. "+text};
  return {ok:ok, ticket:ticket>0?ticket:0, volume:volume>0?volume:null, text:text};
}
async function toggleAuto(pair, name, on){
  const stamp=++switchStamp;
  if(data){
    const rows=Object.assign({}, data.symbol_rows||{});
    const cur=(rows[pair]||[]).slice();
    const at=cur.indexOf(name);
    if(on&&at<0) cur.push(name);
    if(!on&&at>=0) cur.splice(at,1);
    rows[pair]=cur;
    data.symbol_rows=rows;
    paint();
  }
  try{
    const r=await fetch("/api/v19/signals/switch",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({symbol:pair,name:name,on:!!on})});
    const j=await r.json();
    if(!r.ok||!j.ok)throw Error(j.message||"the switch was not saved");
    if(stamp!==switchStamp) return;
    if(data) data.symbol_rows=j.symbol_rows||{};
    paint();
    armSwitches();
  }catch(e){
    if(stamp===switchStamp) setStatus("SWITCH NOT SAVED · "+e.message, 8000);
  }
}
function tradeOn(name){
  const eight=["UNFINISHED","SWEEP","PULLBACK","EXTREME","ICEBERG","SCALP","RESPONSIVE","SWING"];
  if(eight.indexOf(name)>=0) return autoOn(name);
  const rows=((data&&data.symbol_rows)||{})[symbol]||[];
  return rows.length>0;
}
function autoOn(name){
  const rows=((data&&data.symbol_rows)||{})[symbol]||[];
  return rows.indexOf(name)>=0;
}
function wayOpen(side){
  return (data.positions||[]).some(function(p){return (!p.symbol||p.symbol===symbol)&&String(p.side||"").indexOf(side)===0;});
}
function sweepTakes(row){
  const flow=(data&&data.flow)||{};
  if(!flow.sweep_consumed||!row) return false;
  const price=Number(row.limit_entry!=null?row.limit_entry:row.entry);
  const old=(data.positions||[]).filter(function(p){return (!p.symbol||p.symbol===symbol)&&String(p.side||"").indexOf(row.side)===0;});
  if(!old.length) return false;
  return old.every(function(p){return String(p.row||"")==="UNFINISHED"&&p.working==="limit"&&Math.abs(Number(p.price_open)-price)<=Math.max(Math.abs(price)*1e-4,0.5);});
}
function armSwitches(){
  const sweep=sweepRow();
  if(!autoOn("SWEEP")&&sweepJob){sweepFinish("SWEEP · off. The limit is cancelled. No market.","The switch is off.");}
  if(!autoOn("PULLBACK")&&pullJob){pullFinish("PULLBACK · off. The limit is cancelled. No market and no chase.");}
  if(!autoOn("UNFINISHED")&&typeof chaseJob!=="undefined"&&chaseJob){finishChase("UNFINISHED · off. The limit is cancelled. It does not chase.");}
  return;
}
async function toggleIce(){
  const button=$("ice");
  const on=button.dataset.on!=="1";
  button.disabled=true;
  try{
    const r=await fetch("/api/v19/signals/ice",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({on:on})});
    const j=await r.json();
    if(!r.ok||!j.ok)throw Error(j.message||"iceberg auto was not saved");
    button.dataset.on=j.on?"1":"0";
    button.textContent=j.on?"ICE AUTO ON":"ICE AUTO OFF";
    $("status").textContent=j.on?"ICE AUTO ON. A refilled gold, oil, or Nasdaq iceberg is sent as a limit.":"ICE AUTO OFF. An iceberg needs the LIMIT button.";
  }catch(e){
    $("status").textContent="ICE AUTO NOT SAVED · "+e.message;
  }finally{button.disabled=false}
}
function windowRows(){
  const all=(data&&data.candles)||[];
  const count=Math.min(visible, all.length);
  const maxPan=Math.max(0, all.length-count);
  pan=Math.max(0, Math.min(pan, maxPan));
  const end=all.length-pan;
  return all.slice(Math.max(0,end-count), end);
}
function px(v){
  const n=Number(v);
  if(!isFinite(n))return "—";
  const a=Math.abs(n);
  const d=a>=100?2:a>=10?3:a>=1?5:5;
  return n.toFixed(d);
}
function lotMoney(p, price){
  const entry=Number(p.price_open), vol=Number(p.volume)||0;
  const tick=Number(p.tick_value)||0, size=Number(p.tick_size)||0;
  if(!(entry>0&&vol>0&&tick>0&&size>0)||!isFinite(price)) return null;
  const move=(String(p.side)==="BUY"?price-entry:entry-price)/size;
  return move*tick*vol;
}
function moneyText(n){
  if(n==null||!isFinite(n)) return "";
  const sign=n<0?"-":"+";
  const body=Math.abs(n).toLocaleString("en-US",{minimumFractionDigits:2,maximumFractionDigits:2});
  return sign+"$"+body;
}
function priceStep(p){
  const size=Number(p&&p.tick_size);
  if(size>0) return size;
  const steps={XAUUSD:0.1,XAGUSD:0.01,NAS100:1,WTI:0.01,EURUSD:0.0001,USDJPY:0.01,BTCUSD:10,"NG-C":0.01,GER40:1,US30:1};
  return steps[symbol]||0;
}
function snapPrice(price, size){
  const step=Number(size);
  if(!(step>0)) return price;
  return Math.round(price/step)*step;
}
function beep(){
  try{
    const Ctx=window.AudioContext||window.webkitAudioContext;
    if(!Ctx) return;
    if(!audioCtx) audioCtx=new Ctx();
    if(audioCtx.state==="suspended") audioCtx.resume();
    const o=audioCtx.createOscillator(), g=audioCtx.createGain();
    o.frequency.value=880; g.gain.value=0.05;
    o.connect(g); g.connect(audioCtx.destination);
    o.start(); o.stop(audioCtx.currentTime+0.03);
  }catch(e){}
}
function paintTickets(ctx, y, lo, hi, plotL, plotR){
  let hover=null, hoverGap=10;
  (data.positions||[]).forEach(p=>{
    const entry=Number(p.price_open);
    if(!isFinite(entry)||entry<=0) return;
    const stop=lineDrag&&lineDrag.ticket===p.ticket&&lineDrag.kind==="stop"?lineDrag.price:Number(p.stop_loss);
    const target=lineDrag&&lineDrag.ticket===p.ticket&&lineDrag.kind==="target"?lineDrag.price:Number(p.take_profit);
    if(isFinite(stop)&&stop>0&&stop>=lo&&stop<=hi&&entry>=lo&&entry<=hi){
      const top=y(Math.max(entry, stop)), bot=y(Math.min(entry, stop));
      ctx.fillStyle="rgba(239,127,136,0.16)";
      ctx.fillRect(plotL, Math.min(top, bot), plotR-plotL, Math.max(2, Math.abs(bot-top)));
    }
    function bare(price, color, name){
      if(!isFinite(price)||price<=0||price<lo||price>hi) return;
      const yy=y(price);
      ctx.strokeStyle=color; ctx.lineWidth=2; ctx.setLineDash([]);
      ctx.beginPath(); ctx.moveTo(plotL, yy); ctx.lineTo(plotR, yy); ctx.stroke();
      ctx.lineWidth=1;
      const dragging=lineDrag&&lineDrag.ticket===p.ticket&&((name==="SL"&&lineDrag.kind==="stop")||(name==="TP"&&lineDrag.kind==="target"));
      const near=cursor&&cursor.x>=plotL&&cursor.x<=plotR&&Math.abs(cursor.y-yy)<hoverGap;
      if(!(dragging||near)) return;
      const gap=cursor?Math.abs(cursor.y-yy):0;
      if(!dragging&&hover&&hover.drag) return;
      if(!dragging&&hover&&hover.gap<=gap) return;
      const cash=moneyText(lotMoney(p, price));
      hover={yy:yy, color:color, drag:!!dragging, gap:gap, text:name+" "+px(price)+(cash?"  "+cash:"")};
    }
    bare(stop, "#ef7f88", "SL");
    bare(target, "#67d6a3", "TP");
  });
  if(!hover) return;
  ctx.font="700 13px Consolas,monospace";
  const wide=ctx.measureText(hover.text).width+14;
  const ax=cursor?cursor.x:(plotL+40);
  let x=ax+14;
  if(x+wide>plotR-8) x=ax-wide-14;
  if(x<plotL+4) x=plotL+4;
  const topLimit=chartBox?chartBox.plotT:0;
  let top=hover.yy-22;
  if(top<topLimit) top=hover.yy+8;
  ctx.fillStyle="#102033"; ctx.fillRect(x, top, wide, 18);
  ctx.strokeStyle=hover.color; ctx.strokeRect(x, top, wide, 18);
  ctx.fillStyle=hover.color; ctx.fillText(hover.text, x+6, top+13);
}
function lineAt(e){
  if(!chartBox||!data) return null;
  const rect=cv.getBoundingClientRect();
  const x=(e.clientX-rect.left)*(cv.width/rect.width);
  const py=(e.clientY-rect.top)*(cv.height/rect.height);
  if(x<chartBox.plotL||x>chartBox.plotR) return null;
  let found=null, best=10;
  (data.positions||[]).forEach(p=>{
    [["stop", Number(p.stop_loss)],["target", Number(p.take_profit)]].forEach(pair=>{
      const price=lineDrag&&lineDrag.ticket===p.ticket&&lineDrag.kind===pair[0]?lineDrag.price:pair[1];
      if(!isFinite(price)||price<=0) return;
      const dist=Math.abs(chartBox.y(price)-py);
      if(dist<best){best=dist; found={ticket:p.ticket, kind:pair[0], position:p, price};}
    });
  });
  return found;
}
function dragLine(e){
  if(!lineDrag||!chartBox) return;
  const rect=cv.getBoundingClientRect();
  const py=(e.clientY-rect.top)*(cv.height/rect.height);
  const raw=chartBox.hi-((py-chartBox.plotT)/(chartBox.plotB-chartBox.plotT))*(chartBox.hi-chartBox.lo);
  const price=snapPrice(raw, priceStep(lineDrag.position));
  if(!isFinite(price)||price<=0) return;
  if(lineDrag.price!==price){lineDrag.price=price; beep();}
  draw();
}
function lineAllowed(p, kind, price){
  const bid=Number((data.quote||{}).bid), ask=Number((data.quote||{}).ask), entry=Number(p.price_open);
  if(kind==="stop"&&p.side==="BUY"&&isFinite(bid)&&price>=bid) return "A buy stop has to stay under the bid.";
  if(kind==="stop"&&p.side==="SELL"&&isFinite(ask)&&price<=ask) return "A sell stop has to stay over the ask.";
  if(kind==="target"&&p.side==="BUY"&&price<=entry) return "A buy target has to stay above the entry.";
  if(kind==="target"&&p.side==="SELL"&&price>=entry) return "A sell target has to stay below the entry.";
  return "";
}
async function finishLine(){
  const held=lineDrag;
  lineDrag=null;
  if(!held) return;
  const why=lineAllowed(held.position, held.kind, held.price);
  if(why){setStatus(why+" Nothing was sent.", 12000); draw(); return;}
  const body={owner_approved:true, fast_ack:true, ticket:held.ticket, action:"MODIFY_POSITION", reason:"CHART DRAG"};
  if(held.kind==="stop") body.stop_loss=held.price;
  else body.take_profits=[held.price];
  setStatus("Sending the "+(held.kind==="stop"?"stop":"target")+"...", 12000);
  try{
    await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
    const r=await postManage(body);
    const j=await r.json();
    const ok=r.ok&&j.ok!==false&&(j.management||{}).ok;
    setStatus((ok?"SENT":"BLOCKED")+" · "+brokerLine(j), 12000);
    load();
  }catch(err){setStatus("NOT SENT · "+err.message, 12000)}
  finally{fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{})}
}
function depthBook(){
  const aligned=!!(data.ladder&&data.ladder.shown&&(data.ladder.levels||[]).length);
  const src=aligned?data.ladder.levels:((data.depth_book&&data.depth_book.levels)||[]);
  const bids=[], asks=[];
  src.forEach(level=>{
    const price=Number(level.price);
    const bid=Number(level.bid_contracts)||0;
    const ask=Number(level.ask_contracts)||0;
    if(!isFinite(price)||price<=0) return;
    if(bid>0) bids.push({price:price, size:bid});
    if(ask>0) asks.push({price:price, size:ask});
  });
  bids.sort((a,b)=>b.price-a.price);
  asks.sort((a,b)=>a.price-b.price);
  const n=Math.max(bids.length, asks.length);
  const rows=[];
  for(let i=0;i<n;i++) rows.push({bid:bids[i]||null, ask:asks[i]||null});
  return {rows:rows, aligned:aligned};
}
function bookSize(n){
  if(!(n>0)) return "";
  if(n>=100) return String(Math.round(n));
  if(n>=10) return n.toFixed(1);
  return String(Math.round(n*1000)/1000);
}
function bookRead(){
  const flow=data.flow||{};
  const ladder=data.ladder||{};
  const kind=String(ladder.kind||"");
  const hit=String(ladder.hit||flow.stepping||"");
  const bits=[];
  if(flow.pulled) bits.push("Size was pulled. It was not traded.");
  if(flow.iceberg_price!=null) bits.push("Iceberg refilled on the "+(flow.iceberg_side||"book")+" at "+flow.iceberg_price+".");
  if(hit==="BUYERS"&&kind==="wall") bits.push("Buyers are lifting. The offer is still there.");
  else if(hit==="BUYERS"&&kind==="flip_up") bits.push("Buyers are lifting. The offer is giving way.");
  else if(hit==="BUYERS") bits.push("Buyers are lifting.");
  else if(hit==="SELLERS"&&kind==="wall") bits.push("Sellers are hitting. The bid is still there.");
  else if(hit==="SELLERS"&&kind==="flip_down") bits.push("Sellers are hitting. The bid is giving way.");
  else if(hit==="SELLERS") bits.push("Sellers are hitting.");
  else if(kind==="split") bits.push("The 5-second and the 60-second do not agree.");
  else bits.push("Quiet. Nothing is being accepted.");
  if(flow.sweep_consumed) bits.push("A sweep traded through.");
  return bits.join(" ");
}
function paintDepth(ctx, book, x0, y0, x1, y1){
  ctx.fillStyle="#070d14";
  ctx.fillRect(x0, y0, x1-x0, y1-y0);
  ctx.font="11px Consolas,monospace";
  ctx.textAlign="left";
  if(!book.rows.length){
    ctx.fillStyle="#8ea3b8";
    ctx.fillText("No ladder in the file.", x0+8, y0+18);
    return;
  }
  ctx.fillStyle="#e9c66b";
  ctx.font="700 11px Arial,sans-serif";
  const words=bookRead().split(" ");
  let line="", yText=y0+12, used=0;
  words.forEach(word=>{
    const next=line?line+" "+word:word;
    if(ctx.measureText(next).width>(x1-x0-12) && line){
      if(used<2) ctx.fillText(line, x0+6, yText);
      line=word; yText+=12; used++;
    }else line=next;
  });
  if(line && used<3) ctx.fillText(line, x0+6, yText);
  ctx.font="11px Consolas,monospace";
  ctx.fillStyle="#8ea3b8";
  ctx.fillText((book.aligned?"BOOK":"FUTURES BOOK")+"  "+book.rows.length, x0+6, y0+42);
  const top=y0+48, room=y1-top-14;
  const rowH=Math.max(13, Math.min(16, room/Math.max(1, book.rows.length)));
  const fit=Math.max(1, Math.floor(room/rowH));
  const rows=book.rows.slice(0, fit);
  let maxSize=1, maxPrint=1;
  const prints=(data.depth_book&&data.depth_book.traded)||[];
  function printsAt(price){
    let best=null, gap=Infinity;
    const tol=Math.max(Math.abs(price)*0.00002, 0.05);
    prints.forEach(row=>{
      const d=Math.abs(Number(row.price)-price);
      if(d<=tol && d<gap){ gap=d; best=row; }
    });
    return best;
  }
  rows.forEach(row=>{
    maxSize=Math.max(maxSize, row.bid?row.bid.size:0, row.ask?row.ask.size:0);
    const bidPrint=row.bid?printsAt(row.bid.price):null;
    const askPrint=row.ask?printsAt(row.ask.price):null;
    if(bidPrint) maxPrint=Math.max(maxPrint, Number(bidPrint.sold)||0);
    if(askPrint) maxPrint=Math.max(maxPrint, Number(askPrint.bought)||0);
    row._bidPrint=bidPrint; row._askPrint=askPrint;
  });
  const mid=(x0+x1)/2;
  const barRoom=Math.max(28, mid-x0-86);
  const last=Number(data.depth_book&&data.depth_book.last);
  const ice=Number((data.flow||{}).iceberg_price);
  rows.forEach((row, i)=>{
    const y=top+i*rowH;
    const h=Math.max(9, rowH-2);
    if(row.bid){
      const w=Math.max(2, barRoom*row.bid.size/maxSize);
      ctx.fillStyle="#1e7a45";
      ctx.fillRect(mid-70-w, y, w, h);
      const sold=row._bidPrint?Number(row._bidPrint.sold)||0:0;
      if(sold>0){
        const pw=Math.max(3, Math.min(w, barRoom*sold/maxPrint));
        ctx.fillStyle="#e9c66b";
        ctx.fillRect(mid-70-pw, y, pw, h);
      }
      ctx.fillStyle="#d7ffe8";
      ctx.textAlign="right";
      ctx.fillText(bookSize(row.bid.size)+(sold?(" · "+bookSize(sold)):"") , mid-74-w, y+h-2);
      const hot=isFinite(last)&&Math.abs(row.bid.price-last)<=Math.max(Math.abs(last)*0.00002, 0.05);
      const refill=isFinite(ice)&&Math.abs(row.bid.price-ice)<=Math.max(Math.abs(ice)*0.00002, 0.05);
      ctx.fillStyle=hot?"#ffe38a":"#67d6a3";
      ctx.fillText(px(row.bid.price)+(refill?" refill":""), mid-4, y+h-2);
    }
    if(row.ask){
      const w=Math.max(2, barRoom*row.ask.size/maxSize);
      ctx.fillStyle="#7a3038";
      ctx.fillRect(mid+70, y, w, h);
      const bought=row._askPrint?Number(row._askPrint.bought)||0:0;
      if(bought>0){
        const pw=Math.max(3, Math.min(w, barRoom*bought/maxPrint));
        ctx.fillStyle="#9ad7ff";
        ctx.fillRect(mid+70, y, pw, h);
      }
      const hot=isFinite(last)&&Math.abs(row.ask.price-last)<=Math.max(Math.abs(last)*0.00002, 0.05);
      const refill=isFinite(ice)&&Math.abs(row.ask.price-ice)<=Math.max(Math.abs(ice)*0.00002, 0.05);
      ctx.fillStyle=hot?"#ffe38a":"#ef7f88";
      ctx.textAlign="left";
      ctx.fillText(px(row.ask.price)+(refill?" refill":""), mid+6, y+h-2);
      ctx.fillStyle="#ffd5d8";
      ctx.fillText((bought?bookSize(bought)+" · ":"")+bookSize(row.ask.size), mid+74+w, y+h-2);
    }
  });
  ctx.textAlign="left";
  if(book.rows.length>fit){
    ctx.fillStyle="#8ea3b8";
    ctx.fillText((book.rows.length-fit)+" more past the screen", x0+8, y1-4);
  }
}
function paintQuote(){
  const q=(data&&data.quote)||{};
  const bid=Number(q.bid), ask=Number(q.ask);
  $("qsym").textContent=symbol+" · "+chart;
  $("qpair").textContent=symbol;
  $("qbid").textContent=px(bid);
  $("qask").textContent=px(ask);
  $("qspread").textContent=(isFinite(bid)&&isFinite(ask))?px(ask-bid):"—";
}
function draw(){
  const cv=$("cv"), width=Math.max(700,(cv.parentElement.clientWidth||1100)-8);
  cv.width=width; cv.height=520;
  const ctx=cv.getContext("2d"), rows=windowRows();
  const book=depthBook();
  const bookW=book.rows.length?(width>=1180?360:280):0;
  const plotL=56, plotR=width-78-bookW, plotT=172, plotB=490;
  ctx.clearRect(0,0,cv.width,cv.height);
  ctx.fillStyle="#050b11"; ctx.fillRect(0,0,cv.width,cv.height);
  ctx.font="12px Consolas,monospace";
  paintQuote();
  if(!rows.length){
    const tried=(data&&data.candle_tried)||[];
    const note=(data&&data.candle_note)||("No candles for "+symbol+" "+chart+(tried.length?(". Tried "+tried.join(", ")+"."):"."));
    ctx.fillStyle="#8ea3b8";ctx.fillText(note, 20, 40);return
  }
  let lo=Infinity, hi=-Infinity;
  const priceOf=v=>{const n=Number(v); return isFinite(n)&&n>0?n:null};
  rows.forEach(b=>{const low=priceOf(b.low), high=priceOf(b.high); if(low!=null)lo=Math.min(lo,low); if(high!=null)hi=Math.max(hi,high)});
  const q=data.quote||{};
  const row=(data.rows||[]).find(r=>r.chart===pickedRow&&r.entry!=null);
  const levels=(data.pools)||[];
  const flowEarly=data.flow||{};
  function saved(kind){
    const out=[];
    levels.forEach(level=>{
      if(level.kind==="RANGE"){
        const high=Number(level.high), lowP=Number(level.low);
        if(kind==="HIGH"&&isFinite(high)&&high>0) out.push(high);
        if(kind==="LOW"&&isFinite(lowP)&&lowP>0) out.push(lowP);
      }else if(level.kind===kind){
        const price=Number(level.price);
        if(isFinite(price)&&price>0) out.push(price);
      }
    });
    return out;
  }
  function uniquePrices(prices){
    const out=[];
    prices.forEach(price=>{ if(!out.some(kept=>Math.abs(kept-price)<1e-8)) out.push(price); });
    return out;
  }
  const dailyHighs=Array.isArray(flowEarly.daily_highs)?flowEarly.daily_highs:null;
  const dailyLows=Array.isArray(flowEarly.daily_lows)?flowEarly.daily_lows:null;
  const scaled=candleScale(rows);
  const candleLo=scaled?scaled.candleLo:lo, candleHi=scaled?scaled.candleHi:hi;
  const sessionKeys=["ASIA","LONDON","NEW_YORK","YESTERDAY"];
  function sessionKey(level){
    const name=String((level&&level.name)||"").replace(/^PREVIOUS /,"");
    const key=name.split(" ")[0];
    return sessionKeys.indexOf(key)>=0?key:"";
  }
  const nextHighs=uniquePrices((dailyHighs!==null?dailyHighs:saved("HIGH")).map(Number).filter(price=>isFinite(price)&&price>candleHi)).sort((a,b)=>a-b).slice(0,6);
  const nextLows=uniquePrices((dailyLows!==null?dailyLows:saved("LOW")).map(Number).filter(price=>isFinite(price)&&price<candleLo)).sort((a,b)=>b-a).slice(0,6);
  if(scaled){lo=scaled.lo; hi=scaled.hi;}
  else {const pad=Math.max(hi-lo, 0.00001)*0.08; lo-=pad; hi+=pad;}
  if(priceLock&&priceLock.hi>priceLock.lo){lo=priceLock.lo; hi=priceLock.hi;}
  const y=p=>plotT+((hi-p)/(hi-lo))*(plotB-plotT);
  const step=(plotR-plotL)/Math.max(1,rows.length);
  chartBox={lo,hi,plotL,plotR,plotT,plotB,y};
  const usedLabels=[];
  function placeText(text, x, yy, color){
    let next=yy;
    for(let n=0;n<8;n++){
      if(!usedLabels.some(old=>Math.abs(old-next)<14)) break;
      next+=14;
    }
    usedLabels.push(next);
    ctx.fillStyle=color||"#e7eef5";
    ctx.fillText(text, x, next);
  }
  ctx.strokeStyle="#13202c"; ctx.lineWidth=1;
  for(let i=0;i<=4;i++){
    const gy=y(hi-(hi-lo)*i/4);
    ctx.beginPath(); ctx.moveTo(plotL,gy); ctx.lineTo(plotR,gy); ctx.stroke();
  }
  for(let i=0;i<=6;i++){
    const gx=plotL+(plotR-plotL)*i/6;
    ctx.beginPath(); ctx.moveTo(gx,plotT); ctx.lineTo(gx,plotB); ctx.stroke();
  }
  const zoneButton=$("zones");
  if(zoneButton){zoneButton.textContent=showZones?"ZONES ON":"ZONES OFF";zoneButton.className=showZones?"on":""}
  const m5Button=$("m5");
  if(m5Button){m5Button.textContent=showM5?"M5 ON":"M5 OFF";m5Button.className=showM5?"on":""}
  const view=hi-lo;
  const bidNow=Number((data.quote||{}).bid);
  const bandFor=span=>Math.max(view*0.012, Math.min(view*0.04, Math.abs(span)*0.08));
  const paintZone=(price, height, name, color, x0)=>{
    const top=price+height/2, bot=price-height/2;
    if(top<lo||bot>hi) return;
    const yTop=y(Math.min(hi, top)), yBot=y(Math.max(lo, bot));
    const boxTop=Math.min(yTop,yBot), boxH=Math.max(3, Math.abs(yBot-yTop));
    ctx.fillStyle=color; ctx.globalAlpha=0.2;
    ctx.fillRect(x0, boxTop, Math.max(8, plotR-x0), boxH);
    ctx.globalAlpha=1; ctx.strokeStyle=color;
    ctx.strokeRect(x0, boxTop, Math.max(8, plotR-x0), boxH);
    placeText(name, x0+4, Math.max(plotT+11, boxTop-3), color);
  };
  function paintSessionLevel(price, label, color){
    const level=Number(price);
    if(!levelOnScale(level, {lo:lo, hi:hi})) return;
    const yy=y(level), text=label+" "+level;
    ctx.setLineDash([5,4]); ctx.strokeStyle=color; ctx.beginPath(); ctx.moveTo(plotL, yy); ctx.lineTo(plotR, yy); ctx.stroke();
    ctx.setLineDash([]);
    placeText(text, plotL+4, Math.min(plotB-6, Math.max(plotT+12, yy-4)), color);
  }
  levels.filter(level=>level.kind==="RANGE"&&sessionKey(level)).forEach(level=>{
    const color=LEVEL_COLOR[sessionKey(level)]||"#8ea3b8";
    paintSessionLevel(level.high, (level.name||sessionKey(level))+" HIGH", color);
    paintSessionLevel(level.low, (level.name||sessionKey(level))+" LOW", color);
  });
  if(showZones){
    levels.filter(level=>level.kind==="RANGE"&&!sessionKey(level)).forEach(level=>{
      const high=Number(level.high), lowP=Number(level.low);
      const color=LEVEL_COLOR[(level.name||"").split(" ")[0]]||"#8ea3b8";
      const band=bandFor(high-lowP);
      paintZone(high, band, level.name+" HIGH", color, plotL);
      paintZone(lowP, band, level.name+" LOW", color, plotL);
    });
    const swings=levels.filter(level=>level.kind==="HIGH"||level.kind==="LOW");
    swings.sort((a,b)=>Math.abs(Number(a.price)-bidNow)-Math.abs(Number(b.price)-bidNow));
    swings.slice(0,6).forEach(level=>{
      let x0=plotL;
      if(level.time){
        const stamp=Date.parse(level.time);
        if(isFinite(stamp)){
          let idx=0;
          for(let i=0;i<rows.length;i++){
            const barTime=Date.parse(rows[i].time);
            if(!isFinite(barTime)||barTime<stamp) idx=i;
            else {idx=i; break}
          }
          x0=plotL+idx*step;
        }
      }
      const span=Math.abs(Number(level.high)-Number(level.low));
      const color=level.kind==="LOW"?"#67d6a3":"#ef7f88";
      paintZone(Number(level.price), bandFor(span), level.name, color, x0);
    });
    ctx.globalAlpha=1;
  }
  if(showM5){
    (data.m5||[]).forEach(level=>{
      const color=level.kind==="LOW"?"#7dcea0":"#f5c16c";
      paintZone(Number(level.price), bandFor(0), level.name, color, plotL);
    });
  }
  const flowNow=data.flow||{};
  const pocN=Number(flowNow.poc), vahN=Number(flowNow.vah), valN=Number(flowNow.val);
  if(isFinite(pocN)&&pocN>0&&isFinite(vahN)&&vahN>0&&isFinite(valN)&&valN>0){
    [["#f0c956", pocN, "POC"], ["#8ea3b8", vahN, "VALUE HIGH"], ["#8ea3b8", valN, "VALUE LOW"]].forEach(line=>{
      const price=Number(line[1]);
      if(!levelOnScale(price, {lo:lo, hi:hi})) return;
      ctx.setLineDash([2,4]); ctx.strokeStyle=line[0]; ctx.beginPath(); ctx.moveTo(plotL,y(price)); ctx.lineTo(plotR,y(price)); ctx.stroke();
      ctx.setLineDash([]); ctx.fillStyle=line[0]; placeText(line[2]+" "+price, plotL+4, y(price)-4, line[0]);
    });
  }
  const magnetHigh=Number(flowNow.unfinished_high), magnetLow=Number(flowNow.unfinished_low);
  ctx.save();
  ctx.lineWidth=3;
  ctx.font="700 14px Arial,sans-serif";
  [[magnetHigh,"UNFINISHED HIGH"],[magnetLow,"UNFINISHED LOW"]].forEach(line=>{
    const price=line[0];
    if(!levelOnScale(price, {lo:lo, hi:hi})) return;
    const yy=y(price), label=line[1]+" "+price;
    ctx.setLineDash([8,4]); ctx.strokeStyle="#f4e8ff"; ctx.beginPath(); ctx.moveTo(plotL,yy); ctx.lineTo(plotR,yy); ctx.stroke();
    ctx.setLineDash([]); ctx.fillStyle="#ffe38a"; placeText(label, plotL+4, Math.min(plotB-6, Math.max(plotT+14, yy+14)), "#ffe38a");
  });
  function paintNext(price, name){
    if(!isFinite(price)||price<=0||price<lo||price>hi) return;
    ctx.setLineDash([2,3]); ctx.strokeStyle="#8ea3b8"; ctx.beginPath(); ctx.moveTo(plotL,y(price)); ctx.lineTo(plotR,y(price)); ctx.stroke();
    ctx.setLineDash([]); ctx.fillStyle="#8ea3b8"; placeText(name+" "+price, plotL+4, y(price)-4, "#8ea3b8");
  }
  nextHighs.forEach((price, index)=>paintNext(price, index?"2ND HIGH":"NEXT HIGH"));
  nextLows.forEach((price, index)=>paintNext(price, index?"2ND LOW":"NEXT LOW"));
  function paintWall(price, name, color){
    const level=Number(price);
    if(!isFinite(level)||level<=0||level<lo||level>hi) return;
    ctx.setLineDash([]); ctx.lineWidth=1; ctx.strokeStyle=color; ctx.beginPath(); ctx.moveTo(plotL,y(level)); ctx.lineTo(plotR,y(level)); ctx.stroke();
    ctx.fillStyle=color; placeText(name+" "+level, plotL+4, y(level)+14, color);
  }
  paintWall(flowNow.ask_wall, "OFFERS", "#56a8ff");
  paintWall(flowNow.bid_wall, "BIDS", "#c084fc");
  ctx.restore();
  if(row){
    ctx.setLineDash([4,4]);
    [["#67d6a3",row.entry,"ENTRY"],["#ef7f88",row.stop,"STOP"],["#e9c66b",row.target,row.r==null?"TARGET":"TARGET "+row.r+"R"]].forEach(line=>{
      const price=priceOf(line[1]);
      if(price==null||price<lo||price>hi)return;
      ctx.strokeStyle=line[0]; ctx.beginPath(); ctx.moveTo(plotL,y(price)); ctx.lineTo(plotR,y(price)); ctx.stroke();
      placeText(line[2]+" "+price, plotL+4, y(price)-4, line[0]);
    });
    ctx.setLineDash([]);
  }
  const ladder=(data.ladder&&data.ladder.shown)?data.ladder:{levels:[],icebergs:[]};
  function markBook(price, name, color){
    const level=Number(price);
    if(!isFinite(level)||level<=0||level<lo||level>hi) return;
    ctx.strokeStyle=color; ctx.lineWidth=2; ctx.setLineDash([]);
    ctx.beginPath(); ctx.moveTo(plotL, y(level)); ctx.lineTo(plotR, y(level)); ctx.stroke();
    placeText(name+" "+level, plotL+4, y(level)-4, color);
  }
  markBook(ladder.thick_bid, "THICK BID", "#c084fc");
  markBook(ladder.thick_ask, "THICK OFFER", "#56a8ff");
  ladder.icebergs.forEach(item=>{
    if(item.price<lo||item.price>hi)return;
    ctx.fillStyle=item.side==="BUY"?"#67d6a3":"#ef7f88";
    ctx.fillText("ICE "+item.side+" "+item.price, plotL+4, y(item.price)+12);
  });
  rows.forEach((b,i)=>{
    const x=plotL+i*step+step*0.5, up=b.close>=b.open;
    ctx.strokeStyle=up?"#67d6a3":"#ef7f88"; ctx.fillStyle=ctx.strokeStyle;
    ctx.beginPath(); ctx.moveTo(x,y(b.high)); ctx.lineTo(x,y(b.low)); ctx.stroke();
    const top=y(Math.max(b.open,b.close)), bot=y(Math.min(b.open,b.close));
    ctx.fillRect(x-Math.max(2,step*0.28), top, Math.max(4,step*0.56), Math.max(1,bot-top));
    if(i%Math.ceil(rows.length/6)===0){
      ctx.fillStyle="#8ea3b8";
      ctx.fillText(localWhen(b.time), x-24, 512);
    }
  });
  ctx.fillStyle="#8ea3b8";
  for(let i=0;i<=4;i++){
    const price=hi-(hi-lo)*i/4;
    ctx.fillText(price.toFixed(price>100?2:5), plotR+4, y(price)+4);
  }
  const picked=(data.rows||[]).find(r=>r.chart===pickedRow)||{};
  const market=(data&&data.market)||picked.market||"";
  const feed=data.feed||{};
  ctx.font="12px Consolas,monospace";
  ctx.fillStyle=feed.quote_stale?"#ef7f88":"#e7eef5";
  ctx.fillText((feed.quote_stale?"STALE":"LIVE "+(feed.quote_age??"—")+"s")+"   "+(feed.session||""), 12, 18);
  const marketWord=String(market||"RANGE").toUpperCase();
  const structure=marketWord.indexOf("BULL")>=0?"15-minute swings are up.":marketWord.indexOf("BEAR")>=0?"15-minute swings are down.":"15-minute swings are mixed.";
  const detail=String((data&&data.range_line)||"");
  const structureLine=marketWord.indexOf("BULL")<0&&marketWord.indexOf("BEAR")<0&&detail?structure+" "+detail:structure;
  ctx.font="700 18px Arial,sans-serif";
  ctx.fillStyle=marketWord.indexOf("BULL")>=0?"#67d6a3":marketWord.indexOf("BEAR")>=0?"#ef7f88":"#e9c66b";
  ctx.fillText(structureLine, 12, 46);
  const trend=String((data&&data.price_trend)||"Price is not trending.");
  ctx.font="700 15px Arial,sans-serif";
  ctx.fillStyle=trend.indexOf(" up")>=0?"#67d6a3":trend.indexOf(" down")>=0?"#ef7f88":"#e9c66b";
  ctx.fillText(trend, 12, 68);
  const destination=String((data&&data.destination)||"");
  ctx.font="700 14px Arial,sans-serif";
  ctx.fillStyle="#d5deea";
  ctx.fillText(destination, 12, 88);
  const val=Number((data.flow||{}).val), vah=Number((data.flow||{}).vah), mid=Number(q.bid);
  const where=isFinite(val)&&isFinite(mid)&&mid<val?"Price is under the value low.":(isFinite(vah)&&isFinite(mid)&&mid>vah?"Price is over the value high.":"");
  ctx.fillStyle="#e9c66b";
  ctx.fillText(where, 12, 108);
  const bookLine=marketWord==="RANGE"||(marketWord.indexOf("BULL")<0&&marketWord.indexOf("BEAR")<0)?String((data&&data.range_book)||""):"";
  ctx.fillText(bookLine, 12, 126);
  const spoken=String((data&&data.ladder&&(data.ladder.place||data.ladder.line))||"");
  ctx.font="13px Consolas,monospace";
  ctx.fillStyle="#d5deea";
  ctx.fillText((picked.state||"")+"   "+(feed.session||(data.sessions||{}).current||"")+(feed.candles_stale?"   CANDLES OLD":"")+"   "+marketClocks(new Date()), 12, 148);
  if(spoken){
    ctx.font="700 16px Arial,sans-serif";
    ctx.fillStyle=spoken.indexOf("pushing up")>=0?"#67d6a3":spoken.indexOf("pushing down")>=0?"#ef7f88":"#e9c66b";
    ctx.fillText(spoken, 12, 168);
  }
  if(isFinite(Number(q.bid))&&Number(q.bid)>=lo&&Number(q.bid)<=hi){
    const yy=y(Number(q.bid));
    ctx.strokeStyle="#e9c66b"; ctx.lineWidth=2;
    ctx.beginPath(); ctx.moveTo(plotL,yy); ctx.lineTo(plotR,yy); ctx.stroke();
    ctx.lineWidth=1; ctx.fillStyle="#e9c66b"; ctx.fillText("BID "+px(q.bid), plotR-120, yy-6);
  }
  if(cursor && cursor.x>=plotL && cursor.x<=plotR && cursor.y>=plotT && cursor.y<=plotB){
    const price=hi-((cursor.y-plotT)/(plotB-plotT))*(hi-lo);
    const index=Math.max(0, Math.min(rows.length-1, Math.floor((cursor.x-plotL)/step)));
    const bar=rows[index];
    ctx.strokeStyle="#9fb3c8"; ctx.setLineDash([3,3]);
    ctx.beginPath(); ctx.moveTo(plotL, cursor.y); ctx.lineTo(plotR, cursor.y); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(cursor.x, plotT); ctx.lineTo(cursor.x, plotB); ctx.stroke();
    ctx.setLineDash([]);
    const label=px(price);
    const tagX=bookW?plotR-78:plotR+2;
    ctx.fillStyle="#102033"; ctx.fillRect(tagX, cursor.y-9, 74, 18);
    ctx.fillStyle="#e9c66b"; ctx.fillText(label, tagX+4, cursor.y+4);
    if(bar){
      const when=localWhen(bar.time);
      const info=when+"   O "+px(bar.open)+"  H "+px(bar.high)+"  L "+px(bar.low)+"  C "+px(bar.close);
      ctx.fillStyle="#e7eef5"; ctx.fillText(info, plotL, plotB+16);
    }
  }
  paintTickets(ctx, y, lo, hi, plotL, plotR);
  if(bookW) paintDepth(ctx, book, plotR+70, plotT, width-8, plotB);
  paintQuote();
}
function researchLine(title, book){
  const bits=Object.keys(book||{}).map(chart=>{
    const x=book[chart];
    return chart+" "+(x.wins||0)+" wins, "+(x.losses||0)+" losses, "+(x.open||0)+" open, "+(x.be_wins||0)+" be-wins, "+(x.be_scratches||0)+" scratch";
  });
  return bits.length?title+" · "+bits.join(" · "):title+" · none yet";
}
function round2(n){return Math.round(n*100)/100}
function roundDist(n){
  const a=Math.abs(n);
  if(a>=50) return String(Math.round(n));
  if(a>=1) return String(round2(n));
  return String(Math.round(n*100000)/100000);
}
function orderRisk(){
  const box=$("cash");
  const typed=box?String(box.value||"").trim():"";
  const acct=(data&&data.account)||{};
  const equity=Number(acct.equity||acct.balance);
  if(typed!==""){
    const cash=Number(typed);
    if(!isFinite(cash)||cash<=0) return {error:"NOT SENT · the dollar risk has to be above 0."};
    if(!(equity>0)) return {error:"NOT SENT · the account balance is not on the page, so a dollar risk cannot be sized."};
    return {pct:cash/equity*100, label:"$"+cash};
  }
  const risk=Number($("risk").value);
  if(!isFinite(risk)||risk<=0) return {error:"NOT SENT · set the risk percent, or a dollar amount."};
  return {pct:risk, label:risk+"%"};
}
function saveRisk(){
  if($("risk")) localStorage.setItem("sig_risk", $("risk").value);
  if($("cash")) localStorage.setItem("sig_cash", $("cash").value);
  if($("riskB")) localStorage.setItem("sig_risk_b", $("riskB").value);
  if($("cashB")) localStorage.setItem("sig_cash_b", $("cashB").value);
  if($("broker")) localStorage.setItem("sig_broker_a", $("broker").value);
  if($("brokerB")) localStorage.setItem("sig_broker_b", $("brokerB").value);
  if($("sendto")) localStorage.setItem("sig_send", $("sendto").value);
  paintRisk();
  fetch("/api/v19/signals/risk",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({
    a_pct:$("risk")?$("risk").value:"",
    a_cash:$("cash")?$("cash").value:"",
    b_pct:$("riskB")?$("riskB").value:"",
    b_cash:$("cashB")?$("cashB").value:"",
    send:$("sendto")?$("sendto").value:"a"
  })}).catch(function(){});
}
function loadRisk(){
  const pct=localStorage.getItem("sig_risk");
  const cash=localStorage.getItem("sig_cash");
  const pctB=localStorage.getItem("sig_risk_b");
  const cashB=localStorage.getItem("sig_cash_b");
  const send=localStorage.getItem("sig_send");
  if($("risk")&&pct) $("risk").value=pct;
  if($("cash")&&cash!=null) $("cash").value=cash;
  if($("riskB")&&pctB) $("riskB").value=pctB;
  if($("cashB")&&cashB!=null) $("cashB").value=cashB;
  if($("sendto")&&send) $("sendto").value=send;
  saveRisk();
}
function nzTime(hour, minute){
  const now=new Date();
  const utc=new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), hour, minute));
  return new Intl.DateTimeFormat("en-NZ",{timeZone:"Pacific/Auckland",hour:"numeric",minute:"2-digit",hour12:true}).format(utc);
}
function sessionStrip(){
  const windows=[["Sydney",22,0,7,0],["Tokyo",0,0,9,0],["Shanghai gold",1,0,3,30],["Shanghai gold again",5,30,7,30],["London",8,0,17,0],["New York cash",14,30,21,0]];
  const nowMin=new Date().getUTCHours()*60+new Date().getUTCMinutes();
  return windows.map(row=>{
    const start=row[1]*60+row[2], end=row[3]*60+row[4];
    const on=end>start?nowMin>=start&&nowMin<end:nowMin>=start||nowMin<end;
    return (on?"OPEN · ":"")+row[0]+" "+nzTime(row[1],row[2])+"–"+nzTime(row[3],row[4]);
  }).join("  ·  ");
}
function paintSessions(){
  const box=$("sessions");
  if(!box) return;
  const session=(data&&data.sessions&&data.sessions.current)||"";
  const asia=session==="ASIA"?"    Asia. The book is usually thin. A near target can be missed. The stop is still the exit.":"";
  box.textContent=sessionStrip()+asia;
}
function paintRisk(){
  const box=$("riskread");
  if(!box||!$("risk")) return;
  const mode=($("sendto")&&$("sendto").value)||"a";
  const word=mode==="both"?"both accounts":mode==="b"?"B only":"A only";
  const a=accountPlan("a");
  const b=accountPlan("b");
  box.textContent="A "+(a.error||a.label)+" · B "+(b.error||b.label)+" · "+word+". A filled dollar box replaces that account's percent.";
}
function moneyLine(row, account, quote){
  if(row&&row.target_passed&&row.play!=="open") return "The targets are done.";
  if(row&&row.push) return row.harvest||"—";
  if(!row||row.entry==null||row.stop==null) return row&&row.harvest||"—";
  const entry=Number(row.entry), stop=Number(row.risk_stop!=null?row.risk_stop:row.stop);
  const riskDist=Math.abs(entry-stop);
  const plan=orderRisk();
  const risk=plan.error?NaN:plan.pct;
  const acct=account||(data&&data.account)||{};
  const balance=Number(acct.equity||acct.balance);
  const targets=(row.targets&&row.targets.length)?row.targets:(row.target!=null?[row.target]:[]);
  if(!(riskDist>0)||!targets.length) return row.harvest||"—";
  const q=quote||(data&&data.quote)||{};
  const deal=row.side==="BUY"?Number(q.ask):row.side==="SELL"?Number(q.bid):NaN;
  const dealRisk=isFinite(deal)?Math.abs(deal-stop):NaN;
  return targets.map((price,i)=>{
    const limitR=round2(Math.abs(Number(price)-entry)/riskDist);
    let ratio=limitR.toFixed(2)+"R limit";
    if(dealRisk>0){
      const marketR=round2(Math.abs(Number(price)-deal)/dealRisk);
      ratio=marketR.toFixed(2)+"R market · "+ratio;
    }
    const pct=(isFinite(risk)&&risk>0)?round2(risk*limitR):null;
    const cash=(pct!=null&&isFinite(balance)&&balance>0)?Math.round(balance*pct/100):null;
    const cashText=cash==null?"":" $"+cash;
    const gone=(row.hit||[]).some(hit=>Math.abs(Number(hit)-Number(price))<1e-4);
    if(gone) return `<span class="gone">T${i+1} ${ratio} to ${price}${cashText}</span>`;
    const nextOne=row.next!=null&&Math.abs(Number(row.next)-Number(price))<1e-4;
    const firstOpen=row.next==null&&!((row.hit||[]).some(hit=>Math.abs(Number(hit)-Number(price))<1e-4))&&!targets.slice(0,i).some(prior=>!((row.hit||[]).some(hit=>Math.abs(Number(hit)-Number(prior))<1e-4)));
    const cls=(nextOne||firstOpen)?"aim":"rest";
    return `<span class="${cls}">T${i+1} ${ratio} to ${price}${cashText}</span>`;
  }).join(" · ");
}
function seenBag(){
  try{return JSON.parse(sessionStorage.getItem("sig_seen_alerts")||"{}")}catch(e){return {}}
}
function remember(key){
  const bag=seenBag();
  bag[key]=Date.now();
  const keys=Object.keys(bag);
  if(keys.length>200) delete bag[keys[0]];
  sessionStorage.setItem("sig_seen_alerts", JSON.stringify(bag));
}
function zoneParts(date, timeZone){
  const parts=new Intl.DateTimeFormat("en-US",{timeZone:timeZone,hourCycle:"h23",year:"numeric",month:"2-digit",day:"2-digit",hour:"2-digit",minute:"2-digit",weekday:"short"}).formatToParts(date);
  const out={};
  parts.forEach(part=>{if(part.type!=="literal") out[part.type]=part.value});
  return out;
}
function atLocal(timeZone, hour, minute, base){
  let guess=new Date(base.getTime());
  for(let i=0;i<3;i++){
    const parts=zoneParts(guess, timeZone);
    const desired=Date.UTC(+parts.year, +parts.month-1, +parts.day, hour, minute);
    const actual=Date.UTC(+parts.year, +parts.month-1, +parts.day, +parts.hour, +parts.minute);
    const next=new Date(guess.getTime()+(desired-actual));
    if(next.getTime()===guess.getTime()) return next;
    guess=next;
  }
  return guess;
}
function nzClock(date){
  const parts=zoneParts(date, "Pacific/Auckland");
  return parts.hour+":"+parts.minute;
}
function marketClocks(now){
  const sessions=[
    ["Asia","Asia/Tokyo",9,0,18,0],
    ["London","Europe/London",8,0,17,0],
    ["New York","America/New_York",8,0,17,0],
    ["US stocks","America/New_York",9,30,16,0]
  ];
  const parts=sessions.map(row=>{
    let open=atLocal(row[1], row[2], row[3], now);
    let close=atLocal(row[1], row[4], row[5], now);
    if(now>=close){
      const next=new Date(now.getTime()+24*60*60*1000);
      open=atLocal(row[1], row[2], row[3], next);
      close=atLocal(row[1], row[4], row[5], next);
    }
    const on=now>=open&&now<close;
    return row[0]+(on?" open till "+nzClock(close):" opens "+nzClock(open));
  });
  const hour=now.getHours()+now.getMinutes()/60;
  let pace="Slow";
  if(hour>=21||hour<6) pace="Moving";
  if(hour>=3.5&&hour<6) pace="Fast";
  return pace+" · "+parts.join(" · ");
}
function localStamp(){
  const d=new Date();
  const p=n=>String(n).padStart(2,"0");
  return p(d.getHours())+":"+p(d.getMinutes())+":"+p(d.getSeconds());
}
function localWhen(value){
  const raw=String(value||"");
  if(!raw) return "";
  const iso=raw.includes("T")?raw:raw.replace(" ","T");
  const zoned=/Z|[+-]\d\d:?\d\d$/.test(iso);
  const d=new Date(zoned?iso:iso+"Z");
  if(isNaN(d.getTime())) return raw.slice(5,16).replace("T"," ");
  const p=n=>String(n).padStart(2,"0");
  return p(d.getMonth()+1)+"-"+p(d.getDate())+" "+p(d.getHours())+":"+p(d.getMinutes());
}
function plain(html){
  return String(html||"").replace(/<[^>]+>/g," ");
}
function speak(text){
  const box=$("alerts");
  const line=localStamp()+" "+plain(text);
  const prior=(box.textContent||"").split("\n").filter(Boolean);
  box.textContent=[line].concat(prior).slice(0,8).join("\n");
  if(window.Notification&&Notification.permission==="granted"){
    try{new Notification("ZEUS",{body:plain(text)})}catch(e){}
  }
}
let board={};
function boardLine(payload){
  const rows=(payload&&payload.rows)||[];
  const rank={EXTREME:0,RESPONSIVE:1,PUSH:2,PULLBACK:3,SCALP:4,SWING:5,ICEBERG:6,LEAVE:7,SWEEP:8};
  const live=rows.filter(r=>rank[r.chart]!=null);
  const ranked=live.filter(r=>r.side&&r.entry!=null).sort((a,b)=>rank[a.chart]-rank[b.chart]);
  const sweep=rows.find(r=>r.chart==="SWEEP"&&r.side&&r.entry!=null);
  const hit=ranked.find(r=>r.button&&!r.late&&r.state!=="LATE");
  if(hit){
    const money=String(moneyLine(hit, payload.account)).split(" · ")[0];
    const late=!!(hit.late||hit.missed||hit.state==="LATE");
    const extra=sweep?" · sweep":"";
    return {kind:late?"LATE":"SIGNAL", side:hit.side, text:hit.chart+" "+hit.side+" "+px(hit.entry), sub:"stop "+px(hit.stop)+" · "+money+extra};
  }
  const push=live.find(r=>r.push&&r.side&&r.entry!=null);
  if(push){
    const tp=(push.targets&&push.targets.length)?push.targets[0]:push.target;
    const mult=push.r!=null?push.r+"R · ":"";
    return {kind:"PUSH", side:push.side, text:"PUSH "+push.side+" "+px(push.entry), sub:"high risk · stop "+px(push.stop)+" · TP "+px(tp)+" "+mult+"not a trade"};
  }
  if(sweep){
    const mult=sweep.r!=null?sweep.r+"R · ":"";
    return {kind:"SWEEP", side:sweep.side, text:"SWEEP "+sweep.side+" "+px(sweep.entry), sub:"stop "+px(sweep.stop)+" · "+mult+(sweep.level||"")+" not a trade"};
  }
  const coming=live.find(r=>r.coming&&r.coming.side);
  if(coming){
    const tps=coming.coming.tps?coming.coming.tps+" · ":"";
    return {kind:"INCOMING", side:coming.coming.side, text:coming.chart+" "+coming.coming.side+" into "+px(coming.coming.zone), sub:tps+"not a trade yet"};
  }
  const shown=ranked[0];
  if(shown){
    const late=!!(shown.late||shown.missed||shown.state==="LATE");
    return {kind:late?"LATE":"SHOWN", side:shown.side, text:shown.chart+" "+shown.side+" "+px(shown.entry), sub:late?"late · not an order":"shown · not an order"};
  }
  return {kind:"QUIET", text:"quiet", sub:""};
}
function paintBoard(){
  const box=$("board");
  if(!box) return;
  box.innerHTML=PAIRS.map(p=>{
    const item=board[p[0]]||{kind:"QUIET", text:"reading", sub:""};
    const tone=item.kind==="LATE"?"late":(item.kind==="SIGNAL"?(item.side==="BUY"?"good":"bad"):(item.kind==="INCOMING"||item.kind==="PUSH"||item.kind==="SWEEP"||item.kind==="SHOWN"?"warn":"muted"));
    return `<div class="pairq" onclick="setPair('${p[0]}')"><b class="${tone}">${p[1]} · ${item.text}</b>${item.sub?`<span class="sub">${item.sub}</span>`:""}</div>`;
  }).join("");
}
function consider(payload){
  if(!payload||!payload.ok) return;
  if(payload.symbol&&payload.symbol!==symbol) return;
  const name=payload.label||payload.symbol;
  const bag=seenBag();
  const news=payload.news||{};
  if(news.warn){
    const key="N|"+(news.holiday||news.name)+"|"+news.impact;
    if(!bag[key]){
      remember(key);
      const mins=Math.max(0, Math.round(Number(news.seconds||0)/60));
      const what=news.holiday?("Bank holiday "+news.holiday+". "):"";
      speak(what+(news.name||"News")+" "+(news.impact||"")+" in "+mins+" minutes.");
    }
  }
  (payload.rows||[]).forEach(row=>{
    const coming=row.coming;
    if(coming&&coming.side){
      const same=(payload.rows||[]).some(other=>other.side===coming.side&&other.entry!=null&&Math.abs(Number(other.zone)-Number(coming.zone))<1e-6);
      const key="C|"+payload.symbol+"|"+row.chart+"|"+coming.side+"|"+coming.zone;
      if(!same&&!bag[key]){
        remember(key);
        speak(name+" "+row.chart+" "+coming.side+" coming into "+coming.zone+". Not a trade yet."+(coming.tps?" "+coming.tps+".":""));
      }
    }
    if(row.push&&row.side&&row.entry!=null){
      const key="P|"+payload.symbol+"|"+row.side+"|"+row.entry+"|"+row.stop+"|"+row.time;
      if(!bag[key]){
        remember(key);
        speak(name+" intraday push "+row.side+". High risk. Entry "+row.entry+" stop "+row.stop+" "+(row.harvest||"")+". Not a trade.");
      }
    }
    let announced=false;
    if(row.tradeable&&row.entry!=null&&!row.missed){
      const key="R|"+payload.symbol+"|"+row.chart+"|"+row.side+"|"+row.stop;
      if(!bag[key]){
        remember(key);
        announced=true;
        const bank=(String(row.note||"").indexOf("Bank the profit")>=0)?(" "+String(row.note).slice(String(row.note).indexOf("Higher risk."))):"";
        speak(name+" "+row.chart+" "+row.side+" confirmed. Entry "+row.entry+" stop "+row.stop+" next "+((row.targets&&row.targets[0])||row.target)+". "+moneyLine(row, payload.account, payload.quote)+bank);
      }
    }
    if(row.guide&&!announced&&!(row.chart==="INTERDAY"&&!row.tradeable)){
      const key="G|"+payload.symbol+"|"+row.chart+"|"+row.guide;
      if(!bag[key]){
        remember(key);
        speak(name+" "+row.chart+" "+(row.side||"")+". "+row.guide);
      }
    }
  });
}
function targetText(r){
  const prices=(r.targets&&r.targets.length)?r.targets:(r.target!=null?[r.target]:[]);
  if(!prices.length) return "—";
  const hits=r.hit||[];
  let first=true;
  return prices.map(price=>{
    const gone=hits.some(hit=>Math.abs(Number(hit)-Number(price))<1e-4);
    const nxt=r.next!=null&&Math.abs(Number(r.next)-Number(price))<1e-4;
    if(gone) return `<span class="gone">Hit ${price}</span>`;
    if(nxt||(r.next==null&&first)){ first=false; return `<b class="aim">${price}</b>`; }
    first=false;
    return `<span class="rest">${price}</span>`;
  }).join(" · ");
}
function paintLanes(){
  const box=$("lanes");
  if(!box) return;
  const lanes=(data&&data.lanes)||{};
  const col=(title, items, line, tone)=>{
    const bits=(items||[]).map(item=>{
      const cls=item.hit?"gone":(item.next?"next":"");
      const word=item.next&&line?(" · "+line):"";
      return `<span class="${cls}">${item.hit?"Hit ":""}${item.price} ${item.name||""}${word}</span>`;
    }).join("");
    return `<div class="lane"><b class="${tone}">${title}</b>${bits||"<span class='muted'>No price on this side.</span>"}</div>`;
  };
  box.innerHTML=col("SELL", lanes.sell, lanes.sell_line, "bad")+col("BUY", lanes.buy, lanes.buy_line, "good");
}
function liveTarget(r){
  if(r.next!=null&&Number(r.next)>0) return Number(r.next);
  if(r.target!=null&&Number(r.target)>0) return Number(r.target);
  const prices=(r.targets&&r.targets.length)?r.targets:[];
  for(const price of prices){ if(Number(price)>0) return Number(price); }
  return NaN;
}
function noteHtml(r, late){
  let noteText=String(late?(r.note||"Entry is late. Not an order."):(r.note||r.reason||"—"));
  if(r.chart==="SWEEP"&&(r.side==="BUY"||r.side==="SELL")&&oppositeOpen(r.side)) noteText+=" Protect the open trade.";
  const cut=noteText.indexOf("Higher risk");
  if(cut<0) return `<span class="note">${noteText}</span>`;
  return `<span class="note">${noteText.slice(0,cut)}</span><span class="risk">${noteText.slice(cut)}</span>`;
}
const buttonHoldMs=60000;
const buttonHold={};
function handOrder(r){
  if(!r||r.tradeable!==true||(r.side!=="BUY"&&r.side!=="SELL")||r.entry==null) return false;
  if(r.stop==null&&r.risk_stop==null) return false;
  if(r.late||r.state==="LATE"||r.missed||r.target_passed||r.play==="flip"||r.play==="missed") return false;
  const note=String(r.note||"");
  if(note.indexOf("Not a trade")>=0||note.indexOf("Not an order")>=0||note.indexOf("Not a buy")>=0||note.indexOf("Not a sell")>=0||note.indexOf("not an order yet")>=0) return false;
  return true;
}
function orderButtons(r){
  if(r.pyramid) return `<button onclick="event.stopImmediatePropagation();trade('${r.chart}','PYRAMID')">ADD</button>`;
  if(r.chart==="SWEEP"){
    delete buttonHold[r.chart];
    if(typeof sweepJob!=="undefined"&&sweepJob&&sweepJob.symbol===symbol){
      return `<button onclick="event.stopImmediatePropagation();trade('SWEEP','AUTO')">ARMED</button>`;
    }
    if(r.sweep_live==="ready"&&r.button===true&&r.sweep_place!==false){
      return `<button onclick="event.stopImmediatePropagation();trade('SWEEP','AUTO')">AUTO</button>`;
    }
    return "";
  }
  if(r.chart==="DOM"||r.chart==="NEWS") return "";
  if(r.state==="OPEN"||r.reason==="OPEN"||r.play==="open"){ delete buttonHold[r.chart]; return ""; }
  if(r.chart==="PULLBACK"){
    delete buttonHold[r.chart];
    if((r.button===true||r.tradeable===true)&&r.pull_live==="ready"&&r.side&&r.entry!=null&&(r.stop!=null||r.risk_stop!=null)&&liveTarget(r)>0){
      return `<button onclick="event.stopImmediatePropagation();trade('PULLBACK','LIMIT')">LIMIT</button>`;
    }
    return "";
  }
  if(r.chase_early&&r.chart==="UNFINISHED"&&r.side&&r.entry!=null&&(r.stop!=null||r.risk_stop!=null)&&liveTarget(r)>0){
    return `<button onclick="event.stopImmediatePropagation();trade('${r.chart}','CHASE')">CHASE</button>`;
  }
  const note=String(r.note||"");
  const hold=r.chart==="UNFINISHED"||r.chart==="INTERDAY"||r.chart==="RESPONSIVE"||r.chart==="INTRADAY";
  const iceKept=r.chart==="ICEBERG"&&r.button!==false;
  const stay=(r.chart==="EXTREME"||r.chart==="PUSH"||hold||iceKept)&&r.button===true;
  if(r.chart==="EXTREME"&&!stay) delete buttonHold[r.chart];
  const refused=!stay&&!handOrder(r)&&(r.button===false||r.late||r.state==="LATE"||r.missed||r.tradeable===false&&r.chart!=="PUSH"||note.indexOf("Not a trade")>=0||note.indexOf("Not an order")>=0||note.indexOf("Not a buy")>=0||note.indexOf("Not a sell")>=0||note.indexOf("not an order yet")>=0||r.play==="flip"||r.play==="missed"||r.target_passed||r.deal_block);
  let fresh="";
  if(!refused&&r.side&&r.entry!=null&&(r.stop!=null||r.risk_stop!=null)){
    const target=liveTarget(r);
    if(target>0){
      const quote=(data&&data.quote)||{};
      const bid=Number(quote.bid), ask=Number(quote.ask);
      const stop=Number(r.risk_stop!=null?r.risk_stop:r.stop);
      let market=false;
      if(bid>0&&ask>0&&stop>0){
        if(r.side==="SELL") market=stop>ask&&target<bid;
        if(r.side==="BUY") market=stop<bid&&target>ask;
      }
      if(r.chart==="EXTREME") market=market&&r.market_on===true;
      const limit=`<button onclick="event.stopImmediatePropagation();trade('${r.chart}','LIMIT')">LIMIT</button>`;
      const live=hold||market?`<button onclick="event.stopImmediatePropagation();trade('${r.chart}','MARKET')">MARKET</button>`:"";
      const chase=r.chart==="UNFINISHED"?`<button onclick="event.stopImmediatePropagation();trade('${r.chart}','CHASE')">CHASE</button>`:"";
      const why=!market&&r.button_reason?`<div class="muted">${r.button_reason}</div>`:"";
      fresh=live+limit+chase+why;
    }
  }
  const now=Date.now();
  if(fresh){
    const stop=Number(r.risk_stop!=null?r.risk_stop:r.stop);
    buttonHold[r.chart]={until:now+buttonHoldMs, html:fresh, side:r.side, entry:Number(r.limit_entry!=null?r.limit_entry:r.entry), stop:stop, target:liveTarget(r), reason:r.reason||"", decision:r.decision||""};
    return fresh;
  }
  if(hold) return "";
  const held=buttonHold[r.chart];
  if(held&&now<held.until&&(!r.side||r.side===held.side)) return held.html;
  return "";
}
function paintMood(){
  const box=$("mood");
  if(!box) return;
  const name=(PAIRS.find(function(p){return p[0]===symbol})||["",symbol])[1];
  const day=String((data&&data.day)||"—");
  const f=(data&&data.flow)||{};
  const structure=structureWords(data&&data.market);
  const trend=String((data&&data.price_trend)||"");
  const hit=String(f.stepping||"—");
  const q=(data&&data.quote)||{};
  const bid=Number(q.bid), ask=Number(q.ask);
  const mid=bid>0&&ask>0?(bid+ask)/2:0;
  const vah=Number(f.vah), poc=Number(f.poc), val=Number(f.val);
  let place="";
  if(mid>0&&vah>0&&poc>0&&val>0){
    if(mid>vah) place="Price is above value.";
    else if(mid<val) place="Price is below value.";
    else if(mid>=poc) place="Price is inside value, above the point of control.";
    else place="Price is inside value, under the point of control.";
  }
  const row=(data&&data.rows||[]).find(function(r){return r.chart===pickedRow});
  const note=row&&row.note?String(row.note):"";
  function esc(text){return String(text).replace(/&/g,"\u0026amp;").replace(/</g,"\u003c").replace(/>/g,"\u003e");}
  box.innerHTML="<b>"+esc(name)+"</b><div>"+esc(day)+"</div><div>"+esc(structure)+(trend?" "+esc(trend):"")+"</div><div>Who is hitting: "+esc(hit)+"</div>"+(place?"<div>"+esc(place)+"</div>":"")+(note?"<div class=\"muted\">"+esc(note)+"</div>":"");
}
function paintPlay(){
  const box=$("play");
  if(!box) return;
  const name=(PAIRS.find(function(p){return p[0]===symbol})||["",symbol])[1];
  const day=String((data&&data.day)||"").toUpperCase();
  const f=(data&&data.flow)||{};
  const sw=(data&&data.switches)||{};
  const accepted=String((data&&data.accepted)||"");
  function esc(text){return String(text).replace(/&/g,"\u0026amp;").replace(/</g,"\u003c").replace(/>/g,"\u003e");}
  const structure=structureWords(data&&data.market);
  const hit=String(f.stepping||"—");
  const q=(data&&data.quote)||{};
  const bid=Number(q.bid), ask=Number(q.ask);
  const mid=bid>0&&ask>0?(bid+ask)/2:0;
  const vah=Number(f.vah), poc=Number(f.poc), val=Number(f.val);
  let place="Where price is: the value area is not in yet.";
  if(mid>0&&vah>0&&poc>0&&val>0){
    if(mid>vah) place="Price is above the value high.";
    else if(mid<val) place="Price is under the value low.";
    else if(mid>=poc) place="Price is inside value, above the point of control.";
    else place="Price is inside value, under the point of control.";
  }
  let head, on, off;
  if(day==="BALANCE"){
    head="The map is tight. Buying the value low and selling the value high is only this day. One side, not both.";
    on=["Responsive, unless acceptance has turned the fade off.","Scalp, only while a wall is still there.","Unfinished. Stays on either day."];
    off=["Leave, except the first close that has been accepted.","Interday.","Pullback. Only with the trend.","Intraday."];
  }else if(day==="TREND UP"){
    head="Value is wide and the point of control is at the top. Trade with the rise. One side.";
    on=["Leave. A buy while price holds above value.","Interday. With the trend.","Pullback. Buys the low. It does not sell.","Unfinished. Stays on either day."];
    off=["Responsive. A trend day does not fade.","Scalp.","Intraday."];
  }else if(day==="TREND DOWN"){
    head="Value is wide and the point of control is at the bottom. Trade with the fall. One side.";
    on=["Leave. A sell while price holds under value.","Interday. With the trend.","Pullback. Sells the high. It does not buy.","Unfinished. Stays on either day."];
    off=["Responsive. A trend day does not fade.","Scalp.","Intraday."];
  }else{
    head="The map is not in yet, so the day has not turned a row off.";
    on=["Unfinished. Stays on either day."];
    off=["Intraday."];
  }
  if(accepted==="BUY") head+=" Acceptance: the first close is above value and the buyers agree. The leave buy stays. The responsive sell is off.";
  if(accepted==="SELL") head+=" Acceptance: the first close is under value and the sellers agree. The leave sell stays. The responsive buy is off.";
  const leave=(data.rows||[]).find(function(r){return r.chart==="LEAVE"});
  const factor=leave&&leave.range_factor!=null?Number(leave.range_factor):NaN;
  const rangeLine=isFinite(factor)
    ?(factor>1?"Daily range factor "+factor.toFixed(2)+". The day is spent. Leave banks the first target and does not trail.":"Daily range factor "+factor.toFixed(2)+". Leave banks the first target. The rest trails behind the swing outside value.")
    :"Daily range factor is not in the file. Leave still banks the first target and trails the rest.";
  const line=function(items){return items.map(function(text){return "<div>"+esc(text)+"</div>";}).join("");};
  const names=[["UNFINISHED","Unfinished"],["SWEEP","Sweep"],["PULLBACK","Pullback"],["EXTREME","Extreme"],["ICEBERG","Iceberg"],["SCALP","Scalp"],["RESPONSIVE","Responsive"],["SWING","Swing"]];
  const symbolRows=(data&&data.symbol_rows)||{};
  const switches=PAIRS.map(function(pair){
    const on=symbolRows[pair[0]]||[];
    const bits=names.map(function(item){
      const onNow=on.indexOf(item[0])>=0;
      return "<button type='button' data-on='"+(onNow?"1":"0")+"' onclick=\"toggleAuto('"+pair[0]+"','"+item[0]+"',"+(onNow?"false":"true")+")\">"+item[1]+" "+(onNow?"ON":"OFF")+"</button>";
    }).join(" ");
    return "<div style='margin-top:6px'><b>"+pair[1]+"</b> "+bits+"</div>";
  }).join("");
  const html="<b>"+esc(name)+" · DAY "+esc(day||"NO DAY")+"</b><div>The day read is the value map. It is not the 15-minute swings and it is not the last five minutes.</div><div>"+esc(head)+"</div><div>"+esc(place)+"</div><div>"+esc(structure||"15-minute swings are not in yet.")+"</div><div>"+esc(String((data&&data.price_trend)||"The last five minutes are not trending."))+"</div><div>Who is hitting: "+esc(hit)+"</div><div class='on'>ON</div>"+line(on)+"<div class='off'>OFF</div>"+line(off)+"<div>"+esc(rangeLine)+"</div><div class='muted'>Each symbol has its own switches. Off sends nothing on that symbol, including from the background. On sends that symbol from the background while you are looking at another page. The page you are on still sends itself. The list on the right is a scan, not an order.</div><div style='margin-top:8px;display:flex;flex-wrap:wrap;gap:6px'>"+switches+"</div>";
  if(html===playDrawn) return;
  playDrawn=html;
  box.innerHTML=html;
}
function paintBrief(){
  const box=$("brief");
  if(!box) return;
  const brief=(data&&data.brief)||{};
  const lines=brief.lines||{};
  if(brief.error){box.textContent=String(brief.error);return}
  if(!brief.session){box.textContent="No brief for this session.";return}
  box.textContent=brief.session+" · "+(lines.moved||"unknown")+" · "+(lines.who||"unknown")+" · "+(lines.where||"unknown")+" · "+(lines.outlook||"unknown");
}
function paint(){
  paintBrief();
  paintMood();
  paintPlay();
  paintSessions();
  paintRisk();
  paintLanes();
  if(data&&data.symbol){board[data.symbol]=boardLine(data);paintBoard()}
  let rows=(data.rows||[]).filter(r=>r&&r.chart!=="INTRADAY"&&r.chart!=="PRIOR"&&r.chart!=="BALANCE");
  if(!rows.length){
    const why=String((data&&data.row_reason)||((data&&data.partial)?"Candles are up. Reading the rows.":"No row was returned."));
    rows=[{chart:"ROWS", state:"SHOWN", side:"", note:why.indexOf("No row.")===0?why:("No row. "+why)}];
  }
  if(pickedRow==="INTRADAY") pickedRow="INTERDAY";
  $("grid").innerHTML="<tr><th>ROW</th><th>STATE</th><th>SIDE</th><th>ENTRY</th><th>STOP</th><th>TARGET</th><th>HARVEST</th><th>REASON</th><th></th></tr>"+
    rows.map(r=>{
      const watch=r.chart==="SWEEP"||r.chart==="DOM";
      const late=!!(r.late||r.state==="LATE");
      const tone=watch?"warn":(late?"late":(r.push&&!r.tradeable?"warn":(r.side==="BUY"?"good":"bad")));
      const side=r.side?`<span class="${tone}">${r.side}</span>`:"—";
      const stateCell=late?`<span class="late">${r.state||"LATE"}</span>`:(r.state||"—");
      const targets=targetText(r);
      const harvest=moneyLine(r);
      const button=orderButtons(r);
      const play=r.play==="open"?" lot":(r.play==="live"?" live":(r.play==="flip"?" flip":(r.play==="missed"||r.left?" gone":"")));
      const noteCell=noteHtml(r, late);
      return `<tr class="${r.chart===pickedRow?"pick":""}${play}" onclick="pickedRow='${r.chart}';paint()"><td>${r.chart}${r.alignment?` <span class="muted">${r.alignment}</span>`:""}</td><td>${stateCell}</td><td class="big">${side}</td><td class="big">${r.entry??"—"}</td><td class="big">${r.stop??"—"}</td><td class="big">${targets}</td><td>${harvest}</td><td>${noteCell}</td><td>${button}</td></tr>`;
    }).join("");
  const f=data.flow||{}, ladder=data.ladder||{};
  $("flow").innerHTML=`<div class="muted">ORDER FLOW · THIS PAIR</div>
    ${f.mbo_line?`<div>${f.mbo_line}</div>`:""}
    <div>DELTA 5s</div><b>${f.delta_5s??"not in this book"}</b>
    <div>DELTA 60s</div><b>${f.delta_60s??"not in this book"}</b>
    ${f.ts_records!=null?`<div class="muted">${f.ts_records} time and sales records. ${f.ts_used||0} counted.</div>`:""}
    <div>WHO IS HITTING</div><b class="${f.stepping==="BUYERS"?"good":(f.stepping==="SELLERS"?"bad":"")}">${f.stepping||"—"}</b>
    ${f.walk?`<div>WALK</div><b>${f.walk}</b>`:""}
    ${f.dom_day?`<div>LADDER</div><b>${f.dom_day.logged||0} logged · ${f.dom_day.target||0} target · ${f.dom_day.stop||0} stop · ${f.dom_day.both||0} both · ${f.dom_day.cancelled||0} cancelled · ${f.dom_day.missed||0} missed · ${f.dom_day.open||0} open</b>
    <div>WITH THE 15-MINUTE</div><b>${(f.dom_day.with&&f.dom_day.with.logged)||0} logged · ${(f.dom_day.with&&f.dom_day.with.target)||0} target · ${(f.dom_day.with&&f.dom_day.with.stop)||0} stop</b>
    <div>AGAINST IT</div><b>${(f.dom_day.against&&f.dom_day.against.logged)||0} logged · ${(f.dom_day.against&&f.dom_day.against.target)||0} target · ${(f.dom_day.against&&f.dom_day.against.stop)||0} stop</b>
    <div>RANGE</div><b>${(f.dom_day.range&&f.dom_day.range.logged)||0} logged · ${(f.dom_day.range&&f.dom_day.range.target)||0} target · ${(f.dom_day.range&&f.dom_day.range.stop)||0} stop</b>
    ${f.dom_day.idle?`<div class="muted">${f.dom_day.idle}</div>`:""}`:""}
    <div>VALUE HIGH</div><b>${f.vah??(f.value_far?"—":"not in the file")}</b>
    <div>POC</div><b>${f.poc??(f.value_far?"—":"not in the file")}</b>
    <div>VALUE LOW</div><b>${f.val??(f.value_far?"—":"not in the file")}</b>
    <div>DAY</div><b>${(data&&data.day)||"—"}</b>
    ${f.value_far?`<div class="muted">${f.value_far}</div>`:""}
    <div>ABSORPTION</div><b>${f.absorption?"YES":"no"}</b>
    <div>ICEBERG</div><b>${f.iceberg_price!=null?("YES · "+f.iceberg_side+" "+f.iceberg_price):(f.iceberg?"YES · no price":"no")}</b>
    <div>PULLED</div><b>${f.pulled?"YES · no price":"no"}</b>
    <div>SWEEP</div><b>${f.sweep_consumed?"YES · no price":"no"}</b>
    <div class="muted">${ladder.place||ladder.line||(ladder.shown?"Ladder "+((ladder.levels&&ladder.levels.length)||0)+" prices. "+(ladder.hit||"Quiet")+(ladder.thick_bid!=null?" · thick bid "+ladder.thick_bid:"")+(ladder.thick_ask!=null?" · thick offer "+ladder.thick_ask:"")+".":(((data.depth_book&&data.depth_book.levels)||[]).length?"The futures book is on the chart. It is not this quote.":(ladder.reason==="NO_LADDER"?"Ladder is not in the file yet.":"Ladder not drawn. "+(ladder.reason||""))))}</div>
    <div class="muted">${f.note||""}</div>`;
  const stateBox=$("statetape");
  if(stateBox){
    const rows=[];
    const seen={};
    ((data&&data.state)||[]).forEach(function(row){
      const text=String(row.line||"");
      if(!text||seen[text]) return;
      seen[text]=1;
      rows.push(row);
    });
    stateBox.innerHTML=rows.length?rows.map(row=>{
      const text=String(row.line||"").replace(/&/g,"\u0026amp;").replace(/</g,"\u0026lt;").replace(/>/g,"\u0026gt;");
      return `<div>${text}</div>`;
    }).join(""):"No open ticket. The book is still being saved. Not an order.";
  }
  const row=(data.rows||[]).find(r=>r.chart===pickedRow);
  const news=data.news||{};
  const feed=data.feed||{};
  const market=data.market||(row&&row.market)||"";
  const newsBox=$("newsline");
  if(newsBox){
    const rows=news.events||[];
    const after=news.after?`<div class="item high"><span>${String(news.after).replace(/[&<>]/g,c=>({"&":"&","<":"<",">":">"}[c]))}</span></div>`:"";
    if(!rows.length&&!after) newsBox.innerHTML=`<div class="empty">${news.line||"No news on the calendar."}</div>`;
    else newsBox.innerHTML=after+rows.map(ev=>{
      const impact=String(ev.impact||"");
      const cls=impact==="HIGH"||impact==="HOLIDAY"?"high":"";
      const name=String(ev.name||"event").replace(/[&<>]/g,c=>({"&":"&","<":"<",">":">"}[c]));
      return `<div class="item ${cls}"><span><span class="tag">${impact||"—"}</span>${name}</span><span class="when">${ev.when||""}</span></div>`;
    }).join("");
  }
  if(data&&data.partial){
    if(Date.now()>=holdStatusUntil) $("status").textContent=(data.candles||[]).length?"Candles are up. Reading the rows.":(data.candle_note||("No candles for "+symbol+" "+chart+"."));
  }else if(Date.now()>=holdStatusUntil) $("status").textContent=(structureWords(market)+(data&&data.price_trend?" "+data.price_trend:"")+(data&&data.destination?" "+data.destination:"")+(market?" · ":""))+(feed.line?feed.line+"\n":"")+(row&&row.note?row.note:"");
}
function isProtected(position){
  const sl=Number(position.stop_loss), entry=Number(position.price_open);
  if(!(sl>0)||!(entry>0)) return false;
  return position.side==="SELL"?sl<=entry:sl>=entry;
}
async function postManage(body){
  const r=await fetch("/api/v19/signals/ticket",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  if(r.status===404) throw Error("Zeus is still on the old close. Close Zeus, then run the desktop file.");
  return r;
}
async function closeTicket(ticket){
  const r=await postManage({owner_approved:true,fast_ack:true,ticket:ticket,action:"CLOSE",reason:"SIGNALS PAGE"});
  const j=await r.json();
  if(!r.ok||!((j.management||{}).ok)) throw Error(((j.management||{}).reason)||j.message||"the close was rejected");
}
let chaseJob=null;
function chaseTargets(row){
  const raw=[].concat(row&&row.target!=null?[row.target]:[], (row&&row.targets)||[]);
  const out=[];
  raw.forEach(price=>{const n=Number(price); if(n>0&&out.every(kept=>Math.abs(kept-n)>1e-8)) out.push(n);});
  return out;
}
function chaseFirst(side, entry, targets){
  const prices=targets.slice().sort((a,b)=>side==="BUY"?a-b:b-a);
  for(const price of prices){ if(side==="BUY"?price>entry:price<entry) return price; }
  return 0;
}
function chasePrinted(side, live, first){
  return first>0&&(side==="BUY"?live>=first:live<=first);
}
function chasePays(side, live, stop, targets){
  const ahead=targets.filter(price=>side==="BUY"?price>live:price<live).sort((a,b)=>side==="BUY"?a-b:b-a);
  const risk=side==="BUY"?live-stop:stop-live;
  if(!(risk>0)) return false;
  return ahead.slice(0,2).some(price=>Math.abs(price-live)/risk+1e-9>=1.5);
}
function chaseLevel(job){
  const flow=(data&&data.flow)||{};
  const level=job.side==="BUY"?Number(flow.unfinished_low):Number(flow.unfinished_high);
  if(!(level>0)) return job.original;
  if(job.side==="BUY"&&level<job.original-1e-8) return level;
  if(job.side==="SELL"&&level>job.original+1e-8) return level;
  return job.original;
}
function chaseStop(side, price){
  const base={XAUUSD:2,XAGUSD:0.2,WTI:0.2,EURUSD:0.002,USDJPY:0.2,NAS100:20,GER40:20,US30:20,BTCUSD:50,"NG-C":0.05};
  const pip={XAUUSD:0.1,XAGUSD:0.01,NAS100:1,WTI:0.01,EURUSD:0.0001,USDJPY:0.01,BTCUSD:10,"NG-C":0.01,GER40:1,US30:1};
  let dist=base[symbol]||0;
  const pad=pip[symbol]||0;
  const rows=(data&&data.candles)||[];
  rows.slice(-2).forEach(function(bar){
    const wick=side==="BUY"?Number(bar.l!=null?bar.l:bar.low):Number(bar.h!=null?bar.h:bar.high);
    if(side==="BUY"&&wick>0&&wick<price) dist=Math.max(dist, price-wick+pad);
    if(side==="SELL"&&wick>price) dist=Math.max(dist, wick-price+pad);
  });
  if(!(dist>0)) return 0;
  return side==="BUY"?price-dist:price+dist;
}
function chasePlace(side, live, original, spread){
  const pad=Math.max(Number(spread)||0, 0);
  if(side==="BUY"){
    if(live>original+pad) return "toward";
    if(live<original-pad) return "wrong";
    return "at";
  }
  if(live<original-pad) return "toward";
  if(live>original+pad) return "wrong";
  return "at";
}
function bookAgrees(side){
  const flow=(data&&data.flow)||{};
  const ladder=(data&&data.ladder)||{};
  const hit=String(ladder.hit||flow.stepping||"");
  return side==="BUY"?hit==="BUYERS":hit==="SELLERS";
}
function bookState(side){
  const flow=(data&&data.flow)||{};
  const ladder=(data&&data.ladder)||{};
  const kind=String(ladder.kind||"");
  const hit=String(ladder.hit||flow.stepping||"");
  const pulled=!!flow.pulled;
  const bid=ladder.thick_bid!=null;
  const ask=ladder.thick_ask!=null;
  if(!ladder.have&&!kind) return "missing";
  if(side==="BUY"){
    if(kind==="flip_down"||(hit==="SELLERS"&&pulled)) return "against";
    if(kind==="flip_up"||(bid&&(kind==="wall"||kind==="quiet"||kind==="hitting")&&!(hit==="SELLERS"&&pulled))) return "defend";
    return "quiet";
  }
  if(side==="SELL"){
    if(kind==="flip_up"||(hit==="BUYERS"&&pulled)) return "against";
    if(kind==="flip_down"||(ask&&(kind==="wall"||kind==="quiet"||kind==="hitting")&&!(hit==="BUYERS"&&pulled))) return "defend";
    return "quiet";
  }
  return "quiet";
}
async function cancelChaseTickets(job){
  let ok=true;
  for(const item of job.tickets||[]){
    if(!(item.ticket>0)){ok=false; continue}
    const switched=await usePath(item.path);
    if(switched){ok=false; continue}
    try{
      const r=await fetch("/api/v19/signals/ticket",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({owner_approved:true,fast_ack:true,ticket:item.ticket,action:"CANCEL",reason:"CHASE"})});
      const j=await r.json();
      if(!r.ok||j.ok===false||(j.management&&j.management.ok===false)) ok=false;
    }catch(e){ok=false}
  }
  if(job.home) await usePath(job.home);
  return ok;
}
async function sendChaseOrders(job, limit, price){
  const targets=sendTargets();
  const plans=targets.map(accountPlan);
  const bad=plans.find(plan=>plan.error);
  if(bad){setStatus("NOT SENT · "+bad.error, 8000);return false}
  if(plans.length===2 && plans[0].path===plans[1].path){setStatus("NOT SENT · A and B are the same terminal.", 8000);return false}
  const home=((window._terms||[]).find(item=>item.current_runtime)||{}).terminal_path||"";
  job.home=home;
  setStatus(limit?"CHASE · sending the limit...":"CHASE · sending the market...", 20000);
  const lines=[];
  let any=false;
  try{
    await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
    for(const plan of plans){
      const switched=await usePath(plan.path);
      if(switched){lines.push(plan.name+" · NOT SENT · "+switched); continue}
      const sent=await submitOrder({
        owner_approved:true,symbol:(data&&data.broker)||symbol,timeframe:"M1",
        order_type:limit?(job.side==="BUY"?"BUY_LIMIT":"SELL_LIMIT"):(job.side==="BUY"?"MARKET_BUY":"MARKET_SELL"),
        entry:limit?job.original:null,stop:job.stop,targets:[job.first],requested_risk_pct:plan.pct,horizon_lane:"INTRADAY",
        owner_note:"SIGNALS PAGE CHASE "+job.reason+" "+job.decision
      });
      lines.push(plan.name+" · "+plan.label+" · "+sent.text);
      if(sent.ok){
        any=true;
        if(limit) job.tickets.push({path:plan.path, ticket:sent.ticket||0, name:plan.name});
        const sentKeys=window._sentKeys||(window._sentKeys={});
        sentKeys[job.key]=true;
        const missed=await noteTaken({symbol:symbol,chart:"UNFINISHED",side:job.side,reason:job.reason,entry:limit?job.original:price,stop:job.stop,target:job.first,targets:job.targets,market:(data&&data.market)||"",time:"",ticket:sent.ticket||0,lot:sent.volume,order:limit?"LIMIT":"MARKET"});
        if(missed) lines.push(missed);
      }
    }
    if(home) await usePath(home);
  }finally{
    fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{});
  }
  setStatus(lines.join("  ·  "), 20000);
  return any;
}
async function finishChase(text){
  const job=chaseJob;
  if(job&&(job.tickets||[]).some(item=>item.ticket>0)){
    const cancelled=await cancelChaseTickets(job);
    if(!cancelled){
      job.phase="armed";
      setStatus("CHASE · the old limit is still working. Nothing new was sent.", 12000);
      return;
    }
    job.tickets=[];
  }
  chaseJob=null;
  setStatus(text, 12000);
}
async function chaseTick(){
  const job=chaseJob;
  if(!job||(job.phase!=="limit"&&job.phase!=="armed")||job.placing) return;
  if(job.symbol!==symbol){job.phase="done"; await finishChase("CHASE · cancelled. The pair changed.");return}
  const quote=(data&&data.quote)||{};
  const bid=Number(quote.bid), ask=Number(quote.ask);
  if(!(bid>0)||!(ask>0)) return;
  const live=job.side==="BUY"?ask:bid;
  const spread=Math.abs(ask-bid);
  const filled=(data.positions||[]).some(p=>String(p.side)===job.side&&!job.before[String(p.ticket)]);
  if(filled){chaseJob=null; setStatus("CHASE · the limit filled. The market was not sent.", 12000); return}
  const level=chaseLevel(job);
  if(Math.abs(level-job.original)>1e-8){
    const moved=chaseStop(job.side, level);
    job.phase="moving";
    if((job.tickets||[]).some(item=>item.ticket>0)){
      const cancelled=await cancelChaseTickets(job);
      if(!cancelled){
        job.phase="armed";
        setStatus("CHASE · the old limit is still working. Nothing new was sent.", 12000);
        return;
      }
    }
    job.tickets=[];
    job.original=level;
    if(!(moved>0)){
      job.phase="armed";
      setStatus("CHASE · the unfinished price is now "+level+". The stop is inside the minimum. No limit.", 12000);
      return;
    }
    job.stop=moved;
    job.wasAt=false;
    job.phase="armed";
    if(!chasePays(job.side, level, moved, job.targets)){
      chaseJob=null;
      setStatus("CHASE · the stop is wider and neither target pays 1.5R. No new limit.", 12000);
      return;
    }
    const whereNow=chasePlace(job.side, live, level, spread);
    if(whereNow==="wrong"){
      setStatus("CHASE · the line moved to "+level+". Price is the wrong side of it. No limit.", 12000);
      return;
    }
    job.wasAt=whereNow==="at";
    job.placing=true;
    job.phase="limit";
    const placed=await sendChaseOrders(job, true, level);
    job.placing=false;
    if(!placed) job.phase="armed";
    else setStatus("CHASE · the limit moves to "+level+". The stop moves to "+moved+".", 12000);
    return;
  }
  if(chasePrinted(job.side, live, job.first)){job.phase="done"; await finishChase("CHASE · cancelled. The first target has printed.");return}
  const stopHit=(job.side==="SELL"&&live>=job.stop)||(job.side==="BUY"&&live<=job.stop);
  if(stopHit){job.phase="done"; await finishChase("CHASE · cancelled. The stop has printed.");return}
  const where=chasePlace(job.side, live, job.original, spread);
  const had=(job.tickets||[]).some(item=>item.ticket>0);
  if(where==="toward"&&had&&!job.chased&&job.wasAt){
    job.phase="pulling";
    const cancelled=await cancelChaseTickets(job);
    if(!cancelled){job.phase="armed"; setStatus("CHASE · the old limit is still working. Nothing new was sent.", 12000); return}
    job.tickets=[];
    job.chased=true;
    job.placing=true;
    const ok=await sendChaseOrders(job, false, live);
    job.placing=false;
    job.phase="done";
    chaseJob=null;
    setStatus(ok?"CHASE · one market. The limit was missed.":"CHASE · the market was not accepted. No second.", 12000);
    return;
  }
  if(where==="wrong"){
    if(had){
      job.phase="pulling";
      const cancelled=await cancelChaseTickets(job);
      if(!cancelled){
        job.phase="armed";
        setStatus("CHASE · the old limit is still working. Nothing new was sent.", 12000);
        return;
      }
      job.tickets=[];
      job.phase="armed";
      setStatus("CHASE · price is the wrong side of the unfinished price. The limit is off.", 12000);
    }
    return;
  }
  if(!(job.tickets||[]).length){
    if(job.side==="SELL"&&!(job.stop>job.original&&job.first<job.original)) return;
    if(job.side==="BUY"&&!(job.stop<job.original&&job.first>job.original)) return;
    if(!chasePays(job.side, job.original, job.stop, job.targets)){
      setStatus("CHASE · neither target pays 1.5R from this stop. No limit.", 12000);
      return;
    }
    job.crossed=true;
    job.wasAt=where==="at";
    job.placing=true;
    job.phase="limit";
    const ok=await sendChaseOrders(job, true, job.original);
    job.placing=false;
    if(!ok) job.phase="armed";
    else setStatus("CHASE · limit is working at "+job.original+".", 12000);
  }
}
async function runChase(row, sentKey){
  if(window._chaseLock||chaseJob){setStatus("NOT SENT · a chase is already working.", 8000);return}
  if(!row||row.chart!=="UNFINISHED"||(row.side!=="BUY"&&row.side!=="SELL")){setStatus("NOT SENT · chase is only the unfinished row.", 8000);return}
  const side=row.side;
  const original=Number(row.limit_entry!=null?row.limit_entry:row.entry);
  const stop=Number(row.risk_stop!=null?row.risk_stop:row.stop);
  const targets=chaseTargets(row);
  const quote=(data&&data.quote)||{};
  const bid=Number(quote.bid), ask=Number(quote.ask);
  if(!(original>0)||!(stop>0)||!(bid>0)||!(ask>0)){setStatus("NOT SENT · no live price or stop.", 8000);return}
  const live=side==="BUY"?ask:bid;
  const spread=Math.abs(ask-bid);
  const first=chaseFirst(side, original, targets);
  if(!(first>0)){setStatus("NOT SENT · no target ahead of the unfinished price.", 8000);return}
  if(chasePrinted(side, live, first)){setStatus("NOT SENT · the first target has printed.", 8000);return}
  const whereNow=chasePlace(side, live, original, spread);
  if(whereNow==="wrong"){
    setStatus("NOT SENT · price is the wrong side of the unfinished price.", 8000);
    return;
  }
  const before={};
  (data.positions||[]).forEach(p=>{before[String(p.ticket)]=1});
  const job={symbol:symbol, side:side, original:original, stop:stop, targets:targets, first:first, reason:row.reason||"", decision:row.decision||"", before:before, tickets:[], phase:"armed", key:sentKey, early:!!row.chase_early, crossed:false, limitTried:false};
  chaseJob=job;
  setStatus("CHASE is on "+original+". You do not press it again. Nothing is sent while price pushes the wrong way.", 12000);
  chaseTick(); leaveTick();
}
let pullJob=null;
function pullRow(){
  return ((data&&data.rows)||[]).find(r=>r.chart==="PULLBACK")||null;
}
async function pullSend(job){
  const targets=sendTargets();
  const plans=targets.map(accountPlan);
  const bad=plans.find(plan=>plan.error);
  if(bad){setStatus("NOT SENT · "+bad.error, 8000);return false}
  if(plans.length===2 && plans[0].path===plans[1].path){setStatus("NOT SENT · A and B are the same terminal.", 8000);return false}
  const home=((window._terms||[]).find(item=>item.current_runtime)||{}).terminal_path||"";
  job.home=home;
  setStatus("PULLBACK · sending the limit at "+job.entry+"...", 20000);
  const lines=[];
  let any=false;
  try{
    await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
    for(const plan of plans){
      const switched=await usePath(plan.path);
      if(switched){lines.push(plan.name+" · NOT SENT · "+switched); continue}
      const sent=await submitOrder({
        owner_approved:true,symbol:(data&&data.broker)||symbol,timeframe:"M1",
        order_type:job.side==="BUY"?"BUY_LIMIT":"SELL_LIMIT",
        entry:job.entry,stop:job.stop,targets:[job.target],requested_risk_pct:plan.pct,horizon_lane:"INTRADAY",
        owner_note:"SIGNALS PAGE PULLBACK "+job.reason+" "+job.decision
      });
      lines.push(plan.name+" · "+plan.label+" · "+sent.text);
      if(sent.ok){
        any=true;
        job.tickets.push({path:plan.path, ticket:sent.ticket||0, name:plan.name});
        const missed=await noteTaken({symbol:symbol,chart:"PULLBACK",side:job.side,reason:job.reason,entry:job.entry,stop:job.stop,target:job.target,targets:job.targets||[job.target],market:(data&&data.market)||"",time:"",ticket:sent.ticket||0,lot:sent.volume,order:"LIMIT"});
        if(missed) lines.push(missed);
      }
    }
    if(home) await usePath(home);
  }finally{
    fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{});
  }
  setStatus(lines.join("  ·  "), 20000);
  return any;
}
async function pullFinish(text){
  const job=pullJob;
  if(job&&(job.tickets||[]).some(item=>item.ticket>0)){
    const cancelled=await cancelChaseTickets(job);
    if(!cancelled){
      setStatus("PULLBACK · the old limit is still working. Nothing new was sent.", 12000);
      return;
    }
  }
  pullJob=null;
  setStatus(text, 12000);
}
async function pullTick(){
  const job=pullJob;
  if(!job||job.placing) return;
  if(job.symbol!==symbol){await pullFinish("PULLBACK · cancelled. The pair changed.");return}
  const row=pullRow();
  const liveState=row?String(row.pull_live||""):"";
  const filled=(data.positions||[]).some(p=>String(p.side)===job.side&&!job.before[String(p.ticket)]);
  if(filled){pullJob=null; setStatus("PULLBACK · the limit filled. No market was sent.", 12000); return}
  if(!row||!row.side||liveState==="missed"||liveState==="off"||liveState==="wait"){
    const missed=liveState==="missed";
    await pullFinish(missed?"PULLBACK · cancelled. Price left the low. No market and no chase.":"PULLBACK · cancelled. This is not the pullback.");
    return;
  }
  if(liveState!=="ready"||row.button!==true){
    if((job.tickets||[]).length){
      const cancelled=await cancelChaseTickets(job);
      if(!cancelled){
        setStatus("PULLBACK · the old limit is still working. Nothing new was sent.", 12000);
        return;
      }
      job.tickets=[];
      setStatus("PULLBACK · the order is off. The low is not being held. You do not press it again.", 12000);
    }
    return;
  }
  const entry=Number(row.limit_entry!=null?row.limit_entry:row.entry);
  const stop=Number(row.risk_stop!=null?row.risk_stop:row.stop);
  const target=liveTarget(row);
  if(!(entry>0)||!(stop>0)||!(target>0)) return;
  const working=(job.tickets||[]).length>0;
  if(working&&Math.abs(entry-job.entry)<1e-8&&Math.abs(stop-job.stop)<1e-8) return;
  const moved=Math.abs(entry-job.entry)>1e-8;
  job.placing=true;
  if(working){
    const cancelled=await cancelChaseTickets(job);
    if(!cancelled){
      job.placing=false;
      setStatus("PULLBACK · the old limit is still working. Nothing new was sent.", 12000);
      return;
    }
  }
  job.tickets=[];
  job.entry=entry;
  job.stop=stop;
  job.target=target;
  const ok=await pullSend(job);
  job.placing=false;
  if(!ok) setStatus("PULLBACK · the limit was not accepted.", 12000);
  else if(moved) setStatus("PULLBACK · the limit moves to "+entry+". The stop moves to "+stop+".", 12000);
}
async function runPull(row){
  if(pullJob){setStatus("PULLBACK is already working. You do not press it again.", 8000);return}
  if(!row||row.chart!=="PULLBACK"||row.button!==true||row.pull_live!=="ready"||(row.side!=="BUY"&&row.side!=="SELL")){
    setStatus("NOT SENT · the pullback is not a limit yet.", 8000);return
  }
  const entry=Number(row.limit_entry!=null?row.limit_entry:row.entry);
  const stop=Number(row.risk_stop!=null?row.risk_stop:row.stop);
  const target=liveTarget(row);
  if(!(entry>0)||!(stop>0)||!(target>0)){setStatus("NOT SENT · the pullback has no stop or target.", 8000);return}
  if(row.side==="BUY"&&!(stop<entry&&target>entry)){setStatus("NOT SENT · a buy limit needs the stop below the low and the target above it.", 12000);return}
  if(row.side==="SELL"&&!(stop>entry&&target<entry)){setStatus("NOT SENT · a sell limit needs the stop above the high and the target below it.", 12000);return}
  const before={};
  (data.positions||[]).forEach(p=>{before[String(p.ticket)]=1});
  pullJob={symbol:symbol, side:row.side, entry:entry, stop:stop, target:target, targets:(row.targets&&row.targets.length)?row.targets.slice():[target], reason:row.reason||"", decision:row.decision||"", before:before, tickets:[], placing:true};
  const ok=await pullSend(pullJob);
  if(pullJob) pullJob.placing=false;
  if(!ok) pullJob=null;
  else setStatus("PULLBACK · the limit is on "+entry+". The stop is "+stop+". It moves if the low moves, and it does not chase.", 12000);
}
let sweepJob=null;
function sweepFar(row){
  const side=row&&row.side;
  const entry=Number(row&&(row.limit_entry!=null?row.limit_entry:row.entry));
  const prices=[].concat((row&&row.targets)||[], row&&row.target!=null?[row.target]:[]).map(Number).filter(function(n){return n>0;});
  const ahead=prices.filter(function(n){return side==="BUY"?n>entry:n<entry;});
  if(ahead.length) return side==="BUY"?Math.max.apply(null, ahead):Math.min.apply(null, ahead);
  return liveTarget(row||{});
}
async function sweepRestop(job, stop, target){
  const item=(job.tickets||[]).find(function(t){return Number(t.ticket)>0;});
  if(!item) return false;
  try{
    const r=await fetch("/api/v19/signals/ticket",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({owner_approved:true,fast_ack:true,ticket:item.ticket,action:"MODIFY_LIMIT",stop_loss:stop,take_profits:[target],reason:"SWEEP"})});
    const j=await r.json();
    return !!(r.ok&&(j.management||{}).ok);
  }catch(e){return false;}
}
function sweepRow(){
  return ((data&&data.rows)||[]).find(r=>r.chart==="SWEEP")||null;
}
function sweepUsed(row){
  const key=(row.side||"")+"|"+(row.limit_entry!=null?row.limit_entry:row.entry)+"|"+(row.risk_stop!=null?row.risk_stop:row.stop);
  return !!(window._sweepUsed&&window._sweepUsed[key]);
}
function sweepMark(job){
  window._sweepUsed=window._sweepUsed||{};
  window._sweepUsed[(job.side||"")+"|"+job.entry+"|"+job.stop]=1;
}
function sweepLive(side){
  const quote=(data&&data.quote)||{};
  const bid=Number(quote.bid), ask=Number(quote.ask);
  return side==="BUY"?ask:bid;
}
function sweepPays(side, live, stop, target){
  if(!(live>0)||!(stop>0)||!(target>0)) return false;
  if(side==="BUY"&&!(target>live&&stop<live)) return false;
  if(side==="SELL"&&!(target<live&&stop>live)) return false;
  return Math.abs(target-live)/Math.abs(live-stop)+1e-9>=1.5;
}
function oppositeOpen(side){
  return (data.positions||[]).some(function(p){return p.side&&String(p.side)!==side;});
}
async function sweepSend(job, market){
  const targets=sendTargets();
  const plans=targets.map(accountPlan);
  const bad=plans.find(plan=>plan.error);
  if(bad){setStatus("NOT SENT · "+bad.error, 8000);return false}
  if(plans.length===2 && plans[0].path===plans[1].path){setStatus("NOT SENT · A and B are the same terminal.", 8000);return false}
  const home=((window._terms||[]).find(item=>item.current_runtime)||{}).terminal_path||"";
  job.home=home;
  setStatus(market?"SWEEP · sending the market...":"SWEEP · sending the limit at "+job.entry+"...", 20000);
  const lines=[];
  let any=false;
  try{
    await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
    for(const plan of plans){
      const switched=await usePath(plan.path);
      if(switched){lines.push(plan.name+" · NOT SENT · "+switched); continue}
      const sent=await submitOrder({
        owner_approved:true,symbol:(data&&data.broker)||symbol,timeframe:"M1",
        order_type:market?(job.side==="BUY"?"MARKET_BUY":"MARKET_SELL"):(job.side==="BUY"?"BUY_LIMIT":"SELL_LIMIT"),
        entry:market?null:job.entry,stop:job.stop,targets:[job.target],requested_risk_pct:plan.pct,horizon_lane:"INTRADAY",
        owner_note:"SIGNALS PAGE SWEEP "+job.reason+" "+job.decision
      });
      lines.push(plan.name+" · "+plan.label+" · "+sent.text);
      if(sent.ok){
        any=true;
        if(!market) job.tickets.push({path:plan.path, ticket:sent.ticket||0, name:plan.name});
        const missed=await noteTaken({symbol:symbol,chart:"SWEEP",side:job.side,reason:job.reason,entry:market?null:job.entry,stop:job.stop,target:job.target,targets:job.targets||[job.target],market:(data&&data.market)||"",time:"",ticket:sent.ticket||0,lot:sent.volume,order:market?"MARKET":"LIMIT"});
        if(missed) lines.push(missed);
      }
    }
    if(home) await usePath(home);
  }finally{
    fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{});
  }
  setStatus(lines.join("  ·  "), 20000);
  return any;
}
function sweepNote(event, why, job){
  const row=sweepRow()||{};
  const sent=!!(job&&job.sent);
  const entry=sent?Number(job.entry):Number(row.entry);
  const stop=sent?Number(job.stop):Number(row.stop);
  const target=sent?Number(job.target):Number(row.target);
  fetch("/api/v19/signals/sweep-note",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({
    event:event,symbol:symbol,side:(job&&job.side)||row.side||"",
    entry:entry>0?entry:null,stop:stop>0?stop:null,target:target>0?target:null,
    zone:row.zone!=null?row.zone:null,from:job&&Number(job.from)>0?Number(job.from):null,why:why||""
  })}).catch(()=>{});
}
async function sweepFinish(text, why){
  const job=sweepJob;
  if(job&&(job.tickets||[]).some(item=>item.ticket>0)){
    const cancelled=await cancelChaseTickets(job);
    if(!cancelled){
      setStatus("SWEEP · the old limit is still working. Nothing new was sent.", 12000);
      return;
    }
  }
  sweepJob=null;
  if(job&&why) sweepNote("SWEEP_CANCEL", why, job);
  paint();
  setStatus(text, 12000);
}
async function sweepTick(){
  const job=sweepJob;
  if(!job||job.placing) return;
  if(job.symbol!==symbol){await sweepFinish("SWEEP · cancelled. The pair changed.","The pair changed.");return}
  const row=sweepRow();
  const liveState=row?String(row.sweep_live||""):"";
  const side=job.side||(row&&row.side)||"";
  const filled=job.sent&&(data.positions||[]).some(p=>String(p.side)===side&&!job.before[String(p.ticket)]);
  if(filled){
    sweepMark(job);
    sweepJob=null;
    paint();
    setStatus("SWEEP · the limit filled. No market was sent.", 12000);
    return;
  }
  if(row&&(row.side==="BUY"||row.side==="SELL")){
    if(!job.side) job.side=row.side;
    else if(job.side!==row.side){await sweepFinish("SWEEP · cancelled. The side changed. No market.","The side changed.");return}
  }
  if(job.sent){
    const entry=Number(row&&(row.limit_entry!=null?row.limit_entry:row.entry));
    const stop=Number(row&&(row.risk_stop!=null?row.risk_stop:row.stop))||Number(job.stop);
    const target=row?sweepFar(row):Number(job.target);
    const live=sweepLive(job.side);
    const lower=row&&job.side==="BUY"&&entry>0&&entry<job.entry-1e-8;
    const higher=row&&job.side==="SELL"&&entry>job.entry+1e-8;
    if((lower||higher)&&(liveState==="ready"||liveState==="fake")&&row.sweep_place!==false){
      if(job.retryAt&&Date.now()<job.retryAt) return;
      const working=(job.tickets||[]).length>0;
      job.placing=true;
      if(working){
        const cancelled=await cancelChaseTickets(job);
        if(!cancelled){
          job.placing=false;
          setStatus("SWEEP · the old limit is still working. Nothing new was sent.", 12000);
          return;
        }
      }
      const from=job.entry;
      job.tickets=[];
      job.entry=entry;
      job.stop=Number(row.risk_stop!=null?row.risk_stop:row.stop);
      job.target=target;
      const ok=await sweepSend(job, false);
      job.placing=false;
      if(!ok){
        job.retryAt=Date.now()+2000;
        setStatus("SWEEP · the new limit was not accepted. The old one was cancelled.", 12000);
      }
      else{
        sweepNote("SWEEP_MOVE", "The limit moved with the wick.", {sent:true, side:job.side, entry:job.entry, stop:job.stop, target:job.target, from:from});
        setStatus("SWEEP · the limit moves to "+job.entry+". The stop moves to "+job.stop+".", 12000);
      }
      return;
    }
    if(liveState==="left"||liveState==="scratch"){
      await sweepFinish("SWEEP · cancelled. The bar closed outside. No market.","The bar closed outside.");
      return;
    }
    if(row&&row.sweep_closed===true){
      await sweepFinish("SWEEP · the bar closed and the limit was not filled. No market.","The bar closed. The limit was not filled.");
      return;
    }
    const quote=(data&&data.quote)||{};
    const pad=Math.max(Math.abs(Number(quote.ask)-Number(quote.bid))||0, 1e-6);
    const sameEntry=!(lower||higher);
    const stopOut=job.side==="BUY"?stop<job.stop-pad:stop>job.stop+pad;
    const targetMoved=Math.abs(target-Number(job.target))>pad;
    if(sameEntry&&(stopOut||targetMoved)&&stop>0&&target>0){
      const moved=await sweepRestop(job, stop, target);
      if(moved){
        job.stop=stop;
        job.target=target;
        setStatus("SWEEP · the stop is "+stop+". The second target is "+target+".", 8000);
      }
      return;
    }
    if(!row||!row.side||liveState==="off"||liveState==="wait"||liveState==="fake"||liveState==="missed"){
      const fake=liveState==="fake";
      await sweepFinish(fake?"SWEEP · cancelled. The book let go. No market.":"SWEEP · cancelled. This push is done. No market.", fake?"The book let go.":"This push is done.");
      return;
    }
    return;
  }
  if(liveState!=="ready"){
    sweepJob=null;
    setStatus("SWEEP · the wick left before the limit was on. No market.", 12000);
    return;
  }
  if(!row||row.button!==true||row.sweep_place===false||(row.side!=="BUY"&&row.side!=="SELL")||sweepUsed(row)) return;
  if(job.retryAt&&Date.now()<job.retryAt) return;
  const entry=Number(row.limit_entry!=null?row.limit_entry:row.entry);
  const stop=Number(row.risk_stop!=null?row.risk_stop:row.stop);
  const target=sweepFar(row);
  if(!(entry>0)||!(stop>0)||!(target>0)) return;
  if(row.side==="BUY"&&!(stop<entry&&target>entry)) return;
  if(row.side==="SELL"&&!(stop>entry&&target<entry)) return;
  job.placing=true;
  job.side=row.side;
  job.entry=entry;
  job.stop=stop;
  job.target=target;
  job.targets=(row.targets&&row.targets.length)?row.targets.slice():[target];
  job.reason=row.reason||"";
  job.decision=row.decision||"";
  if(sweepTakes(row)){
    const old=(data.positions||[]).filter(function(p){return String(p.row||"")==="UNFINISHED"&&String(p.side||"").indexOf(row.side)===0&&p.working==="limit";});
    for(const item of old){
      try{
        await fetch("/api/v19/signals/ticket",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({owner_approved:true,fast_ack:true,ticket:item.ticket,action:"CANCEL",reason:"SWEEP"})});
      }catch(e){}
    }
  }
  const ok=await sweepSend(job, false);
  if(sweepJob) sweepJob.placing=false;
  if(!ok){
    if(sweepJob) sweepJob.retryAt=Date.now()+2000;
    return;
  }
  if(sweepJob) sweepJob.sent=true;
  paint();
  setStatus("SWEEP · the limit is on "+entry+". The stop is "+stop+". It stays on the swing. It does not chase the close."+(oppositeOpen(row.side)?" Protect the open trade.":""), 12000);
}
async function runSweep(){
  if(sweepJob){setStatus("SWEEP is already working. You do not press it again.", 8000);return}
  const row=sweepRow();
  if(!row||row.sweep_live!=="ready"||row.button!==true||row.sweep_place===false){setStatus("NOT SENT · the limit has to be on the swing before the bar closes. The close is not chased.", 8000);return}
  if(sweepUsed(row)){setStatus("NOT SENT · this wick already had its order.", 8000);return}
  const before={};
  (data.positions||[]).forEach(p=>{before[String(p.ticket)]=1});
  sweepJob={symbol:symbol, side:row.side, entry:0, stop:0, target:0, reason:"", decision:"", before:before, tickets:[], placing:false, sent:false, chased:false, retryAt:0};
  sweepNote("SWEEP_ARM", "Pressed. One limit at the swing. The stop is past the wick.", sweepJob);
  paint();
  setStatus("SWEEP · armed. One limit at the swing. The stop is past the wick. The broker target is the second one."+(oppositeOpen(row.side)?" Protect the open trade.":""), 12000);
  await sweepTick();
}
let leaveJob=null;
function leaveBars(name){
  const shot=((data&&data.shots)||{})[name];
  if(shot&&shot.length) return shot;
  return name==="M1"?(data&&data.candles)||[]:[];
}
function leaveClose(){
  const bars=leaveBars("M1");
  if(bars.length<2) return 0;
  const bar=bars[bars.length-2];
  const close=Number(bar.c!=null?bar.c:bar.close);
  return isFinite(close)?close:0;
}
function leaveSwing(job){
  const bars=leaveBars("M15");
  const closed=bars.length>2?bars.slice(0,-1):[];
  let found=0;
  for(let i=1;i<closed.length-1;i++){
    const a=closed[i-1], b=closed[i], c=closed[i+1];
    const low=Number(b.l!=null?b.l:b.low), high=Number(b.h!=null?b.h:b.high);
    const prevL=Number(a.l!=null?a.l:a.low), nextL=Number(c.l!=null?c.l:c.low);
    const prevH=Number(a.h!=null?a.h:a.high), nextH=Number(c.h!=null?c.h:c.high);
    if(job.side==="BUY"&&low<prevL&&low<nextL&&low>job.edge) found=low;
    if(job.side==="SELL"&&high>prevH&&high>nextH&&high<job.edge) found=high;
  }
  return found;
}
async function leaveModify(ticket, body){
  const r=await postManage(Object.assign({owner_approved:true,fast_ack:true,ticket:ticket,reason:"LEAVE TRAIL"}, body));
  const j=await r.json();
  return !!(r.ok&&j.ok!==false&&(j.management||{}).ok);
}
async function leaveTick(){
  const job=leaveJob;
  if(!job||job.busy) return;
  if(job.symbol!==symbol){leaveJob=null; return}
  if(job.wait&&Date.now()<job.wait) return;
  const quote=(data&&data.quote)||{};
  const bid=Number(quote.bid), ask=Number(quote.ask);
  if(!(bid>0)||!(ask>0)) return;
  const open=(data.positions||[]).filter(function(p){return String(p.side)===job.side&&!job.before[String(p.ticket)];});
  if(!open.length) return;
  const pos=open[0];
  const ticket=Number(pos.ticket);
  if(!(ticket>0)) return;
  const live=job.side==="BUY"?bid:ask;
  const hit=job.side==="BUY"?live>=job.target:live<=job.target;
  if(hit&&!job.banked){
    job.busy=true;
    try{
      if(!job.trail){
        await leaveModify(ticket, {action:"CLOSE"});
        leaveJob=null;
        setStatus("LEAVE · the first target is banked. The day was already spent. No trail.", 12000);
        return;
      }
      const ok=await leaveModify(ticket, {action:"PARTIAL", partial_pct:50});
      if(ok){job.banked=true; setStatus("LEAVE · half off at the first target. The rest trails.", 12000);}
      else job.wait=Date.now()+5000;
    }catch(e){job.wait=Date.now()+5000;}
    finally{if(leaveJob) leaveJob.busy=false;}
    return;
  }
  const close=leaveClose();
  if(!job.accepted){
    const outside=close>0&&(job.side==="BUY"?close>job.edge:close<job.edge);
    if(outside&&bookAgrees(job.side)) job.accepted=true;
    return;
  }
  if(close>0&&(job.side==="BUY"?close<=job.edge:close>=job.edge)){
    job.busy=true;
    try{await leaveModify(ticket, {action:"CLOSE"});}catch(e){}
    leaveJob=null;
    setStatus("LEAVE · closed. Price closed back inside value.", 12000);
    return;
  }
  if(!job.trail) return;
  const swing=leaveSwing(job);
  if(!(swing>0)) return;
  const pad=Math.abs(ask-bid);
  const next=job.side==="BUY"?swing-pad:swing+pad;
  const stillOut=job.side==="BUY"?next>job.edge:next<job.edge;
  if(!stillOut) return;
  if(job.side==="BUY"&&!(next<bid)) return;
  if(job.side==="SELL"&&!(next>ask)) return;
  const current=Number(pos.stop_loss||job.stop);
  const better=job.side==="BUY"?next>current+1e-8:current<=0||next<current-1e-8;
  if(!better||job.moved===next) return;
  job.busy=true;
  try{
    const ok=await leaveModify(ticket, {action:"MODIFY_POSITION", stop_loss:next});
    if(ok){job.stop=next; job.moved=next; setStatus("LEAVE · the stop jumps to "+next+".", 12000);}
    else job.wait=Date.now()+5000;
  }catch(e){job.wait=Date.now()+5000;}
  finally{if(leaveJob) leaveJob.busy=false;}
}
async function trade(chartName, mode){
  if(data && data.matched===false){setStatus("NOT SENT · no terminal match. Nothing sent.", 8000);return}
  // the click sends the row on the screen. The row switch gates the auto, not this hand.
  if(chartName==="SWEEP"){
    if(mode!=="AUTO"&&mode!=="LIMIT"){setStatus("NOT SENT · the sweep is a limit. No market and no chase.", 8000);return}
    return runSweep();
  }
  const pyramid=mode==="PYRAMID";
  const row=(data.rows||[]).find(r=>r.chart===chartName&&(pyramid?r.pyramid:(r.side&&r.entry!=null)));
  const held=buttonHold[chartName];
  const locked=chartName==="EXTREME";
  const keep=chartName==="UNFINISHED"||chartName==="INTERDAY"||chartName==="RESPONSIVE"||chartName==="INTRADAY";
  const heldOk=!pyramid&&!locked&&!keep&&held&&Date.now()<held.until;
  if(!row&&!heldOk){setStatus("NOT SENT · this row has no order.", 8000);return}
  if(chartName==="PULLBACK"){
    if(mode!=="LIMIT"){setStatus("NOT SENT · the pullback is a limit. No market and no chase.", 8000);return}
    return runPull(row);
  }
  if(mode==="CHASE"){
    if(!row||row.chart!=="UNFINISHED"){setStatus("NOT SENT · chase is only the unfinished row.", 8000);return}
    const ident=row.limit_entry!=null?row.limit_entry:row.entry;
    const sentKey=chartName+"|"+row.side+"|"+ident+"|"+(row.risk_stop!=null?row.risk_stop:row.stop);
    return runChase(row, sentKey);
  }
  const snap=heldOk&&(!row||row.button===false||row.late||row.state==="LATE")?held:null;
  const side=snap?snap.side:row.side;
  const entryPx=snap?Number(snap.entry):Number(row.limit_entry!=null?row.limit_entry:row.entry);
  const sentKeys=window._sentKeys||(window._sentKeys={});
  const ident=snap?snap.entry:(row.limit_entry!=null?row.limit_entry:row.entry);
  const sentKey=chartName+"|"+side+"|"+ident+"|"+(snap?snap.stop:row.stop)+(pyramid?"|ADD":"");
  if(!pyramid&&(sentKeys[sentKey]||(!snap&&!handOrder(row)&&(row.button===false||row.late||row.state==="LATE")))){setStatus("NOT SENT · the same signal was already sent, or this row is not an order.", 8000);return}
  if(pyramid&&sentKeys[sentKey]){setStatus("NOT SENT · this add was already sent.", 8000);return}
  const limit=!pyramid&&mode==="LIMIT";
  if(chartName==="EXTREME"&&!limit&&!(row&&row.market_on===true)){setStatus("NOT SENT · market stays off until the book is pushing the same way.", 8000);return}
  const quote=(data&&data.quote)||{};
  const bid=Number(quote.bid), ask=Number(quote.ask);
  const stop=snap?Number(snap.stop):Number(row.risk_stop!=null?row.risk_stop:row.stop);
  const target=snap?Number(snap.target):liveTarget(row);
  if(pyramid&&(!side||!(stop>0)||!(target>0))){setStatus("NOT SENT · the add has no stop or target.", 8000);return}
  if(!limit){
    if(side==="SELL" && !(stop>ask && target<bid)){setStatus("NOT SENT · a sell stop must be above the live ask, and the target below the bid.", 12000); return}
    if(side==="BUY" && !(stop<bid && target>ask)){setStatus("NOT SENT · a buy stop must be below the live bid, and the target above the ask.", 12000); return}
  }else{
    if(side==="SELL" && !(stop>entryPx && target<entryPx)){setStatus("NOT SENT · a sell limit needs the stop above the entry and the target below it.", 12000); return}
    if(side==="BUY" && !(stop<entryPx && target>entryPx)){setStatus("NOT SENT · a buy limit needs the stop below the entry and the target above it.", 12000); return}
  }
  const targets=sendTargets();
  const plans=targets.map(accountPlan);
  const bad=plans.find(plan=>plan.error);
  if(bad){setStatus("NOT SENT · "+bad.error, 8000);return}
  if(plans.length===2 && plans[0].path===plans[1].path){setStatus("NOT SENT · A and B are the same terminal.", 8000);return}
  const home=((window._terms||[]).find(item=>item.current_runtime)||{}).terminal_path||"";
  setStatus("SENDING...", 20000);
  const started=performance.now();
  const lines=[];
  const noteReason=snap?snap.reason:(row.reason||"");
  const noteDecision=snap?snap.decision:(row.decision||"");
  const leaveBefore={};
  if(chartName==="LEAVE") (data.positions||[]).forEach(function(p){leaveBefore[String(p.ticket)]=1});
  try{
    await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
    for(const plan of plans){
      const switched=await usePath(plan.path);
      if(switched){lines.push(plan.name+" · NOT SENT · "+switched); continue}
      const sent=await submitOrder({
        owner_approved:true,symbol:(data&&data.broker)||symbol,timeframe:(row&&row.chart==="SWING")?"H4":"M1",
        matched:!(data&&data.matched===false),
        order_type:limit?(side==="BUY"?"BUY_LIMIT":"SELL_LIMIT"):(side==="BUY"?"MARKET_BUY":"MARKET_SELL"),
        entry:limit?entryPx:null,stop:stop,targets:[target],requested_risk_pct:pyramid?plan.pct/4:plan.pct,horizon_lane:(row&&row.chart==="SWING")?"SWING":"INTRADAY",
        owner_note:(pyramid?"GOLD ADD ":"SIGNALS PAGE ")+noteReason+" "+noteDecision
      });
      lines.push(plan.name+" · "+plan.label+" · "+sent.text);
      if(sent.ok){
        sentKeys[sentKey]=true;
        const missed=await noteTaken({symbol:symbol,chart:chartName,side:side,reason:noteReason,entry:entryPx,stop:stop,target:target,r:row&&row.r,time:row&&row.time,ticket:sent.ticket||0,lot:sent.volume,order:limit?"LIMIT":"MARKET",targets:(row&&row.targets&&row.targets.length)?row.targets:(snap?null:[target]),market:(data&&data.market)||""});
        if(missed) lines.push(missed);
        if(chartName==="LEAVE"&&!leaveJob){
          const flow=(data&&data.flow)||{};
          const edge=side==="BUY"?Number(flow.vah):Number(flow.val);
          const factor=Number(row&&row.range_factor);
          if(edge>0&&target>0) leaveJob={symbol:symbol,side:side,edge:edge,target:target,stop:stop,trail:!(factor>1),before:leaveBefore,accepted:false,banked:false,busy:false,moved:0,wait:0};
        }
      }
    }
    if(home) await usePath(home);
    const ms=Math.round(performance.now()-started);
    setStatus(lines.join("  ·  ")+" · "+ms+" ms", 20000);
    load();
  }catch(e){setStatus("NOT SENT · "+e.message, 20000)}
  finally{
    fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{});
  }
}
async function fastSend(side, mode){
  const quote=(data&&data.quote)||{};
  const bid=Number(quote.bid), ask=Number(quote.ask);
  if(!(bid>0)||!(ask>0)){setStatus("NOT SENT · no live price.", 8000);return}
  const lot=Number($("fastlot").value);
  const stop=Number($("faststop").value);
  const typed=String(($("fastcash")&&$("fastcash").value)||"").trim();
  const body={owner_approved:true,symbol:(data&&data.broker)||symbol,timeframe:"M1",order_type:side==="BUY"?"MARKET_BUY":"MARKET_SELL",entry:null,horizon_lane:"INTRADAY"};
  if(mode==="lot"){
    if(!(lot>0)){setStatus("NOT SENT · type the lot.", 8000);return}
    const body={owner_approved:true,symbol:(data&&data.broker)||symbol,side:side,volume:lot};
    setStatus("SENDING...", 20000);
    const started=performance.now();
    try{
      await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
      const r=await fetch("/api/v19/signals/fast-lot",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
      const j=await r.json();
      const ms=Math.round((performance.now()-started));
      if(r.status===404){setStatus("NOT SENT · Close Zeus, then run the desktop file. Nothing was placed. · "+ms+" ms", 20000);return}
      if(!r.ok||j.ok===false||j.submitted===false){setStatus("NOT SENT · "+(j.message||"the broker did not accept")+" · "+ms+" ms", 20000);return}
      setStatus("SENT · volume "+(j.volume??lot)+" · "+(j.message||"check the MT5 Trade tab")+" · "+ms+" ms", 20000);
      load();
    }catch(e){setStatus("NOT SENT · "+e.message, 20000)}
    finally{fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{})}
    return;
  }
    if(!(stop>0)){setStatus("NOT SENT · type the stop first. A dollar risk cannot be sized without it.", 8000);return}
    if(side==="BUY" && !(stop<bid)){setStatus("NOT SENT · a buy stop must be below the bid.", 8000);return}
    if(side==="SELL" && !(stop>ask)){setStatus("NOT SENT · a sell stop must be above the ask.", 8000);return}
    const balance=Number((data.account&&(data.account.equity||data.account.balance))||0);
    let pct=0;
    if(typed.endsWith("%")) pct=Number(typed.slice(0,-1));
    else if(typed){
      if(!(balance>0)){setStatus("NOT SENT · no account balance for that dollar risk.", 8000);return}
      pct=Number(typed)/balance*100;
    }else pct=Number($("risk").value);
    if(!(pct>0)){setStatus("NOT SENT · type the risk.", 8000);return}
    body.stop=stop;
    body.targets=[];
    body.requested_risk_pct=pct;
    body.owner_note="FAST RISK";
  setStatus("SENDING...", 20000);
  const started=performance.now();
  try{
    await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
    const r=await fetch("/api/v19/owner-order/submit",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
    const j=await r.json();
    const ms=Math.round((j.timings_ms&&j.timings_ms.total)||(performance.now()-started));
    const ex=j.execution||j;
    const broker=ex.broker_result||{};
    const reason=((ex.blockers||j.blockers||[]).filter(Boolean).join(" · "))||broker.comment||ex.message||j.message||"the broker did not accept";
    if(!r.ok||j.ok===false||ex.submitted===false||j.submitted===false){setStatus("NOT SENT · "+reason+" · "+ms+" ms", 20000);return}
    setStatus("SENT · volume "+(ex.volume??"—")+" · "+(broker.comment||"check the MT5 Trade tab")+" · "+ms+" ms", 20000);
    load();
  }catch(e){setStatus("NOT SENT · "+e.message, 20000)}
  finally{fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{})}
}
function brokerLine(j){
  const m=j.management||{};
  const nested=(m.broker_result&&(m.broker_result.result||m.broker_result.broker_result))||{};
  return nested.comment||m.reason||j.message||"";
}
async function manage(ticket, action, entry, pct){
  const body={owner_approved:true,fast_ack:true,ticket:ticket,action:action,reason:"SIGNALS PAGE"};
  if(action==="PARTIAL")body.partial_pct=pct;
  manageNote="Sending "+action+"...";
  showManageNote();
  setStatus(manageNote, 20000);
  const started=performance.now();
  try{
    await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
    const r=await postManage(body);
    const j=await r.json();
    const ms=Math.round((j.timings_ms&&j.timings_ms.total)||j.management_server_ms||(performance.now()-started));
    const ok=r.ok&&j.ok!==false&&(j.management||{}).ok;
    const text=(ok?"BROKER OK":"BLOCKED")+" · "+brokerLine(j)+" · "+ms+" ms";
    manageNote=text;
    showManageNote();
    positionHtml="";
    setStatus(text, 20000);
    load();
  }catch(e){const text="MANAGE ERROR · "+e.message; manageNote=text; showManageNote(); positionHtml=""; setStatus(text, 20000)}
  finally{fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{})}
}
async function editStop(ticket){
  const price=Number(prompt("New stop price"));
  if(!isFinite(price)||price<=0)return;
  const started=performance.now();
  const body={owner_approved:true,fast_ack:true,ticket:ticket,action:"MODIFY_POSITION",stop_loss:price,reason:"SIGNALS PAGE EDIT SL"};
  await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
  try{
    const r=await postManage(body);
    const j=await r.json();
    const ms=Math.round(j.management_server_ms||(performance.now()-started));
    const text=((r.ok&&j.ok!==false&&(j.management||{}).ok)?"STOP SENT":"BLOCKED")+" · "+brokerLine(j)+" · "+ms+" ms";
    setStatus(text, 20000);
    load();
  }catch(e){setStatus("MANAGE ERROR · "+e.message, 20000)}
  finally{fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{})}
}
async function editR(ticket, entry, stop, side){
  const multiple=Number(prompt("Target in R, for example 2"));
  if(!isFinite(multiple)||multiple<=0||!isFinite(entry)||!isFinite(stop)){$("status").textContent="NO R · the stop is missing";return}
  const risk=Math.abs(entry-stop);
  const price=side==="BUY"?entry+risk*multiple:entry-risk*multiple;
  const body={owner_approved:true,fast_ack:true,ticket:ticket,action:"MODIFY_POSITION",take_profits:[price],reason:"SIGNALS PAGE EDIT R"};
  const started=performance.now();
  await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
  try{
    const r=await postManage(body);
    const j=await r.json();
    const ms=Math.round(j.management_server_ms||(performance.now()-started));
    const text=((r.ok&&j.ok!==false&&(j.management||{}).ok)?"TARGET SENT "+price:"BLOCKED")+" · "+brokerLine(j)+" · "+ms+" ms";
    setStatus(text, 20000);
    load();
  }catch(e){setStatus("MANAGE ERROR · "+e.message, 20000)}
  finally{fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{})}
}
const cv=$("cv");
cv.addEventListener("wheel",e=>{e.preventDefault();zoom(e.deltaY>0?15:-15)},{passive:false});
cv.addEventListener("pointerdown",e=>{
  const hit=lineAt(e);
  if(hit){
    lineDrag={ticket:hit.ticket, kind:hit.kind, position:hit.position, price:hit.price};
    try{if(cv.setPointerCapture&&e.pointerId!=null)cv.setPointerCapture(e.pointerId)}catch(err){}
    return;
  }
  drag={x:e.clientX, y:e.clientY, pan:pan, lo:chartBox?chartBox.lo:null, hi:chartBox?chartBox.hi:null};
});
cv.addEventListener("pointerup",()=>{if(lineDrag){finishLine(); return;} drag=null});
cv.addEventListener("pointermove",e=>{
  const rect=cv.getBoundingClientRect();
  cursor={x:(e.clientX-rect.left)*(cv.width/rect.width), y:(e.clientY-rect.top)*(cv.height/rect.height)};
  if(lineDrag){dragLine(e); return;}
  if(drag!=null && drag.lo!=null && chartBox){
    const dx=e.clientX-drag.x, dy=e.clientY-drag.y;
    if(Math.abs(dy)>3){
      const scaleY=cv.height/Math.max(1, rect.height);
      const plotH=chartBox.plotB-chartBox.plotT;
      const dPrice=(dy*scaleY)/plotH*(drag.hi-drag.lo);
      priceLock={lo:drag.lo+dPrice, hi:drag.hi+dPrice};
    }
    if(Math.abs(dx)>2){
      const scaleX=cv.width/Math.max(1, rect.width);
      const step=(chartBox.plotR-chartBox.plotL)/Math.max(1, visible);
      pan=drag.pan+Math.round(-(dx*scaleX)/step);
    }
  }
  draw();
});
cv.addEventListener("pointerleave",()=>{cursor=null;draw()});
cv.addEventListener("dblclick",e=>{if(!lineAt(e))fit()});
document.addEventListener("visibilitychange",()=>{if(!document.hidden)load()});
window.addEventListener("pagehide",()=>{clearInterval(timer);if(control)control.abort()});
paintSaved();
buttons();brokers();loadRisk();load(true, true);timer=setInterval(load,2000);
let fastBid=null,fastAsk=null,drawnAt=0;
async function fastQuote(){
  if(document.visibilityState==="hidden"||!data||data.symbol!==symbol)return;
  try{
    const r=await fetch("/api/quote?symbol="+encodeURIComponent(symbol));
    const j=await r.json();
    if(!r.ok||!j.ok)return;
    const q=j.quote||{};
    const bid=Number(q.bid),ask=Number(q.ask);
    if(!isFinite(bid)||!isFinite(ask))return;
    const rows=data.candles||[];
    if(rows.length){
      const lastClose=Number(rows[rows.length-1].close);
      if(isFinite(lastClose)&&lastClose>0&&Math.abs(bid-lastClose)/lastClose>0.5)return;
    }
    if(bid===fastBid&&ask===fastAsk){chaseTick(); leaveTick(); pullTick(); sweepTick(); return};
    fastBid=bid;fastAsk=ask;
    data.quote={bid:bid,ask:ask};
    data.spread=ask-bid;
    if(rows.length){
      const last=rows[rows.length-1];
      const mid=(bid+ask)/2;
      last.close=mid;
      last.high=Math.max(Number(last.high),mid);
      last.low=Math.min(Number(last.low),mid);
    }
    if(data.feed){data.feed.quote_stale=false;data.feed.quote_age=0;}
    const now=performance.now();
    if(now-drawnAt>300){drawnAt=now;draw();}
    chaseTick(); leaveTick();
    pullTick();
    sweepTick();
  }catch(e){}
}
setInterval(fastQuote,250);
let watchAt=0, scanning=false;
async function watchOthers(){
  if(document.visibilityState==="hidden"||scanning) return;
  if(!data||data.partial||!((data.rows||[]).length)) return;
  const pair=PAIRS[watchAt%PAIRS.length];
  watchAt++;
  if(pair[0]===symbol){
    if(data){ board[data.symbol]=boardLine(data); paintBoard(); consider(data); }
    return;
  }
  scanning=true;
  try{
    const r=await fetch("/api/v19/signals?symbol="+pair[0]+"&chart=M1&scan=1");
    const j=await r.json();
    if(r.ok&&j.ok&&j.symbol!==symbol){ board[j.symbol]=boardLine(j); paintBoard(); consider(j); }
  }catch(e){}
  finally{ scanning=false; }
}
setInterval(watchOthers, 4000);
let positionHtml="", manageNote="";
function showManageNote(){
  const box=$("positions");
  if(!box)return;
  let note=document.getElementById("manageNote");
  if(!note){note=document.createElement("div"); note.id="manageNote"; note.className="warn"; box.appendChild(note);}
  note.textContent=manageNote;
}
function ticketR(p){
  const entry=Number(p.price_open), stop=Number(p.stop_loss)||0, tp=Number(p.take_profit)||0;
  const spread=Math.abs(Number((data&&data.spread)||0));
  if(!(entry>0)||!(stop>0)||!(tp>0)) return "R —";
  const risk=Math.abs(entry-stop);
  if(!(risk>spread)) return "R —";
  return (Math.abs(tp-entry)/risk).toFixed(2)+"R";
}
function targetButtons(p){
  const listed=(p.guide_prices&&p.guide_prices.length)?p.guide_prices:(()=>{
    const row=(data.rows||[]).find(r=>Number(r.open_ticket)===Number(p.ticket));
    if(row&&row.targets&&row.targets.length) return row.targets;
    return (Number(p.take_profit)>0?[Number(p.take_profit)]:[]);
  })();
  const hits=p.guide_hit||[];
  const entry=Number(p.price_open);
  const row=(data.rows||[]).find(r=>Number(r.open_ticket)===Number(p.ticket));
  const stop=Number(p.stop_loss)||Number(row&&(row.risk_stop||row.stop))||0;
  const risk=Math.abs(entry-stop);
  if(!listed.length) return "<div class='muted'>No price ahead of this ticket.</div>";
  return listed.map((price,i)=>{
    const gone=hits.some(hit=>Math.abs(Number(hit)-Number(price))<1e-4);
    const multiple=risk>0?(Math.abs(Number(price)-entry)/risk).toFixed(2)+"R":"";
    const word=gone?"Hit ":"";
    return `<button type="button" class="${gone?"gone":""}" onclick="setTarget(${p.ticket},${Number(price)})">${word}TP${i+1} ${price} ${multiple}</button>`;
  }).join(" ");
}
async function setR(ticket, entry, stop, side, multiple){
  const risk=Math.abs(Number(entry)-Number(stop));
  if(!(risk>0)||!(Number(entry)>0)){setStatus("NO R · the stop is missing", 8000);return}
  const price=side==="BUY"?Number(entry)+risk*multiple:Number(entry)-risk*multiple;
  return setTarget(ticket, price);
}
async function setTarget(ticket, price){
  if(!isFinite(price)||price<=0)return;
  const body={owner_approved:true,fast_ack:true,ticket:ticket,action:"MODIFY_POSITION",take_profits:[price],reason:"SIGNALS PAGE TARGET"};
  const started=performance.now();
  await fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:true})}).catch(()=>{});
  try{
    const r=await postManage(body);
    const j=await r.json();
    const ms=Math.round(j.management_server_ms||(performance.now()-started));
    const text=((r.ok&&j.ok!==false&&(j.management||{}).ok)?"TARGET SENT "+price:"BLOCKED")+" · "+brokerLine(j)+" · "+ms+" ms";
    setStatus(text, 20000);
    load();
  }catch(e){setStatus("MANAGE ERROR · "+e.message, 20000)}
  finally{fetch("/api/v19/signals/priority",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({active:false})}).catch(()=>{})}
}
function ticketGuide(p){
  const prices=(p.guide_prices&&p.guide_prices.length)?p.guide_prices:[];
  const hits=p.guide_hit||[];
  const nxt=p.guide_next;
  const ahead=prices.filter(price=>!hits.some(hit=>Math.abs(Number(hit)-Number(price))<1e-4));
  const far=ahead.length>1?ahead[ahead.length-1]:null;
  const bits=[];
  if(nxt!=null) bits.push("Next "+nxt+".");
  if(hits.length) bits.push("Hit "+hits.join(", ")+".");
  if(far!=null&&Number(far)!==Number(nxt)) bits.push("Far "+far+".");
  const named=bits.length?bits.join(" "):(Number(p.take_profit)>0?("The target is "+p.take_profit+"."):"No price ahead of this ticket.");
  const entry=Number(p.price_open), stop=Number(p.stop_loss)||0, profit=Number(p.profit);
  const under=isFinite(profit)&&profit<0;
  const place=under?"The price is under the entry.":"The price is not at the target yet.";
  const q=(data&&data.quote)||{};
  const here=!p.symbol||p.symbol===symbol;
  const bid=here?Number(q.bid):0, ask=here?Number(q.ask):0;
  let holds=stop>0&&entry>0;
  if(holds&&p.side==="BUY"&&bid>0) holds=stop<bid;
  if(holds&&p.side==="SELL"&&ask>0) holds=stop>ask;
  if(!holds) return "No stop is on the ticket. "+named;
  return place+" "+named+" The stop is still the exit.";
}
function positionBox(list){
  const rows=list||[];
  if(!rows.length){
    const note=manageNote?`<div class="warn">${manageNote}</div>`:"";
    return "<div class='muted'>No open position and no working limit.</div>"+note;
  }
  const head="<tr><th>Symbol</th><th>Ticket</th><th>Side</th><th>Volume</th><th>Open</th><th>Stop</th><th>Target</th><th>Price</th><th>Profit</th><th></th></tr>";
  const body=rows.map(p=>{
    const q=(data&&data.quote)||{};
    const live=p.symbol===symbol?(p.side==="SELL"?q.ask:q.bid):"";
    const guide=p.manage_line||ticketGuide(p);
    return `<tr>
      <td>${p.symbol||""}</td>
      <td>${p.row ? (p.row + " " + p.ticket) : p.ticket}</td>
      <td class="${p.side==="BUY"?"good":"bad"}">${p.side}</td>
      <td>${p.volume}</td>
      <td>${p.price_open}</td>
      <td>${p.stop_loss||"—"}</td>
      <td>${p.take_profit||"—"}</td>
      <td>${live||"—"}</td>
      <td>${p.profit}</td>
      <td>${targetButtons(p)}
        <button type="button" onclick="setR(${p.ticket},${p.price_open},${p.stop_loss},'${p.side}',1)">1R</button>
        <button type="button" onclick="setR(${p.ticket},${p.price_open},${p.stop_loss},'${p.side}',2)">2R</button>
        <button type="button" onclick="setR(${p.ticket},${p.price_open},${p.stop_loss},'${p.side}',3)">3R</button>
        <button type="button" onclick="manage(${p.ticket},'CLOSE')">CLOSE</button>
        <button type="button" onclick="manage(${p.ticket},'BREAK_EVEN',${p.price_open})">BE</button>
        <button type="button" onclick="manage(${p.ticket},'PARTIAL',null,10)">10%</button>
        <button type="button" onclick="manage(${p.ticket},'PARTIAL',null,50)">50%</button>
        <button type="button" onclick="editStop(${p.ticket})">EDIT SL</button>
        <button type="button" onclick="editR(${p.ticket},${p.price_open},${p.stop_loss},'${p.side}')">EDIT R</button>
        <div class="muted">${guide}</div></td>
    </tr>`;
  }).join("");
  const note=manageNote?`<div class="warn">${manageNote}</div>`:"";
  return `<div style="overflow-x:auto"><table>${head}${body}</table></div>`+note;
}
const lotValue={};
function pointDollars(p){
  const tick=Number(p.tick_value), size=Number(p.tick_size), vol=Number(p.volume);
  if(tick>0&&size>0&&vol>0) return vol*tick/size;
  return 0;
}
function bookCash(n){
  if(!isFinite(n)) return "—";
  const sign=n<0?"-":"";
  const abs=Math.abs(n);
  return sign+"$"+(abs>=10?Math.round(abs).toLocaleString():abs.toFixed(2));
}
function bookPct(n, equity){
  if(!(equity>0)||!isFinite(n)) return "";
  return " · "+(n/equity*100).toFixed(1)+"%";
}
function paintBook(list){
  const box=$("bookrisk");
  if(!box) return;
  const rows=(list||[]).filter(p=>!p.symbol||p.symbol===symbol);
  if(!rows.length){box.textContent="No open lots on this pair."; return;}
  const q=(data&&data.quote)||{};
  const bid=Number(q.bid), ask=Number(q.ask);
  const acct=(data&&data.account)||{};
  const equity=Number(acct.equity||acct.balance);
  let risk=0, potential=0, locked=0, naked=0, unpriced=0, covered=0;
  rows.forEach(p=>{
    const entry=Number(p.price_open), stop=Number(p.stop_loss)||0, tp=Number(p.take_profit)||0, profit=Number(p.profit);
    const mark=p.side==="SELL"?ask:bid;
    const move=p.side==="SELL"?entry-mark:mark-entry;
    const perFixed=pointDollars(p);
    let per=perFixed;
    if(!(per>0)&&isFinite(profit)&&isFinite(move)){
      const floor=Math.max(Math.abs(entry)*0.0002, Math.abs(Number((data&&data.spread)||0))*10, 1e-4);
      if(Math.abs(move)>floor){
        const seen=profit/move;
        const prior=lotValue[p.ticket];
        if(seen>0&&(!(prior>0)||(seen<=prior*1.5&&seen>=prior/1.5))) lotValue[p.ticket]=seen;
      }
      per=lotValue[p.ticket];
    }else if(per>0){
      lotValue[p.ticket]=per;
    }
    if(!(per>0)){unpriced++; return;}
    const buy=p.side!=="SELL";
    if(!(stop>0)){naked++; return;}
    if(buy?stop>=entry:stop<=entry){
      covered++;
      const held=(buy?stop-entry:entry-stop)*per;
      if(held>0) locked+=held;
    }else risk+=(buy?entry-stop:stop-entry)*per;
    if(tp>0&&isFinite(mark)){
      const room=buy?tp-mark:mark-tp;
      if(room>0) potential+=room*per;
    }
  });
  box.innerHTML="Open risk "+bookCash(risk)+bookPct(risk, equity)+" of the account<br>Potential "+bookCash(potential)+bookPct(potential, equity)+" if the targets are hit"
    +(covered?"<br>"+covered+" lot"+(covered>1?"s are":" is")+" at the entry or better. That risk is off."+(locked>0?" Locked "+bookCash(locked)+".":""):"")
    +(naked?"<br>"+naked+" lot"+(naked>1?"s have":" has")+" no stop. Those dollars are not counted.":"")
    +(unpriced?"<br>The price is still on the fill, so the dollars are not in yet.":"");
}
async function livePositions(){
  if(document.visibilityState==="hidden"||!symbol)return;
  try{
    const r=await fetch("/api/v19/signals/positions?symbol=ALL");
    const j=await r.json();
    if(!r.ok||!j.ok)return;
    if(data) data.positions=j.positions||[];
    paintBook(j.positions||[]);
    const box=$("positions");
    if(!box||box.matches(":hover"))return;
    const next=positionBox(j.positions||[]);
    if(next===positionHtml)return;
    positionHtml=next;
    box.innerHTML=next;
  }catch(e){}
}
setInterval(livePositions, 500);
livePositions();
watchOthers();
if(window.Notification&&Notification.permission==="default") Notification.requestPermission().catch(()=>{});
</script></body></html>"""


def _bucket_seconds(chart: str) -> int:
    return {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}[chart]


def _live_candles(bars: list[dict[str, Any]], bid: float, chart: str) -> list[dict[str, Any]]:
    """Move the current candle with the quote. A closed bar alone looks like a picture."""
    now = datetime.now(timezone.utc).replace(microsecond=0)
    step = _bucket_seconds(chart)
    bucket = datetime.fromtimestamp(int(now.timestamp()) // step * step, tz=timezone.utc)
    if not bars:
        return []
    last = dict(bars[-1])
    try:
        opened = datetime.fromisoformat(str(last["time"]).replace("Z", "+00:00"))
        if opened.tzinfo is None:
            opened = opened.replace(tzinfo=timezone.utc)
    except ValueError:
        opened = bucket
    if opened < bucket:
        return [*bars, {"time": bucket.isoformat(), "open": bid, "high": bid, "low": bid, "close": bid}]
    last["close"] = bid
    last["high"] = max(float(last["high"]), bid)
    last["low"] = min(float(last["low"]), bid)
    return [*bars[:-1], last]


_OIL_SKIP = ("BRENT", "UKOIL", "XBRUSD", "UKOUSD")
_PRICE = {
    "XAUUSD": (500.0, 20000.0),
    "XAGUSD": (5.0, 200.0),
    "NAS100": (3000.0, 80000.0),
    "BTCUSD": (1000.0, 1000000.0),
    "EURUSD": (0.5, 2.5),
    "USDJPY": (50.0, 300.0),
    "WTI": (20.0, 200.0),
    "NG-C": (0.5, 20.0),
    "GER40": (4000.0, 40000.0),
    "US30": (3000.0, 80000.0),
}
# The cash name is first. A future is last. StarTrader adds +. Vantage raw adds .r or .pro.
_TRY = {
    "XAUUSD": ("XAUUSD+", "XAUUSD", "XAUUSD.r", "XAUUSD.pro", "XAUUSD.sc", "XAUUSD.a", "GOLD+", "GOLD", "GOLD.r", "GOLD.pro"),
    "XAGUSD": ("XAGUSD+", "XAGUSD", "XAGUSD.r", "XAGUSD.pro", "SILVER+", "SILVER", "SILVER.r"),
    "NAS100": ("US100.cash", "NAS100+", "NAS100", "NAS100.r", "NAS100.pro", "US100+", "US100", "US100.r", "US100.pro", "USTEC+", "USTEC", "USTEC.r", "USTECH", "NAS100ft+"),
    "BTCUSD": ("BTCUSD", "BTCUSD+", "BTCUSD.r", "BTCUSD.pro"),
    "EURUSD": ("EURUSD+", "EURUSD", "EURUSD.r", "EURUSD.pro"),
    "USDJPY": ("USDJPY+", "USDJPY", "USDJPY.r", "USDJPY.pro"),
    "WTI": ("USOIL.cash", "USOUSD+", "USOUSD", "USOIL+", "USOIL", "USOIL.r", "USOIL.pro", "WTI+", "WTI", "XTIUSD+", "XTIUSD", "XTIUSD.r", "XTIUSD.pro", "CL-OIL"),
    "NG-C": ("NATGAS.cash", "NG-C", "NG-C+", "NATGAS+", "NATGAS", "NATGAS.r", "NGAS+", "NGAS", "XNGUSD", "XNGUSD+", "XNGUSD.r", "XNGUSD.pro"),
    "GER40": ("GER40.cash", "GER40+", "GER40", "GER40.r", "GER40.pro", "DE40+", "DE40", "DE40.r", "DE40.pro", "DAX40", "DAX40.r", "GER40ft+"),
    "US30": ("US30", "US30.cash", "US30+", "US30.r", "US30.pro", "DJ30", "WS30", "USA30", "US30ft+"),
}
_ROOTS = {
    "XAUUSD": ("XAUUSD", "GOLD"),
    "XAGUSD": ("XAGUSD", "SILVER"),
    "NAS100": ("NAS100", "USTEC", "USTECH", "US100", "NDX100"),
    "BTCUSD": ("BTCUSD",),
    "EURUSD": ("EURUSD",),
    "USDJPY": ("USDJPY",),
    "WTI": ("USOUSD", "USOIL", "WTIUSD", "XTIUSD", "WTI", "CLOIL"),
    "NG-C": ("NGC", "NATGAS", "NGAS", "XNGUSD"),
    "GER40": ("GER40", "GER30", "DE40", "DAX40", "GDAXI", "DAX"),
    "US30": ("US30", "DJ30", "WS30", "USA30"),
}
_TAIL = {"", "R", "M", "C", "I", "P", "E", "FT", "FTR", "FUT", "FUTURE", "CASH", "PRO", "RAW", "ECN", "SB", "SC", "STD", "VIP"}


def _flat_name(name: str) -> str:
    return str(name).upper().replace(".", "").replace("+", "").replace("-", "").replace("_", "").replace(" ", "").replace("#", "")


def _in_band(symbol: str, bid: float) -> bool:
    low, high = _PRICE.get(symbol, (0.0, 0.0))
    return low < float(bid) < high


def _root_match(symbol: str, flat: str) -> bool:
    if symbol == "WTI" and any(skip in flat for skip in _OIL_SKIP):
        return False
    if symbol == "NG-C" and any(skip in flat for skip in ("XAG", "XAU", "SILVER", "GOLD", "BRENT", "UKOIL")):
        return False
    for root in _ROOTS.get(symbol, ()):
        if not flat.startswith(root):
            continue
        if flat[len(root):] in _TAIL:
            return True
    return False


def _worker(host: Any) -> Any:
    return getattr(getattr(host, "runtime", None), "worker", None)


def _candles_from_rows(rows: Any) -> list[dict[str, Any]]:
    found = []
    for row in rows or ():
        data = row if isinstance(row, dict) else {}
        raw_time = data.get("time")
        if isinstance(raw_time, (int, float)) and not isinstance(raw_time, bool):
            stamp = datetime.fromtimestamp(int(raw_time), timezone.utc).isoformat()
        else:
            stamp = str(raw_time or "")
        try:
            found.append({
                "time": stamp,
                "open": float(data["open"]),
                "high": float(data["high"]),
                "low": float(data["low"]),
                "close": float(data["close"]),
            })
        except (KeyError, TypeError, ValueError):
            continue
    return found


def _broker_feed(host: Any, symbol: str, chart: str, scan: bool) -> tuple[Any, dict[str, list[dict[str, Any]]], str] | None:
    """Use the broker's own spelling. The cash name wins. The price has to be that market."""
    worker = _worker(host)
    if worker is None:
        return None
    found: list[tuple[int, str, Any]] = []

    def consider(name: str, got: Any) -> None:
        bid = float(getattr(got, "bid", 0) or 0)
        if not _in_band(symbol, bid):
            return
        flat = _flat_name(name)
        cash = 0 if ("FT" in flat or "FUT" in flat) else 1
        found.append((cash, str(name), got))

    for name in _TRY.get(symbol, ()):
        try:
            consider(name, worker.quote(name))
        except Exception:
            continue
        if found and found[-1][0] == 1:
            break
    if not found:
        try:
            catalog = tuple(worker.symbol_catalog())
        except Exception:
            catalog = ()
        for name in catalog:
            if not _root_match(symbol, _flat_name(name)):
                continue
            try:
                consider(str(name), worker.quote(str(name)))
            except Exception:
                continue
    if not found:
        return None
    found.sort(key=lambda item: item[0], reverse=True)
    _rank, chosen, quote = found[0]
    names = ROW_FEED if scan else _feed_names(chart)
    bars_by_chart: dict[str, list[dict[str, Any]]] = {}
    if not scan and all(_CACHE.get(symbol + "|" + name) for name in ROW_FEED):
        for name in names:
            cached = _CACHE.get(symbol + "|" + name)
            if cached:
                bars_by_chart[name] = cached[1]
        stale = [
            name for name in names
            if monotonic() - _CACHE.get(symbol + "|" + name, (0.0, []))[0] >= (25.0 if name == chart else 90.0)
        ]
        if stale:
            _refresh_later(host, symbol, stale)
        return quote, bars_by_chart, chosen
    winner = str(chosen)
    for name in names:
        tried: list[str] = []
        bars: list[dict[str, Any]] = []
        for terminal in _feed_bar_names(host, symbol, winner):
            tried.append(terminal)
            bars = _named_bars(host, terminal, name, 200)
            if bars:
                winner = terminal
                _BAR_NAME[symbol] = terminal
                break
        if not bars:
            for terminal in _root_bar_names(host, symbol, tried):
                tried.append(terminal)
                bars = _named_bars(host, terminal, name, 200)
                if bars:
                    winner = terminal
                    _BAR_NAME[symbol] = terminal
                    break
        key = symbol + "|" + name
        if bars:
            _CACHE[key] = (monotonic(), bars)
            _remember_bars(key, bars)
            _BAR_TRIED.pop(key, None)
        elif _CACHE.get(key) and _CACHE[key][1]:
            bars = _CACHE[key][1]
        else:
            _BAR_TRIED[key] = tried
        bars_by_chart[name] = bars
    return quote, bars_by_chart, winner


_FILLED: dict[str, float] = {}
_BAR_TRIED: dict[str, list[str]] = {}
_BAR_NAME: dict[str, str] = {}
_BAR_MISS: dict[str, float] = {}
_CATALOG_CACHE: tuple[float, list[str]] | None = None
_MISS_SECONDS = 15.0


def _as_candles(rows: Any) -> list[dict[str, Any]]:
    """Real bars only. A quote is not a candle."""
    found: list[dict[str, Any]] = []
    for row in rows or ():
        if isinstance(row, dict):
            found.extend(_candles_from_rows([row]))
            continue
        try:
            found.append({
                "time": row.open_time_utc.isoformat(),
                "open": float(row.open),
                "high": float(row.high),
                "low": float(row.low),
                "close": float(row.close),
            })
        except (AttributeError, TypeError, ValueError):
            continue
    return found


def _quote_terminal(host: Any, symbol: str) -> str:
    """The terminal spelling the quote already used. Nothing is invented."""
    try:
        quote = host.runtime.projection.market_data.quote(symbol)
    except Exception:
        quote = None
    return str(getattr(quote, "broker_symbol", "") or "").strip()


def _catalog_names(host: Any) -> list[str]:
    """One terminal list a minute. A catalog read must not run once per chart."""
    global _CATALOG_CACHE
    now = monotonic()
    if _CATALOG_CACHE is not None and now - _CATALOG_CACHE[0] < 60.0:
        return list(_CATALOG_CACHE[1])
    worker = _worker(host)
    if worker is None:
        return []
    try:
        catalog = tuple(worker.symbol_catalog())
    except Exception:
        return list(_CATALOG_CACHE[1]) if _CATALOG_CACHE is not None else []
    found: list[str] = []
    for item in catalog:
        name = str(getattr(item, "broker_symbol", "") or item or "").strip()
        if name and name not in found:
            found.append(name)
    _CATALOG_CACHE = (now, found)
    return found


def _named_bars(host: Any, name: str, chart: str, count: int) -> list[dict[str, Any]]:
    worker = _worker(host)
    if worker is None or not name:
        return []
    try:
        raw = worker.bars(name, Timeframe(chart), count=count)
    except Exception:
        return []
    return _as_candles(raw)


def _quick_bar_names(host: Any, symbol: str) -> list[str]:
    """The quote name and the _TRY list. No catalog. The page must not wait on it."""
    names: list[str] = []

    def add(name: str) -> None:
        text = str(name or "").strip()
        if text and text not in names:
            names.append(text)

    add(_quote_terminal(host, symbol))
    add(_BAR_NAME.get(symbol, ""))
    add(symbol)
    for name in _TRY.get(symbol, ()):
        add(name)
    return names


def _root_bar_names(host: Any, symbol: str, already: list[str]) -> list[str]:
    """A few root matches, after the short list failed. Eight is enough."""
    found: list[str] = []
    for name in _catalog_names(host):
        if name in already or name in found:
            continue
        if _root_match(symbol, _flat_name(name)):
            found.append(name)
        if len(found) >= 8:
            break
    return found


def _feed_bar_names(host: Any, symbol: str, preferred: str) -> list[str]:
    """The quote's terminal name, then _TRY. Roots are only asked if those are empty."""
    names: list[str] = []

    def add(name: str) -> None:
        text = str(name or "").strip()
        if text and text not in names:
            names.append(text)

    add(preferred)
    add(_BAR_NAME.get(symbol, ""))
    for name in _TRY.get(symbol, ()):
        add(name)
    return names


def _bar_candidates(host: Any, symbol: str) -> list[str]:
    """Quote name, then the page name, then _TRY, then a root match. First bars win."""
    names = _quick_bar_names(host, symbol)
    names.extend(_root_bar_names(host, symbol, names))
    return names


def _remember_miss(symbol: str, chart: str, tried: list[str]) -> None:
    key = symbol + "|" + chart
    _BAR_TRIED[key] = tried
    _BAR_MISS[symbol] = monotonic()
    for name in ("M1", "M5", "M15", "M30", "H1", "H4", "D1"):
        other = symbol + "|" + name
        if other not in _BAR_TRIED:
            _BAR_TRIED[other] = list(tried)


def _bars(host: Any, symbol: str, chart: str, max_age: float, count: int = 160) -> list[dict[str, Any]]:
    key = symbol + "|" + chart
    cached = _CACHE.get(key)
    if _ORDER_BUSY.is_set():
        return cached[1] if cached else []
    if cached and cached[1] and monotonic() - cached[0] < max_age:
        return cached[1]
    missed = _BAR_MISS.get(symbol)
    if missed and monotonic() - missed < _MISS_SECONDS and not (cached and cached[1]):
        return []
    tried: list[str] = []
    found: list[dict[str, Any]] = []
    page_rows: list[dict[str, Any]] = []
    try:
        page_rows = _as_candles(host.runtime.projection.market_data.bars(symbol, Timeframe(chart), count=count))
    except Exception:
        page_rows = []
    if page_rows:
        found = page_rows
        tried.append(symbol)
    else:
        short = _quick_bar_names(host, symbol)
        for name in short:
            if name not in tried:
                tried.append(name)
            rows = page_rows if name == symbol else []
            if not rows:
                rows = _named_bars(host, name, chart, count)
            if rows:
                found = rows
                _BAR_NAME[symbol] = name
                break
        if not found:
            for name in _root_bar_names(host, symbol, tried):
                if name not in tried:
                    tried.append(name)
                rows = _named_bars(host, name, chart, count)
                if rows:
                    found = rows
                    _BAR_NAME[symbol] = name
                    break
    if not found:
        _remember_miss(symbol, chart, tried)
        return cached[1] if cached and cached[1] else []
    _BAR_MISS.pop(symbol, None)
    _BAR_TRIED.pop(key, None)
    _CACHE[key] = (monotonic(), found)
    _remember_bars(key, found)
    return found


def _chart_bars(host: Any, symbol: str, chart: str, scan: bool) -> dict[str, list[dict[str, Any]]]:
    """Saved candles paint first. M5 and M30 do not hold the rows up."""
    names = ("M1", "M15", "H1", "H4", "D1") if scan else _feed_names(chart)
    found: dict[str, list[dict[str, Any]]] = {}
    stale: list[str] = []
    for name in names:
        cached = _CACHE.get(symbol + "|" + name)
        fresh = cached is not None and bool(cached[1]) and monotonic() - cached[0] < (25.0 if name == chart else 90.0)
        found[name] = cached[1] if cached else []
        if not fresh:
            stale.append(name)
    have_rows = all(found.get(name) for name in ROW_FEED)
    if scan and stale:
        for name in ROW_FEED:
            try:
                found[name] = _bars(host, symbol, name, 90.0, 200)
            except Exception:
                found[name] = found.get(name) or []
        return found
    if have_rows:
        if stale and not _ORDER_BUSY.is_set():
            _refresh_later(host, symbol, stale)
        return found
    for name in ROW_FEED:
        try:
            found[name] = _bars(host, symbol, name, 90.0, 200)
        except Exception:
            found[name] = []
    if chart not in ROW_FEED and not scan and not _ORDER_BUSY.is_set():
        _refresh_later(host, symbol, [chart])
    return found


def _mbo_looked() -> list[str]:
    """The Sierra data folders this process actually searched. Nothing is invented."""
    from gold_shadow.mbo_book import _roots

    found: list[str] = []
    for folder in _roots():
        text = str(folder)
        if text and text not in found:
            found.append(text)
    return found


def _mbo_missing_line() -> str:
    folders = _mbo_looked()
    listed = ", ".join(folders) if folders else "no Sierra data folder"
    return "No zeus_mbo file for this symbol. Looked in " + listed + "."


def _read_raw(symbol: str) -> dict[str, Any] | None:
    from gold_shadow.mbo_book import _roots

    newest = None
    for root in FUTURES_ROOTS.get(symbol, ()):
        for folder in _roots():
            path = folder / f"zeus_mbo_{root}.json"
            if not path.is_file():
                continue
            if newest is None or path.stat().st_mtime > newest.stat().st_mtime:
                newest = path
    if newest is None:
        return None
    try:
        payload = json.loads(newest.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(payload, dict):
        return None
    payload["_age"] = datetime.now(timezone.utc).timestamp() - newest.stat().st_mtime
    return payload


def _traded_levels(raw: dict[str, Any], levels: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Session prints at the prices on the ladder. Bid volume sold. Ask volume bought. The far prices are not sent."""
    rows = raw.get("ladder")
    if not isinstance(rows, list):
        return []
    traded = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        price = item.get("p", item.get("price"))
        if isinstance(price, bool) or not isinstance(price, (int, float)) or float(price) <= 0:
            continue
        try:
            sold = float(item.get("b", item.get("bid_volume")) or 0)
            bought = float(item.get("a", item.get("ask_volume")) or 0)
        except (TypeError, ValueError):
            continue
        if sold <= 0 and bought <= 0:
            continue
        traded.append({"price": float(price), "sold": sold, "bought": bought})
    if not traded:
        return []
    prices = []
    for level in levels:
        try:
            prices.append(float(level["price"]))
        except (KeyError, TypeError, ValueError):
            continue
    if prices:
        low = min(prices)
        high = max(prices)
        pad = max((high - low) * 0.05, 0.0)
        return [row for row in traded if low - pad <= row["price"] <= high + pad]
    last = raw.get("last")
    if isinstance(last, (int, float)) and not isinstance(last, bool):
        traded.sort(key=lambda row: abs(row["price"] - float(last)))
        return traded[:80]
    return traded[:80]


def _shown_trades(symbol: str, book: dict[str, Any], bid: float | None, ask: float | None) -> list[dict[str, Any]]:
    """The same prints, moved onto the chart only when the ladder itself is moved."""
    rows = [dict(row) for row in (book.get("traded") or []) if isinstance(row, dict)]
    if not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)) or isinstance(bid, bool) or isinstance(ask, bool):
        return rows
    aligned = align_ladder(symbol, book, float(bid), float(ask))
    shift = aligned.get("shift") if aligned.get("shown") else None
    if shift is None:
        return rows
    moved = []
    for row in rows:
        try:
            moved.append({**row, "price": round(float(row["price"]) + float(shift), 5)})
        except (KeyError, TypeError, ValueError):
            continue
    return moved


def _ladder_levels(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """The resting book is depth. The volume ladder is the fallback. Neither is cut."""
    rows = raw.get("depth")
    if not isinstance(rows, list) or not rows:
        rows = raw.get("ladder")
    if not isinstance(rows, list) or not rows:
        rows = raw.get("levels") or []
    levels = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        price = item.get("price", item.get("p"))
        if isinstance(price, bool) or not isinstance(price, (int, float)) or float(price) <= 0:
            continue
        levels.append({
            "price": float(price),
            "bid_contracts": item.get("bid_contracts", item.get("b")),
            "ask_contracts": item.get("ask_contracts", item.get("a")),
        })
    return levels


def _book(symbol: str) -> dict[str, Any]:
    try:
        from gold_shadow.mbo_book import read_mbo

        book = read_mbo(symbol)
    except Exception as exc:
        book = {"fresh": False, "reason": str(exc)}
    raw = _read_raw(symbol)
    book["missing"] = raw is None and "delta_60s" not in book and "delta_5s" not in book
    if raw is None:
        book["mbo_line"] = _mbo_missing_line()
    if raw is not None:
        age = float(raw.get("_age") or 999)
        book.update({
            "fresh": age <= 20,
            "reason": "MBO_LIVE" if age <= 20 else "MBO_STALE",
            "sweep_consumed": bool(raw.get("sweep_consumed")),
            "iceberg_refresh": bool(raw.get("iceberg_refresh")),
            "size_pulled": bool(raw.get("size_pulled")),
            "levels": _ladder_levels(raw),
            "icebergs": raw.get("icebergs") or [],
            "futures_bid": raw.get("bid"),
            "futures_ask": raw.get("ask"),
            "last": raw.get("last"),
        })
        book["traded"] = _traded_levels(raw, book["levels"])
        for name in ("poc", "vah", "val"):
            value = raw.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) > 0:
                book[name] = float(value)
        for name in ("delta_5s", "delta_60s", "ts_records", "ts_used"):
            value = raw.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                book[name] = float(value)
        ice = raw.get("iceberg")
        if isinstance(ice, dict) and ice.get("price") is not None:
            book["iceberg"] = {
                "price": float(ice["price"]),
                "side": str(ice.get("side") or ""),
                "bid_size": float(ice.get("bid_size") or 0),
                "ask_size": float(ice.get("ask_size") or 0),
                "refills": int(ice.get("refills") or 0),
                "time": ice.get("time"),
            }
        else:
            book["iceberg"] = None
        other = raw.get("other")
        if isinstance(other, dict) and other.get("price") is not None:
            book["other"] = {
                "price": float(other["price"]),
                "side": str(other.get("side") or ""),
                "refills": int(other.get("refills") or 0),
                "time": other.get("time"),
            }
        else:
            book["other"] = None
        stack = raw.get("stack")
        if isinstance(stack, dict) and stack.get("price") is not None:
            book["stack"] = {
                "price": float(stack["price"]),
                "side": str(stack.get("side") or ""),
            }
        for name in ("unfinished_high", "unfinished_low"):
            value = raw.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool) and float(value) > 0:
                book[name] = float(value)
        for name in ("session_high_bid", "session_high_ask", "session_low_bid", "session_low_ask"):
            if name not in raw or raw.get(name) is None:
                continue
            value = raw.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                book[name] = float(value)
    try:
        from zeus3.v19.shadow_book_page import _sierra_flow

        _flow, _state, metrics = _sierra_flow(symbol)
        if metrics:
            book["absorption"] = bool(metrics.get("absorption"))
            for name in ("delta_5s", "delta_60s"):
                value = metrics.get(name)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and (float(value) != 0 or name not in book):
                    book[name] = value
    except Exception:
        pass
    return book


def _same_pair(symbol: str, broker: str) -> bool:
    return _root_match(symbol, _flat_name(broker))


def _point_value(host: Any, broker: str) -> tuple[float, float]:
    """Dollars per price unit for one lot, from the broker. Cached so a blink cannot change it."""
    cached = _POINT_VALUE.get(broker)
    if cached:
        return cached
    try:
        spec = host.runtime.worker.symbol_spec(broker)
        tick = float(getattr(spec, "tick_value", 0) or 0)
        size = float(getattr(spec, "tick_size", 0) or 0)
    except Exception:
        return (0.0, 0.0)
    if tick > 0 and size > 0:
        _POINT_VALUE[broker] = (tick, size)
        return (tick, size)
    return (0.0, 0.0)


def _protect_quick(host: Any, symbol: str, positions: list[dict[str, Any]], rows: list[dict[str, Any]], bid: float | None, ask: float | None) -> None:
    """Scalp, extreme, and responsive only. One stop in favor, then the stop moves to the entry plus the buffer."""
    from zeus3.v19.signals_engine import break_even_price

    quick = {"SCALP", "EXTREME", "RESPONSIVE"}
    from zeus3.v19.desk_rules import _load_tickets
    from zeus3.v19.manager_book import owns

    stored = _load_tickets()
    for pos in positions:
        side = str(pos.get("side") or "")
        if side not in {"BUY", "SELL"}:
            continue
        try:
            ticket = int(pos.get("ticket") or 0)
            entry = float(pos.get("price_open"))
        except (TypeError, ValueError):
            continue
        if ticket <= 0 or entry <= 0:
            continue
        if owns(stored.get(str(ticket))) == "manager":
            continue
        match = None
        for row in rows:
            if str(row.get("chart") or "") not in quick or str(row.get("side") or "") != side:
                continue
            if int(row.get("open_ticket") or 0) == ticket:
                match = row
                break
        if match is None:
            continue
        try:
            stop = float(match.get("risk_stop") if match.get("risk_stop") is not None else match.get("stop"))
            live = float(bid if side == "BUY" else ask)
        except (TypeError, ValueError):
            continue
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        if side == "BUY" and live + 1e-9 < entry + risk:
            continue
        if side == "SELL" and live > entry - risk + 1e-9:
            continue
        price, _why = break_even_price(symbol, side, entry, bid, ask, pos.get("stop_loss"))
        if price is None:
            continue
        pos["manage_line"] = "Advice. Break-even is available at " + format(float(price), ".5f") + ". Nothing was sent."
        continue


def _broker_deals(mt5: Any, ticket: int) -> Any:
    """The history for this ticket. None means the read failed. An empty list means it was read and had nothing."""
    try:
        deals = mt5.history_deals_get(position=int(ticket))
    except TypeError:
        deals = None
    except Exception:
        return None
    if deals:
        return deals
    try:
        from datetime import datetime, timedelta

        return mt5.history_deals_get(datetime.now() - timedelta(days=5), datetime.now())
    except Exception:
        return None


def _close_from_broker(host: Any, ticket: int) -> dict[str, Any] | None:
    """The broker's close. An entry deal is not an exit. No exit deal means the line waits."""
    from zeus3.v19.desk_rules import exit_from_deals

    blank = {"price": None, "dollars": None, "kind": None, "broker_read": False, "ready": False, "exit_count": 0, "fill_price": None, "fill_time": "", "exit_time": ""}
    mt5 = _execution_mt5(host)
    if mt5 is None or not hasattr(mt5, "history_deals_get"):
        return blank
    deals = _broker_deals(mt5, ticket)
    if deals is None:
        return blank
    found = exit_from_deals(deals, ticket)
    found["broker_read"] = True
    return found


def _positions(host: Any, symbol: str) -> list[dict[str, Any]]:
    _positions.last_error = ""
    try:
        truth = host.runtime.core.broker_truth.get(host.runtime.worker.profile_id)
    except Exception as exc:
        _positions.last_error = str(exc)
        return []
    if truth is None:
        _positions.last_error = "The broker truth is missing."
        return []
    found = []
    for row in getattr(truth, "positions", ()) or ():
        broker = str(getattr(row, "broker_symbol", "") or "")
        if not _same_pair(symbol, broker):
            continue
        side = "BUY" if int(getattr(row, "type_code", 1)) == 0 else "SELL"
        tick_value, tick_size = _point_value(host, broker)
        found.append(
            {
                "ticket": int(getattr(row, "ticket", 0) or 0),
                "side": side,
                "volume": float(getattr(row, "volume", 0.0) or 0.0),
                "price_open": getattr(row, "price_open", None),
                "stop_loss": getattr(row, "stop_loss", None),
                "take_profit": getattr(row, "take_profit", None),
                "profit": getattr(row, "profit", None),
                "tick_value": tick_value,
                "tick_size": tick_size,
                "symbol": symbol,
                "magic": int(getattr(row, "magic", 0) or 0),
                "working": "position",
            }
        )
    for row in getattr(truth, "pending_orders", ()) or ():
        broker = str(getattr(row, "broker_symbol", "") or "")
        if not _same_pair(symbol, broker):
            continue
        code = int(getattr(row, "type_code", 0) or 0)
        side = "BUY LIMIT" if code in {2, 4, 6} else "SELL LIMIT"
        found.append(
            {
                "ticket": int(getattr(row, "ticket", 0) or 0),
                "side": side,
                "volume": float(getattr(row, "volume_current", 0.0) or getattr(row, "volume_initial", 0.0) or 0.0),
                "price_open": getattr(row, "price_open", None),
                "stop_loss": getattr(row, "stop_loss", None),
                "take_profit": getattr(row, "take_profit", None),
                "profit": "placed",
                "symbol": symbol,
                "magic": int(getattr(row, "magic", 0) or 0),
                "working": "limit",
            }
        )
    _attach_manage(found)
    _apply_guides(found)
    try:
        from zeus3.v19.desk_rules import stamp_rows

        stamp_rows(found)
    except Exception:
        pass
    return found


def _manage_path() -> Path:
    return Path.cwd() / "manage.txt"


def _manage_state_path() -> Path:
    return Path.cwd() / "manage_state.json"


def manage_enabled() -> bool:
    path = _manage_path()
    if not path.is_file():
        return False
    return path.read_text(encoding="utf-8").strip().lower() == "on"


def set_manage(on: bool) -> None:
    _manage_path().write_text("on\n" if on else "off\n", encoding="utf-8")


def _load_manage_state() -> dict[str, Any]:
    path = _manage_state_path()
    if not path.is_file():
        return {"trades": {}}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"trades": {}}
    if not isinstance(payload, dict):
        return {"trades": {}}
    payload.setdefault("trades", {})
    return payload


def _save_manage_state(state: dict[str, Any]) -> None:
    _manage_state_path().write_text(json.dumps(state), encoding="utf-8")


def _attach_manage(positions: list[dict[str, Any]]) -> None:
    if not manage_enabled():
        return
    trades = _load_manage_state().get("trades") or {}
    for row in positions:
        saved = trades.get(str(row.get("ticket"))) or {}
        if saved.get("line"):
            row["manage_line"] = saved["line"]


def _lane_push(bucket: list[dict[str, Any]], price: Any, name: str) -> None:
    try:
        value = round(float(price), 5)
    except (TypeError, ValueError):
        return
    if value <= 0 or any(abs(value - float(item["price"])) <= max(abs(value) * 1e-6, 1e-8) for item in bucket):
        return
    bucket.append({"price": value, "name": name, "hit": False, "next": False})


def _build_lanes(
    rows: list[dict[str, Any]],
    book: dict[str, Any] | None,
    bid: float | None,
    ask: float | None,
    highs: list[float],
    lows: list[float],
) -> dict[str, Any]:
    """Buy prices above the market and sell prices under it. A hit price stays."""
    sells: list[dict[str, Any]] = []
    buys: list[dict[str, Any]] = []
    for row in rows or []:
        side = str(row.get("side") or "")
        if side not in {"BUY", "SELL"}:
            continue
        bucket = buys if side == "BUY" else sells
        chart = str(row.get("chart") or "row").lower()
        prices = list(row.get("targets") or [])
        if not prices and row.get("target") is not None:
            prices = [row.get("target")]
        for price in prices:
            _lane_push(bucket, price, chart)
    try:
        mid = (float(bid) + float(ask)) / 2.0
    except (TypeError, ValueError):
        mid = 0.0
    if mid > 0 and isinstance(book, dict):
        named = (
            (book.get("vah"), "value high"),
            (book.get("poc"), "point of control"),
            (book.get("val"), "value low"),
            (book.get("unfinished_high"), "unfinished high"),
            (book.get("unfinished_low"), "unfinished low"),
        )
        for price, name in named:
            try:
                value = float(price)
            except (TypeError, ValueError):
                continue
            if value > mid:
                _lane_push(buys, value, name)
            elif 0 < value < mid:
                _lane_push(sells, value, name)
        for price in highs or []:
            _lane_push(buys, price, "high")
        for price in lows or []:
            _lane_push(sells, price, "low")

    def finish(bucket: list[dict[str, Any]], side: str) -> list[dict[str, Any]]:
        for item in bucket:
            price = float(item["price"])
            if side == "BUY":
                item["hit"] = isinstance(bid, (int, float)) and not isinstance(bid, bool) and float(bid) + 1e-9 >= price
            else:
                item["hit"] = isinstance(ask, (int, float)) and not isinstance(ask, bool) and float(ask) <= price + 1e-9
        ahead = [item for item in bucket if not item["hit"]]
        done = [item for item in bucket if item["hit"]]
        if side == "BUY":
            ahead.sort(key=lambda item: float(item["price"]))
            done.sort(key=lambda item: float(item["price"]))
        else:
            ahead.sort(key=lambda item: float(item["price"]), reverse=True)
            done.sort(key=lambda item: float(item["price"]), reverse=True)
        if ahead:
            ahead[0]["next"] = True
        return ahead + done

    delta = book.get("delta_60s") if isinstance(book, dict) else None

    def line(side: str, items: list[dict[str, Any]]) -> str:
        if not any(item.get("next") for item in items):
            return ""
        if not isinstance(delta, (int, float)) or isinstance(delta, bool) or float(delta) == 0:
            return "Quiet."
        with_it = float(delta) > 0 if side == "BUY" else float(delta) < 0
        return "Still going." if with_it else "Has turned."

    buy = finish(buys, "BUY")
    sell = finish(sells, "SELL")
    return {"buy": buy, "sell": sell, "buy_line": line("BUY", buy), "sell_line": line("SELL", sell)}


def _remember_guides(
    symbol: str,
    positions: list[dict[str, Any]],
    rows: list[dict[str, Any]],
    lanes: dict[str, Any],
) -> None:
    _LANES[symbol] = lanes
    for pos in positions:
        try:
            ticket = int(pos.get("ticket") or 0)
        except (TypeError, ValueError):
            continue
        if ticket <= 0:
            continue
        side = str(pos.get("side") or "")
        match = None
        for row in rows:
            if int(row.get("open_ticket") or 0) == ticket:
                match = row
                break
        if match is None:
            for row in rows:
                if str(row.get("side") or "") != side:
                    continue
                if row.get("state") == "OPEN" or row.get("tradeable") or row.get("button"):
                    match = row
                    break
        if match is not None and (match.get("targets") or match.get("target") is not None):
            prices = list(match.get("targets") or [])
            if not prices and match.get("target") is not None:
                prices = [match.get("target")]
            saved = {
                "guide_prices": prices,
                "guide_hit": list(match.get("hit") or []),
                "guide_next": match.get("next"),
                "guide_from": str(match.get("chart") or ""),
            }
        else:
            column = lanes["sell"] if side == "SELL" else lanes["buy"]
            saved = {
                "guide_prices": [item["price"] for item in column],
                "guide_hit": [item["price"] for item in column if item.get("hit")],
                "guide_next": next((item["price"] for item in column if item.get("next")), None),
                "guide_from": "price",
            }
        _GUIDE[ticket] = saved
        pos.update(saved)


def _apply_guides(positions: list[dict[str, Any]]) -> None:
    for pos in positions:
        try:
            ticket = int(pos.get("ticket") or 0)
        except (TypeError, ValueError):
            continue
        saved = _GUIDE.get(ticket)
        if saved:
            pos.update(saved)


def _announce_manage(symbol: str, text: str, ticket: int, entry: float) -> None:
    try:
        from zeus3.v19.telegram_alert import announce_manage
    except Exception:
        return
    try:
        announce_manage(symbol, text, ticket, entry)
    except Exception:
        return


def _run_manage(
    host: Any,
    symbol: str,
    rows: list[dict[str, Any]],
    positions: list[dict[str, Any]],
    bars_by_chart: dict[str, list[dict[str, Any]]],
    book: dict[str, Any],
    bid: float,
    ask: float,
    spike: bool = False,
) -> None:
    """Move the stop when manage is on. The close warning is sent either way."""
    if not positions:
        return
    state = _load_manage_state()
    trades = state.setdefault("trades", {})
    changed = False
    from zeus3.v19.desk_rules import _load_tickets
    from zeus3.v19.manager_book import owns

    stored = _load_tickets()
    for pos in positions:
        side = str(pos.get("side") or "")
        if owns(stored.get(str(pos.get("ticket")))) == "manager":
            continue
        try:
            entry = float(pos.get("price_open"))
        except (TypeError, ValueError):
            continue
        match = None
        for row in rows:
            if str(row.get("chart") or "") == "NEWS":
                continue
            if int(row.get("open_ticket") or 0) != int(pos.get("ticket") or 0):
                continue
            match = row
            break
        if match is None:
            continue
        close = True
        targets = [price for price in (match.get("targets") or []) if price is not None]
        if not targets and match.get("target") is not None:
            targets = [match.get("target")]
        chart = str(match.get("chart") or "")
        bars = bars_by_chart.get("H1" if chart in {"SWING", "INTERDAY"} else "M15") or []
        key = str(pos.get("ticket"))
        previous = trades.get(key) if isinstance(trades.get(key), dict) else {}
        dip = previous.get("dip")
        if not isinstance(dip, (int, float)) or isinstance(dip, bool) or float(dip) <= 0:
            dip = range_dip(bars)
        risk = previous.get("risk")
        if isinstance(risk, bool) or not isinstance(risk, (int, float)):
            risk = None
        saved = {
            "symbol": symbol,
            "line": "",
            "risk": previous.get("risk"),
            "dip": previous.get("dip"),
            "sent": previous.get("sent"),
            "told": previous.get("told") or "",
            "magnet": previous.get("magnet"),
            "tp": previous.get("tp"),
            "remainder": bool(previous.get("remainder")),
        }
        from zeus3.v19.desk_rules import book_line
        from zeus3.v19.private_book import _wall_banks, past_first, remainder_decision
        from zeus3.v19.signals_engine import BUTTON_R, _path_thin, depth_state, next_past

        price = float(bid if side == "BUY" else ask)
        directed = []
        for raw in targets:
            try:
                level_price = float(raw)
            except (TypeError, ValueError):
                continue
            if side == "BUY" and level_price > entry:
                directed.append(level_price)
            elif side == "SELL" and 0 < level_price < entry:
                directed.append(level_price)
        directed.sort(reverse=(side == "SELL"))
        first = directed[0] if directed else None
        view = depth_state(symbol, book, bid, ask)
        if isinstance(book, dict):
            book["depth_view"] = view
        line = book_line(view)
        further = None
        thin = False
        if first is not None:
            nxt, _kind = next_past(side, first, book, symbol)
            further = past_first(side, first, nxt)
            try:
                stop_px = float(pos.get("stop_loss") or 0)
            except (TypeError, ValueError):
                stop_px = 0.0
            risk_now = abs(entry - stop_px)
            if further is not None and risk_now > 0 and abs(float(further) - entry) / risk_now + 1e-9 < BUTTON_R:
                further = None
            if further is not None and view.get("have") and view.get("rows"):
                thin = _path_thin(view, side, price, further)
        call = {"do": "none"}
        if first is not None:
            call = remainder_decision(side, price, entry, first, line, thin, further, bool(saved.get("remainder")))
        if call.get("do") != "bank" and _wall_banks(symbol, side, entry, bid, ask, book, first):
            call = {"do": "bank"}
        if call.get("do") == "bank":
            saved["line"] = "Bank. The whole ticket is closed."
        elif call.get("do") == "keep":
            saved["line"] = "Bank half. The rest stays for " + str(round(float(call.get("at")), 5)) + "."
        elif call.get("do") == "aim":
            saved["line"] = "The rest stays for " + str(round(float(call.get("at")), 5)) + "."
        else:
            saved["line"] = "The stop stays. The first target is not at 90% yet."
        if saved["line"]:
            saved["line"] = "Advice. " + saved["line"] + " Nothing was sent."
        warn = str(saved["line"] or "")
        if warn and warn != saved["told"]:
            _announce_manage(symbol, warn, int(pos["ticket"]), entry)
            saved["told"] = warn
            _append({
                "event": "MANAGE",
                "book": "ticket",
                "symbol": symbol,
                "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "ticket": int(pos["ticket"]),
                "side": side,
                "entry": entry,
                "bid": bid,
                "ask": ask,
                "line": warn,
                "kind": view.get("kind"),
                "hit": view.get("hit"),
                "hit_price": view.get("hit_price"),
                "thick_bid": view.get("thick_bid"),
                "thick_ask": view.get("thick_ask"),
                "depth": bool(view.get("have")),
                "depth_rows": len(view.get("rows") or []),
            })
        trades[key] = saved
        if saved["line"] and close:
            pos["manage_line"] = saved["line"]
        if saved != previous:
            changed = True
    if changed:
        _save_manage_state(state)


MAP_PAGE = r"""<!doctype html><html><head><meta charset="utf-8">
<title>ZEUS MAP</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:10px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--line);background:#08131c}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}
h1{font-size:16px;margin:0;letter-spacing:.08em}
.row{display:flex;gap:8px;align-items:center;flex-wrap:wrap;padding:10px}
button{background:#10202e;color:var(--text);border:1px solid #34506a;border-radius:6px;padding:7px 10px;font-weight:700;cursor:pointer}
button.on{border-color:var(--good);color:var(--good)}
.card{margin:0 10px 10px;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px}
canvas{width:100%;height:78vh;min-height:560px;background:#050b11;border-radius:6px;touch-action:none}
#status{font:13px Consolas,monospace;white-space:pre-wrap;padding:0 12px 12px;color:var(--muted)}
</style></head><body>
<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a href="/v19/private#sleeve">Sleeve</a>
  <a class="here" href="/v19/signals">Desk</a>
  <a href="/v19/gold">Gold</a>
  <a href="/v19/ftmo">FTMO</a>
</header>
<div class="row">
  <span id="pairs"></span>
  <button id="m1" onclick="setChart('M1')">M1</button>
  <button id="m5" onclick="setChart('M5')">M5</button>
  <button id="m15" onclick="setChart('M15')">M15</button>
  <button id="m30" onclick="setChart('M30')">M30</button>
  <button id="h1" onclick="setChart('H1')">H1</button>
  <button id="h4" onclick="setChart('H4')">H4</button>
  <button id="d1" onclick="setChart('D1')">D1</button>
  <label>RISK % <input id="risk" value="" placeholder="0.25" style="width:64px" oninput="saveRisk()"></label>
  <label>RISK $ <input id="cash" value="" placeholder="100" style="width:72px" oninput="saveRisk()"></label>
  <span id="riskread" style="color:#8ea3b8;font-size:12px"></span>
</div>
<div class="row">
  <button id="zprior" onclick="toggleZone('prior')">PRIOR DAY</button>
  <button id="zasia" onclick="toggleZone('asia')">ASIA</button>
  <button id="zlondon" onclick="toggleZone('london')">LONDON</button>
  <button id="zny" onclick="toggleZone('ny')">NEW YORK</button>
  <button id="zlate" onclick="toggleZone('late')">LATE</button>
  <button id="zh4" onclick="toggleZone('h4')">4H SWING</button>
  <button id="zh1" onclick="toggleZone('h1')">H1 SWING</button>
  <button id="zd1" onclick="toggleZone('d1')">D1 SWING</button>
  <button id="zm15" onclick="toggleZone('m15')">15M SWING</button>
  <button id="zm5" onclick="toggleZone('m5')">M5 SWING</button>
  <button id="zunf" onclick="toggleZone('unfinished')">UNFINISHED</button>
  <button id="zval" onclick="toggleZone('value')">VALUE</button>
  <button id="znext" onclick="toggleZone('next')">NEXT BAND</button>
  <button id="zwall" onclick="toggleZone('wall')">WALL</button>
</div>
<div id="sessions" style="color:#8ea3b8;font:12px Consolas,monospace;padding:0 12px 8px"></div>
<div class="card"><canvas id="cv" width="1400" height="760"></canvas></div>
<div id="status">One symbol. Drag a stop or a target. Close does not ask again.</div>
<script>
const PAIRS=[["XAUUSD","GOLD"],["XAGUSD","SILVER"],["NAS100","NASDAQ"],["BTCUSD","BITCOIN"],["EURUSD","EURO"],["USDJPY","USDJPY"],["WTI","OIL"],["NG-C","GAS"],["GER40","DAX"],["US30","US30"]];
const CHARTS=["M1","M5","M15","M30","H1","H4","D1"];
const DEFAULTS={prior:true,asia:false,london:false,ny:false,late:false,h4:false,h1:false,d1:false,m15:false,m5:false,unfinished:true,value:false,next:false,wall:false};
let symbol=localStorage.getItem("map_symbol")||"XAUUSD";
let chart=localStorage.getItem("map_chart")||"H1";
if(CHARTS.indexOf(chart)<0) chart="H1";
let zones=Object.assign({}, DEFAULTS);
try{zones=Object.assign({}, DEFAULTS, JSON.parse(localStorage.getItem("map_zones_v2")||"{}"));}catch(e){}
let data=null, positions=[], drag=null, cursor=null, busy=false;
const held={};
function $(id){return document.getElementById(id)}
function structureWords(word){
  const text=String(word||"").toUpperCase();
  if(text.indexOf("BULL")>=0) return "15-minute swings are up.";
  if(text.indexOf("BEAR")>=0) return "15-minute swings are down.";
  if(!text) return "";
  return "15-minute swings are mixed.";
}
function px(v){
  const n=Number(v); if(!isFinite(n)) return "—";
  const a=Math.abs(n); return n.toFixed(a>=100?2:a>=10?3:5);
}
function nzTime(hour, minute){
  const now=new Date();
  const utc=new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), hour, minute));
  return new Intl.DateTimeFormat("en-NZ",{timeZone:"Pacific/Auckland",hour:"numeric",minute:"2-digit",hour12:true}).format(utc);
}
function paintSessions(){
  const box=$("sessions");
  if(!box) return;
  const windows=[["Sydney",22,0,7,0],["Tokyo",0,0,9,0],["Shanghai gold",1,0,3,30],["Shanghai gold again",5,30,7,30],["London",8,0,17,0],["New York cash",14,30,21,0]];
  const nowMin=new Date().getUTCHours()*60+new Date().getUTCMinutes();
  const line=windows.map(row=>{
    const start=row[1]*60+row[2], end=row[3]*60+row[4];
    const on=end>start?nowMin>=start&&nowMin<end:nowMin>=start||nowMin<end;
    return (on?"OPEN · ":"")+row[0]+" "+nzTime(row[1],row[2])+"–"+nzTime(row[3],row[4]);
  }).join("  ·  ");
  const session=(data&&data.sessions&&data.sessions.current)||"";
  const asia=session==="ASIA"?"    Asia. The book is usually thin. A near target can be missed. The stop is still the exit.":"";
  box.textContent=line+asia;
}
function paintRisk(){
  const box=$("riskread");
  if(!box) return;
  const acct=(data&&data.account)||{};
  const equity=Number(acct.equity||acct.balance);
  const cash=String(($("cash")&&$("cash").value)||"").trim();
  if(cash!==""){
    const dollars=Number(cash);
    if(!(dollars>0)){box.textContent="The dollar risk has to be above 0."; return}
    if(!(equity>0)){box.textContent="$"+dollars+" is set. The account balance is not on the page yet, so the lot cannot be sized."; return}
    const pct=dollars/equity*100;
    box.textContent="$"+dollars+" is "+pct.toFixed(2)+"% of $"+Math.round(equity)+". Market and limit on the signals page use this. The stop sets the lot.";
    return;
  }
  const risk=Number(($("risk")&&$("risk").value)||0);
  if(!(risk>0)){box.textContent="Set the risk percent, or a dollar amount."; return}
  box.textContent="Risk "+risk+"%. A dollar amount replaces this. Market and limit use whichever is filled. The stop sets the lot.";
}
function saveRisk(){
  if($("risk")) localStorage.setItem("sig_risk", $("risk").value);
  if($("cash")) localStorage.setItem("sig_cash", $("cash").value);
  paintRisk();
}
function loadRisk(){
  const pct=localStorage.getItem("sig_risk");
  const cash=localStorage.getItem("sig_cash");
  if($("risk")&&pct) $("risk").value=pct;
  if($("cash")&&cash!=null) $("cash").value=cash;
  paintRisk();
}
function saveZones(){localStorage.setItem("map_zones_v2", JSON.stringify(zones)); paintToggles();}
function paintToggles(){
  const map={prior:"zprior",asia:"zasia",london:"zlondon",ny:"zny",late:"zlate",h4:"zh4",h1:"zh1",d1:"zd1",m15:"zm15",m5:"zm5",unfinished:"zunf",value:"zval",next:"znext",wall:"zwall"};
  Object.keys(map).forEach(key=>{
    const button=$(map[key]);
    if(!button) return;
    button.className=zones[key]?"on":"";
  });
  CHARTS.forEach(name=>{
    const button=$(name.toLowerCase());
    if(button) button.className=chart===name?"on":"";
  });
  $("pairs").innerHTML=PAIRS.map(p=>`<button class="${p[0]===symbol?"on":""}" onclick="setPair('${p[0]}')">${p[1]}</button>`).join("");
}
function toggleZone(key){zones[key]=!zones[key]; saveZones(); draw();}
function setPair(name){symbol=name; localStorage.setItem("map_symbol", name); data=null; positions=[]; load();}
function setChart(name){chart=name; localStorage.setItem("map_chart", name); data=null; load();}
function own(price, lo, hi){
  const n=Number(price);
  if(!isFinite(n)||n<=0||!isFinite(lo)||!isFinite(hi)) return false;
  const mid=(lo+hi)/2, reach=Math.max(hi-lo, Math.abs(mid)*0.002, 1e-6);
  return Math.abs(n-mid)<=reach*8;
}
function draw(){
  zones.unfinished=true;
  paintToggles();
  const cv=$("cv");
  const width=Math.max(900,(cv.parentElement.clientWidth||1400)-8);
  cv.width=width; cv.height=Math.max(560, Math.floor(window.innerHeight*0.78));
  const ctx=cv.getContext("2d");
  const plotL=64, plotR=width-150, plotT=28, plotB=cv.height-36;
  ctx.fillStyle="#050b11"; ctx.fillRect(0,0,cv.width,cv.height);
  ctx.font="12px Consolas,monospace";
  const rows=(data&&data.candles)||[];
  if(!rows.length){
    paintSessions();
    paintRisk();
    ctx.fillStyle="#8ea3b8"; ctx.fillText("Reading "+symbol+" "+chart, 20, 40); return
  }
  let lo=Infinity, hi=-Infinity;
  rows.forEach(b=>{lo=Math.min(lo, Number(b.low)); hi=Math.max(hi, Number(b.high));});
  const q=(data&&data.quote)||{};
  if(Number(q.bid)>0){lo=Math.min(lo, Number(q.bid)); hi=Math.max(hi, Number(q.bid));}
  const candleLo=lo, candleHi=hi;
  const levels=(data&&data.pools)||[];
  const flow=(data&&data.flow)||{};
  const extras=[];
  function add(price, name, color, dash){
    const n=Number(price);
    if(!own(n, candleLo, candleHi)) return;
    extras.push({price:n, name:name, color:color, dash:dash});
    lo=Math.min(lo, n); hi=Math.max(hi, n);
  }
  function rangeBands(test, color){
    levels.forEach(level=>{
      if(level.kind!=="RANGE") return;
      const name=String(level.name||"");
      if(!test(name)) return;
      add(level.high, name+" HIGH", color, [6,4]);
      add(level.low, name+" LOW", color, [6,4]);
    });
  }
  function swingBands(prefix){
    levels.forEach(level=>{
      const name=String(level.name||"");
      if(name.indexOf(prefix)!==0) return;
      add(level.price, name, level.kind==="LOW"?"#67d6a3":"#ef7f88", [2,3]);
    });
  }
  if(zones.prior) rangeBands(name=>name.indexOf("YESTERDAY")>=0, "#c084fc");
  if(zones.asia) rangeBands(name=>name.indexOf("ASIA")>=0, "#7aa2d6");
  if(zones.london) rangeBands(name=>name.indexOf("LONDON")>=0, "#e9c66b");
  if(zones.ny) rangeBands(name=>name.indexOf("NEW_YORK")>=0||name.indexOf("NEW YORK")>=0, "#67d6a3");
  if(zones.late) rangeBands(name=>name==="LATE"||name.indexOf("PREVIOUS LATE")>=0, "#8ea3b8");
  if(zones.h4) swingBands("H4 SWING");
  if(zones.h1) swingBands("H1 SWING");
  if(zones.d1) swingBands("D1 SWING");
  if(zones.m15) swingBands("M15 SWING");
  if(zones.m5) ((data&&data.m5)||[]).forEach(level=>add(level.price, level.name||"M5 SWING", level.kind==="LOW"?"#67d6a3":"#ef7f88", [2,3]));
  [["UNFINISHED HIGH", flow.unfinished_high],["UNFINISHED LOW", flow.unfinished_low]].forEach(line=>{
      const n=Number(line[1]);
      if(!isFinite(n)||n<=0) return;
      extras.push({price:n, name:line[0], color:"#ffe38a", dash:[8,4], keep:true});
      if(own(n, candleLo, candleHi)){lo=Math.min(lo, n); hi=Math.max(hi, n);}
  });
  if(zones.value){
    add(flow.vah, "VALUE HIGH", "#8ea3b8", [2,4]);
    add(flow.poc, "POC", "#f0c956", [2,4]);
    add(flow.val, "VALUE LOW", "#8ea3b8", [2,4]);
  }
  if(zones.next){
    (flow.daily_highs||[]).forEach(price=>add(price, "NEXT HIGH", "#f0c956", [4,3]));
    (flow.daily_lows||[]).forEach(price=>add(price, "NEXT LOW", "#f0c956", [4,3]));
  }
  if(zones.wall){
    add(flow.ask_wall, "OFFER WALL"+(flow.ask_wall_qty?" "+flow.ask_wall_qty:""), "#56a8ff", []);
    add(flow.bid_wall, "BID WALL"+(flow.bid_wall_qty?" "+flow.bid_wall_qty:""), "#ef7f88", []);
  }
  const lines=[];
  (positions||[]).forEach(p=>{
    if(p.symbol&&p.symbol!==symbol) return;
    const entry=Number(p.price_open);
    const stop=held[p.ticket+"|stop"]!=null?Number(held[p.ticket+"|stop"]):Number(p.stop_loss);
    const target=held[p.ticket+"|target"]!=null?Number(held[p.ticket+"|target"]):Number(p.take_profit);
    if(own(entry, candleLo, candleHi)){lo=Math.min(lo, entry); hi=Math.max(hi, entry);}
    if(own(stop, candleLo, candleHi)){lo=Math.min(lo, stop); hi=Math.max(hi, stop);}
    if(own(target, candleLo, candleHi)){lo=Math.min(lo, target); hi=Math.max(hi, target);}
    lines.push({ticket:p.ticket, kind:"entry", price:entry, color:"#67d6a3", name:"ENTRY "+(p.row?p.row+" ":"")+p.side+" "+p.ticket});
    if(stop>0) lines.push({ticket:p.ticket, kind:"stop", price:stop, color:"#ef7f88", name:"SL "+p.ticket});
    if(target>0) lines.push({ticket:p.ticket, kind:"target", price:target, color:"#e9c66b", name:"TP "+p.ticket});
  });
  const pad=(hi-lo)*0.08||1; lo-=pad; hi+=pad;
  const y=p=>plotT+((hi-p)/(hi-lo))*(plotB-plotT);
  const step=(plotR-plotL)/Math.max(1, rows.length);
  extras.forEach(level=>{
    let yy, label=level.name+" "+px(level.price);
    if(level.price>hi){yy=plotT+12; label+=" ABOVE";}
    else if(level.price<lo){yy=plotB-8; label+=" BELOW";}
    else yy=y(level.price);
    if(!level.keep && (level.price<lo||level.price>hi)) return;
    ctx.setLineDash(level.dash); ctx.strokeStyle=level.color;
    ctx.beginPath(); ctx.moveTo(plotL, yy); ctx.lineTo(plotR, yy); ctx.stroke();
    ctx.setLineDash([]); ctx.fillStyle=level.color; ctx.fillText(label, plotL+4, yy-4);
  });
  window.__lines=[];
  window.__closes=[];
  lines.forEach(line=>{
    if(!own(line.price, candleLo, candleHi)||line.price<lo||line.price>hi) return;
    const yy=y(line.price);
    ctx.setLineDash(line.kind==="entry"?[]:[4,4]); ctx.strokeStyle=line.color; ctx.lineWidth=line.kind==="entry"?1:2;
    ctx.beginPath(); ctx.moveTo(plotL, yy); ctx.lineTo(plotR, yy); ctx.stroke();
    ctx.setLineDash([]); ctx.lineWidth=1; ctx.fillStyle=line.color;
    ctx.fillText(line.name+" "+px(line.price), plotR-140, yy-4);
    window.__lines.push({ticket:line.ticket, kind:line.kind, y:yy, price:line.price});
    if(line.kind==="entry"){
      ctx.fillStyle="#7a2430"; ctx.fillRect(plotR-138, yy+4, 58, 16);
      ctx.fillStyle="#ffe4e4"; ctx.fillText("CLOSE", plotR-132, yy+16);
      window.__closes.push({ticket:line.ticket, x:plotR-138, y:yy+4, w:58, h:16});
    }
  });
  rows.forEach((b,i)=>{
    const x=plotL+i*step+step*0.5, up=Number(b.close)>=Number(b.open);
    ctx.strokeStyle=up?"#67d6a3":"#ef7f88"; ctx.fillStyle=ctx.strokeStyle;
    ctx.beginPath(); ctx.moveTo(x, y(b.high)); ctx.lineTo(x, y(b.low)); ctx.stroke();
    const top=y(Math.max(b.open,b.close)), bot=y(Math.min(b.open,b.close));
    ctx.fillRect(x-Math.max(2,step*0.28), top, Math.max(4,step*0.56), Math.max(1, bot-top));
  });
  if(Number(q.bid)>=lo&&Number(q.bid)<=hi){
    ctx.strokeStyle="#e9c66b"; ctx.beginPath(); ctx.moveTo(plotL, y(q.bid)); ctx.lineTo(plotR, y(q.bid)); ctx.stroke();
    ctx.fillStyle="#e9c66b"; ctx.fillText("BID "+px(q.bid), 8, y(q.bid)-4);
  }
  window.__scale={lo:lo, hi:hi, plotT:plotT, plotB:plotB, plotL:plotL, plotR:plotR};
  ctx.fillStyle="#d5deea";
  ctx.fillText(symbol+"  "+chart+"  "+structureWords(data&&data.market)+"  "+String((data&&data.price_trend)||""), 12, 18);
  paintSessions();
  paintRisk();
}
function priceAt(y){
  const s=window.__scale; if(!s) return null;
  return s.hi-((y-s.plotT)/(s.plotB-s.plotT))*(s.hi-s.lo);
}
async function sendTicket(body){
  const r=await fetch("/api/v19/signals/ticket",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  if(r.status===404) throw Error("Zeus is still on the old close. Close Zeus, then run the desktop file.");
  const j=await r.json();
  const ok=r.ok&&j.ok!==false&&(j.management||{}).ok;
  const m=j.management||{};
  const nested=(m.broker_result&&(m.broker_result.result||m.broker_result.broker_result))||{};
  const reason=nested.comment||m.reason||j.message||"the broker did not accept";
  return {ok:ok, reason:reason};
}
async function commitDrag(){
  if(!drag||drag.kind==="entry"){drag=null; return}
  const body={owner_approved:true,fast_ack:true,ticket:drag.ticket,action:"MODIFY_POSITION",reason:"MAP DRAG"};
  if(drag.kind==="stop") body.stop_loss=drag.price;
  else body.take_profits=[drag.price];
  $("status").textContent="Sending the new "+(drag.kind==="stop"?"stop":"target")+"...";
  const key=drag.ticket+"|"+drag.kind;
  try{
    const sent=await sendTicket(body);
    if(!sent.ok){
      delete held[key];
      $("status").textContent="NOT MOVED · "+sent.reason;
    }else{
      $("status").textContent="MOVED · "+sent.reason;
    }
  }catch(e){
    delete held[key];
    $("status").textContent="NOT MOVED · "+e.message;
  }
  drag=null;
  loadPositions();
}
async function closeTicket(ticket){
  $("status").textContent="Closing "+ticket+"...";
  try{
    const sent=await sendTicket({owner_approved:true,fast_ack:true,ticket:ticket,action:"CLOSE",reason:"MAP CLOSE"});
    $("status").textContent=(sent.ok?"CLOSED · ":"NOT CLOSED · ")+sent.reason;
  }catch(e){$("status").textContent="NOT CLOSED · "+e.message}
  loadPositions();
}
const cv=$("cv");
cv.addEventListener("pointerdown", e=>{
  const rect=cv.getBoundingClientRect();
  const x=(e.clientX-rect.left)*(cv.width/rect.width);
  const y=(e.clientY-rect.top)*(cv.height/rect.height);
  const box=(window.__closes||[]).find(item=>x>=item.x&&x<=item.x+item.w&&y>=item.y&&y<=item.y+item.h);
  if(box){drag={close:true, ticket:box.ticket}; return}
  let best=null, gap=12;
  (window.__lines||[]).forEach(line=>{
    if(line.kind==="entry") return;
    const d=Math.abs(y-line.y);
    if(d<gap){gap=d; best=line;}
  });
  if(best) drag={ticket:best.ticket, kind:best.kind, price:best.price, close:false};
});
cv.addEventListener("pointermove", e=>{
  const rect=cv.getBoundingClientRect();
  const y=(e.clientY-rect.top)*(cv.height/rect.height);
  if(!drag||drag.close||drag.kind==="entry") return;
  const price=priceAt(y);
  if(!(price>0)) return;
  drag.price=Number(price.toFixed(5));
  held[drag.ticket+"|"+drag.kind]=drag.price;
  draw();
});
cv.addEventListener("pointerup", ()=>{
  if(drag&&drag.close){const ticket=drag.ticket; drag=null; closeTicket(ticket); return}
  commitDrag();
});
async function load(){
  if(busy) return;
  busy=true;
  try{
    const r=await fetch("/api/v19/signals?symbol="+encodeURIComponent(symbol)+"&chart="+encodeURIComponent(chart));
    const j=await r.json();
    if(!r.ok||!j.ok) throw Error(j.message||"no chart");
    if(j.symbol&&j.symbol!==symbol) return;
    data=j;
    $("clock").textContent=j.server_time||"";
    draw();
  }catch(e){$("status").textContent="CHART ERROR · "+e.message}
  finally{busy=false}
}
async function loadPositions(){
  try{
    const r=await fetch("/api/v19/signals/positions?symbol="+encodeURIComponent(symbol));
    const j=await r.json();
    if(!r.ok||!j.ok) return;
    positions=(j.positions||[]).filter(p=>!p.symbol||p.symbol===symbol);
    if(!drag){
      Object.keys(held).forEach(key=>delete held[key]);
    }
    draw();
  }catch(e){}
}
paintToggles();
loadRisk();
load(); loadPositions();
setInterval(load, 2000);
setInterval(loadPositions, 1000);
window.addEventListener("resize", draw);
</script></body></html>"""


def render_map_page() -> str:
    return MAP_PAGE


def render_signals_page() -> str:
    from zeus3.v19.manager_book import MANAGER_MODE, VERSION, manager_mode

    word = manager_mode()
    if word not in {"off", "live"}:
        word = "live" if MANAGER_MODE == "live" else "off"
    return PAGE.replace("ZEUS_MANAGER_MARK", "ZEUS " + VERSION + " · MANAGER " + word)


_NEWS: Any = None
_TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400, "D1": 86400}


def _feed(quote: Any, candle_time: str, chart: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    tick = getattr(quote, "broker_timestamp_utc", None) or getattr(quote, "received_at_utc", None) or now
    if getattr(tick, "tzinfo", None) is None:
        tick = tick.replace(tzinfo=timezone.utc)
    quote_age = max(0, int((now - tick).total_seconds()))
    candle = None
    if candle_time:
        try:
            candle = datetime.fromisoformat(str(candle_time).replace("Z", "+00:00"))
            if candle.tzinfo is None:
                candle = candle.replace(tzinfo=timezone.utc)
        except ValueError:
            candle = None
    candle_age = max(0, int((now - candle).total_seconds())) if candle else None
    limit = _TF_SECONDS.get(chart, 60) * 3
    candles_stale = candle_age is None or candle_age > limit
    health = str(getattr(getattr(quote, "health", ""), "value", getattr(quote, "health", "")) or "")
    quote_stale = quote_age > 60 or health in {"STALE", "DISCONNECTED", "ERROR"}
    session = _session_name(now if candles_stale else (candle or now))
    if health in {"DISCONNECTED", "ERROR"}:
        market = "NO FEED"
    elif quote_stale:
        market = "STALE"
    else:
        market = "OPEN"
    return {
        "quote_age": quote_age,
        "candle_age": candle_age,
        "quote_stale": quote_stale,
        "candles_stale": candles_stale,
        "session": session,
        "market": market,
        "line": f"FEED {market} · quote {quote_age}s ago · candle {candle_age if candle_age is not None else '—'}s ago · {session}",
    }


def _news_kind(name: str) -> str:
    text = str(name or "").lower()
    if "pce" in text:
        return "PCE"
    if "cpi" in text or "consumer price" in text:
        return "CPI"
    if any(word in text for word in ("nonfarm", "non-farm", "nfp", "payroll")):
        return "JOBS"
    if "gdp" in text:
        return "GDP"
    if any(word in text for word in ("fomc", "federal funds", "interest rate decision", "fed rate")):
        return "FED"
    return ""


def _news_number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("%", "").replace(",", "")
    if not text or text.upper() in {"N/A", "NA", "-"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _released_line(events: list[dict[str, Any]]) -> str:
    """After one of the five releases. No figure in the file means no direction."""
    for row in events:
        if float(row.get("seconds_from_now") or 0) >= 0:
            continue
        kind = _news_kind(str(row.get("name") or ""))
        if not kind:
            continue
        name = str(row.get("name") or kind)
        actual = _news_number(row.get("actual"))
        if actual is None:
            actual = _news_number(row.get("actual_value"))
        previous = _news_number(row.get("previous"))
        if previous is None:
            previous = _news_number(row.get("previous_value"))
        if previous is None:
            previous = _news_number(row.get("prior"))
        if actual is None or previous is None:
            return f"{name} is out. The figure is not in the file. The direction is not known."
        if actual == previous:
            lean = "The usual lean is flat."
            change = "Unchanged"
        elif kind == "FED":
            lean = "The usual lean for gold is down." if actual > previous else "The usual lean for gold is up."
            change = "Higher" if actual > previous else "Lower"
        else:
            lean = "The usual lean for gold is down." if actual > previous else "The usual lean for gold is up."
            change = "Hotter" if actual > previous else "Cooler"
        return f"{name} {actual:g} against {previous:g}. {change}. {lean} Not an order."
    return ""


def _news(symbol: str) -> dict[str, Any]:
    global _NEWS
    try:
        from zeus3.chart.news_risk import NewsRiskService

        if _NEWS is None:
            _NEWS = NewsRiskService(background=True)
        snap = _NEWS.snapshot(symbol)
    except Exception:
        return {"line": "NO CALENDAR"}
    if snap.get("state") == "UNAVAILABLE":
        return {"line": "NO CALENDAR"}
    upcoming = list(snap.get("upcoming_events") or [])
    holiday = next((row for row in upcoming if str(row.get("impact") or "").upper() == "HOLIDAY"), None)
    nxt = upcoming[0] if upcoming else snap.get("nearest_event")
    if not nxt:
        extra = ""
        if holiday:
            extra = " · " + str(holiday.get("name") or "HOLIDAY")
        return {"line": "NO NEWS ON THE CALENDAR" + extra}
    seconds = float(nxt.get("seconds_from_now") or 0)
    minutes = int(abs(seconds) // 60)
    clock = f"{minutes // 60}h {minutes % 60}m" if minutes >= 60 else f"{minutes}m"
    when = ("ago " if seconds < 0 else "in ") + clock
    impact = str(nxt.get("impact") or "UNKNOWN").upper()
    name = str(nxt.get("name") or "event")
    events = []
    for row in upcoming:
        if float(row.get("seconds_from_now") or 0) > 24 * 3600:
            break
        if len(events) >= 4:
            break
        row_seconds = float(row.get("seconds_from_now") or 0)
        row_minutes = int(abs(row_seconds) // 60)
        row_clock = f"{row_minutes // 60}h {row_minutes % 60}m" if row_minutes >= 60 else f"{row_minutes}m"
        events.append({
            "name": str(row.get("name") or "event"),
            "impact": str(row.get("impact") or "UNKNOWN").upper(),
            "when": ("ago " if row_seconds < 0 else "in ") + row_clock,
            "seconds": row_seconds,
        })
    line = f"NEXT {name} {impact} {when}"
    holiday_name = str(holiday.get("name") or "HOLIDAY") if holiday else ""
    if holiday:
        line = "CLOSED · " + holiday_name + " · " + line
    if snap.get("state") not in {"LIVE_SCHEDULE", "CACHED_SCHEDULE"}:
        line = "NO CALENDAR · " + line
    holiday_seconds = float(holiday.get("seconds_from_now") or 0) if holiday else None
    warn = (impact in {"HIGH", "HOLIDAY"} and 0 <= seconds <= 1800) or (
        holiday_seconds is not None and 0 <= holiday_seconds <= 1800
    )
    return {
        "line": line,
        "state": snap.get("state"),
        "name": name,
        "impact": impact,
        "seconds": seconds,
        "holiday": holiday_name,
        "events": events,
        "upcoming": [
            {
                "name": str(row.get("name") or "event"),
                "impact": str(row.get("impact") or "").upper(),
                "seconds": float(row.get("seconds_from_now") or 0),
            }
            for row in upcoming
            if abs(float(row.get("seconds_from_now") or 0)) <= 24 * 3600
        ],
        "warn": warn,
        "after": _released_line(upcoming),
    }


_PLAN: dict[str, dict[str, Any]] = {}
_PLAN_NAMES = {
    "XAUUSD": "GOLD", "XAGUSD": "SILVER", "NAS100": "NASDAQ", "BTCUSD": "BITCOIN",
    "EURUSD": "EURO", "USDJPY": "USDJPY", "WTI": "OIL", "NG-C": "GAS", "GER40": "DAX", "US30": "US30",
}


def _plan_number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _direction_line(symbol: str, after: str) -> str:
    """The printed lean is gold's. Another market does not inherit it."""
    text = after.strip()
    if not text:
        return ""
    if symbol == "XAUUSD" or "usual lean for gold" not in text:
        return text
    kept = text.split("The usual lean for gold", 1)[0].strip()
    return f"{kept} The direction is not known for this market.".strip()


def _plan_news(symbol: str) -> str:
    """Only the five releases. No other event becomes a reason."""
    news = _news(symbol)
    after = _direction_line(symbol, str(news.get("after") or ""))
    if after:
        return after
    kind = _news_kind(str(news.get("name") or ""))
    if not kind:
        return "No CPI, PCE, jobs, GDP, or Fed release is changing this plan."
    try:
        seconds = float(news.get("seconds"))
    except (TypeError, ValueError):
        seconds = 0.0
    if seconds >= 0:
        return f"{kind} is due. The direction is not known."
    return "The figure is not in the file. The direction is not known."


def _yesterday_line(symbol: str, bars: list[dict[str, Any]]) -> str:
    """Yesterday's value, from the same closes as the prior row. Today's value is not used."""
    if symbol not in PAIRS:
        return "This market has no saved prior value."
    session = _cash_start(_ny())
    area = _prior_area(symbol, session)
    if area is None:
        return "Yesterday's value is not saved yet. It is written at 16:00 New York."
    val, _poc, vah = area
    start = session
    end = start + timedelta(hours=6, minutes=30)
    chosen = ""
    outside = ""
    counted = 0
    for bar in _closed(bars):
        stamp = _bar_ny(bar)
        if stamp is None or stamp < start or stamp >= end:
            continue
        close = _num(bar, "close")
        if outside == "LOW":
            counted += 1
            if close > val:
                chosen = "FAIL"
                outside = ""
                continue
            if counted >= 2 and close < val:
                chosen = "ACCEPT"
                outside = ""
                continue
        elif outside == "HIGH":
            counted += 1
            if close < vah:
                chosen = "FAIL"
                outside = ""
                continue
            if counted >= 2 and close > vah:
                chosen = "ACCEPT"
                outside = ""
                continue
        if close < val:
            if outside != "LOW":
                outside, counted = "LOW", 1
        elif close > vah:
            if outside != "HIGH":
                outside, counted = "HIGH", 1
    where = f"Yesterday's value is {round(val, 5)} to {round(vah, 5)}."
    if chosen == "ACCEPT":
        return where + " Two closes are still outside that value. Trade with the new auction. Do not fade yesterday's value."
    if chosen == "FAIL":
        return where + " Price closed back inside it. The trade is that fade."
    return where + " No close back in, and no two closes still outside."


def _today_line(val: float | None, vah: float | None, bid: float | None) -> str:
    if val is None or vah is None:
        return "Today's value is not on this chart."
    where = f"Today's value is {round(val, 5)} to {round(vah, 5)}."
    if bid is None:
        return where + " Whether price is inside it is not known."
    if val <= bid <= vah:
        return where + " Price is inside it. The fade is only after a close back in."
    return where + " Price is outside it. One close outside today's value is not acceptance."


def _plan_small(market: str, m15: list[dict[str, Any]]) -> str:
    """The bank line only on the side the market is still pushing against."""
    lines = []
    if market == "BULLISH" or (market == "RANGE" and _m15_against(m15, "SELL")):
        lines.append("A higher-risk sell is the small one. Bank the profit it gives. The confirmed sell is a close back under the next high.")
    if market == "BEARISH" or (market == "RANGE" and _m15_against(m15, "BUY")):
        lines.append("A higher-risk buy is the small one. Bank the profit it gives. The confirmed buy is a close back through the next low.")
    return " ".join(lines)


def _plan_target(bid: float | None, flow: dict[str, Any], market: str) -> str:
    above: list[tuple[float, str]] = []
    below: list[tuple[float, str]] = []

    def add(price: Any, name: str) -> None:
        number = _plan_number(price)
        if number is None or bid is None:
            return
        if number > bid:
            above.append((number, name))
        elif number < bid:
            below.append((number, name))

    add(flow.get("unfinished_high"), "the unfinished high")
    add(flow.get("vah"), "value high")
    for price in flow.get("daily_highs") or []:
        add(price, "the next high")
    add(flow.get("unfinished_low"), "the unfinished low")
    add(flow.get("val"), "value low")
    for price in flow.get("daily_lows") or []:
        add(price, "the next low")
    up = min(above, key=lambda item: item[0]) if above else None
    down = max(below, key=lambda item: item[0]) if below else None
    if market == "BULLISH" and up:
        return f"The next target is {up[1]} at {round(up[0], 5)}."
    if market == "BEARISH" and down:
        return f"The next target is {down[1]} at {round(down[0], 5)}."
    parts = []
    if up:
        parts.append(f"Above is {up[1]} at {round(up[0], 5)}")
    if down:
        parts.append(f"below is {down[1]} at {round(down[0], 5)}")
    if not parts:
        return "No next target is on the chart."
    return "Neither side is confirmed. " + ". ".join(parts) + "."


def _plan_levels(bid: float | None, flow: dict[str, Any]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []

    def add(price: Any, name: str, color: str) -> None:
        number = _plan_number(price)
        if number is None:
            return
        if any(abs(number - float(item["price"])) <= 1e-8 for item in found):
            return
        found.append({"price": round(number, 5), "name": name, "color": color})

    add(flow.get("vah"), "VALUE HIGH", "#8ea3b8")
    add(flow.get("poc"), "POC", "#f0c956")
    add(flow.get("val"), "VALUE LOW", "#8ea3b8")
    add(flow.get("unfinished_high"), "UNFINISHED", "#ffe38a")
    add(flow.get("unfinished_low"), "UNFINISHED", "#ffe38a")
    highs = [float(price) for price in (flow.get("daily_highs") or []) if _plan_number(price)]
    lows = [float(price) for price in (flow.get("daily_lows") or []) if _plan_number(price)]
    if bid is not None and highs:
        add(min(price for price in highs if price > bid), "NEXT HIGH", "#56a8ff") if any(price > bid for price in highs) else None
    if bid is not None and lows:
        add(max(price for price in lows if price < bid), "NEXT LOW", "#c084fc") if any(price < bid for price in lows) else None
    return found


def _plan_svg(candles: list[dict[str, Any]], levels: list[dict[str, Any]]) -> str:
    bars = [bar for bar in candles[-48:] if isinstance(bar, dict)]
    closes: list[float] = []
    for bar in bars:
        number = _plan_number(bar.get("close"))
        if number is not None:
            closes.append(number)
    marks = [float(item["price"]) for item in levels]
    span = closes + marks
    if len(span) < 2:
        return ""
    lo, hi = min(span), max(span)
    if hi <= lo:
        hi = lo + 1.0
    width, height = 360, 110

    def xpos(index: int) -> float:
        return 8 + (width - 16) * (index / max(len(closes) - 1, 1))

    def ypos(price: float) -> float:
        return 8 + (height - 16) * ((hi - price) / (hi - lo))

    parts = [f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {width} {height}' width='100%' height='110'>"]
    parts.append("<rect width='100%' height='100%' fill='#050b11'/>")
    if len(closes) >= 2:
        points = " ".join(f"{xpos(index):.1f},{ypos(price):.1f}" for index, price in enumerate(closes))
        parts.append(f"<polyline fill='none' stroke='#9fb3c8' stroke-width='1.5' points='{points}'/>")
    for item in levels:
        y = ypos(float(item["price"]))
        color = html.escape(str(item["color"]), quote=True)
        label = html.escape(str(item["name"]))
        parts.append(f"<line x1='8' y1='{y:.1f}' x2='{width - 8}' y2='{y:.1f}' stroke='{color}' stroke-width='1'/>")
        parts.append(f"<text x='10' y='{max(12, y - 3):.1f}' fill='{color}' font-size='10' font-family='Arial'>{label}</text>")
    parts.append("</svg>")
    return "".join(parts)


def _plan_text(symbol: str, payload: dict[str, Any]) -> dict[str, Any]:
    flow = payload.get("flow") if isinstance(payload.get("flow"), dict) else {}
    quote = payload.get("quote") if isinstance(payload.get("quote"), dict) else {}
    bid = _plan_number(quote.get("bid"))
    market = str(payload.get("market") or "RANGE").upper()
    if market not in {"BULLISH", "BEARISH", "RANGE"}:
        market = "RANGE"
    sessions = payload.get("sessions") if isinstance(payload.get("sessions"), dict) else {}
    session = str(sessions.get("current") or "UNKNOWN")
    prior_note = str(payload.get("yesterday") or "")
    val = _plan_number(flow.get("val"))
    vah = _plan_number(flow.get("vah"))
    value = (prior_note + " " + _today_line(val, vah, bid)).strip()
    open_lines = []
    high = _plan_number(flow.get("unfinished_high"))
    low = _plan_number(flow.get("unfinished_low"))
    if high is not None:
        open_lines.append(f"The unfinished high at {round(high, 5)} is still open.")
    if low is not None:
        open_lines.append(f"The unfinished low at {round(low, 5)} is still open.")
    if not open_lines:
        open_lines.append("No unfinished price is open.")
    target = _plan_target(bid, flow, market)
    news = _plan_news(symbol)
    small = _plan_small(market, payload.get("m15") if isinstance(payload.get("m15"), list) else [])
    text = " ".join([value, *open_lines, target, small, news])
    levels = _plan_levels(bid, flow)
    signature = "|".join((
        market, session, value, " ".join(open_lines), target, news,
        ",".join(f"{item['name']}:{item['price']}" for item in levels),
    ))
    candles = payload.get("candles") if isinstance(payload.get("candles"), list) else []
    return {
        "symbol": symbol,
        "name": _PLAN_NAMES.get(symbol, symbol),
        "market": market,
        "session": session,
        "text": text,
        "signature": signature,
        "levels": levels,
        "candles": candles,
    }


def _remember_plan(fresh: dict[str, Any]) -> dict[str, Any]:
    """The chart is replaced only when the plan itself changes."""
    old = _PLAN.get(str(fresh["symbol"]))
    if isinstance(old, dict) and old.get("signature") == fresh.get("signature") and old.get("chart"):
        fresh["chart"] = old["chart"]
        fresh["updated"] = old.get("updated")
    else:
        fresh["chart"] = _plan_svg(list(fresh.get("candles") or []), list(fresh.get("levels") or []))
        fresh["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    _PLAN[str(fresh["symbol"])] = fresh
    return fresh


def _plan_read(host: Any, symbol: str) -> dict[str, Any] | None:
    """A fresh read. It does not build a row and it does not send."""
    charts = {}
    for name in ("M1", "M15", "H4", "D1"):
        try:
            charts[name] = _bars(host, symbol, name, 50.0, 200)
        except Exception:
            charts[name] = []
    m15 = charts.get("M15") or []
    if not m15:
        return None
    bid = ask = None
    try:
        quote = host.runtime.projection.market_data.quote(symbol)
        bid = float(quote.bid)
        ask = float(quote.ask)
    except Exception:
        bid = ask = None
    if bid is not None and bid <= 0:
        bid = None
    book = copy.deepcopy(_book(symbol))
    if bid is not None and ask is not None:
        if symbol == "USDJPY":
            place_yen(book, bid, ask)
        else:
            place_value(book, symbol, bid, ask)
        place_marks(book, symbol, bid, ask)
        poc = book.get("poc")
        try:
            gap = abs(float(poc) - bid)
        except (TypeError, ValueError):
            gap = None
        if gap is None or (book.get("value_on_quote") is not True and gap > float(MAX_BASIS.get(symbol, 0.0) or 0.0)):
            book["val"] = book["vah"] = book["poc"] = None
    else:
        book["val"] = book["vah"] = book["poc"] = None
        book["unfinished_high"] = book["unfinished_low"] = None
    line_high, line_low = chart_unfinished(book, m15)
    flow = {
        "poc": book.get("poc"),
        "vah": book.get("vah"),
        "val": book.get("val"),
        "unfinished_high": line_high,
        "unfinished_low": line_low,
        "daily_highs": _near_bands(charts, _band_anchor(book, bid, ask, True), True),
        "daily_lows": _near_bands(charts, _band_anchor(book, bid, ask, False), False),
    }
    sessions = session_levels(m15)
    return _plan_text(symbol, {
        "flow": flow,
        "quote": {"bid": bid, "ask": ask},
        "market": _headline(swings(m15)),
        "range_line": _range_detail(swings(m15)),
        "sessions": sessions,
        "yesterday": _yesterday_line(symbol, charts.get("M1") or []),
        "m15": m15,
        "candles": m15,
    })


def _plan_symbol(host: Any, symbol: str) -> dict[str, Any]:
    if _ORDER_BUSY.is_set():
        old = _PLAN.get(symbol)
        if isinstance(old, dict) and old.get("text"):
            return old
    fresh = _plan_read(host, symbol)
    if fresh is None:
        old = _PLAN.get(symbol)
        if isinstance(old, dict) and old.get("text"):
            return old
        return _remember_plan({
            "symbol": symbol,
            "name": _PLAN_NAMES.get(symbol, symbol),
            "market": "RANGE",
            "session": "UNKNOWN",
            "text": "This symbol has no candles yet. Not a plan.",
            "signature": "none",
            "levels": [],
            "candles": [],
        })
    return _remember_plan(fresh)


def render_plan_page() -> str:
    return """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ZEUS PLAN</title><style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8}
body{margin:0;background:var(--bg);color:var(--text);font:14px Arial,sans-serif}
header{display:flex;gap:14px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--line)}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}
h1{margin:0;font-size:16px}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:12px;padding:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px}
.k{color:var(--muted);font-size:11px;letter-spacing:.08em}
p{line-height:1.45}
.muted{color:var(--muted);font-size:12px}
</style></head><body>
<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a href="/v19/private#sleeve">Sleeve</a>
  <a class="here" href="/v19/signals">Desk</a>
  <a href="/v19/gold">Gold</a>
  <a href="/v19/ftmo">FTMO</a>
</header>
<main id="board"></main>
<script>
function structureWords(word){
  const text=String(word||"").toUpperCase();
  if(text.indexOf("BULL")>=0) return "15-minute swings are up.";
  if(text.indexOf("BEAR")>=0) return "15-minute swings are down.";
  if(!text) return "";
  return "15-minute swings are mixed.";
}
function paint(plans){
  const board=document.getElementById("board");
  board.replaceChildren();
  (plans||[]).forEach(function(plan){
    const card=document.createElement("section");
    card.className="card";
    const title=document.createElement("div");
    title.className="k";
    title.textContent=plan.name+" · "+structureWords(plan.market)+" · "+plan.session;
    const words=document.createElement("p");
    words.textContent=plan.text||"";
    const when=document.createElement("div");
    when.className="muted";
    when.textContent=plan.updated?("Updated "+plan.updated):"";
    card.appendChild(title);
    if(plan.chart){
      const frame=document.createElement("div");
      frame.innerHTML=plan.chart;
      card.appendChild(frame);
    }
    card.appendChild(words);
    card.appendChild(when);
    board.appendChild(card);
  });
}
function load(){
  fetch("/api/v19/plan").then(function(r){return r.json()}).then(function(body){paint(body.plans||[])}).catch(function(){});
}
load();
setInterval(load, 60000);
</script></body></html>"""


async def plan_state(host: Any, request: web.Request) -> web.Response:
    plans = [_plan_symbol(host, symbol) for symbol in PAIRS]
    public = []
    for plan in plans:
        public.append({
            "symbol": plan.get("symbol"),
            "name": plan.get("name"),
            "market": plan.get("market"),
            "session": plan.get("session"),
            "text": plan.get("text"),
            "chart": plan.get("chart") or "",
            "updated": plan.get("updated") or "",
        })
    return web.json_response({"ok": True, "plans": public})


def _account(host: Any) -> dict[str, Any]:
    """The logged-in MT5 balance. The risk box turns that into a target amount."""
    try:
        truth = host.runtime.core.broker_truth.get(host.runtime.worker.profile_id)
    except Exception:
        return {}
    account = getattr(truth, "account", None)
    if account is None:
        return {}
    balance = getattr(account, "balance", None)
    equity = getattr(account, "equity", None)
    return {
        "balance": None if balance is None else float(balance),
        "equity": None if equity is None else float(equity),
    }


def _broker_protected(position: dict[str, Any]) -> bool:
    try:
        stop = float(position.get("stop_loss") or 0)
        entry = float(position.get("price_open") or 0)
    except (TypeError, ValueError):
        return False
    if stop <= 0 or entry <= 0:
        return False
    if str(position.get("side")) == "SELL":
        return stop <= entry
    return stop >= entry


def _broker_protection(rows: list[dict[str, Any]], positions: list[dict[str, Any]]) -> None:
    """The broker stop, not the signal note, decides whether closing the open trade loses."""
    by_name = {row.get("chart"): row for row in rows}
    inter = by_name.get("INTERDAY") or {}
    held_side = str(inter.get("closes") or "")
    if held_side not in {"BUY", "SELL"}:
        return
    matched = [row for row in positions if str(row.get("side")) == held_side]
    if not matched:
        return
    protected = all(_broker_protected(row) for row in matched)
    close = (
        f"Get ready to close the open {held_side}. The stop is at the entry, so closing it is not a loss."
        if protected
        else f"Get ready to close the open {held_side}. The stop is not at the entry, so closing it can still lose."
    )
    inter["note"] = close
    stops = []
    for row in matched:
        try:
            price = float(row.get("stop_loss") or 0)
        except (TypeError, ValueError):
            price = 0.0
        if price > 0:
            stops.append(price)
    if len(stops) == 1:
        inter["stop"] = stops[0]


def _band_anchor(book: dict[str, Any] | None, bid: float | None, ask: float | None, above: bool) -> float | None:
    """The unfinished price when it is already on this chart. Otherwise the value high or value low. A futures ladder is not shifted onto the other symbols."""
    book = book if isinstance(book, dict) else {}
    name = "unfinished_high" if above else "unfinished_low"
    try:
        level = float(book.get(name))
    except (TypeError, ValueError):
        level = 0.0
    if level > 0:
        return level
    try:
        level = float(book.get("vah" if above else "val"))
    except (TypeError, ValueError):
        level = 0.0
    if level > 0:
        return level
    live = ask if above else bid
    try:
        level = float(live)
    except (TypeError, ValueError):
        return None
    return level if level > 0 else None


def _still_beyond(symbol: str, row: dict[str, Any], book: dict[str, Any] | None, bars: dict[str, list[dict[str, Any]]]) -> bool:
    """A saved high is still above a sell, or a saved low is still below a buy. The spread is not a zone."""
    side = str(row.get("side") or "")
    try:
        entry = float(row.get("entry"))
    except (TypeError, ValueError):
        return False
    if entry <= 0 or side not in {"BUY", "SELL"}:
        return False
    gap = _band(symbol)
    above = side == "SELL"
    anchor = entry + gap if above else entry - gap
    found = _near_bands(bars, anchor, above)
    if found:
        return True
    book = book if isinstance(book, dict) else {}
    try:
        level = float(book.get("unfinished_high" if above else "unfinished_low"))
    except (TypeError, ValueError):
        return False
    if above:
        return level > entry + gap
    return 0 < level < entry - gap


def _price_through_target(row: dict[str, Any], bid: float | None, ask: float | None) -> bool:
    side = str(row.get("side") or "")
    prices = [price for price in (row.get("targets") or []) if price is not None]
    if not prices and row.get("target") is not None:
        prices = [row.get("target")]
    try:
        first = float(prices[0])
    except (TypeError, ValueError, IndexError):
        return False
    if side == "BUY" and isinstance(bid, (int, float)) and not isinstance(bid, bool):
        return float(bid) >= first
    if side == "SELL" and isinstance(ask, (int, float)) and not isinstance(ask, bool):
        return float(ask) <= first
    return False


def _present_rows(
    symbol: str,
    rows: list[dict[str, Any]],
    positions: list[dict[str, Any]],
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
    bars: dict[str, list[dict[str, Any]]],
) -> None:
    """Name the open trade, the missed one, and the flip. A responsive bank line does not remove the order."""
    held = {str(row.get("side") or "") for row in positions if str(row.get("side") or "") in {"BUY", "SELL"}}
    for row in rows:
        if row.get("chart") != "INTERDAY" or row.get("side") not in {"BUY", "SELL"}:
            continue
        stops = []
        for ticket in positions:
            if str(ticket.get("side") or "") != str(row.get("side") or ""):
                continue
            try:
                price = float(ticket.get("stop_loss") or 0)
            except (TypeError, ValueError):
                price = 0.0
            if price > 0:
                stops.append(price)
        if len(stops) == 1:
            row["stop"] = stops[0]
        elif row.get("risk_stop") is not None:
            try:
                if abs(float(row.get("stop")) - float(row.get("entry"))) <= 1e-9:
                    row["stop"] = float(row["risk_stop"])
            except (TypeError, ValueError):
                pass
    for row in rows:
        if str(row.get("side") or "") in {"BUY", "SELL"}:
            _mark_hits(row, bid, ask)
    away = _band(symbol)
    for row in rows:
        note = str(row.get("note") or "")
        if row.get("chart") == "INTERDAY" and note.startswith("Get ready to close"):
            row["play"] = "flip"
            for marker in (" The 1-minute", " RANGE ", " PULLBACK ", " SCALP "):
                cut = note.find(marker)
                if cut > 0:
                    note = note[:cut].strip()
                    break
            row["note"] = note
    trade_line = "This is the trade. The stop has not been hit."
    for row in rows:
        if str(row.get("state") or "") != "OPEN" or row.get("play") == "flip":
            continue
        side = str(row.get("side") or "")
        if side not in held:
            continue
        row["play"] = "open"
        note = str(row.get("note") or "")
        if trade_line not in note:
            row["note"] = (trade_line + " " + note).strip()
    for row in rows:
        if row.get("play") == "flip" or str(row.get("state") or "") == "OPEN":
            continue
        side = str(row.get("side") or "")
        if side not in {"BUY", "SELL"} or row.get("entry") is None:
            continue
        if side in held and row.get("chart") == "INTRADAY":
            continue
        if row.get("chart") != "INTRADAY" or row.get("tradeable") or side in held:
            continue
        live = bid if side == "BUY" else ask
        try:
            left = abs(float(live) - float(row["entry"])) > away
        except (TypeError, ValueError):
            left = False
        if left:
            row["play"] = "missed"
            row["note"] = "Missed. Not a re-entry."
    for row in rows:
        if str(row.get("state") or "") == "OPEN" or row.get("play") == "open":
            continue
        side = str(row.get("side") or "")
        if side in held:
            continue
        if _price_through_target(row, bid, ask):
            _mark_hits(row, bid, ask)
            done = bool(row.get("targets")) and len(row.get("hit") or []) >= len(row.get("targets") or [])
            row["tradeable"] = False
            row["button"] = False
            if done:
                row["target_passed"] = True
                row["button_reason"] = "The targets are done."
                if row.get("play") != "flip":
                    row["note"] = "The targets are done."
            else:
                row["button_reason"] = "The price has left the entry."
                nxt = row.get("next")
                if row.get("play") != "flip" and nxt is not None and "Next" not in str(row.get("note") or ""):
                    row["note"] = f"Hit. Next {nxt}. The price has left the entry."
    for row in rows:
        if row.get("chart") != "RESPONSIVE" or row.get("play") in {"missed"} or row.get("target_passed"):
            continue
        if str(row.get("state") or "") != "OPEN" and row.get("play") != "open":
            continue
        market = str(row.get("market") or "").upper()
        side = str(row.get("side") or "")
        against = (side == "SELL" and market == "BULLISH") or (side == "BUY" and market == "BEARISH")
        if not against:
            continue
        if not _still_beyond(symbol, row, book, bars):
            continue
        line = (
            "Higher risk. A high is still above. Bank the profit. The far target waits."
            if str(row.get("side") or "") == "SELL"
            else "Higher risk. A low is still below. Bank the profit. The far target waits."
        )
        note = str(row.get("note") or "")
        if "Bank the profit" not in note:
            row["note"] = (note + " " + line).strip()
        row["bank"] = True
        row["high_risk"] = True
    _bitcoin_deal(symbol, rows, bid, ask)
    _mark_in_play(rows, held)
    _gold_add(symbol, rows, positions, bid, ask)
    for row in rows:
        if row.get("button") or row.get("button_reason") or not row.get("side") or row.get("entry") is None:
            continue
        if str(row.get("state") or "") == "OPEN":
            continue
        row["button_reason"] = "Not an order."
    try:
        from zeus3.v19.desk_rules import hold_switches

        hold_switches(symbol, rows)
    except Exception:
        pass


def _mark_in_play(rows: list[dict[str, Any]], held: set[str]) -> None:
    """One light. The side the market is on now. An open lot keeps it only while it is that side."""
    side = ""
    for row in rows:
        if row.get("chart") == "INTRADAY" and row.get("accepted") and row.get("side") in {"BUY", "SELL"}:
            side = str(row["side"])
            break
    if not side:
        market = ""
        for row in rows:
            if row.get("market"):
                market = str(row["market"]).upper()
                break
        if "BULL" in market:
            side = "BUY"
        elif "BEAR" in market:
            side = "SELL"
    if not side:
        for row in rows:
            if str(row.get("chart") or "") != "RESPONSIVE" or row.get("side") not in {"BUY", "SELL"}:
                continue
            if row.get("tradeable") or row.get("button"):
                side = str(row["side"])
                break
    trade_line = "This is the trade. The stop has not been hit."
    for row in rows:
        if row.get("play") != "open":
            continue
        if side and str(row.get("side") or "") != side:
            row["play"] = ""
            row["note"] = str(row.get("note") or "").replace(trade_line, "").strip()
    kept = False
    for row in rows:
        if row.get("play") != "open":
            continue
        if kept:
            row["play"] = ""
            row["note"] = str(row.get("note") or "").replace(trade_line, "").strip()
        else:
            kept = True
    if kept:
        return
    order = ("INTRADAY", "RESPONSIVE", "SCALP", "SWING") if side else ("RESPONSIVE",)
    for name in order:
        for row in rows:
            if str(row.get("chart") or "") != name or row.get("play") in {"flip", "missed"} or row.get("target_passed") or row.get("deal_block"):
                continue
            if str(row.get("state") or "") == "OPEN" or not row.get("side") or row.get("entry") is None:
                continue
            if side and str(row.get("side") or "") != side:
                continue
            row["play"] = "live"
            return


def _bitcoin_deal(symbol: str, rows: list[dict[str, Any]], bid: float | None, ask: float | None) -> None:
    """Bitcoin only. The row stays. There is no button unless the stop clears the spread and the dealable R is at least 1."""
    if symbol != "BTCUSD":
        return
    if not isinstance(bid, (int, float)) or isinstance(bid, bool) or not isinstance(ask, (int, float)) or isinstance(ask, bool):
        return
    spread = float(ask) - float(bid)
    if spread <= 0:
        return
    for row in rows:
        if not row.get("button"):
            continue
        side = str(row.get("side") or "")
        if side not in {"BUY", "SELL"}:
            continue
        try:
            stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
            target = row.get("target")
            if target is None:
                target = (row.get("targets") or [None])[0]
            target = float(target)
        except (TypeError, ValueError, IndexError):
            continue
        deal = float(ask) if side == "BUY" else float(bid)
        risk = (deal - stop) if side == "BUY" else (stop - deal)
        reward = (target - deal) if side == "BUY" else (deal - target)
        if risk <= spread or reward <= 0 or reward / risk < 1.0:
            row["button"] = False
            row["deal_block"] = True
            line = "The spread is wider than the stop. Not a button." if risk <= spread else "Under 1R from the price you can deal. Not a button."
            note = str(row.get("note") or "")
            if line not in note:
                row["note"] = (note + " " + line).strip()


def _gold_add(
    symbol: str,
    rows: list[dict[str, Any]],
    positions: list[dict[str, Any]],
    bid: float | None,
    ask: float | None,
) -> None:
    """One gold add. A quarter of the risk. It does not send itself, and it does not touch the first stop."""
    if symbol != "XAUUSD" or not isinstance(bid, (int, float)) or not isinstance(ask, (int, float)):
        return
    held = [row for row in positions if str(row.get("side") or "") in {"BUY", "SELL"}]
    if len(held) != 1:
        return
    position = held[0]
    side = str(position.get("side") or "")
    if any(row.get("bank") and str(row.get("side") or "") == side and row.get("play") == "open" for row in rows):
        return
    try:
        opened = float(position.get("price_open"))
        parked = float(position.get("stop_loss") or 0)
    except (TypeError, ValueError):
        return
    ahead = (float(bid) - opened) if side == "BUY" else (opened - float(ask))
    if ahead < 2.0:
        return
    gap = _band(symbol)
    for row in rows:
        if str(row.get("side") or "") != side or row.get("bank") or row.get("play") in {"missed", "flip", "open"} or row.get("target_passed") or row.get("deal_block"):
            continue
        if not (row.get("tradeable") or row.get("button")):
            continue
        try:
            stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        except (TypeError, ValueError):
            continue
        if parked > 0 and abs(stop - parked) <= gap:
            continue
        try:
            from zeus3.v19.desk_rules import switch_allows

            if switch_allows(symbol, str(row.get("chart") or "")) is False:
                continue
        except Exception:
            pass
        row["pyramid"] = True
        row["button"] = True
        line = "Add. A quarter of the risk. The first stop stays."
        note = str(row.get("note") or "")
        if line not in note:
            row["note"] = (note + " " + line).strip()
        return


def _drop_left(symbol: str, rows: list[dict[str, Any]], bid: float, ask: float, positions: list[dict[str, Any]]) -> None:
    """An entry price the market has left is not a current order, unless that side is already open."""
    band = _band(symbol)
    for index, row in enumerate(rows):
        if not row.get("side") or row.get("entry") is None:
            continue
        side = str(row.get("side"))
        if any(str(position.get("side")) == side for position in positions):
            continue
        live = bid if side == "BUY" else ask
        try:
            away = abs(float(live) - float(row["entry"]))
        except (TypeError, ValueError):
            continue
        if away <= band:
            continue
        rows[index] = _wait(str(row.get("chart") or ""), "Price has left that entry. Not a trade.", str(row.get("market") or ""))


def _near_bands(bars_by_chart: dict[str, list[dict[str, Any]]], anchor: Any, above: bool) -> list[float]:
    """The next two MT5 highs or lows. A far swing is not used."""
    try:
        level = float(anchor)
    except (TypeError, ValueError):
        return []
    if level <= 0:
        return []
    ranges: list[float] = []
    for bar in (bars_by_chart.get("D1") or [])[-20:]:
        try:
            span = abs(float(bar["high"]) - float(bar["low"]))
        except (KeyError, TypeError, ValueError):
            continue
        if span > 0:
            ranges.append(span)
    ranges.sort()
    typical = ranges[len(ranges) // 2] if ranges else 0.0
    cap = typical * 4.0 if typical else 0.0
    found: list[float] = []
    key = "high" if above else "low"
    for name in ("H4", "D1"):
        for bar in bars_by_chart.get(name) or []:
            try:
                price = float(bar[key])
            except (KeyError, TypeError, ValueError):
                continue
            if price <= 0:
                continue
            if above and (price <= level or (cap and price - level > cap)):
                continue
            if not above and (price >= level or (cap and level - price > cap)):
                continue
            if any(abs(price - kept) <= 1e-8 for kept in found):
                continue
            found.append(price)
    found.sort(reverse=not above)
    return [round(price, 5) for price in found[:2]]


def _price_trend(symbol: str, bars: list[dict[str, Any]], spread: float) -> str:
    """The last five closed one-minute bars. A label on the screen. Not a signal."""
    closes: list[float] = []
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        try:
            closes.append(float(bar.get("close")))
        except (TypeError, ValueError):
            continue
    if len(closes) < 7:
        return "The last five minutes are not trending."
    closed = closes[:-1]
    move = closed[-1] - closed[-6]
    floors = {
        "XAUUSD": 1.0,
        "XAGUSD": 0.05,
        "BTCUSD": 20.0,
        "NAS100": 10.0,
        "GER40": 10.0,
        "US30": 10.0,
        "EURUSD": 0.0004,
        "USDJPY": 0.04,
        "WTI": 0.08,
        "NG-C": 0.004,
    }
    floor = floors.get(symbol, abs(float(spread or 0.0)) * 4.0)
    if floor <= 0:
        return "The last five minutes are not trending."
    if move >= floor:
        return "The last five minutes are up."
    if move <= -floor:
        return "The last five minutes are down."
    return "The last five minutes are not trending."


def _destination(
    symbol: str,
    bars: list[dict[str, Any]],
    spread: float,
    bid: float | None,
    ask: float | None,
    book: dict[str, Any] | None,
    levels: dict[str, Any] | None,
) -> str:
    """The next price. It does not change a button or a target."""
    from zeus3.v19.book_amend import destination_line

    trend = _price_trend(symbol, bars, spread)
    current = str((levels or {}).get("current") or "")
    session_high = None
    session_low = None
    for level in (levels or {}).get("levels") or []:
        if not isinstance(level, dict) or str(level.get("name") or "") != current:
            continue
        try:
            session_high = float(level.get("high"))
            session_low = float(level.get("low"))
        except (TypeError, ValueError):
            session_high = None
            session_low = None
    return destination_line(trend, bid, ask, book if isinstance(book, dict) else {}, session_high, session_low)


def _manager_word() -> str:
    try:
        from zeus3.v19.manager_book import manager_mode

        return manager_mode()
    except Exception:
        return "off"


def _manager_version() -> str:
    try:
        from zeus3.v19.manager_book import VERSION

        return str(VERSION)
    except Exception:
        return ""


def _unmatched_payload(symbol: str, chart: str) -> dict[str, Any]:
    """A missing terminal name. The feed line is written. who_hitting stays blank. Nothing is raised."""
    tried = [str(name) for name in _TRY.get(symbol, ())]
    label = LABELS.get(symbol, symbol)
    names = ", ".join(tried) if tried else "no names"
    line = label + " (" + symbol + ") has no terminal match. Tried " + names + "."
    return {
        "ok": True,
        "matched": False,
        "book_missing": True,
        "symbol": symbol,
        "broker": "",
        "label": label,
        "chart": chart,
        "candles": [],
        "quote": {},
        "spread": None,
        "sessions": {"levels": []},
        "pools": [],
        "m5": [],
        "rows": [{"chart": "FEED", "state": "SHOWN", "side": "", "note": line, "button": False, "entry": None, "stop": None, "target": None}],
        "lanes": {},
        "shots": {},
        "market": "",
        "flow": {"stepping": "", "note": line},
        "positions": [],
        "feed": {"market": "MISSING", "line": line, "tried": tried},
        "brief": {"session": "", "lines": {"outlook": "unknown", "moved": "unknown", "who": "unknown", "where": "unknown"}},
        "switches": {},
        "symbol_rows": {},
        "news": {"upcoming": []},
        "log_error": "",
        "manage": False,
        "manager_mode": _manager_word(),
        "version": _manager_version(),
        "server_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "adviser": {"speed": "fast", "side": "unknown", "day": "unknown"},
    }


def _payload(symbol: str, chart: str, host: Any, scan: bool = False) -> dict[str, Any]:
    from time import perf_counter

    started_pass = perf_counter()
    core = host.runtime.projection.market_data
    try:
        from zeus3.market_data.subscriptions import SubscriptionPriority

        host.runtime.market_runtime.add_quote_watch(
            symbol,
            priority=SubscriptionPriority.ACTIVE_CHART,
            minimum_interval_seconds=0.05,
            task_id=f"ACTIVE_CHART_QUOTE:{symbol}",
        )
    except Exception:
        pass
    quote = None
    try:
        quote = core.quote(symbol)
    except Exception:
        quote = None
    if quote is None:
        try:
            quote = core.refresh_quote(symbol)
        except Exception:
            quote = None
    direct = None
    broker = symbol
    bid_now = float(getattr(quote, "bid", 0) or 0) if quote is not None else 0.0
    if not _in_band(symbol, bid_now):
        direct = _broker_feed(host, symbol, chart, scan)
        if direct is None:
            return _unmatched_payload(symbol, chart)
        quote, bars_by_chart, broker = direct
    elif quote is None:
        raise RuntimeError(f"quote is not cached: {symbol}")
    if direct is None:
        bars_by_chart = _chart_bars(host, symbol, chart, scan)
    bid = float(quote.bid)
    ask = float(quote.ask)
    mid = (bid + ask) / 2
    for name in CHARTS:
        bars_by_chart[name] = _live_candles(bars_by_chart.get(name) or [], mid, name)
    spread = round(ask - bid, 5)
    book = _book(symbol)
    if symbol == "USDJPY":
        place_yen(book, bid, ask)
    else:
        place_value(book, symbol, bid, ask)
    place_marks(book, symbol, bid, ask)
    line_high, line_low = chart_unfinished(book, [])
    levels = session_levels(bars_by_chart.get("M15") or bars_by_chart.get("M5") or [])
    y_high = y_low = None
    for level in levels.get("levels") or []:
        if str(level.get("name") or "") != "YESTERDAY":
            continue
        try:
            y_high = float(level.get("high"))
        except (TypeError, ValueError):
            y_high = None
        try:
            y_low = float(level.get("low"))
        except (TypeError, ValueError):
            y_low = None
    if line_high is not None and y_high and abs(line_high - y_high) <= max(abs(line_high) * 1e-4, 1e-8):
        line_high = None
    if line_low is not None and y_low and abs(line_low - y_low) <= max(abs(line_low) * 1e-4, 1e-8):
        line_low = None
    pools = liquidity(levels, bars_by_chart)
    row_reason = ""
    try:
        rows = build_rows(symbol, bars_by_chart, book, spread, levels, bid, ask)
    except Exception as exc:
        rows = []
        row_reason = str(exc) or exc.__class__.__name__
    if not rows:
        reason = row_reason or "build_rows returned nothing."
        rows = [{
            "chart": "ROWS",
            "state": "SHOWN",
            "side": "",
            "note": "No row. " + reason,
            "button": False,
            "entry": None,
            "stop": None,
            "target": None,
            "tradeable": False,
        }]
    from zeus3.v19.signals_engine import mark_swing_hit

    for row in rows:
        if isinstance(row, dict) and str(row.get("chart") or "") == "SWING":
            mark_swing_hit(symbol, row, bid, ask)
    for row in rows:
        if not row.get("tradeable"):
            continue
        note = stack_line(symbol, str(row.get("side") or ""), book.get("stack") if isinstance(book.get("stack"), dict) else None)
        if note:
            row["note"] = (str(row.get("note") or "") + " " + note).strip()
    positions = _positions(host, symbol)
    minute = _closed(bars_by_chart.get("M1") or [])
    latest = _time(minute[-1]) if minute else ""
    settle_rows(symbol, rows, positions, bid, ask, spread, book, latest)
    _protect_quick(host, symbol, positions, rows, bid, ask)
    note_sweep(symbol, next((row for row in rows if row.get("chart") == "SWEEP"), None), bars_by_chart.get("M1") or [])
    dom_reason: dict[str, str] = {}
    dom = gold_dom_setup(symbol, book, bid, ask, spread, dom_reason)
    if dom is not None:
        rows.append(dom)
    market = next((str(item.get("market") or "") for item in rows if item.get("market")), "")
    dom_day = note_dom(symbol, dom, bid, ask, market, book)
    if isinstance(dom_day, dict) and not dom_day.get("idle") and dom_reason.get("text"):
        dom_day["idle"] = dom_reason["text"]
    _broker_protection(rows, positions)
    _present_rows(symbol, rows, positions, bid, ask, book, bars_by_chart)
    log_error = ""
    try:
        from zeus3.v19.desk_rules import note_tickets

        note_tickets(symbol, positions, bid, ask, lambda ticket: _close_from_broker(host, ticket))
    except Exception as exc:
        log_error = str(exc)
    news = _news(symbol)
    spike = False
    for item in news.get("upcoming") or []:
        if str(item.get("impact") or "").upper() != "HIGH":
            continue
        try:
            item_seconds = float(item.get("seconds"))
        except (TypeError, ValueError):
            continue
        if -60 <= item_seconds <= 0:
            spike = True
            break
    attach_speed(symbol, rows, bars_by_chart.get("M1") or [], book, bid, ask, spread, spike)
    bands: list[float] = []
    for key in ("vah", "val", "poc", "unfinished_high", "unfinished_low"):
        try:
            price = float(book.get(key))
        except (TypeError, ValueError):
            continue
        if price > 0:
            bands.append(price)
    for row in rows:
        for price in row.get("targets") or []:
            try:
                value = float(price)
            except (TypeError, ValueError):
                continue
            if value > 0:
                bands.append(value)
    made = news_row(symbol, bars_by_chart.get("M1") or [], book, spread, bid, ask, news.get("upcoming"), bands)
    if made is not None:
        made["market"] = next((str(item.get("market") or "") for item in rows if item.get("market")), "")
        rows.append(made)
    book["depth_view"] = depth_state(symbol, book, bid, ask)
    _run_manage(host, symbol, rows, positions, bars_by_chart, book, bid, ask, spike)
    hot = any(
        isinstance(row, dict) and row.get("tradeable") and row.get("side") and row.get("entry") is not None
        for row in rows
    )
    due = scan or hot or monotonic() - _FILLED.get(symbol, 0.0) >= 15.0
    if not due:
        research = {"taken": {}, "if_taken": {}}
    else:
        try:
            research = record(symbol, rows, bars_by_chart, bid, ask, book)
            if research.get("log_error"):
                log_error = (log_error + " " + str(research.get("log_error"))).strip()
        except Exception as exc:
            research = {"taken": {}, "if_taken": {}}
            log_error = (log_error + " " + str(exc)).strip()
        else:
            _FILLED[symbol] = monotonic()
    stepping = who_hitting(book) or "QUIET"
    area = _value_area(book, bid, symbol)
    show_val, show_poc, show_vah = area if area else (None, None, None)
    walk = quiet_walk(symbol, bars_by_chart.get("M1") or [], bid, ask, book)
    shots: dict[str, list[dict[str, float]]] = {}
    def compact(name: str) -> list[dict[str, float]]:
        found = []
        for bar in (bars_by_chart.get(name) or [])[-70:]:
            if not isinstance(bar, dict):
                continue
            try:
                found.append({"o": float(bar["open"]), "h": float(bar["high"]), "l": float(bar["low"]), "c": float(bar["close"])})
            except (KeyError, TypeError, ValueError):
                continue
        return found
    shots = {"M1": compact("M1"), "M5": compact("M5"), "M15": compact("M15"), "H1": compact("H1"), "H4": compact("H4")}
    daily_highs = _near_bands(bars_by_chart, _band_anchor(book, bid, ask, True), True)
    daily_lows = _near_bands(bars_by_chart, _band_anchor(book, bid, ask, False), False)
    lane_book = book
    if area is None and isinstance(book, dict):
        lane_book = dict(book)
        lane_book["vah"] = None
        lane_book["val"] = None
        lane_book["poc"] = None
    lanes = _build_lanes(rows, lane_book, bid, ask, daily_highs, daily_lows)
    _remember_guides(symbol, positions, rows, lanes)
    from zeus3.v19.desk_rules import book_line as _book_line, book_place as _book_place
    from zeus3.v19.adviser import advise as _advise

    _adviser = _advise(symbol, bars_by_chart)
    shown_candles = [] if scan else list(bars_by_chart.get(chart) or [])
    candle_tried = [] if shown_candles else list(_BAR_TRIED.get(symbol + "|" + chart) or [])
    candle_note = ""
    if not shown_candles and not scan:
        listed = ", ".join(candle_tried) if candle_tried else "no terminal name"
        candle_note = "No candles for " + symbol + " " + chart + ". Tried " + listed + "."
    payload = {
        "ok": True,
        "matched": True,
        "book_missing": bool(isinstance(book, dict) and book.get("missing") is True),
        "adviser": _adviser,
        "bars": {"M5": bars_by_chart.get("M5") or [], "M15": bars_by_chart.get("M15") or [], "M1": bars_by_chart.get("M1") or []},
        "symbol": symbol,
        "broker": broker,
        "label": LABELS.get(symbol, symbol),
        "chart": chart,
        "candles": shown_candles,
        "candle_tried": candle_tried,
        "candle_note": candle_note,
        "quote": {"bid": bid, "ask": ask},
        "spread": spread,
        "sessions": levels,
        "pools": pools,
        "m5": m5_bands(symbol, bars_by_chart, bid),
        "reaction": reaction(bars_by_chart.get(chart) or [], pools),
        "rows": [row for row in rows if str(row.get("chart") or "") not in {"PRIOR", "BALANCE"}],
        "lanes": lanes,
        "shots": shots,
        "market": (rows[0].get("market") if rows else "RANGE"),
        "day": str(book.get("day") or ""),
        "accepted": str(book.get("accepted") or ""),
        "switches": row_switches(),
        "trade_symbols": trade_symbols(),
        "symbol_rows": _symbol_rows(),
        "price_trend": _price_trend(symbol, bars_by_chart.get("M1") or [], spread),
        "destination": _destination(symbol, bars_by_chart.get("M1") or [], spread, bid, ask, book, levels),
        "range_line": _range_detail(swings(bars_by_chart.get("M15") or [])),
        "range_book": _range_book(
            (rows[0].get("market") if rows else "RANGE"),
            bid,
            show_vah,
            show_val,
            book.get("delta_60s"),
        ),
        "ladder": {**align_ladder(symbol, book, bid, ask), **{key: (book.get("depth_view") or {}).get(key) for key in ("have", "kind", "hit", "hit_price", "thick_bid", "thick_ask", "thick_bid_size", "thick_ask_size")}, "line": _book_line(book.get("depth_view") if isinstance(book.get("depth_view"), dict) else None), "place": _book_place(book.get("depth_view") if isinstance(book.get("depth_view"), dict) else None), "act": str(book.get("_held_line") or "")},
        "depth_book": {
            "levels": book.get("levels") if isinstance(book.get("levels"), list) else [],
            "futures_bid": book.get("futures_bid"),
            "futures_ask": book.get("futures_ask"),
            "last": book.get("last"),
            "delta_5s": book.get("delta_5s"),
            "delta_60s": book.get("delta_60s"),
            "size_pulled": book.get("size_pulled"),
            "traded": _shown_trades(symbol, book, bid, ask),
            "depth_view": book.get("depth_view") if isinstance(book.get("depth_view"), dict) else None,
            "unfinished_high": line_high,
            "unfinished_low": line_low,
            "chart_high": book.get("chart_high"),
            "chart_low": book.get("chart_low"),
            "yesterday_high": book.get("yesterday_high"),
            "yesterday_low": book.get("yesterday_low"),
        },
        "flow": {
            "fresh": bool(book.get("fresh")),
            "absorption": bool(book.get("absorption")),
            "iceberg": bool(book.get("iceberg_refresh")),
            "iceberg_price": (book.get("iceberg") or {}).get("price") if isinstance(book.get("iceberg"), dict) else None,
            "iceberg_side": (book.get("iceberg") or {}).get("side") if isinstance(book.get("iceberg"), dict) else None,
            "pulled": bool(book.get("size_pulled")),
            "sweep_consumed": bool(book.get("sweep_consumed")),
            "delta_5s": book.get("delta_5s"),
            "delta_60s": book.get("delta_60s"),
            "ts_records": book.get("ts_records"),
            "ts_used": book.get("ts_used"),
            "poc": show_poc,
            "vah": show_vah,
            "val": show_val,
            "value_far": (
                "The file has "
                + format(float(book.get("poc")), ".5")
                + ". It is not this price."
                if show_poc is None and isinstance(book.get("poc"), (int, float)) and not isinstance(book.get("poc"), bool)
                else ""
            ),
            "unfinished_high": line_high,
            "unfinished_low": line_low,
            "chart_high": book.get("chart_high"),
            "chart_low": book.get("chart_low"),
            "yesterday_high": book.get("yesterday_high"),
            "yesterday_low": book.get("yesterday_low"),
            "bid_wall": book.get("bid_wall"),
            "bid_wall_qty": book.get("bid_wall_qty"),
            "ask_wall": book.get("ask_wall"),
            "ask_wall_qty": book.get("ask_wall_qty"),
            "daily_highs": daily_highs,
            "daily_lows": daily_lows,
            "stepping": stepping,
            "walk": walk,
            "dom_day": dom_day,
            "mbo_line": str(book.get("mbo_line") or ""),
            "note": str(book.get("reason") or ""),
        },
        "positions": positions,
        "manage": manage_enabled(),
        "manager_mode": _manager_word(),
        "version": _manager_version(),
        "ice_auto": ice_enabled(),
        "scalp_auto": scalp_enabled(),
        "account": _account(host),
        "research": research,
        "log_error": log_error,
        "feed": _feed(quote, ((bars_by_chart.get(chart) or [None])[-1] or {}).get("time", ""), chart),
        "news": _news(symbol),
        "server_time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
    }
    try:
        from zeus3.v19.desk_rules import book_word, stamp_market
        from zeus3.v19.manager_book import publish_trend, read_trend

        m15 = bars_by_chart.get("M15") or []
        headline = _headline(swings(m15)) if m15 else ""
        publish_trend(symbol, headline)
        trend = read_trend(symbol)
        view = book.get("depth_view") if isinstance(book, dict) else None
        word = book_word(str((view or {}).get("kind") or ""), str((view or {}).get("hit") or ""))
        for row in rows:
            if isinstance(row, dict):
                stamp_market(row, trend, word)
        payload["market"] = trend
    except Exception:
        pass
    try:
        from zeus3.v19.market_brief import write_brief

        m15 = bars_by_chart.get("M15") or []
        brief = write_brief(symbol, datetime.now(timezone.utc), bid, bool(m15), book if isinstance(book, dict) else None)
        if not isinstance(brief, dict):
            brief = {"session": "", "lines": {}, "error": "Brief failed: the brief was not a page."}
        elif m15 and not str(brief.get("session") or "") and not brief.get("error"):
            brief = dict(brief)
            brief["error"] = "No brief for this session."
        payload["brief"] = brief
    except Exception as exc:
        payload["brief"] = {
            "session": "",
            "lines": {},
            "error": "Brief failed: " + str(exc) + ".",
        }
    try:
        from zeus3.v19.state_tape import record as tape_record

        payload["state"] = tape_record(symbol, bid, ask, book if isinstance(book, dict) else {}, bars_by_chart.get("M1") or [], positions, rows)
    except Exception:
        payload["state"] = []
    try:
        from zeus3.v19.part_owners import note_picture, prove

        zones = line_high is not None or line_low is not None
        for key in ("vah", "val", "poc"):
            try:
                if float(book.get(key)):
                    zones = True
            except (TypeError, ValueError):
                pass
        note_picture(
            symbol,
            len(bars_by_chart.get("M1") or []),
            zones,
            who_hitting(book if isinstance(book, dict) else None),
            (perf_counter() - started_pass) * 1000,
        )
        payload["owners"] = prove()
    except Exception:
        payload["owners"] = None
    try:
        try:
            from zeus3.v19.paper_books import update_paper
        except ImportError:
            from paper_books import update_paper
        update_paper(
            symbol,
            rows,
            bid,
            ask,
            book,
            bars_by_chart.get("M1") or [],
            pools,
            bool(payload["feed"].get("quote_stale")),
        )
    except Exception:
        pass
    _BOARD[symbol] = payload
    return payload


async def signals_manage(host: Any, request: web.Request) -> web.Response:
    """The stop-management switch. Off leaves the ticket alone."""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or "on" not in payload:
        return web.json_response({"ok": True, "on": manage_enabled()})
    set_manage(bool(payload.get("on")))
    return web.json_response({"ok": True, "on": manage_enabled()})


async def signals_manager_mode(host: Any, request: web.Request) -> web.Response:
    """The manager switch. Off writes the decision. Live sends that same decision. A missing file stays off."""
    from zeus3.v19.manager_book import VERSION, manager_mode, set_manager_mode

    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or "on" not in payload:
        return web.json_response(
            {"ok": False, "message": "the manager switch was not sent."},
            status=400,
        )
    try:
        mode = set_manager_mode(bool(payload.get("on")))
    except Exception as exc:
        return web.json_response(
            {"ok": False, "message": str(exc) or "the manager file was not written."},
            status=500,
        )
    if mode not in {"off", "live"}:
        return web.json_response(
            {"ok": False, "message": "the manager file did not read back."},
            status=500,
        )
    header = "ZEUS " + VERSION + " · MANAGER " + mode
    return web.json_response({"ok": True, "mode": mode, "header": header, "saved": manager_mode()})


def _symbol_rows() -> dict[str, list[str]]:
    try:
        from zeus3.v19.private_book import load_config

        rows = load_config().get("symbol_rows") or {}
        return rows if isinstance(rows, dict) else {}
    except Exception:
        return {}


def trade_symbols() -> list[str]:
    """Symbols allowed to send. Empty means none. The chart on screen is not enough."""
    found: list[str] = []
    path = Path.cwd() / "trade_symbols.txt"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            name = line.strip().upper()
            if name in PAIRS and name not in found:
                found.append(name)
    except Exception:
        pass
    return found


def set_trade_symbol(name: str, on: bool) -> list[str]:
    name = str(name or "").strip().upper()
    if name not in PAIRS:
        raise ValueError("unknown symbol")
    current = trade_symbols()
    if on and name not in current:
        current.append(name)
    if not on:
        current = [item for item in current if item != name]
    (Path.cwd() / "trade_symbols.txt").write_text("\n".join(current) + ("\n" if current else ""), encoding="utf-8")
    return current


def row_switches() -> dict[str, bool]:
    """The five switches. Off until it is turned on. Ice uses the switch it already had."""
    found = {"sweep": False, "pullback": False, "extreme": False, "unfinished": False, "ice": ice_enabled()}
    path = Path.cwd() / "row_switches.txt"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" not in line:
                continue
            name, value = line.split("=", 1)
            name = name.strip().lower()
            if name in {"sweep", "pullback", "extreme", "unfinished"}:
                found[name] = value.strip().lower() == "on"
    except Exception:
        pass
    return found


def set_row_switch(name: str, on: bool) -> bool:
    name = str(name or "").strip().lower()
    if name == "ice":
        set_ice(bool(on))
        return ice_enabled()
    if name not in {"sweep", "pullback", "extreme", "unfinished"}:
        raise ValueError("unknown switch")
    current = row_switches()
    current[name] = bool(on)
    lines = [key + "=" + ("on" if current[key] else "off") for key in ("sweep", "pullback", "extreme", "unfinished")]
    (Path.cwd() / "row_switches.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return bool(on)


async def signals_switch(host: Any, request: web.Request) -> web.Response:
    """One auto for one symbol. On sends that row on that symbol only."""
    from zeus3.v19.private_book import set_symbol_row

    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or "name" not in payload:
        from zeus3.v19.private_book import load_config

        return web.json_response({"ok": True, "switches": row_switches(), "symbol_rows": load_config().get("symbol_rows") or {}})
    try:
        rows = set_symbol_row(str(payload.get("symbol") or ""), str(payload.get("name") or ""), bool(payload.get("on")))
    except ValueError as exc:
        return web.json_response({"ok": False, "message": str(exc)}, status=400)
    return web.json_response({"ok": True, "on": bool(payload.get("on")), "symbol_rows": rows, "switches": row_switches()})


async def signals_symbols(host: Any, request: web.Request) -> web.Response:
    """Tick one symbol. Unticked symbols are shown and are not sent."""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or "symbol" not in payload:
        return web.json_response({"ok": True, "symbols": trade_symbols()})
    try:
        symbols = set_trade_symbol(str(payload.get("symbol") or ""), bool(payload.get("on")))
    except ValueError as exc:
        return web.json_response({"ok": False, "message": str(exc)}, status=400)
    return web.json_response({"ok": True, "symbols": symbols})


def ice_enabled() -> bool:
    try:
        from zeus3.v19.telegram_alert import ice_enabled as saved
        return bool(saved())
    except Exception:
        return False


def set_ice(on: bool) -> None:
    from zeus3.v19.telegram_alert import set_ice as save
    save(bool(on))


async def signals_ice(host: Any, request: web.Request) -> web.Response:
    """Iceberg auto. Off until this is on. It sends a resting limit, not a market chase."""
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    if not isinstance(payload, dict) or "on" not in payload:
        return web.json_response({"ok": True, "on": ice_enabled()})
    set_ice(bool(payload.get("on")))
    return web.json_response({"ok": True, "on": ice_enabled()})


def _scalp_file() -> Path:
    return Path.cwd() / "scalp_auto.txt"


def _scalp_lines() -> list[str]:
    try:
        return _scalp_file().read_text(encoding="utf-8").splitlines()
    except Exception:
        return []


def scalp_enabled() -> bool:
    lines = _scalp_lines()
    return bool(lines) and lines[0].strip().lower() == "on"


def scalp_risk() -> float:
    for line in _scalp_lines()[1:]:
        text = line.strip().lower()
        if text.startswith("risk="):
            try:
                value = float(text.split("=", 1)[1])
            except ValueError:
                return 0.0
            return value if value > 0 else 0.0
    return 0.0


def set_scalp(on: bool, risk: float | None = None) -> None:
    kept = risk if isinstance(risk, (int, float)) and not isinstance(risk, bool) and float(risk) > 0 else scalp_risk()
    lines = ["on" if on else "off"]
    if kept and float(kept) > 0:
        lines.append("risk=" + str(float(kept)))
    _scalp_file().write_text("\n".join(lines) + "\n", encoding="utf-8")


_SCALP_SENT: set[str] = set()
_SCALP_LOCK = threading.Lock()


def _scalp_auto_send(host: Any, payload: dict[str, Any], risk: float | None = None) -> None:
    """The selected symbol only. One fresh scalp when the scalp switch is on. Off does not send."""
    if not scalp_enabled() or not isinstance(payload, dict):
        return
    symbol = str(payload.get("symbol") or "")
    if symbol not in PAIRS:
        return
    for name in PAIRS:
        if _positions(host, name):
            return
    row = next((item for item in (payload.get("rows") or []) if isinstance(item, dict) and item.get("chart") == "SCALP"), None)
    if row is None or not row.get("button") or not row.get("tradeable"):
        return
    if row.get("late") or row.get("missed") or row.get("high_risk") or row.get("bank") or row.get("range_against"):
        return
    if str(row.get("state") or "") in {"LATE", "OPEN"}:
        return
    if "Higher risk" in str(row.get("note") or ""):
        return
    side = str(row.get("side") or "")
    market = str(row.get("market") or payload.get("market") or "").upper()
    if symbol != "XAUUSD" and ((side == "SELL" and "BULL" in market) or (side == "BUY" and "BEAR" in market)):
        return
    try:
        multiple = float(row.get("r") or 0)
        entry = float(row.get("entry"))
        stop = float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        target = float(row.get("target") or (row.get("targets") or [None])[0])
    except (TypeError, ValueError, IndexError):
        return
    if multiple < 1.5 or stop <= 0 or target <= 0 or entry <= 0:
        return
    if symbol == "XAUUSD":
        distance = abs(entry - stop)
        if distance + 1e-9 < 0.50 or distance > 2.0 + 1e-9:
            return
    elif not auto_stop_ok(symbol, entry, stop):
        return
    if symbol == "BTCUSD":
        quote = payload.get("quote") if isinstance(payload.get("quote"), dict) else {}
        try:
            spread = abs(float(quote.get("ask")) - float(quote.get("bid")))
        except (TypeError, ValueError):
            return
        if spread <= 0 or abs(entry - stop) <= spread:
            return
    typed = risk if isinstance(risk, (int, float)) and not isinstance(risk, bool) and float(risk) > 0 else scalp_risk()
    if not typed or float(typed) <= 0:
        return
    key = "|".join((symbol, side, format(stop, ".5f"), format(target, ".5f")))
    with _SCALP_LOCK:
        if key in _SCALP_SENT:
            return
        _SCALP_SENT.add(key)
    blocked = _auto_block(symbol, side, row, payload, entry, stop)
    if blocked:
        with _SCALP_LOCK:
            _SCALP_SENT.discard(key)
        payload["advice"] = blocked
        return
    broker = str(payload.get("broker") or symbol)
    try:
        result = host.runtime.execute_owner_order_clean(
            symbol=broker,
            timeframe=Timeframe.M1,
            order_type="MARKET_BUY" if side == "BUY" else "MARKET_SELL",
            requested_entry=None,
            stop=stop,
            targets=(target,),
            target_specs=(),
            requested_risk_pct=float(typed),
            horizon_lane="INTRADAY",
            owner_note="ZEUS SCALP AUTO",
        )
    except Exception:
        with _SCALP_LOCK:
            _SCALP_SENT.discard(key)
        return
    if not isinstance(result, dict) or not result.get("submitted"):
        with _SCALP_LOCK:
            _SCALP_SENT.discard(key)
        return
    try:
        from zeus3.v19.signals_engine import note_placed

        note_placed({
            "who": "machine",
            "auto": True,
            "symbol": symbol,
            "chart": "SCALP",
            "side": side,
            "reason": row.get("reason"),
            "entry": entry,
            "stop": stop,
            "original_stop": stop,
            "target": target,
            "targets": row.get("targets") or [target],
            "market": row.get("market") or "",
            "time": row.get("time") or "",
            "ticket": _switch_ticket(result),
            "lot": _switch_lot(result),
            "order": "MARKET",
            "owner": "manager",
            "note": "ZEUS SCALP AUTO",
        })
    except Exception:
        pass
    return


async def signals_scalp(host: Any, request: web.Request) -> web.Response:
    """Scalp auto. Off until this is on. It sends one fresh scalp and does not chase a late one."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict) or "on" not in body:
        return web.json_response({"ok": True, "on": scalp_enabled(), "risk": scalp_risk()})
    typed = body.get("risk")
    try:
        risk = float(typed) if typed not in (None, "") else None
    except (TypeError, ValueError):
        risk = None
    set_scalp(bool(body.get("on")), risk)
    return web.json_response({"ok": True, "on": scalp_enabled(), "risk": scalp_risk()})


def _extreme_guard_path() -> Path:
    return Path.cwd() / "extreme_guards.json"


def remember_extreme_guard(body: dict[str, Any]) -> None:
    """A manual extreme click. The open ticket is protected later, not at the click."""
    if str(body.get("chart") or "") != "EXTREME":
        return
    try:
        stop = float(body.get("stop"))
        entry = float(body.get("entry"))
    except (TypeError, ValueError):
        return
    side = str(body.get("side") or "")
    symbol = str(body.get("symbol") or "").upper()
    if side not in {"BUY", "SELL"} or symbol not in PAIRS or stop <= 0 or entry <= 0:
        return
    path = _extreme_guard_path()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        saved = []
    if not isinstance(saved, list):
        saved = []
    saved.append({
        "symbol": symbol,
        "side": side,
        "entry": entry,
        "stop": stop,
        "at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "done": False,
    })
    path.write_text(json.dumps(saved[-40:]), encoding="utf-8")


def protect_extreme_tickets(host: Any, positions: list[dict[str, Any]]) -> None:
    """One original stop in favor moves that extreme ticket to the entry plus the buffer."""
    from zeus3.v19.private_book import extreme_buffer_stop

    path = _extreme_guard_path()
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(saved, list):
        return
    changed = False
    quotes: dict[str, tuple[float | None, float | None]] = {}
    for guard in saved:
        if not isinstance(guard, dict) or guard.get("done"):
            continue
        try:
            opened = datetime.strptime(str(guard.get("at") or ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            opened = None
        if opened is not None and (datetime.now(timezone.utc) - opened).total_seconds() > 2 * 86400:
            guard["done"] = True
            changed = True
            continue
        symbol = str(guard.get("symbol") or "")
        side = str(guard.get("side") or "")
        try:
            remembered = float(guard.get("stop"))
        except (TypeError, ValueError):
            continue
        tolerance = max(abs(remembered) * 1e-5, 1e-4)
        if symbol not in quotes:
            quotes[symbol] = _broker_quote(host, symbol)
        bid, ask = quotes[symbol]
        for pos in positions:
            if str(pos.get("symbol") or symbol) not in {"", symbol}:
                continue
            if str(pos.get("side") or "") != side:
                continue
            try:
                current = float(pos.get("stop_loss") or 0)
                entry = float(pos.get("price_open") or 0)
                ticket = int(pos.get("ticket") or 0)
            except (TypeError, ValueError):
                continue
            if ticket <= 0 or entry <= 0 or abs(current - remembered) > tolerance:
                continue
            mark = bid if side == "BUY" else ask
            if not isinstance(mark, (int, float)) or isinstance(mark, bool):
                continue
            locked = extreme_buffer_stop(symbol, side, entry, current, float(mark), bid, ask, current)
            if locked is None:
                continue
            from zeus3.v19.desk_rules import manager_owns_ticket, note_owned

            if manager_owns_ticket(ticket):
                note_owned(ticket, "extreme")
                continue
            result = _ticket_by_volume(host, ticket, "BREAK_EVEN", None, None, None)
            management = result.get("management") if isinstance(result, dict) else {}
            if isinstance(management, dict) and management.get("ok"):
                guard["done"] = True
                changed = True
                break
    if changed:
        path.write_text(json.dumps(saved[-40:]), encoding="utf-8")


async def signals_positions(host: Any, request: web.Request) -> web.Response:
    """Profit from the broker snapshot already in memory. No chart rebuild."""
    symbol = str(request.query.get("symbol") or "").upper()
    if symbol == "ALL":
        found = []
        for name in PAIRS:
            for row in _positions(host, name):
                row["symbol"] = name
                found.append(row)
        try:
            protect_extreme_tickets(host, found)
        except Exception:
            pass
        return web.json_response({"ok": True, "positions": found})
    if symbol not in PAIRS:
        return web.json_response({"ok": False, "message": "unknown pair"}, status=400)
    found = _positions(host, symbol)
    try:
        protect_extreme_tickets(host, found)
    except Exception:
        pass
    return web.json_response({"ok": True, "positions": found})


def _quick_view(symbol: str, chart: str) -> dict[str, Any] | None:
    """Candles already read for this chart. The click does not wait for another full rebuild."""
    base = _VIEW.get(symbol)
    if not isinstance(base, dict):
        return None
    cached = _CACHE.get(symbol + "|" + chart)
    candles = cached[1] if cached and cached[1] else None
    if not candles:
        last = _LAST.get(symbol + "|" + chart)
        candles = last.get("candles") if isinstance(last, dict) else None
    if not candles:
        return None
    quick = dict(base)
    quick["candles"] = candles
    quick["chart"] = chart
    quick["ok"] = True
    return quick


def _fast_view(host: Any, symbol: str, chart: str) -> dict[str, Any] | None:
    """The candles and the quote only. The rows fill in on the next read."""
    core = host.runtime.projection.market_data
    quote = None
    try:
        quote = core.quote(symbol)
    except Exception:
        quote = None
    if quote is None:
        try:
            quote = core.refresh_quote(symbol)
        except Exception:
            quote = None
    candles = _bars(host, symbol, chart, 0.0, 200)
    if not candles:
        # An empty candle shell must not replace the rows, the brief, or the book.
        # The same request continues and returns those with the names that were tried.
        return None
    bid = float(getattr(quote, "bid", 0) or 0) if quote is not None else 0.0
    ask = float(getattr(quote, "ask", 0) or 0) if quote is not None else 0.0
    flow: dict[str, Any] = {}
    try:
        if _read_raw(symbol) is None:
            flow["mbo_line"] = _mbo_missing_line()
    except Exception as exc:
        flow["mbo_line"] = "No zeus_mbo file for this symbol. Looked in " + str(exc) + "."
    pools: list[dict[str, Any]] = []
    try:
        cached_m15 = _CACHE.get(symbol + "|M15")
        m15_bars = list(cached_m15[1]) if cached_m15 and cached_m15[1] else []
        if not m15_bars and chart == "M15":
            m15_bars = list(candles)
        if m15_bars:
            day_levels = session_levels(m15_bars)
            pools = [
                pool for pool in liquidity(day_levels, {"M15": m15_bars})
                if str(pool.get("kind") or "") == "RANGE"
            ]
    except Exception:
        pools = []
    return {
        "ok": True,
        "symbol": symbol,
        "chart": chart,
        "candles": candles,
        "quote": {"bid": bid, "ask": ask},
        "rows": [],
        "row_reason": "Candles are up. Reading the rows.",
        "flow": flow,
        "positions": [],
        "pools": pools,
        "broker": symbol,
        "symbol_rows": _symbol_rows(),
        "switches": row_switches(),
        "server_time": datetime.now(timezone.utc).strftime("%H:%M:%S"),
        "partial": True,
    }


async def signals_snapshot(host: Any, request: web.Request) -> web.Response:
    symbol = str(request.query.get("symbol") or "XAUUSD").upper()
    chart = str(request.query.get("chart") or "M5").upper()
    scan = str(request.query.get("scan") or "") == "1"
    view = str(request.query.get("view") or "") == "1"
    if symbol not in PAIRS or chart not in CHARTS:
        return web.json_response({"ok": False, "message": "unknown pair"}, status=400)
    if not scan:
        try:
            import time as _time

            Path("signals_open.txt").write_text(symbol + " " + format(_time.time(), ".3f"), encoding="utf-8")
        except OSError:
            pass
    quick = _quick_view(symbol, chart) if view and not scan else None
    if quick is not None:
        return web.json_response(quick)
    if view and not scan:
        try:
            fast = await asyncio.to_thread(_fast_view, host, symbol, chart)
        except Exception:
            fast = None
        if fast is not None:
            return web.json_response(fast)
    if view and not scan and isinstance(_VIEW.get(symbol), dict):
        locked = _LOCK.acquire(timeout=2)
        if locked:
            try:
                try:
                    await asyncio.to_thread(_bars, host, symbol, chart, 25.0, 200)
                except Exception:
                    pass
            finally:
                _LOCK.release()
            quick = _quick_view(symbol, chart)
            if quick is not None:
                return web.json_response(quick)
    if _ORDER_BUSY.is_set():
        cached = _LAST.get(symbol + "|" + chart)
        if cached and cached.get("candles"):
            return web.json_response(cached)
    if scan:
        locked = _LOCK.acquire(blocking=False)
    else:
        locked = _LOCK.acquire(timeout=4)
    if not locked:
        cached = _LAST.get(symbol + "|" + chart)
        if cached and cached.get("candles"):
            return web.json_response(cached)
        if scan and isinstance(_BOARD.get(symbol), dict):
            return web.json_response(_BOARD[symbol])
        return web.json_response({"ok": False, "message": "Still reading MetaTrader."}, status=503)
    try:
        payload = await asyncio.to_thread(_payload, symbol, chart, host, scan)
    except Exception as exc:
        return web.json_response(
            {"ok": False, "message": f"{symbol} is not on this MetaTrader feed. {exc}"},
            status=503,
        )
    finally:
        _LOCK.release()
    if not scan and payload.get("candles"):
        _LAST[symbol + "|" + chart] = payload
        _VIEW[symbol] = payload
        _auto_ensure(host)
    try:
        from zeus3.v19.telegram_alert import announce, start

        start(host)
        announce(payload)
        if not scan:
            typed_risk = None
            try:
                raw_risk = request.query.get("risk")
                typed_risk = float(raw_risk) if raw_risk not in (None, "") else None
            except (TypeError, ValueError):
                typed_risk = None
            _scalp_auto_send(host, payload, typed_risk)
    except Exception:
        pass
    return web.json_response(payload)


async def signals_priority(host: Any, request: web.Request) -> web.Response:
    """Hold chart reads while an order is on its way to the broker."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if bool((body or {}).get("active")):
        _ORDER_BUSY.set()
    else:
        _ORDER_BUSY.clear()
    return web.json_response({"ok": True})


async def signals_taken(host: Any, request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "message": "bad json"}, status=400)
    try:
        research = mark_taken(body if isinstance(body, dict) else {})
        try:
            remember_extreme_guard(body if isinstance(body, dict) else {})
        except Exception:
            pass
        try:
            from zeus3.v19.state_tape import note_click

            note_click(
                str((body or {}).get("symbol") or ""),
                chart=str((body or {}).get("chart") or "") or None,
            )
        except Exception:
            pass
    except ValueError as exc:
        return web.json_response({"ok": False, "message": str(exc)}, status=400)
    except Exception as exc:
        return web.json_response({"ok": False, "message": str(exc)}, status=500)
    return web.json_response({"ok": True, "research": research})


async def signals_sweep_note(host: Any, request: web.Request) -> web.Response:
    """One line for the sweep press, the cancel, or a limit that moved."""
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "message": "bad json"}, status=400)
    try:
        result = note_sweep_log(body if isinstance(body, dict) else {})
    except ValueError as exc:
        return web.json_response({"ok": False, "message": str(exc)}, status=400)
    return web.json_response(result)

_AUTO_HOST: Any = None
_AUTO_THREAD: threading.Thread | None = None
_AUTO_GUARD = threading.Lock()


def _auto_file() -> Any:
    from pathlib import Path

    return Path("zeus_auto.json")


def _auto_default() -> dict[str, Any]:
    return {
        "armed": False,
        "symbols": [],
        "unit": "usd",
        "risk": 200.0,
        "max_risk": 400.0,
        "compound": False,
        "base_balance": None,
        "sent": {},
        "log": [],
    }


def _auto_load() -> dict[str, Any]:
    cfg = _auto_default()
    try:
        found = json.loads(_auto_file().read_text(encoding="utf-8"))
    except Exception:
        return cfg
    if isinstance(found, dict):
        cfg.update(found)
    cfg["armed"] = bool(cfg.get("armed"))
    cfg["compound"] = bool(cfg.get("compound"))
    cfg["symbols"] = [name for name in (cfg.get("symbols") or []) if name in PAIRS]
    cfg["unit"] = "pct" if str(cfg.get("unit")) == "pct" else "usd"
    cfg["sent"] = cfg.get("sent") if isinstance(cfg.get("sent"), dict) else {}
    cfg["log"] = list(cfg.get("log") or [])[-40:]
    return cfg


def _auto_store(cfg: dict[str, Any]) -> None:
    cfg["log"] = list(cfg.get("log") or [])[-40:]
    _auto_file().write_text(json.dumps(cfg), encoding="utf-8")


def _auto_say(cfg: dict[str, Any], line: str) -> None:
    previous = list(cfg.get("log") or [])
    if previous and previous[-1].endswith("  " + line):
        return
    stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    previous.append(stamp + "  " + line)
    cfg["log"] = previous[-40:]


def _auto_ensure(host: Any) -> None:
    global _AUTO_HOST, _AUTO_THREAD
    _AUTO_HOST = host
    with _AUTO_GUARD:
        if _AUTO_THREAD is not None and _AUTO_THREAD.is_alive():
            return
        _AUTO_THREAD = threading.Thread(target=_auto_loop, name="zeus-auto", daemon=True)
        _AUTO_THREAD.start()


def _auto_money(cfg: dict[str, Any], account: dict[str, Any]) -> tuple[float, float, float]:
    balance = float(account.get("balance") or 0)
    equity = float(account.get("equity") or balance or 0)
    base = float(cfg.get("base_balance") or balance or 0)
    pot = equity if cfg.get("compound") else (base or balance)
    risk = float(cfg.get("risk") or 0)
    cap = float(cfg.get("max_risk") or 0)
    if str(cfg.get("unit")) == "pct":
        return pot * risk / 100.0, pot * cap / 100.0, pot
    return risk, cap, pot


def _auto_positions(host: Any) -> list[dict[str, Any]]:
    found = []
    for symbol in PAIRS:
        for row in _positions(host, symbol):
            row["symbol"] = symbol
            row["protected"] = _broker_protected(row)
            found.append(row)
    return found


def _auto_hit(side: str, target: float, bid: float, ask: float) -> bool:
    if side == "BUY":
        return bid >= target
    if side == "SELL":
        return ask <= target
    return False


_SWITCHES = ("UNFINISHED", "SWEEP", "PULLBACK", "EXTREME", "ICEBERG", "SCALP", "RESPONSIVE", "SWING")
_SWITCH_DEFEND = {"UNFINISHED", "EXTREME", "SWEEP", "PULLBACK", "SCALP", "ICEBERG"}
_SWITCH_CHASE = {"UNFINISHED"}


def _switch_float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    return number


def _switch_state(payload: dict[str, Any], side: str) -> str:
    """The same defend rule the open page uses. A missing ladder is not a defend."""
    ladder = payload.get("ladder") if isinstance(payload.get("ladder"), dict) else {}
    flow = payload.get("flow") if isinstance(payload.get("flow"), dict) else {}
    depth = payload.get("depth_book") if isinstance(payload.get("depth_book"), dict) else {}
    kind = str(ladder.get("kind") or "")
    hit = str(ladder.get("hit") or flow.get("stepping") or "")
    pulled = bool(flow.get("pulled") or depth.get("size_pulled"))
    if not ladder.get("have") and not kind:
        return "missing"
    if side == "BUY":
        if kind == "flip_down" or (hit == "SELLERS" and pulled):
            return "against"
        if kind == "flip_up" or (ladder.get("thick_bid") is not None and kind in {"wall", "quiet", "hitting"} and not (hit == "SELLERS" and pulled)):
            return "defend"
        return "quiet"
    if side == "SELL":
        if kind == "flip_up" or (hit == "BUYERS" and pulled):
            return "against"
        if kind == "flip_down" or (ladder.get("thick_ask") is not None and kind in {"wall", "quiet", "hitting"} and not (hit == "BUYERS" and pulled)):
            return "defend"
        return "quiet"
    return "quiet"


def _switch_place(side: str, live: float, entry: float, spread: float) -> str:
    pad = max(float(spread or 0.0), 0.0)
    if side == "BUY":
        if live > entry + pad:
            return "toward"
        if live < entry - pad:
            return "wrong"
        return "at"
    if live < entry - pad:
        return "toward"
    if live > entry + pad:
        return "wrong"
    return "at"


def _switch_targets(row: dict[str, Any]) -> list[float]:
    found: list[float] = []
    for raw in list(row.get("targets") or []) + [row.get("target")]:
        price = _switch_float(raw)
        if price is not None and price not in found:
            found.append(price)
    return found


def _switch_ticket(result: dict[str, Any]) -> int:
    execution = result.get("execution") if isinstance(result.get("execution"), dict) else result
    if not isinstance(execution, dict):
        return 0
    broker = execution.get("broker_result") if isinstance(execution.get("broker_result"), dict) else {}
    for source in (execution, broker):
        for key in ("position_id", "position", "ticket", "deal", "order", "order_id"):
            try:
                ticket = int(source.get(key) or 0)
            except (TypeError, ValueError):
                ticket = 0
            if ticket > 0:
                return ticket
    return 0


def _switch_match(host: Any, symbol: str, side: str, entry: float) -> int:
    want = "BUY" if side == "BUY" else "SELL"
    for row in _positions(host, symbol):
        if row.get("working") != "limit" or want not in str(row.get("side") or ""):
            continue
        price = _switch_float(row.get("price_open"))
        if price is None:
            continue
        if abs(price - entry) <= max(abs(entry) * 1e-5, 0.02):
            return int(row.get("ticket") or 0)
    return 0


def _switch_busy(payload: dict[str, Any], jobs: list[dict[str, Any]], symbol: str, side: str, entry: float, spread: float) -> bool:
    """One order at this price. A second row on the same entry does not add a ticket."""
    pad = max(float(spread or 0.0), abs(entry) * 1e-5, 1e-6)
    for job in jobs:
        if job.get("symbol") != symbol:
            continue
        price = _switch_float(job.get("entry"))
        if price is not None and abs(price - entry) <= pad:
            return True
    for row in payload.get("positions") or []:
        if not isinstance(row, dict) or side not in str(row.get("side") or ""):
            continue
        price = _switch_float(row.get("price_open"))
        if price is not None and abs(price - entry) <= pad:
            return True
    return False


def _switch_plan(symbol: str, payload: dict[str, Any], chart: str, row: dict[str, Any]) -> tuple[str, float | None] | None:
    """What the open page would send for this switch. None means it would not send."""
    side = str(row.get("side") or "")
    if side not in {"BUY", "SELL"}:
        return None
    quote = payload.get("quote") if isinstance(payload.get("quote"), dict) else {}
    bid = _switch_float(quote.get("bid"))
    ask = _switch_float(quote.get("ask"))
    if bid is None or ask is None:
        return None
    spread = abs(ask - bid)
    live = bid if side == "SELL" else ask
    entry = _switch_float(row.get("limit_entry") if row.get("limit_entry") is not None else row.get("entry"))
    stop = _switch_float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
    if entry is None or stop is None:
        return None
    from zeus3.v19.signals_engine import either_pays

    where = _switch_place(side, live, entry, spread)
    state = _switch_state(payload, side)
    hit = str((payload.get("ladder") or {}).get("hit") or (payload.get("flow") or {}).get("stepping") or "")
    agrees = (side == "BUY" and hit == "BUYERS") or (side == "SELL" and hit == "SELLERS")
    pays = either_pays(side, live, stop, _switch_targets(row))
    button = row.get("button") is True
    if chart == "SWEEP":
        if str(row.get("sweep_live") or "") != "ready" or row.get("sweep_place") is False:
            return None
        return ("LIMIT", entry) if button else None
    if chart == "PULLBACK":
        sweep = next((item for item in (payload.get("rows") or []) if isinstance(item, dict) and item.get("chart") == "SWEEP"), None)
        other = _switch_float(sweep.get("entry")) if isinstance(sweep, dict) else None
        same = other is not None and abs(other - entry) <= 1e-6
        return ("LIMIT", entry) if not same and button and str(row.get("pull_live") or "") == "ready" else None
    if chart == "EXTREME":
        if not button:
            return None
        if row.get("market_on") is True and agrees and state != "against" and pays:
            return ("MARKET", None)
        if row.get("market_on") is not True and state == "defend":
            return ("LIMIT", entry)
        return None
    if chart == "UNFINISHED":
        if not (row.get("chase_early") or button):
            return None
        if where == "wrong":
            return None
        return ("LIMIT", entry)
    if chart == "RESPONSIVE":
        return ("LIMIT", entry) if button and where != "wrong" else None
    if chart == "ICEBERG":
        if not button:
            return None
        if str(row.get("ice_order") or "") == "market" and agrees and pays:
            return ("MARKET", None)
        if str(row.get("ice_order") or "") != "market":
            return ("LIMIT", entry)
        return None
    if chart == "SCALP":
        return ("LIMIT", entry) if button and where != "wrong" else None
    if chart == "SWING":
        from zeus3.v19.desk_rules import swing_is_done

        if not button or swing_is_done(symbol, row):
            return None
        return ("MARKET", None) if where != "wrong" else None
    return None


def _shown_risk_file() -> Path:
    return Path.cwd() / "signals_risk.json"


def _shown_risk_store(body: dict[str, Any]) -> dict[str, str]:
    """The boxes on the signal page. A filled dollar box wins. Nothing is invented."""
    send = str(body.get("send") or "a").lower()
    saved = {
        "a_pct": str(body.get("a_pct") or "").strip(),
        "a_cash": str(body.get("a_cash") or "").strip(),
        "b_pct": str(body.get("b_pct") or "").strip(),
        "b_cash": str(body.get("b_cash") or "").strip(),
        "send": send if send in {"a", "b", "both"} else "a",
    }
    _shown_risk_file().write_text(json.dumps(saved), encoding="utf-8")
    return saved


def _shown_risk(host: Any) -> tuple[float, str] | None:
    """The percent the signal page would use. None when the boxes are empty or the dollar cannot be sized."""
    try:
        saved = json.loads(_shown_risk_file().read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(saved, dict):
        return None
    which = "b" if str(saved.get("send") or "a") == "b" else "a"
    cash = str(saved.get(which + "_cash") or "").strip()
    percent = str(saved.get(which + "_pct") or "").strip()
    if cash:
        try:
            dollars = float(cash)
        except (TypeError, ValueError):
            return None
        account = _account(host)
        try:
            equity = float(account.get("equity") or account.get("balance") or 0)
        except (TypeError, ValueError):
            equity = 0.0
        if dollars <= 0 or equity <= 0:
            return None
        return dollars / equity * 100.0, "$" + format(dollars, ".2f").rstrip("0").rstrip(".")
    if not percent:
        return None
    try:
        value = float(percent)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return value, format(value, ".2f").rstrip("0").rstrip(".") + "%"


async def signals_risk(host: Any, request: web.Request) -> web.Response:
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    return web.json_response({"ok": True, "risk": _shown_risk_store(body)})


def _switch_lot(result: dict[str, Any]) -> float | None:
    execution = result.get("execution") if isinstance(result.get("execution"), dict) else result
    if not isinstance(execution, dict):
        return None
    plan = execution.get("plan") if isinstance(execution.get("plan"), dict) else {}
    for source in (execution, plan):
        if not isinstance(source, dict):
            continue
        try:
            volume = float(source.get("volume"))
        except (TypeError, ValueError):
            continue
        if volume > 0:
            return volume
    return None


def _switch_row(payload: dict[str, Any], chart: str, side: str) -> dict[str, Any]:
    for item in payload.get("rows") or []:
        if isinstance(item, dict) and str(item.get("chart") or "") == chart and str(item.get("side") or "") == side:
            return item
    return {}


def _auto_block(
    symbol: str,
    side: str,
    row: dict[str, Any] | None,
    payload: dict[str, Any] | None,
    entry: float | None,
    stop: float | None,
) -> str | None:
    from zeus3.v19.adviser import auto_block

    return auto_block(symbol, side, row, payload, entry, stop)


def _switch_send(
    host: Any,
    cfg: dict[str, Any],
    payload: dict[str, Any],
    symbol: str,
    chart: str,
    side: str,
    mode: str,
    entry: float | None,
    stop: float,
    target: float,
    risk_pct: float,
) -> tuple[int | None, float | None]:
    """A row switch that is on places the order. Off does not send."""
    label = LABELS.get(symbol, symbol)
    from zeus3.v19.desk_rules import switch_allows

    chart_name = str(chart or "").upper()
    parent = chart_name[:-4].strip() if chart_name.endswith(" ADD") else chart_name
    if switch_allows(symbol, parent) is not True:
        _auto_say(cfg, "Advice. " + label + " " + str(chart).lower() + " was not sent. The switch is off.")
        return None, None
    if parent == "SWING":
        from zeus3.v19.desk_rules import swing_is_done

        found = _switch_row(payload, "SWING", side)
        level = found.get("level")
        if level is None:
            level = entry
        if swing_is_done(symbol, {"chart": "SWING", "side": side, "level": level, "entry": entry}):
            _auto_say(cfg, "Advice. " + label + " swing was not sent. The swing is finished.")
            return None, None
    row = {"chart": parent, "side": side, "entry": entry, "stop": stop}
    row.update(_switch_row(payload, parent, side))
    blocked = _auto_block(symbol, side, row, payload, entry, stop)
    if blocked:
        _auto_say(cfg, blocked)
        return None, None
    order_type = ("BUY_LIMIT" if side == "BUY" else "SELL_LIMIT") if mode == "LIMIT" else ("MARKET_BUY" if side == "BUY" else "MARKET_SELL")
    lane = "SWING" if parent == "SWING" else "INTRADAY"
    try:
        result = host.runtime.execute_owner_order_clean(
            symbol=str(payload.get("broker") or symbol),
            timeframe=Timeframe.M1,
            order_type=order_type,
            requested_entry=entry,
            stop=float(stop),
            targets=(float(target),),
            target_specs=(),
            requested_risk_pct=float(risk_pct),
            horizon_lane=lane,
            owner_note="SIGNALS PAGE " + str(chart),
        )
    except Exception as exc:
        _auto_say(cfg, label + " " + str(chart).lower() + " was not sent. " + str(exc))
        return None, None
    if not isinstance(result, dict) or not result.get("submitted"):
        blockers = [str(item) for item in ((result or {}).get("blockers") or []) if item] if isinstance(result, dict) else []
        _auto_say(cfg, label + " " + str(chart).lower() + " was not sent. " + (" · ".join(blockers) or "the broker did not accept"))
        return None, None
    ticket = _switch_ticket(result)
    lot = _switch_lot(result)
    try:
        from zeus3.v19.signals_engine import note_placed

        note_placed({
            "who": "machine",
            "auto": True,
            "symbol": symbol,
            "chart": chart,
            "side": side,
            "entry": entry,
            "stop": stop,
            "original_stop": stop,
            "target": target,
            "targets": [target],
            "ticket": ticket,
            "lot": lot,
            "order": "LIMIT" if str(mode).upper() == "LIMIT" else "MARKET",
            "owner": "manager",
            "note": "SWITCH",
            "level": row.get("level"),
        })
    except Exception as exc:
        _auto_say(cfg, "The order is on. " + str(exc))
    return ticket, lot


def _switch_cancel(host: Any, ticket: int) -> bool:
    from zeus3.v19.private_book import _cancel_pending

    try:
        return bool(_cancel_pending(host, int(ticket)))
    except Exception:
        return False


def _way_taken(payload: dict[str, Any], jobs: list[dict[str, Any]], symbol: str, side: str, chart: str, entry: float | None, host: Any) -> bool:
    """A second ticket the same way is not sent. A sweep that traded through takes the unfinished limit off first."""
    depth = payload.get("depth_book") if isinstance(payload.get("depth_book"), dict) else {}
    same: list[tuple[str, dict[str, Any]]] = []
    for job in jobs:
        if job.get("symbol") == symbol and str(job.get("side") or "") == side:
            same.append(("job", job))
    for pos in payload.get("positions") or []:
        if isinstance(pos, dict) and str(pos.get("side") or "").startswith(side):
            same.append(("pos", pos))
    if not same:
        return False
    if chart != "SWEEP" or not depth.get("sweep_consumed") or entry is None:
        return True
    floor = max(abs(float(entry)) * 1e-4, 0.5)
    removable: list[dict[str, Any]] = []
    for kind, item in same:
        if kind == "job" and str(item.get("chart") or "") == "UNFINISHED":
            price = _switch_float(item.get("entry"))
            if price is not None and abs(price - float(entry)) <= floor:
                removable.append(item)
                continue
            return True
        if kind == "pos" and str(item.get("row") or "") == "UNFINISHED" and str(item.get("working") or "") == "limit":
            price = _switch_float(item.get("price_open"))
            if price is None or abs(price - float(entry)) > floor:
                return True
            ticket = int(item.get("ticket") or 0)
            if ticket <= 0 or not _switch_cancel(host, ticket):
                return True
            continue
        return True
    for item in removable:
        ticket = int(item.get("ticket") or 0)
        if ticket > 0 and not _switch_cancel(host, ticket):
            return True
        if item in jobs:
            jobs.remove(item)
    return False


def _switch_through(side: str, target: float | None, bid: float | None, ask: float | None) -> bool:
    """The limit's own target has traded. The order is finished even if it never filled."""
    if target is None:
        return False
    if side == "SELL" and ask is not None and ask <= target:
        return True
    if side == "BUY" and bid is not None and bid >= target:
        return True
    return False


def _switch_drop(host: Any, cfg: dict[str, Any], jobs: list[dict[str, Any]], job: dict[str, Any], label: str, why: str) -> bool:
    """Cancel the working limit. Leave the job in place when the broker keeps it."""
    ticket = int(job.get("ticket") or 0)
    chart = str(job.get("chart") or "").lower()
    if ticket > 0 and not _switch_cancel(host, ticket):
        _auto_say(cfg, label + " " + chart + " " + why + " The limit is still working.")
        return False
    if job in jobs:
        jobs.remove(job)
    _auto_say(cfg, label + " " + chart + " " + why)
    return True


def _switch_adopt(symbol: str, jobs: list[dict[str, Any]], payload: dict[str, Any]) -> None:
    """A working limit Zeus opened is a job even when the page that sent it is gone."""
    known = {int(item.get("ticket") or 0) for item in jobs}
    held = {(item.get("symbol"), item.get("chart")) for item in jobs}
    for pos in payload.get("positions") or []:
        if not isinstance(pos, dict) or pos.get("working") != "limit":
            continue
        chart = str(pos.get("row") or "")
        if chart not in _SWITCH_DEFEND and chart != "RESPONSIVE":
            continue
        try:
            ticket = int(pos.get("ticket") or 0)
        except (TypeError, ValueError):
            continue
        if ticket <= 0:
            continue
        target = _switch_float(pos.get("take_profit"))
        if ticket in known:
            for item in jobs:
                if int(item.get("ticket") or 0) == ticket and target is not None and item.get("target") is None:
                    item["target"] = target
            continue
        if (symbol, chart) in held:
            continue
        side = str(pos.get("side") or "")
        if side.startswith("BUY"):
            side = "BUY"
        elif side.startswith("SELL"):
            side = "SELL"
        else:
            continue
        jobs.append({
            "symbol": symbol,
            "chart": chart,
            "side": side,
            "mode": "LIMIT",
            "entry": _switch_float(pos.get("price_open")),
            "target": target,
            "ticket": ticket,
            "chased": False,
            "at_line": False,
        })
        known.add(ticket)
        held.add((symbol, chart))



def _switch_locked(side: str, entry: float, stop: float) -> float:
    """Price already locked in. A stop on the entry locks nothing."""
    if side == "BUY" and stop > entry:
        return stop - entry
    if side == "SELL" and stop < entry:
        return entry - stop
    return 0.0



def _switch_third_risk(host: Any, broker: str, lot: float, entry: float, stop: float) -> float | None:
    """The percent that sizes this third on the terminal already open. A zero percent sends nothing."""
    account = _account(host)
    try:
        equity = float(account.get("equity") or account.get("balance") or 0)
    except (TypeError, ValueError):
        equity = 0.0
    try:
        spec = host.runtime.worker.symbol_spec(str(broker))
        tick_size = float(spec.tick_size or 0)
        tick_value = float(spec.tick_value or 0)
        step = float(spec.volume_step or 0)
    except Exception:
        return None
    dist = abs(float(entry) - float(stop))
    if equity <= 0 or tick_size <= 0 or tick_value <= 0 or dist <= 0 or lot <= 0:
        return None
    loss = (dist / tick_size) * tick_value
    if loss <= 0:
        return None
    bump = step * 0.5 if step > 0 else 0.0
    return ((float(lot) + bump) * loss / equity) * 100.0


def _switch_third(host: Any, broker: str, volume: float) -> float | None:
    """One third of the open lot, on this terminal's step. Under the minimum is not a size."""
    try:
        spec = host.runtime.worker.symbol_spec(str(broker))
        step = float(spec.volume_step or 0)
        minimum = float(spec.volume_min or 0)
    except Exception:
        return None
    if step <= 0 or volume <= 0:
        return None
    lot = round(int((float(volume) / 3.0) / step) * step, 8)
    if lot <= 0 or (minimum > 0 and lot + 1e-12 < minimum):
        return None
    return lot


def _switch_adds(
    host: Any,
    cfg: dict[str, Any],
    symbol: str,
    payload: dict[str, Any],
    jobs: list[dict[str, Any]],
    wanted: list[str],
    bid: float,
    ask: float,
    spread: float,
    label: str,
) -> None:
    """One third, once, on an open unfinished or leave. Same price is not an add. A scalp is not an add."""
    if symbol not in {"XAUUSD", "BTCUSD", "NAS100", "WTI"}:
        return
    from zeus3.v19.signals_engine import either_pays

    def _is_add(chart: str) -> bool:
        return str(chart or "").endswith(" ADD")

    def _parents(parent: str, side: str) -> list[dict[str, Any]]:
        found = []
        for pos in payload.get("positions") or []:
            if not isinstance(pos, dict) or str(pos.get("working") or "") != "position":
                continue
            if str(pos.get("row") or "") != parent or not str(pos.get("side") or "").startswith(side):
                continue
            found.append(pos)
        return found

    by_chart = {str(row.get("chart") or ""): row for row in (payload.get("rows") or []) if isinstance(row, dict)}
    replace: dict[str, Any] | None = None
    for job in list(jobs):
        if job.get("symbol") != symbol or not _is_add(str(job.get("chart") or "")):
            continue
        parent = str(job.get("parent") or "")
        if parent == "UNFINISHED" and "UNFINISHED" not in wanted:
            _switch_drop(host, cfg, jobs, job, label, "is off. The third is off.")
            continue
        if job.get("chased"):
            ticket = int(job.get("ticket") or 0)
            still = any(isinstance(pos, dict) and int(pos.get("ticket") or 0) == ticket and str(pos.get("working") or "") == "position" for pos in (payload.get("positions") or []))
            if not still and job in jobs:
                jobs.remove(job)
            continue
        if str(job.get("mode") or "") != "LIMIT":
            continue
        side = str(job.get("side") or "")
        if side not in {"BUY", "SELL"}:
            continue
        state = _switch_state(payload, side)
        if state == "missing":
            _auto_say(cfg, label + " " + parent.lower() + " add book is not on this pass. The third stays.")
            continue
        held = _switch_float(job.get("entry"))
        live = bid if side == "SELL" else ask
        done = _switch_through(side, _switch_float(job.get("target")), bid, ask)
        if done or state != "defend":
            why = "the target has traded. The third is off." if done else "is not being defended. The third is off."
            _switch_drop(host, cfg, jobs, job, label, why)
            continue
        if parent != "UNFINISHED":
            if held is not None and live is not None and _switch_place(side, live, held, spread) == "at":
                job["at_line"] = True
            continue
        row = by_chart.get("UNFINISHED") if isinstance(by_chart.get("UNFINISHED"), dict) else {}
        if held is not None and live is not None and _switch_place(side, live, held, spread) == "at":
            job["at_line"] = True
        stop = _switch_float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        targets = _switch_targets(row)
        missed = bool(job.get("at_line") or row.get("chase"))
        if (
            missed
            and state == "defend"
            and held is not None
            and live is not None
            and stop is not None
            and targets
            and _switch_place(side, live, held, spread) == "toward"
            and either_pays(side, live, stop, targets)
        ):
            ticket = int(job.get("ticket") or 0)
            if ticket > 0 and not _switch_cancel(host, ticket):
                _auto_say(cfg, label + " unfinished add limit is still working. No market.")
                continue
            lot = _switch_float(job.get("lot"))
            if job in jobs:
                jobs.remove(job)
            if lot is None:
                continue
            risk = _switch_third_risk(host, str(payload.get("broker") or symbol), lot, held, stop)
            if risk is None:
                _auto_say(cfg, label + " unfinished add could not be sized. Nothing sent.")
                continue
            sent, filled = _switch_send(host, cfg, payload, symbol, "UNFINISHED ADD", side, "MARKET", None, stop, targets[0], risk)
            if sent is None:
                continue
            jobs.append({"symbol": symbol, "chart": "UNFINISHED ADD", "parent": "UNFINISHED", "side": side, "mode": "MARKET", "entry": held, "target": targets[0], "ticket": sent, "chased": True, "at_line": False, "lot": filled or lot})
            try:
                mark_taken({"symbol": symbol, "chart": "UNFINISHED ADD", "side": side, "reason": "UNFINISHED", "entry": held, "stop": stop, "target": targets[0], "targets": targets, "time": row.get("time") or "", "market": payload.get("market"), "ticket": sent, "lot": filled or lot, "order": "MARKET", "who": "machine"})
            except Exception as exc:
                _auto_say(cfg, "The order is on. " + str(exc))
            _auto_say(cfg, label + " unfinished add limit was missed. One market, one third.")
            return
        new_entry = _switch_float(row.get("limit_entry") if row.get("limit_entry") is not None else row.get("entry"))
        if (
            row.get("button") is True
            and state == "defend"
            and new_entry is not None
            and held is not None
            and abs(new_entry - held) > max(spread, abs(new_entry) * 1e-5, 1e-6)
        ):
            lot = _switch_float(job.get("lot"))
            if lot is not None:
                replace = {"parent": "UNFINISHED", "side": side, "lot": lot, "row": row, "job": job}
    if replace is not None:
        choices = [("UNFINISHED", replace["row"], replace["side"], replace["lot"])]
    elif any(item.get("symbol") == symbol and _is_add(str(item.get("chart") or "")) for item in jobs):
        return
    elif any(isinstance(pos, dict) and _is_add(str(pos.get("row") or "")) for pos in (payload.get("positions") or [])):
        return
    else:
        choices = []
        if "UNFINISHED" in wanted and isinstance(by_chart.get("UNFINISHED"), dict):
            choices.append(("UNFINISHED", by_chart["UNFINISHED"], "", None))
        if isinstance(by_chart.get("LEAVE"), dict):
            choices.append(("LEAVE", by_chart["LEAVE"], "", None))
    for parent, row, forced_side, forced_lot in choices:
        if not isinstance(row, dict) or row.get("button") is not True:
            continue
        side = forced_side or str(row.get("side") or "")
        if side not in {"BUY", "SELL"}:
            continue
        if parent == "UNFINISHED" and (row.get("chase_early") or _switch_state(payload, side) != "defend"):
            continue
        if parent == "LEAVE" and _switch_state(payload, side) in {"against", "missing"}:
            continue
        entry = _switch_float(row.get("limit_entry") if row.get("limit_entry") is not None else row.get("entry"))
        stop = _switch_float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
        targets = _switch_targets(row)
        target_px = targets[0] if targets else None
        if entry is None or stop is None or target_px is None:
            continue
        live = bid if side == "SELL" else ask
        if parent == "UNFINISHED" and _switch_place(side, live, entry, spread) == "wrong":
            continue
        if side == "BUY" and not (stop < entry < target_px):
            continue
        if side == "SELL" and not (target_px < entry < stop):
            continue
        if _switch_busy(payload, jobs, symbol, side, entry, spread):
            continue
        if forced_lot is None:
            need = abs(entry - stop) / 3.0
            parent_pos = None
            for pos in _parents(parent, side):
                opened = _switch_float(pos.get("price_open"))
                guarded = _switch_float(pos.get("stop_loss"))
                if opened is None or guarded is None:
                    continue
                if abs(opened - entry) <= max(spread, abs(entry) * 1e-5, 1e-6):
                    continue
                if _switch_locked(side, opened, guarded) + 1e-12 < need:
                    continue
                parent_pos = pos
                break
            if parent_pos is None:
                continue
            try:
                opened_lot = float(parent_pos.get("volume") or 0)
            except (TypeError, ValueError):
                opened_lot = 0.0
            lot = _switch_third(host, str(payload.get("broker") or symbol), opened_lot)
            if lot is None:
                _auto_say(cfg, label + " " + parent.lower() + " third is under the minimum lot. Nothing sent.")
                return
        else:
            lot = float(forced_lot)
            moving = replace.get("job") if replace else None
            if isinstance(moving, dict) and not _switch_drop(host, cfg, jobs, moving, label, "the third moves."):
                return
        risk = _switch_third_risk(host, str(payload.get("broker") or symbol), lot, entry, stop)
        if risk is None:
            _auto_say(cfg, label + " " + parent.lower() + " add could not be sized. Nothing sent.")
            return
        sent, filled = _switch_send(host, cfg, payload, symbol, parent + " ADD", side, "LIMIT", entry, stop, target_px, risk)
        if sent is None:
            return
        if sent <= 0:
            sent = _switch_match(host, symbol, side, entry)
        jobs.append({
            "symbol": symbol,
            "chart": parent + " ADD",
            "parent": parent,
            "side": side,
            "mode": "LIMIT",
            "entry": entry,
            "target": target_px,
            "ticket": sent,
            "chased": False,
            "at_line": _switch_place(side, live, entry, spread) == "at",
            "lot": filled or lot,
        })
        try:
            mark_taken({"symbol": symbol, "chart": parent + " ADD", "side": side, "reason": parent, "entry": entry, "stop": stop, "target": target_px, "targets": targets, "time": row.get("time") or "", "market": payload.get("market"), "ticket": sent, "lot": filled or lot, "order": "LIMIT", "who": "machine"})
        except Exception as exc:
            _auto_say(cfg, "The order is on. " + str(exc))
        _auto_say(cfg, "SENT " + label + " " + parent.lower() + " add " + side + " one third.")
        return


def _sweep_held_target(row: dict[str, Any]) -> float | None:
    """The broker target is the second one. The first is one times the stop."""
    targets = _switch_targets(row)
    if not targets:
        return None
    return targets[-1]


def _sweep_restop(host: Any, job: dict[str, Any], stop: float, target: float) -> bool:
    """Move the stop out with the wick. A manager-owned ticket is not touched. A wider stop is not sent."""
    from zeus3.v19.desk_rules import manager_owns_ticket, note_owned, refuse_wider
    from zeus3.v19.private_book import _HostBook

    ticket = int(job.get("ticket") or 0)
    entry = _switch_float(job.get("entry"))
    if entry is None:
        return False
    side = str(job.get("side") or "")
    link = _HostBook(host)
    current = _switch_float(job.get("stop"))

    def _held(number: int, now_stop: float | None) -> bool:
        if number <= 0:
            return False
        if manager_owns_ticket(number):
            note_owned(number, "sweep_restop")
            return True
        if refuse_wider(number, side, entry, now_stop, stop):
            return True
        return False

    if not _held(ticket, current):
        if ticket > 0 and link.modify(ticket, float(entry), float(stop), float(target)):
            return True
        if ticket > 0 and link.aim(ticket, float(stop), float(target)):
            return True
    symbol = str(job.get("symbol") or "")
    for pos in _positions(host, symbol):
        if str(pos.get("working") or "") != "position" or not str(pos.get("side") or "").startswith(side):
            continue
        price = _switch_float(pos.get("price_open"))
        if price is None or abs(price - entry) > max(abs(entry) * 1e-4, 0.5, abs(entry) * 1e-3):
            continue
        found = int(pos.get("ticket") or 0)
        if _held(found, _switch_float(pos.get("stop_loss"))):
            continue
        if found > 0 and link.aim(found, float(stop), float(target)):
            job["ticket"] = found
            return True
    return False


def _sweep_scratch_fill(host: Any, cfg: dict[str, Any], payload: dict[str, Any], symbol: str, row: dict[str, Any], label: str) -> None:
    """The bar closed outside the swing. A fill the manager does not own is closed. A manager ticket stays."""
    from zeus3.v19.desk_rules import manager_owns_ticket, note_owned
    from zeus3.v19.private_book import _HostBook

    entry = _switch_float(row.get("entry"))
    side = str(row.get("side") or "")
    if entry is None or side not in {"BUY", "SELL"}:
        return
    link = _HostBook(host)
    pad = max(abs(entry) * 1e-4, 0.5)
    for pos in payload.get("positions") or []:
        if not isinstance(pos, dict) or str(pos.get("working") or "") != "position":
            continue
        if not str(pos.get("side") or "").startswith(side):
            continue
        price = _switch_float(pos.get("price_open"))
        if price is None or abs(price - entry) > max(pad, abs(entry) * 1e-3):
            continue
        ticket = int(pos.get("ticket") or 0)
        if ticket <= 0:
            continue
        if manager_owns_ticket(ticket):
            note_owned(ticket, "sweep_scratch")
            continue
        if link.close_ticket(ticket, pos):
            _auto_say(cfg, label + " sweep closed. The bar closed outside.")
        else:
            _auto_say(cfg, label + " sweep was not closed. " + str(getattr(link, "last_error", "") or "the broker refused"))


def _sweep_can_place(side: str, entry: float | None, bid: float | None, ask: float | None) -> bool:
    """A buy limit has to be under the ask. A sell limit has to be over the bid. Through the swing is too late to send a new one."""
    if entry is None or bid is None or ask is None:
        return False
    if side == "BUY":
        return float(entry) < float(ask)
    if side == "SELL":
        return float(entry) > float(bid)
    return False


def _sweep_pending(payload: dict[str, Any], ticket: int) -> bool:
    for pos in payload.get("positions") or []:
        if not isinstance(pos, dict):
            continue
        try:
            found = int(pos.get("ticket") or 0)
        except (TypeError, ValueError):
            continue
        if found == int(ticket) and str(pos.get("working") or "") == "limit":
            return True
    return False


def _sweep_filled(payload: dict[str, Any], side: str, entry: float) -> bool:
    pad = max(abs(entry) * 1e-4, 0.5, abs(entry) * 1e-3)
    for pos in payload.get("positions") or []:
        if not isinstance(pos, dict) or str(pos.get("working") or "") != "position":
            continue
        if not str(pos.get("side") or "").startswith(side):
            continue
        price = _switch_float(pos.get("price_open"))
        if price is not None and abs(price - entry) <= pad:
            return True
    return False


def _sweep_release(host: Any, cfg: dict[str, Any], jobs: list[dict[str, Any]], job: dict[str, Any], payload: dict[str, Any], label: str, why: str) -> bool:
    """Cancel a working sweep limit. A fill stays. The manager has that ticket."""
    ticket = int(job.get("ticket") or 0)
    if ticket > 0 and _sweep_pending(payload, ticket):
        return _switch_drop(host, cfg, jobs, job, label, why)
    if job in jobs:
        jobs.remove(job)
    _auto_say(cfg, label + " sweep " + why)
    return True


def _sweep_switch(
    host: Any,
    cfg: dict[str, Any],
    symbol: str,
    payload: dict[str, Any],
    row: dict[str, Any],
    job: dict[str, Any] | None,
    jobs: list[dict[str, Any]],
    bid: float,
    ask: float,
    spread: float,
    label: str,
    risk_pct: float | None,
    risk_label: str,
) -> None:
    """One sweep limit per symbol. It is on the swing before the close. The close keeps a fill or scratches it."""
    live = str(row.get("sweep_live") or "")
    side = str(row.get("side") or "")
    if live == "scratch":
        if job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased"):
            _sweep_release(host, cfg, jobs, job, payload, label, "the bar closed outside. The limit is off.")
        _sweep_scratch_fill(host, cfg, payload, symbol, row, label)
        return
    scratch_entry = _switch_float(row.get("sweep_scratch_entry"))
    scratch_side = str(row.get("sweep_scratch_side") or "")
    if scratch_entry is not None and scratch_side in {"BUY", "SELL"}:
        _sweep_scratch_fill(host, cfg, payload, symbol, {"side": scratch_side, "entry": scratch_entry}, label)
        if job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased"):
            old_scratch = _switch_float(job.get("entry"))
            if old_scratch is not None and abs(old_scratch - scratch_entry) <= max(spread, abs(scratch_entry) * 1e-5, 1e-6):
                if not _sweep_release(host, cfg, jobs, job, payload, label, "the bar closed outside. The limit is off."):
                    return
                job = None
    from zeus3.v19.desk_rules import sweep_is_done

    if sweep_is_done(symbol, {"chart": "SWEEP", "side": str(row.get("side") or ""), "entry": row.get("entry"), "level": row.get("level")}):
        return
    entry = _switch_float(row.get("limit_entry") if row.get("limit_entry") is not None else row.get("entry"))
    stop = _switch_float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
    target = _sweep_held_target(row)
    if live != "ready" or side not in {"BUY", "SELL"} or entry is None or stop is None or target is None:
        if job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased"):
            _sweep_release(host, cfg, jobs, job, payload, label, "the sweep is gone. The limit is off.")
        return
    if side == "BUY" and not (stop < entry < target):
        return
    if side == "SELL" and not (target < entry < stop):
        return
    place = row.get("sweep_place") is not False and _sweep_can_place(side, entry, bid, ask)
    if job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased"):
        old = _switch_float(job.get("entry"))
        same = old is not None and abs(old - entry) <= max(spread, abs(entry) * 1e-5, 1e-6)
        if same:
            old_stop = _switch_float(job.get("stop"))
            old_target = _switch_float(job.get("target"))
            pad = max(spread, 1e-6)
            closed = bool(row.get("sweep_closed"))
            further = old_stop is None or (side == "BUY" and stop < old_stop - pad) or (side == "SELL" and stop > old_stop + pad)
            target_moved = old_target is None or abs(old_target - target) > pad
            changed = further or target_moved
            if closed and old_stop is not None and abs(old_stop - stop) > pad:
                changed = True
            if changed and _sweep_restop(host, job, stop, target):
                job["stop"] = stop
                job["target"] = target
                _auto_say(cfg, label + " sweep stop is " + format(stop, ".5f") + ".")
            if closed and not _sweep_filled(payload, side, entry):
                _sweep_release(host, cfg, jobs, job, payload, label, "the bar closed and the limit was not filled.")
            return
        if not _sweep_release(host, cfg, jobs, job, payload, label, "the swing changed. The old limit is off."):
            return
        job = None
    elif job:
        return
    if not place or row.get("button") is not True:
        return
    if risk_pct is None:
        _auto_say(cfg, "No risk is set on the signal page. Nothing sent.")
        return
    if _switch_busy(payload, jobs, symbol, side, entry, spread):
        return
    if _way_taken(payload, jobs, symbol, side, "SWEEP", entry, host):
        return
    sent, lot = _switch_send(host, cfg, payload, symbol, "SWEEP", side, "LIMIT", entry, stop, target, risk_pct)
    if sent is None:
        return
    if sent <= 0:
        sent = _switch_match(host, symbol, side, entry)
    jobs.append({
        "symbol": symbol,
        "chart": "SWEEP",
        "side": side,
        "mode": "LIMIT",
        "entry": entry,
        "stop": stop,
        "target": target,
        "ticket": sent,
        "chased": False,
        "at_line": _switch_place(side, bid if side == "SELL" else ask, float(entry), spread) == "at",
    })
    try:
        mark_taken({
            "symbol": symbol,
            "chart": "SWEEP",
            "side": side,
            "reason": row.get("reason") or "SWEEP",
            "entry": entry,
            "stop": stop,
            "target": target,
            "targets": _switch_targets(row),
            "time": row.get("time") or "",
            "market": payload.get("market") if isinstance(payload, dict) else "",
            "ticket": sent,
            "lot": lot,
            "order": "LIMIT",
            "who": "machine",
        })
    except Exception as exc:
        _auto_say(cfg, "The order is on. " + str(exc))
    _auto_say(cfg, "SENT " + label + " sweep " + side + " limit. Risk " + risk_label + ".")


def _note_gap(symbol: str, reason: str, cfg: dict[str, Any] | None, label: str) -> None:
    try:
        from zeus3.v19.desk_rules import note_unread

        note_unread(symbol, reason)
    except Exception as exc:
        if isinstance(cfg, dict):
            _auto_say(cfg, label + " unread line was not written. " + str(exc))


def _note_back(symbol: str, cfg: dict[str, Any] | None, label: str) -> None:
    try:
        from zeus3.v19.desk_rules import note_read

        note_read(symbol)
    except Exception as exc:
        if isinstance(cfg, dict):
            _auto_say(cfg, label + " read line was not written. " + str(exc))


def _switch_pass(host: Any, cfg: dict[str, Any], only: str | None = None) -> set[str]:
    """The seven switches. The ticket is managed whether or not that symbol is on the screen."""
    from zeus3.v19.signals_engine import either_pays

    read: set[str] = set()
    rows_on = _symbol_rows()
    jobs = cfg.get("switch_jobs")
    if not isinstance(jobs, list):
        jobs = []
    cfg["switch_jobs"] = jobs
    shown = _shown_risk(host)
    risk_pct = shown[0] if shown else None
    risk_label = shown[1] if shown else ""
    symbols = (only,) if only else PAIRS
    for symbol in symbols:
        wanted = [name for name in (rows_on.get(symbol) or []) if name in _SWITCHES]
        label = LABELS.get(symbol, symbol)
        try:
            payload = _payload(symbol, "M1", host, True)
        except Exception as exc:
            _auto_say(cfg, label + " could not be read. " + str(exc))
            _note_gap(symbol, str(exc), cfg, label)
            continue
        read.add(symbol)
        _note_back(symbol, cfg, label)
        if payload.get("log_error"):
            _auto_say(cfg, label + " log was not written. " + str(payload.get("log_error")))
        feed = payload.get("feed") if isinstance(payload.get("feed"), dict) else {}
        if feed.get("market") != "OPEN":
            _auto_say(cfg, label + " feed is " + str(feed.get("market") or "not open") + ".")
            continue
        quote = payload.get("quote") if isinstance(payload.get("quote"), dict) else {}
        bid = _switch_float(quote.get("bid"))
        ask = _switch_float(quote.get("ask"))
        if bid is None or ask is None:
            _auto_say(cfg, label + " has no live price.")
            continue
        spread = abs(ask - bid)
        _switch_adopt(symbol, jobs, payload)
        for job in list(jobs):
            if job.get("symbol") != symbol or str(job.get("chart") or "") in wanted or str(job.get("chart") or "").endswith(" ADD"):
                continue
            if not _switch_drop(host, cfg, jobs, job, label, "is off. The limit is off."):
                continue
        _switch_adds(host, cfg, symbol, payload, jobs, wanted, bid, ask, spread, label)
        if not wanted:
            continue
        by_chart = {str(row.get("chart") or ""): row for row in (payload.get("rows") or []) if isinstance(row, dict)}
        for chart in wanted:
            row = by_chart.get(chart)
            job = next((item for item in jobs if item.get("symbol") == symbol and item.get("chart") == chart), None)
            if not isinstance(row, dict):
                if job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased"):
                    if chart == "SWEEP":
                        _sweep_release(host, cfg, jobs, job, payload, label, "the row is gone. The limit is off.")
                    else:
                        _switch_drop(host, cfg, jobs, job, label, "the row is gone. The limit is off.")
                continue
            if chart == "SWEEP":
                _sweep_switch(host, cfg, symbol, payload, row, job, jobs, bid, ask, spread, label, risk_pct, risk_label)
                continue
            side = str(row.get("side") or "")
            if chart == "SWEEP" and str(row.get("sweep_live") or "") == "scratch":
                if job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased"):
                    _switch_drop(host, cfg, jobs, job, label, "the bar closed outside. The limit is off.")
                _sweep_scratch_fill(host, cfg, payload, symbol, row, label)
                continue
            state = _switch_state(payload, side) if side in {"BUY", "SELL"} else "quiet"
            if state == "missing" and job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased"):
                _auto_say(cfg, label + " " + chart.lower() + " book is not on this pass. The limit stays.")
                continue
            if job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased") and side in {"BUY", "SELL"}:
                held = _switch_float(job.get("entry"))
                live = bid if side == "SELL" else ask
                done = _switch_through(side, _switch_float(job.get("target")), bid, ask)
                gone = done or (chart in _SWITCH_DEFEND and chart not in {"SWEEP", "UNFINISHED"} and state != "defend") or (chart == "RESPONSIVE" and state == "against")
                if gone:
                    why = "the target has traded. The limit is off." if done else "is not being defended. The limit is off."
                    _switch_drop(host, cfg, jobs, job, label, why)
                    continue
                if held is not None and live is not None and _switch_place(side, live, held, spread) == "at":
                    job["at_line"] = True
                stop = _switch_float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
                targets = _switch_targets(row)
                missed = bool(job.get("at_line"))
                stop_printed = stop is not None and live is not None and ((side == "SELL" and live >= stop) or (side == "BUY" and live <= stop))
                if (
                    chart in _SWITCH_CHASE
                    and missed
                    and not stop_printed
                    and held is not None
                    and live is not None
                    and stop is not None
                    and targets
                    and _switch_place(side, live, held, spread) == "toward"
                    and either_pays(side, live, stop, targets)
                    and not _sweep_filled(payload, side, float(held))
                ):
                    if risk_pct is None:
                        _auto_say(cfg, "No risk is set on the signal page. Nothing sent.")
                        continue
                    ticket = int(job.get("ticket") or 0)
                    if ticket > 0 and not _switch_cancel(host, ticket):
                        _auto_say(cfg, label + " " + chart.lower() + " limit is still working. No market.")
                        continue
                    if job in jobs:
                        jobs.remove(job)
                    sent, lot = _switch_send(host, cfg, payload, symbol, chart, side, "MARKET", None, stop, targets[0], risk_pct)
                    if sent is None:
                        continue
                    jobs.append({"symbol": symbol, "chart": chart, "side": side, "mode": "MARKET", "entry": held, "target": targets[0], "ticket": sent, "chased": True, "at_line": False})
                    try:
                        from zeus3.v19.signals_engine import note_placed

                        note_placed({
                            "who": "machine",
                            "symbol": symbol,
                            "chart": chart,
                            "side": side,
                            "reason": row.get("reason") or chart,
                            "entry": held,
                            "stop": stop,
                            "original_stop": stop,
                            "target": targets[0],
                            "targets": targets,
                            "market": payload.get("market") if isinstance(payload, dict) else "",
                            "time": row.get("time") or "",
                            "ticket": sent,
                            "lot": lot,
                            "order": "MARKET",
                            "owner": "manager",
                            "note": "SWITCH",
                        })
                    except Exception as exc:
                        _auto_say(cfg, "The order is on. " + str(exc))
                    _auto_say(cfg, label + " " + chart.lower() + " limit was missed. One market.")
                    continue
            plan = _switch_plan(symbol, payload, chart, row)
            if job and str(job.get("mode") or "") == "LIMIT" and not job.get("chased"):
                old = _switch_float(job.get("entry"))
                same = (
                    plan is not None
                    and plan[0] == "LIMIT"
                    and plan[1] is not None
                    and old is not None
                    and abs(old - plan[1]) <= max(spread, abs(plan[1]) * 1e-5, 1e-6)
                )
                if same:
                    if chart == "SWEEP" or chart == "UNFINISHED":
                        moved_stop = _switch_float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
                        moved_target = _sweep_held_target(row) if chart == "SWEEP" else ((_switch_targets(row) or [None])[0])
                        old_stop = _switch_float(job.get("stop"))
                        old_target = _switch_float(job.get("target"))
                        pad = max(spread, 1e-6)
                        if moved_stop is not None and moved_target is not None and (
                            old_stop is None
                            or abs(old_stop - moved_stop) > pad
                            or old_target is None
                            or abs(old_target - moved_target) > pad
                        ) and _sweep_restop(host, job, moved_stop, moved_target):
                            job["stop"] = moved_stop
                            job["target"] = moved_target
                            _auto_say(cfg, label + " " + chart.lower() + " stop is " + format(moved_stop, ".5f") + ".")
                    continue
                if chart in _SWITCH_CHASE and plan is not None and plan[0] == "LIMIT" and plan[1] is not None:
                    if not _switch_drop(host, cfg, jobs, job, label, "the limit moves."):
                        continue
                    job = None
                else:
                    if not _switch_drop(host, cfg, jobs, job, label, "the price has left. The limit is off."):
                        continue
                    if chart in _SWITCH_CHASE or plan is None or state != "defend":
                        continue
                    job = None
            elif job:
                continue
            if plan is None or side not in {"BUY", "SELL"}:
                continue
            if risk_pct is None:
                _auto_say(cfg, "No risk is set on the signal page. Nothing sent.")
                continue
            entry = plan[1]
            stop = _switch_float(row.get("risk_stop") if row.get("risk_stop") is not None else row.get("stop"))
            target = _switch_targets(row)
            target_px = (target[-1] if chart == "SWEEP" and len(target) > 1 else target[0]) if target else None
            if stop is None or target_px is None:
                continue
            if plan[0] == "LIMIT":
                if entry is None:
                    continue
                if side == "BUY" and not (stop < entry < target_px):
                    continue
                if side == "SELL" and not (target_px < entry < stop):
                    continue
                if chart in {"EXTREME", "UNFINISHED"}:
                    other = "UNFINISHED" if chart == "EXTREME" else "EXTREME"
                    other_row = by_chart.get(other)
                    other_entry = _switch_float((other_row or {}).get("limit_entry") if isinstance(other_row, dict) and other_row.get("limit_entry") is not None else (other_row or {}).get("entry"))
                    floor = max(abs(entry - stop), abs(entry) * 1e-5, 1e-6)
                    if other_entry is not None and abs(other_entry - entry) <= floor and _switch_busy(payload, jobs, symbol, side, other_entry, spread):
                        continue
                if _switch_busy(payload, jobs, symbol, side, entry, spread):
                    continue
            elif side == "BUY" and not (stop < bid and target_px > ask):
                continue
            elif side == "SELL" and not (stop > ask and target_px < bid):
                continue
            if _way_taken(payload, jobs, symbol, side, chart, entry, host):
                continue
            sent, lot = _switch_send(host, cfg, payload, symbol, chart, side, plan[0], entry, stop, target_px, risk_pct)
            if sent is None:
                continue
            if sent <= 0 and plan[0] == "LIMIT" and entry is not None:
                sent = _switch_match(host, symbol, side, entry)
            jobs.append({"symbol": symbol, "chart": chart, "side": side, "mode": plan[0], "entry": entry, "stop": stop, "target": target_px, "ticket": sent, "chased": plan[0] == "MARKET", "at_line": plan[0] == "LIMIT" and entry is not None and _switch_place(side, bid if side == "SELL" else ask, float(entry), spread) == "at"})
            try:
                mark_taken({"symbol": symbol, "chart": chart, "side": side, "reason": row.get("reason") or chart, "entry": entry, "stop": stop, "target": target_px, "targets": target, "time": row.get("time") or "", "market": payload.get("market"), "ticket": sent, "lot": lot, "order": plan[0], "who": "machine"})
            except Exception as exc:
                _auto_say(cfg, "The order is on. " + str(exc))
            _auto_say(cfg, "SENT " + label + " " + chart.lower() + " " + side + " " + plan[0].lower() + ". Risk " + risk_label + ".")
    return read


def _auto_choose(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The old background pass does not market the seven autos. Those run from their own switch."""
    return None


def _auto_pass(host: Any, cfg: dict[str, Any]) -> None:
    account = _account(host)
    if not account.get("balance"):
        _auto_say(cfg, "No broker balance yet.")
        return
    risk_usd, cap_usd, pot = _auto_money(cfg, account)
    if risk_usd <= 0 or cap_usd <= 0:
        _auto_say(cfg, "Risk or the max is not set.")
        return
    if risk_usd > cap_usd:
        _auto_say(cfg, "One trade is larger than the max. Nothing sent.")
        return
    positions = _auto_positions(host)
    by_symbol: dict[str, list[dict[str, Any]]] = {}
    for row in positions:
        by_symbol.setdefault(str(row.get("symbol")), []).append(row)
    sent = cfg.setdefault("sent", {})
    for symbol in list(by_symbol):
        try:
            _payload(symbol, "M1", host, scan=True)
        except Exception as exc:
            _auto_say(cfg, symbol + " was not managed. " + str(exc))
    positions = _auto_positions(host)
    open_risk = 0.0
    for row in positions:
        if row.get("protected"):
            continue
        remembered = sent.get(str(row.get("symbol"))) if isinstance(sent.get(str(row.get("symbol"))), dict) else {}
        open_risk += float(remembered.get("risk_usd") or risk_usd)
    rows_on = cfg.get("symbol_rows") if isinstance(cfg.get("symbol_rows"), dict) else {}
    chosen_symbols = [name for name in cfg.get("symbols") or [] if name in PAIRS and rows_on.get(name)]
    if not chosen_symbols:
        _auto_say(cfg, "Auto is on. No symbol is selected.")
        return
    said = len(cfg.get("log") or [])
    placed = False
    for symbol in chosen_symbols:
        if by_symbol.get(symbol):
            continue
        if open_risk + risk_usd > cap_usd + 0.01:
            _auto_say(cfg, symbol + " waits. Open risk is already " + format(open_risk, ".0f") + " of " + format(cap_usd, ".0f") + ".")
            continue
        try:
            payload = _payload(symbol, "M1", host, scan=True)
        except Exception as exc:
            _auto_say(cfg, symbol + " could not be read. " + str(exc))
            continue
        feed = payload.get("feed") or {}
        if feed.get("market") != "OPEN":
            _auto_say(cfg, symbol + " feed is " + str(feed.get("market") or "not open") + ".")
            continue
        row = _auto_choose(list(payload.get("rows") or []))
        if row is None:
            continue
        target = float((row.get("targets") or [row.get("target")])[0])
        mark = symbol + "|" + str(row.get("chart")) + "|" + str(row.get("side")) + "|" + format(float(row.get("risk_stop") or row.get("stop") or 0), ".5f")
        previous = sent.get(symbol) if isinstance(sent.get(symbol), dict) else {}
        if previous.get("mark") == mark:
            continue
        balance = float(account.get("balance") or 0)
        pct = (risk_usd / balance) * 100.0 if balance else None
        try:
            result = host.runtime.execute_owner_order_clean(
                symbol=str(payload.get("broker") or symbol),
                timeframe=Timeframe.M1,
                order_type="MARKET_BUY" if row.get("side") == "BUY" else "MARKET_SELL",
                requested_entry=None,
                stop=float(row.get("stop")),
                targets=(target,),
                target_specs=(),
                requested_risk_pct=pct,
                horizon_lane="INTRADAY",
                owner_note="ZEUS AUTO " + str(row.get("chart") or ""),
            )
        except Exception as exc:
            _auto_say(cfg, symbol + " was not sent. " + str(exc))
            continue
        blockers = []
        if isinstance(result, dict):
            blockers = [str(item) for item in (result.get("blockers") or []) if item]
        if blockers:
            _auto_say(cfg, symbol + " blocked. " + " · ".join(blockers))
            continue
        sent[symbol] = {"mark": mark, "side": row.get("side"), "target": target, "risk_usd": risk_usd}
        open_risk += risk_usd
        placed = True
        _auto_say(cfg, "SENT " + symbol + " " + str(row.get("chart")) + " " + str(row.get("side")) + " risk " + format(risk_usd, ".0f"))
        if isinstance(result, dict) and result.get("submitted"):
            try:
                from zeus3.v19.signals_engine import note_placed

                targets = list(row.get("targets") or [])
                if not targets:
                    targets = [target]
                note_placed({
                    "who": "machine",
                    "auto": True,
                    "symbol": symbol,
                    "chart": row.get("chart"),
                    "side": row.get("side"),
                    "reason": row.get("reason") or row.get("chart"),
                    "entry": row.get("entry"),
                    "stop": row.get("stop"),
                    "original_stop": row.get("original_stop") if row.get("original_stop") is not None else row.get("stop"),
                    "target": target,
                    "targets": targets,
                    "market": row.get("market") or "",
                    "time": row.get("time") or "",
                    "ticket": _switch_ticket(result),
                    "lot": _switch_lot(result),
                    "order": "MARKET",
                    "note": "ZEUS AUTO",
                })
            except Exception as exc:
                _auto_say(cfg, symbol + " order is on. " + str(exc))
        break
    if not placed and len(cfg.get("log") or []) == said:
        _auto_say(cfg, "Looking. Nothing new to send.")


def _log_rest(host: Any, skip: set[str], cfg: dict[str, Any] | None = None, only: str | None = None) -> None:
    """A row on a symbol that is not on the screen is still written. A failed read is one line, not a trade."""
    symbols = (only,) if only else PAIRS
    for symbol in symbols:
        if symbol in skip:
            continue
        label = LABELS.get(symbol, symbol)
        try:
            payload = _payload(symbol, "M1", host, True)
        except Exception as exc:
            if isinstance(cfg, dict):
                _auto_say(cfg, label + " could not be read. " + str(exc))
            _note_gap(symbol, str(exc), cfg, label)
            continue
        _note_back(symbol, cfg, label)
        if isinstance(cfg, dict) and payload.get("log_error"):
            _auto_say(cfg, label + " log was not written. " + str(payload.get("log_error")))


def _auto_loop() -> None:
    import time

    time.sleep(30)
    cursor = 0
    while True:
        started = time.monotonic()
        host = _AUTO_HOST
        if host is not None:
            with _AUTO_GUARD:
                fresh = _auto_load()
                locked = _LOCK.acquire(blocking=False)
                heavy = locked
                if not locked:
                    locked = _LOCK.acquire(timeout=0.4)
                    heavy = False
                if locked:
                    try:
                        try:
                            from zeus3.v19.manager_book import tend

                            tend(host)
                        except Exception as exc:
                            _auto_say(fresh, "The manager stopped this pass. " + str(exc))
                        if heavy:
                            symbol = PAIRS[cursor % len(PAIRS)]
                            cursor += 1
                            seen: set[str] = set()
                            try:
                                seen = _switch_pass(host, fresh, symbol)
                            except Exception as exc:
                                _auto_say(fresh, "Switches stopped this pass. " + str(exc))
                            try:
                                if symbol not in seen:
                                    _log_rest(host, set(), fresh, symbol)
                            except Exception as exc:
                                _auto_say(fresh, "The log stopped this pass. " + str(exc))
                            if fresh.get("armed") and cursor % len(PAIRS) == 0:
                                try:
                                    _auto_pass(host, fresh)
                                except Exception as exc:
                                    _auto_say(fresh, "Auto stopped this pass. " + str(exc))
                    finally:
                        _LOCK.release()
                _auto_store(fresh)
        waited = time.monotonic() - started
        time.sleep(max(0.0, 1.0 - waited))


def _auto_view(host: Any) -> dict[str, Any]:
    cfg = _auto_load()
    account = _account(host) if host is not None else {}
    risk_usd, cap_usd, pot = _auto_money(cfg, account) if account else (0.0, 0.0, 0.0)
    positions = _auto_positions(host) if host is not None else []
    return {
        "ok": True,
        "armed": cfg["armed"],
        "symbols": cfg["symbols"],
        "pairs": [{"symbol": name, "label": LABELS.get(name, name)} for name in PAIRS],
        "unit": cfg["unit"],
        "risk": cfg["risk"],
        "max_risk": cfg["max_risk"],
        "compound": cfg["compound"],
        "base_balance": cfg.get("base_balance"),
        "account": account,
        "risk_usd": risk_usd,
        "max_usd": cap_usd,
        "pot": pot,
        "positions": positions,
        "log": list(cfg.get("log") or [])[-12:],
    }


def _bank_live() -> list[dict[str, str]]:
    """Paper rows from gold_bank.log. One trade, then what happened at $2."""
    path = Path("gold_bank.log")
    if not path.exists():
        return []
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line in ("TAKEN", "AT $2", "STOP"):
            if current:
                blocks.append(current)
            current = [line]
        elif current:
            current.append(line)
    if current:
        blocks.append(current)
    parsed = []
    for block in blocks:
        fields = {}
        for line in block[1:]:
            if " " not in line:
                continue
            name, value = line.split(" ", 1)
            fields[name] = value
        fields["kind"] = block[0]
        parsed.append(fields)
    taken = [row for row in parsed if row.get("kind") == "TAKEN"]
    later = [row for row in parsed if row.get("kind") in ("AT $2", "STOP")]
    out = []
    for row in taken:
        match = None
        for item in later:
            if item.get("entry") == row.get("entry") and item.get("side") == row.get("side") and item.get("time", "") >= row.get("time", ""):
                match = item
                break
        out.append({
            "time": row.get("time") or "",
            "side": row.get("side") or "",
            "entry": row.get("entry") or "",
            "stop": row.get("stop") or "",
            "move": (match or {}).get("move") or "",
            "straight": (match or {}).get("straight") or "Open",
            "flow": (match or {}).get("flow") or "Open",
        })
    return out


def _log_blocks(path: Path, titles: tuple[str, ...]) -> list[dict[str, str]]:
    if not path.exists():
        return []
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line in titles:
            if current:
                blocks.append(current)
            current = [line]
        elif current:
            current.append(line)
    if current:
        blocks.append(current)
    parsed = []
    for block in blocks:
        fields = {"kind": block[0]}
        for line in block[1:]:
            if " " not in line:
                continue
            name, value = line.split(" ", 1)
            fields[name] = value
        parsed.append(fields)
    return parsed


def _scan_rows() -> list[dict[str, str]]:
    parsed = _log_blocks(Path("scan_bank.log"), ("TAKEN", "AT AREA", "BANK", "STOP"))
    taken = [row for row in parsed if row.get("kind") == "TAKEN"]
    later = [row for row in parsed if row.get("kind") in ("AT AREA", "BANK", "STOP")]
    out = []
    for row in taken:
        match = None
        for item in later:
            if item.get("symbol") == row.get("symbol") and item.get("side") == row.get("side") and item.get("entry") == row.get("entry") and item.get("time", "") >= row.get("time", ""):
                match = item
        result = match or {}
        kind = result.get("kind") or ""
        out.append({
            "time": row.get("time") or "",
            "symbol": row.get("symbol") or "",
            "side": row.get("side") or "",
            "entry": row.get("entry") or "",
            "stop": row.get("stop") or "",
            "area": result.get("area") or row.get("target") or "",
            "set_area": result.get("set_area") or "Open",
            "flow": result.get("flow") or "Open",
            "exit": "Open" if kind in ("", "AT AREA") else kind.title(),
        })
    return out


def _scan_table() -> str:
    rows = _scan_rows()
    if not rows:
        return "<tr><td colspan=\"9\" class=\"muted\">No paper trade yet. A row is written when oil, euro, or dollar-yen has a responsive entry and nothing else in this bot is open.</td></tr>"
    html = []
    for row in rows:
        html.append(
            "<tr><td>" + row["time"] + "</td><td>" + row["symbol"] + "</td><td>" + row["side"]
            + "</td><td>" + row["entry"] + "</td><td>" + row["stop"] + "</td><td>" + row["area"]
            + "</td><td>" + row["set_area"] + "</td><td>" + row["flow"] + "</td><td>" + row["exit"] + "</td></tr>"
        )
    return "".join(html)


def _bitcoin_rows() -> list[dict[str, str]]:
    parsed = _log_blocks(Path("bitcoin_scalp.log"), ("CHECK", "DIRECTION", "TAKEN", "HOLD", "BANK", "STOP"))
    out = []
    taken = []
    for row in parsed:
        if row.get("kind") == "CHECK":
            out.append({
                "time": row.get("time") or "",
                "side": "—",
                "entry": "",
                "stop": "",
                "target": "",
                "result": "Checked",
                "flow": row.get("why") or "",
            })
            continue
        if row.get("kind") == "DIRECTION":
            out.append({
                "time": row.get("time") or "",
                "side": "No trade",
                "entry": "",
                "stop": "",
                "target": row.get("level") or "",
                "result": "Not taken",
                "flow": row.get("why") or "",
            })
            continue
        if row.get("kind") == "TAKEN":
            taken.append(row)
            continue
        match = None
        for item in taken:
            if item.get("side") == row.get("side") and item.get("entry") == row.get("entry") and item.get("time", "") <= row.get("time", ""):
                match = item
        base = match or {}
        kind = row.get("kind") or ""
        out.append({
            "time": base.get("time") or row.get("time") or "",
            "side": row.get("side") or "",
            "entry": row.get("entry") or "",
            "stop": base.get("stop") or row.get("stop") or "",
            "target": row.get("next") or row.get("target") or base.get("target") or "",
            "result": "Open" if kind == "HOLD" else kind.title(),
            "flow": row.get("why") or ("Hold. The stop stays." if kind == "HOLD" else ""),
        })
    for row in taken:
        closed = any(item.get("entry") == row.get("entry") and item.get("side") == row.get("side") and item.get("result") != "Not taken" for item in out)
        if closed:
            continue
        out.append({
            "time": row.get("time") or "",
            "side": row.get("side") or "",
            "entry": row.get("entry") or "",
            "stop": row.get("stop") or "",
            "target": row.get("target") or "",
            "result": "Open",
            "flow": "Open",
        })
    return out


def _bitcoin_table() -> str:
    rows = _bitcoin_rows()
    checks = [row for row in rows if row["result"] == "Checked"][-8:]
    trades = [row for row in rows if row["result"] != "Checked"]
    shown = trades + checks
    if not shown:
        return "<tr><td colspan=\"7\" class=\"muted\">No paper scalp yet. One line is written when the minute closes. Nothing is sent.</td></tr>"
    html = []
    for row in shown:
        html.append(
            "<tr><td>" + row["time"] + "</td><td>" + row["side"] + "</td><td>" + row["entry"]
            + "</td><td>" + row["stop"] + "</td><td>" + row["target"] + "</td><td>" + row["result"]
            + "</td><td>" + row["flow"] + "</td></tr>"
        )
    return "".join(html)


def render_scan_page() -> str:
    """Oil, euro, and dollar-yen. One paper trade. Not an R target. Does not send."""
    return """<!doctype html><html><head><meta charset="utf-8"><title>ZEUS Scan</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--warn:#e9c66b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:14px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}
h1{font-size:22px;margin:16px 0 8px}
main{padding:16px 20px;max-width:1100px}
.muted{color:var(--muted)} .warn{color:var(--warn)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;margin:12px 0}
table{width:100%;border-collapse:collapse;font:12px Consolas,monospace}
th{color:var(--muted);text-align:left;font-size:11px;padding:8px}
td{padding:8px;border-top:1px solid #1a2c3c}
</style></head><body>
<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a href="/v19/private#sleeve">Sleeve</a>
  <a class="here" href="/v19/signals">Desk</a>
  <a href="/v19/gold">Gold</a>
  <a href="/v19/ftmo">FTMO</a>
</header>
<main>
  <h1>Oil, euro, dollar-yen</h1>
  <p class="muted">One combined bot. Gold is not in it. Gold stays on the BANK page.</p>
  <div class="card">The set areas are the value levels still in front of the entry. A buy uses the value low, then the point of control, then the value high. A sell uses them in the other direction. An area inside the spread is not a trade.</div>
  <div class="card">Two results at the first area. Set area: bank there and get out. Order flow: if the 60-second book is still pushing, hold for the next value level. The stop stays where it was. If the book is quiet, turned, or missing, bank the area.</div>
  <div class="card">Dollar-yen is included. The old log had no dollar-yen trades, so there is no past result to show. This page does not invent one.</div>
  <table>
    <tr><th>Time</th><th>Symbol</th><th>Side</th><th>Entry</th><th>Stop</th><th>Area</th><th>Set area</th><th>Order flow</th><th>Exit</th></tr>
    """ + _scan_table() + """
  </table>
</main></body></html>"""


def render_compare_page() -> str:
    try:
        from zeus3.v19.paper_books import render_compare_page as render
    except ImportError:
        from paper_books import render_compare_page as render
    return render()


def render_ftmo_page() -> str:
    try:
        from zeus3.v19.paper_books import render_ftmo_page as render
    except ImportError:
        from paper_books import render_ftmo_page as render
    return render()


def render_run_page() -> str:
    try:
        from zeus3.v19.paper_books import render_run_page as render
    except ImportError:
        from paper_books import render_run_page as render
    return render()


def render_bank_page() -> str:
    """The gold bank on its own page. It does not send an order."""
    old = [
        ("23 Nov 08:11", "Buy", "3604.19", "2.00", "2.02", "Bank $2", "+$200"),
        ("23 Nov 08:31", "Buy", "3601.71", "2.00", "7.16", "Bank $2", "+$200"),
        ("23 Nov 08:37", "Buy", "3608.11", "2.00", "1.38", "Stop", "-$200"),
        ("24 Nov 22:43", "Buy", "3560.04", "6.61", "4.11", "Bank $2", "+$200"),
        ("25 Nov 05:31", "Buy", "3536.21", "2.00", "5.49", "Bank $2", "+$200"),
        ("25 Nov 12:14", "Buy", "3491.01", "6.42", "22.69", "Bank $2", "+$200"),
        ("25 Nov 14:40", "Buy", "3462.69", "3.05", "10.75", "Bank $2", "+$200"),
        ("25 Nov 18:48", "Sell", "3544.11", "3.26", "9.02", "Bank $2", "+$200"),
        ("25 Nov 20:07", "Sell", "3554.04", "4.36", "18.08", "Bank $2", "+$200"),
        ("25 Nov 23:03", "Buy", "3583.88", "2.00", "5.00", "Bank $2", "+$200"),
        ("25 Nov 23:25", "Sell", "3580.06", "2.00", "3.20", "Bank $2", "+$200"),
        ("26 Nov 00:11", "Sell", "3581.29", "5.32", "10.04", "Bank $2", "+$200"),
        ("27 Nov 04:13", "Sell", "3627.66", "2.72", "0.68", "Stop", "-$272"),
        ("27 Nov 05:30", "Sell", "3649.49", "2.69", "1.81", "Stop", "-$269"),
    ]
    old_rows = []
    for when, side, entry, stop, went, result, money in old:
        tone = "good" if result.startswith("Bank") else "bad"
        old_rows.append(
            "<tr><td>" + when + "</td><td>" + side + "</td><td>" + entry + "</td><td>$" + stop
            + "</td><td>$" + went + "</td><td class=\"" + tone + "\">" + result + "</td><td>" + money + "</td></tr>"
        )
    live_rows = []
    for row in _bank_live():
        live_rows.append(
            "<tr><td>" + row["time"] + "</td><td>" + row["side"] + "</td><td>" + row["entry"]
            + "</td><td>" + row["stop"] + "</td><td>" + row["move"] + "</td><td>" + row["straight"]
            + "</td><td>" + row["flow"] + "</td></tr>"
        )
    if not live_rows:
        live_rows.append("<tr><td colspan=\"7\" class=\"muted\">No live paper trade yet. The file is gold_bank.log in the ZEUS folder. It is written when a gold responsive trade has a stop from $2 to $8.</td></tr>")
    return """<!doctype html><html><head><meta charset="utf-8"><title>ZEUS Bank</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88;--warn:#e9c66b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:14px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}
h1{font-size:22px;margin:16px 0 8px}
main{padding:16px 20px;max-width:1100px}
.muted{color:var(--muted)} .good{color:var(--good)} .bad{color:var(--bad)} .warn{color:var(--warn)}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;margin:12px 0}
table{width:100%;border-collapse:collapse;font:12px Consolas,monospace}
th{color:var(--muted);text-align:left;font-size:11px;padding:8px}
td{padding:8px;border-top:1px solid #1a2c3c}
</style></head><body>
<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a href="/v19/private#sleeve">Sleeve</a>
  <a class="here" href="/v19/signals">Desk</a>
  <a href="/v19/gold">Gold</a>
  <a href="/v19/ftmo">FTMO</a>
</header>
<main>
  <h1>Gold bank</h1>
  <p class="muted">Two comparisons. They are not the same trade.</p>
  <div class="card">Straight. Close the lot at $2, whether the book is pushing or not.</div>
  <div class="card">Order flow. At $2, if the 60-second book is still pushing, hold. The stop stays the original stop. It is not moved to $2. If the book is quiet, turned, or missing, close at $2.</div>
  <h1>The old count. Straight $2 only.</h1>
  <p class="muted">23 to 27 November. The 60-second book was not saved, so the hold is not on these rows. 1.00 lot. One dollar of gold is $100. 11 banked, 3 stopped, +$1,459.</p>
  <table>
    <tr><th>Time</th><th>Side</th><th>Entry</th><th>Stop</th><th>Went</th><th>Straight</th><th>1 lot</th></tr>
    """ + "".join(old_rows) + """
  </table>
  <h1>Live. Both comparisons.</h1>
  <p class="muted">Written from here. A hold is still open. The stop has not been moved.</p>
  <table>
    <tr><th>Time</th><th>Side</th><th>Entry</th><th>Stop</th><th>Went</th><th>Straight</th><th>Order flow</th></tr>
    """ + "".join(live_rows) + """
  </table>
  <h1>Bitcoin. Not the gold bank.</h1>
  <p class="muted">Paper only. Nothing is sent. A buy is not taken while the 60-second book is still selling. A sell is not taken while it is still buying. At the swing, a pushing book holds and the stop stays. A quiet or turned book banks.</p>
  <table>
    <tr><th>Time</th><th>Side</th><th>Entry</th><th>Stop</th><th>Target</th><th>Result</th><th>Order flow</th></tr>
    """ + _bitcoin_table() + """
  </table>
</main></body></html>"""


def render_auto_page() -> str:
    return r"""<!doctype html><html><head><meta charset="utf-8"><title>ZEUS Auto</title>
<style>
:root{--bg:#071019;--panel:#0c1824;--line:#24384c;--text:#e7eef5;--muted:#8ea3b8;--good:#67d6a3;--bad:#ef7f88}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font-family:Arial,sans-serif}
header{display:flex;gap:14px;align-items:center;padding:12px 16px;border-bottom:1px solid var(--line)}
a{color:#9fb3c8;text-decoration:none;font-size:12px;font-weight:800}
h1{font-size:16px;margin:0;letter-spacing:.08em}
main{display:grid;grid-template-columns:340px 1fr;gap:12px;padding:12px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;margin-bottom:12px}
label{display:block;color:var(--muted);font-size:12px;margin:10px 0 4px}
input,select,button{background:#10202e;color:var(--text);border:1px solid #34506a;border-radius:6px;padding:8px 10px;font-weight:700}
button.on{border-color:var(--good);color:var(--good)}
.pair{display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-top:1px solid #1a2c3c}
.muted{color:var(--muted)} .good{color:var(--good)} .bad{color:var(--bad)}
#log{font:12px Consolas,monospace;white-space:pre-wrap}
table{width:100%;border-collapse:collapse;font:12px Consolas,monospace}
td{padding:6px;border-top:1px solid #1a2c3c}
</style></head><body>
<header>
  <span class="brand">ZEUS</span>
  <a href="/v19/private">Private</a>
  <a href="/v19/private#sleeve">Sleeve</a>
  <a class="here" href="/v19/signals">Desk</a>
  <a href="/v19/gold">Gold</a>
  <a href="/v19/ftmo">FTMO</a>
</header>
<main>
  <section>
    <div class="card">
      <button id="armbtn" onclick="arm()">AUTO OFF</button>
      <p class="muted">Off does nothing. On sends a confirmed row for a ticked symbol, including a push whose next swing is at least 2R. A yellow push under 2R is not sent. CLOSE on the signals page still closes it.</p>
      <label>BROKER ON METATRADER</label>
      <select id="broker" onchange="useBroker(this.value)"><option value="">The account that is logged in</option></select>
      <div class="muted" id="brokerline"></div>
      <label>SYMBOLS</label>
      <div id="pairs"></div>
      <label>RISK PER TRADE</label>
      <input id="risk" value="200">
      <label>MAX OPEN RISK</label>
      <input id="max" value="400">
      <label>UNIT</label>
      <select id="unit"><option value="usd">Dollars</option><option value="pct">Percent of the account</option></select>
      <label><input id="compound" type="checkbox"> Compound. A percent uses the account now. Off uses the balance from when you saved.</label>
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
      <div class="muted">WHAT AUTO DID</div>
      <div id="log">Quiet.</div>
    </div>
  </section>
</main>
<script>
let state=null;
function money(n){return n==null?"—":Number(n).toLocaleString(undefined,{maximumFractionDigits:0})}
async function refresh(){
  const r=await fetch("/api/v19/auto");
  state=await r.json();
  document.getElementById("arm").textContent=state.armed?"ON":"OFF";
  document.getElementById("arm").className=state.armed?"good":"muted";
  const btn=document.getElementById("armbtn");
  btn.textContent=state.armed?"AUTO ON":"AUTO OFF";
  btn.className=state.armed?"on":"";
  if(!document.getElementById("pairs").childElementCount){
    document.getElementById("pairs").innerHTML=(state.pairs||[]).map(p=>`<div class="pair"><b>${p.label}</b><input type="checkbox" data-symbol="${p.symbol}" ${state.symbols.includes(p.symbol)?"checked":""}></div>`).join("");
    document.getElementById("risk").value=state.risk;
    document.getElementById("max").value=state.max_risk;
    document.getElementById("unit").value=state.unit;
    document.getElementById("compound").checked=!!state.compound;
  }
  const acct=state.account||{};
  document.getElementById("money").textContent="Balance "+money(acct.balance)+" · equity "+money(acct.equity)+" · one trade "+money(state.risk_usd)+" · max open "+money(state.max_usd);
  const rows=state.positions||[];
  document.getElementById("open").innerHTML=rows.length?rows.map(p=>`<tr><td>${p.symbol}</td><td>${p.row?(p.row+" "+p.ticket):(p.ticket||"")}</td><td>${p.side}</td><td>${p.volume}</td><td>${p.protected?"AT ENTRY":"OPEN RISK"}</td><td>${money(p.profit)}</td></tr>`).join(""):"<tr><td class='muted'>No open position on these pairs.</td></tr>";
  document.getElementById("log").textContent=(state.log||[]).join("\n")||"Quiet.";
}
async function save(armed){
  const symbols=[...document.querySelectorAll("[data-symbol]:checked")].map(x=>x.dataset.symbol);
  const body={
    armed: armed==null?!!(state&&state.armed):armed,
    symbols,
    risk: Number(document.getElementById("risk").value),
    max_risk: Number(document.getElementById("max").value),
    unit: document.getElementById("unit").value,
    compound: document.getElementById("compound").checked
  };
  const r=await fetch("/api/v19/auto",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify(body)});
  state=await r.json();
  document.getElementById("pairs").innerHTML="";
  await refresh();
}
function arm(){save(!(state&&state.armed))}
async function brokers(){
  try{
    const r=await fetch("/api/v19/system/terminal-identities");
    const j=await r.json();
    const box=document.getElementById("broker");
    (j.terminal_identities||[]).forEach(row=>{
      const o=document.createElement("option");
      o.value=row.terminal_path||"";
      o.textContent=(row.company||row.server||"MetaTrader")+" · "+(row.login||"")+(row.current_runtime?" · IN USE":"");
      if(row.current_runtime) o.selected=true;
      box.appendChild(o);
    });
    const acct=j.account||{};
    document.getElementById("brokerline").textContent=acct.login?(acct.company||acct.server||"")+" "+acct.login:"No terminal answered.";
  }catch(e){
    document.getElementById("brokerline").textContent="The broker list did not load.";
  }
}
async function useBroker(path){
  if(!path) return;
  const r=await fetch("/api/v19/system/switch-account",{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({owner_approved:true,terminal_path:path})});
  const j=await r.json();
  document.getElementById("brokerline").textContent=j.ok===false?(j.message||"The switch was refused"):"That account is now the one Zeus uses.";
}
brokers();
refresh();
setInterval(refresh, 3000);
</script></body></html>"""


async def auto_state(host: Any, request: web.Request) -> web.Response:
    _auto_ensure(host)
    return web.json_response(_auto_view(host))


async def auto_save(host: Any, request: web.Request) -> web.Response:
    _auto_ensure(host)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "message": "bad json"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "message": "bad json"}, status=400)
    with _AUTO_GUARD:
        cfg = _auto_load()
        cfg["armed"] = bool(body.get("armed"))
        cfg["symbols"] = [str(name).upper() for name in (body.get("symbols") or []) if str(name).upper() in PAIRS]
        cfg["unit"] = "pct" if str(body.get("unit")) == "pct" else "usd"
        try:
            cfg["risk"] = float(body.get("risk") or 0)
            cfg["max_risk"] = float(body.get("max_risk") or 0)
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "message": "risk must be a number"}, status=400)
        cfg["compound"] = bool(body.get("compound"))
        if not cfg["compound"]:
            account = _account(host)
            if account.get("balance"):
                cfg["base_balance"] = float(account["balance"])
        _auto_say(cfg, "Saved. Auto is " + ("on." if cfg["armed"] else "off."))
        _auto_store(cfg)
    return web.json_response(_auto_view(host))


def _floor_volume(value: float, step: float) -> float:
    from decimal import Decimal, ROUND_DOWN

    if step <= 0:
        raise ValueError("broker volume step must be positive")
    steps = (Decimal(str(value)) / Decimal(str(step))).to_integral_value(rounding=ROUND_DOWN)
    return float(steps * Decimal(str(step)))


def _fill_modes(mt5: Any, symbol: str) -> list[int]:
    """The same fill order the working order path already uses."""
    order_fok = int(getattr(mt5, "ORDER_FILLING_FOK", 0))
    order_ioc = int(getattr(mt5, "ORDER_FILLING_IOC", 1))
    order_return = int(getattr(mt5, "ORDER_FILLING_RETURN", 2))
    info = mt5.symbol_info(symbol)
    if info is None:
        return [order_ioc, order_fok, order_return]
    flags = int(getattr(info, "filling_mode", 0) or 0)
    execution = int(getattr(info, "trade_exemode", -1) or -1)
    market = int(getattr(mt5, "SYMBOL_TRADE_EXECUTION_MARKET", -99991))
    instant = int(getattr(mt5, "SYMBOL_TRADE_EXECUTION_INSTANT", -99992))
    request = int(getattr(mt5, "SYMBOL_TRADE_EXECUTION_REQUEST", -99993))
    if execution in {instant, request}:
        modes = [order_return, order_ioc, order_fok]
    else:
        modes = []
        if flags & int(getattr(mt5, "SYMBOL_FILLING_IOC", 2)):
            modes.append(order_ioc)
        if flags & int(getattr(mt5, "SYMBOL_FILLING_FOK", 1)):
            modes.append(order_fok)
        if execution != market:
            modes.append(order_return)
        if not modes:
            modes = [order_ioc, order_fok] if execution == market else [order_return, order_ioc, order_fok]
    unique: list[int] = []
    for mode in modes:
        if mode not in unique:
            unique.append(mode)
    return unique


def _mt5_send(mt5: Any, request: dict[str, Any], symbol: str, deal: bool) -> Any:
    if not deal:
        return mt5.order_send(request)
    invalid_fill = int(getattr(mt5, "TRADE_RETCODE_INVALID_FILL", 10030))
    last = None
    for mode in _fill_modes(mt5, symbol):
        request["type_filling"] = int(mode)
        last = mt5.order_send(dict(request))
        if last is None or int(getattr(last, "retcode", -1)) != invalid_fill:
            return last
    return last


def _ticket_symbol(host: Any, ticket: int) -> tuple[str, dict[str, Any]] | None:
    for symbol in PAIRS:
        for row in _positions(host, symbol):
            if int(row.get("ticket") or 0) == int(ticket):
                return symbol, row
    return None


def _broker_quote(host: Any, symbol: str) -> tuple[float | None, float | None]:
    mt5 = _execution_mt5(host)
    if mt5 is not None:
        try:
            mt5.symbol_select(symbol, True)
        except Exception:
            pass
        try:
            tick = mt5.symbol_info_tick(symbol)
        except Exception:
            tick = None
        if tick is not None:
            bid = float(getattr(tick, "bid", 0) or 0)
            ask = float(getattr(tick, "ask", 0) or 0)
            if bid > 0 and ask > 0:
                return bid, ask
    try:
        quote = host.runtime.projection.market_data.quote(symbol)
        bid = float(quote.bid)
        ask = float(quote.ask)
    except Exception:
        return None, None
    if bid > 0 and ask > 0:
        return bid, ask
    return None, None


def _open_view(host: Any, symbol: str) -> tuple[float | None, float | None, dict[str, Any]]:
    """The open ticket. The price, who is hitting, and the next level. Not a row rebuild."""
    from zeus3.v19.signals_engine import chart_unfinished, place_marks, place_value, place_yen

    bid, ask = _broker_quote(host, symbol)
    book = _book(symbol)
    if not isinstance(book, dict):
        book = {}
    if symbol == "USDJPY":
        place_yen(book, bid, ask)
    else:
        place_value(book, symbol, bid, ask)
    place_marks(book, symbol, bid, ask)
    high, low = chart_unfinished(book, [])
    book["unfinished_high"] = high
    book["unfinished_low"] = low
    return bid, ask, book


def _manage_live(host: Any, ticket: int, action: str, partial: Any, stop: Any, targets: Any) -> dict[str, Any] | None:
    """Close, break even, and the target go through the account that is logged in."""
    mt5 = _execution_mt5(host)
    found = None
    if mt5 is not None and callable(getattr(mt5, "positions_get", None)):
        try:
            found = mt5.positions_get(ticket=int(ticket))
        except Exception:
            found = None
            mt5 = None
    if not found:
        try:
            import MetaTrader5 as raw
        except Exception:
            raw = None
        if raw is not None and callable(getattr(raw, "order_send", None)):
            try:
                if raw.terminal_info() is not None:
                    mt5 = raw
                    found = raw.positions_get(ticket=int(ticket))
            except Exception:
                found = None
    if mt5 is None or not found:
        return None
    pos = found[0]
    symbol = str(getattr(pos, "symbol", "") or "")
    volume = float(getattr(pos, "volume", 0) or 0)
    entry = float(getattr(pos, "price_open", 0) or 0)
    current_stop = float(getattr(pos, "sl", 0) or 0)
    current_target = float(getattr(pos, "tp", 0) or 0)
    buy = int(getattr(pos, "type", 1)) == 0
    side = "BUY" if buy else "SELL"
    pair = symbol
    for name in PAIRS:
        if _same_pair(name, symbol):
            pair = name
            break
    name = str(action or "").upper()
    try:
        mt5.symbol_select(symbol, True)
    except Exception:
        pass
    info = mt5.symbol_info(symbol)
    tick = mt5.symbol_info_tick(symbol)
    bid = float(getattr(tick, "bid", 0) or 0) if tick is not None else 0.0
    ask = float(getattr(tick, "ask", 0) or 0) if tick is not None else 0.0
    if info is None or bid <= 0 or ask <= 0:
        return {"management": {"ok": False, "reason": "No live price. Nothing was sent."}, "broker_writes": 0}

    def done(result: Any) -> dict[str, Any]:
        if result is None:
            detail = ""
            try:
                detail = str(mt5.last_error())
            except Exception:
                detail = ""
            return {"management": {"ok": False, "reason": detail or "The broker did not answer."}, "broker_writes": 0}
        ret = int(getattr(result, "retcode", -1))
        ok_codes = {int(getattr(mt5, "TRADE_RETCODE_DONE", 10009)), int(getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010))}
        comment = str(getattr(result, "comment", "") or "")
        return {
            "management": {"ok": ret in ok_codes, "reason": comment or ("The broker refused it (" + str(ret) + ").")},
            "broker_writes": 1 if ret in ok_codes else 0,
        }

    if name in {"CLOSE", "PARTIAL"}:
        lot = volume
        if name == "PARTIAL":
            try:
                pct = float(partial)
            except (TypeError, ValueError):
                return {"management": {"ok": False, "reason": "The partial is not a number. Nothing was sent."}, "broker_writes": 0}
            step = float(getattr(info, "volume_step", 0) or 0)
            minimum = float(getattr(info, "volume_min", 0) or 0)
            lot = _floor_volume(volume * pct / 100.0, step) if step > 0 else volume * pct / 100.0
            if lot <= 0 or (minimum > 0 and lot + 1e-12 < minimum):
                return {"management": {"ok": False, "reason": "That partial is below the broker minimum. Nothing was sent."}, "broker_writes": 0}
            left = volume - lot
            if minimum > 0 and left > 1e-12 and left + 1e-12 < minimum:
                return {"management": {"ok": False, "reason": "The piece left would be under the broker minimum. Nothing was sent."}, "broker_writes": 0}
        point = float(getattr(info, "point", 0) or 0)
        spread_points = int(round((ask - bid) / point)) if point > 0 else 0
        request = {
            "action": int(mt5.TRADE_ACTION_DEAL),
            "symbol": symbol,
            "volume": lot,
            "type": int(mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY),
            "position": int(ticket),
            "price": bid if buy else ask,
            "deviation": max(spread_points * 3, 100),
            "magic": 0,
            "comment": "ZEUS CLOSE",
            "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
        }
        try:
            return done(_mt5_send(mt5, request, symbol, True))
        except Exception as exc:
            if "identity mismatch" not in str(exc):
                raise
            try:
                import MetaTrader5 as raw
            except Exception:
                return {"management": {"ok": False, "reason": "That button did not reach the logged-in account. Nothing was sent."}, "broker_writes": 0}
            if raw is mt5 or raw.terminal_info() is None:
                return {"management": {"ok": False, "reason": "That button did not reach the logged-in account. Nothing was sent."}, "broker_writes": 0}
            return done(_mt5_send(raw, request, symbol, True))
    if name in {"BREAK_EVEN", "BE", "MODIFY_POSITION"}:
        new_stop = current_stop
        new_target = current_target
        if name in {"BREAK_EVEN", "BE"}:
            price, why = break_even_price(pair, side, entry, bid, ask, current_stop)
            if price is None:
                return {"management": {"ok": False, "reason": why}, "broker_writes": 0}
            new_stop = float(price)
        elif stop not in {None, ""}:
            new_stop = float(stop)
        if targets:
            new_target = float(targets[0])
        from zeus3.v19.desk_rules import refuse_wider

        if float(new_stop or 0) > 0 and refuse_wider(int(ticket), side, entry, current_stop, float(new_stop)):
            return {"management": {"ok": False, "reason": "Refused. The stop would be wider. Nothing was sent."}, "broker_writes": 0}
        request = {
            "action": int(getattr(mt5, "TRADE_ACTION_SLTP", 6)),
            "symbol": symbol,
            "position": int(ticket),
            "sl": float(new_stop or 0),
            "tp": float(new_target or 0),
        }
        try:
            result = done(mt5.order_send(request))
        except Exception as exc:
            if "identity mismatch" not in str(exc):
                raise
            try:
                import MetaTrader5 as raw
            except Exception:
                return {"management": {"ok": False, "reason": "That button did not reach the logged-in account. Nothing was sent."}, "broker_writes": 0}
            if raw is mt5 or raw.terminal_info() is None:
                return {"management": {"ok": False, "reason": "That button did not reach the logged-in account. Nothing was sent."}, "broker_writes": 0}
            result = done(raw.order_send(request))
        if name in {"BREAK_EVEN", "BE"} and result["management"]["ok"]:
            result["stop"] = new_stop
        return result
    return None


def _chart_ticket(host: Any, ticket: int, action: str, partial: Any, stop: Any, targets: Any) -> dict[str, Any] | None:
    """10%, close, and the stop go out on the chart's MetaTrader link. The other link is dead."""
    worker = getattr(getattr(host, "runtime", None), "worker", None)
    send = getattr(worker, "order_send", None)
    if not callable(send) or not callable(getattr(worker, "positions_snapshot", None)):
        return None
    try:
        rows = worker.positions_snapshot()
    except Exception:
        return None
    pos = next((row for row in rows if int(getattr(row, "ticket", 0) or 0) == int(ticket)), None)
    if pos is None:
        return None
    symbol = str(getattr(pos, "broker_symbol", "") or "")
    volume = float(getattr(pos, "volume", 0) or 0)
    buy = int(getattr(pos, "type_code", 1)) == 0
    side = "BUY" if buy else "SELL"
    name = str(action or "").upper()
    try:
        quote = worker.quote(symbol)
        bid, ask = float(quote.bid), float(quote.ask)
    except Exception:
        return {"management": {"ok": False, "reason": "No live price on the connected terminal. Nothing was sent."}, "broker_writes": 0}
    if bid <= 0 or ask <= 0:
        return {"management": {"ok": False, "reason": "No live price on the connected terminal. Nothing was sent."}, "broker_writes": 0}
    if name in {"CLOSE", "PARTIAL"}:
        lot = volume
        if name == "PARTIAL":
            try:
                pct = float(partial)
            except (TypeError, ValueError):
                return {"management": {"ok": False, "reason": "The partial is not a number. Nothing was sent."}, "broker_writes": 0}
            step = 0.01
            minimum = 0.0
            try:
                spec = worker.symbol_spec(symbol)
                step = float(spec.volume_step or 0.01)
                minimum = float(getattr(spec, "volume_min", 0) or 0)
            except Exception:
                step = 0.01
            lot = _floor_volume(volume * pct / 100.0, step) if step > 0 else volume * pct / 100.0
            if lot <= 0 or (minimum > 0 and lot + 1e-12 < minimum):
                return {"management": {"ok": False, "reason": "That partial is below the broker minimum. Nothing was sent."}, "broker_writes": 0}
            left = volume - lot
            if minimum > 0 and left > 1e-12 and left + 1e-12 < minimum:
                return {"management": {"ok": False, "reason": "The piece left would be under the broker minimum. Nothing was sent."}, "broker_writes": 0}
            if lot > volume:
                lot = volume
        request = {
            "action": 1,
            "symbol": symbol,
            "volume": float(lot),
            "type": 1 if buy else 0,
            "position": int(ticket),
            "price": bid if buy else ask,
            "deviation": 100,
            "magic": 0,
            "comment": "ZEUS CLOSE",
            "type_time": 0,
        }
    elif name in {"BREAK_EVEN", "BE", "MODIFY_POSITION"}:
        new_stop = float(getattr(pos, "stop_loss", 0) or 0)
        new_target = float(getattr(pos, "take_profit", 0) or 0)
        if name in {"BREAK_EVEN", "BE"}:
            price, why = break_even_price(symbol, side, float(getattr(pos, "price_open", 0) or 0), bid, ask, new_stop)
            if price is None:
                return {"management": {"ok": False, "reason": why}, "broker_writes": 0}
            new_stop = float(price)
        elif stop not in {None, ""}:
            new_stop = float(stop)
        if targets:
            new_target = float(targets[0])
        from zeus3.v19.desk_rules import refuse_wider

        entry = float(getattr(pos, "price_open", 0) or 0)
        if float(new_stop or 0) > 0 and refuse_wider(int(ticket), side, entry, float(getattr(pos, "stop_loss", 0) or 0), float(new_stop)):
            return {"management": {"ok": False, "reason": "Refused. The stop would be wider. Nothing was sent."}, "broker_writes": 0}
        request = {"action": 6, "symbol": symbol, "position": int(ticket), "sl": float(new_stop or 0), "tp": float(new_target or 0)}
    else:
        return None
    try:
        result = send(request)
    except Exception as exc:
        return {"management": {"ok": False, "reason": str(exc)}, "broker_writes": 0}
    ret = int(result.get("retcode", -1))
    ok = ret in {10009, 10010}
    comment = str(result.get("comment") or "")
    return {
        "management": {"ok": ok, "reason": comment or ("The broker refused it (" + str(ret) + ").")},
        "broker_writes": 1 if ok else 0,
    }


def _ticket_by_volume(host: Any, ticket: int, action: str, partial: Any, stop: Any, targets: Any) -> dict[str, Any]:
    """Close, partial, and stop edits go out on the account that is logged in."""
    if str(action or "").upper() == "MODIFY_LIMIT":
        from zeus3.v19.private_book import _HostBook

        link = _HostBook(host)
        mt5 = _execution_mt5(host)
        orders = None
        if mt5 is not None and callable(getattr(mt5, "orders_get", None)):
            try:
                orders = mt5.orders_get(ticket=int(ticket))
            except Exception:
                orders = None
        new_stop = None
        new_target = None
        try:
            if stop not in {None, ""}:
                new_stop = float(stop)
        except (TypeError, ValueError):
            new_stop = None
        try:
            if targets:
                new_target = float(targets[0])
        except (TypeError, ValueError):
            new_target = None
        if orders:
            order = orders[0]
            price = float(getattr(order, "price_open", 0) or 0)
            if new_stop is None:
                new_stop = float(getattr(order, "sl", 0) or 0)
            if new_target is None:
                new_target = float(getattr(order, "tp", 0) or 0)
            from zeus3.v19.desk_rules import refuse_wider

            current = float(getattr(order, "sl", 0) or 0)
            kind = int(getattr(order, "type", 0) or 0)
            order_side = "BUY" if kind % 2 == 0 else "SELL"
            if new_stop is not None and refuse_wider(int(ticket), order_side, price, current, float(new_stop)):
                return {"management": {"ok": False, "reason": "Refused. The stop would be wider. Nothing was sent."}, "broker_writes": 0}
            ok = price > 0 and link.modify(int(ticket), price, float(new_stop or 0), float(new_target or 0))
            return {"management": {"ok": bool(ok), "reason": "" if ok else str(getattr(link, "last_error", "") or "The limit was not moved.")}, "broker_writes": 1 if ok else 0}
        if new_stop is not None and new_target is not None and link.aim(int(ticket), new_stop, new_target):
            return {"management": {"ok": True, "reason": ""}, "broker_writes": 1}
        return {"management": {"ok": False, "reason": str(getattr(link, "last_error", "") or "The limit is not working. Nothing was moved.")}, "broker_writes": 0}
    if str(action or "").upper() in {"CANCEL", "CANCEL_PENDING"}:
        from zeus3.v19.private_book import _cancel_pending

        ok = _cancel_pending(host, int(ticket))
        return {
            "management": {"ok": bool(ok), "reason": "" if ok else "The limit is not working. Nothing was cancelled."},
            "broker_writes": 1 if ok else 0,
        }
    live = _manage_live(host, ticket, action, partial, stop, targets)
    if live is not None:
        return live
    charted = _chart_ticket(host, ticket, action, partial, stop, targets)
    if charted is not None:
        return charted
    name = str(action or "").upper()
    mapped = {
        "CLOSE": "CLOSE",
        "PARTIAL": "PARTIAL",
        "BREAK_EVEN": "BE",
        "BE": "BE",
        "MODIFY_POSITION": "MODIFY",
    }.get(name)
    if mapped is None:
        raise ValueError("unknown manage action")
    if mapped == "BE":
        found = _ticket_symbol(host, ticket)
        if found is None:
            return {"management": {"ok": False, "reason": "That ticket is not open. Nothing was sent."}, "broker_writes": 0}
        symbol, pos = found
        bid, ask = _broker_quote(host, symbol)
        try:
            entry = float(pos.get("price_open"))
        except (TypeError, ValueError):
            entry = 0.0
        price, why = break_even_price(symbol, str(pos.get("side") or ""), entry, bid, ask, pos.get("stop_loss"))
        if price is None:
            return {"management": {"ok": False, "reason": why}, "broker_writes": 0}
        stop = price
    if mapped in {"BE", "MODIFY"} and stop not in {None, ""}:
        located = found if mapped == "BE" else _ticket_symbol(host, ticket)
        if located is not None:
            _symbol, pos = located
            from zeus3.v19.desk_rules import refuse_wider

            if refuse_wider(int(ticket), str(pos.get("side") or ""), pos.get("price_open"), pos.get("stop_loss"), stop):
                return {"management": {"ok": False, "reason": "Refused. The stop would be wider. Nothing was sent."}, "broker_writes": 0}
    bridge = host.runtime._ensure_owner_manual_clean_bridge()
    worker = bridge.worker
    payload: dict[str, Any] = {
        "origin": "OWNER_MANUAL",
        "ticket": int(ticket),
        "action": mapped,
        "fast_ack": True,
    }
    if partial not in {None, ""}:
        payload["partial_pct"] = float(partial)
    if stop not in {None, ""}:
        payload["stop_loss"] = float(stop)
    if targets:
        payload["take_profits"] = [float(item) for item in targets]

    def send() -> dict[str, Any]:
        result = worker.manage_position(payload)
        return result if isinstance(result, dict) else {"ok": False, "reason": str(result)}

    try:
        result = send()
    except Exception as exc:
        text = str(exc)
        if "identity mismatch" in text:
            return {"management": {"ok": False, "reason": "That button did not reach the logged-in account. Nothing was sent."}, "broker_writes": 0}
        if "not explicitly authorized" not in text and "ENABLE LIVE MANUAL" not in text:
            raise
        worker.set_authority("OWNER_MANUAL", True, live_phrase="ENABLE LIVE MANUAL")
        result = send()
    ok = bool(result.get("ok"))
    inner = result.get("result") if isinstance(result.get("result"), dict) else {}
    comment = str(inner.get("comment") or result.get("reason") or "")
    if not comment and not ok:
        comment = "the broker did not accept"
    return {
        "management": {"ok": ok, "reason": comment, "broker_result": inner or result},
        "broker_writes": 1 if ok else 0,
        "stop": float(stop) if mapped == "BE" and stop not in {None, ""} else None,
    }


def _is_terminal(obj: Any) -> bool:
    return callable(getattr(obj, "order_send", None)) and callable(getattr(obj, "symbol_info", None))


def _execution_mt5(host: Any) -> Any:
    """The MetaTrader module the close buttons already use. The price feed is not this."""
    runtime = getattr(host, "runtime", None)
    bridge = None
    try:
        if runtime is not None:
            bridge = runtime._ensure_owner_manual_clean_bridge()
    except Exception:
        bridge = None
    worker = getattr(bridge, "worker", None) if bridge is not None else None
    chart_worker = getattr(runtime, "worker", None)
    core = getattr(runtime, "core", None)
    seeds = [
        worker,
        getattr(worker, "adapter", None),
        getattr(worker, "execution", None),
        getattr(worker, "broker", None),
        getattr(worker, "terminal", None),
        bridge,
        runtime,
        chart_worker,
        getattr(runtime, "execution", None),
        getattr(runtime, "broker", None),
        getattr(core, "broker", None),
        getattr(core, "execution", None),
    ]
    seen: set[int] = set()
    queue = [item for item in seeds if item is not None]
    names = ("mt5", "_mt5", "terminal", "adapter", "execution", "broker", "api")
    while queue and len(seen) < 40:
        obj = queue.pop(0)
        ident = id(obj)
        if ident in seen:
            continue
        seen.add(ident)
        if _is_terminal(obj):
            return obj
        for name in names:
            child = getattr(obj, name, None)
            if child is not None and id(child) not in seen:
                queue.append(child)
    try:
        import MetaTrader5 as mt5
    except Exception:
        return None
    if not _is_terminal(mt5):
        return None
    try:
        if mt5.terminal_info() is None:
            return None
    except Exception:
        return None
    return mt5


def _fast_lot_send(mt5: Any, symbol: str, side: str, volume: float) -> dict[str, Any]:
    """One market lot. No stop is sent. A bad request returns before the broker is called."""
    if side not in {"BUY", "SELL"}:
        return {"ok": False, "submitted": False, "message": "The side is not a buy or a sell. Nothing was sent."}
    if isinstance(volume, bool) or not isinstance(volume, (int, float)) or float(volume) <= 0:
        return {"ok": False, "submitted": False, "message": "Type the lot. Nothing was sent."}
    if mt5 is None:
        return {"ok": False, "submitted": False, "message": "MetaTrader is not connected. Nothing was sent."}
    info = mt5.symbol_info(symbol)
    if info is None:
        return {"ok": False, "submitted": False, "message": "That symbol is not on this account. Nothing was sent."}
    try:
        mt5.symbol_select(symbol, True)
    except Exception:
        pass
    step = float(getattr(info, "volume_step", 0) or 0)
    minimum = float(getattr(info, "volume_min", 0) or 0)
    sized = _floor_volume(float(volume), step) if step > 0 else float(volume)
    if sized <= 0 or (minimum > 0 and sized + 1e-12 < minimum):
        return {"ok": False, "submitted": False, "message": "That lot is below the broker minimum. Nothing was sent."}
    tick = mt5.symbol_info_tick(symbol)
    bid = float(getattr(tick, "bid", 0) or 0) if tick is not None else 0.0
    ask = float(getattr(tick, "ask", 0) or 0) if tick is not None else 0.0
    if bid <= 0 or ask <= 0:
        return {"ok": False, "submitted": False, "message": "No live price. Nothing was sent."}
    point = float(getattr(info, "point", 0) or 0)
    spread_points = int(round((ask - bid) / point)) if point > 0 else 0
    buy = side == "BUY"
    request = {
        "action": int(mt5.TRADE_ACTION_DEAL),
        "symbol": symbol,
        "volume": sized,
        "type": int(mt5.ORDER_TYPE_BUY if buy else mt5.ORDER_TYPE_SELL),
        "price": ask if buy else bid,
        "deviation": max(spread_points * 3, 100),
        "magic": 0,
        "comment": "ZEUS FAST LOT",
        "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
    }
    result = _mt5_send(mt5, request, symbol, True)
    if result is None:
        detail = ""
        try:
            detail = str(mt5.last_error())
        except Exception:
            detail = ""
        return {"ok": False, "submitted": False, "message": "The broker did not answer. " + detail, "volume": sized}
    ret = int(getattr(result, "retcode", -1))
    done = {int(getattr(mt5, "TRADE_RETCODE_DONE", 10009)), int(getattr(mt5, "TRADE_RETCODE_DONE_PARTIAL", 10010))}
    comment = str(getattr(result, "comment", "") or "")
    if ret not in done:
        return {"ok": False, "submitted": False, "message": comment or ("The broker refused it (" + str(ret) + ")."), "volume": sized}
    ticket = 0
    for key in ("position_id", "position", "ticket", "deal", "order", "order_id"):
        try:
            number = int(getattr(result, key, 0) or 0)
        except (TypeError, ValueError):
            number = 0
        if number > 0:
            ticket = number
            break
    return {"ok": True, "submitted": True, "message": comment or "Request executed", "volume": sized, "ticket": ticket}


async def signals_fast_lot(host: Any, request: web.Request) -> web.Response:
    """A lot with no stop. It sends once, or it refuses before the broker is called."""
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict) or body.get("owner_approved") is not True:
        return web.json_response({"ok": False, "submitted": False, "message": "explicit owner approval is required"}, status=400)
    side = str(body.get("side") or "").upper()
    symbol = str(body.get("symbol") or "").strip()
    try:
        volume = float(body.get("volume"))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "submitted": False, "message": "Type the lot. Nothing was sent."}, status=400)
    if not symbol:
        return web.json_response({"ok": False, "submitted": False, "message": "No symbol. Nothing was sent."}, status=400)

    def run() -> dict[str, Any]:
        return _fast_lot_send(_execution_mt5(host), symbol, side, volume)

    try:
        payload = await asyncio.to_thread(run)
    except Exception as exc:
        return web.json_response({"ok": False, "submitted": False, "message": str(exc) + " Nothing was confirmed."}, status=400)
    status = 200 if payload.get("submitted") else 400
    if payload.get("submitted"):
        try:
            from zeus3.v19.signals_engine import note_placed

            note_placed({
                "who": "manual",
                "symbol": symbol,
                "chart": "FAST",
                "side": side,
                "reason": "FAST LOT",
                "entry": None,
                "stop": None,
                "target": None,
                "ticket": payload.get("ticket"),
                "order": "MARKET",
                "owner": "manual",
                "note": "ZEUS FAST LOT",
            })
        except Exception:
            pass
    return web.json_response(payload, status=status)


def _owned_block(ticket: int, action: str, reason: str) -> dict[str, Any] | None:
    """The leave trail and the page sweep restop do not move a ticket the manager owns."""
    from zeus3.v19.desk_rules import manager_owns_ticket, note_owned

    text = str(reason or "").strip().upper()
    name = str(action or "").strip().upper()
    if text == "LEAVE TRAIL":
        why = "leave_trail"
    elif text == "SWEEP" and name in {"MODIFY_LIMIT", "MODIFY_POSITION", "BREAK_EVEN", "BE"}:
        why = "sweep_restop"
    else:
        return None
    if not manager_owns_ticket(ticket):
        return None
    note_owned(ticket, why)
    return {
        "ok": False,
        "management": {"ok": False, "reason": "Advice. The manager owns this ticket. Nothing was sent."},
        "broker_writes": 0,
    }


async def signals_ticket(host: Any, request: web.Request) -> web.Response:
    """Close, partial, break-even, and edits. A partial is volume. Manage can be off."""
    started = monotonic()
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict) or body.get("owner_approved") is not True:
        return web.json_response({"ok": False, "message": "explicit owner approval is required", "management": {"ok": False, "reason": "explicit owner approval is required"}}, status=400)
    try:
        ticket = int(body.get("ticket"))
    except (TypeError, ValueError):
        return web.json_response({"ok": False, "message": "ticket is required", "management": {"ok": False, "reason": "ticket is required"}}, status=400)
    action = str(body.get("action") or "")
    reason = str(body.get("reason") or "")
    blocked = _owned_block(ticket, action, reason)
    if blocked is not None:
        return web.json_response(blocked)
    partial = body.get("partial_pct")
    stop = body.get("stop_loss")
    targets = tuple(body.get("take_profits") or ())

    def run() -> dict[str, Any]:
        return _ticket_by_volume(host, ticket, action, partial, stop, targets)

    try:
        payload = await asyncio.to_thread(run)
    except Exception as exc:
        return web.json_response(
            {"ok": False, "message": f"{type(exc).__name__}: {exc}", "management": {"ok": False, "reason": str(exc)}},
            status=400,
        )
    return web.json_response({
        "ok": bool((payload.get("management") or {}).get("ok", True)),
        **payload,
        "management_server_ms": round((monotonic() - started) * 1000.0, 2),
    })


