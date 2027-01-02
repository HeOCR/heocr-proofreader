"""HeOCR Proofreader: a first draft of a scanned Hebrew book, and exactly where to look. See docs/ARCHITECTURE.md."""

import os

# Newer ONNX Runtime builds start telemetry at import, before the Windows API call.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

__version__ = "0.1.0-beta.49"
