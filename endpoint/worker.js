const HOST = 'donate.heocr.org';
const MAX_SCAN = 4_000_000;
// v2: page image and final text. v3 (beta.11) adds the OCR draft, the action log, a book key and a contributor code.
const MAX_TEXT = {2: 256 * 1024, 3: 4 * 1024 * 1024};
const VERSIONS = [2, 3, 4];
const CHANGE_SOURCES = new Set(['human', 'reader', 'gemini', 'unknown']);
const HEX32 = /^[a-f0-9]{32}$/;
const MAX_LOG = 50_000;
const DAY_MS = 24 * 60 * 60 * 1000;
const PRINTS = new Set(['modern', 'old', 'pointed', 'unknown']);
const KINDS = new Set(['text', 'heading', 'verse', 'footnote', 'running_head', 'page_number', 'caption']);
const keys = (value, names) => value !== null && typeof value === 'object' && !Array.isArray(value) &&
  Object.keys(value).length === names.length && names.every(name => Object.hasOwn(value, name));
const str = (value, max) => typeof value === 'string' && value.length <= max;

function validLine(line) {
  const fields = line?.kind === 'footnote' ? ['text', 'kind', 'paragraph', 'note'] : ['text', 'kind', 'paragraph'];
  return keys(line, fields) && KINDS.has(line.kind) && str(line.text, 100000) &&
    Number.isSafeInteger(line.paragraph) && line.paragraph >= 0 && line.paragraph <= 100000 &&
    (line.kind !== 'footnote' || line.note === null || str(line.note, 100));
}

function validOcr(reading) {
  return keys(reading, ['reader', 'family', 'version', 'lines']) && str(reading.reader, 100) && reading.reader &&
    str(reading.family, 50) && str(reading.version, 200) && Array.isArray(reading.lines) && reading.lines.length <= 10000 &&
    reading.lines.every(line => keys(line, ['text', 'kind']) && str(line.text, 100000) && KINDS.has(line.kind));
}

const plainObject = value => value !== null && typeof value === 'object' && !Array.isArray(value);

function validText(data, page, version) {
  // markup_version (consent 4 and later) is optional: present only on pages whose text has typed marks. Stored as sent.
  const marked = version >= 4 && plainObject(data) && Object.hasOwn(data, 'markup_version');
  if (marked && data.markup_version !== 1) return false;
  const fields = version >= 3
    ? ['page_id', 'book_key', 'contributor', 'title', 'lines', 'print', 'ocr', 'log', 'app_version', 'consent_version']
    : ['page_id', 'title', 'lines', 'print', 'app_version', 'consent_version'];
  if (marked) fields.push('markup_version');
  return keys(data, fields) &&
    data.page_id === page && data.consent_version === version && str(data.title, 1000) &&
    PRINTS.has(data.print) && str(data.app_version, 100) && data.app_version &&
    Array.isArray(data.lines) && data.lines.length <= 10000 && data.lines.every(validLine) &&
    (version < 3 || (HEX32.test(data.book_key) && HEX32.test(data.contributor) &&
      Array.isArray(data.ocr) && data.ocr.length <= 20 && data.ocr.every(validOcr) &&
      Array.isArray(data.log) && data.log.length <= MAX_LOG && data.log.every(row =>
        plainObject(row) && (version < 4 || CHANGE_SOURCES.has(row.source)))));
}

function badRequest() {
  return new Response('Bad request', {status: 400});
}

function unavailable() {
  return new Response('Try again', {status: 503});
}

class InvalidScan extends Error {}

async function streamScan(reader, writer, length) {
  // Read in bounded blocks to amortize the JS/native stream boundary.
  const blockSize = 512 * 1024;
  let offset = 0;
  while (offset < length) {
    const remaining = length - offset;
    const size = remaining === blockSize + 1 ? blockSize - 1 : Math.min(blockSize, remaining);
    const view = new Uint8Array(size);
    const reading = reader.readAtLeast ? reader.readAtLeast(size, view) : reader.read(view, {min: size});
    const {value} = await reading.catch(() => { throw new InvalidScan(); });
    if (!value || value.byteLength !== size) throw new InvalidScan();
    if (offset === 0 && (value[0] !== 0xff || value[1] !== 0xd8)) throw new InvalidScan();
    offset += size;
    if (offset === length) {
      // The normal HTTP body ends at Content-Length. Verify EOF before releasing the final bytes.
      const tail = value.byteLength;
      if (value[tail - 2] !== 0xff || value[tail - 1] !== 0xd9) throw new InvalidScan();
      if (!(await reader.read(new Uint8Array(1))).done) throw new InvalidScan();
    }
    await writer.write(value);
  }
  await writer.close();
}

async function saveScan(body, length, bucket, key) {
  const fixed = new FixedLengthStream(length);
  const reader = body.getReader({mode: 'byob'});
  const writer = fixed.writable.getWriter();
  const copying = streamScan(reader, writer, length).catch(async error => {
    await writer.abort(error).catch(() => {});
    throw error;
  });
  try {
    const [object] = await Promise.all([
      bucket.put(key, fixed.readable, {httpMetadata: {contentType: 'image/jpeg'}}),
      copying,
    ]);
    return new Response(null, {status: 201, headers: {ETag: object.httpEtag}});
  } catch (error) {
    if (!fixed.readable.locked) await fixed.readable.cancel().catch(() => {});
    await Promise.allSettled([reader.cancel(), writer.abort()]);
    return error instanceof InvalidScan ? badRequest() : unavailable();
  }
}

async function saveText(request, length, bucket, prefix, page, version) {
  const reader = request.body.getReader();
  const bytes = new Uint8Array(length);
  let offset = 0;
  let data;
  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      if (offset + value.byteLength > length) {
        await reader.cancel();
        return badRequest();
      }
      bytes.set(value, offset);
      offset += value.byteLength;
    }
    if (offset !== length) return badRequest();
    data = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes));
  } catch {
    return badRequest();
  }
  if (!validText(data, page, version)) return badRequest();
  try {
    const scan = await bucket.head(prefix + 'scan.jpg');
    if (!scan || scan.httpEtag !== request.headers.get('If-Match') || Date.now() - scan.uploaded.getTime() >= DAY_MS) {
      return new Response('Upload scan again', {status: 409});
    }
    await bucket.put(prefix + 'page.json', JSON.stringify(data), {
      httpMetadata: {contentType: 'application/json'},
      customMetadata: {scanEtag: scan.etag},
    });
    return new Response(null, {status: 201});
  } catch {
    return unavailable();
  }
}

// A donation is two objects. One that stays incomplete for a day is deleted: a page with a part missing, or a scan whose
// text never came (the stored text then names another scan). This runs on a schedule and is not a route: nothing it reads
// leaves the Worker.
export async function removeIncomplete(bucket, now = Date.now()) {
  const pages = new Map();
  for (const version of VERSIONS) {
    let cursor;
    do {
      const listed = await bucket.list({prefix: `v${version}/`, cursor, include: ['customMetadata']});
      for (const object of listed.objects) {
        const found = /^(v[234]\/[a-f0-9]{32})\/(scan\.jpg|page\.json)$/.exec(object.key);
        if (!found) continue;
        const page = pages.get(found[1]) ?? {};
        page[found[2]] = object;
        pages.set(found[1], page);
      }
      cursor = listed.truncated ? listed.cursor : undefined;
    } while (cursor);
  }
  const stale = [];
  for (const page of pages.values()) {
    const scan = page['scan.jpg'], text = page['page.json'];
    if (scan && text && text.customMetadata?.scanEtag === scan.etag) continue;
    const parts = [scan, text].filter(Boolean);
    // The newest part sets the age, so a correction under way is left alone.
    if (now - Math.max(...parts.map(part => part.uploaded.getTime())) >= DAY_MS) stale.push(...parts.map(part => part.key));
  }
  for (let i = 0; i < stale.length; i += 1000) await bucket.delete(stale.slice(i, i + 1000));
  return stale.length;
}

const REPORT_ORIGIN = 'https://heocr.org';
const REPORT_LIMIT = 16 * 1024;

async function readJson(request, length) {
  const reader = request.body.getReader();
  const bytes = new Uint8Array(length);
  let offset = 0;
  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      if (offset + value.byteLength > length) {
        await reader.cancel();
        return null;
      }
      bytes.set(value, offset);
      offset += value.byteLength;
    }
    if (offset !== length) return null;
    return JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes));
  } catch {
    return null;
  }
}

function validReport(data) {
  if (!plainObject(data)) return false;
  if (typeof data.id !== 'string' || !HEX32.test(data.id)) return false;
  const fields = ['id', 'product', 'message'];
  if (Object.hasOwn(data, 'email')) {
    fields.push('email');
    if (!str(data.email, 254) || !/^[^\s@\x00-\x1f]+@[^\s@\x00-\x1f]+\.[^\s@\x00-\x1f]+$/.test(data.email)) return false;
  }
  if (data.product !== 'site') {
    fields.push('version', 'system', 'processor');
    if (!['desktop', 'proofreader'].includes(data.product) ||
        !str(data.version, 40) || !/^\d[\w.+-]*$/.test(data.version) ||
        !str(data.system, 64) || !/^[a-zA-Z0-9][a-zA-Z0-9 ._()+-]*$/.test(data.system) ||
        !str(data.processor, 32) || !/^[a-zA-Z0-9_-]+$/.test(data.processor)) return false;
  }
  return keys(data, fields) && str(data.message, 4000) && data.message.trim().length > 0 &&
    !/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(data.message);
}

async function reportNumber({id, product, version, system, processor, email, message}) {
  // Array positions are fixed. JSON encodes absent optional values as null.
  const fields = JSON.stringify([id, product, version, system, processor, email, message]);
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(fields));
  return Array.from(new Uint8Array(hash, 0, 6), byte => byte.toString(16).padStart(2, '0')).join('').toUpperCase();
}

async function report(request, env) {
  const origin = request.headers.get('Origin');
  if (origin !== null && origin !== REPORT_ORIGIN) return new Response(null, {status: 403});
  const headers = {'Cache-Control': 'no-store', Vary: 'Origin'};
  if (origin) headers['Access-Control-Allow-Origin'] = origin;
  const reject = status => new Response(null, {status, headers});
  if (request.method === 'OPTIONS' && origin && request.headers.get('Access-Control-Request-Method') === 'POST') {
    return new Response(null, {status: 204, headers: {...headers,
      'Access-Control-Allow-Methods': 'POST', 'Access-Control-Allow-Headers': 'Content-Type'}});
  }
  if (request.method !== 'POST') return reject(404);
  if (!/^application\/json(?:;\s*charset=utf-8)?$/i.test(request.headers.get('Content-Type') ?? '') ||
      request.headers.has('Content-Encoding')) return reject(415);
  const length = request.headers.get('Content-Length');
  if (!request.body || !/^\d+$/.test(length) || Number(length) < 2) return reject(400);
  if (Number(length) > REPORT_LIMIT) return reject(413);
  try {
    const ip = request.headers.get('CF-Connecting-IP');
    if (!ip || !(await env.RATE_LIMITER.limit({key: 'report:' + ip})).success) return reject(429);
    const data = await readJson(request, Number(length));
    if (!validReport(data)) return reject(400);
    const number = await reportNumber(data);
    const {id, ...fields} = data;
    const record = {...fields, number, received: new Date().toISOString()};
    // R2 returns null when the create-only condition fails on a retry. Storage errors throw.
    await env.REPORTS.put('v1/' + number + '.json', JSON.stringify(record), {
      onlyIf: new Headers({'If-None-Match': '*'}), httpMetadata: {contentType: 'application/json'},
    });
    return Response.json({number}, {status: 201, headers});
  } catch {
    return reject(503);
  }
}

export default {
  async scheduled(_event, env) {
    await removeIncomplete(env.PAGES);
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.origin === 'https://' + HOST && url.pathname === '/v1/report' && !url.search) {
      return report(request, env);
    }
    const route = /^\/v([234])\/page\/([a-f0-9]{32})\/(scan|text)$/.exec(url.pathname);
    if (url.hostname !== HOST || !route || url.search || request.method !== 'POST') {
      return new Response('Not found', {status: 404});
    }
    const [, versionText, page, part] = route;
    const version = Number(versionText);
    const isScan = part === 'scan';
    const contentType = request.headers.get('Content-Type');
    const lengthHeader = request.headers.get('Content-Length');
    if (request.headers.get('X-HeOCR-Consent-Version') !== versionText ||
        contentType !== (isScan ? 'image/jpeg' : 'application/json') ||
        request.headers.has('Content-Encoding') || !lengthHeader || !/^\d+$/.test(lengthHeader) || !request.body) {
      return badRequest();
    }
    const length = Number(lengthHeader);
    if (length > (isScan ? MAX_SCAN : MAX_TEXT[version])) {
      return new Response(isScan ? 'JPEG exceeds the 4 MB limit' : `Text exceeds the ${MAX_TEXT[version] / 1024} KiB limit`, {status: 413});
    }
    if (length < (isScan ? 4 : 2)) return badRequest();
    try {
      const ip = request.headers.get('CF-Connecting-IP');
      if (!ip || !(await env.RATE_LIMITER.limit({key: ip})).success) return new Response('Too many requests', {status: 429});
    } catch {
      return unavailable();
    }
    const prefix = `v${version}/${page}/`;
    return isScan
      ? saveScan(request.body, length, env.PAGES, prefix + 'scan.jpg')
      : saveText(request, length, env.PAGES, prefix, page, version);
  },
};
