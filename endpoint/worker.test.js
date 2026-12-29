import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import worker, {removeIncomplete} from './worker.js';

// Node runs the stream checks with a stand-in for workerd's identity stream.
globalThis.FixedLengthStream ??= class extends TransformStream { constructor() { super(); } };
const id = 'b'.repeat(32);
const jpeg = Uint8Array.of(0xff, 0xd8, 3, 5, 0xff, 0xd9);
const prefix = `v2/${id}/`;
const endpoint = `https://donate.heocr.org/v2/page/${id}`;

function payload() {
  return {page_id: id, app_version: '0.1.0', consent_version: 2, print: 'old', title: 'ספר מומצא',
    lines: [
      {kind: 'text', paragraph: 0, text: 'מילה'},
      {kind: 'footnote', paragraph: 1, text: '* שוליים', note: '*'},
    ]};
}

function environment(success = true) {
  const written = new Map(), keys = [];
  return {written, keys, RATE_LIMITER: {async limit({key}) { keys.push(key); return {success}; }}, PAGES: {
    async put(key, body, options) {
      assert.equal(body instanceof ReadableStream, key.endsWith('/scan.jpg'));
      const content = new Uint8Array(await new Response(body).arrayBuffer());
      const etag = createHash('sha256').update(content).digest('hex');
      const object = {content, etag, httpEtag: `"${etag}"`, uploaded: new Date(), ...options};
      written.set(key, object);
      return object;
    },
    async head(key) { return written.get(key) ?? null; },
  }};
}

function request(part, body, headers = {}, url = `${endpoint}/${part}`) {
  if (part === 'text' && typeof body === 'object' && !(body instanceof ReadableStream)) {
    body = JSON.stringify(body);
  }
  const length = typeof body === 'string' ? Buffer.byteLength(body) : body.byteLength;
  return new Request(url, {
    method: 'POST', body, duplex: 'half',
    headers: {'content-type': part === 'scan' ? 'image/jpeg' : 'application/json',
      'content-length': String(length), 'X-HeOCR-Consent-Version': '2', 'CF-Connecting-IP': '192.0.2.1', ...headers},
  });
}

function stream(chunks) {
  return new ReadableStream({type: 'bytes', start(controller) {
    for (const chunk of chunks) controller.enqueue(Uint8Array.from(chunk));
    controller.close();
  }});
}

test('publishes a matching pair and replaces a correction', async () => {
  const env = environment();
  const data = payload();
  const scan = await worker.fetch(request('scan', jpeg), env);
  assert.equal(scan.status, 201);
  assert.equal(env.written.size, 1);
  assert.equal(env.written.has(prefix + 'page.json'), false);
  const headers = {'If-Match': scan.headers.get('ETag')};
  assert.equal((await worker.fetch(request('text', data, headers), env)).status, 201);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(env.written.get(prefix + 'page.json').content)), data);

  const updatedJpeg = Uint8Array.of(0xff, 0xd8, 9, 0xff, 0xd9);
  const updatedScan = await worker.fetch(request('scan', updatedJpeg), env);
  assert.equal(updatedScan.status, 201);
  assert.notEqual(env.written.get(prefix + 'page.json').customMetadata.scanEtag, env.written.get(prefix + 'scan.jpg').etag);
  assert.equal((await worker.fetch(request('text', data, headers), env)).status, 409);
  data.title = '';
  assert.equal((await worker.fetch(request('text', data, {'If-Match': updatedScan.headers.get('ETag')}), env)).status, 201);
  assert.equal(env.written.size, 2);
  assert.equal(env.written.get(prefix + 'page.json').customMetadata.scanEtag, env.written.get(prefix + 'scan.jpg').etag);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(env.written.get(prefix + 'page.json').content)), data);
  assert.ok(env.keys.every(key => key === '192.0.2.1'));
});

test('requires a matching scan less than a day old', async () => {
  const env = environment();
  assert.equal((await worker.fetch(request('text', payload(), {'If-Match': '"none"'}), env)).status, 409);
  const scan = await worker.fetch(request('scan', jpeg), env);
  env.written.get(prefix + 'scan.jpg').uploaded = new Date(Date.now() - 86_400_000);
  assert.equal((await worker.fetch(request('text', payload(), {'If-Match': scan.headers.get('ETag')}), env)).status, 409);
  assert.equal(env.written.has(prefix + 'page.json'), false);
});

test('rejects unknown fields, mismatched identifiers and older consent', async () => {
  const env = environment();
  const scan = await worker.fetch(request('scan', jpeg), env);
  const headers = {'If-Match': scan.headers.get('ETag')};
  for (const mutate of [
    d => d.source = 'private', d => d.book_id = id, d => d.scan_jpeg = 'private', d => d.readings = [],
    d => delete d.title, d => d.lines[0].choices = [], d => d.lines[0].note = 'private',
    d => delete d.lines[1].note, d => d.page_id = 'a'.repeat(32), d => d.consent_version = 1,
  ]) {
    const data = payload();
    mutate(data);
    assert.equal((await worker.fetch(request('text', data, headers), env)).status, 400);
  }
  assert.equal((await worker.fetch(request('scan', jpeg, {'X-HeOCR-Consent-Version': '1'}), env)).status, 400);
  assert.equal(env.written.has(prefix + 'page.json'), false);
});

test('checks split JPEG markers and actual stream length before publishing', async () => {
  const env = environment();
  const headers = {'content-length': '6'};
  for (const chunks of [
    [[0xff], [0xd8, 3, 5], [0xff], [0]],
    [[0], [0xd8, 3, 5, 0xff, 0xd9]],
    [[0xff, 0xd8, 0xff, 0xd9]],
    [[...jpeg], [1]],
  ]) {
    assert.equal((await worker.fetch(request('scan', stream(chunks), headers), env)).status, 400);
    assert.equal(env.written.size, 0);
  }
  const body = stream([[0xff], [0xd8, 3, 5], [0xff], [0xd9]]);
  assert.equal((await worker.fetch(request('scan', body, headers), env)).status, 201);
  assert.deepEqual(env.written.get(prefix + 'scan.jpg').content, jpeg);
});

test('rejects oversized parts, other routes and rate-limited requests', async () => {
  const env = environment();
  const scan = await worker.fetch(request('scan', jpeg, {'content-length': '4000001'}), env);
  assert.equal(scan.status, 413);
  assert.equal(await scan.text(), 'JPEG exceeds the 4 MB limit');
  assert.equal((await worker.fetch(request('text', payload(), {'content-length': String(256 * 1024 + 1)}), env)).status, 413);
  assert.equal((await worker.fetch(request('scan', jpeg, {}, 'https://donate.heocr.org/v1/page'), env)).status, 404);
  assert.equal((await worker.fetch(request('scan', jpeg), environment(false))).status, 429);
  assert.equal(env.written.size, 0);
});

test('accepts a scan at the 4 MB limit', async () => {
  const env = environment();
  const body = new Uint8Array(4_000_000);
  body.set([0xff, 0xd8]);
  body.set([0xff, 0xd9], body.length - 2);
  assert.equal((await worker.fetch(request('scan', body), env)).status, 201);
  assert.equal(env.written.get(prefix + 'scan.jpg').content.length, 4_000_000);
});

test('keeps the final marker together across a buffer boundary', async () => {
  const env = environment();
  const body = new Uint8Array(512 * 1024 + 1);
  body.set([0xff, 0xd8]);
  body.set([0xff, 0xd9], body.length - 2);
  assert.equal((await worker.fetch(request('scan', body), env)).status, 201);
  assert.deepEqual(env.written.get(prefix + 'scan.jpg').content, body);
});

test('stops the upload when storage fails before reading the body', async () => {
  const env = environment();
  env.PAGES.put = async () => { throw new Error('storage unavailable'); };
  assert.equal((await worker.fetch(request('scan', jpeg), env)).status, 503);
});

test('deletes donations that stay incomplete for a day, and nothing else', async () => {
  const day = 86_400_000, now = Date.now();
  const object = (key, age, extra = {}) => ({key, etag: key, uploaded: new Date(now - age), ...extra});
  const pair = (page, age, scanEtag) => [
    object(`v2/${page}/scan.jpg`, age),
    object(`v2/${page}/page.json`, age, {customMetadata: {scanEtag: scanEtag ?? `v2/${page}/scan.jpg`}}),
  ];
  const [whole, lonelyScan, lonelyText, mismatched, fresh, correcting] = ['0', '1', '2', '3', '4', '5'].map(c => c.repeat(32));
  const objects = [
    ...pair(whole, 3 * day),
    object(`v2/${lonelyScan}/scan.jpg`, 2 * day),
    object(`v2/${lonelyText}/page.json`, 2 * day, {customMetadata: {scanEtag: 'gone'}}),
    ...pair(mismatched, 2 * day, 'older'),
    object(`v2/${fresh}/scan.jpg`, day - 60_000),
    object(`v2/${correcting}/scan.jpg`, 60_000),
    object(`v2/${correcting}/page.json`, 3 * day, {customMetadata: {scanEtag: 'older'}}),
    object('v2/something-else', 3 * day),
    object(`v3/${lonelyScan}/scan.jpg`, 2 * day),
    object(`v4/${lonelyScan}/scan.jpg`, 2 * day),
    ...pair(whole, 3 * day).map(part => ({...part, key: part.key.replace('v2/', 'v3/'),
      ...(part.customMetadata ? {customMetadata: {scanEtag: `v3/${whole}/scan.jpg`}} : {}), etag: part.key.replace('v2/', 'v3/')})),
  ];
  const deleted = [];
  const bucket = {
    // two pages of listing, to cover the cursor
    async list({prefix, cursor}) {
      const listed = objects.filter(item => item.key.startsWith(prefix));
      return cursor ? {objects: listed.slice(4), truncated: false}
        : {objects: listed.slice(0, 4), truncated: listed.length > 4, cursor: 'next'};
    },
    async delete(keys) { deleted.push(...keys); },
  };
  assert.equal(await removeIncomplete(bucket, now), 6);
  assert.deepEqual(deleted.sort(), [`v2/${lonelyScan}/scan.jpg`, `v2/${lonelyText}/page.json`,
    `v2/${mismatched}/page.json`, `v2/${mismatched}/scan.jpg`, `v3/${lonelyScan}/scan.jpg`, `v4/${lonelyScan}/scan.jpg`].sort());
});

function payloadV3() {
  return {...payload(), consent_version: 3, book_key: 'c'.repeat(32), contributor: 'd'.repeat(32),
    ocr: [{reader: 'heocr', family: 'heocr', version: '0.4.13', lines: [{text: 'מילח', kind: 'text'}]}],
    log: [{do: 'type', token: 't', text: 'מילה', at: '2026-12-13T12:00:00Z'}, {do: 'undo', at: '2026-12-13T12:00:05Z'}]};
}

test('v3 stores the OCR draft, action log, book key and contributor code beside the v2 layout', async () => {
  const env = environment();
  const url = part => `https://donate.heocr.org/v3/page/${id}/${part}`;
  const v3 = {'X-HeOCR-Consent-Version': '3'};
  const scan = await worker.fetch(request('scan', jpeg, v3, url('scan')), env);
  assert.equal(scan.status, 201);
  assert.ok(env.written.has(`v3/${id}/scan.jpg`));
  const headers = {...v3, 'If-Match': scan.headers.get('ETag')};
  const data = payloadV3();
  assert.equal((await worker.fetch(request('text', data, headers, url('text')), env)).status, 201);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(env.written.get(`v3/${id}/page.json`).content)), data);
  for (const mutate of [
    d => d.contributor = 'Name Surname', d => d.book_key = 'x', d => delete d.log, d => d.log = [['type']],
    d => d.ocr[0].raw = 'service answer', d => d.consent_version = 2, d => d.email = 'a@b.c',
  ]) {
    const bad = payloadV3();
    mutate(bad);
    assert.equal((await worker.fetch(request('text', bad, headers, url('text')), env)).status, 400);
  }
  // A v2 body on the v3 route, or a version header that does not match the route, is refused.
  assert.equal((await worker.fetch(request('text', payload(), headers, url('text')), env)).status, 400);
  assert.equal((await worker.fetch(request('scan', jpeg, {}, url('scan')), env)).status, 400);
});

test('v4 requires a recognized source for each action and stores it', async () => {
  const env = environment();
  const url = part => `https://donate.heocr.org/v4/page/${id}/${part}`;
  const v4 = {'X-HeOCR-Consent-Version': '4'};
  const scan = await worker.fetch(request('scan', jpeg, v4, url('scan')), env);
  assert.equal(scan.status, 201);
  const headers = {...v4, 'If-Match': scan.headers.get('ETag')};
  const data = {...payloadV3(), consent_version: 4};
  const send = () => worker.fetch(request('text', data, headers, url('text')), env);
  assert.equal((await send()).status, 400);
  data.log[0].source = 'gemini';
  data.log[1].source = 'other';
  assert.equal((await send()).status, 400);
  data.log[1].source = 'human';
  assert.equal((await send()).status, 201);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(env.written.get(`v4/${id}/page.json`).content)), data);
  // markup_version: optional, exactly 1, stored as sent
  data.markup_version = 2;
  assert.equal((await send()).status, 400);
  data.markup_version = '1';
  assert.equal((await send()).status, 400);
  data.markup_version = 1;
  data.lines[0].text = '**אחרת** מילה^{12}';
  assert.equal((await send()).status, 201);
  assert.deepEqual(JSON.parse(new TextDecoder().decode(env.written.get(`v4/${id}/page.json`).content)), data);
});

const reportUrl = 'https://donate.heocr.org/v1/report';
const site = 'https://heocr.org';
function reportEnvironment(success = true) {
  const written = new Map(), keys = [];
  return {written, keys, RATE_LIMITER: {async limit({key}) { keys.push(key); return {success}; }},
    REPORTS: {
      async put(key, body, options) {
        assert.equal(options.onlyIf.get('If-None-Match'), '*');
        if (written.has(key)) return null;
        const object = {json: async () => JSON.parse(body)};
        written.set(key, object);
        return object;
      },
    }};
}

const example = {id: '0123456789abcdef'.repeat(2), product: 'desktop', version: '1.2.3', system: 'Example OS 12', processor: 'arm64',
  message: 'המונה נשאר באפס', email: 'reader@example.org'};

function submit(data, env, extra = {}, url = reportUrl) {
  const body = typeof data === 'string' || data instanceof Uint8Array ? data : JSON.stringify(data);
  return worker.fetch(new Request(url, {method: 'POST', body, headers: {
    'Content-Type': 'application/json', 'Content-Length': String(Buffer.byteLength(body)),
    'CF-Connecting-IP': '192.0.2.5', ...extra,
  }}), env);
}

test('reports are separate, private and create-only, with only the receipt returned', async () => {
  for (const data of [example, {...example, product: 'proofreader', version: '0.1.0-beta.50'},
    {id: example.id, product: 'site', message: 'An invented example'}]) {
    const env = reportEnvironment();
    const res = await submit(data, env);
    assert.equal(res.status, 201);
    const {number} = await res.json();
    assert.match(number, /^[A-F0-9]{12}$/);
    assert.deepEqual(env.keys, ['report:192.0.2.5']);
    assert.equal(env.written.size, 1);
    const obj = env.written.get('v1/' + number + '.json');
    const saved = await obj.json();
    assert.equal(new Date(saved.received).toISOString(), saved.received);
    const {id, ...fields} = data;
    assert.deepEqual(saved, {...fields, number, received: saved.received});
    const ordered = [id, data.product, data.version ?? null, data.system ?? null, data.processor ?? null,
      data.email ?? null, data.message];
    assert.equal(number, createHash('sha256').update(JSON.stringify(ordered)).digest('hex').slice(0, 12).toUpperCase());
    assert.equal((await worker.fetch(new Request(reportUrl + '/' + number), env)).status, 404);
  }
});

test('only the project site can call the route from a browser, including on errors', async () => {
  const env = reportEnvironment();
  const req = new Request(reportUrl, {method: 'OPTIONS', headers: {Origin: site, 'Access-Control-Request-Method': 'POST'}});
  const preflight = await worker.fetch(req, env);
  assert.equal(preflight.status, 204);
  assert.equal(preflight.headers.get('Access-Control-Allow-Origin'), site);
  assert.equal(preflight.headers.get('Access-Control-Allow-Headers'), 'Content-Type');
  assert.equal(preflight.headers.get('Access-Control-Allow-Methods'), 'POST');
  for (const origin of ['https://example.org', 'https://www.heocr.org', 'https://heocr.github.io', 'null']) {
    const options = new Request(reportUrl, {method: 'OPTIONS', headers: {Origin: origin, 'Access-Control-Request-Method': 'POST'}});
    for (const res of [await worker.fetch(options, env), await submit(example, env, {Origin: origin})]) {
      assert.equal(res.status, 403);
      assert.equal(res.headers.get('Access-Control-Allow-Origin'), null);
    }
  }
  assert.equal(env.keys.length, 0);
  assert.equal((await submit(example, env, {}, reportUrl + '?extra=1')).status, 404);
  assert.equal((await worker.fetch(new Request(reportUrl), env)).status, 404);
  assert.equal(env.written.size, 0);
  for (const data of [example, {}]) {
    const res = await submit(data, env, {Origin: site});
    assert.equal(res.headers.get('Access-Control-Allow-Origin'), site);
    assert.equal(res.headers.get('Cache-Control'), 'no-store');
  }
});

test('rejects unknown fields, invalid JSON, size and type mismatches before storage', async () => {
  const env = reportEnvironment();
  for (const data of [null, 'bad', [], {...example, id: undefined}, {...example, id: '1'.repeat(31)},
    {...example, id: [example.id]}, {...example, id: 'A'.repeat(32)}, {...example, id: 'g'.repeat(32)}, Uint8Array.of(255, 254), {...example, message: '  '},
    {...example, file: 'invented'}, {...example, message: 'x'.repeat(4001)}, {...example, email: 'x\n@example.org'},
    {...example, product: 'site'}, {...example, version: 12}, {...example, system: 'folder/name'},
    {...example, product: 'other'}, {...example, processor: ''}, {product: 'desktop', message: 'a'}]) {
    assert.equal((await submit(data, env)).status, 400);
  }
  for (const headers of [{'Content-Type': 'text/plain'}, {'Content-Encoding': 'gzip'}]) {
    assert.equal((await submit(example, env, headers)).status, 415);
  }
  for (const length of ['3', '3000', 'bad']) {
    assert.equal((await submit(example, env, {'Content-Length': length})).status, 400);
  }
  assert.equal((await submit('x'.repeat(16385), env)).status, 413);
  assert.equal(env.written.size, 0);
});

test('reports fail closed when throttled, the limiter fails or storage refuses a write', async () => {
  const env = reportEnvironment(false);
  assert.equal((await submit(example, env)).status, 429);
  assert.equal((await submit(example, reportEnvironment(), {'CF-Connecting-IP': ''})).status, 429);
  assert.equal((await submit(example, {})).status, 503);
  const put = async () => { throw Error('storage unavailable'); };
  assert.equal((await submit(example, {...reportEnvironment(), REPORTS: {put}})).status, 503);
});

test('a lost response, a concurrent retry and reordered fields all give the same receipt', async () => {
  const env = reportEnvironment();
  const responses = await Promise.all([submit(example, env), submit(example, env)]);
  const first = [...env.written.values()][0];
  responses.push(await submit(Object.fromEntries(Object.entries(example).reverse()), env));
  for (const res of responses) {
    assert.equal(res.status, 201);
    assert.deepEqual(await res.json(), {number: (await first.json()).number});
  }
  assert.equal(env.written.size, 1);
  assert.equal([...env.written.values()][0], first);
});

test('an edit or a fresh form gets a different number without overwriting the first report', async () => {
  const env = reportEnvironment();
  const numbers = new Set();
  for (const data of [example, {...example, message: 'Changed'}, {...example, email: 'new@example.org'},
    {...example, email: undefined}, {...example, id: 'e'.repeat(32)}]) {
    const res = await submit(data, env);
    assert.equal(res.status, 201);
    const {number} = await res.json();
    numbers.add(number);
    const saved = await env.written.get('v1/' + number + '.json').json();
    assert.equal(saved.message, data.message);
    assert.equal(saved.email, data.email);
    assert.equal(Object.hasOwn(saved, 'id'), false);
  }
  assert.equal(numbers.size, 5);
  assert.equal(env.written.size, 5);
});

test('reports and donations use separate buckets and separate keys on the same limiter', async () => {
  const pages = environment(), reports = reportEnvironment();
  const env = {...pages, REPORTS: reports.REPORTS};
  const ip = '192.0.2.1';
  assert.equal((await submit(example, env, {'CF-Connecting-IP': ip})).status, 201);
  assert.equal(pages.written.size, 0);
  assert.equal(reports.written.size, 1);
  assert.equal((await worker.fetch(request('scan', jpeg), env)).status, 201);
  assert.equal(pages.written.size, 1);
  assert.equal(reports.written.size, 1);
  assert.deepEqual(pages.keys, ['report:' + ip, ip]);
  assert.equal((await worker.fetch(new Request(endpoint + '/scan', {method: 'OPTIONS'}), env)).status, 404);
});
