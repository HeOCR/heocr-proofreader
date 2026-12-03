# Donating proofread pages

Donation is optional. The app queues a page when you mark it done, if you agreed to the current consent text and marked the book as public domain. Choosing No clears waiting pages immediately, even with no open book. A transfer already underway can finish.

The app skips lines without text. It sends the page image and the corrected text, including line kinds, paragraph numbers, footnote marks and print type. It also includes the title you entered in the book's details. If you leave the title blank, the title in the donation is blank. The app removes JPEG application metadata and comments. Donated scans are capped at 2.5 MB and 3,000 pixels on the long side. Scans already within both limits keep their JPEG encoding. Larger scans use quality 90 or 85, with lower quality or further resizing if needed to fit. Each donation carries an app version, a consent text version and a random page ID. The app keeps the ID locally so a later correction replaces the earlier copy.

The app excludes reader answers, rejected choices, proofreader comments, scan sources, book IDs, filenames, paths, prompts, keys and account details. The image, text and title can contain information printed on the page or entered by the proofreader. The completed donations will be released under CC0.

The image and text go in two HTTPS requests to donate.heocr.org. The service counts a page only when its matching image and text are both present. The app stops before starting the next request if you withdraw consent. It retries after temporary failures and skips a page the server rejects as invalid or too large. The endpoint rate-limits by connecting address, keeps that address out of storage, and uses private storage that records the upload time.

Changes to the consent text or the fields sent require a new consent version in settings, the client and the endpoint. The app asks again and discards payloads queued under older versions. For version 2, the window should write the explicitly entered title to `Book.donation_title`. The display title is also used for imported books and cannot establish consent to donate a title.
