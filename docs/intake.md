# Intake

Intake copies PDF, Word and image sources into the book and creates page records. Scans are rendered on demand; PDF pages render individually. Word pictures follow their order in the document, and multi-frame TIFF images become separate pages. Image names are sorted numerically. EXIF orientation is applied before cropping.

Spread detection currently uses the first version's landscape-page heuristic; gutter detection and preservation of wide single pages are follow-up work.
