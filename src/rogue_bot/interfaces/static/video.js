import { $, bind } from './i18n.js';
import { painted, setView } from './manual.js';

const screenCanvas = $('phone'),
  paint = screenCanvas.getContext('2d', { alpha: false });
let watching = false,
  connection,
  retryTimer;
function videoStatus(message, size) {
  const live = !!size;
  if (!live) setView(null);
  $('viewer').classList.toggle('watching', live);
  if (watching) bind('watch', live ? 'video.hide' : 'video.off');
  screenCanvas.hidden = !live;
  $('placeholder').hidden = live;
  bind('caption', message, size);
  $('caption').classList.toggle('live', live);
  $('expand').disabled = !live;
}
export function stopVideo(message = 'video.stopped') {
  watching = false;
  clearTimeout(retryTimer);
  connection?.abort();
  bind('watch', 'video.on');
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
    painted(frame.timestamp);
    if (screenCanvas.hidden) {
      videoStatus('video.live', { width: frame.displayWidth, height: frame.displayHeight });
      if (matchMedia('(max-width: 820px)').matches)
        $('viewer').scrollIntoView({ block: 'nearest' });
    }
  } finally {
    frame.close();
  }
}
// HTTP chunks can split the length field or contain several complete frames.
export async function* accessUnits(body) {
  const reader = body.getReader();
  const header = new Uint8Array(4), length = new DataView(header.buffer);
  let headerBytes = 0, size = 0, type, data, written = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) return;
      let offset = 0;
      while (offset < value.length) {
        if (headerBytes < 4) {
          const count = Math.min(4 - headerBytes, value.length - offset);
          header.set(value.subarray(offset, offset + count), headerBytes);
          headerBytes += count;
          offset += count;
          if (headerBytes < 4) continue;
          const word = length.getUint32(0);
          size = word & 0x7fffffff;
          if (!size || size > 8388608) throw Error('Invalid video packet');
          type = word >>> 31 ? 'key' : 'delta';
        }
        // Keep contiguous payloads as views. Allocate once for a split payload.
        const count = Math.min(size - written, value.length - offset);
        if (!count) continue;
        const part = value.subarray(offset, offset + count);
        offset += count;
        if (count === size) {
          data = part;
        } else {
          data ??= new Uint8Array(size);
          data.set(part, written);
        }
        written += count;
        if (written === size) {
          yield { type, data };
          data = null;
          headerBytes = written = 0;
        }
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
  if (!window.VideoDecoder) return stopVideo('video.unsupported');
  watching = true;
  bind('watch', 'video.off');
  videoStatus('video.connecting');
  const session = (connection = new AbortController());
  let decoder,
    decoded = false;
  try {
    const res = await fetch('/live', { method: 'POST', signal: session.signal });
    if (session.signal.aborted) return;
    if (res.status === 409) return stopVideo('errors.stream_busy');
    if (!res.ok) throw Error('HTTP ' + res.status);
    const tagged = res.headers.get('X-Rogue-View');
    setView(tagged);
    decoder = new VideoDecoder({
      output(frame) {
        if (session.signal.aborted) return frame.close();
        decoded = true;
        showFrame(frame);
      },
      error() {
        if (!session.signal.aborted) stopVideo('video.decode');
      },
    });
    for await (const packet of accessUnits(res.body)) {
      let timestamp = Math.round(performance.now() * 1000);
      if (session.signal.aborted) return;
      if (tagged) {
        if (packet.data.length <= 4) throw Error('Missing tagged frame data');
        timestamp = new DataView(packet.data.buffer, packet.data.byteOffset).getUint32(0);
        packet.data = packet.data.subarray(4);
      }
      if (decoder.state === 'unconfigured') {
        if (packet.type !== 'key') continue;
        decoder.configure({ codec: avcCodec(packet.data), optimizeForLatency: true });
      }
      if (decoder.decodeQueueSize > 12) throw Error('Decoder behind');
      decoder.decode(new EncodedVideoChunk({ ...packet, timestamp }));
    }
  } catch (error) {
    if (!session.signal.aborted) console.warn('Video', error);
  } finally {
    if (decoder && decoder.state !== 'closed') decoder.close();
    if (!session.signal.aborted) {
      session.abort();
      videoStatus(decoded ? 'video.lost' : 'video.retry');
      retryTimer = setTimeout(startVideo, decoded ? 1500 : 5000);
    }
  }
}
$('watch').onclick = () => (watching ? stopVideo() : startVideo());
$('expand').hidden = !document.fullscreenEnabled;
$('expand').onclick = () => screenCanvas.requestFullscreen();
window.addEventListener('pagehide', () => stopVideo());
