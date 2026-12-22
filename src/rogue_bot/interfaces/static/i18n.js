export const $ = (id) => document.getElementById(id);
let catalogs;
let plurals;
export let locale;
const params = new WeakMap();

function lookup(language, key) {
  let value = catalogs[language];
  for (const part of key.split('.')) {
    if (!value || !Object.hasOwn(value, part)) return;
    value = value[part];
  }
  return value;
}

export function t(key, values = {}, fallback = key) {
  let text = lookup(locale, key) ?? lookup('en', key);
  if (text && typeof text === 'object' && 'count' in values) {
    text = text[plurals.select(values.count)] ?? text.other;
  }
  if (typeof text !== 'string') return fallback;
  return text.replace(/\{(\w+)\}/g, (token, name) => {
    const value = values[name];
    if (value?.key) return t(value.key, value.params);
    if (name === 'action') return label(value);
    if (name === 'reason') return t('reason.' + value, {}, label(value));
    return value ?? token;
  });
}

// Keep the key and arguments on live controls so changing language never replays their actions.
export function bind(target, key, values = {}) {
  const node = typeof target === 'string' ? $(target) : target;
  node.dataset.i18n = key;
  params.set(node, values);
  const text = t(key, values);
  if (node.textContent !== text) node.textContent = text;
}

export function showError(id, error) {
  $(id).hidden = !error;
  if (error) bind(id, error.key || 'errors.parameters', error.params);
}

export function label(name, fallback = name) {
  return t('actions.' + name, {}, fallback);
}

function browserLanguage() {
  for (const tag of navigator.languages) {
    const code = tag.toLowerCase().split('-')[0];
    if (Object.hasOwn(catalogs, code)) return code;
  }
  return 'en';
}

function apply(choice) {
  locale = choice === 'auto' ? browserLanguage() : choice;
  plurals = new Intl.PluralRules(locale);
  document.documentElement.lang = locale;
  for (const node of document.querySelectorAll('[data-i18n]'))
    bind(node, node.dataset.i18n, params.get(node));
  for (const node of document.querySelectorAll('[data-i18n-aria]'))
    node.setAttribute('aria-label', t(node.dataset.i18nAria));
  for (const node of document.querySelectorAll('[data-i18n-title]'))
    node.title = t(node.dataset.i18nTitle);
  document.dispatchEvent(new Event('localechange'));
}

export function initLanguage(resources, configured = 'auto') {
  catalogs = resources;
  const select = $('language');
  select.add(new Option('', 'auto'));
  select.options[0].dataset.i18n = 'locale.auto';
  for (const [code, catalog] of Object.entries(catalogs)) {
    const option = new Option(catalog.locale.name, code);
    option.lang = code;
    select.add(option);
  }
  let saved;
  try {
    saved = localStorage.getItem('language');
  } catch {} // Language switching also works with browser storage disabled.
  select.value = saved === 'auto' || Object.hasOwn(catalogs, saved) ? saved : configured;
  if (!select.value) select.value = 'auto';
  select.onchange = () => {
    apply(select.value);
    try {
      localStorage.setItem('language', select.value);
    } catch {}
  };
  window.addEventListener('languagechange', () => {
    if (select.value === 'auto') apply('auto');
  });
  apply(select.value);
  select.closest('label').hidden = false;
}
