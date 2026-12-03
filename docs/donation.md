# Donating proofread pages

Donation is optional. The app queues a page when you mark it done, if you agreed to the current consent text and the book is marked public domain. Choosing No clears waiting pages immediately, even with no open book. A transfer already underway can finish.

The app sends the page image and the corrected text. It removes JPEG comments and application metadata from the scan. The text keeps its line kinds, paragraphs, footnote marks and print type. Each donation includes the app version, the consent text version and a random page ID. If you correct the page again, the new donation replaces the earlier copy. The app keeps the ID locally to make replacement possible.

The app excludes reader answers, rejected choices, proofreader comments, book titles, scan sources, book IDs, filenames, paths, prompts, keys and account details. The donated image and corrected text still show what is printed on the page.

The app sends one page at a time over HTTPS to donate.heocr.org. When the network is unavailable or the server is busy, it tries again later. The app drops a page the server rejects as invalid or too large, then moves on. The endpoint uses the connecting address to limit uploads and does not store it with the donation. The private storage service records when it received the upload.

Any change to the consent text or fields sent must update both the settings consent version and the endpoint schema. The app asks again and discards payloads queued under older versions.
