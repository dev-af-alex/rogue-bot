import { $, labels } from './common.js';
import { initSetup } from './setup.js';
const states = {
  idle: 'Готов к запуску',
  checking: 'Проверка подключения',
  running: 'Серия запущена',
  stopping: 'Остановка…',
  done: 'Серия завершена',
  stopped: 'Серия остановлена',
  error: 'Требуется внимание',
};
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
  $('total').textContent = $('runs').validity.valid ? price * (count - Number(join)) + ' энергии' : '—';
  $('start').textContent = join ? 'Подключиться к забегу' : 'Запустить серию';
  $('help').textContent = join
    ? 'Текущий забег считается первым. Укажи его режим. Для следующих стартов бот использует выбранные настройки. Навыки до подключения неизвестны.'
    : 'Открой Adventure на телефоне. Скрой уведомления перед запуском.';
  $('route').textContent =
    choice === 'elite'
      ? 'Star Challenge → глава ' +
        ($('level').value || '…') +
        ' → READY. Только ×3 награды за 15 энергии.'
      : 'Бот выберет обычный режим и запустит текущую главу Adventure.';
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
    b.querySelector('small').textContent = m.energy + ' энергии';
    b.onclick = () => selectMode(id);
    $('choices').append(b);
  }
  $('level').value = modes.elite.default_level;
  selectMode(choice);
}
function displayError(message) {
  $('error').hidden = !message;
  $('error').textContent = message || '';
}
const storageHints = {
  context: 'Кадры решений и последние секунды перед ошибкой или зависанием.',
  decisions: 'Решения, спорные кадры и кадр сбоя. Без предыстории.',
  all: 'Каждый проверенный кадр. Может занять несколько гигабайт.',
};
function storageSettings() {
  const mode = $('frames').value;
  $('storageHint').textContent = storageHints[mode];
  $('window').hidden = mode !== 'context';
  $('frames').disabled = active || busy;
  $('contextSeconds').disabled = active || busy || mode !== 'context';
}
$('frames').onchange = storageSettings;
storageSettings();
const activityNames = {
  ...labels,
  starting: 'Получаю первый кадр',
  spin: 'Lucky Treasure · жду награду',
  'lucky treasure animation': 'Lucky Treasure · вращение',
  'treasure animation': 'Открытие сокровища',
  'miner animation': 'Открытие клетки',
  'dice animation': 'Бросок кубика',
  'victory animation': 'Завершение боя',
  'revive animation': 'Воскрешение',
  loading: 'Загрузка',
  dealing: 'Раздача карт',
  transition: 'Смена экрана',
  stale: 'Перепроверяю экран',
  unknown: 'Повторяю распознавание',
  codex: 'Жду ответ Codex',
  'auto combat': 'Автобой',
  intro: 'Начало забега',
  elite: 'Выбор награды Elite',
  home: 'Главное меню',
};
let notified = false,
  configuredRun = null;
const title = document.title;
function notificationControl() {
  $('notify').hidden = !('Notification' in window) || Notification.permission === 'denied';
  if (!$('notify').hidden)
    $('notify').textContent =
      localStorage.stallAlerts === 'on' && Notification.permission === 'granted'
        ? 'Отключить уведомления о зависании'
        : 'Включить уведомления о зависании';
}
$('notify').onclick = async () => {
  if (localStorage.stallAlerts === 'on' && Notification.permission === 'granted')
    localStorage.stallAlerts = 'off';
  else if ((await Notification.requestPermission()) === 'granted') localStorage.stallAlerts = 'on';
  notificationControl();
};
notificationControl();
function progress(s) {
  const p = s.paused ? null : s.progress;
  $('activity').hidden = !p;
  if (p)
    $('activity').textContent = (activityNames[p.state] || 'Проверяю экран') + ' · ' + p.elapsed + ' с';
  let warning = '';
  if (p?.warning === 'static')
    warning = 'Экран почти не меняется уже ' + p.unchanged + ' с. Проверь игру.';
  if (p?.warning === 'heartbeat')
    warning = 'Нет обновлений от бота ' + p.silence + ' с. Проверь подключение и журнал.';
  $('stall').hidden = !warning;
  if ($('stall').textContent !== warning) $('stall').textContent = warning;
  document.title = warning ? '⚠ Проверь бота · Rogue Bot' : title;
  if (
    warning &&
    !notified &&
    'Notification' in window &&
    Notification.permission === 'granted' &&
    localStorage.stallAlerts === 'on'
  ) {
    try {
      new Notification('Rogue Bot', { body: warning, tag: 'rogue-stall' });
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
    $('frames').value = config.frames || 'context';
    $('contextSeconds').value = config.context_seconds || 12;
  }
  storageSettings();
  $('joinField').hidden = !s.can_join;
  $('join').disabled = active || busy;
  $('localOnly').disabled = active || busy;
  if (active && s.options) $('localOnly').checked = !!s.options.local_only;
  else if (wasActive) $('localOnly').checked = true;
  $('resume').hidden = active || !s.saved;
  if (s.saved) {
    $('resume').textContent =
      'Продолжить прежнюю серию · ' + s.saved.mode + ' · ' + s.stats.starts + ' / ' + s.saved.runs;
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
  $('pause').textContent = paused ? 'Продолжить' : 'Пауза';
  $('stop').disabled = s.status === 'stopping' || busy;
  for (const item of document.querySelectorAll('.choice,#runs,#level')) item.disabled = active || busy;
  if ($('levelField').hidden) $('level').disabled = true;
  $('status').textContent = paused && active ? 'Пауза' : states[s.status];
  $('status').dataset.status = s.status;
  displayError(s.error);
  $('starts').textContent = s.stats ? s.stats.starts + ' / ' + s.stats.limit : '—';
  $('calls').textContent = s.stats?.calls ?? '—';
  $('summary').textContent = active ? 'Текущая серия' : s.run ? 'Последняя серия' : 'Серия';
  const rows = s.history
    .filter((row) => row[2])
    .map(([ts, v, action]) => {
      const row = document.createElement('article'),
        time = document.createElement('time'),
        body = document.createElement('div'),
        detail = document.createElement('small');
      time.textContent = ts;
      body.textContent =
        action === 'join'
          ? 'Подключение к забегу'
          : (labels[action] || action) + (action === 'stat' ? ' ' + v.stat : '');
      detail.textContent = v.skills?.filter(Boolean).join(' · ') || v.reason || '';
      if (action === 'ready')
        detail.textContent = ['Elite', 'глава ' + v.level, v.map_name].filter(Boolean).join(' · ');
      if (action === 'home') detail.textContent = v.cost ? 'Elite · ' + v.cost + ' энергии' : v.chapter;
      if (action === 'dig')
        detail.textContent = 'Столбец ' + (v.cell[0] + 1) + ' · строка ' + (v.cell[1] + 1);
      if (v.screen === 'dice') detail.textContent = 'Очки ' + v.points + ' / 21';
      body.append(detail);
      row.append(time, body);
      return row;
    });
  $('history').replaceChildren(...rows);
  if (!rows.length) $('history').innerHTML = '<small>Пока нет действий</small>';
}
async function refresh() {
  try {
    const res = await fetch('/state', { cache: 'no-store' });
    if (!res.ok) throw Error();
    const data = await res.json();
    if (!busy) render(data);
  } catch {
    $('status').textContent = 'Нет связи с программой';
    $('start').disabled = true;
  }
}
async function command(url, payload) {
  if (busy) return;
  busy = true;
  $('start').disabled = true;
  try {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload || {}),
    });
    if (!res.ok) {
      const error = await res.json();
      throw Error(
        typeof error.detail === 'string' ? error.detail : 'Проверь параметры и состояние серии.',
      );
    }
  } catch (e) {
    displayError(e.message);
    busy = false;
    return;
  }
  if (url === '/start' || url.startsWith('/resume/')) $('localOnly').checked = true;
  busy = false;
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
  const [catalog, config] = await Promise.all(
    ['/modes', '/defaults'].map(async (url) => {
      const response = await fetch(url, { cache: 'no-store' });
      if (!response.ok) throw Error('Проверь config.toml и параметры запуска.');
      return response.json();
    }),
  );
  modes = catalog;
  drawOptions();
  $('level').value = config.level;
  $('runs').value = config.runs;
  $('frames').value = config.frames;
  $('contextSeconds').value = config.context_seconds;
  storageSettings();
  renderPrice();
  initSetup(refresh);
}
init().catch((error) => {
  $('status').textContent = error.message;
});
