# Donation endpoint

Version 2 requires two HTTPS POSTs to `donate.heocr.org`, one for each part of the donation. Both use the same 32-character random lowercase hexadecimal page ID, `Content-Length`, and `X-HeOCR-Consent-Version: 2`.

Versions 3 and 4 use the same paired upload protocol under their own URL and R2 prefixes, with a matching version header. Version 3 adds the local drafts, action log and pseudonymous book and contributor codes. Version 4 may add one optional field, `markup_version` (exactly the integer 1), on pages whose text carries typed marks (`**bold**`, `^{12}`, `[^1]`); it is stored as sent. Version 4 also requires an action source of `reader`, `gemini`, `human` or `unknown` on every log entry. See [donation.md](../docs/donation.md) for the client payload.

- `/v2/page/<id>/scan` takes up to 4 MB (4,000,000 bytes) of raw `image/jpeg`. It returns 201 and the R2 object's ETag. The Worker checks the JPEG start and end markers and streams the image into R2 in bounded blocks. Larger scans receive HTTP 413 with the size limit in the response. Consumers decode the JPEG as an untrusted file.
- `/v2/page/<id>/text` takes up to 256 KiB of UTF-8 `application/json` and the scan's ETag in `If-Match`. The JSON contains only `page_id`, `title`, `lines`, `print`, `app_version` and `consent_version`. The title is empty when the proofreader entered none. Each line contains `text`, `kind` and `paragraph`. Footnote lines also carry their `note` mark, or null. This request returns 201 only after the text is stored. If the matching image is absent, superseded, or at least 24 hours old, the Worker returns 409 and the app retries both parts.

The private bucket stores `v2/<id>/scan.jpg` and `v2/<id>/page.json`. The text object's `scanEtag` custom metadata identifies the exact stored image. **A page counts only if both objects are present and the ETags agree.** Consumers ignore unmatched objects, including orphans older than 24 hours. An hourly scheduled run of the Worker deletes a page that has stayed incomplete (a part missing, or ETags that don't agree) for a day. Don't put a blanket expiration rule on this prefix, because it also contains the finished pairs. A correction overwrites the same keys. The Worker exposes only the upload routes, and stores neither addresses nor request headers. R2 records its own upload time.

Run `npm test` here. The tests use in-memory bindings and require no network. For deployment, create the private bucket `heocr-donations` (no public access, no `r2.dev` address) and run `wrangler deploy` with the project account's token; `wrangler.toml` attaches `donate.heocr.org`, turns request logs off and sets the schedule. Cloudflare's rate limit is approximate per location and counts both requests.

## Free Worker CPU budget

On Apple M4 Max with workerd 2026-05-07, a **9,037,246-byte JPEG** took **2.20–2.38 ms of process CPU per request** across three batches. The 204-byte JSON request took **0.07–0.11 ms**. These earlier local averages include HTTP and runtime processing with stubbed R2 and rate limiting. Production measured 37 ms for a 9 MB scan and 3 ms for a 325 KB scan. The app now caps uploads at 2.5 MB and the Worker rejects JPEGs over 4 MB. Check invocation CPU during the pilot on the [10 ms Free plan](https://developers.cloudflare.com/workers/platform/limits/#cpu-time).

To reproduce, generate 3170 × 3170 RGB noise with Python's `random.Random(17).randbytes(3 * 3170**2)` and save it as a quality-90 JPEG with Pillow. Serve the Worker in local workerd. Have the R2 stub drain the length-bounded stream with `new Response(body).arrayBuffer()` and return a fixed ETag. Have `head` return that ETag and a fresh upload date. Send five warm-ups and 60 serial requests per batch, testing the scan and text routes separately. Subtract the workerd process user and system CPU from a five-request run and divide by 60.

## Problem reports

`POST /v1/report` accepts at most 16 KiB of UTF-8 JSON. All values are strings.
Use `id` (16 random bytes as 32 lowercase hex digits), `product` (desktop, proofreader or site), `message` (1–4,000 UTF-16 code units,
nonblank) and optionally `email` (up to 254). Only the two apps include the required
`version`, `system` and `processor`. Omit an empty email. Unknown fields are refused.

A 201 returns only `{"number":"012345ABCDEF"}` after a private, create-only write
to `reports/v1/<number>.json`. The record includes UTC `received` and `number`.
There is no report read route. Only https://heocr.org may preflight a POST. Native
clients omit Origin. The address is used only by the separate reports limiter.

Keep the same ID in memory when resending an unchanged draft after a timeout or
lost response. Editing the message or reply address starts a new report. The first
12 digits in uppercase are the receipt. A repeated write returns the same 201
and number only if the full ID and all fields match. Conflicts return 409 without
revealing the stored contents. Never automatically resend.

Before deploying, provision a **separate private reports bucket**, replace the
placeholder locally and check that the new limiter namespace is unused. Never
bind report storage to donated pages. Verify preflight and a repeated invented
submission before publishing the site and privacy pages, then release the apps.
