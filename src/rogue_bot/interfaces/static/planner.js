import { $, bind, locale, showError, t } from './i18n.js';
import { renderInventory, renderRunes } from './build.js';

const sites = ['https://rogue.desoware.nl', 'https://rogue.desoware.com'];
let popup, expires, saved, preview, pending, busy = false;
let revision = 0;

// The user runs this bookmark on the planner page. Keep it self-contained
// and transfer only build fields to the exact local origin.
async function sendBuild(origins, target, instructions) {
  if (!origins.includes(location.origin) || !opener || opener.closed) {
    alert(instructions);
    return;
  }
  try {
    const frame = document.querySelector('iframe.rlp-frame');
    const { format, version, sections, sectionStatus } = await frame.readPlannerBuild(() => {}, false);
    for (const key of ['equipmentRunes', 'equippedBuild']) {
      if (sectionStatus?.[key]?.ok === false || sections[key]?.ok === false) throw Error();
    }
    const { equipmentRunes: gear, equippedBuild: worn } = sections;
    const uid = /^player\/([a-zA-Z0-9_-]{1,128})$/.exec(frame.plannerScope)?.[1];
    if (uid && [gear.uid, worn.uid].some(id => id && String(id) !== uid)) throw Error();
    const sectionsToSend = {
      equipmentRunes: { uid: uid || gear.uid, pieces: gear.pieces, runes: gear.runes },
      equippedBuild: {
        uid: worn.uid,
        build: {
          slots: worn.build.slots.map(({ slot, id, level, rarity, runeSlots }) =>
            ({ slot, id, level, rarity, runeSlots })),
          runes: worn.build.runes.map(({ onSlot, runeId, rarity }) => ({ onSlot, runeId, rarity })),
        },
      },
    };
    for (const key of ['heroes', 'pets', 'sentinels', 'mounts']) {
      sectionsToSend.equippedBuild.build[key] = worn.build[key]?.filter(Boolean).map(
        ({ id, name, level, rarity, star, awaken, equipped, evolved, mastery }) =>
          ({ id, name, level, rarity, star, awaken, equipped, evolved, mastery }),
      );
    }
    if (sections.loadouts?.loadouts) {
      sectionsToSend.loadouts = { loadouts: sections.loadouts.loadouts.map(
        ({ name, gear, runes, missing, hero }) => ({ name, gear, runes, missing, hero }),
      ) };
    }
    opener.postMessage({ type: 'rogue-build', data: { format, version, sections: sectionsToSend } }, target);
    opener.focus();
  } catch {
    alert(instructions);
  }
}

function status(key) {
  $('plannerStatus').hidden = !key;
  if (key) bind('plannerStatus', key);
}

function showCalculations(calculated) {
  const panel = $('plannerNumbers');
  panel.replaceChildren();
  for (const [mode, values] of Object.entries(calculated)) {
    const section = document.createElement('details');
    const title = document.createElement('summary');
    bind(title, 'planner.' + mode);
    const list = document.createElement('dl');
    for (const [group, numbers] of Object.entries(values)) {
      const entries = typeof numbers === 'number' ? [[group, numbers]] : Object.entries(numbers);
      for (const [name, value] of entries) {
        const row = document.createElement('div');
        const term = document.createElement('dt');
        const amount = document.createElement('dd');
        term.textContent = group === 'power' ? t('planner.power') : group + ' · ' + name;
        amount.textContent = String(value);
        row.append(term, amount);
        list.append(row);
      }
    }
    section.append(title, list);
    if (list.childElementCount) panel.append(section);
  }
}

function showLoadouts(loadouts, team) {
  $('plannerLoadouts').hidden = !loadouts.length;
  bind('loadoutTitle', 'planner.loadouts', { count: loadouts.length });
  $('loadoutList').replaceChildren(...loadouts.map(({ name, gear, missing, ignored }) => {
    const row = document.createElement('li');
    row.textContent = t('planner.preset', { name, count: Object.keys(gear).length });
    if (missing || ignored) {
      const warning = document.createElement('small');
      bind(warning, 'planner.incomplete', { missing, ignored });
      row.append(warning);
    }
    return row;
  }));
  const groups = Object.entries(team).filter(([, entries]) => entries.length);
  $('plannerTeam').hidden = !groups.length;
  $('teamList').replaceChildren(...groups.map(([group, entries]) => {
    const row = document.createElement('li');
    const members = entries.map(member => {
      const name = member.name || member.id;
      return member.level == null ? name : t('planner.member', { name, level: member.level });
    });
    row.textContent = t('planner.' + group) + ' · ' + members.join(', ');
    return row;
  }));
}

function draw() {
  const snapshot = preview || saved;
  $('plannerResult').hidden = !snapshot;
  $('plannerActions').hidden = !preview;
  if (!snapshot) return;
  const source = t('planner.' + snapshot.source);
  const title = preview ? source : t('planner.saved', {
    source, date: new Date(snapshot.observed_at * 1000).toLocaleString(locale),
  });
  $('plannerTitle').textContent = title;
  const meta = [t(snapshot.source === 'hq' ? 'planner.account_hint' : 'planner.model_hint')];
  if (snapshot.version) meta.push(snapshot.version);
  if (snapshot.exported_at) meta.push(new Date(snapshot.exported_at).toLocaleString(locale));
  $('plannerMeta').textContent = meta.join(' · ');
  showCalculations(snapshot.calculated);
  showLoadouts(snapshot.loadouts || [], snapshot.team || {});
  renderInventory($('plannerInventory'), snapshot);
  $('unplaced').hidden = !snapshot.unplaced.length;
  renderRunes($('unplacedTitle'), $('unplacedRunes'), snapshot.unplaced, 'planner.unplaced');
}

export async function loadPlanner() {
  if (busy || preview) return;
  const id = ++revision;
  try {
    const response = await fetch('/planner', { cache: 'no-store' });
    if (!response.ok) throw Error();
    const data = await response.json();
    if (id !== revision) return;
    saved = data;
    draw();
  } catch {
    if (id === revision) showError('plannerError', { key: 'errors.build_storage' });
  }
}

async function submit(body, save = false) {
  if (busy) return;
  popup = null;
  busy = true;
  revision++;
  const buttons = ['choosePlanner', 'openHQ', 'savePlanner', 'cancelPlanner'];
  for (const id of buttons) $(id).disabled = true;
  status(save ? 'planner.saving' : 'planner.reading');
  showError('plannerError', null);
  try {
    const response = await fetch(save ? '/planner/import?save=true' : '/planner/import', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body,
    });
    const data = await response.json();
    if (!response.ok) {
      showError('plannerError', data.detail?.key ? data.detail : { key: 'errors.planner_file' });
      return;
    }
    if (save) {
      saved = data;
      preview = pending = null;
    } else {
      preview = data;
      pending = body;
    }
    draw();
    $('plannerResult').open = true;
  } catch {
    showError('plannerError', { key: 'page.disconnected' });
  } finally {
    busy = false;
    status(null);
    for (const id of buttons) $(id).disabled = !!preview && ['choosePlanner', 'openHQ'].includes(id);
  }
}

$('cancelPlanner').onclick = () => {
  preview = pending = null;
  $('openHQ').disabled = $('choosePlanner').disabled = false;
  showError('plannerError', null);
  draw();
};
$('savePlanner').onclick = () => submit(pending, true);
$('choosePlanner').onclick = () => $('plannerFile').click();
$('plannerFile').onchange = () => {
  const file = $('plannerFile').files[0];
  $('plannerFile').value = '';
  if (file && !preview) submit(file);
};

$('openHQ').onclick = () => {
  popup = window.open(sites[0] + '/planner', '_blank');
  expires = Date.now() + 10 * 60 * 1000;
  showError('plannerError', null);
  status(popup ? 'planner.waiting' : 'planner.blocked');
};
window.addEventListener('message', event => {
  if (!popup || event.source !== popup || !sites.includes(event.origin)) return;
  if (event.data?.type !== 'rogue-build' || event.data.data?.format !== 'rogue-planner-rogue-hq-export') return;
  if (Date.now() > expires) return status('planner.expired');
  submit(JSON.stringify(event.data.data));
});
$('hqBookmark').onclick = event => {
  event.preventDefault();
  status('planner.drag');
};
document.addEventListener('localechange', () => {
  const args = JSON.stringify([sites, location.origin, t('planner.instructions')]);
  const code = '(' + sendBuild.toString() + ')(...' + args + ')';
  $('hqBookmark').href = 'javascript:void%20' + encodeURIComponent(code);
  draw();
});
