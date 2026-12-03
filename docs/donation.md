# Donating proofread pages

Donation is optional. A page is queued only after the person finishes it, when consent is yes and the book is marked public domain. Choosing no deletes the waiting queue when the donation service is next called. Unasked never queues or sends a page. A page finished again replaces its waiting copy.

The app sends the page's JPEG with application metadata and JPEG comments removed,  final text and token choices, reader text, book title, scan source, app version, and random book and page identifiers. It does not include proofreader notes, file names or paths, account details, service prompts, raw responses, or keys. The title, scan source, text and image are supplied by the user or source and could themselves contain personal information; check them before donating.

A background worker sends pages one at a time over HTTPS to donate.heocr.org, without following redirects. It checks consent before each page; a failed request stays queued for a later attempt. An already-started request cannot be recalled. The present settings interface does not notify the donation service when consent changes, so immediate deletion requires a workflow hook.
