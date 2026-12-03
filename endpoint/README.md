# Donation endpoint

`POST https://donate.heocr.org/v1/page` accepts exactly the versioned app payload: `page_id`, `scan_jpeg`, `lines`, `print`, `app_version` and `consent_version`. Each line carries its text, kind and paragraph number. Footnote lines also carry their mark, or null when none was found. The body limit is 12 MiB, including the base64 image. The Worker checks the JPEG's marker structure. Anyone decoding the scans later should treat them as untrusted images.

Each upload writes `v1/<page_id>/page.json` in the private R2 bucket, replacing any earlier correction of that page. The Worker exposes only the upload route. Cloudflare rate-limits by connecting address. The Worker keeps the address and request headers out of R2. R2 records its own upload time.

Run `npm test` here. The tests use stub bindings and require no network or install. For deployment, use Wrangler 4.36 or newer and set the bucket and rate-limit namespace for the account. The namespace in the sample configuration is a placeholder. Cloudflare's rate limit applies per location and is approximate.

## CPU budget

Use a Paid Worker with an initial `limits.cpu_ms` of **100 ms**. The [Free plan allows 10 ms](https://developers.cloudflare.com/workers/platform/limits/#cpu-time). Confirm the budget against production invocation CPU metrics for near-limit uploads.

Local measurement on Apple M4 Max with workerd 2026-05-07: **35.7, 36.1 and 37.1 ms of CPU per 9.37 MB POST**, with rate limiting and R2 writes stubbed. This is workerd process CPU (user plus system), including local HTTP handling. It is an estimate for planning, separate from Cloudflare's per-invocation CPU metric.

To reproduce, generate a deterministic 2800 × 2800 RGB noise image with Python's `random.Random(17).randbytes(3 * 2800**2)`. Save it with Pillow as a quality-90 JPEG and encode it in the six-field payload above. The measured request carried a 7,027,071-byte JPEG and a single short line of Hebrew. Run the Worker in local workerd with a rate limiter that always allows and an empty async R2 `put`. Send five warm-up requests and 30 measured requests serially. Subtract the workerd process CPU from a separate five-request run, then divide by 30. The decoder uses native `Uint8Array.fromBase64` when available and a plain byte-copy loop otherwise.
