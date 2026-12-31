import { $, bind, showError, t } from './i18n.js';
import { stopVideo } from './video.js';

let latest, device, nextCheck = 0, checking = false;

function draw() {
  const s = latest;
  const state = device?.state || 'checking';
  const power = s.device_action;
  const preparing = power === 'checking' || power === 'updating';
  $('cancelOpen').hidden = !preparing;
  const watching = s.viewing || !$('phone').hidden;
  const blocked = s.active || power || watching;
  const shuttingDown = s.status === 'powering_off';
  const off = state === 'off' || state === 'foreign' || shuttingDown;
  const actions = { start: 'starting', stop: 'stopping', restart: 'restarting' };
  const message = shuttingDown ? 'stopping' : preparing ? power : actions[power] || state;
  bind('deviceState', 'device.' + message);
  $('deviceState').dataset.state = message;
  $('deviceIdentity').textContent = [device?.name, device?.serial, device?.size]
    .filter(Boolean).join(' · ');
  const renderer = device?.renderer || '';
  const gpu = renderer.match(/NVIDIA [^(,]+|SwiftShader|llvmpipe/i);
  $('renderer').textContent = gpu ? gpu[0].trim() : renderer;
  $('renderer').title = renderer;
  $('captureStats').hidden = !device?.capture;
  if (device?.capture) bind('captureStats', 'device.capture', device.capture);
  $('recovered').hidden = !s.recoveries;
  if (s.recoveries) bind('recovered', 'device.recovered', { count: s.recoveries });
  const online = ['game', 'home', 'other'].includes(state);
  const external = online && !device.owned;
  $('shutdownField').hidden = s.active || external || state === 'foreign';
  if (external || state === 'foreign') $('shutdown').checked = false;
  if (state === 'foreign') $('start').disabled = $('resume').disabled = true;
  $('shutdownNote').hidden = !s.active || !s.shutdown;
  const lock = external ? 'external' : s.active ? 'running' : watching ? 'viewing' : null;
  $('powerLock').hidden = !online || !!power || shuttingDown || !lock;
  if (lock) bind('powerLock', 'device.' + lock);
  $('powerActions').hidden = !!blocked || !device?.owned;
  $('startDevice').hidden = !!blocked || !['off', 'home', 'other'].includes(state);
  bind('startDevice', state === 'off' ? 'device.start' : 'device.open');
  $('watch').disabled = (!!power && !preparing) || off || state === 'booting';
  if (off && watching) stopVideo();
  $('viewer').classList.toggle('offline', off);
  $('intervene').hidden = !s.error || off;
  showError('deviceError', s.device_error);
}

async function probe() {
  if (!latest?.managed || checking) return;
  checking = true;
  const wasForeign = device?.state === 'foreign';
  const details = $('deviceDetails').open;
  try {
    const res = await fetch('/device?details=' + details, { cache: 'no-store' });
    if (!res.ok) throw Error();
    device = await res.json();
  } catch {
    device = { state: 'unavailable' };
  } finally {
    checking = false;
  }
  draw();
  if (wasForeign && device.state !== 'foreign') document.dispatchEvent(new Event('controlchange'));
  if (details !== $('deviceDetails').open) probe();
}

export function renderDevice(s) {
  $('devicePanel').hidden = !s.managed;
  if (!s.managed) return;
  const changed = latest?.device_action !== s.device_action || latest?.status !== s.status;
  const alerts = $(s.active ? 'monitor' : 'alertSettings');
  if ($('notify').parentElement !== alerts) alerts.append($('notify'));
  latest = s;
  draw();
  checkDevice(changed);
}

function checkDevice(force = false) {
  if (!latest?.managed || $('game').hidden) return;
  if (force || performance.now() >= nextCheck) {
    const frequent = $('deviceDetails').open || latest.device_action || latest.status === 'checking';
    nextCheck = performance.now() + (frequent ? 2000 : 8000);
    probe();
  }
}

export function initDevice(command) {
  setInterval(checkDevice, 2000);
  $('cancelOpen').onclick = () => command('/stop');
  $('deviceDetails').ontoggle = probe;
  const prompts = { stop: 'device.confirm_stop', restart: 'device.confirm_restart' };
  for (const action of ['start', 'restart', 'stop']) {
    $(action + 'Device').onclick = () => {
      if (prompts[action] && !confirm(t(prompts[action]))) return;
      nextCheck = 0;
      command('/device/' + action);
    };
  }
}
