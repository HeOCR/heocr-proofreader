const HOST = 'donate.heocr.org';
const LIMIT = 12 * 1024 * 1024;
const CONSENT_VERSION = 1;
const PRINTS = new Set(['modern', 'old', 'pointed', 'unknown']);
const KINDS = new Set(['text', 'heading', 'verse', 'footnote', 'running_head', 'page_number', 'caption']);
const keys = (value, names) => value !== null && typeof value === 'object' && !Array.isArray(value) &&
  Object.keys(value).length === names.length && names.every(name => Object.hasOwn(value, name));
const str = (value, max) => typeof value === 'string' && value.length <= max;
const array = (value, max, check) => Array.isArray(value) && value.length <= max && value.every(check);

// Parse JPEG marker segments and scan data, rejecting truncated or malformed streams.
function jpeg(bytes) {
  if (bytes.length < 16 || bytes[0] !== 0xff || bytes[1] !== 0xd8) return false;
  let i = 2, frame = false, scan = false;
  while (i < bytes.length) {
    if (bytes[i++] !== 0xff) return false;
    while (bytes[i] === 0xff) i++;
    const marker = bytes[i++];
    if (marker === 0xd9) return frame && scan && i === bytes.length;
    if (marker === 0xd8 || marker === 0 || marker === undefined || (marker >= 0xd0 && marker <= 0xd7)) return false;
    if (marker === 0x01) continue;
    if (i + 2 > bytes.length) return false;
    const length = bytes[i] * 256 + bytes[i + 1];
    if (length < 2 || i + length > bytes.length) return false;
    if ([0xc0, 0xc1, 0xc2].includes(marker)) {
      if (length < 11 || bytes[i + 3] * 256 + bytes[i + 4] === 0 || bytes[i + 5] * 256 + bytes[i + 6] === 0) return false;
      frame = true;
    }
    i += length;
    if (marker === 0xda) {
      if (!frame || length < 8) return false;
      scan = true;
      while (i < bytes.length) {
        if (bytes[i++] !== 0xff) continue;
        while (bytes[i] === 0xff) i++;
        const next = bytes[i];
        if (next === 0 || (next >= 0xd0 && next <= 0xd7)) { i++; continue; }
        i--; break;
      }
    }
  }
  return false;
}

function decodeImage(encoded) {
  if (!str(encoded, LIMIT) || encoded.length % 4 !== 0) return null;
  const padding = encoded.indexOf('=');
  if (padding !== -1 && !['=', '=='].includes(encoded.slice(padding))) return null;
  if (/[^A-Za-z0-9+/=]/.test(encoded)) return null;
  try {
    if (Uint8Array.fromBase64) return Uint8Array.fromBase64(encoded, {lastChunkHandling: 'strict'});
    const decoded = atob(encoded);
    const bytes = new Uint8Array(decoded.length);
    for (let i = 0; i < bytes.length; i++) bytes[i] = decoded.charCodeAt(i);
    return bytes;
  } catch {
    return null;
  }
}

function validLine(line) {
  const fields = line?.kind === 'footnote' ? ['text', 'kind', 'paragraph', 'note'] : ['text', 'kind', 'paragraph'];
  return keys(line, fields) && KINDS.has(line.kind) && str(line.text, 100000) &&
    Number.isSafeInteger(line.paragraph) && line.paragraph >= 0 && line.paragraph <= 100000 &&
    (line.kind !== 'footnote' || line.note === null || str(line.note, 100));
}

function valid(data) {
  if (!keys(data, ['page_id', 'scan_jpeg', 'lines', 'print', 'app_version', 'consent_version'])) return false;
  if (data.consent_version !== CONSENT_VERSION || !str(data.page_id, 32) || !/^[a-f0-9]{32}$/.test(data.page_id) ||
      !PRINTS.has(data.print) || !str(data.app_version, 100) || !data.app_version || !array(data.lines, 10000, validLine)) return false;
  const image = decodeImage(data.scan_jpeg);
  return image !== null && jpeg(image);
}

async function bodyBytes(request) {
  if (Number(request.headers.get('content-length') || 0) > LIMIT || !request.body) return null;
  const reader = request.body.getReader(), chunks = [];
  let size = 0;
  while (true) {
    const {done, value} = await reader.read();
    if (done) break;
    size += value.length;
    if (size > LIMIT) { await reader.cancel(); return null; }
    chunks.push(value);
  }
  const all = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) { all.set(chunk, offset); offset += chunk.length; }
  return all;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.hostname !== HOST || url.pathname !== '/v1/page' || url.search || request.method !== 'POST') return new Response('Not found', {status: 404});
    const ip = request.headers.get('CF-Connecting-IP');
    if (!ip || !(await env.RATE_LIMITER.limit({key: ip})).success) return new Response('Too many requests', {status: 429});
    if (!/^application\/json(?:\s*;\s*charset=utf-8)?$/i.test(request.headers.get('content-type') || '')) return new Response('Bad request', {status: 400});
    const bytes = await bodyBytes(request);
    if (!bytes) return new Response('Too large', {status: 413});
    let data;
    try { data = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes)); } catch { return new Response('Bad request', {status: 400}); }
    if (!valid(data)) return new Response('Bad request', {status: 400});
    // Re-serialize the validated object so only its accepted fields reach R2.
    try {
      await env.PAGES.put(`v1/${data.page_id}/page.json`, JSON.stringify(data), {httpMetadata: {contentType: 'application/json'}});
    } catch {
      return new Response('Try again', {status: 503});
    }
    return new Response('OK', {status: 201});
  },
};
