import { $, bind, initLanguage, label, showError, t } from './i18n.js';
import { initSetup } from './setup.js';

let modes = {},
  choice = 'elite',
  paused = false,
  busy = false,
  active = false;
function selectMode(id) {
  choice = id;
  for (const node of $('choices').children)
    node.setAttribute('aria-pressed', String(node.dataset.mode === id));
  $('levelField').hidden = !modes[id].default_level;
  $('level').disabled = active || $('levelField').hidden;
  renderPrice();
}
function renderPrice() {
  const count = $('runs').valueAsNumber,
    price = modes[choice].energy;
  const join = $('join').checked;
  $('total').textContent = $('runs').validity.valid
    ? t('form.energy', { value: price * (count - Number(join)) })
    : '—';
  bind('start', join ? 'controls.join' : 'controls.start');
  bind('help', join ? 'form.join_help' : 'form.help');
  bind('route', 'form.' + choice, { level: $('level').value || '…', energy: price });
}
function drawOptions() {
  for (const [id, m] of Object.entries(modes)) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'choice';
    b.dataset.mode = id;
    b.innerHTML =
      '<svg><use href="#' + (id === 'elite' ? 'star' : 'map') + '"/></svg><b></b><small></small>';
    b.querySelector('b').textContent = m.title;
    bind(b.querySelector('small'), 'form.energy', { value: m.energy });
    b.onclick = () => selectMode(id);
    $('choices').append(b);
  }
}
function storageSettings() {
  const mode = $('frames').value;
  bind('storageHint', 'storage.' + mode);
  $('window').hidden = mode !== 'context';
  $('frames').disabled = active || busy;
  $('contextSeconds').disabled = active || busy || mode !== 'context';
}
$('frames').onchange = storageSettings;
let notified = false,
  configuredRun = null;

function notificationControl() {
  $('notify').hidden = !('Notification' in window) || Notification.permission === 'denied';
  if ($('notify').hidden) return;
  try {
    const enabled = localStorage.stallAlerts === 'on' && Notification.permission === 'granted';
    bind('notify', enabled ? 'controls.disable' : 'controls.enable');
  } catch {
    $('notify').hidden = true;
  }
}
$('notify').onclick = async () => {
  if (localStorage.stallAlerts === 'on' && Notification.permission === 'granted')
    localStorage.stallAlerts = 'off';
  else if ((await Notification.requestPermission()) === 'granted') localStorage.stallAlerts = 'on';
  notificationControl();
};
let activity = null;
let historyRows = [];

function drawActivity() {
  $('activity').hidden = !activity;
  if (!activity) return;
  const { state, elapsed } = activity;
  const name = t('activity.' + state, {}, label(state, t('activity.fallback')));
  $('activity').textContent = t('status.activity', { name, seconds: elapsed });
}

function progress(s) {
  activity = s.paused ? null : s.progress;
  drawActivity();
  const warning = activity?.warning;
  $('stall').hidden = !warning;
  if (warning)
    bind('stall', 'status.' + warning, {
      seconds: warning === 'static' ? activity.unchanged : activity.silence,
    });
  bind('title', warning ? 'page.warning' : 'page.title');
  if (
    warning &&
    !notified &&
    !$('notify').hidden &&
    Notification.permission === 'granted' &&
    localStorage.stallAlerts === 'on'
  ) {
    try {
      new Notification('Rogue Bot', { body: $('stall').textContent, tag: 'rogue-stall' });
    } catch {}
  }
  notified = !!warning;
}
function render(s) {
  const wasActive = active;
  active = s.active;
  paused = s.paused;
  $('settings').disabled = active;
  progress(s);
  const config = active ? s.options : s.saved;
  if (config && configuredRun !== s.run) {
    configuredRun = s.run;
    $('frames').value = config.frames;
    $('contextSeconds').value = config.context_seconds;
  }
  storageSettings();
  $('join').disabled = active || busy;
  $('localOnly').disabled = active || busy;
  if (active && s.options) $('localOnly').checked = !!s.options.local_only;
  else if (wasActive) $('localOnly').checked = true;
  $('resume').hidden = active || !s.saved;
  if (s.saved) {
    bind('resume', 'controls.resume', {
      mode: modes[s.saved.mode].title,
      starts: s.stats.starts,
      runs: s.saved.runs,
    });
    $('resume').onclick = () => {
      if (!$('contextSeconds').reportValidity()) return;
      command(
        '/resume/' +
          encodeURIComponent(s.run) +
          '?local_only=' +
          $('localOnly').checked +
          '&frames=' +
          $('frames').value +
          '&context_seconds=' +
          contextSeconds(),
      );
    };
  }
  if (active && s.options) {
    $('join').checked = !!s.options.join;
    $('runs').value = s.options.runs;
    $('level').value = s.options.level;
    selectMode(s.options.mode);
  }
  $('start').hidden = active;
  $('controls').hidden = !active;
  $('start').disabled = busy;
  $('pause').disabled = s.status !== 'running' || busy;
  bind('pause', paused ? 'controls.continue' : 'controls.pause');
  $('stop').disabled = s.status === 'stopping' || busy;
  for (const item of document.querySelectorAll('.choice,#runs,#level')) item.disabled = active || busy;
  if ($('levelField').hidden) $('level').disabled = true;
  bind('status', paused && active ? 'status.paused' : 'status.' + s.status);
  $('status').dataset.status = s.status;
  showError('error', s.error);
  $('starts').textContent = s.stats ? s.stats.starts + ' / ' + s.stats.limit : '—';
  $('calls').textContent = s.stats?.calls ?? '—';
  bind('summary', active ? 'history.current' : s.run ? 'history.last' : 'history.series');
  historyRows = s.history;
  drawHistory();
}

function drawHistory() {
  const rows = historyRows
    .filter((row) => row[2])
    .map(([ts, v, action]) => {
      const row = document.createElement('article'),
        time = document.createElement('time'),
        body = document.createElement('div'),
        detail = document.createElement('small');
      time.textContent = ts;
      body.textContent = label(action) + (action === 'stat' ? ' ' + v.stat : '');
      detail.textContent =
        v.skills?.filter(Boolean).join(' · ') || t('reason.' + v.reason, {}, v.reason || '');
      if (action === 'ready')
        detail.textContent = ['Elite', t('history.chapter', { level: v.level }), v.map_name]
          .filter(Boolean)
          .join(' · ');
      if (action === 'home')
        detail.textContent = v.cost ? 'Elite · ' + t('form.energy', { value: v.cost }) : v.chapter;
      if (action === 'dig')
        detail.textContent = t('history.cell', { column: v.cell[0] + 1, row: v.cell[1] + 1 });
      if (v.screen === 'dice') detail.textContent = t('history.points', { points: v.points });
      body.append(detail);
      row.append(time, body);
      return row;
    });
  $('history').replaceChildren(...rows);
  if (!rows.length) {
    const empty = document.createElement('small');
    empty.textContent = t('history.empty');
    $('history').append(empty);
  }
}
async function refresh() {
  try {
    const res = await fetch('/state', { cache: 'no-store' });
    if (!res.ok) throw Error();
    const data = await res.json();
    if (!busy) render(data);
  } catch {
    bind('status', 'page.disconnected');
    $('start').disabled = true;
  }
}
async function command(url, payload) {
  if (busy) return;
  busy = true;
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
    $('start').disabled = active;
    showError('error', error);
    return;
  }
  if (url === '/start' || url.startsWith('/resume/')) $('localOnly').checked = true;
  await refresh();
}
$('join').onchange = renderPrice;
function contextSeconds() {
  return $('frames').value === 'context' ? $('contextSeconds').valueAsNumber : 12;
}
$('setup').onsubmit = (e) => {
  e.preventDefault();
  if (!active)
    command('/start', {
      mode: choice,
      frames: $('frames').value,
      context_seconds: contextSeconds(),
      local_only: $('localOnly').checked,
      runs: $('runs').valueAsNumber,
      level: $('levelField').hidden ? 82 : $('level').valueAsNumber,
      ...($('join').checked ? { join: true } : {}),
    });
};
$('pause').onclick = () => command('/pause/' + !paused);
$('stop').onclick = () => command('/stop');
$('level').oninput = $('runs').oninput = renderPrice;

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
  drawOptions();
  $('level').value = config.level;
  $('runs').value = config.runs;
  $('frames').value = config.frames;
  $('contextSeconds').value = config.context_seconds;
  storageSettings();
  selectMode(choice);
  notificationControl();
  document.addEventListener('localechange', () => {
    renderPrice();
    drawActivity();
    drawHistory();
  });
  initSetup(refresh);
}
init().catch((error) => {
  console.error(error);
  $('status').textContent = '⚠ HTTP';
});
