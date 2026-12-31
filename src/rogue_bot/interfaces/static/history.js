import { $, bind, label, t } from './i18n.js';

let historyRows = [], historyKey;
document.addEventListener('localechange', drawHistory);

export function renderHistory(s, modes) {
  const active = s.active;
  $('journal').hidden = !s.stats && !s.history?.length;
  $('historyMode').textContent = modes[s.stats?.mode]?.title || '';
  $('runMetrics').hidden = active || s.stats?.mode === 'daily';
  const fishing = (s.options?.mode ?? s.stats?.mode) === 'fishing';
  $('fishingResults').hidden = active || s.stats?.mode !== 'fishing' || !s.stats.starts;
  bind('startsLabel', fishing ? 'form.casts' : 'form.runs');
  $('starts').textContent = s.stats ? s.stats.starts + (s.stats.limit ? ' / ' + s.stats.limit : '') : '—';
  $('calls').textContent = s.stats?.calls ?? '—';
  bind('summary', active ? 'history.current' : s.status === 'done' ? 'form.result' : s.run ? 'history.last' : 'history.series');
  $('winCell').hidden = fishing || s.stats?.wins == null;
  $('wins').textContent = s.stats?.wins ?? '—';
  $('callCell').hidden = !s.stats?.calls;
  const rows = s.history.filter((row) => row[2] || row[1].grade);
  const key = JSON.stringify([s.run, rows]);
  if (historyKey === key) return;
  historyKey = key;
  historyRows = rows;
  drawHistory();
}

function drawHistory() {
  const rows = historyRows
    .map(([ts, v, action]) => {
      const row = document.createElement('article'),
        time = document.createElement('time'),
        body = document.createElement('div'),
        detail = document.createElement('small');
      time.textContent = ts;
      body.textContent = label(action) + (action === 'stat' ? ' ' + v.stat : '');
      detail.textContent =
        v.skills?.filter(Boolean).join(' · ') || t('reason.' + v.reason, {}, v.reason || '');
      if (v.screen === 'patrol' && Number.isInteger(v.seconds))
        detail.textContent = new Date(v.seconds * 1000).toISOString().slice(11, 19);
      if (action === 'claim_quest') detail.textContent = v.title;
      if (action === 'sweep') detail.textContent = v.mode === 'mine' ? 'Crystal Mines' : 'Pet Kingdom';
      if (action === 'quick_energy') detail.textContent = t('form.energy', { value: v.cost });
      if (action === 'ready')
        detail.textContent = ['Elite', t('history.chapter', { level: v.level }), v.map_name]
          .filter(Boolean)
          .join(' · ');
      if (action === 'home')
        detail.textContent = v.cost ? 'Elite · ' + t('form.energy', { value: v.cost }) : v.chapter;
      if (action === 'dig')
        detail.textContent = t('history.cell', { column: v.cell[0] + 1, row: v.cell[1] + 1 });
      if (v.screen === 'dice') detail.textContent = t('history.points', { points: v.points });
      if (v.grade) {
        body.textContent = v.grade;
        detail.textContent = '';
      }
      if (v.screen === 'lake' && v.map_name && v.total_kg != null)
        detail.textContent = t('history.lake_progress', {
          ...v,
          progress: v.goal_kg ? [v.total_kg, v.goal_kg].join(' / ') : v.total_kg,
        });
      if (action === 'leave_exchange')
        detail.textContent = t('history.exchanges', { used: v.used });
      if (action === 'caught') detail.textContent = [v.fish, v.weight].filter(Boolean).join(' · ');
      if (action === 'reel')
        detail.textContent = [
          v.rarity && t('history.prediction', { rarity: v.rarity }),
          t('history.' + v.color),
          t('history.line', v),
        ].filter(Boolean).join(' · ');
      body.append(detail);
      row.append(time, body);
      return row;
    });
  const offset = $('history').scrollTop;
  $('history').replaceChildren(...rows);
  $('history').scrollTop = offset;
  if (!rows.length) {
    const empty = document.createElement('small');
    empty.textContent = t('history.empty');
    $('history').append(empty);
  }
}
