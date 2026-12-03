import {test} from 'node:test';
import assert from 'node:assert/strict';
import worker from './worker.js';

// A made-up two-pixel JPEG, generated for these tests.
const jpeg = '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAACAAIDASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD3+iiigD//2Q==';
function payload() { return {book_id: 'a'.repeat(16), page_id: 'b'.repeat(32), title: 'ספר', scan_from: 'מקור', app_version: '0.1.0', scan_jpeg: jpeg, lines: [{kind:'text', paragraph:0, tokens:[{text:'מילה', choices:[{text:'מילה', readers:['heocr']}]}]}], readings:[{reader:'heocr', lines:['מילה']}]}; }
function environment(success = true) {
  const written = [], keys = [];
  return {written, keys, RATE_LIMITER: {async limit({key}) { keys.push(key); return {success}; }}, PAGES: {async put(...args) { written.push(args); }}};
}
function request(data, opts = {}) {
  return new Request(opts.url || 'https://donate.heocr.org/v1/page', {method: opts.method || 'POST', headers: {'content-type':'application/json', 'CF-Connecting-IP':'192.0.2.1', ...opts.headers}, body: JSON.stringify(data)});
}

test('stores each submission separately without headers or IP', async () => {
  const env = environment();
  assert.equal((await worker.fetch(request(payload()), env)).status, 201);
  assert.equal((await worker.fetch(request(payload()), env)).status, 201);
  assert.equal(env.written.length, 2);
  assert.notEqual(env.written[0][0], env.written[1][0]);
  assert.match(env.written[0][0], /^v1\/a{16}\/b{32}\/[a-f0-9-]+\.json$/);
  assert.equal(new TextDecoder().decode(env.written[0][1]).includes('192.0.2.1'), false);
  assert.deepEqual(env.keys, ['192.0.2.1', '192.0.2.1']);
});

test('rejects other routes, rate limits, shape and invalid pictures', async () => {
  const env = environment();
  assert.equal((await worker.fetch(request(payload(), {url:'https://donate.heocr.org/other'}), env)).status, 404);
  assert.equal((await worker.fetch(request(payload()), environment(false))).status, 429);
  for (const mutate of [d => d.extra = 'private', d => d.lines[0].tokens[0].note = 'private', d => d.scan_jpeg = 'aGVsbG8=', d => d.scan_jpeg = jpeg.slice(0, -8), d => d.book_id = '../bad', d => d.readings[0].reader = 'unknown']) {
    const data = payload(); mutate(data);
    assert.equal((await worker.fetch(request(data), env)).status, 400);
  }
  assert.equal(env.written.length, 0);
});

test('rejects oversized bodies even without content length', async () => {
  const env = environment();
  const data = payload(); data.title = 'x'.repeat(12 * 1024 * 1024);
  assert.equal((await worker.fetch(request(data), env)).status, 413);
  assert.equal(env.written.length, 0);
});
