# Optional reading services

Gemini and Claude are optional. The application works without their keys. When a
person enables a service and asks the app to read pages, it sends each selected
page as a JPEG, a transcription prompt, and that book's proofreader instructions
to the selected service: Gemini to Google, Claude to Anthropic. The prompt asks
for plain text with one line per printed line, keeping spelling, punctuation,
niqqud and notes. The app's local reading supplies line kinds.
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
answer including thinking.
Both services use their lowest supported thinking effort. Thinking and
transcription share the output limit. The app calculates costs from the usage
reported by the provider, including thinking. After submitting a page, the
app waits for the response until the service finishes, the connection
breaks, or the session closes, at most 15 minutes. A connection can die
without a word when a laptop sleeps. Claude keeps the connection open with its
streaming API. An interrupted request may have incurred a charge even when
no usage report arrives. Temporary errors can be retried up to twice.

If a service reports its output limit, the app tries two halves cut at a quiet
row. For a Gemini recitation refusal, it tries four overlapping strips and joins
them where their lines agree. It reserves the parts together before sending any
and tries each once. If a part fails or the overlap cannot be matched, the app
keeps the original failure and counts any reported charges. Other refusals and
incomplete answers are left out of the draft.
