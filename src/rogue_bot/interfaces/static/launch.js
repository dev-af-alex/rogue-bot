import { $, bind, t } from './i18n.js';

let modes, command, saved, configuredRun, resumeWarning;
let active = false, managed = false;
let choice = 'elite';

function selectMode(id) {
  const mode = modes[id];
  if (!mode.supports_join) $('join').checked = false;
  if (!mode.supports_codex) $('localOnly').checked = true;
  $('join').closest('label').hidden = id === 'daily';
  $('join').disabled = active || !mode.supports_join;
  $('localOnly').disabled = active || !mode.supports_codex;
  $('privacy').hidden = !mode.supports_codex;
  $('baitLimitField').hidden = $('releaseRareField').hidden = id !== 'fishing';
  $('baitLimit').disabled = active || id !== 'fishing';
  $('formHint').hidden = !mode.supports_runs || managed;
  $('runFields').hidden = $('totalRow').hidden = !mode.supports_runs;
  $('runs').disabled = active || !mode.supports_runs;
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
  const daily = choice === 'daily',
    join = $('join').checked;
  $('total').textContent = modes[choice].supports_runs && $('runs').validity.valid
    ? t('form.energy', { value: price * (count - Number(join)) })
    : '—';
  bind('start', daily ? 'controls.start_daily' : join ? 'controls.join' : 'controls.start');
  const help = { daily: 'form.daily_help', fishing: 'form.fishing_help' }[choice];
  bind('help', help || (join ? 'form.join_help' : managed ? 'device.auto' : 'form.help'));
  if (choice === 'fishing' && $('baitLimit').value)
    bind('route', 'form.fishing_limited', { limit: $('baitLimit').value });
  else bind('route', 'form.' + choice, { level: $('level').value || '…', energy: price });
}
function drawOptions() {
  for (const [id, m] of Object.entries(modes)) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'choice';
    b.dataset.mode = id;
    const icon = { elite: 'star', fishing: 'fish', daily: 'calendar' }[id] || 'map';
    b.innerHTML = '<svg><use href="#' + icon + '"/></svg><b></b><small></small>';
    b.querySelector('b').textContent = m.title;
    if (id === 'daily') bind(b.querySelector('small'), 'form.daily_summary');
    else if (id === 'fishing') bind(b.querySelector('small'), 'form.bait', { count: 1 });
    else bind(b.querySelector('small'), 'form.energy', { value: m.energy });
    b.onclick = () => selectMode(id);
    $('choices').append(b);
  }
}
function storageSettings() {
  const mode = $('frames').value;
  bind('storageHint', 'storage.' + mode);
  $('window').hidden = mode !== 'context';
  $('frames').disabled = active;
  $('contextSeconds').disabled = active || mode !== 'context';
}
$('frames').onchange = storageSettings;

function showLaunchForm(newSeries) {
  const resume = !!saved && !newSeries;
  $('newSeries').hidden = !saved;
  $('newSeries').setAttribute('aria-expanded', String(newSeries));
  bind('newSeries', newSeries ? 'form.back' : 'form.new_series');
  $('setup').hidden = active || resume;
  $('resumeOptions').hidden = $('resume').hidden = !resume;
  $('resumeWarning').hidden = !resume || !resumeWarning;
  if (resume && resumeWarning) {
    bind('recordingIssue', resumeWarning);
    $('exchangeDisabled').hidden = saved.mode !== 'fishing';
  }
  const target = $(resume ? 'resumeOptions' : 'newOptions');
  if ($('preferences').parentElement !== target) {
    target.append($('preferences'));
    $('localOnly').checked = true;
    $('shutdown').checked = false;
    $('resumeOptions').open = $('advanced').open = false;
    if (saved) {
      $('frames').value = saved.frames;
      $('contextSeconds').value = saved.context_seconds;
    }
    storageSettings();
  }
  const local = !modes[resume ? saved.mode : choice].supports_codex;
  $('localOnly').disabled = active || local;
  $('privacy').hidden = local;
}

export function renderLaunch(s) {
  const wasActive = active;
  if (managed !== !!s.managed) {
    managed = !!s.managed;
    $('formHint').hidden = managed || !modes[choice].supports_runs;
    renderPrice();
  }
  active = s.active;
  saved = active ? null : s.saved;
  resumeWarning = {
    missing_recording: 'storage.missing_recording',
    invalid_recording: 'storage.invalid_recording',
  }[s.resume_issue];
  showLaunchForm(!!saved && $('newSeries').getAttribute('aria-expanded') === 'true');
  $('workspace').classList.toggle('recovering', !!saved);
  if (wasActive && !active) {
    $('join').checked = false;
    $('localOnly').checked = true;
    renderPrice();
  }
  const config = active ? s.options : s.saved;
  if (config && configuredRun !== s.run) {
    configuredRun = s.run;
    $('frames').value = config.frames;
    $('contextSeconds').value = config.context_seconds;
  }
  storageSettings();
  $('join').disabled = active || !modes[choice].supports_join;
  $('releaseRare').disabled = active;
  $('baitLimit').disabled = active || choice !== 'fishing';
  if (active && s.options?.mode === 'fishing') {
    $('releaseRare').checked = s.options.release_rare;
    $('baitLimit').value = s.options.bait_limit ?? '';
  }
  if (active && s.options) $('localOnly').checked = !!s.options.local_only;
  if (saved) {
    const resume = {
      daily: 'controls.resume_daily',
      fishing: saved.bait_limit ? 'controls.resume_fishing_limited' : 'controls.resume_fishing',
    }[saved.mode];
    bind('resume', resume || 'controls.resume', {
      mode: modes[s.saved.mode].title,
      starts: s.stats.starts,
      runs: s.saved.runs,
      limit: saved.bait_limit,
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
          contextSeconds() + (managed && $('shutdown').checked ? '&shutdown=true' : ''),
      );
    };
  }
  if (active && s.options) {
    $('join').checked = !!s.options.join;
    if (modes[s.options.mode].supports_runs) $('runs').value = s.options.runs;
    $('level').value = s.options.level;
    selectMode(s.options.mode);
  }
  $('start').disabled = $('resume').disabled = !!s.manual || !!s.device_action;
  for (const item of document.querySelectorAll('.choice,#runs,#level')) item.disabled = active;
  if (!modes[choice].supports_runs) $('runs').disabled = true;
  if ($('levelField').hidden) $('level').disabled = true;
}

$('newSeries').onclick = () => {
  showLaunchForm($('setup').hidden);
};
$('join').onchange = renderPrice;
function contextSeconds() {
  return $('frames').value === 'context' ? $('contextSeconds').valueAsNumber : 12;
}
$('setup').onsubmit = (e) => {
  e.preventDefault();
  if (!active && !$('setup').hidden)
    command(managed && $('shutdown').checked ? '/start?shutdown=true' : '/start', {
      mode: choice,
      release_rare: choice === 'fishing' && $('releaseRare').checked,
      ...(choice === 'fishing' && $('baitLimit').value ? { bait_limit: $('baitLimit').valueAsNumber } : {}),
      frames: $('frames').value,
      context_seconds: contextSeconds(),
      local_only: $('localOnly').checked,
      ...(!modes[choice].supports_runs ? {} : { runs: $('runs').valueAsNumber }),
      level: $('levelField').hidden ? modes.elite.default_level : $('level').valueAsNumber,
      ...($('join').checked ? { join: true } : {}),
    });
};
$('baitLimit').oninput = $('level').oninput = $('runs').oninput = renderPrice;

export function initLaunch(catalog, config, submit) {
  modes = catalog;
  command = submit;
  if (config.capture?.startsWith('grpc')) {
    choice = 'adventure';
    bind('deviceName', 'video.device');
  }
  drawOptions();
  $('level').value = config.level;
  $('runs').value = config.runs;
  $('frames').value = config.frames;
  $('contextSeconds').value = config.context_seconds;
  storageSettings();
  selectMode(choice);
  document.addEventListener('localechange', renderPrice);
}
