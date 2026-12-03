const HOST = 'donate.heocr.org';
const MAX_SCAN = 4_000_000;
const MAX_TEXT = 256 * 1024;
const CONSENT_VERSION = 2;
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

function validText(data, page) {
  return keys(data, ['page_id', 'title', 'lines', 'print', 'app_version', 'consent_version']) &&
    data.page_id === page && data.consent_version === CONSENT_VERSION && str(data.title, 1000) &&
    PRINTS.has(data.print) && str(data.app_version, 100) && data.app_version &&
    Array.isArray(data.lines) && data.lines.length <= 10000 && data.lines.every(validLine);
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

async function saveText(request, length, bucket, prefix, page) {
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
  if (!validText(data, page)) return badRequest();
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
  let cursor;
  do {
    const listed = await bucket.list({prefix: 'v2/', cursor, include: ['customMetadata']});
    for (const object of listed.objects) {
      const found = /^v2\/([a-f0-9]{32})\/(scan\.jpg|page\.json)$/.exec(object.key);
      if (!found) continue;
      const page = pages.get(found[1]) ?? {};
      page[found[2]] = object;
      pages.set(found[1], page);
    }
    cursor = listed.truncated ? listed.cursor : undefined;
  } while (cursor);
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

export default {
  async scheduled(_event, env) {
    await removeIncomplete(env.PAGES);
  },

  async fetch(request, env) {
    const url = new URL(request.url);
    const route = /^\/v2\/page\/([a-f0-9]{32})\/(scan|text)$/.exec(url.pathname);
    if (url.hostname !== HOST || !route || url.search || request.method !== 'POST') {
      return new Response('Not found', {status: 404});
    }
    const [, page, part] = route;
    const isScan = part === 'scan';
    const contentType = request.headers.get('Content-Type');
    const lengthHeader = request.headers.get('Content-Length');
    if (request.headers.get('X-HeOCR-Consent-Version') !== String(CONSENT_VERSION) ||
        contentType !== (isScan ? 'image/jpeg' : 'application/json') ||
        request.headers.has('Content-Encoding') || !lengthHeader || !/^\d+$/.test(lengthHeader) || !request.body) {
      return badRequest();
    }
    const length = Number(lengthHeader);
    if (length > (isScan ? MAX_SCAN : MAX_TEXT)) {
      return new Response(isScan ? 'JPEG exceeds the 4 MB limit' : 'Text exceeds the 256 KiB limit', {status: 413});
    }
    if (length < (isScan ? 4 : 2)) return badRequest();
    try {
      const ip = request.headers.get('CF-Connecting-IP');
      if (!ip || !(await env.RATE_LIMITER.limit({key: ip})).success) return new Response('Too many requests', {status: 429});
    } catch {
      return unavailable();
    }
    const prefix = `v2/${page}/`;
    return isScan
      ? saveScan(request.body, length, env.PAGES, prefix + 'scan.jpg')
      : saveText(request, length, env.PAGES, prefix, page);
  },
};
