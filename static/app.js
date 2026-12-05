// mic -> 16k pcm -> ws -> gemini live, 24k pcm back -> speaker
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const rupee = (n) => '₹' + Number(n || 0).toLocaleString('en-IN');

let ws = null, capCtx = null, playCtx = null, worklet = null, stream = null;
let live = false, nextPlay = 0, sources = [], lastVoiceTs = 0, awaitingReply = false, latencies = [];
let curUser = null, curAgent = null, wantLive = false;

const statusEl = $('#status');
function setStatus(txt, cls) { statusEl.textContent = txt; statusEl.className = 'pill ' + cls; }

// ---------------------------------------------------------------- transcript
function bubble(kind) {
  const hint = document.querySelector('.hint'); if (hint) hint.remove();
  const d = document.createElement('div');
  d.className = 'msg ' + kind;
  d.innerHTML = `<span class="who">${kind === 'user' ? 'Merchant' : 'MunimAI'}</span><span class="tx"></span>`;
  $('#transcript').appendChild(d);
  return d;
}
function append(kind, text) {
  if (kind === 'user') { if (!curUser) curUser = bubble('user'); curUser.querySelector('.tx').textContent += text; curAgent = null; }
  else { if (!curAgent) curAgent = bubble('agent'); curAgent.querySelector('.tx').textContent += text; curUser = null; }
  scroll();
}
function chip(text, cls = '') {
  const d = document.createElement('div'); d.className = 'chip ' + cls; d.textContent = text;
  $('#transcript').appendChild(d); scroll();
}
function scroll() { const t = $('#transcript'); t.scrollTop = t.scrollHeight; }

// ------------------------------------------------------------------- audio
function playPcm(buf) {
  if (!playCtx) return;
  if (awaitingReply && lastVoiceTs) {
    const ms = Math.round(performance.now() - lastVoiceTs);
    if (ms > 0 && ms < 8000) {
      latencies.push(ms); if (latencies.length > 20) latencies.shift();
      const avg = Math.round(latencies.reduce((a, b) => a + b, 0) / latencies.length);
      $('#latency').textContent = `⚡ ${ms} ms (avg ${avg})`;
    }
    awaitingReply = false;
  }
  const i16 = new Int16Array(buf);
  const f32 = new Float32Array(i16.length);
  for (let i = 0; i < i16.length; i++) f32[i] = i16[i] / 32768;
  const ab = playCtx.createBuffer(1, f32.length, 24000);
  ab.copyToChannel(f32, 0);
  const src = playCtx.createBufferSource();
  src.buffer = ab; src.connect(playCtx.destination);
  const t = Math.max(playCtx.currentTime + 0.02, nextPlay);
  src.start(t); nextPlay = t + ab.duration;
  sources.push(src);
  src.onended = () => { sources = sources.filter((s) => s !== src); if (!sources.length && live) setStatus('Listening', 'listen'); };
  setStatus('Speaking', 'speak');
}
function stopPlayback() {
  sources.forEach((s) => { try { s.stop(); } catch (e) {} });
  sources = []; nextPlay = 0;
}

async function start() {
  setStatus('Connecting…', 'muted');
  stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
  capCtx = new AudioContext({ sampleRate: 16000 });
  playCtx = new AudioContext({ sampleRate: 24000 });
  await capCtx.audioWorklet.addModule('/static/pcm-worklet.js');
  const srcNode = capCtx.createMediaStreamSource(stream);
  worklet = new AudioWorkletNode(capCtx, 'pcm-capture');
  srcNode.connect(worklet);
  updateNoise();

  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  ws = new WebSocket(`${proto}://${location.host}/ws`);
  ws.binaryType = 'arraybuffer';
  ws.onmessage = (ev) => {
    if (typeof ev.data !== 'string') return playPcm(ev.data);
    const m = JSON.parse(ev.data);
    if (m.type === 'ready') { live = true; wantLive = true; setStatus('Listening', 'listen'); $('#model').textContent = m.model; $('#mic').classList.add('live'); $('#mic .lbl').textContent = 'Listening… tap to stop'; }
    else if (m.type === 'input_transcript') { append('user', m.text); awaitingReply = true; }
    else if (m.type === 'output_transcript') append('agent', m.text);
    else if (m.type === 'interrupted') { stopPlayback(); chip('↯ interrupted – listening', 'int'); curAgent = null; }
    else if (m.type === 'turn_complete') { curUser = null; curAgent = null; }
    else if (m.type === 'tool_start') chip(`⚙ ${m.name}…`, 'wait');
    else if (m.type === 'tool_end') chip(`✓ ${m.name}${m.status ? ' · ' + m.status : ''} · ${m.ms} ms`);
    else if (m.type === 'error') { chip(m.message, 'err'); setStatus('Error', 'err'); }
    else if (m.type === 'notice') chip(m.message, 'wait');
    refresh();
  };
  ws.onclose = () => {
    const drop = wantLive;
    stop(true);
    if (drop) { chip('Connection dropped – reconnecting…', 'wait'); wantLive = true; setTimeout(() => start().catch(() => { wantLive = false; chip('Could not reconnect – tap the mic', 'err'); }), 800); }
  };
  worklet.port.onmessage = (e) => {
    if (e.data.rms !== undefined) {
      const lvl = Math.min(1, e.data.rms * 6);
      $('#level').style.width = (lvl * 100) + '%';
      if (e.data.rms > 0.02) { lastVoiceTs = performance.now(); }
    } else if (e.data.pcm && ws && ws.readyState === 1 && live) ws.send(e.data.pcm);
  };
}

function stop(fromClose) {
  live = false;
  if (!fromClose) wantLive = false;
  if (ws && !fromClose) { try { ws.send(JSON.stringify({ type: 'audio_end' })); ws.close(); } catch (e) {} }
  ws = null;
  stopPlayback();
  if (stream) stream.getTracks().forEach((t) => t.stop());
  [capCtx, playCtx].forEach((c) => c && c.close());
  capCtx = playCtx = worklet = stream = null;
  $('#mic').classList.remove('live'); $('#mic .lbl').textContent = 'Tap to start';
  setStatus('Offline', 'off');
}

$('#mic').onclick = () => (live ? stop() : start().catch((e) => { chip('Mic/connection error: ' + e.message, 'err'); setStatus('Error', 'err'); }));
$('#textForm').onsubmit = (e) => {
  e.preventDefault();
  const v = $('#textIn').value.trim(); if (!v) return;
  if (!ws || !live) { chip('Start the session first (tap the mic)', 'err'); return; }
  append('user', v); curUser = null; lastVoiceTs = performance.now(); awaitingReply = true;
  ws.send(JSON.stringify({ type: 'text', text: v })); $('#textIn').value = '';
};
function updateNoise() { if (worklet) worklet.port.postMessage({ noise: $('#noise').checked ? $('#noiseLevel').value / 100 : 0 }); }
$('#noise').onchange = updateNoise; $('#noiseLevel').oninput = updateNoise;
$('#reset').onclick = async () => { await fetch('/api/reset', { method: 'POST' }); refresh(); };

// --------------------------------------------------------------- tabs/state
document.querySelectorAll('#tabs button').forEach((b) => b.onclick = () => {
  document.querySelectorAll('#tabs button').forEach((x) => x.classList.toggle('on', x === b));
  document.querySelectorAll('.tab').forEach((t) => (t.hidden = t.id !== 't-' + b.dataset.t));
});

let prev = {};
function flashIf(key, val) { const ch = prev[key] !== undefined && prev[key] !== val; prev[key] = val; return ch ? ' flash' : ''; }

async function refresh() {
  let s; try { s = await (await fetch('/api/state')).json(); } catch (e) { return; }
  const m = s.metrics;
  $('#metrics').innerHTML = [['transactions', 'Posted'], ['voice_actions', 'Tool calls'], ['exceptions', 'Exceptions caught'], ['approvals', 'Owner decisions']]
    .map(([k, l]) => `<div class="metric"><b>${m[k]}</b><span>${l}</span></div>`).join('');
  $('#events').innerHTML = s.events.slice().reverse().map((e) =>
    `<li class="${e.kind}"><span class="m">${e.time.split(' ').pop()}${e.ms != null ? ' · ' + e.ms + ' ms' : ''}</span><div class="t">${esc(e.title)}</div><div class="d">${esc(e.detail)}</div></li>`).join('');
  $('#t-khata').innerHTML = `<table><tr><th>Customer</th><th class="r">Due</th><th class="r">Limit</th><th class="r">Oldest</th></tr>${
    s.customers.map((c) => { const pct = Math.min(100, (c.balance_due / c.credit_limit) * 100);
      return `<tr class="${flashIf('c' + c.id, c.balance_due)}"><td>${esc(c.name)}<div class="bar"><i class="${pct > 90 ? 'hot' : ''}" style="width:${pct}%"></i></div></td>
      <td class="r"><b>${rupee(c.balance_due)}</b></td><td class="r">${rupee(c.credit_limit)}</td><td class="r ${c.oldest_due_days >= 30 ? 'od' : ''}">${c.oldest_due_days ? c.oldest_due_days + 'd' : '—'}</td></tr>`; }).join('')}</table>`;
  $('#t-stock').innerHTML = `<table><tr><th>Item</th><th class="r">Price</th><th class="r">In stock</th></tr>${
    s.items.map((i) => `<tr class="${flashIf('i' + i.id, i.stock)}"><td>${esc(i.name)}</td><td class="r">${rupee(i.price)}</td><td class="r ${i.stock <= 5 ? 'low' : ''}">${i.stock} ${esc(i.unit)}</td></tr>`).join('')}</table>`;
  $('#t-bills').innerHTML = s.ledger.length ? s.ledger.map((e) => `<div class="bill ${e.status === 'reversed' ? 'rev' : ''}"><div class="h"><span>${e.invoice_no} · ${esc(e.customer || 'Walk-in')}</span><span>${rupee(e.amount)}</span></div>
      <div class="s">${e.time} · ${e.type.replace('_', ' ')}${e.approved_by ? ' · approved by owner' : ''}${e.status === 'reversed' ? ' · UNDONE' : ''}</div>
      <div class="s">${e.lines.map((l) => `${l.qty} × ${esc(l.item)}`).join(', ')}</div></div>`).join('') : '<p class="s">No bills yet.</p>';
  const pending = s.approvals.filter((a) => a.status === 'pending');
  $('#waBadge').hidden = !pending.length;
  $('#approvals').innerHTML = s.approvals.map((a) => `<div class="ap ${a.status !== 'pending' ? 'done' : ''}"><b>🔔 Approval needed</b><div>${esc(a.summary)}</div><div class="s">${esc(a.reason)}</div>
      ${a.status === 'pending' ? `<div class="btns"><button class="yes" onclick="decide('${a.id}','approve')">Approve</button><button class="no" onclick="decide('${a.id}','reject')">Reject</button></div>` : `<div class="s"><b>${a.status.toUpperCase()}</b></div>`}</div>`).join('');
  $('#outbox').innerHTML = s.outbox.map((w) => `<div class="wa ${w.kind}"><span class="tm">${w.time.split(' ').pop()}</span><div class="to">To: ${esc(w.to)} · ${w.kind}</div>${esc(w.text)}</div>`).join('');
}
async function decide(id, d) { await fetch(`/api/approvals/${id}/${d}`, { method: 'POST' }); refresh(); }
window.decide = decide;
setInterval(refresh, 1200); refresh();
