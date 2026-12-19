"""Put Tesseract's "best" English and Afrikaans models over Debian's 2019 "fast" ones (image build step).

On Pitwall's OCR test (five scans and photos of a two-page estate document, 2026-12-18) they cut wrong words from 36 to
26, for about 0.6 s more per page. Pinned to a tessdata_best commit and checked by SHA-256, so a rebuild gets exactly
these files or fails.
"""
import hashlib
import sys
import urllib.request

BASE = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_best/e12c65a915945e4c28e237a9b52bc4a8f39a0cec/"
MODELS = {
    "eng": "8280aed0782fe27257a68ea10fe7ef324ca0f8d85bd2fd145d1c2b560bcb66ba",   # 15,400,601 bytes
    "afr": "6f80b369205a51298a2113c662585d52dfc81bb9331c21845538cec959ebe09a",   # 12,800,552 bytes
}
DEST = "/usr/share/tesseract-ocr/5/tessdata/"

for lang, want in MODELS.items():
    data = urllib.request.urlopen(BASE + lang + ".traineddata", timeout=300).read()
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        sys.exit(f"{lang}.traineddata: SHA-256 {got}, expected {want}")
    with open(DEST + lang + ".traineddata", "wb") as f:
        f.write(data)
    print(f"{lang}.traineddata: tessdata_best, {len(data)} bytes, SHA-256 OK")
