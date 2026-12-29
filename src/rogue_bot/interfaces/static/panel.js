import { $, bind, initLanguage, showError } from './i18n.js';
import { initLaunch, renderLaunch } from './launch.js';
import { initMonitor, renderMonitor } from './monitor.js';
import { initDevice, renderDevice } from './device.js';
import { renderHistory } from './history.js';
import { renderManual } from './manual.js';
import { analyticsState, loadAnalytics } from './analytics.js';
import { stopVideo } from './video.js';
import { initSetup } from './setup.js';
import { loadBuild, renderBuild } from './build.js';
import { loadPlanner } from './planner.js';
import { watchState } from './events.js';

let modes, active = false, busy = false;

function render(s) {
  if (active !== s.active) $('logDetails').open = s.active;
  active = s.active;
  $('settings').disabled = active || !!s.device_action;
  $('workspace').classList.toggle('running', active);
  renderManual(s);
  renderLaunch(s);
  renderMonitor(s, modes);
  renderDevice(s);
  renderBuild(s);
  $('recovery').hidden = !s.error && $('resume').hidden;
  showError('error', s.error);
  renderHistory(s, modes);
  analyticsState(s);
}
let pendingRefresh, refreshAgain = false, stateVersion = 0;

async function readState() {
  const version = stateVersion;
  try {
    const res = await fetch('/state', { cache: 'no-store', signal: AbortSignal.timeout(10000) });
    if (!res.ok) throw Error();
    const data = await res.json();
    if (!busy && version === stateVersion) render(data);
  } catch {
    if (busy || version !== stateVersion) return;
    renderManual({});
    bind('status', 'page.disconnected');
    $('start').disabled = true;
  }
}

// Fallback polling, controls and command completion share one HTTP reader.
function refresh() {
  if (pendingRefresh) {
    refreshAgain = true;
    return pendingRefresh;
  }
  pendingRefresh = (async () => {
    try {
      do {
        refreshAgain = false;
        await readState();
      } while (refreshAgain && !busy);
    } finally {
      pendingRefresh = null;
    }
  })();
  return pendingRefresh;
}
async function command(url, payload) {
  if (busy) return;
  busy = true;
  stateVersion++;
  $('start').disabled = true;
  let error;
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    });
    if (!res.ok) {
      const { detail } = await res.json();
      error = detail?.key ? detail : { key: 'errors.parameters' };
    }
  } catch {
    error = { key: 'page.disconnected' };
  }
  busy = false;
  if (error) {
    // The server may have received a command even if its response was lost.
    await refresh();
    if (!$('build').hidden) {
      showError('buildError', error);
      return;
    }
    $('recovery').hidden = false;
    showError('error', error);
    return;
  }
  if (url.startsWith('/start') || url.startsWith('/resume/')) {
    $('localOnly').checked = true;
    $('shutdown').checked = false;
  }
  await refresh();
}
for (const tab of ['overview', 'reports', 'character']) {
  $(tab).onclick = () => {
    for (const button of document.querySelectorAll('.tabs button')) {
      button.setAttribute('aria-pressed', String(button.id === tab));
    }
    $('workspace').hidden = tab !== 'overview';
    $('analytics').hidden = tab !== 'reports';
    $('build').hidden = tab !== 'character';
    if (tab !== 'overview') stopVideo();
    if (tab === 'reports') loadAnalytics();
    if (tab === 'character') {
      loadPlanner();
      loadBuild();
    }
  };
}
$('scanInventory').onclick = () => command('/inventory');
$('scan').onclick = () => command('/build');
$('cancelScan').onclick = () => command('/build/cancel');
document.addEventListener('controlchange', refresh);

async function init() {
  const [resources, catalog, config] = await Promise.all(
    ['/locales', '/modes', '/defaults'].map(async (url) => {
      const response = await fetch(url, { cache: 'no-store' });
      return response.ok ? response.json() : null;
    }),
  );
  if (!resources) throw Error();
  initLanguage(resources, config?.language);
  if (!catalog || !config) {
    bind('status', 'page.config');
    return;
  }
  modes = catalog;
  initLaunch(catalog, config, command);
  initMonitor(command);
  initDevice(command);
  initSetup(() => {
    const stop = watchState((state) => {
      stateVersion++;
      if (!busy) render(state);
    }, refresh);
    return () => {
      stateVersion++;
      stop();
    };
  });
}
init().catch((error) => {
  console.error(error);
  $('status').textContent = '⚠ HTTP';
});
