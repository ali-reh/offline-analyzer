"""The languages this app supports: English, Arabic and French.

One list for everything that names a language -- what OCR is asked to read, what the
Settings screen offers, what summaries can be written in, what the health check vouches
for -- so they cannot drift apart. The OCR model reads more than these
(ingestion/ocr/languages.py); the app supports these.
"""

from __future__ import annotations

SUPPORTED_LANGUAGES: tuple[str, ...] = ("English", "Arabic", "French")
