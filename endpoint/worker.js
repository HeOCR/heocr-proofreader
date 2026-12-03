const HOST = 'donate.heocr.org';
const LIMIT = 12 * 1024 * 1024;
const READERS = new Set(['heocr', 'heocr-n2', 'gemini', 'gemini-pasted', 'claude']);
const KINDS = new Set(['text', 'heading', 'verse', 'footnote', 'running_head', 'page_number', 'caption']);
const keys = (value, names) => value !== null && typeof value === 'object' && !Array.isArray(value) &&
  Object.keys(value).sort().join(',') === names.slice().sort().join(',');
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

function valid(data) {
  if (!keys(data, ['book_id', 'page_id', 'title', 'scan_from', 'app_version', 'scan_jpeg', 'lines', 'readings'])) return false;
  if (!/^[a-f0-9]{16}$/.test(data.book_id) || !/^[a-f0-9]{32}$/.test(data.page_id) ||
      !str(data.title, 1000) || !str(data.scan_from, 2000) || !str(data.app_version, 100) ||
      !str(data.scan_jpeg, LIMIT) || !/^(?:[A-Za-z0-9+/]{4})*(?:[A-Za-z0-9+/]{2}==|[A-Za-z0-9+/]{3}=)?$/.test(data.scan_jpeg)) return false;
  let image;
  try { image = Uint8Array.from(atob(data.scan_jpeg), c => c.charCodeAt(0)); } catch { return false; }
  if (!jpeg(image)) return false;
  const choice = c => keys(c, ['text', 'readers']) && str(c.text, 10000) && array(c.readers, 5, r => READERS.has(r));
  const token = t => keys(t, ['text', 'choices']) && str(t.text, 10000) && array(t.choices, 30, choice);
  const line = l => keys(l, ['kind', 'paragraph', 'tokens']) && KINDS.has(l.kind) && Number.isSafeInteger(l.paragraph) && l.paragraph >= 0 && l.paragraph <= 100000 && array(l.tokens, 10000, token);
  const reading = r => keys(r, ['reader', 'lines']) && READERS.has(r.reader) && array(r.lines, 10000, l => str(l, 100000));
  return array(data.lines, 10000, line) && array(data.readings, 5, reading);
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
    const id = crypto.randomUUID();
    await env.PAGES.put(`v1/${data.book_id}/${data.page_id}/${id}.json`, bytes, {httpMetadata: {contentType: 'application/json'}});
    return new Response('OK', {status: 201});
  },
};
