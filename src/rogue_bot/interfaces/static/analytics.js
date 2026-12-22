import { $, labels } from './common.js';
const percent = (n, d) => (d ? Math.round((100 * n) / d) + '%' : '—');
const duration = (s) =>
  s == null ? '—' : Math.floor(Math.round(s) / 60) + ' мин ' + (Math.round(s) % 60) + ' с';
const seconds = (s) => (s == null ? '—' : s.toFixed(2).replace('.', ','));
function element(tag, value, cls = '') {
  const node = document.createElement(tag);
  node.textContent = value;
  node.className = cls;
  return node;
}
function table(id, headers, rows, empty = 'Нет данных') {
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
  const names = {
    capture: 'Захват',
    local: 'Локальный анализ',
    codex: 'Codex',
    verify: 'Проверка',
    total: 'Весь кадр',
    stale: 'Кадр изменился',
    unknown: 'Не распознано',
  };
  const rows = Object.entries(groups).sort((a, b) => b[1].total - a[1].total);
  table(
    id,
    [title, 'Количество', 'Всего, с', 'Медиана, с', 'P95, с'],
    rows.map(([key, v]) => {
      const total = element('td', seconds(v.total), 'barCell');
      total.style.setProperty('--share', percent(v.total, rows[0][1].total) || '0%');
      return [names[key] || labels[key] || key, v.count, total, seconds(v.median), seconds(v.p95)];
    }),
  );
}
function drawAnalytics(a) {
  const scope = $('scope'),
    selected = scope.value;
  const options = [
    new Option('До 30 последних серий', ''),
    ...a.chapters.map((c) => new Option(c, 'chapter:' + c)),
    ...a.series.map((s) => new Option('Серия ' + s, s)),
  ];
  if (!selected || options.some((o) => o.value === selected)) {
    if (document.activeElement !== scope) {
      scope.replaceChildren(...options);
      scope.value = selected;
    }
  } else {
    scope.value = '';
    return loadAnalytics();
  }
  $('analysisStatus').textContent =
    (a.attempts.length
      ? 'По записям со стартом · обновлено ' + new Date().toLocaleTimeString('ru')
      : 'Пока нет записанных стартов') +
    (a.skipped ? ' · пропущено серий из-за ошибок чтения: ' + a.skipped : '');
  const metrics = [
    ['Победы', a.wins + ' / ' + a.finished],
    ['Доля побед', percent(a.wins, a.finished)],
    ['Медиана забега', duration(a.duration?.median)],
    ['P95 кадра', a.stages.total ? seconds(a.stages.total.p95) + ' с' : '—'],
    ['Время Codex', duration(a.attempts.reduce((sum, r) => sum + r.codex, 0))],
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
    ['Старт · №', 'Результат', 'Время', 'Билд', 'Кадры', 'P95, с', 'Codex · вызовы / с'],
    a.attempts.map((r) => {
      const start = element(
        'td',
        new Date(r.start * 1000).toLocaleString('ru', {
          day: '2-digit',
          month: '2-digit',
          hour: '2-digit',
          minute: '2-digit',
        }) +
          ' · №' +
          r.number,
      );
      start.append(
        document.createElement('br'),
        element('small', r.chapter + (r.partial ? ' · с середины, вне сводки побед' : '')),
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
          labels[r.result] || 'Без итога',
          r.result === 'victory' ? 'good' : r.result ? 'bad' : '',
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
    ['Навык', 'Забеги', 'Победы', 'С навыком', 'Без навыка', 'Забеги без'],
    a.skills.map((s) => [
      s.name,
      s.count,
      s.wins,
      percent(s.wins, s.count),
      percent(a.wins - s.wins, a.finished - s.count),
      a.finished - s.count,
    ]),
    'Нужен завершённый забег с навыками',
  );
  speedTable('stageTable', 'Этап', a.stages);
  speedTable('screenTable', 'Экран', a.screens);
  $('pending').textContent = 'Вызовы без записанного ответа: ' + a.pending;
  speedTable('modelTable', 'Ответ', a.model);
}
let analysisRequest = 0;
export async function loadAnalytics() {
  if ($('game').hidden) return;
  const request = ++analysisRequest;
  try {
    const response = await fetch('/analytics?run=' + encodeURIComponent($('scope').value), {
      cache: 'no-store',
    });
    if (!response.ok) throw Error();
    const data = await response.json();
    if (request === analysisRequest) drawAnalytics(data);
  } catch {
    if (request === analysisRequest)
      $('analysisStatus').textContent = 'Не удалось обновить аналитику. Повтор через 15 секунд.';
  }
}
$('scope').onchange = loadAnalytics;
setInterval(loadAnalytics, 15000);
