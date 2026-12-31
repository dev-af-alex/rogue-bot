import { $, bind, label, t } from './i18n.js';

let notified = false;
let paused = false;
let latest;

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
let activity = null, observedAt;

function drawActivity() {
  $('activity').hidden = !activity;
  if (!activity) return;
  const { state } = activity;
  const elapsed = activity.elapsed + Math.floor((performance.now() - observedAt) / 1000);
  const name = t('activity.' + state, {}, label(state, t('activity.fallback')));
  $('activity').textContent = t('status.activity', { name, seconds: elapsed });
}

function progress(s) {
  activity = s.paused ? null : s.progress;
  observedAt = performance.now();
  drawActivity();
  const warning = activity?.warning;
  $('stall').hidden = !warning;
  if (warning)
    bind('stall', 'status.' + warning, {
      seconds: warning === 'static' ? activity.unchanged : activity.silence,
    });
  const error = s.error || s.device_error;
  const alert = error ? s.run + error.key : warning;
  bind('title', alert ? 'page.warning' : 'page.title');
  if (
    alert &&
    notified !== alert &&
    !$('notify').hidden &&
    Notification.permission === 'granted' &&
    localStorage.stallAlerts === 'on'
  ) {
    try {
      new Notification('Rogue Bot', {
        body: error ? t(error.key, error.params) : $('stall').textContent,
        tag: 'rogue-stall',
      });
    } catch {}
  }
  notified = alert;
}

export function initMonitor(command) {
  notificationControl();
  setInterval(() => {
    if (activity && !$('game').hidden) drawActivity();
  }, 1000);
  $('pause').onclick = () => command('/pause/' + !paused);
  $('stop').onclick = () => command('/stop');
  document.addEventListener('localechange', () => {
    drawActivity();
    if (latest) drawProgress(latest);
  });
}

function drawProgress(s) {
  const count = s.stats?.starts || 0;
  const fishing = s.options.mode === 'fishing';
  const daily = s.options.mode === 'daily';
  const limit = fishing ? s.options.bait_limit : s.options.runs;
  $('runBar').hidden = !limit || daily;
  if (daily) {
    $('runProgress').textContent = t('form.daily_summary');
    return;
  }
  $('runBar').max = limit || 1;
  if (s.stats?.finished == null) $('runBar').removeAttribute('value');
  else $('runBar').value = s.stats.finished;
  const unit = t(fishing ? 'form.casts' : 'form.runs');
  $('runProgress').textContent = unit + ' · ' + count + (limit ? ' / ' + limit : '');
}

export function renderMonitor(s, modes) {
  paused = s.paused;
  latest = s.active && s.options ? s : null;
  $('monitor').hidden = !s.active;
  if (latest) {
    $('runTitle').textContent = modes[s.options.mode].title;
    drawProgress(s);
  }
  progress(s);
  if (s.status === 'recovering' || (s.managed && s.status === 'checking')) {
    $('activity').hidden = false;
    bind('activity', s.status === 'checking' ? 'device.ready' : 'device.retry', { count: s.recoveries });
  } else delete $('activity').dataset.i18n;
  $('pause').disabled = s.status !== 'running';
  bind('pause', paused ? 'controls.continue' : 'controls.pause');
  $('stop').disabled = ['stopping', 'powering_off'].includes(s.status);
  const status = paused && s.status === 'running' ? 'paused' : s.status;
  bind('status', 'status.' + status);
  $('status').dataset.status = status;
}
