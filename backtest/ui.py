"""
Live browser UI for the simulator.
Starts a local HTTP server, opens the browser, and streams simulation
events via Server-Sent Events (SSE). The simulator calls push_event()
to send each day's state; the browser animates it in real time.
"""
import json
import queue
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer


_event_queue: queue.Queue = queue.Queue()
_server: HTTPServer | None = None
_port: int = 0
_delete_callback = None  # set by simulator: fn(db_id: str) -> None


HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>rh-trade-agent · Live Simulation</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
:root {
  --bg:      #0b111e;
  --surf:    #0f1929;
  --surf2:   #162236;
  --brd:     #1e3254;
  --brd2:    #263d60;
  --amber:   #c8a84b;
  --amber-d: #7d6a2e;
  --amber-b: rgba(200,168,75,.08);
  --pos:     #4fc89a;
  --pos-d:   #2d7a5e;
  --neg:     #e05c6e;
  --muted:   #8299b8;
  --muted2:  #4f6480;
  --text:    #c8d8ec;
  --mono:    ui-monospace,'SF Mono',Menlo,monospace;
  --sans:    system-ui,-apple-system,sans-serif;
}
html,body { background:var(--bg); color:var(--text); font-family:var(--sans);
            font-size:13px; line-height:1.5; min-height:100vh; overflow-x:hidden; }

/* ── topbar ── */
.topbar { display:flex; align-items:center; justify-content:space-between;
          padding:10px 24px; border-bottom:1px solid var(--brd); background:var(--surf); }
.brand { font-family:var(--mono); font-size:11px; letter-spacing:.18em;
         color:var(--amber); text-transform:uppercase; }
.topbar-r { display:flex; align-items:center; gap:16px; }
.goal-pill { font-family:var(--mono); font-size:10px; letter-spacing:.1em;
             text-transform:uppercase; padding:3px 10px;
             background:var(--amber-b); border:1px solid var(--amber-d); color:var(--amber); }
.status-dot { width:8px; height:8px; border-radius:50%; background:var(--muted2);
              transition:background .3s; }
.status-dot.live { background:var(--pos); box-shadow:0 0 6px var(--pos); animation:pulse 1.5s infinite; }
.status-dot.done { background:var(--amber); box-shadow:none; }
@keyframes pulse { 0%,100%{opacity:1} 50%{opacity:.4} }

/* ── stat strip ── */
.stats { display:grid; grid-template-columns:repeat(6,1fr); border-bottom:1px solid var(--brd); }
.stat { padding:12px 18px; border-right:1px solid var(--brd); display:flex; flex-direction:column; gap:4px; }
.stat:last-child { border-right:none; }
.stat-lbl { font-family:var(--mono); font-size:9px; letter-spacing:.12em;
            text-transform:uppercase; color:var(--muted2); }
.stat-val { font-family:var(--mono); font-size:20px; font-variant-numeric:tabular-nums;
            line-height:1; transition:color .3s; }
.stat-val.pos { color:var(--pos); }
.stat-val.neg { color:var(--neg); }
.stat-val.amber { color:var(--amber); }
.stat-sub { font-family:var(--mono); font-size:10px; color:var(--muted2);
            font-variant-numeric:tabular-nums; }

/* ── main grid ── */
.main { display:grid; grid-template-columns:1fr 320px; border-bottom:1px solid var(--brd);
        min-height:420px; }
.chart-col { border-right:1px solid var(--brd); display:flex; flex-direction:column; }
.chart-head { display:flex; align-items:center; justify-content:space-between;
              padding:10px 20px; border-bottom:1px solid var(--brd); }
.slabel { font-family:var(--mono); font-size:9px; letter-spacing:.14em;
          text-transform:uppercase; color:var(--muted2); }
.legend { display:flex; gap:14px; align-items:center; }
.leg { display:flex; align-items:center; gap:5px; font-family:var(--mono);
       font-size:10px; color:var(--muted); }
.leg-sw { width:18px; height:2px; flex-shrink:0; }
#chart { width:100%; flex:1; display:block; cursor:crosshair; min-height:260px; }
.chart-hover { padding:4px 20px 8px; font-family:var(--mono); font-size:10px;
               color:var(--muted2); min-height:22px; }

/* ── right sidebar ── */
.sidebar { display:flex; flex-direction:column; }
.panel { border-bottom:1px solid var(--brd); }
.panel-head { padding:9px 14px; border-bottom:1px solid var(--brd);
              display:flex; justify-content:space-between; align-items:center; }
.pcount { font-family:var(--mono); font-size:10px; color:var(--muted2); }

/* positions */
.positions-body { padding:10px 14px; display:flex; flex-direction:column; gap:6px;
                  min-height:80px; max-height:180px; overflow-y:auto; }
.pos-chip { display:flex; align-items:center; justify-content:space-between;
            padding:6px 10px; border:1px solid var(--brd2); background:var(--surf2);
            font-family:var(--mono); font-size:11px; font-variant-numeric:tabular-nums;
            animation:slideIn .25s ease; }
@keyframes slideIn { from{opacity:0;transform:translateX(8px)} to{opacity:1;transform:none} }
.pos-chip.closing { animation:slideOut .3s ease forwards; }
@keyframes slideOut { to{opacity:0;transform:translateX(-8px)} }
.pos-ticker { color:var(--amber); font-weight:600; }
.pos-pnl.up { color:var(--pos); }
.pos-pnl.dn { color:var(--neg); }
.pos-hold { font-size:9px; color:var(--muted2); }
.no-positions { font-size:11px; color:var(--muted2); font-style:italic; padding:4px 0; }

/* config */
.cfg-body { padding:10px 14px; display:flex; flex-direction:column; gap:5px; }
.cfg-row { display:flex; justify-content:space-between; align-items:center;
           font-family:var(--mono); font-size:11px; }
.cfg-key { color:var(--muted2); }
.cfg-val { color:var(--text); font-variant-numeric:tabular-nums; }
.cfg-val.changed { color:var(--amber); animation:flash .6s ease; }
@keyframes flash { 0%{background:rgba(200,168,75,.25)} 100%{background:transparent} }

/* ── run history ── */
.history-wrap { border-bottom:1px solid var(--brd); overflow-x:auto; }
.history-head { display:flex; align-items:center; justify-content:space-between;
                padding:9px 20px; border-bottom:1px solid var(--brd); }
.run-tbl { width:100%; border-collapse:collapse; }
.run-tbl th { font-family:var(--mono); font-size:9px; letter-spacing:.1em; text-transform:uppercase;
              color:var(--muted2); padding:7px 14px; text-align:left; border-bottom:1px solid var(--brd);
              font-weight:400; white-space:nowrap; }
.run-tbl td { font-family:var(--mono); font-size:11px; padding:8px 14px;
              border-bottom:1px solid var(--brd); font-variant-numeric:tabular-nums;
              vertical-align:middle; white-space:nowrap; }
.run-tbl tr:last-child td { border-bottom:none; }
.run-tbl tr { animation:rowIn .4s ease; }
@keyframes rowIn { from{opacity:0;background:rgba(200,168,75,.08)} to{opacity:1;background:transparent} }
.rnum { display:inline-flex; width:22px; height:22px; align-items:center;
        justify-content:center; font-size:10px; font-weight:600; font-family:var(--mono); }
.run-tbl tr:hover td { background:var(--surf2); }

/* ── learnings ── */
.learnings-wrap { }
.learnings-head { display:flex; align-items:center; justify-content:space-between;
                  padding:9px 20px; border-bottom:1px solid var(--brd); }
.learnings-list { display:flex; flex-direction:column; max-height:180px; overflow-y:auto; }
.learning-item { padding:7px 16px; border-bottom:1px solid var(--brd); display:flex;
                 gap:10px; align-items:center; animation:learnIn .4s ease;
                 transition:background .15s; }
.learning-item:hover { background:var(--surf2); }
@keyframes learnIn { from{opacity:0;background:rgba(200,168,75,.1)} to{opacity:1;background:transparent} }
@keyframes learnOut { to{opacity:0;max-height:0;padding:0;border:none} }
.learning-item.removing { animation:learnOut .25s ease forwards; overflow:hidden; }
.learning-item:last-child { border-bottom:none; }
.learn-session { font-family:var(--mono); font-size:9px; letter-spacing:.1em;
                 text-transform:uppercase; flex-shrink:0; opacity:.7; }
.learn-text { font-size:11px; color:var(--muted); line-height:1.5; flex:1; }
.learn-del { background:none; border:none; color:var(--muted2); cursor:pointer;
             font-size:14px; line-height:1; padding:2px 4px; flex-shrink:0;
             opacity:0; transition:opacity .15s, color .15s; }
.learning-item:hover .learn-del { opacity:1; }
.learn-del:hover { color:var(--neg); }

/* ── footer ── */
.footer { padding:8px 24px; display:flex; gap:20px; flex-wrap:wrap; }
.footer-item { font-family:var(--mono); font-size:9px; color:var(--muted2);
               display:flex; gap:5px; }
.footer-item span { color:var(--muted); }
.safe-badge { padding:2px 7px; border:1px solid var(--pos-d); color:var(--pos);
              font-family:var(--mono); font-size:9px; letter-spacing:.06em; }

::-webkit-scrollbar { width:3px; }
::-webkit-scrollbar-track { background:var(--brd); }
::-webkit-scrollbar-thumb { background:var(--brd2); }
</style>
</head>
<body>

<!-- TOPBAR -->
<div class="topbar">
  <span class="brand">rh-trade-agent</span>
  <div class="topbar-r">
    <span id="day-label" style="font-family:var(--mono);font-size:10px;color:var(--muted2)">Waiting for simulation…</span>
    <span class="goal-pill">Goal $1,000,000</span>
    <div class="status-dot" id="status-dot"></div>
  </div>
</div>

<!-- STAT STRIP -->
<div class="stats">
  <div class="stat">
    <div class="stat-lbl">Balance</div>
    <div class="stat-val pos" id="s-balance">—</div>
    <div class="stat-sub" id="s-return">—</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Goal progress</div>
    <div class="stat-val amber" id="s-goal">—</div>
    <div class="stat-sub">of $1,000,000</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Run</div>
    <div class="stat-val" id="s-run">—</div>
    <div class="stat-sub" id="s-day">—</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Win rate</div>
    <div class="stat-val" id="s-wr">—</div>
    <div class="stat-sub" id="s-trades">—</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Open positions</div>
    <div class="stat-val amber" id="s-positions">0</div>
    <div class="stat-sub" id="s-pos-tickers">—</div>
  </div>
  <div class="stat">
    <div class="stat-lbl">Best run</div>
    <div class="stat-val pos" id="s-best">—</div>
    <div class="stat-sub" id="s-best-sub">—</div>
  </div>
</div>

<!-- MAIN GRID -->
<div class="main">
  <div class="chart-col">
    <div class="chart-head">
      <span class="slabel">Live equity curve</span>
      <div class="legend" id="legend">
        <div class="leg"><div class="leg-sw" style="background:#c8a84b"></div>Current run</div>
      </div>
    </div>
    <canvas id="chart"></canvas>
    <div class="chart-hover" id="hover-line">Hover to inspect</div>
  </div>

  <div class="sidebar">
    <!-- open positions -->
    <div class="panel">
      <div class="panel-head">
        <span class="slabel">Open positions</span>
        <span class="pcount" id="pos-count">0 held</span>
      </div>
      <div class="positions-body" id="positions-body">
        <div class="no-positions">No open positions yet</div>
      </div>
    </div>

    <!-- strategy config -->
    <div class="panel">
      <div class="panel-head">
        <span class="slabel">Strategy config</span>
        <span class="pcount" id="cfg-run-label">—</span>
      </div>
      <div class="cfg-body" id="cfg-body">
        <div class="cfg-row"><span class="cfg-key">conviction</span><span class="cfg-val" id="cfg-conviction">—</span></div>
        <div class="cfg-row"><span class="cfg-key">sharpe gate</span><span class="cfg-val" id="cfg-sharpe">—</span></div>
        <div class="cfg-row"><span class="cfg-key">position %</span><span class="cfg-val" id="cfg-pos-pct">—</span></div>
        <div class="cfg-row"><span class="cfg-key">min hold</span><span class="cfg-val" id="cfg-hold">—</span></div>
        <div class="cfg-row"><span class="cfg-key">max drawdown</span><span class="cfg-val" id="cfg-dd">—</span></div>
      </div>
    </div>
  </div>
</div>

<!-- RUN HISTORY -->
<div class="history-wrap">
  <div class="history-head">
    <span class="slabel">Run history</span>
    <span class="pcount" id="hist-count">0 runs</span>
  </div>
  <table class="run-tbl">
    <thead>
      <tr>
        <th>#</th><th>Period</th><th>Return</th><th>Win%</th><th>Trades</th>
        <th>Min hold</th><th>ST tax est.</th><th>LT tax est.</th><th>After-tax P&L</th><th>Final balance</th>
      </tr>
    </thead>
    <tbody id="run-tbody"></tbody>
  </table>
</div>

<!-- LEARNINGS -->
<div class="learnings-wrap">
  <div class="learnings-head">
    <span class="slabel">Learnings feed</span>
    <span class="pcount" id="learn-count">0 learnings</span>
  </div>
  <div class="learnings-list" id="learnings-list">
    <div class="learning-item">
      <span class="learn-run" style="color:var(--muted2)">—</span>
      <span class="learn-text">Learnings will appear after the first run completes.</span>
    </div>
  </div>
</div>

<!-- FOOTER -->
<div class="footer">
  <div class="footer-item"><span class="safe-badge">SAFE</span></div>
  <div class="footer-item">ROBINHOOD_ENABLED <span>false · simulation only</span></div>
  <div class="footer-item">stream <span id="stream-url">localhost</span></div>
</div>

<script>
// ── state ────────────────────────────────────────────────────────────────────
const RUN_COLORS = ['#4f6480','#7ab0d8','#c8a84b','#a78bfa','#4fc89a','#e05c6e'];
const TARGET = 1_000_000;

let allSeries = [];       // [{label, color, pts:[{i,v}]}]
let currentSeries = null;
let hoverFrac = null;
let positions = {};       // ticker → {shares, cost, open_date, entry_price}
let runCount = 0;
let learnCount = 0;
let totalTrades = 0, wins = 0;
let bestRun = null;
let prevCfg = {};
let dayIndex = 0;
let totalDays = 756;

// ── helpers ──────────────────────────────────────────────────────────────────
function fmt$(v) { return '$' + Number(v).toLocaleString('en-US',{minimumFractionDigits:0,maximumFractionDigits:0}); }
function fmtPct(v) { return (v>=0?'+':'')+Number(v).toFixed(2)+'%'; }
function fmtDate(d) { return d || '—'; }

function setEl(id, html) {
  const el = document.getElementById(id);
  if (el) el.innerHTML = html;
}
function setText(id, t) {
  const el = document.getElementById(id);
  if (el) el.textContent = t;
}

// ── canvas chart ─────────────────────────────────────────────────────────────
const canvas = document.getElementById('chart');
const hoverEl = document.getElementById('hover-line');

function drawChart(hFrac) {
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.offsetWidth, H = canvas.offsetHeight;
  if (!W || !H) return;
  canvas.width = W * dpr; canvas.height = H * dpr;
  const ctx = canvas.getContext('2d');
  ctx.scale(dpr, dpr);

  const PL=56, PR=16, PT=14, PB=24;
  const PW=W-PL-PR, PH=H-PT-PB;

  // Collect all points across series for scale
  const allPts = allSeries.flatMap(s=>s.pts.map(p=>p.v));
  if (currentSeries) allPts.push(...currentSeries.pts.map(p=>p.v));
  if (!allPts.length) return;

  const minV = Math.min(...allPts) - 200;
  const maxV = Math.max(...allPts) + 400;
  const rng = maxV - minV;
  const maxI = Math.max(...(allSeries.concat(currentSeries||[])).map(s=>s.pts.length), 1) - 1 || 1;

  const tx = (idx,total) => PL + (idx/(total||1)) * PW;
  const ty = v => PT + PH - ((v-minV)/rng)*PH;

  // Grid
  ctx.strokeStyle='#1e3254'; ctx.lineWidth=1;
  const gridStep = rng > 50000 ? 20000 : rng > 10000 ? 5000 : rng > 2000 ? 1000 : 500;
  for (let gv=Math.ceil(minV/gridStep)*gridStep; gv<=maxV; gv+=gridStep) {
    const gy=ty(gv);
    if (gy < PT || gy > PT+PH) continue;
    ctx.beginPath(); ctx.moveTo(PL,gy); ctx.lineTo(W-PR,gy); ctx.stroke();
    ctx.fillStyle='#4f6480'; ctx.font='9px ui-monospace,monospace'; ctx.textAlign='right';
    ctx.fillText(fmt$(gv), PL-4, gy+3);
  }

  // Draw completed series (faded)
  allSeries.forEach(s => {
    if (s.pts.length < 2) return;
    const n = s.pts.length;
    ctx.beginPath();
    s.pts.forEach((p,i) => {
      const x=tx(i,n-1), y=ty(p.v);
      i===0 ? ctx.moveTo(x,y) : ctx.lineTo(x,y);
    });
    ctx.strokeStyle=s.color+'88'; ctx.lineWidth=1.2; ctx.lineJoin='round'; ctx.stroke();
    // endpoint
    const last=s.pts[n-1];
    const ex=tx(n-1,n-1), ey=ty(last.v);
    ctx.beginPath(); ctx.arc(ex,ey,4,0,Math.PI*2); ctx.fillStyle='#0b111e'; ctx.fill();
    ctx.beginPath(); ctx.arc(ex,ey,3,0,Math.PI*2); ctx.fillStyle=s.color; ctx.fill();
  });

  // Draw current live series
  if (currentSeries && currentSeries.pts.length > 1) {
    const s=currentSeries, n=s.pts.length;
    // Area
    ctx.beginPath();
    s.pts.forEach((p,i) => { const x=tx(i,totalDays), y=ty(p.v); i===0?ctx.moveTo(x,y):ctx.lineTo(x,y); });
    ctx.lineTo(tx(n-1,totalDays),PT+PH); ctx.lineTo(tx(0,totalDays),PT+PH); ctx.closePath();
    ctx.fillStyle=s.color+'18'; ctx.fill();
    // Line
    ctx.beginPath();
    s.pts.forEach((p,i) => { const x=tx(i,totalDays), y=ty(p.v); i===0?ctx.moveTo(x,y):ctx.lineTo(x,y); });
    ctx.strokeStyle=s.color; ctx.lineWidth=2; ctx.lineJoin='round'; ctx.stroke();
    // Live endpoint dot (pulsing handled via redraw)
    const last=s.pts[n-1];
    const ex=tx(n-1,totalDays), ey=ty(last.v);
    ctx.beginPath(); ctx.arc(ex,ey,5,0,Math.PI*2); ctx.fillStyle='#0b111e'; ctx.fill();
    ctx.beginPath(); ctx.arc(ex,ey,3.5,0,Math.PI*2); ctx.fillStyle=s.color; ctx.fill();
  }

  // Hover crosshair
  if (hFrac !== null && currentSeries && currentSeries.pts.length > 1) {
    const n=currentSeries.pts.length;
    const hIdx=Math.round(hFrac*(n-1));
    const hx=tx(hIdx,totalDays);
    ctx.beginPath(); ctx.setLineDash([3,4]);
    ctx.moveTo(hx,PT); ctx.lineTo(hx,PT+PH);
    ctx.strokeStyle='#4f6480'; ctx.lineWidth=1; ctx.stroke(); ctx.setLineDash([]);
    const hy=ty(currentSeries.pts[hIdx].v);
    ctx.beginPath(); ctx.arc(hx,hy,4,0,Math.PI*2); ctx.fillStyle='#0b111e'; ctx.fill();
    ctx.beginPath(); ctx.arc(hx,hy,2.5,0,Math.PI*2); ctx.fillStyle=currentSeries.color; ctx.fill();
    const pt=currentSeries.pts[hIdx];
    hoverEl.textContent = `Day ${hIdx+1}  ${fmtDate(pt.date)}  ${fmt$(pt.v)}`;
  } else if (currentSeries && currentSeries.pts.length) {
    const last=currentSeries.pts[currentSeries.pts.length-1];
    hoverEl.textContent = `Latest: ${fmtDate(last.date)}  ${fmt$(last.v)}  · hover to inspect`;
  }
}

canvas.addEventListener('mousemove', e => {
  const rect=canvas.getBoundingClientRect();
  hoverFrac = Math.max(0,Math.min(1,(e.clientX-rect.left-56)/(rect.width-72)));
  drawChart(hoverFrac);
});
canvas.addEventListener('mouseleave', () => { hoverFrac=null; drawChart(null); });
window.addEventListener('resize', () => drawChart(hoverFrac));

// ── positions panel ──────────────────────────────────────────────────────────
function renderPositions() {
  const body = document.getElementById('positions-body');
  const tickers = Object.keys(positions);
  document.getElementById('pos-count').textContent = tickers.length + ' held';
  document.getElementById('s-positions').textContent = tickers.length;
  document.getElementById('s-pos-tickers').textContent = tickers.join(' · ') || '—';

  if (!tickers.length) {
    body.innerHTML = '<div class="no-positions">No open positions</div>';
    return;
  }
  body.innerHTML = '';
  tickers.forEach(ticker => {
    const pos = positions[ticker];
    const curPrice = pos.current_price || pos.entry_price;
    const pnl = (curPrice - pos.entry_price) * pos.shares;
    const pnlPct = pos.entry_price > 0
      ? ((curPrice - pos.entry_price) / pos.entry_price * 100).toFixed(1)
      : '0.0';
    const holdDays = pos.hold_days || 0;
    const chip = document.createElement('div');
    chip.className = 'pos-chip';
    chip.dataset.ticker = ticker;
    chip.innerHTML = `
      <span class="pos-ticker">${ticker}</span>
      <span class="pos-hold">${holdDays}d${holdDays >= 365 ? ' ★LT' : ''}</span>
      <span class="pos-pnl ${pnl >= 0 ? 'up' : 'dn'}">${pnl >= 0 ? '+' : ''}${fmt$(pnl)} (${pnlPct}%)</span>
    `;
    body.appendChild(chip);
  });
}

// ── config panel ─────────────────────────────────────────────────────────────
function renderConfig(cfg, runNum) {
  document.getElementById('cfg-run-label').textContent = `run ${runNum}`;
  const fields = {
    'cfg-conviction': cfg.min_buy_conviction,
    'cfg-sharpe': cfg.risk_min_sharpe,
    'cfg-pos-pct': cfg.risk_max_per_trade_pct ? cfg.risk_max_per_trade_pct + '%' : '—',
    'cfg-hold': cfg.min_hold_days != null ? (cfg.min_hold_days + 'd' + (cfg.min_hold_days >= 365 ? ' ★LT' : '')) : '0d',
    'cfg-dd': cfg.risk_max_drawdown_pct ? cfg.risk_max_drawdown_pct + '%' : '—',
  };
  Object.entries(fields).forEach(([id, val]) => {
    const el = document.getElementById(id);
    if (!el) return;
    const changed = prevCfg[id] !== undefined && prevCfg[id] !== String(val);
    el.textContent = val ?? '—';
    if (changed) { el.classList.add('changed'); setTimeout(()=>el.classList.remove('changed'), 800); }
    prevCfg[id] = String(val);
  });
}

// ── run history ──────────────────────────────────────────────────────────────
const RUN_BADGE_COLORS = ['rgba(79,100,128,.25)','rgba(122,176,216,.2)','rgba(200,168,75,.15)',
                           'rgba(167,139,250,.2)','rgba(79,200,154,.2)','rgba(224,92,110,.2)'];
function addRunRow(run, num) {
  const tbody = document.getElementById('run-tbody');
  const color = RUN_COLORS[(num-1) % RUN_COLORS.length];
  const bgColor = RUN_BADGE_COLORS[(num-1) % RUN_BADGE_COLORS.length];
  const ret = run.total_return_pct || 0;
  const desc = run.description || '';

  let stTax='—', ltTax='—', afterTax='—';
  try {
    if (desc.includes('ST gains')) {
      stTax = '$' + desc.split('tax ~$')[1].split(')')[0];
      ltTax = '$' + desc.split('tax ~$')[2].split(')')[0];
      afterTax = '$' + desc.split('Net after-tax: $')[1];
    }
  } catch(e) {}

  const tr = document.createElement('tr');
  tr.innerHTML = `
    <td><span class="rnum" style="background:${bgColor};color:${color}">${num}</span></td>
    <td style="color:var(--muted2)">${run.start_date||'—'} → ${run.end_date||'—'}</td>
    <td style="color:${ret>=0?'var(--pos)':'var(--neg)'}">${fmtPct(ret)}</td>
    <td>${(run.win_rate_pct||0).toFixed(1)}%</td>
    <td>${run.approved_trades||0} / <span style="color:var(--muted2)">${run.blocked_trades||0}</span></td>
    <td style="color:${(run.strategy_config?.min_hold_days||0)>=365?'var(--pos)':'var(--muted)'}">${run.strategy_config?.min_hold_days||0}d</td>
    <td style="color:var(--neg)">${stTax}</td>
    <td style="color:var(--pos)">${ltTax}</td>
    <td>${afterTax}</td>
    <td style="color:${ret>=0?'var(--pos)':'var(--neg)'}">${fmt$(run.final_balance||0)}</td>
  `;
  tbody.appendChild(tr);
  document.getElementById('hist-count').textContent = num + ' run' + (num!==1?'s':'');
}

// ── learnings ────────────────────────────────────────────────────────────────
const LEARN_COLORS = RUN_COLORS;
function addLearning(sessionNum, runNum, text, dbId) {
  learnCount++;
  document.getElementById('learn-count').textContent = learnCount + ' learnings';
  const list = document.getElementById('learnings-list');
  if (learnCount === 1) list.innerHTML = '';
  const color = LEARN_COLORS[((sessionNum || 1) - 1) % LEARN_COLORS.length];
  const label = sessionNum ? `S${sessionNum}·R${runNum}` : `Run ${runNum}`;
  const div = document.createElement('div');
  div.className = 'learning-item';
  div.dataset.dbId = dbId || '';
  div.innerHTML = `
    <span class="learn-session" style="color:${color}">${label}</span>
    <span class="learn-text">${text}</span>
    <button class="learn-del" title="Delete this learning" onclick="deleteLearning(this, '${dbId || ''}')">×</button>
  `;
  list.insertBefore(div, list.firstChild);
}

function deleteLearning(btn, dbId) {
  const item = btn.closest('.learning-item');
  item.classList.add('removing');
  setTimeout(() => item.remove(), 260);
  learnCount = Math.max(0, learnCount - 1);
  document.getElementById('learn-count').textContent = learnCount + ' learnings';
  if (!dbId) return;
  fetch('/delete-learning', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id: dbId }),
  }).catch(() => {});
}

// ── legend ───────────────────────────────────────────────────────────────────
function updateLegend() {
  const el = document.getElementById('legend');
  const all = allSeries.concat(currentSeries ? [currentSeries] : []);
  el.innerHTML = all.map(s =>
    `<div class="leg"><div class="leg-sw" style="background:${s.color}"></div>${s.label}</div>`
  ).join('');
}

// ── SSE event handler ─────────────────────────────────────────────────────────
function handleEvent(ev) {
  let data;
  try { data = JSON.parse(ev.data); } catch(e) { return; }
  const type = data.type;

  if (type === 'run_start') {
    runCount++;
    dayIndex = 0;
    totalDays = data.total_days || 756;
    const color = RUN_COLORS[(runCount-1) % RUN_COLORS.length];
    currentSeries = { label: `Run ${runCount}`, color, pts: [] };
    renderConfig(data.config || {}, runCount);
    updateLegend();
    document.getElementById('status-dot').className = 'status-dot live';
    setText('s-run', `${runCount} / ${data.total_runs || '?'}`);

  } else if (type === 'day') {
    dayIndex++;
    const balance = data.balance;
    if (currentSeries) {
      currentSeries.pts.push({ v: balance, date: data.date });
    }

    // Sync live position data (hold_days + current_price from simulator)
    if (data.positions) {
      // Remove positions that were closed
      Object.keys(positions).forEach(tk => {
        if (!data.positions[tk]) delete positions[tk];
      });
      // Update existing + add new
      Object.entries(data.positions).forEach(([tk, p]) => {
        if (!positions[tk]) {
          positions[tk] = { shares: p.shares, entry_price: p.entry_price, hold_days: p.hold_days };
        } else {
          positions[tk].hold_days = p.hold_days;
        }
        positions[tk].current_price = p.current_price;
      });
    }

    const startBal = data.start_balance || 5000;
    const ret = (balance - startBal) / startBal * 100;
    document.getElementById('s-balance').textContent = fmt$(balance);
    document.getElementById('s-balance').className = 'stat-val ' + (balance >= startBal ? 'pos' : 'neg');
    document.getElementById('s-return').textContent = fmtPct(ret);
    document.getElementById('s-goal').textContent = (balance / TARGET * 100).toFixed(2) + '%';
    setText('s-day', `Day ${dayIndex} / ${totalDays}`);
    document.getElementById('day-label').textContent = `${data.date || ''}  ·  Day ${dayIndex}/${totalDays}`;

    renderPositions();
    drawChart(hoverFrac);

    // Trades
    if (data.approved !== undefined) {
      document.getElementById('s-trades').textContent = `${data.approved} approved · ${data.blocked} blocked`;
    }

  } else if (type === 'trade') {
    const { ticker, action, shares, price, hold_days } = data;
    if (action === 'BUY') {
      positions[ticker] = { shares, entry_price: price, hold_days: 0 };
    } else if (action === 'SELL' && positions[ticker]) {
      // Animate close
      const chip = document.querySelector(`.pos-chip[data-ticker="${ticker}"]`);
      if (chip) {
        chip.classList.add('closing');
        setTimeout(() => { delete positions[ticker]; renderPositions(); }, 300);
      } else {
        delete positions[ticker];
      }
      if (data.pnl > 0) wins++;
      totalTrades++;
    }
    const wr = totalTrades > 0 ? (wins/totalTrades*100).toFixed(1) + '%' : '—';
    document.getElementById('s-wr').textContent = wr;

  } else if (type === 'run_complete') {
    // Archive current series
    if (currentSeries) { allSeries.push(currentSeries); currentSeries = null; }
    positions = {};
    renderPositions({});
    addRunRow(data.run, runCount);
    if (!bestRun || (data.run.total_return_pct > (bestRun.total_return_pct || 0))) {
      bestRun = data.run;
      document.getElementById('s-best').textContent = fmtPct(bestRun.total_return_pct || 0);
      document.getElementById('s-best-sub').textContent = fmt$(bestRun.final_balance || 0);
    }
    drawChart(hoverFrac);
    updateLegend();

  } else if (type === 'learning') {
    addLearning(data.session_number || runCount, data.run_number || runCount, data.text, data.db_id || null);

  } else if (type === 'config_update') {
    renderConfig(data.config, runCount + 1);

  } else if (type === 'done') {
    document.getElementById('status-dot').className = 'status-dot done';
    document.getElementById('day-label').textContent = 'Simulation complete';
    drawChart(null);
  }
}

// ── connect SSE ───────────────────────────────────────────────────────────────
const port = new URLSearchParams(location.search).get('port') || location.port || 7723;
document.getElementById('stream-url').textContent = `localhost:${port}`;

const es = new EventSource(`http://localhost:${port}/events`);
es.onopen = () => { document.getElementById('status-dot').className = 'status-dot live'; };
es.onmessage = handleEvent;
es.onerror = () => { document.getElementById('status-dot').className = 'status-dot'; };

// Redraw on resize
window.addEventListener('resize', () => drawChart(hoverFrac));
requestAnimationFrame(() => drawChart(null));
</script>
</body>
</html>
"""


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # suppress request logs

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            body = HTML.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body)

        elif self.path == "/events":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Connection", "keep-alive")
            self.end_headers()

            try:
                while True:
                    try:
                        payload = _event_queue.get(timeout=30)
                        if payload is None:
                            break
                        line = f"data: {json.dumps(payload)}\n\n"
                        self.wfile.write(line.encode())
                        self.wfile.flush()
                    except queue.Empty:
                        # Send a keepalive comment
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if self.path == "/delete-learning":
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            try:
                data = json.loads(body)
                db_id = data.get("id", "")
                if db_id:
                    # Delete from Supabase via the simulator's client (injected at start time)
                    if _delete_callback:
                        _delete_callback(db_id)
            except Exception:
                pass
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
        else:
            self.send_response(404)
            self.end_headers()

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def start(port: int = 7723) -> int:
    """Start the HTTP server in a background thread. Returns the port."""
    global _server, _port
    _port = port
    _server = HTTPServer(("127.0.0.1", port), _Handler)
    t = threading.Thread(target=_server.serve_forever, daemon=True)
    t.start()
    return port


def open_browser(port: int):
    webbrowser.open(f"http://localhost:{port}/?port={port}")


def push_event(payload: dict):
    """Send an event to all connected browser clients."""
    _event_queue.put(payload)


def set_delete_callback(fn):
    """Register a callable(db_id: str) that deletes a learning from the DB."""
    global _delete_callback
    _delete_callback = fn


def stop():
    global _server
    if _server:
        _event_queue.put(None)  # signal SSE handler to exit
        _server.shutdown()
        _server = None
