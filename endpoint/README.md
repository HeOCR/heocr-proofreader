# Donation endpoint

`POST https://donate.heocr.org/v1/page` accepts only the app's JSON shape. It limits the request body to 12 MiB, validates the allowed fields and JPEG marker structure, and writes a separate JSON object for each submission under `v1/<book id>/<page id>/`. The JPEG is base64 in that object. There are no read or list routes. The Cloudflare rate limiter uses the connecting address only as its rate-limit key; the Worker does not put it or request headers into R2.

Run `npm test` here; no network or installation is needed. The lead configures the bucket and deploys the Worker. The rate-limit namespace in `wrangler.toml` is a placeholder logical namespace that must be unique in the account. Cloudflare rate limits are approximate and per location.

The marker parser checks the JPEG container, not a full decode of compressed image data. R2 automatically retains an upload timestamp more precise than a day, and an R2 binding has read/list capabilities even though this Worker never calls them. These platform constraints require an architect decision before production. Cloudflare's own request logging and retention are deployment settings outside this code.
