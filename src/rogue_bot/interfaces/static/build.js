import { $, bind, locale, showError, t } from './i18n.js';

let revision, data, inventory, request = 0;

export function renderBuild(state) {
  const reading = state.device_action === 'inventory';
  const running = reading || state.device_action === 'stats';
  $('scan').disabled = state.active || !!state.manual || !!state.device_action;
  $('scanInventory').disabled = $('scan').disabled;
  $('scanInventory').hidden = $('scan').hidden = running;
  $('cancelScan').hidden = !running;
  if (reading) bind('buildHint', 'inventory.running', { count: state.inventory_count });
  else bind('buildHint', running ? 'build.running' : $('scan').disabled ? 'build.busy' : 'build.help');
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

function node(tag, text) {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function runeLabel(rune) {
  const line = node('li', rune.rarity + ' · ' + rune.text);
  line.dataset.rarity = rune.rarity;
  if (!rune.key) line.append(node('small', t('inventory.unknown')));
  return line;
}

function itemCard(item, ordered) {
  const card = document.createElement('article');
  const rank = item.rank ? ' +' + item.rank : '';
  const name = node('strong', item.name + rank);
  name.dataset.rarity = item.rarity;
  card.append(
    node('small', t('inventory.' + (item.position || item.slot))),
    name,
    node('span', item.rarity + ' · ' + t('inventory.level', item)),
  );
  if (item.basic.length) card.append(node('small', item.basic.join(' · ')));
  if (item.infusion)
    card.append(node('small', [t('inventory.infusion', { level: item.infusion }), ...item.bonuses].join(' · ')));
  const sockets = document.createElement(ordered ? 'ol' : 'ul');
  let locked = 0;
  let unknown = 0;
  for (const [index, rune] of item.sockets.entries()) {
    if (rune === 'locked') {
      locked++;
      continue;
    }
    if (rune === 'unknown') {
      unknown++;
      continue;
    }
    const row = rune === 'empty' ? node('li', t('inventory.empty_socket')) : runeLabel(rune);
    if (ordered) row.value = index + 1;
    sockets.append(row);
  }
  if (sockets.childElementCount) card.append(sockets);
  if (unknown) card.append(node('small', t('planner.filled', { filled: item.filled, total: unknown })));
  if (locked) card.append(node('small', t('inventory.locked', { count: locked })));
  return card;
}

function drawInventory() {
  $('inventoryResults').hidden = !inventory;
  if (!inventory) return bind('inventoryInfo', 'inventory.empty');
  const date = new Date(inventory.observed_at * 1000).toLocaleString(locale);
  bind('inventoryInfo', 'inventory.updated', { date, device: inventory.serial });
  renderInventory($('inventoryResults'), inventory);
}

export function renderInventory(root, snapshot) {
  const part = name => root.querySelector('.' + name);
  const worn = snapshot.items.filter(item => item.position);
  const spares = snapshot.items.filter(item => !item.position);
  const installed = worn.flatMap(item => item.sockets).filter(rune => rune.text);
  bind(part('equippedTitle'), 'inventory.equipped', { items: worn.length, runes: installed.length });
  bind(part('sparesTitle'), 'inventory.spares', { count: spares.length });
  const ordered = snapshot.source !== 'hq';
  part('equipped').replaceChildren(...worn.map(item => itemCard(item, ordered)));
  const groups = new Map();
  for (const item of spares) {
    const key = JSON.stringify(item);
    const group = groups.get(key);
    if (group) group.count++;
    else groups.set(key, { item, count: 1 });
  }
  part('spares').replaceChildren(...Array.from(groups.values(), ({ item, count }) => {
    const card = itemCard(item, ordered);
    if (count > 1) card.querySelector('strong').prepend(count + ' × ');
    return card;
  }));
  renderRunes(part('runesTitle'), part('looseRunes'), snapshot.runes, 'inventory.runes');
}

export function renderRunes(title, list, runes, key) {
  bind(title, key, { count: runes.reduce((sum, rune) => sum + rune.quantity, 0) });
  list.replaceChildren(...runes.map(rune => {
    const row = runeLabel(rune);
    row.prepend(node('strong', rune.quantity + ' × ' + t('inventory.' + rune.slot) + ' · '));
    return row;
  }));
}

export async function loadBuild() {
  const id = ++request;
  async function load(path, target, render) {
    try {
      const response = await fetch(path, { cache: 'no-store' });
      if (!response.ok) throw Error();
      const result = await response.json();
      if (id === request) render(result);
    } catch {
      if (id === request) bind(target, 'errors.build_storage');
    }
  }
  await Promise.all([
    load('/build', 'buildInfo', result => { data = result; draw(); }),
    load('/inventory', 'inventoryInfo', result => { inventory = result; drawInventory(); }),
  ]);
}

document.addEventListener('localechange', () => {
  if (data) draw();
  if (inventory) drawInventory();
});
