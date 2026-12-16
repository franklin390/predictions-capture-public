"""Self-contained operational dashboard served by the read-only WSGI API.

The page is a single dependency-free HTML document: no external scripts, fonts,
stylesheets or images are fetched, so it renders identically offline and never
makes a network call to anything but this API's own JSON routes. Charts are
hand-drawn inline SVG; theming is CSS custom properties; everything else is
vanilla ES2015+.

Data contract consumed (see capture/api/service.py):
  GET /api/summary
  GET /api/observability/<source>/endpoints?hours=<n>
  GET /api/observability/<source>/contracts
"""
from __future__ import annotations

DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>Predictions Capture · Operations</title>
<style>
/* ---- design tokens -------------------------------------------------- */
:root{
  --font:"Inter","SF Pro Text",system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  --mono:"SF Mono","JetBrains Mono",ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  --r-sm:8px; --r:12px; --r-lg:18px; --r-pill:999px;
  --sp:16px;
  --ease:cubic-bezier(.22,.61,.36,1);
  /* light palette (default) */
  --bg:#eef2f9; --bg-grad1:#e7edf8; --bg-grad2:#eef2f9;
  --surface:#ffffff; --surface-2:#f7f9fd; --surface-3:#eef2f8;
  --line:#e2e8f2; --line-soft:#edf1f7;
  --ink:#101a30; --ink-soft:#3a465f; --muted:#66748f; --faint:#9aa6bd;
  --brand:#4054ff; --brand-soft:#eaedff;
  --kalshi:#4b63ff; --poly:#0ea5a3;
  --ok:#0f9d6a; --ok-bg:#e2f7ee; --ok-ink:#0a6d4a;
  --bad:#e03b58; --bad-bg:#fde6ea; --bad-ink:#b21f3a;
  --warn:#c47d00; --warn-bg:#fdf1d8; --warn-ink:#8a5a00;
  --shadow-sm:0 1px 2px rgba(16,26,48,.06),0 1px 3px rgba(16,26,48,.05);
  --shadow:0 10px 30px -12px rgba(23,42,84,.22),0 2px 8px rgba(23,42,84,.06);
  --shadow-lg:0 24px 60px -20px rgba(23,42,84,.30);
  --ring:0 0 0 3px color-mix(in srgb,var(--brand) 22%,transparent);
  --skeleton:linear-gradient(90deg,var(--surface-3) 25%,var(--surface-2) 37%,var(--surface-3) 63%);
}
:root[data-theme="dark"]{
  color-scheme:dark;
  /* neutral black theme — no navy; brand hues survive only as data accents */
  --bg:#000000; --bg-grad1:#131315; --bg-grad2:#050506;
  --surface:#161618; --surface-2:#0f0f11; --surface-3:#202023;
  --line:#2a2a2e; --line-soft:#1d1d20;
  --ink:#f4f4f5; --ink-soft:#cbcbd0; --muted:#909097; --faint:#5d5d64;
  --brand:#8f9dff; --brand-soft:#191920;
  --kalshi:#8f9dff; --poly:#2dd4bf;
  --ok:#35d39a; --ok-bg:#0f2019; --ok-ink:#5fe0ad;
  --bad:#ff7a90; --bad-bg:#241318; --bad-ink:#ff9aab;
  --warn:#f5c451; --warn-bg:#241d10; --warn-ink:#f7d27a;
  --shadow-sm:0 1px 2px rgba(0,0,0,.5);
  --shadow:0 16px 40px -18px rgba(0,0,0,.8),0 2px 10px rgba(0,0,0,.55);
  --shadow-lg:0 30px 70px -24px rgba(0,0,0,.9);
}
:root[data-theme="dark"] body{
  background-color:#000;
  background-image:radial-gradient(1100px 640px at 50% -18%,#161619,transparent 70%),linear-gradient(180deg,#0a0a0b,#000);
}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{
  margin:0;min-height:100vh;font-family:var(--font);font-size:14px;line-height:1.5;
  color:var(--ink);background:var(--bg);
  background-image:radial-gradient(1200px 600px at 80% -10%,color-mix(in srgb,var(--kalshi) 12%,transparent),transparent 60%),radial-gradient(1000px 500px at 0% 0%,color-mix(in srgb,var(--poly) 10%,transparent),transparent 55%),linear-gradient(180deg,var(--bg-grad1),var(--bg-grad2));
  background-attachment:fixed;
  -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility;
}
button,input,select{font:inherit;color:inherit}
h1,h2,h3,p{margin:0}
a{color:inherit}
::selection{background:color-mix(in srgb,var(--brand) 30%,transparent)}

/* ---- layout --------------------------------------------------------- */
.shell{max-width:1320px;margin:0 auto;padding:clamp(16px,3vw,34px) clamp(14px,3vw,34px) 60px}
.topbar{display:flex;justify-content:space-between;align-items:flex-start;gap:20px;flex-wrap:wrap}
.brand-block{min-width:0}
.eyebrow{display:inline-flex;align-items:center;gap:8px;color:var(--brand);font-size:11px;font-weight:800;letter-spacing:.16em;text-transform:uppercase}
.eyebrow .spark{width:7px;height:7px;border-radius:50%;background:var(--brand);box-shadow:0 0 0 0 color-mix(in srgb,var(--brand) 60%,transparent);animation:pulse 2.4s var(--ease) infinite}
@keyframes pulse{0%{box-shadow:0 0 0 0 color-mix(in srgb,var(--brand) 55%,transparent)}70%{box-shadow:0 0 0 9px transparent}100%{box-shadow:0 0 0 0 transparent}}
h1.title{font-size:clamp(24px,3.4vw,32px);font-weight:800;letter-spacing:-.025em;line-height:1.08;margin:8px 0 4px}
.subtitle{display:flex;align-items:center;gap:8px;color:var(--muted);font-size:13px}
.live-dot{width:8px;height:8px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 3px var(--ok-bg);animation:pulse-ok 2s ease-in-out infinite}
.live-dot.stale{background:var(--warn);box-shadow:0 0 0 3px var(--warn-bg);animation:none}
.live-dot.down{background:var(--bad);box-shadow:0 0 0 3px var(--bad-bg);animation:none}
@keyframes pulse-ok{50%{opacity:.45}}

/* controls cluster */
.controls{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.icon-btn,.btn{display:inline-flex;align-items:center;justify-content:center;gap:7px;background:var(--surface);border:1px solid var(--line);border-radius:var(--r-sm);padding:9px 13px;font-weight:650;cursor:pointer;color:var(--ink-soft);box-shadow:var(--shadow-sm);transition:transform .12s var(--ease),border-color .18s,color .18s,background .18s}
.icon-btn{padding:9px;width:38px}
.icon-btn svg,.btn svg{width:16px;height:16px}
.btn:hover,.icon-btn:hover{border-color:color-mix(in srgb,var(--brand) 55%,var(--line));color:var(--brand);transform:translateY(-1px)}
.btn:active,.icon-btn:active{transform:translateY(0)}
.spin svg{animation:spin .8s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}

/* tabs */
.tabs{display:flex;gap:4px;margin:26px 0 18px;background:var(--surface-2);border:1px solid var(--line);border-radius:var(--r);padding:5px;box-shadow:var(--shadow-sm);position:relative;overflow-x:auto;scrollbar-width:none}
.tabs::-webkit-scrollbar{display:none}
.tab{position:relative;z-index:1;flex:1;min-width:110px;background:transparent;border:0;border-radius:var(--r-sm);padding:10px 14px;font-weight:700;color:var(--muted);cursor:pointer;display:inline-flex;align-items:center;justify-content:center;gap:8px;white-space:nowrap;transition:color .2s}
.tab .tdot{width:8px;height:8px;border-radius:50%;background:currentColor;opacity:.55}
.tab[data-view="kalshi"] .tdot{background:var(--kalshi);opacity:1}
.tab[data-view="polymarket"] .tdot{background:var(--poly);opacity:1}
.tab.active{color:var(--ink)}
.tab-ink{position:absolute;top:5px;bottom:5px;border-radius:var(--r-sm);background:var(--surface);box-shadow:var(--shadow);transition:left .32s var(--ease),width .32s var(--ease);z-index:0}

/* dropdowns */
.dropdown{position:relative}
.dd-trigger{display:inline-flex;align-items:center;gap:9px;background:var(--surface);border:1px solid var(--line);border-radius:var(--r-sm);padding:9px 12px;font-weight:650;color:var(--ink-soft);cursor:pointer;box-shadow:var(--shadow-sm);transition:border-color .16s,color .16s,box-shadow .16s}
.dd-trigger:hover{border-color:color-mix(in srgb,var(--brand) 45%,var(--line));color:var(--ink)}
.dd-trigger .lead{width:15px;height:15px;color:var(--muted);flex:none}
.dd-trigger .val{font-variant-numeric:tabular-nums;white-space:nowrap}
.dd-caret{width:13px;height:13px;color:var(--faint);transition:transform .2s var(--ease);flex:none}
.dropdown.open .dd-caret{transform:rotate(180deg)}
.dropdown.open .dd-trigger{border-color:var(--brand);box-shadow:var(--ring);color:var(--ink)}
.dd-menu{position:absolute;z-index:40;top:calc(100% + 7px);left:0;min-width:100%;width:max-content;background:var(--surface);border:1px solid var(--line);border-radius:var(--r);box-shadow:var(--shadow-lg);padding:6px;display:none;flex-direction:column;gap:2px}
.dd-menu.menu-right{left:auto;right:0}
.dropdown.open .dd-menu{display:flex;animation:pop .16s var(--ease)}
@keyframes pop{from{opacity:0;transform:translateY(-6px) scale(.98)}to{opacity:1;transform:none}}
.dd-menu button{display:flex;align-items:center;justify-content:space-between;gap:20px;background:transparent;border:0;border-radius:8px;padding:9px 11px;font-size:13px;font-weight:600;color:var(--ink-soft);cursor:pointer;text-align:left;white-space:nowrap;transition:background .14s,color .14s}
.dd-menu button:hover{background:var(--surface-2);color:var(--ink)}
.dd-menu button::after{content:"✓";font-weight:800;opacity:0;transition:opacity .14s}
.dd-menu button.active{color:var(--brand);background:color-mix(in srgb,var(--brand) 10%,transparent)}
.dd-menu button.active::after{opacity:1}

/* tooltips (page-wide, cursor-anchored, clip-safe) */
.tooltip{position:fixed;z-index:100;pointer-events:none;left:0;top:0;max-width:260px;background:var(--ink);color:var(--bg);font-size:12px;font-weight:600;line-height:1.4;padding:7px 10px;border-radius:9px;box-shadow:var(--shadow-lg);opacity:0;transform:translateY(3px);transition:opacity .12s,transform .12s}
.tooltip.on{opacity:1;transform:none}
:root[data-theme="dark"] .tooltip{background:#f4f4f5;color:#0b0b0d}

/* views */
.view{display:none;animation:rise .35s var(--ease)}
.view.active{display:block}
@keyframes rise{from{opacity:0;transform:translateY(8px)}to{opacity:1;transform:none}}

/* cards */
.grid-kpi{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
.grid-main{display:grid;grid-template-columns:1.6fr 1fr;gap:14px;margin-top:14px}
.card{position:relative;background:var(--surface);border:1px solid var(--line);border-radius:var(--r-lg);padding:18px;box-shadow:var(--shadow);transition:transform .18s var(--ease),box-shadow .18s}
.card.pad-lg{padding:20px 22px}
.kpi{overflow:hidden}
.kpi::before{content:"";position:absolute;inset:0 auto 0 0;width:3px;background:var(--accent,var(--brand));opacity:.9}
.kpi{--accent:var(--brand)}
.kpi.k-ok{--accent:var(--ok)} .kpi.k-bad{--accent:var(--bad)} .kpi.k-brand{--accent:var(--brand)} .kpi.k-warn{--accent:var(--warn)} .kpi.k-poly{--accent:var(--poly)} .kpi.k-kalshi{--accent:var(--kalshi)}
.kpi-top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
.kpi .label{color:var(--muted);font-size:12px;font-weight:650;letter-spacing:.01em}
.kpi-ic{width:32px;height:32px;border-radius:9px;display:grid;place-items:center;background:color-mix(in srgb,var(--accent) 14%,transparent);color:var(--accent);flex:none}
.kpi-ic svg{width:17px;height:17px}
.metric{font-size:30px;font-weight:800;letter-spacing:-.03em;margin-top:12px;font-variant-numeric:tabular-nums;line-height:1}
.kpi-foot{display:flex;align-items:center;gap:6px;margin-top:9px;color:var(--muted);font-size:12px;min-height:16px}
.trend{display:inline-flex;align-items:center;gap:3px;font-weight:700;font-size:11.5px;padding:2px 6px;border-radius:var(--r-pill)}
.trend.up{color:var(--ok-ink);background:var(--ok-bg)} .trend.flat{color:var(--muted);background:var(--surface-3)}
.spark{margin-top:2px;width:100%;height:26px;display:block}

.card-head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:16px}
.card-head h2{font-size:15px;font-weight:750;letter-spacing:-.01em}
.card-head .label{color:var(--muted);font-size:12px;font-weight:500;margin-top:3px}
.legend{display:flex;gap:14px;flex-wrap:wrap}
.legend button{display:inline-flex;align-items:center;gap:6px;background:transparent;border:0;cursor:pointer;color:var(--muted);font-size:12px;font-weight:600;padding:0;transition:opacity .16s}
.legend button.off{opacity:.38;text-decoration:line-through}
.legend .dot{width:9px;height:9px;border-radius:3px}

/* select */
.select{position:relative}
.select select{appearance:none;-webkit-appearance:none;background:var(--surface-2);border:1px solid var(--line);border-radius:var(--r-sm);padding:8px 32px 8px 12px;font-weight:600;color:var(--ink-soft);cursor:pointer;max-width:220px;outline:0;transition:border-color .16s}
.select select:hover{border-color:color-mix(in srgb,var(--brand) 45%,var(--line))}
.select select:focus-visible{border-color:var(--brand);box-shadow:var(--ring)}
.select::after{content:"";position:absolute;right:12px;top:50%;width:8px;height:8px;border-right:2px solid var(--faint);border-bottom:2px solid var(--faint);transform:translateY(-70%) rotate(45deg);pointer-events:none}

/* chart */
.chart-wrap{position:relative}
.chart{width:100%;height:270px;display:block;overflow:visible}
.chart-tip{position:absolute;pointer-events:none;opacity:0;transform:translate(-50%,-8px);transition:opacity .12s;background:var(--surface);border:1px solid var(--line);border-radius:10px;box-shadow:var(--shadow-lg);padding:9px 12px;font-size:12px;min-width:120px;z-index:5}
.chart-tip.on{opacity:1}
.chart-tip .tt-time{color:var(--muted);font-size:11px;font-weight:600;margin-bottom:6px}
.chart-tip .tt-row{display:flex;align-items:center;gap:7px;justify-content:space-between}
.chart-tip .tt-row+.tt-row{margin-top:3px}
.chart-tip .tt-k{display:inline-flex;align-items:center;gap:6px;color:var(--ink-soft)}
.chart-tip .tt-k .dot{width:8px;height:8px;border-radius:3px}
.chart-tip .tt-v{font-weight:800;font-variant-numeric:tabular-nums}
.chart-empty{display:grid;place-items:center;height:270px;color:var(--muted);text-align:center;gap:10px}
.chart-empty svg{width:34px;height:34px;color:var(--faint)}

/* posture / health lists */
.rows{display:flex;flex-direction:column;gap:2px;max-height:420px;overflow:auto;margin:-4px -6px;padding:4px 6px}
.rows::-webkit-scrollbar{width:8px}.rows::-webkit-scrollbar-thumb{background:var(--line);border-radius:8px}
.prow{display:flex;align-items:center;gap:12px;padding:11px 10px;border-radius:10px;transition:background .14s}
.prow:hover{background:var(--surface-2)}
.prow+.prow{border-top:1px solid var(--line-soft)}
.prow .body{min-width:0;flex:1}
.prow .ep{font-family:var(--mono);font-size:12.5px;font-weight:600;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.prow .sub{color:var(--muted);font-size:12px;margin-top:2px}
.prow .num{text-align:right;font-variant-numeric:tabular-nums;font-weight:700;font-size:13px}
.prow .num small{display:block;color:var(--muted);font-weight:500;font-size:11px;margin-top:1px}

/* status pill */
.status{display:inline-flex;align-items:center;gap:5px;font-size:10.5px;font-weight:800;letter-spacing:.04em;text-transform:uppercase;border-radius:var(--r-pill);padding:3px 9px 3px 7px;white-space:nowrap}
.status::before{content:"";width:6px;height:6px;border-radius:50%;background:currentColor}
.status.succeeded{color:var(--ok-ink);background:var(--ok-bg)}
.status.failed{color:var(--bad-ink);background:var(--bad-bg)}
.status.running{color:var(--warn-ink);background:var(--warn-bg)}
.status.running::before{animation:pulse-ok 1.1s ease-in-out infinite}

/* tables */
.table-card{margin-top:14px;overflow:hidden}
.table-wrap{overflow-x:auto;margin:0 -2px}
table{width:100%;border-collapse:collapse;font-size:13px;min-width:640px}
thead th{position:sticky;top:0;text-align:left;color:var(--muted);font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;padding:0 12px 12px;border-bottom:1px solid var(--line);background:var(--surface);white-space:nowrap}
th.sortable{cursor:pointer;user-select:none}
th.sortable:hover{color:var(--ink)}
th .arrow{opacity:0;margin-left:4px;font-size:9px}
th.sorted .arrow{opacity:1}
th.num,td.num{text-align:right;font-variant-numeric:tabular-nums}
tbody td{padding:13px 12px;border-bottom:1px solid var(--line-soft);white-space:nowrap}
tbody tr{transition:background .12s}
tbody tr:hover{background:var(--surface-2)}
tbody tr:last-child td{border-bottom:0}
td.ep{font-family:var(--mono);font-size:12.5px;color:var(--ink)}
.bar{position:relative;height:6px;border-radius:6px;background:var(--surface-3);overflow:hidden;min-width:70px;margin-top:5px}
.bar>span{position:absolute;inset:0 auto 0 0;border-radius:6px;background:linear-gradient(90deg,var(--accent,var(--brand)),color-mix(in srgb,var(--accent,var(--brand)) 55%,transparent))}

/* compliance chips */
.chips{display:flex;flex-wrap:wrap;gap:10px}
.chip{display:flex;align-items:center;gap:10px;background:var(--surface-2);border:1px solid var(--line);border-radius:var(--r);padding:11px 14px}
.chip .n{font-size:20px;font-weight:800;font-variant-numeric:tabular-nums;letter-spacing:-.02em}
.chip .meta{line-height:1.25}
.chip .cls{font-weight:700;font-size:12.5px}
.chip .jur{color:var(--muted);font-size:11.5px}
.sev{display:inline-block;font-size:10px;font-weight:800;text-transform:uppercase;letter-spacing:.04em;padding:2px 7px;border-radius:var(--r-pill)}
.sev.high,.sev.critical{color:var(--bad-ink);background:var(--bad-bg)}
.sev.medium{color:var(--warn-ink);background:var(--warn-bg)}
.sev.low,.sev.info{color:var(--muted);background:var(--surface-3)}

/* empty + skeleton */
.empty{display:grid;place-items:center;gap:10px;padding:34px 18px;text-align:center;color:var(--muted)}
.empty svg{width:30px;height:30px;color:var(--faint)}
.empty .h{font-weight:650;color:var(--ink-soft)}
.sk{border-radius:8px;background:var(--skeleton);background-size:400% 100%;animation:sheen 1.4s ease infinite}
@keyframes sheen{0%{background-position:100% 0}100%{background-position:-100% 0}}
.sk-line{height:12px;margin:8px 0}
.sk-metric{height:30px;width:60%;margin-top:12px}

/* banners */
.banner{display:none;align-items:center;gap:12px;border-radius:var(--r);padding:13px 16px;margin-bottom:16px;font-weight:600;border:1px solid}
.banner.show{display:flex}
.banner.err{color:var(--bad-ink);background:var(--bad-bg);border-color:color-mix(in srgb,var(--bad) 30%,transparent)}
.banner svg{width:18px;height:18px;flex:none}

.footnote{margin-top:26px;color:var(--muted);font-size:12px;line-height:1.6;display:flex;align-items:flex-start;gap:9px;max-width:820px}
.footnote svg{width:15px;height:15px;flex:none;margin-top:2px;color:var(--faint)}
.source-head{display:flex;align-items:center;gap:11px;margin:2px 0 16px}
.source-head .badge{width:34px;height:34px;border-radius:10px;display:grid;place-items:center;color:#fff}
.source-head.kalshi .badge{background:linear-gradient(135deg,var(--kalshi),color-mix(in srgb,var(--kalshi) 60%,#111))}
.source-head.polymarket .badge{background:linear-gradient(135deg,var(--poly),color-mix(in srgb,var(--poly) 60%,#111))}
.source-head .badge svg{width:18px;height:18px}
.source-head h2{font-size:19px;font-weight:800;letter-spacing:-.02em}
.source-head .label{color:var(--muted);font-size:12.5px}

/* responsive */
@media(max-width:1000px){.grid-main{grid-template-columns:1fr}.grid-kpi{grid-template-columns:repeat(2,1fr)}}
@media(max-width:640px){
  .topbar{flex-direction:column}.controls{width:100%;justify-content:flex-end}
  .grid-kpi{grid-template-columns:repeat(2,1fr);gap:10px}
  .metric{font-size:25px}.card{padding:15px}
  .controls{justify-content:flex-start;flex-wrap:wrap}
  h1.title{font-size:23px}
}
@media(max-width:420px){.grid-kpi{grid-template-columns:1fr}}
@media(prefers-reduced-motion:reduce){*{animation-duration:.001ms!important;transition-duration:.001ms!important}}
</style>
</head>
<body>
<main class="shell">
  <header class="topbar">
    <div class="brand-block">
      <div class="eyebrow"><span class="spark"></span>Compliance intelligence · read-only</div>
      <h1 class="title">Capture operations</h1>
      <div class="subtitle"><span class="live-dot" id="live"></span><span id="updated">Connecting to the local pipeline…</span></div>
    </div>
    <div class="controls">
      <div class="dropdown" id="range-dd">
        <button class="dd-trigger" id="range-trigger" type="button" data-tip="Choose the chart time window" aria-haspopup="listbox" aria-expanded="false">
          <svg class="lead" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/></svg>
          <span class="val" id="range-label">Last 7 days</span>
          <svg class="dd-caret" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>
        </button>
        <div class="dd-menu menu-right" id="range-controls" role="listbox" aria-label="Chart period">
          <button data-hours="1" role="option">Last hour</button>
          <button data-hours="3" role="option">Last 3 hours</button>
          <button data-hours="6" role="option">Last 6 hours</button>
          <button data-hours="12" role="option">Last 12 hours</button>
          <button data-hours="24" role="option">Last 24 hours</button>
          <button data-hours="72" role="option">Last 3 days</button>
          <button data-hours="120" role="option">Last 5 days</button>
          <button data-hours="168" role="option">Last 7 days</button>
        </div>
      </div>
      <div class="dropdown" id="tz-dd">
        <button class="dd-trigger" id="tz-trigger" type="button" data-tip="Choose the displayed timezone" aria-haspopup="listbox" aria-expanded="false">
          <svg class="lead" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3a14 14 0 000 18M12 3a14 14 0 010 18"/></svg>
          <span class="val" id="tz-label">GMT−3</span>
          <svg class="dd-caret" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9l6 6 6-6"/></svg>
        </button>
        <div class="dd-menu menu-right" id="tz-controls" role="listbox" aria-label="Timezone">
          <button data-tz="America/Sao_Paulo" role="option" data-tip="Brazil local time (GMT−03:00)">GMT−3</button>
          <button data-tz="UTC" role="option" data-tip="Universal time (GMT+00:00)">GMT+0</button>
        </div>
      </div>
      <button class="icon-btn" id="theme-toggle" type="button" data-tip="Switch light / dark theme" aria-label="Toggle theme"></button>
      <button class="icon-btn" id="refresh" type="button" data-tip="Refresh data now" aria-label="Refresh data">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 11-2.6-6.4M21 4v4h-4"/></svg>
      </button>
    </div>
  </header>

  <nav class="tabs" id="tabs" aria-label="Dashboard views">
    <span class="tab-ink" id="tab-ink"></span>
    <button class="tab active" data-view="executive"><span class="tdot"></span>Executive</button>
    <button class="tab" data-view="kalshi"><span class="tdot"></span>Kalshi</button>
    <button class="tab" data-view="polymarket"><span class="tdot"></span>Polymarket</button>
  </nav>

  <div class="banner err" id="error-banner">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 9v4m0 4h.01M10.3 3.9L1.8 18a2 2 0 001.7 3h17a2 2 0 001.7-3L14.7 3.9a2 2 0 00-3.4 0z"/></svg>
    <span id="error-text"></span>
  </div>

  <!-- EXECUTIVE ------------------------------------------------------- -->
  <section id="executive" class="view active">
    <div class="grid-kpi" id="executive-kpis"></div>
    <div class="grid-main">
      <article class="card pad-lg">
        <div class="card-head">
          <div><h2 id="executive-chart-title">Captured snapshots · last 7 days</h2><div class="label">Run records across both sources, accumulated by hour</div></div>
          <div class="legend" id="executive-legend"></div>
        </div>
        <div class="chart-wrap"><svg class="chart" id="executive-chart" preserveAspectRatio="none"></svg><div class="chart-tip" id="executive-tip"></div></div>
      </article>
      <article class="card pad-lg">
        <div class="card-head"><div><h2>Integration health</h2><div class="label">Latest completed endpoint run</div></div></div>
        <div class="rows" id="health-list"></div>
      </article>
    </div>
    <article class="card pad-lg" style="margin-top:14px">
      <div class="card-head"><div><h2>Compliance signal</h2><div class="label">Latest classifications and evidence across both sources</div></div></div>
      <div id="compliance"></div>
    </article>
  </section>

  <!-- KALSHI ---------------------------------------------------------- -->
  <section id="kalshi" class="view">
    <div class="source-head kalshi">
      <span class="badge"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 17l6-6 4 4 8-8"/></svg></span>
      <div><h2>Kalshi capture</h2><div class="label">US regulated exchange · raw market snapshots</div></div>
    </div>
    <div class="grid-kpi" id="kalshi-kpis"></div>
    <div class="grid-main">
      <article class="card pad-lg">
        <div class="card-head"><div><h2 id="kalshi-chart-title">All endpoint volume · last 7 days</h2><div class="label">Rows written, accumulated by hour</div></div>
          <div class="select"><select id="kalshi-endpoint-filter" aria-label="Kalshi endpoint chart"><option value="">All endpoints</option></select></div></div>
        <div class="chart-wrap"><svg class="chart" id="kalshi-chart" preserveAspectRatio="none"></svg><div class="chart-tip" id="kalshi-tip"></div></div>
      </article>
      <article class="card pad-lg"><div class="card-head"><div><h2>Capture posture</h2><div class="label">Endpoint-level execution health</div></div></div><div class="rows" id="kalshi-posture"></div></article>
    </div>
    <div class="card table-card pad-lg">
      <div class="card-head"><div><h2>Endpoints</h2><div class="label">Latest execution and all-time operational counters</div></div></div>
      <div class="table-wrap"><table id="kalshi-table"></table></div>
    </div>
    <div id="kalshi-contracts"></div>
  </section>

  <!-- POLYMARKET ------------------------------------------------------ -->
  <section id="polymarket" class="view">
    <div class="source-head polymarket">
      <span class="badge"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 3a9 9 0 010 18M3 12h18"/></svg></span>
      <div><h2>Polymarket capture</h2><div class="label">On-chain prediction markets · raw market snapshots</div></div>
    </div>
    <div class="grid-kpi" id="polymarket-kpis"></div>
    <div class="grid-main">
      <article class="card pad-lg">
        <div class="card-head"><div><h2 id="polymarket-chart-title">All endpoint volume · last 7 days</h2><div class="label">Rows written, accumulated by hour</div></div>
          <div class="select"><select id="polymarket-endpoint-filter" aria-label="Polymarket endpoint chart"><option value="">All endpoints</option></select></div></div>
        <div class="chart-wrap"><svg class="chart" id="polymarket-chart" preserveAspectRatio="none"></svg><div class="chart-tip" id="polymarket-tip"></div></div>
      </article>
      <article class="card pad-lg"><div class="card-head"><div><h2>Capture posture</h2><div class="label">Endpoint-level execution health</div></div></div><div class="rows" id="polymarket-posture"></div></article>
    </div>
    <div class="card table-card pad-lg">
      <div class="card-head"><div><h2>Endpoints</h2><div class="label">Latest execution and all-time operational counters</div></div></div>
      <div class="table-wrap"><table id="polymarket-table"></table></div>
    </div>
    <div id="polymarket-contracts"></div>
  </section>

  <p class="footnote">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 11v5m0-8h.01"/></svg>
    Auto-refreshes every 10 seconds. Metrics derive solely from the local append-only capture and operation logs; opening this page never queries Kalshi or Polymarket.
  </p>
</main>

<script>
"use strict";
/* ---------- helpers -------------------------------------------------- */
const $=(s,r=document)=>r.querySelector(s), $$=(s,r=document)=>[...r.querySelectorAll(s)];
const NF=new Intl.NumberFormat();
const fmt=n=>NF.format(Number(n||0));
const compact=n=>{n=Number(n||0);return n>=1e6?(n/1e6).toFixed(1).replace(/\.0$/,'')+'M':n>=1e4?(n/1e3).toFixed(1).replace(/\.0$/,'')+'k':NF.format(n)};
const esc=v=>String(v??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const COLOR={kalshi:'var(--kalshi)',polymarket:'var(--poly)'};
const rangeLabels={1:'last hour',3:'last 3 hours',6:'last 6 hours',12:'last 12 hours',24:'last 24 hours',72:'last 3 days',120:'last 5 days',168:'last 7 days'};

let hours=Number(localStorage.getItem('predictions-chart-hours')||168);
if(!rangeLabels[hours])hours=168;
let timezone=localStorage.getItem('predictions-timezone')||'America/Sao_Paulo';
const seriesOff={kalshi:false,polymarket:false};
let lastData=null, tableState={kalshi:{key:'endpoint',dir:1},polymarket:{key:'endpoint',dir:1}};

function ago(v){return v?new Intl.DateTimeFormat('pt-BR',{dateStyle:'short',timeStyle:'medium',timeZone:timezone}).format(new Date(v)):'—';}
function clock(v){return v?new Intl.DateTimeFormat('pt-BR',{hour:'2-digit',minute:'2-digit',timeZone:timezone}).format(new Date(v)):'';}
function daylabel(v){return v?new Intl.DateTimeFormat('pt-BR',{day:'2-digit',month:'short',timeZone:timezone}).format(new Date(v)):'';}
function relative(v){if(!v)return '—';const s=(Date.now()-new Date(v).getTime())/1000;if(s<0)return 'just now';if(s<60)return Math.floor(s)+'s ago';if(s<3600)return Math.floor(s/60)+'m ago';if(s<86400)return Math.floor(s/3600)+'h ago';return Math.floor(s/86400)+'d ago';}
function statusOf(r){return r.status==='failed'||r.error?'failed':r.finished_at?'succeeded':'running';}
function statusTip(e){const s=statusOf(e);if(s==='failed')return 'Last run failed'+(e.error?' — '+e.error:'')+' · '+ago(e.finished_at||e.started_at);if(s==='running')return 'Run in progress since '+ago(e.started_at);return 'Last run succeeded · '+ago(e.finished_at||e.started_at);}
function pill(e){const s=statusOf(e);return `<span class="status ${s}" data-tip="${esc(statusTip(e))}">${s}</span>`;}
async function api(p){const r=await fetch(p);if(!r.ok){let m=r.statusText;try{m=(JSON.parse(await r.text()).error)||m}catch(e){}throw new Error(m);}return r.json();}

const ICON={
  snapshots:'<path d="M4 7h16M4 12h16M4 17h10"/>',
  endpoints:'<path d="M4 6h16v12H4z"/><path d="M8 3v3m8-3v3M4 10h16"/>',
  ok:'<path d="M20 6L9 17l-5-5"/>',
  bad:'<path d="M18 6L6 18M6 6l12 12"/>',
  evidence:'<path d="M9 12l2 2 4-4"/><path d="M12 3l7 4v5c0 5-3 8-7 9-4-1-7-4-7-9V7z"/>',
  contract:'<path d="M14 2H6a2 2 0 00-2 2v16a2 2 0 002 2h12a2 2 0 002-2V8z"/><path d="M14 2v6h6M9 15h6"/>'
};
const icon=k=>'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'+ICON[k]+'</svg>';

/* ---------- KPI cards ------------------------------------------------ */
function kpi(o){
  return `<article class="card kpi ${o.cls||'k-brand'}"${o.tip?` data-tip="${esc(o.tip)}"`:''}>
    <div class="kpi-top"><span class="label">${esc(o.label)}</span><span class="kpi-ic">${icon(o.icon)}</span></div>
    <div class="metric" data-count="${Number(o.value)||0}">${fmt(o.value)}</div>
    <div class="kpi-foot">${o.foot||''}</div>
    ${o.spark?`<svg class="spark" viewBox="0 0 120 26" preserveAspectRatio="none">${o.spark}</svg>`:''}
  </article>`;
}
function sparkPath(vals,color){
  if(!vals||vals.length<2)return '';
  const mx=Math.max(1,...vals),W=120,H=26,step=W/(vals.length-1);
  const pts=vals.map((v,i)=>[i*step,H-2-(v/mx)*(H-4)]);
  const d=pts.map((p,i)=>(i?'L':'M')+p[0].toFixed(1)+' '+p[1].toFixed(1)).join(' ');
  const area=d+` L${W} ${H} L0 ${H} Z`;
  const id='sg'+Math.random().toString(36).slice(2,7);
  return `<defs><linearGradient id="${id}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${color}" stop-opacity=".35"/><stop offset="1" stop-color="${color}" stop-opacity="0"/></linearGradient></defs>
    <path d="${area}" fill="url(#${id})"/><path d="${d}" fill="none" stroke="${color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>`;
}
let introDone=false;
function countUp(){
  // Animate 0->value once, on the first paint only. Later refreshes keep the
  // value that kpi() already rendered, so steady-state polling never flickers.
  if(introDone)return;introDone=true;
  $$('.metric[data-count]').forEach(el=>{
    const target=Number(el.dataset.count)||0;el.removeAttribute('data-count');
    if(target===0){el.textContent='0';return;}
    const dur=650,t0=performance.now();
    (function step(t){const p=Math.min(1,(t-t0)/dur),e=1-Math.pow(1-p,3);el.textContent=fmt(Math.round(target*e));if(p<1)requestAnimationFrame(step);})(t0);
  });
}

/* ---------- chart ---------------------------------------------------- */
/* Draws overlaid cumulative area+line series positioned on a real time axis,
   with gridlines, axis labels and a shared hover tooltip. */
function drawChart(svgId,tipId,rows,opts={}){
  const svg=$(svgId),tip=$(tipId),wrap=svg.parentNode;
  const W=760,H=270,padL=44,padR=14,padT=14,padB=26;
  svg.setAttribute('viewBox',`0 0 ${W} ${H}`);
  const active=(opts.sources||['kalshi','polymarket']).filter(s=>!seriesOff[s]);
  const bySource={};
  (rows||[]).forEach(r=>{(bySource[r.source]??=[]).push(r);});
  Object.values(bySource).forEach(a=>a.sort((x,y)=>new Date(x.bucket)-new Date(y.bucket)));

  // build cumulative series with numeric time x
  const series=[];let tMin=Infinity,tMax=-Infinity,vMax=1;
  Object.entries(bySource).forEach(([s,arr])=>{
    if(!active.includes(s))return;
    let acc=0;const pts=arr.map(r=>{acc+=Number(r.snapshots)||0;const t=new Date(r.bucket).getTime();tMin=Math.min(tMin,t);tMax=Math.max(tMax,t);vMax=Math.max(vMax,acc);return{t,v:acc,raw:Number(r.snapshots)||0};});
    if(pts.length)series.push({source:s,pts,color:COLOR[s]||'var(--brand)'});
  });

  if(!series.length||!isFinite(tMin)){
    svg.innerHTML='';
    wrap.querySelector('.chart-empty')?.remove();
    const e=document.createElement('div');e.className='chart-empty';
    e.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M3 3v18h18"/><path d="M7 15l4-4 3 3 5-6"/></svg><div>No capture history in this window yet</div>';
    wrap.appendChild(e);tip.classList.remove('on');return;
  }
  wrap.querySelector('.chart-empty')?.remove();
  if(tMax===tMin)tMax=tMin+3600000;
  const nice=niceMax(vMax);
  const X=t=>padL+((t-tMin)/(tMax-tMin))*(W-padL-padR);
  const Y=v=>padT+(1-v/nice)*(H-padT-padB);

  // gridlines + y labels
  let g='';const ticks=4;
  for(let i=0;i<=ticks;i++){const v=nice*i/ticks,y=Y(v);
    g+=`<line x1="${padL}" y1="${y.toFixed(1)}" x2="${W-padR}" y2="${y.toFixed(1)}" stroke="var(--line)" stroke-width="1" ${i?'stroke-dasharray="2 4"':''}/>`;
    g+=`<text x="${padL-8}" y="${(y+3.5).toFixed(1)}" text-anchor="end" font-size="10" fill="var(--faint)">${compact(v)}</text>`;
  }
  // x labels (~5)
  const spanH=(tMax-tMin)/3600000, useDay=spanH>36;
  const xt=5;for(let i=0;i<=xt;i++){const t=tMin+(tMax-tMin)*i/xt,x=X(t);
    g+=`<text x="${x.toFixed(1)}" y="${H-8}" text-anchor="${i===0?'start':i===xt?'end':'middle'}" font-size="10" fill="var(--faint)">${useDay?daylabel(t):clock(t)}</text>`;
  }

  // series paths
  let paths='';series.forEach(se=>{
    const line=se.pts.map((p,i)=>(i?'L':'M')+X(p.t).toFixed(1)+' '+Y(p.v).toFixed(1)).join(' ');
    const gid='cg'+se.source;
    const area=line+` L${X(se.pts[se.pts.length-1].t).toFixed(1)} ${Y(0).toFixed(1)} L${X(se.pts[0].t).toFixed(1)} ${Y(0).toFixed(1)} Z`;
    paths+=`<defs><linearGradient id="${gid}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${se.color}" stop-opacity=".28"/><stop offset="1" stop-color="${se.color}" stop-opacity="0"/></linearGradient></defs>`;
    paths+=`<path d="${area}" fill="url(#${gid})"/>`;
    paths+=`<path d="${line}" fill="none" stroke="${se.color}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" style="filter:drop-shadow(0 4px 8px color-mix(in srgb,${se.color} 40%,transparent))"/>`;
    paths+=se.pts.map(p=>`<circle cx="${X(p.t).toFixed(1)}" cy="${Y(p.v).toFixed(1)}" r="2.6" fill="var(--surface)" stroke="${se.color}" stroke-width="2"/>`).join('');
  });
  const cursor=`<line id="${svg.id}-cursor" x1="0" y1="${padT}" x2="0" y2="${H-padB}" stroke="var(--brand)" stroke-width="1" stroke-dasharray="3 3" opacity="0"/>`;
  svg.innerHTML=g+paths+cursor;

  // hover interaction — snap to nearest bucket time
  const allT=[...new Set(series.flatMap(s=>s.pts.map(p=>p.t)))].sort((a,b)=>a-b);
  const cursorEl=$('#'+svg.id+'-cursor');
  function move(ev){
    const box=svg.getBoundingClientRect(),relX=(ev.clientX-box.left)/box.width*W;
    let best=allT[0];for(const t of allT)if(Math.abs(X(t)-relX)<Math.abs(X(best)-relX))best=t;
    const cx=X(best);cursorEl.setAttribute('x1',cx);cursorEl.setAttribute('x2',cx);cursorEl.setAttribute('opacity','1');
    const rowsHtml=series.map(se=>{const p=se.pts.reduce((a,b)=>Math.abs(b.t-best)<Math.abs(a.t-best)?b:a);
      return `<div class="tt-row"><span class="tt-k"><span class="dot" style="background:${se.color}"></span>${se.source[0].toUpperCase()+se.source.slice(1)}</span><span class="tt-v">${fmt(p.v)}</span></div>`;}).join('');
    tip.innerHTML=`<div class="tt-time">${useDay?daylabel(best)+' · ':''}${clock(best)}</div>${rowsHtml}`;
    tip.classList.add('on');
    const px=cx/W*box.width;tip.style.left=Math.max(60,Math.min(box.width-60,px))+'px';tip.style.top='6px';
  }
  svg.onmousemove=move;
  svg.onmouseleave=()=>{tip.classList.remove('on');cursorEl.setAttribute('opacity','0');};
}
function niceMax(v){const p=Math.pow(10,Math.floor(Math.log10(v)));const f=v/p;const n=f<=1?1:f<=2?2:f<=5?5:10;return n*p;}

/* ---------- source view (kalshi / polymarket) ----------------------- */
function sourceView(source,summary,obs){
  const eps=obs.endpoints||[];
  const snap=(summary.raw_snapshots||[]).reduce((a,x)=>a+(Number(x.snapshots)||0),0);
  const good=eps.filter(e=>statusOf(e)==='succeeded').length;
  const bad=eps.filter(e=>statusOf(e)==='failed').length;
  const totalFail=eps.reduce((a,e)=>a+(Number(e.failures)||0),0);
  const totalAtt=eps.reduce((a,e)=>a+(Number(e.attempts)||0),0);
  const reliability=totalAtt?Math.round((1-totalFail/totalAtt)*100):100;
  const spark=(obs.history||[]).map(h=>Number(h.snapshots)||0);

  $('#'+source+'-kpis').innerHTML=
    kpi({label:'Captured snapshots',value:snap,icon:'snapshots',cls:'k-'+source,tip:`Total raw ${source} market snapshots stored, all time`,foot:`<span class="muted">across ${eps.length} endpoints</span>`,spark:sparkPath(spark,COLOR[source])})+
    kpi({label:'Endpoints observed',value:eps.length,icon:'endpoints',cls:'k-brand',tip:`Distinct ${source} capture endpoints seen in the operation log`,foot:`<span class="muted">${rangeLabels[hours]}</span>`})+
    kpi({label:'Healthy endpoints',value:good,icon:'ok',cls:'k-ok',tip:`Endpoints whose most recent run succeeded · ${reliability}% of all attempts succeeded`,foot:`<span class="trend ${bad?'flat':'up'}">${reliability}% reliable</span><span class="muted">all-time</span>`})+
    kpi({label:'Failed endpoints',value:bad,icon:'bad',cls:bad?'k-bad':'k-ok',tip:`Endpoints whose most recent run failed · ${fmt(totalFail)} failed attempts all time`,foot:`<span class="muted">${fmt(totalFail)} failed attempts</span>`});

  // chart + endpoint filter
  const filter=$('#'+source+'-endpoint-filter'),prev=filter.value;
  filter.innerHTML='<option value="">All endpoints</option>'+eps.map(e=>`<option value="${esc(e.endpoint)}">${esc(e.endpoint)}</option>`).join('');
  if([...filter.options].some(o=>o.value===prev))filter.value=prev;
  const draw=()=>{const ep=filter.value;
    const data=ep?(obs.endpoint_history||[]).filter(x=>x.endpoint===ep):(obs.history||[]);
    drawChart('#'+source+'-chart','#'+source+'-tip',data,{sources:[source]});
    $('#'+source+'-chart-title').textContent=(ep?ep:'All endpoint volume')+' · '+rangeLabels[hours];};
  filter.onchange=draw;draw();

  // posture list
  $('#'+source+'-posture').innerHTML=eps.length?eps.map(e=>
    `<div class="prow"><span class="status ${statusOf(e)}" data-tip="${esc(statusTip(e))}">${statusOf(e)}</span>
      <div class="body"><div class="ep">${esc(e.endpoint)}</div><div class="sub">${relative(e.finished_at||e.started_at)} · ${fmt(e.rows_written)} rows</div></div>
      <div class="num" data-tip="Total snapshots captured from this endpoint">${fmt(e.snapshots)}<small>snapshots</small></div></div>`).join('')
    :emptyState('No endpoint run has been stored yet.','Runs appear here after the first capture.');

  renderTable(source,eps);
}

function renderTable(source,eps){
  const cols=[
    {k:'endpoint',t:'Endpoint',cls:'ep'},{k:'status',t:'Status'},{k:'last',t:'Last run'},
    {k:'rows_written',t:'Rows',num:1},{k:'attempts',t:'Attempts',num:1},
    {k:'failures',t:'Failures',num:1},{k:'snapshots',t:'Total snapshots',num:1}
  ];
  const st=tableState[source];
  const rows=[...eps].sort((a,b)=>{
    let x,y;
    if(st.key==='status'){x=statusOf(a);y=statusOf(b);}
    else if(st.key==='last'){x=new Date(a.finished_at||a.started_at||0);y=new Date(b.finished_at||b.started_at||0);}
    else{x=a[st.key];y=b[st.key];}
    if(typeof x==='string')return st.dir*x.localeCompare(y);
    return st.dir*((x||0)-(y||0));
  });
  const maxSnap=Math.max(1,...eps.map(e=>Number(e.snapshots)||0));
  const head='<thead><tr>'+cols.map(c=>`<th class="${c.num?'num ':''}sortable ${st.key===c.k?'sorted':''}" data-k="${c.k}" data-tip="Sort by ${esc(c.t.toLowerCase())}">${c.t}<span class="arrow">${st.dir>0?'▲':'▼'}</span></th>`).join('')+'</tr></thead>';
  const body='<tbody>'+(rows.length?rows.map(e=>{const s=statusOf(e);const w=Math.round((Number(e.snapshots)||0)/maxSnap*100);
    return `<tr><td class="ep">${esc(e.endpoint)}</td><td>${pill(e)}</td><td data-tip="Most recent run">${ago(e.finished_at||e.started_at)}</td>
      <td class="num" data-tip="Rows written by the last run">${fmt(e.rows_written)}</td><td class="num" data-tip="Total run attempts, all time">${fmt(e.attempts)}</td>
      <td class="num"${Number(e.failures)>0?` style="color:var(--bad-ink)" data-tip="${fmt(e.failures)} failed attempts, all time"`:''}>${fmt(e.failures)}</td>
      <td class="num" data-tip="${fmt(e.snapshots)} snapshots captured, all time">${fmt(e.snapshots)}<div class="bar" style="--accent:${COLOR[source]}"><span style="width:${w}%"></span></div></td></tr>`;}).join('')
    :`<tr><td colspan="7">${emptyState('No endpoint run has been stored yet.','')}</td></tr>`)+'</tbody>';
  const table=$('#'+source+'-table');table.innerHTML=head+body;
  $$('th.sortable',table).forEach(th=>th.onclick=()=>{const k=th.dataset.k;if(st.key===k)st.dir*=-1;else{st.key=k;st.dir=1;}renderTable(source,eps);});
}

function emptyState(h,s){return `<div class="empty"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M3 7h18M3 12h18M3 17h12"/></svg><div class="h">${esc(h)}</div>${s?`<div>${esc(s)}</div>`:''}</div>`;}

/* ---------- executive ------------------------------------------------ */
function executive(sum,all){
  const sources=sum.sources||[];
  const snaps=sources.reduce((a,s)=>a+(s.raw_snapshots||[]).reduce((x,r)=>x+(Number(r.snapshots)||0),0),0);
  const endpoints=Object.values(all).flatMap(o=>o.endpoints||[]);
  const failed=endpoints.filter(e=>statusOf(e)==='failed').length;
  const running=endpoints.filter(e=>statusOf(e)==='running').length;
  const kSnap=(all.kalshi.history||[]).map(h=>Number(h.snapshots)||0);
  const pSnap=(all.polymarket.history||[]).map(h=>Number(h.snapshots)||0);
  const merged=[];const L=Math.max(kSnap.length,pSnap.length);for(let i=0;i<L;i++)merged.push((kSnap[i]||0)+(pSnap[i]||0));

  $('#executive-kpis').innerHTML=
    kpi({label:'Total snapshots',value:snaps,icon:'snapshots',cls:'k-brand',tip:'Every raw market snapshot captured from Kalshi and Polymarket, all time',foot:'<span class="muted">Kalshi + Polymarket</span>',spark:sparkPath(merged,'var(--brand)')})+
    kpi({label:'Endpoints observed',value:endpoints.length,icon:'endpoints',cls:'k-kalshi',tip:`Capture endpoints seen across both sources${running?` · ${running} running right now`:''}`,foot:running?`<span class="trend flat">${running} running now</span>`:'<span class="muted">all idle</span>'})+
    kpi({label:'Endpoints failed',value:failed,icon:'bad',cls:failed?'k-bad':'k-ok',tip:'Endpoints whose most recent run failed — worth investigating',foot:failed?'<span class="muted">needs attention</span>':'<span class="trend up">all healthy</span>'})+
    kpi({label:'Evidence packages',value:sum.evidence_packages_total,icon:'evidence',cls:'k-poly',tip:'Tamper-evident, hash-verified evidence bundles generated by the pipeline',foot:'<span class="muted">tamper-evident bundles</span>'});

  renderExecLegend();
  drawExecChart(all);

  $('#health-list').innerHTML=endpoints.length?endpoints.slice().sort((a,b)=>new Date(b.finished_at||b.started_at||0)-new Date(a.finished_at||a.started_at||0)).map(e=>
    `<div class="prow"><span class="status ${statusOf(e)}" data-tip="${esc(statusTip(e))}">${statusOf(e)}</span>
      <div class="body"><div class="ep"><span style="color:${COLOR[e.source]};font-weight:800">${esc(e.source)}</span> · ${esc(e.endpoint)}</div>
      <div class="sub">${relative(e.finished_at||e.started_at)} · ${fmt(e.rows_written)} rows</div></div></div>`).join('')
    :emptyState('Waiting for the first capture run.','');

  const c=sum.detections_by_classification||[];
  $('#compliance').innerHTML=c.length?`<div class="chips">`+c.map(x=>`<div class="chip" data-tip="${esc(fmt(x.markets)+' markets classified '+x.classification+' for '+x.jurisdiction)}"><span class="n">${fmt(x.markets)}</span><div class="meta"><div class="cls">${esc(x.classification)}</div><div class="jur">${esc(x.jurisdiction)}</div></div></div>`).join('')+`</div>`
    :emptyState('No classifications have been generated yet.','Run the detection pipeline to populate this.');
}
function renderExecLegend(){
  $('#executive-legend').innerHTML=['kalshi','polymarket'].map(s=>`<button data-series="${s}" class="${seriesOff[s]?'off':''}" data-tip="${seriesOff[s]?'Show':'Hide'} the ${s[0].toUpperCase()+s.slice(1)} series"><span class="dot" style="background:${COLOR[s]}"></span>${s[0].toUpperCase()+s.slice(1)}</button>`).join('');
  $$('#executive-legend button').forEach(b=>b.onclick=()=>{const s=b.dataset.series;seriesOff[s]=!seriesOff[s];renderExecLegend();if(lastData)drawExecChart({kalshi:lastData.k,polymarket:lastData.p});});
}
function drawExecChart(all){
  drawChart('#executive-chart','#executive-tip',Object.values(all).flatMap(o=>o.history||[]),{sources:['kalshi','polymarket']});
}

/* ---------- contract watch ------------------------------------------ */
function contractView(source,data){
  const box=$('#'+source+'-contracts');
  const changes=data.recent_changes||[];
  const readiness=data.execution_readiness||{};
  box.innerHTML=`<article class="card pad-lg" style="margin-top:14px">
    <div class="card-head"><div><h2>API contract watch</h2><div class="label">${fmt(data.capturable_operations)} documented GETs · ${fmt(readiness.ready||0)} ready now · ${fmt(readiness.blocked_configuration||0)} need configuration · ${fmt(readiness.blocked_discovery||0)} need discovery · ${fmt(readiness.blocked_query_seed||0)} need parameter policy · ${fmt(data.inventory_only_operations)} mutations inventory-only</div></div>
      <span class="kpi-ic" style="--accent:var(--brand);background:var(--brand-soft);color:var(--brand)">${icon('contract')}</span></div>`+
    (changes.length?`<div class="table-wrap"><table><thead><tr><th>Endpoint</th><th>Change</th><th>Severity</th><th>Detected</th></tr></thead><tbody>`+
      changes.slice(0,10).map(c=>`<tr${c.summary?` data-tip="${esc(c.summary)}"`:''}><td class="ep">${esc(c.endpoint)}</td><td>${esc(c.kind)}</td><td><span class="sev ${esc((c.severity||'').toLowerCase())}">${esc(c.severity||'—')}</span></td><td>${ago(c.detected_at)}</td></tr>`).join('')+
      `</tbody></table></div>`
    :`<div class="empty" style="padding:24px"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M20 6L9 17l-5-5"/></svg><div class="h">No contract drift</div><div>No changes detected after the current baseline.</div></div>`)+
    `</article>`;
}

/* ---------- load ----------------------------------------------------- */
function setLive(state){const el=$('#live');el.className='live-dot'+(state==='stale'?' stale':state==='down'?' down':'');
  el.setAttribute('data-tip',state==='down'?'Offline — cannot reach the API':state==='stale'?'Data is more than a minute old':'Live — data is fresh');}
function skeleton(){
  const sk=n=>Array.from({length:n},()=>'<article class="card kpi"><div class="kpi-top"><span class="label sk sk-line" style="width:90px"></span></div><div class="sk sk-metric"></div></article>').join('');
  ['executive','kalshi','polymarket'].forEach(v=>{const el=$('#'+v+'-kpis');if(el&&!el.children.length)el.innerHTML=sk(4);});
}
async function load(){
  try{
    const [s,k,p,kc,pc]=await Promise.all([
      api('/api/summary'),
      api('/api/observability/kalshi/endpoints?hours='+hours),
      api('/api/observability/polymarket/endpoints?hours='+hours),
      api('/api/observability/kalshi/contracts'),
      api('/api/observability/polymarket/contracts')
    ]);
    lastData={s,k,p,kc,pc};
    const by=Object.fromEntries((s.sources||[]).map(x=>[x.source,x]));
    sourceView('kalshi',by.kalshi||{},k);
    sourceView('polymarket',by.polymarket||{},p);
    contractView('kalshi',kc);contractView('polymarket',pc);
    executive(s,{kalshi:k,polymarket:p});
    $('#executive-chart-title').textContent='Captured snapshots · '+rangeLabels[hours];
    countUp();
    $('#error-banner').classList.remove('show');
    const age=(Date.now()-new Date(s.generated_at).getTime())/1000;
    setLive(age>60?'stale':'ok');
    $('#updated').textContent='Last refreshed '+ago(s.generated_at);
  }catch(e){
    setLive('down');
    $('#error-text').textContent='Unable to load monitoring data — '+e.message;
    $('#error-banner').classList.add('show');
    $('#updated').textContent='Connection interrupted';
  }
}

/* ---------- chrome / controls --------------------------------------- */
function setTheme(v){
  document.documentElement.dataset.theme=v;
  $('#theme-toggle').innerHTML=v==='dark'
    ?'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4l1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>'
    :'<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.8A9 9 0 1111.2 3a7 7 0 009.8 9.8z"/></svg>';
  $('#theme-toggle').setAttribute('aria-pressed',v==='dark');
  localStorage.setItem('predictions-theme',v);
  if(lastData)requestAnimationFrame(()=>{const by=Object.fromEntries((lastData.s.sources||[]).map(x=>[x.source,x]));sourceView('kalshi',by.kalshi||{},lastData.k);sourceView('polymarket',by.polymarket||{},lastData.p);executive(lastData.s,{kalshi:lastData.k,polymarket:lastData.p});countUp();});
}
function moveTabInk(){const t=$('.tab.active'),ink=$('#tab-ink');if(!t)return;ink.style.left=t.offsetLeft+'px';ink.style.width=t.offsetWidth+'px';}
function syncRange(){
  $$('#range-controls button').forEach(b=>{const on=Number(b.dataset.hours)===hours;b.classList.toggle('active',on);if(on)$('#range-label').textContent=b.textContent;});
}
function syncTz(){
  $$('#tz-controls button').forEach(b=>{const on=b.dataset.tz===timezone;b.classList.toggle('active',on);if(on)$('#tz-label').textContent=b.textContent;});
}

/* ---------- dropdowns ------------------------------------------------ */
function closeDropdowns(except){
  $$('.dropdown.open').forEach(d=>{if(d!==except){d.classList.remove('open');d.querySelector('.dd-trigger').setAttribute('aria-expanded','false');}});
}
function setupDropdown(id,onPick){
  const dd=$('#'+id),trig=dd.querySelector('.dd-trigger'),menu=dd.querySelector('.dd-menu');
  trig.onclick=e=>{e.stopPropagation();const willOpen=!dd.classList.contains('open');closeDropdowns(dd);dd.classList.toggle('open',willOpen);trig.setAttribute('aria-expanded',willOpen);};
  menu.querySelectorAll('button').forEach(b=>b.onclick=e=>{e.stopPropagation();dd.classList.remove('open');trig.setAttribute('aria-expanded','false');onPick(b);});
}

/* ---------- tooltips (cursor-anchored, immune to card overflow) ------ */
function initTooltips(){
  const box=document.createElement('div');box.className='tooltip';box.setAttribute('role','tooltip');document.body.appendChild(box);
  let cur=null;
  const hide=()=>{cur=null;box.classList.remove('on');};
  function show(el){
    const t=el.getAttribute('data-tip');if(!t){hide();return;}
    cur=el;box.textContent=t;box.classList.add('on');
    const r=el.getBoundingClientRect(),b=box.getBoundingClientRect();
    let x=r.left+r.width/2-b.width/2;x=Math.max(8,Math.min(innerWidth-b.width-8,x));
    let y=r.top-b.height-9;if(y<8)y=r.bottom+9;
    box.style.left=x+'px';box.style.top=y+'px';
  }
  document.addEventListener('mouseover',e=>{const el=e.target.closest('[data-tip]');if(el&&el!==cur)show(el);});
  document.addEventListener('mouseout',e=>{const el=e.target.closest('[data-tip]');if(el&&(!e.relatedTarget||!el.contains(e.relatedTarget)))hide();});
  document.addEventListener('mousedown',hide);
  addEventListener('scroll',hide,true);addEventListener('blur',hide);
}

function boot(){
  const theme=localStorage.getItem('predictions-theme')||(matchMedia('(prefers-color-scheme: dark)').matches?'dark':'light');
  setTheme(theme);
  $$('.tab').forEach(b=>b.onclick=()=>{$$('.tab,.view').forEach(x=>x.classList.remove('active'));b.classList.add('active');$('#'+b.dataset.view).classList.add('active');moveTabInk();});
  moveTabInk();addEventListener('resize',moveTabInk);
  setupDropdown('range-dd',b=>{hours=Number(b.dataset.hours);localStorage.setItem('predictions-chart-hours',hours);syncRange();load();});
  setupDropdown('tz-dd',b=>{timezone=b.dataset.tz;localStorage.setItem('predictions-timezone',timezone);syncTz();if(lastData)load();});
  document.addEventListener('click',()=>closeDropdowns(null));
  document.addEventListener('keydown',e=>{if(e.key==='Escape')closeDropdowns(null);});
  syncRange();syncTz();
  $('#theme-toggle').onclick=()=>setTheme(document.documentElement.dataset.theme==='dark'?'light':'dark');
  $('#refresh').onclick=()=>{const b=$('#refresh');b.classList.add('spin');load().finally(()=>setTimeout(()=>b.classList.remove('spin'),500));};
  initTooltips();
  skeleton();load();
}
boot();
setInterval(load,10000);
</script>
</body>
</html>"""
