import { $ } from './common.js';
import { stopVideo } from './video.js';
import { loadAnalytics } from './analytics.js';

export function initSetup(refresh) {
  let manualSetup = false,
    setupTimer,
    gameTimer,
    currentTask = '';
  function openGame(portable) {
    clearTimeout(setupTimer);
    $('wizard').hidden = true;
    $('game').hidden = false;
    $('settings').hidden = !portable;
    $('status').hidden = false;
    if (!gameTimer) {
      refresh();
      loadAnalytics();
      gameTimer = setInterval(refresh, 1800);
    }
  }
  function drawSetup(s) {
    if (!s.enabled || (!manualSetup && !s.busy && s.completed && s.ready)) return openGame(s.enabled);
    clearInterval(gameTimer);
    gameTimer = null;
    stopVideo();
    $('wizard').hidden = false;
    $('game').hidden = true;
    $('settings').hidden = true;
    $('status').hidden = true;
    const steps = { tools: s.ocr, adb: s.adb, device: s.device };
    const count = Object.values(steps).filter(Boolean).length;
    $('setupCount').textContent = count + ' из 3';
    $('bar').style.width = (100 * count) / 3 + '%';
    Object.entries(steps).forEach(([name, ok], i) => {
      const row = $(name + 'Step');
      row.dataset.ready = !!ok;
      row.querySelector('span').textContent = ok ? '✓' : i + 1;
    });
    $('toolsNote').textContent = steps.tools
      ? 'Tesseract OCR · English · scrcpy'
      : s.busy
        ? 'Проверяем файлы и восстанавливаем компоненты…'
        : 'Распакуй архив целиком и повтори проверку.';
    $('login').hidden = !!s.login;
    $('loginStep').dataset.ready = !!s.login;
    $('adb').hidden = $('terms').hidden = s.adb !== false;
    $('adbNote').hidden = s.adb === false;
    $('adbNote').textContent = s.adb ? 'ADB доступен.' : 'Проверяем наличие ADB на компьютере.';
    $('setupError').hidden = !s.error;
    $('setupError').textContent = s.error || '';
    $('setupInfo').textContent = s.busy
      ? {
          login: 'Заверши вход в браузере. Если окно не открылось, проверь консоль Rogue Bot.',
          adb: 'Загружаем ADB с сайта Google…',
          update: 'Проверяем GitHub Releases…',
        }[currentTask] || 'Проверяем настройки…'
      : s.ready
        ? 'Всё готово. Открой Rogue Legend на телефоне.'
        : 'После подключения телефона нажми «Проверить снова».';
    for (const id of ['login', 'adb', 'check', 'update']) $(id).disabled = s.busy;
    $('finish').disabled = s.busy || !s.ready;
    $('version').textContent =
      'Rogue Bot ' +
      s.version +
      (s.latest
        ? s.latest === 'v' + s.version
          ? ' · Установлена последняя версия'
          : ' · На GitHub ' + s.latest
        : '');
    $('release').hidden = !s.latest || s.latest === 'v' + s.version;
    if (s.busy) setupTimer = setTimeout(() => setupRequest(), 800);
  }
  async function setupRequest(action) {
    clearTimeout(setupTimer);
    if (action) {
      currentTask = action;
      for (const b of $('wizard').querySelectorAll('button')) b.disabled = true;
    }
    try {
      const res = await fetch(action ? '/setup/' + action : '/setup', {
        method: action ? 'POST' : 'GET',
        cache: 'no-store',
      });
      if (!res.ok) throw Error();
      if (action === 'finish') manualSetup = false;
      drawSetup(await res.json());
    } catch {
      $('status').textContent = 'Нет связи с программой';
      $('setupError').textContent =
        'Не удалось выполнить проверку. Перезапусти Rogue Bot или обнови страницу.';
      $('setupError').hidden = false;
      $('check').disabled = false;
    }
  }
  for (const id of ['check', 'login', 'adb', 'finish', 'update']) $(id).onclick = () => setupRequest(id);
  $('settings').onclick = () => {
    manualSetup = true;
    setupRequest('check');
  };

  setupRequest();
}
