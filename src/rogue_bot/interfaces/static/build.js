import { $, bind, locale, showError, t } from './i18n.js';

let revision, data, request = 0;

export function renderBuild(state) {
  const running = state.device_action === 'stats';
  $('scan').disabled = state.active || !!state.manual || !!state.device_action;
  $('scan').hidden = running;
  $('cancelScan').hidden = !running;
  bind('buildHint', running ? 'build.running' : $('scan').disabled ? 'build.busy' : 'build.help');
  showError('buildError', state.build_error);
  if (state.build_revision !== revision) {
    revision = state.build_revision;
    if (!$('build').hidden) loadBuild();
  }
}

function draw() {
  $('buildResults').hidden = !data;
  if (!data) return bind('buildInfo', 'build.empty');
  const date = new Date(data.observed_at * 1000).toLocaleString(locale);
  bind('buildInfo', 'build.updated', { date, device: data.serial, count: data.stats.length });
  const summary = $('buildSummary');
  const stats = $('buildStats');
  summary.replaceChildren();
  stats.replaceChildren();
  function metric(name, value) {
    const card = document.createElement('div');
    const caption = document.createElement('small');
    caption.textContent = name;
    const number = document.createElement('strong');
    number.textContent = value;
    card.append(caption, number);
    summary.append(card);
  }
  for (const row of data.stats) {
    if (['Shuriken DMG', 'Skill DMG', 'Physical DMG', 'Final ATK'].includes(row.name))
      metric(row.name, row.display);
    const line = document.createElement('div');
    const name = document.createElement('dt');
    name.textContent = row.name;
    const value = document.createElement('dd');
    value.textContent = row.display;
    line.append(name, value);
    stats.append(line);
  }
  if (data.hit != null) {
    const damage = data.hit.toLocaleString(locale, { notation: 'compact', maximumFractionDigits: 1 });
    metric(t('build.hit'), '≈ ' + damage);
  }
  $('unobserved').replaceChildren(...data.unobserved.map((label) => {
    const entry = document.createElement('li');
    entry.textContent = label;
    return entry;
  }));
}

export async function loadBuild() {
  const id = ++request;
  try {
    const response = await fetch('/build', { cache: 'no-store' });
    if (!response.ok) throw Error();
    const result = await response.json();
    if (id !== request) return;
    data = result;
    draw();
  } catch {
    if (id === request) bind('buildInfo', 'errors.build_storage');
  }
}
document.addEventListener('localechange', () => { if (data) draw(); });
