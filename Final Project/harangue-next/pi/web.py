#!/usr/bin/env python3
"""Harangue web page: status, the day's transcript, a live view, and the morning review.

The digest is a separate review surface. Automatic projection is restricted to
opted-in, marked facts matching trusted local configuration.

Only the Pi itself and devices on the owner's private Tailscale network may
connect (config: allowed_networks). The page shows everything the device
transcribed, so it must not be reachable from a campus or cafe network.

    python pi/web.py --config config.json
"""
import argparse
import ipaddress
from datetime import timedelta

from flask import Flask, abort, jsonify, redirect, render_template_string, request, url_for, send_from_directory
from jinja2 import DictLoader
import night

from common import (MODES, Store, is_stale, load_config, microphone_state, next_wake,
                    now, parse_iso, read_json, read_jsonl)

LIVE_LINES = 200  # the live page keeps this many of the newest lines

PAGE = """<!doctype html>
{% set live = request.endpoint == 'live' %}
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{% block title %}Archive{% endblock %} | Harangue</title>
<style>
:root { --ink:#172c39; --soft:#556976; --line:#d9e0e1; --bg:#fafbf9; --blue:#164eca; --mist:#e8efff;
  --mono:ui-monospace,"Cascadia Mono",Consolas,monospace;
  font:16px/1.5 "Segoe UI Variable","Segoe UI",system-ui,"Noto Sans CJK SC","Droid Sans Fallback",sans-serif;
  color:var(--ink); background:var(--bg) }
* { box-sizing:border-box }
body, h1, h2, p, ol, form { margin:0 }
[hidden] { display:none !important }
.shell { width:min(1152px,92%); margin:auto }
header { background:white; border-bottom:1px solid var(--line) }
header .shell, .brand, nav, .row, #mic { display:flex; align-items:center; gap:8px }
header .shell { gap:22px; min-height:75px }
.brand { font-size:1.45rem; letter-spacing:-.06em; font-weight:740; color:inherit; text-decoration:none }
.brand svg { width:1.55em; height:1.55em; color:var(--blue) }
nav { gap:0 }
a { color:var(--blue); text-underline-offset:3px }
button, nav a, .link { display:inline-flex; align-items:center; justify-content:center; gap:7px;
  padding:0 12px; min-height:42px; border-radius:7px; border:1px solid transparent;
  font:inherit; font-size:.9rem; font-weight:600; color:inherit; text-decoration:none }
button { background:white; border-color:#c8d2d5; cursor:pointer }
button:disabled { opacity:.47; cursor:default }
nav a, .link { color:var(--soft) }
nav a[aria-current] { color:var(--blue); background:var(--mist) }
button:enabled:hover, nav a:hover, .link:hover { background:#e7edee }
.keep, #start:enabled { color:white; background:var(--blue); border-color:var(--blue) }
.keep:enabled:hover, #start:enabled:hover { background:#093ca8 }
.danger { color:#953b20 }
:focus-visible { outline:3px solid #d57425; outline-offset:3px }
.row { flex-wrap:wrap }
.grow { flex:1; min-width:0 }
.mic-holder { margin-left:auto; text-align:right; min-width:0 }
#mic { justify-content:flex-end; font-size:.85rem; font-weight:650; white-space:nowrap }
#mic::before { content:""; width:9px; height:9px; border-radius:50%; background:#738593 }
#mic[data-state=on] { color:#14664d }
#mic[data-state=on]::before { background:#11835b; box-shadow:0 0 0 4px #e0f5ea }
#mic[data-state=unknown]::before, #mic[data-state=error]::before { background:#bd6022 }
#mic-detail { font-size:.82rem; color:var(--soft) }
main { padding:46px 0 60px }
h1 { font-size:clamp(2rem,4.2vw,3.45rem); font-weight:620; line-height:1.13; letter-spacing:-.052em }
h2 { font-size:1.15rem; font-weight:630; letter-spacing:-.02em; margin:30px 0 12px }
.lead { margin:12px 0 24px; color:var(--soft); max-width:72ch }
.soft { color:var(--soft); font-size:.91rem }
.tag { display:inline-block; width:fit-content; padding:3px 8px; font-size:.8rem; font-weight:580;
  border-radius:5px; color:#415868; background:#ebf0f3; white-space:nowrap }
.sample { color:#894311; background:#fff0da }
time { color:var(--soft); font-family:var(--mono); font-size:.93rem; white-space:nowrap }
.day, .line { display:grid; gap:12px; grid-template-columns:8rem minmax(0,1fr); align-items:baseline;
  border-top:1px solid var(--line); padding:16px 0; overflow-wrap:anywhere }
.day { grid-template-columns:11rem minmax(0,1fr) auto; align-items:center }
.day > div > a { font-weight:600 }
.line.marked { background:var(--mist) }
.line span { white-space:pre-wrap }
.panel { padding:22px; background:white; border:1px solid var(--line); border-radius:12px; margin-bottom:16px }
.panel h2 { margin:0 0 8px }
.panel > .row { margin-top:14px }
textarea { display:block; width:100%; resize:vertical; margin:10px 0; padding:12px;
  font:inherit; border:1px solid #bdcbd1; border-radius:7px; background:var(--bg); color:inherit }
.kept { border-left:4px solid #11835b }
.dropped { border-left:4px solid #953b20 }
@media (max-width:800px) {
  header .shell { gap:10px; flex-wrap:wrap; padding:10px 0 }
  .brand { font-size:1.16rem; gap:5px }
  main { padding-top:24px }
  nav { order:3; width:100%; gap:4px }
  nav a { min-height:36px; padding:0 7px }
  #mic-detail { display:block; max-width:46vw }
  .day { grid-template-columns:1fr auto; gap:5px }
  .day .soft { grid-column:1/-1; grid-row:2 }
  .panel { padding:16px }
}
@media (max-width:520px) {
  .line { grid-template-columns:1fr; gap:5px; padding:12px 0 }
  .day { grid-template-columns:1fr }
  .day .soft { grid-row:auto }
}
{% block style %}{% endblock %}
</style></head>
<body>
<header>
  <div class="shell">
    {% if live %}<span class="brand">{% else %}<a class="brand" href="{{ url_for('home') }}">{% endif %}
      <svg viewBox="0 0 32 32" aria-hidden="true" stroke="currentColor" stroke-linecap="round" stroke-width="2.4">
        <path d="M3 13v6m5-11v16m5-21v26m5-18v10m5-15v20m5-13v6"/></svg>
      Harangue
    {% if live %}</span>{% else %}</a>{% endif %}
    {% if not live %}
    <nav aria-label="Main">
      {% if has_digest %}<a href="{{ url_for('home') }}">Daily digest</a>{% endif %}
      <a href="{{ url_for('archive') }}" aria-current="page">Archive</a>
      <a href="{{ url_for('live') }}">Live transcript</a>
    </nav>
    {% endif %}
    <div class="mic-holder">
      {% if live %}
      <strong id="mic" role="status" data-state="unknown">Checking mic</strong>
      {% elif capture.demo %}
      <strong id="mic" role="status" data-state="disabled">Sample data</strong>
      {% else %}
      <strong id="mic" role="status" data-state="{{ capture.mic }}">MIC {{ capture.mic|upper }}</strong>
      {% endif %}
      {% if not live %}<span id="mic-detail">{{ 'Mic disabled' if capture.demo else capture.detail }}</span>{% endif %}
    </div>
    {% block controls %}{% endblock %}
  </div>
</header>
<main class="shell">
{% block body %}{% endblock %}
</main>
{% if not live %}
<script>
const badge = document.getElementById('mic');
const detail = document.getElementById('mic-detail');
async function refreshCapture() {
  let capture = {mic:'unknown', detail:'Capture status unavailable.'};
  try {
    const response = await fetch({{ url_for('api_capture')|tojson }},
      {cache:'no-store', signal:AbortSignal.timeout(2300)});
    if (response.ok) capture = await response.json();
  } catch { /* Never infer mic state from the last successful poll. */ }
  const state = capture.demo ? 'disabled' : capture.mic;
  if (badge.dataset.state !== state) {
    badge.dataset.state = state;
    badge.textContent = capture.demo ? 'Sample data' : 'MIC ' + state.toUpperCase();
  }
  detail.textContent = capture.demo ? 'Mic disabled' : capture.detail;
  for (const control of document.querySelectorAll('#device-actions button')) {
    control.disabled = capture.demo || !['on','off'].includes(state) ||
      (control.value === 'listening' && (state !== 'off' || capture.detail.startsWith('Requested mode')));
  }
  setTimeout(refreshCapture, 1500);
}
refreshCapture();
</script>
{% endif %}
{% block script %}{% endblock %}
</body></html>"""

HOME = """{% extends "page" %}{% block body %}
<h1>Archive</h1>
<p class="lead">Open a day to read the transcript and find marked moments. Harangue saves text only.
{% if has_digest %}Review new highlights in the <a href="{{ url_for('home') }}">daily digest</a>.{% endif %}</p>
{% if not capture.demo %}
<section class="panel">
  <h2>Today on the device</h2>
  <p>{{ minutes }} of speech across {{ status.get('segments_today', 0) }} lines.</p>
  <p class="soft">
    {% if status.get('model') %}{{ status.model }}{% if status.get('rtf') %}, {{ status.rtf }}× real time{% endif %}.{% endif %}
    {% if status.get('temp_c') is not none %}CPU {{ status.temp_c }} °C.{% endif %}
    {% if status.get('dropped') %}Dropped {{ status.dropped }} utterances.{% endif %}
  </p>
  <div class="row">
    <form method="post" action="{{ url_for('set_mode') }}" class="row" id="device-actions">
      <button name="mode" value="muted" disabled>Mute</button>
      <button name="mode" value="listening" disabled>Listen</button>
      <button name="mode" value="sleeping" disabled>End the day</button>
    </form>
    <form method="post" action="{{ url_for('forget') }}" class="row"
          onsubmit="return confirm('Forget the last 5 minutes of local transcript, including speech still being processed? Affected digests will be rebuilt. External copies and legacy notes may remain.')">
      <button class="danger" name="minutes" value="5">Forget the last 5 minutes</button>
    </form>
  </div>
</section>
{% endif %}
<h2>Transcripts</h2>
{% for d in days %}
<div class="day">
  <div class="row"><a href="{{ url_for('day_page', day=d.day) }}">{{ d.day }}</a>
    {% if d.synthetic %}<span class="tag sample">Sample</span>{% endif %}</div>
  <span class="soft">{{ d.segments }} lines · {{ (d.speech_seconds // 60) | int }} min
    {{ (d.speech_seconds % 60) | int }} s of speech · {{ 'Closed' if d.closed else 'Open' }}</span>
  {% if d.candidates %}<a href="{{ url_for('review', day=d.day) }}">Legacy review{% if d.pending_review %}
    ({{ d.pending_review }} pending){% endif %}</a>{% endif %}
</div>
{% else %}<p class="soft">No transcripts yet. Open Live transcript to check the microphone.</p>{% endfor %}
{% endblock %}"""

DAY = """{% extends "page" %}{% block title %}{{ day }}{% endblock %}{% block body %}
<h1>{{ day }}</h1>
<p class="lead">{{ lines | length }} transcript line{{ '' if lines|length == 1 else 's' }}. Audio is never stored.
{% if marks %}{{ marks | length }} marked moment{{ '' if marks|length == 1 else 's' }}.
Highlighted lines are near a mark.{% endif %}</p>
{% for r in lines %}
<div class="line{% if r.marked %} marked{% endif %}">
  <time>{{ r.clock }}{% if r.marked %} <span aria-label="Near a mark">★</span>{% endif %}</time>
  <span dir="auto">{{ r.text }}</span>
</div>
{% else %}<p class="soft">No transcript lines for this day.</p>{% endfor %}
{% endblock %}"""

LIVE = """{% extends "page" %}{% block title %}Live transcript{% endblock %}
{% block style %}
body { height:100vh; height:100dvh; display:flex; flex-direction:column }
main.shell { flex:1; min-height:0; display:flex; flex-direction:column; padding:5vh 0 20px }
#session { display:flex; align-items:center; gap:10px 30px; flex-wrap:wrap; margin-bottom:24px }
#meter { display:flex; gap:14px; flex-wrap:wrap; align-items:center; padding:14px 18px;
  border-radius:11px; color:#f1f8ff; background:#193c66; font-size:.86rem }
#track { flex:1; min-width:125px; height:17px; background:#436180;
  mask:repeating-linear-gradient(90deg,#000 0 6px,transparent 6px 9px) }
#level { height:100%; width:0; background:#90ddfd }
#note { margin:10px 0; font-size:.96rem; color:var(--soft) }
#note[data-warning=true] { color:#954610 }
#stage { border-block:1px solid var(--line); display:flex; flex:1; min-height:0 }
#empty { align-self:center; text-align:center; margin:auto; padding:12px; max-width:48ch }
#hint { font-size:clamp(1.3rem,3.4vw,2.25rem); font-weight:580; letter-spacing:-.035em; line-height:1.28 }
#help { color:var(--soft); margin-top:12px }
#lines { list-style:none; flex:1; overflow:auto; padding:10px 10px 20px 0; overscroll-behavior:contain }
#lines li { display:flex; align-items:baseline; gap:26px; color:var(--soft); font-size:clamp(1.05rem,2vw,1.45rem);
  padding:12px 0; overflow-wrap:anywhere; white-space:pre-wrap }
#lines li:last-child { font-size:clamp(1.35rem,3.4vw,2.5rem); color:var(--ink); font-weight:540;
  line-height:1.4; letter-spacing:-.018em }
#lines li:last-child time { color:var(--blue) }
footer { padding-top:14px }
footer p { min-width:180px }
@media (max-width:800px) {
  main.shell { padding:22px 0 14px }
  #session { margin-bottom:10px }
  #lines li { display:block; padding:8px 0 }
  #lines time { display:block; font-size:.83rem; margin-bottom:3px }
  #meter { padding:10px 14px }
  #help { margin-top:8px; font-size:.9rem }
  footer .soft { font-size:.8rem }
  header .row { margin-left:auto }
}
@media (max-width:510px) {
  header .shell { gap:6px }
  header .row { width:100% }
  header .row button { flex:1 }
  #meter { flex-basis:100% }
  #session h1 { font-size:1.85rem }
  #replay { margin-left:auto }
  footer:has(#replay) #privacy { flex-basis:100% }
}
@media (max-height:540px) {
  header .shell { min-height:0; padding:6px 0 }
  main.shell { padding:8px 0 }
  h1 { font-size:1.3rem }
  #meter, #help { display:none }
  #session { margin:0 }
  footer { padding-top:4px }
  #empty { font-size:.9rem; padding:4px }
  #hint { font-size:1rem }
}
{% endblock %}
{% block controls %}
<div class="row">
  <button id="start" data-mode="listening" disabled>Start</button>
  <button id="mute" data-mode="muted" disabled>Mute</button>
</div>
{% endblock %}
{% block body %}
<section id="session">
  <h1 class="grow">Live transcript</h1>
  <span class="tag sample" id="sample" hidden>Sample data</span>
  <div id="meter" class="grow" aria-hidden="true">
    <span>Mic level</span><div id="track"><div id="level"></div></div>
  </div>
</section>
<p id="note" role="status">Checking the device…</p>
<div id="stage">
  <div id="empty">
    <p id="hint">Waiting for microphone status</p>
    <p id="help">Only new speech appears on this screen.</p>
  </div>
  <ol id="lines" aria-live="polite" aria-label="New speech" hidden></ol>
</div>
<footer class="row">
  <p class="soft grow" id="privacy">Transcribed on the device. No audio is stored.
    <span id="since"></span></p>
  {% if sample %}<button id="replay" hidden>Replay sample</button>{% endif %}
  <button id="clear" disabled>Clear screen</button>
</footer>
{% endblock %}
{% block script %}
<script>
'use strict';
const $ = id => document.getElementById(id);
let since = {{ since|tojson }}, shown = '', clearing = false;
let generation = 0, timer, sending = false, pending = '', deadline = 0, warning = '';
let lastGood = 0;

function lines(rows) {
  const key = JSON.stringify(rows);
  if (shown === key) return;
  shown = key;
  const list = $('lines');
  const atBottom = list.scrollTop + list.clientHeight >= list.scrollHeight - 32;
  list.replaceChildren(...rows.map(line => {
    const item = document.createElement('li'), time = document.createElement('time');
    const words = document.createElement('span');
    time.textContent = line.clock;
    words.dir = 'auto';
    words.textContent = line.text;
    item.append(time, words);
    return item;
  }));
  list.hidden = rows.length === 0;
  $('empty').hidden = !list.hidden;
  $('clear').disabled = list.hidden;
  if (atBottom) list.scrollTop = list.scrollHeight;
}

{% if sample %}
// Display-only fixtures. Never enable capture or read an archived day for a demo.
const examples = [
  {clock:'Sample 1', text:'The prototype works without a network connection.'},
  {clock:'Sample 2', text:'断网时，屏幕仍能显示录音状态。'},
  {clock:'Sample 3', text:'Next, compare the two microphones.'}
];
let sampleTimer;
function playSample() {
  clearTimeout(sampleTimer);
  let index = 0;
  function next() {
    lines(examples.slice(0, ++index));
    if (index < examples.length) sampleTimer = setTimeout(next, 1900);
  }
  next();
}
function showSample() {
  $('sample').hidden = $('replay').hidden = false;
  $('meter').hidden = true;
  $('mic').dataset.state = 'disabled';
  $('mic').textContent = 'Mic disabled';
  $('note').textContent = 'Bilingual sample. The microphone stays off.';
  $('privacy').textContent = 'Illustrative text only. No live input.';
  $('hint').textContent = 'Sample cleared';
  $('help').textContent = 'Replay the sample to see the lines again.';
  $('replay').onclick = playSample;
  $('clear').onclick = () => { clearTimeout(sampleTimer); lines([]); };
  playSample();
}
{% endif %}

function update(data) {
  const capture = data?.capture;
  const state = ['on','off'].includes(capture?.mic) ? capture.mic : 'unknown';
  const confirmed = state !== 'unknown';
  const requested = capture?.detail?.startsWith('Requested mode');
  if (pending === state) {
    pending = '';
    warning = '';
  } else if (pending && Date.now() > deadline) {
    pending = '';
    warning = 'Change unconfirmed. Check the device before trying again.';
  }
  const on = state === 'on';
  const mic = on ? 'Mic on' : confirmed ? 'Mic off' : 'Mic unknown';
  if ($('mic').textContent !== mic) $('mic').textContent = mic;
  $('mic').dataset.state = state;
  $('start').disabled = sending || !confirmed || on || !!pending || requested || !!capture.demo;
  $('mute').disabled = sending || !capture || capture.demo || pending === 'off' ||
    (state === 'off' && pending !== 'on' && !requested);
  const db = data?.level_db;
  const level = on && Number.isFinite(db) ? (db + 60) / 50 : 0;
  $('level').style.width = Math.round(100 * Math.max(0, Math.min(1, level))) + '%';
  const status = !confirmed ? capture?.detail || 'Device offline. Reconnecting…' :
    warning || (pending ? 'Waiting for the microphone to confirm…' :
    requested ? capture.detail : data.busy ? 'Transcribing…' :
    on ? 'Listening for new speech.' : 'Microphone off. Start only with everyone’s consent.');
  $('note').dataset.warning = !!warning || !confirmed;
  if ($('note').textContent !== status) $('note').textContent = status;
  $('hint').textContent = !confirmed ? 'Check the device' : pending || requested ? 'Waiting for confirmation' :
    on ? 'Ready for speech' : 'Press Start to listen';
  $('help').textContent = !confirmed ? 'Microphone status is unavailable. Use the hardware button to mute.' :
    on ? 'A line appears when you pause. English and Chinese can share this screen.' :
    'Only new speech appears here. Closing this page does not mute the device.';
}

async function poll() {
  clearTimeout(timer);
  if (sending || document.hidden) return;
  const token = ++generation;
  try {
    const reply = await fetch({{ url_for('api_live')|tojson }} + '?since=' + encodeURIComponent(since),
      {cache:'no-store', signal:AbortSignal.timeout(2400)});
    if (!reply.ok) throw Error();
    const data = await reply.json();
    if (token !== generation) return;
    if (data.capture.demo) {
      {% if sample %}showSample(); return;{% else %}throw Error();{% endif %}
    }
    {% if sample %}throw Error();{% endif %}
    lastGood = Date.now();
    update(data);
    if (clearing) {
      // Use the next device clock reading as the boundary. Never replay an in-flight response.
      since = data.now;
      clearing = false;
      $('since').textContent = '';
    } else {
      $('since').textContent = 'Since ' + data.since_clock + '.';
      lines(data.lines);
    }
  } catch {
    if (token !== generation) return;
    lastGood = 0;
    update(null);
  }
  timer = setTimeout(poll, 750);
}
for (const button of document.querySelectorAll('[data-mode]')) {
  button.addEventListener('click', async () => {
    if (button.disabled || sending || document.hidden || Date.now() - lastGood > 3500) return;
    sending = true;
    ++generation;
    clearTimeout(timer);
    $('start').disabled = $('mute').disabled = true;
    const mode = button.dataset.mode;
    pending = '';
    warning = '';
    try {
      const response = await fetch({{ url_for('set_mode')|tojson }}, {
        method:'POST', body:new URLSearchParams({mode}), redirect:'manual',
        signal:AbortSignal.timeout(3000)
      });
      if (!response.ok && response.type !== 'opaqueredirect') throw Error();
      pending = mode === 'listening' ? 'on' : 'off';
      deadline = Date.now() + 12000;
    } catch {
      warning = 'Could not confirm the request. Check the microphone on the device.';
    }
    sending = false;
    poll();
  });
}
$('clear').onclick = () => {
  lines([]);
  clearing = true;
  poll();
};
document.addEventListener('visibilitychange', () => {
  if (!$('sample').hidden) return;
  ++generation;
  lastGood = 0;
  clearTimeout(timer);
  update(null);
  if (!document.hidden) poll();
});
window.addEventListener('pagehide', () => {
  ++generation;
  clearTimeout(timer);
  {% if sample %}clearTimeout(sampleTimer);{% endif %}
  lines([]);
});
window.addEventListener('pageshow', event => {
  if (event.persisted) location.reload();
});
poll();
</script>
{% endblock %}"""

REVIEW = """{% extends "page" %}{% block title %}Legacy review{% endblock %}{% block body %}
<h1>Legacy review</h1>
<p class="lead">{{ day }} · Proposed by {{ meta.get('model', 'the previous night process') }}.
These decisions apply to the archived review only.
{% if has_digest %}Open the <a href="{{ url_for('home') }}">daily digest</a> to review current highlights.{% endif %}</p>
{% if meta.get('summary') %}<p class="lead">{{ meta.summary }}</p>{% endif %}
{% for c in notes %}
<div class="panel {{ 'kept' if c.decision == 'keep' else ('dropped' if c.decision == 'drop' else '') }}">
  <span class="tag">{{ c.kind }}</span>
  <span class="soft">{{ c.time or '' }}{% if c.decision %} · {{ c.decision }} via {{ c.via }}{% endif %}</span>
  <form method="post" action="{{ url_for('decide', day=day, note_id=c.id) }}">
    <textarea name="text" rows="2" aria-label="Note {{ loop.index }} text"
      {% if capture.demo %}readonly{% endif %}>{{ c.shown }}</textarea>
    <div class="row">
      <button class="keep" name="decision" value="keep" {% if capture.demo %}disabled{% endif %}>Keep</button>
      <button name="decision" value="drop" {% if capture.demo %}disabled{% endif %}>Drop</button>
    </div>
  </form>
</div>
{% else %}<p class="soft">No legacy notes for this day.</p>{% endfor %}
{% endblock %}"""


def create_app(config):
    app = Flask(__name__)
    store = Store(config["store"], config["day_rollover_hour"])
    store.prepare()
    networks = [ipaddress.ip_network(n) for n in config["allowed_networks"]]
    app.jinja_loader = DictLoader({"page": PAGE})
    app.jinja_env.globals.update(has_digest="night" in config, sample=bool(config.get("demo")))
    app.config["MAX_CONTENT_LENGTH"] = 65536
    app.config["TRUSTED_HOSTS"] = config.get("trusted_hosts", ["127.0.0.1", "localhost", "[::1]"])

    @app.after_request
    def privacy(response):
        response.cache_control.no_store = True
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        return response

    @app.before_request
    def only_private_network():
        try:
            address = ipaddress.ip_address(request.remote_addr or "")
        except ValueError:
            abort(403)
        if getattr(address, "ipv4_mapped", None):
            address = address.ipv4_mapped
        if not any(address in network for network in networks):
            abort(403)
        origin = request.headers.get("Origin")
        if request.method == "POST":
            if (origin and origin != request.host_url.rstrip("/")) or request.headers.get("Sec-Fetch-Site") == "cross-site":
                abort(403)
            if config.get("demo") and request.path != "/api/digest/decision":
                abort(403)

    def page(source, **values):
        return render_template_string(source, capture=capture_view(), **values)

    def current():
        state = store.get_state()
        status = read_json(store.status_path) or {}
        return state, status, is_stale(status)

    def capture_view():
        if config.get("demo"):
            return {"mic": "off", "detail": "Sample data. Microphone disabled.", "demo": True}
        state, status, stale = current()
        mic = microphone_state(status, stale)
        if stale:
            detail = "No recent update from the listener."
        elif status.get("mic") == "error":
            detail = "Check the microphone connection."
        elif state["mode"] != status.get("mode"):
            detail = "Requested mode: " + state["mode"]
        else:
            detail = "Mode: " + state["mode"]
        return {"mic": mic, "detail": detail}

    @app.get("/api/capture")
    def api_capture():
        response = jsonify(capture_view())
        response.cache_control.no_store = True
        return response

    @app.get("/")
    def home():
        if "night" not in config:
            return archive()
        return send_from_directory("templates", "dashboard.html")

    @app.get("/api/digest")
    def digest():
        try:
            return jsonify(**night.view(store, config, request.args.get("day")), capture=capture_view())
        except ValueError:
            abort(404)
        except (night.Unavailable, OSError):
            return jsonify(error="Review unavailable."), 503

    @app.post("/api/digest/decision")
    def review_digest():
        body = request.get_json(silent=True)
        if not isinstance(body, dict) or set(body).difference({"expected"}) != {"day", "id", "decision"}:
            abort(400)
        try:
            memory = night.decide(store, config, body["day"], body["id"], body["decision"],
                                  expected=body.get("expected"))
        except ValueError:
            return jsonify(error="Review changed. Reload and try again."), 409
        except (night.Unavailable, OSError):
            return jsonify(error="Review unavailable."), 503
        return jsonify(ok=True, memory=memory)

    @app.get("/archive")
    def archive():
        status = read_json(store.status_path) or {}
        seconds = status.get("speech_seconds_today", 0)
        days = [store.day_summary(d) for d in reversed(store.list_days())]
        return page(HOME, status=status, days=days,
                    minutes=f"{int(seconds // 60)} min {int(seconds % 60)} s")

    @app.post("/mode")
    def set_mode():
        mode = request.form.get("mode")
        if mode not in MODES:
            abort(400)
        state = store.get_state()
        wake = (next_wake(now(), config["wake_at"]) if mode == "sleeping" and
                state["mode"] == "listening" else None)
        store.set_mode(mode, "web", wake, expected=None if mode == "muted" else state)
        return redirect(url_for("home"))

    @app.post("/forget")
    def forget():
        try:
            minutes = int(request.form.get("minutes", "5"))
            if not 1 <= minutes <= 60:
                raise ValueError
        except ValueError:
            abort(400, "Minutes must be an integer between 1 and 60.")
        end = now()
        store.forget_recent(minutes, end=end)
        if "night" in config:
            days = {store.today(end - timedelta(hours=h)) for h in (0, 1, 24, 25)}
            if not night.withdraw_stale(store, config, days):
                return jsonify(error="Transcript updated. Memory withdrawal pending."), 503
        return redirect(url_for("home"))

    @app.get("/day/<day>")
    def day_page(day):
        if day not in store.list_days():
            abort(404)
        marks = [parse_iso(m["t"]) for m in read_jsonl(store.day_dir(day) / "marks.jsonl")]
        lines = []
        for record in read_jsonl(store.transcript_path(day)):
            start, end = parse_iso(record["t0"]), parse_iso(record["t1"])
            marked = any(m - timedelta(minutes=2) <= end and start <= m + timedelta(seconds=30)
                         for m in marks)
            lines.append({"clock": start.strftime("%H:%M:%S"), "text": record["text"], "marked": marked})
        return page(DAY, day=day, lines=lines, marks=marks)

    @app.get("/review/<day>")
    def review(day):
        if day not in store.list_days():
            abort(404)
        meta = read_json(store.day_dir(day) / "candidates.json") or {}
        decisions = store.decisions(day)
        notes = []
        for candidate in store.candidates(day):
            decided = decisions.get(candidate["id"], {})
            notes.append({"id": candidate["id"], "kind": candidate.get("kind", ""),
                          "time": candidate.get("time"), "decision": decided.get("decision"),
                          "via": decided.get("via"),
                          "shown": decided.get("text") or candidate.get("text", "")})
        return page(REVIEW, day=day, meta=meta, notes=notes)

    @app.post("/review/<day>/<note_id>")
    def decide(day, note_id):
        decision = request.form.get("decision")
        if decision not in ("keep", "drop"):
            abort(400)
        original = next((c.get("text", "") for c in store.candidates(day) if c.get("id") == note_id), None)
        if original is None:
            abort(404)
        text = request.form.get("text", "").strip()
        store.decide(day, note_id, decision, "web", text if text and text != original else None)
        return redirect(url_for("review", day=day))

    @app.get("/live")
    def live():
        """A full-screen transcript for showing the device. It starts empty: only speech that
        starts after the page was opened is shown, so earlier lines of the day stay off screen."""
        return render_template_string(LIVE, since=now().isoformat())

    @app.get("/api/live")
    def api_live():
        try:
            since = parse_iso(request.args.get("since", "").replace("Z", "+00:00"))
            if since.tzinfo is None:
                raise ValueError
        except ValueError:
            abort(400, "since must be an ISO time with an offset.")
        status = read_json(store.status_path) or {}
        lines = []
        for record in read_jsonl(store.transcript_path(store.today())):
            if parse_iso(record["t0"]) >= since:
                lines.append({"clock": parse_iso(record["t0"]).strftime("%H:%M:%S"),
                              "text": record["text"]})
        response = jsonify({"capture": capture_view(), "level_db": status.get("level_db"),
                            "busy": bool(status.get("busy") or status.get("queue")),
                            "now": now().isoformat(),
                            "since_clock": since.astimezone().strftime("%H:%M:%S"),
                            "lines": lines[-LIVE_LINES:]})
        response.cache_control.no_store = True
        return response

    @app.get("/api/status")
    def api_status():
        state, status, stale = current()
        return jsonify({"state": state, "status": status, "stale": stale,
                        "days": [store.day_summary(d) for d in store.list_days()]})

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="config.json")
    args = parser.parse_args()
    config = load_config(args.config)
    from waitress import serve
    serve(create_app(config), host=config.get("bind", "127.0.0.1"), port=int(config["web_port"]))


if __name__ == "__main__":
    main()
