import { $, bind, showError } from './i18n.js';

const canvas = $('phone');
let token, frame, lastPaint, drag, pending, state = {};

export function setView(value) {
  token = value;
  frame = drag = pending = null;
  state = {};
  showError('inputError', null);
  renderManual(state);
}

export function painted(sequence) {
  if (!token) return;
  const first = !frame;
  frame = sequence;
  lastPaint = performance.now();
  if (first) renderManual(state);
}

export function renderManual(snapshot) {
  state = snapshot;
  const visible = !!token && !!frame;
  const ready = visible && state.manual_ready;
  const enabled = visible && state.manual;
  if (!ready) drag = null;
  $('codec').textContent = visible ? state.encoder || '' : '';
  $('manual').hidden = !visible;
  $('manual').disabled = !!pending || !!state.device_action || ['checking', 'updating', 'recovering', 'powering_off', 'stopping'].includes(state.status);
  $('manual').setAttribute('aria-pressed', String(!!enabled));
  bind('manual', enabled ? 'video.release' : 'video.manual');
  bind('viewTitle', enabled ? 'video.manual_title' : visible ? 'video.read_only' : 'video.watch');
  $('inputHint').hidden = !enabled;
  if (enabled) bind('inputHint', ready ? 'video.hint' : 'video.waiting');
  canvas.classList.toggle('interactive', !!ready);
}

async function send(path, data) {
  if (!token || pending) return;
  const owner = token;
  pending = owner;
  showError('inputError', null);
  $('manual').disabled = true;
  try {
    const response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Rogue-View': owner },
      body: JSON.stringify(data || {}),
    });
    if (owner !== token) return;
    if (!response.ok) {
      const { detail } = await response.json();
      showError('inputError', detail?.key ? detail : { key: 'errors.parameters' });
    }
  } catch {
    if (owner === token) showError('inputError', { key: 'page.disconnected' });
  } finally {
    if (owner === token) {
      pending = null;
      renderManual(state);
      if (path !== '/gesture') document.dispatchEvent(new Event('controlchange'));
    }
  }
}

$('manual').onclick = () => send('/manual/' + !state.manual);

// Fullscreen uses object-fit: contain. Ignore pointer events on the letterbox.
function position(e) {
  const box = canvas.getBoundingClientRect();
  const scale = Math.min(box.width / canvas.width, box.height / canvas.height);
  const x = Math.floor((e.clientX - box.left - (box.width - canvas.width * scale) / 2) / scale);
  const y = Math.floor((e.clientY - box.top - (box.height - canvas.height * scale) / 2) / scale);
  if (x >= 0 && x < canvas.width && y >= 0 && y < canvas.height) return { x, y };
}

canvas.onpointerdown = (e) => {
  if (!state.manual_ready || !e.isPrimary || e.button !== 0 || pending) return;
  const start = position(e);
  if (!start || performance.now() - lastPaint > 600) return;
  canvas.setPointerCapture(e.pointerId);
  drag = { start, id: e.pointerId, time: performance.now(), x: e.clientX, y: e.clientY };
};
canvas.onpointerup = (e) => {
  if (!drag || drag.id !== e.pointerId) return;
  const { start, time, x, y } = drag;
  drag = null;
  const end = position(e);
  if (!end || !state.manual_ready || performance.now() - lastPaint > 600) return;
  const action = { start, frame };
  if (Math.hypot(e.clientX - x, e.clientY - y) >= 5) {
    action.end = end;
    action.duration = Math.max(50, Math.min(1500, Math.round(performance.now() - time)));
  }
  send('/gesture', action);
};
canvas.onlostpointercapture = canvas.onpointercancel = () => { drag = null; };
window.addEventListener('blur', () => { drag = null; });
