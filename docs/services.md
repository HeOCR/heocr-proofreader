# Optional reading services

Gemini and Claude are optional. The application works without their keys. When a
person enables a service and asks the app to read pages, it sends each selected
page as a JPEG, a transcription prompt, and that book's proofreader instructions
to the selected service: Gemini to Google, Claude to Anthropic. The prompt asks
for the printed text as it is, including spelling, punctuation, verse and notes.
The image is resized to at most 3072 pixels on its longest side and encoded as a
JPEG at quality 92. The book title, other pages, edits, notes, and account details
are not included. The service's own terms and retention policies apply to what it
receives.

Adding a key does not send a page. A key check, when requested, lists available
models with the provider; it sends the key but no page or book instructions.
Checking whether a reader is ready does not contact the service. The key is sent
in an HTTPS header, never in the address. On macOS it is held in Keychain; on
Windows, Credential Manager. Linux keeps it only in memory until the app closes.

The selected models and their published prices are listed in the service code.
Before starting a page the app reserves a conservative maximum against the book's
cap. The reservation covers one picture, the prompt, and the longest allowed
answer including thinking. Gemini's reservation includes a margin of two.
The app calculates costs from the usage reported by the provider, including
thinking. An interrupted request may have incurred a charge even when no usage
report arrives. The app retries temporary errors up to twice and waits at least
as long as Gemini asks for when it reports a temporary rate limit. A refused or
incomplete answer is left out of the draft.

If Gemini reports its output limit, the partial answer is discarded. The reader
tries the top and bottom parts once each, splitting near the center at a quiet
row. A failed part ends that attempt. The estimate reserves enough for the full
request and both parts. Any reported charges count toward the book's total, even
when no complete reading is produced. The window identifies output-limit
failures separately from a generic retry.
