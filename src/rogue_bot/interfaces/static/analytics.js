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
function cards(id, metrics) {
  $(id).replaceChildren(
    ...metrics.map(([label, value, note]) => {
      const card = document.createElement('div');
      card.append(element('small', label), element('strong', value));
      if (note) card.append(element('small', note));
      return card;
    }),
  );
}
const kg = (value) => (value == null ? '—' : t('angling.kg', { value }));
const gradeStyle = (grade) => (grade === 'Perfect' ? 'perfect' : grade === 'Good' ? 'fair' : 'unknown');
function outcome(r) {
  if (!r.result) return 'unfinished';
  return r.result === 'caught' ? 'caught' : r.fishing.released ? 'released' : 'lost';
}
function drawCasts(casts) {
  const filter = $('castFilter').value;
  const rows = casts.filter((r) =>
    !filter || filter === outcome(r) || filter === (r.fishing.grade || 'unknown'),
  );
  table(
    'castTable',
    [t('angling.cast'), t('angling.grade'), t('analytics.result'), t('angling.fish'),
      t('angling.weight_one'), t('angling.rarity'), t('analytics.time')],
    rows.map((r) => {
      const f = r.fishing, result = outcome(r);
      const start = element('td', t('analytics.number', { number: r.number }));
      start.append(document.createElement('br'), element('small', dateTime.format(r.start * 1000)));
      return [
        start,
        element('td', f.grade || '—', gradeStyle(f.grade)),
        element('td', result === 'unfinished' ? t('analytics.unfinished') : t('angling.' + result + '_one'),
          result === 'lost' ? 'bad' : result === 'caught' ? 'good' : ''),
        f.fish || '—', kg(f.kg), f.rarity || '—', duration(r.seconds),
      ];
    }),
  );
}
function drawFishing(f, casts) {
  $('baitBalance').textContent = [
    f.start != null && f.end != null && t('angling.balance', f),
    t('angling.spent', { count: f.casts }),
    f.rewards != null && t('angling.rewards', { count: f.rewards }),
    t('angling.exchange', { count: f.exchanged }),
  ].filter(Boolean).join(' · ');
  cards('catchMetrics', [
    [t('angling.caught'), f.caught + ' / ' + f.casts],
    [t('angling.weight'), f.weighed ? kg(f.kg) : '—',
      f.weighed < f.caught && t('angling.weighed', { known: f.weighed, total: f.caught })],
    [t('angling.released'), f.released],
    [t('angling.lost'), f.lost],
  ]);
  $('gradeLabels').replaceChildren();
  $('gradeBar').replaceChildren();
  const grades = [['Perfect', f.perfect], ['Good', f.good], ['unknown', f.casts - f.perfect - f.good]];
  for (const [grade, count] of grades) {
    if (!count && grade === 'unknown') continue;
    const text = t('angling.' + grade.toLowerCase()) + ' · ' + count + ' (' + percent(count, f.casts) + ')';
    $('gradeLabels').append(element('strong', text, gradeStyle(grade)));
    const segment = element('span', '', gradeStyle(grade));
    segment.style.flexGrow = count;
    $('gradeBar').append(segment);
  }
  const species = new Map();
  for (const { fishing: fish, result } of casts) {
    if (result !== 'caught') continue;
    const name = fish.fish || '—';
    if (!species.has(name)) species.set(name, []);
    species.get(name).push(fish.kg);
  }
  table(
    'speciesTable',
    [t('angling.fish'), t('angling.caught'), t('angling.weight'), t('angling.peak')],
    [...species].sort((a, b) => b[1].length - a[1].length).map(([name, weights]) => {
      const known = weights.filter((n) => n != null);
      return [name, weights.length, known.length === weights.length ? kg(known.reduce((a, b) => a + b)) : '—',
        known.length ? kg(Math.max(...known)) : '—'];
    }),
  );
  $('castFilter').onchange = () => drawCasts(casts);
  drawCasts(casts);
}
function drawAnalytics(a, selected = $('scope').value) {
  const scope = $('scope');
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
  const casts = a.attempts.filter((r) => r.fishing);
  const onlyFishing = casts.length > 0 && casts.length === a.attempts.length;
  $('fishingReport').hidden = !a.fishing;
  if (a.fishing) drawFishing(a.fishing, casts);
  $('insights').hidden = $('buildReport').hidden = $('skillReport').hidden = onlyFishing;
  cards('insights', [
    [t('analytics.wins'), a.wins + ' / ' + a.finished],
    [t('analytics.rate'), percent(a.wins, a.finished)],
    [t('analytics.median'), duration(a.duration?.median)],
    [
      t('analytics.p95'),
      a.stages.total ? t('analytics.seconds', { value: seconds(a.stages.total.p95) }) : '—',
    ],
    [t('analytics.codex'), duration(a.attempts.reduce((sum, r) => sum + r.codex, 0))],
  ]);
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
    a.attempts.filter((r) => !r.fishing).map((r) => {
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
let revision, views, pending, currentFishing, requested;
let linkedReport = new URLSearchParams(location.search).get('report');
export function analyticsState(s) {
  currentFishing = s.stats?.mode === 'fishing' ? s.run : null;
  if (!linkedReport && (!s.stats || (s.active && !s.stats.finished))) return;
  if (!revision && !views) requested = linkedReport || currentFishing;
  const key = JSON.stringify([s.run, s.stats?.finished, ['stopped', 'error', 'done'].includes(s.status)]);
  if (revision === key) return;
  revision = key;
  pending?.abort();
  pending = views = latest = null;
  if (linkedReport) {
    linkedReport = null;
    $('reports').click();
  } else loadAnalytics();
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
  const selected = requested ?? $('scope').value;
  requested = null;
  const key = Object.hasOwn(views, selected) ? selected : '';
  latest = views[key];
  drawAnalytics(latest, key);
  if (selected !== key) $('analysisStatus').textContent = t('analytics.unavailable');
}
$('scope').onchange = () => {
  $('castFilter').value = '';
  loadAnalytics();
};
$('fishingResults').onclick = () => {
  requested = currentFishing;
  $('castFilter').value = '';
  $('reports').click();
};
