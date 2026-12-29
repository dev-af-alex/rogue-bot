import { $, bind, showError } from './i18n.js';
import { stopVideo } from './video.js';

export function initSetup(subscribe) {
  let manualSetup = false,
    setupTimer,
    stopUpdates,
    currentTask = '';
  function openGame(portable) {
    clearTimeout(setupTimer);
    $('wizard').hidden = true;
    $('game').hidden = false;
    $('settings').hidden = !portable;
    $('status').hidden = false;
    if (!stopUpdates) {
      $('overview').click();
      stopUpdates = subscribe();
    }
  }
  function disconnect() {
    stopUpdates?.();
    stopUpdates = null;
  }
  window.addEventListener('pagehide', disconnect);
  window.addEventListener('pageshow', () => {
    if (!$('game').hidden && !stopUpdates) stopUpdates = subscribe();
  });
  function drawSetup(s) {
    if (!s.enabled || (!manualSetup && !s.busy && s.completed && s.ready)) return openGame(s.enabled);
    disconnect();
    stopVideo();
    $('wizard').hidden = false;
    $('game').hidden = true;
    $('settings').hidden = true;
    $('status').hidden = true;
    bind('setupHint', s.managed ? 'setup.avd_hint' : 'setup.hint');
    bind('setupTarget', s.managed ? 'setup.avd' : 'setup.phone');
    bind('targetNote', s.managed ? 'setup.avd_note' : 'setup.usb');
    $('usbDrivers').hidden = !!s.managed;
    const steps = { tools: s.ocr, adb: s.adb, device: s.managed ? s.avd : s.device };
    const count = Object.values(steps).filter(Boolean).length;
    bind('setupCount', 'setup.progress', { count });
    $('bar').style.width = (100 * count) / 3 + '%';
    Object.entries(steps).forEach(([name, ok], i) => {
      const row = $(name + 'Step');
      row.dataset.ready = !!ok;
      row.querySelector('span').textContent = ok ? '✓' : i + 1;
    });
    bind('toolsNote', steps.tools ? 'setup.installed' : s.busy ? 'setup.repair' : 'setup.extract');
    $('login').hidden = !!s.login;
    $('loginStep').dataset.ready = !!s.login;
    $('adb').hidden = $('terms').hidden = s.adb !== false;
    $('adbNote').hidden = s.adb === false;
    bind('adbNote', s.adb ? 'setup.found' : 'setup.search');
    showError('setupError', s.error);
    const tasks = { login: 'setup.signing_in', adb: 'setup.downloading', update: 'setup.updating' };
    const ready = s.managed ? 'setup.avd_ready' : 'setup.ready';
    const missing = s.managed ? 'setup.avd_check' : 'setup.connect';
    bind('setupInfo', s.busy ? tasks[currentTask] || 'setup.checking' : s.ready ? ready : missing);
    for (const id of ['login', 'adb', 'check', 'update']) $(id).disabled = s.busy;
    $('finish').disabled = s.busy || !s.ready;
    $('version').textContent = 'Rogue Bot ' + s.version;
    if (s.latest) {
      const info = document.createElement('span');
      bind(info, s.latest === 'v' + s.version ? 'setup.latest' : 'setup.available', {
        version: s.latest,
      });
      $('version').append(' · ', info);
    }
    $('release').hidden = !s.latest || s.latest === 'v' + s.version;
    if (s.busy) setupTimer = setTimeout(() => setupRequest(), 800);
  }
  async function setupRequest(action) {
    clearTimeout(setupTimer);
    if (action) {
      currentTask = action;
      for (const b of $('wizard').querySelectorAll('button')) b.disabled = true;
    }
    try {
      const res = await fetch(action ? '/setup/' + action : '/setup', {
        method: action ? 'POST' : 'GET',
        cache: 'no-store',
      });
      if (!res.ok) {
        const { detail } = await res.json();
        if (!detail?.key) throw Error();
        showError('setupError', detail);
        $('check').disabled = false;
        return;
      }
      if (action === 'finish') manualSetup = false;
      drawSetup(await res.json());
    } catch {
      bind('status', 'page.disconnected');
      showError('setupError', { key: 'setup.failed' });
      $('check').disabled = false;
    }
  }
  for (const id of ['check', 'login', 'adb', 'finish', 'update']) $(id).onclick = () => setupRequest(id);
  $('settings').onclick = () => {
    manualSetup = true;
    setupRequest('check');
  };

  setupRequest();
}
