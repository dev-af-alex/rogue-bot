import { $, label, locale, t } from './i18n.js';

let latest,
  updated,
  failed = false;
let decimal, percentage, time, dateTime;

document.addEventListener('localechange', () => {
  decimal = new Intl.NumberFormat(locale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  percentage = new Intl.NumberFormat(locale, { style: 'percent' });
  time = new Intl.DateTimeFormat(locale, { timeStyle: 'medium' });
  dateTime = new Intl.DateTimeFormat(locale, {
    day: '2-digit',
    month: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
  if (latest) drawAnalytics(latest);
  if (failed) $('analysisStatus').textContent = t('analytics.retry');
});

const percent = (n, d) => (d ? percentage.format(n / d) : '—');
const duration = (s) =>
  s == null
    ? '—'
    : t('analytics.duration', { minutes: Math.floor(Math.round(s) / 60), seconds: Math.round(s) % 60 });
const seconds = (s) => (s == null ? '—' : decimal.format(s));
function element(tag, value, cls = '') {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = cls;
  return node;
}
function table(id, headers, rows, empty = t('analytics.empty')) {
  const container = $(id);
  if (!rows.length) {
    container.replaceChildren(element('small', empty));
    return;
  }
  const grid = document.createElement('table'),
    head = grid.createTHead().insertRow(),
    body = grid.createTBody();
  for (const name of headers) head.append(element('th', name));
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) row.append(value instanceof Node ? value : element('td', value));
  }
  container.replaceChildren(grid);
}
function speedTable(id, title, groups) {
  const rows = Object.entries(groups).sort((a, b) => b[1].total - a[1].total);
  table(
    id,
    [title, t('timing.count'), t('timing.sum'), t('timing.median'), t('timing.p95')],
    rows.map(([key, v]) => {
      const total = element('td', seconds(v.total), 'barCell');
      total.style.setProperty('--share', Math.round((100 * v.total) / (rows[0][1].total || 1)) + '%');
      return [t('timing.' + key, {}, label(key)), v.count, total, seconds(v.median), seconds(v.p95)];
    }),
  );
}
function drawAnalytics(a) {
  const scope = $('scope'),
    selected = scope.value;
  const options = [
    new Option(t('analytics.recent'), ''),
    ...a.chapters.map((c) => new Option(c, 'chapter:' + c)),
    ...a.series.map((s) => new Option(t('analytics.series', { name: s }), s)),
  ];
  scope.replaceChildren(...options);
  scope.value = selected;
  const status = a.attempts.length
    ? t('analytics.updated', { time: time.format(updated) })
    : t('analytics.no_runs');
  $('analysisStatus').textContent = a.skipped
    ? status + ' · ' + t('analytics.skipped', { count: a.skipped })
    : status;
  const metrics = [
    [t('analytics.wins'), a.wins + ' / ' + a.finished],
    [t('analytics.rate'), percent(a.wins, a.finished)],
    [t('analytics.median'), duration(a.duration?.median)],
    [
      t('analytics.p95'),
      a.stages.total ? t('analytics.seconds', { value: seconds(a.stages.total.p95) }) : '—',
    ],
    [t('analytics.codex'), duration(a.attempts.reduce((sum, r) => sum + r.codex, 0))],
  ];
  $('insights').replaceChildren(
    ...metrics.map(([label, value]) => {
      const card = document.createElement('div');
      card.append(element('small', label), element('strong', value));
      return card;
    }),
  );
  table(
    'attemptTable',
    [
      t('analytics.start'),
      t('analytics.result'),
      t('analytics.time'),
      t('analytics.build'),
      t('analytics.frames'),
      t('timing.p95'),
      t('analytics.calls'),
    ],
    a.attempts.map((r) => {
      const start = element(
        'td',
        dateTime.format(r.start * 1000) + ' · ' + t('analytics.number', { number: r.number }),
      );
      start.append(
        document.createElement('br'),
        element('small', r.chapter + (r.partial ? ' · ' + t('analytics.partial') : '')),
      );
      const build = element(
        'td',
        [...new Set(r.picks.filter((x) => r.skills.includes(x)))].join(' · ') || '—',
        'build',
      );
      if (Object.keys(r.stats).length)
        build.append(
          document.createElement('br'),
          element(
            'small',
            Object.entries(r.stats)
              .map(([k, n]) => k + ' ×' + n)
              .join(' · '),
          ),
        );
      return [
        start,
        element(
          'td',
          label(r.result, t('analytics.unfinished')),
          ['victory', 'caught'].includes(r.result) ? 'good' : r.result ? 'bad' : '',
        ),
        duration(r.seconds),
        build,
        r.frames,
        seconds(r.p95),
        r.calls + ' / ' + seconds(r.codex),
      ];
    }),
  );
  table(
    'skillTable',
    [
      t('analytics.skill'),
      t('form.runs'),
      t('analytics.wins'),
      t('analytics.with'),
      t('analytics.without'),
      t('analytics.excluded'),
    ],
    a.skills.map((s) => [
      s.name,
      s.count,
      s.wins,
      percent(s.wins, s.count),
      percent(a.wins - s.wins, a.finished - s.count),
      a.finished - s.count,
    ]),
    t('analytics.need_run'),
  );
  speedTable('stageTable', t('analytics.stage'), a.stages);
  speedTable('screenTable', t('analytics.screen'), a.screens);
  $('pending').textContent = t('analytics.pending', { count: a.pending });
  speedTable('modelTable', t('analytics.response'), a.model);
}
let revision, views, pending;
export function analyticsState(s) {
  if (!s.stats || (s.active && !s.stats.finished)) return;
  const key = JSON.stringify([s.run, s.stats.finished, ['stopped', 'error'].includes(s.status)]);
  if (revision === key) return;
  revision = key;
  pending?.abort();
  pending = views = latest = null;
  loadAnalytics();
}

export async function loadAnalytics() {
  if ($('game').hidden || $('analytics').hidden || pending) return;
  if (!views) {
    const request = new AbortController();
    pending = request;
    try {
      const response = await fetch('/analytics?views=true', {
        cache: 'no-store',
        signal: request.signal,
      });
      if (!response.ok) throw Error();
      const data = await response.json();
      if (request !== pending) return;
      if (!data['']) throw Error();
      views = data;
      updated = Number(response.headers.get('X-Analytics-Updated')) || Date.now();
      failed = false;
    } catch {
      if (request !== pending) return;
      failed = true;
      $('analysisStatus').textContent = t('analytics.retry');
      return;
    } finally {
      if (request === pending) pending = null;
    }
  }
  const scope = $('scope');
  if (!Object.hasOwn(views, scope.value)) scope.value = '';
  latest = views[scope.value];
  drawAnalytics(latest);
}
$('scope').onchange = loadAnalytics;
