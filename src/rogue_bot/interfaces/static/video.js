import { $ } from './common.js';
const screenCanvas = $('phone'),
  paint = screenCanvas.getContext('2d', { alpha: false });
let watching = false,
  connection,
  retryTimer;
function videoStatus(message, live = false) {
  screenCanvas.hidden = !live;
  $('placeholder').hidden = live;
  $('caption').textContent = message;
  $('caption').classList.toggle('live', live);
  $('expand').disabled = !live;
}
export function stopVideo(message = 'Трансляция выключена') {
  watching = false;
  clearTimeout(retryTimer);
  connection?.abort();
  $('watch').textContent = 'Включить трансляцию';
  screenCanvas.width = 0;
  videoStatus(message);
  if (document.fullscreenElement === screenCanvas) document.exitFullscreen();
}
function showFrame(frame) {
  try {
    if (screenCanvas.width !== frame.displayWidth || screenCanvas.height !== frame.displayHeight) {
      screenCanvas.width = frame.displayWidth;
      screenCanvas.height = frame.displayHeight;
    }
    paint.drawImage(frame, 0, 0);
    if (screenCanvas.hidden)
      videoStatus('В эфире · ' + frame.displayWidth + ' × ' + frame.displayHeight, true);
  } finally {
    frame.close();
  }
}
// HTTP chunks can split the length field or contain several complete frames.
async function* accessUnits(body) {
  const reader = body.getReader();
  let buffer = new Uint8Array(0);
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) return;
      const bytes = new Uint8Array(buffer.length + value.length);
      bytes.set(buffer);
      bytes.set(value, buffer.length);
      buffer = bytes;
      while (buffer.length >= 4) {
        const header = new DataView(buffer.buffer, buffer.byteOffset).getUint32(0);
        const size = header & 0x7fffffff;
        if (!size || size > 8388608) throw Error('Invalid video packet');
        if (buffer.length < 4 + size) break;
        yield { type: header >>> 31 ? 'key' : 'delta', data: buffer.subarray(4, 4 + size) };
        buffer = buffer.subarray(4 + size);
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
  }
}
function avcCodec(data) {
  // The SPS after an Annex B start code carries profile, constraints and level.
  for (let i = 3; i < data.length - 3; i++) {
    if (data[i - 3] === 0 && data[i - 2] === 0 && data[i - 1] === 1 && (data[i] & 31) === 7) {
      return (
        'avc1.' +
        Array.from(data.subarray(i + 1, i + 4), (x) => x.toString(16).padStart(2, '0')).join('')
      );
    }
  }
  throw Error('Missing H.264 configuration');
}
async function startVideo() {
  if (!window.VideoDecoder)
    return stopVideo('Для просмотра открой панель в Chrome или Edge с поддержкой H.264.');
  watching = true;
  $('watch').textContent = 'Отключить трансляцию';
  videoStatus('Подключение к телефону…');
  const session = (connection = new AbortController());
  let decoder,
    decoded = false;
  try {
    const res = await fetch('/live', { method: 'POST', signal: session.signal });
    if (res.status === 409) return stopVideo('Трансляция открыта в другой вкладке.');
    if (!res.ok) throw Error('HTTP ' + res.status);
    decoder = new VideoDecoder({
      output(frame) {
        if (session.signal.aborted) return frame.close();
        decoded = true;
        showFrame(frame);
      },
      error() {
        if (!session.signal.aborted)
          stopVideo('Не удалось декодировать H.264. Попробуй Chrome или Edge.');
      },
    });
    for await (const packet of accessUnits(res.body)) {
      if (decoder.state === 'unconfigured') {
        if (packet.type !== 'key') continue;
        decoder.configure({ codec: avcCodec(packet.data), optimizeForLatency: true });
      }
      if (decoder.decodeQueueSize > 12) throw Error('Decoder behind');
      decoder.decode(
        new EncodedVideoChunk({ ...packet, timestamp: Math.round(performance.now() * 1000) }),
      );
    }
  } catch (error) {
    if (!session.signal.aborted) console.warn('scrcpy', error);
  } finally {
    if (decoder && decoder.state !== 'closed') decoder.close();
    if (!session.signal.aborted) {
      session.abort();
      videoStatus(
        decoded
          ? 'Связь потеряна. Переподключение…'
          : 'Проверь USB и доступ к scrcpy. Повтор через 5 с.',
      );
      retryTimer = setTimeout(startVideo, decoded ? 1500 : 5000);
    }
  }
}
$('watch').onclick = () => (watching ? stopVideo() : startVideo());
$('expand').hidden = !document.fullscreenEnabled;
$('expand').onclick = () => screenCanvas.requestFullscreen();
window.addEventListener('pagehide', () => stopVideo());
