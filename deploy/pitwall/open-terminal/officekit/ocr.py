"""Scanned documents to text: OCR with Tesseract 5, written straight into a Word document (no model retypes anything).

    officekit ocr FILE [FILE ...] [--lang eng+afr] [--out OUT.docx] [--dpi 300] [--check 80] [--force-ocr] [--txt]

FILE is a PDF or one or more images of pages (JPG, PNG, TIFF, WEBP; one page each, in the order given; a multi-page
TIFF gives all its pages).
- PDF pages that are scans (an image covering at least half the page) are OCR'd. Pages made digitally, with a real text
  layer and no full-page image, use that text as it is (exact); --force-ocr OCRs every page anyway.
- Each page is checked for orientation first (sideways or upside-down scans are turned upright). Black and white is
  decided locally (Sauvola), so phone photos with uneven light and shadows still read.
- The Word file holds only the document's text: one Word paragraph per paragraph Tesseract finds, a page break between
  pages, lines joined with spaces (a line ending in "-" is joined without a space, keeping the hyphen). Every word
  Tesseract is less sure of than --check (0-100) is highlighted yellow for a person to check.
- Output: OUT.docx, default "<first file name> (text).docx" beside the first file; --txt also writes the plain text.
Prints a summary: pages, how each page was read, words, highlighted words, average confidence, seconds.
"""
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

IMG = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
DEFAULT_LANG = "eng+afr"
DEFAULT_CHECK = 90.0      # on the test pages: under 90 marks 3.5% of words and 12 of 28 OCR errors; under 80, 5 of 28
ENV = {**os.environ, "OMP_THREAD_LIMIT": "1"}       # one thread per Tesseract; pages run side by side instead
# Local (Sauvola) black-and-white: the default global threshold turns the darker half of an unevenly lit photo black
# (no text at all); Sauvola reads those photos at about 1% character error and scans as well as the default.
THRESH = ["-c", "thresholding_method=2"]
# Page images are uncompressed PGM: pdftoppm takes 18 s to write one noisy 300 dpi page as PNG, 0.2 s as PGM.


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, env=ENV)


def _pdf_info(pdf):
    out = _run(["pdfinfo", str(pdf)]).stdout
    pages = re.search(r"^Pages:\s+(\d+)", out, re.M)
    size = re.search(r"^Page size:\s+([\d.]+) x ([\d.]+) pts", out, re.M)
    return (int(pages.group(1)) if pages else 0,
            (float(size.group(1)), float(size.group(2))) if size else (595.0, 842.0))


def _scanned_pages(pdf, page_w, page_h):
    """Pages carrying an image that covers at least half the page: a scan or photo of a page."""
    scanned = set()
    for line in _run(["pdfimages", "-list", str(pdf)]).stdout.splitlines()[2:]:
        f = line.split()
        try:
            page, w, h, xppi, yppi = int(f[0]), int(f[3]), int(f[4]), float(f[12]), float(f[13])
        except (IndexError, ValueError):
            continue
        if xppi > 0 and yppi > 0 and (w / xppi * 72) * (h / yppi * 72) >= 0.5 * page_w * page_h:
            scanned.add(page)
    return scanned


def _image_pages(src, tmp, start):
    """Greyscale PGM per page of an image file (a multi-page TIFF gives several); small photos are scaled up
    (Tesseract reads best at about 300 dpi); transparent areas become white paper, not black."""
    from PIL import Image, ImageOps, ImageSequence
    out = []
    with Image.open(src) as img:
        for frame in ImageSequence.Iterator(img):
            im = ImageOps.exif_transpose(frame.copy())
            if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
                im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im.convert("RGBA"))
            im = im.convert("L")
            if max(im.size) < 2000:
                im = im.resize((im.width * 2, im.height * 2), Image.LANCZOS)
            dst = tmp / f"p{start + len(out):04d}.pgm"
            im.save(dst)
            out.append(dst)
    return out


def _upright(img, dpi):
    """Turn a sideways or upside-down page upright (Tesseract's orientation detection); returns the degrees turned."""
    osd = _run(["tesseract", str(img), "stdout", "--psm", "0", "--dpi", str(dpi), *THRESH]).stdout
    m = re.search(r"Rotate:\s+(\d+)", osd)
    conf = re.search(r"Orientation confidence:\s+([\d.]+)", osd)
    rot = int(m.group(1)) if m else 0
    if not rot or (conf and float(conf.group(1)) < 2.0):
        return 0
    from PIL import Image
    with Image.open(img) as im:
        turned = im.rotate(-rot, expand=True)       # "Rotate: N" = turn N degrees clockwise to read it
    turned.save(img)
    return rot


def _paragraphs(lines):
    """Tesseract's paragraphs, split again where two lines sit clearly further apart than the page's usual line spacing:
    Tesseract often runs short paragraphs together (a heading and the line under it, a list of amounts). The usual
    spacing is measured on the page itself, so 1.5 or double spaced documents are not cut up line by line."""
    keys = sorted(lines)
    base = {k: lines[k][0][3] + lines[k][0][5] for k in keys}       # bottom of each line's first word (tilt-safe)
    pitches = sorted(base[b] - base[a] for a, b in zip(keys, keys[1:]) if a[:2] == b[:2] and base[b] > base[a])
    heights = sorted(w[5] for k in keys for w in lines[k])
    hmed = heights[len(heights) // 2] if heights else 0
    usual = pitches[len(pitches) // 5] if len(pitches) >= 4 else 1.45 * hmed
    paras, cur, prev, prev_row = [], [], None, False
    for k in keys:
        ws = lines[k]
        # A gap wider than 1.5 word heights is a column gap: the line is a table row (or tabbed line). It becomes its
        # own paragraph with a tab at each gap, so "...T12345/2004  2 850 000,00" and the next row's "2" can't run
        # together (in one long paragraph a model once read the amount's "2" as the next row number and dropped it).
        line = [(w[0], w[1], i > 0 and hmed > 0 and w[2] - (ws[i - 1][2] + ws[i - 1][4]) > 1.5 * hmed)
                for i, w in enumerate(ws)]
        row = any(col for _, _, col in line)
        if cur and (prev[:2] != k[:2] or (usual and base[k] - base[prev] > 1.3 * usual) or row or prev_row):
            paras.append(cur)
            cur = []
        cur.append(line)
        prev, prev_row = k, row
    if cur:
        paras.append(cur)
    return paras


def _ocr(img, lang, dpi):
    """[[ [(word, confidence, column gap before it), ...] per line ] per paragraph], plus the rotation applied."""
    rot = _upright(img, dpi)
    tsv = _run(["tesseract", str(img), "stdout", "-l", lang, "--psm", "3", "--dpi", str(dpi), *THRESH, "tsv"]).stdout
    lines = {}                                       # (block, paragraph, line) -> [(word, conf, left, top, w, h)]
    for row in tsv.splitlines()[1:]:
        f = row.split("\t")
        if len(f) < 12 or f[0] != "5" or not f[11].strip():
            continue
        lines.setdefault((int(f[2]), int(f[3]), int(f[4])), []).append(
            (f[11], float(f[10]), int(f[6]), int(f[7]), int(f[8]), int(f[9])))
    return _paragraphs(lines), rot


def _text_layer(pdf, page):
    txt = _run(["pdftotext", "-f", str(page), "-l", str(page), "-enc", "UTF-8", str(pdf), "-"]).stdout
    paras = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", txt)]
    return [p for p in paras if p]


def _join_words(lines):
    """Lines of (word, conf, column gap) -> [(text, conf or None)] runs: a tab at a column gap, else a space between
    words; a line ending in '-' joins the next tight."""
    runs = []
    for li, line in enumerate(lines):
        for wi, (word, conf, col) in enumerate(line):
            if runs:
                prev = runs[-1][0]
                if not (wi == 0 and li > 0 and prev.endswith("-")):
                    runs.append(("\t" if col else " ", None))
            runs.append((word, conf))
    return runs


def _plain(pages):
    out = []
    for kind, content in pages:
        if kind == "text":
            out.append("\n\n".join(content))
        else:
            out.append("\n\n".join("".join(t for t, _ in _join_words(p)) for p in content))
    return "\n\n\f".join(out)


def _page_texts(pages):
    """[[paragraph text, ...] per page], exactly as the Word file holds them."""
    return [list(content) if kind == "text" else ["".join(t for t, _ in _join_words(p)) for p in content]
            for kind, content in pages]


def _save_record(rid, files, out, pages):
    """Keep the OCR text, so `officekit ocr-check` can show every difference in any later version of it."""
    from officekit.ocrcheck import RECORDS
    RECORDS.mkdir(parents=True, exist_ok=True)
    rec = {"id": rid, "created": time.strftime("%Y-%m-%d %H:%M"), "sources": [str(f) for f in files],
           "output": str(Path(out).resolve()), "pages": _page_texts(pages), "reviewed": {}}
    (RECORDS / f"{rid}.json").write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    for old in sorted(RECORDS.glob("*.json"), key=lambda f: f.stat().st_mtime)[:-300]:
        old.unlink(missing_ok=True)


def _write_docx(pages, out, check, rid):
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    from docx.shared import Pt
    doc = Document()
    cp = doc.core_properties                        # travels with every edited copy: ocr-check finds the original
    cp.identifier, cp.keywords = f"officekit-ocr:{rid}", "officekit-ocr"
    cp.comments = "OCR text (officekit ocr). For any edited version, run: officekit ocr-check FILE"
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    words = flagged = 0
    for pi, (kind, content) in enumerate(pages):
        if pi:
            doc.add_page_break()
        for para in content:
            p = doc.add_paragraph()
            if kind == "text":
                p.add_run(para)
                words += len(para.split())
                continue
            for text, conf in _join_words(para):
                run = p.add_run(text)
                if conf is not None:
                    words += 1
                    if conf < check:
                        run.font.highlight_color = WD_COLOR_INDEX.YELLOW
                        flagged += 1
    doc.save(out)
    return words, flagged


def ocr(files, lang=DEFAULT_LANG, out=None, dpi=300, check=DEFAULT_CHECK, force=False, txt=False):
    if not shutil.which("tesseract"):
        raise SystemExit("tesseract is not installed in this Workspace")
    t0 = time.time()
    files = [Path(f).expanduser() for f in files]
    for f in files:
        if not f.exists():
            raise SystemExit(f"not found: {f}")
    out = Path(out) if out else files[0].with_name(f"{files[0].stem} (text).docx")
    tmp = Path(tempfile.mkdtemp(prefix="ocr-"))
    jobs = []                                        # (index, kind, payload)
    try:
        for f in files:
            if f.suffix.lower() == ".pdf":
                n, (pw, ph) = _pdf_info(f)
                scanned = set(range(1, n + 1)) if force else _scanned_pages(f, pw, ph)
                for page in range(1, n + 1):
                    layer = [] if page in scanned else _text_layer(f, page)
                    if layer:
                        jobs.append(("text", layer, f"{f.name} p{page}"))
                        continue
                    prefix = tmp / f"p{len(jobs):04d}"
                    _run(["pdftoppm", "-r", str(dpi), "-gray", "-singlefile", "-f", str(page), "-l", str(page),
                          str(f), str(prefix)])
                    jobs.append(("ocr", prefix.with_suffix(".pgm"), f"{f.name} p{page}"))
            elif f.suffix.lower() in IMG:
                pgms = _image_pages(f, tmp, len(jobs))
                for k, pgm in enumerate(pgms, 1):
                    jobs.append(("ocr", pgm, f.name if len(pgms) == 1 else f"{f.name} p{k}"))
            else:
                raise SystemExit(f"not a PDF or image: {f.name}")
        results = [None] * len(jobs)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, os.cpu_count() or 1)) as ex:
            futs = {ex.submit(_ocr, payload, lang, dpi): i for i, (kind, payload, _) in enumerate(jobs) if kind == "ocr"}
            for fut, i in futs.items():
                results[i] = fut.result()
        pages, notes, confs = [], [], []
        for i, (kind, payload, label) in enumerate(jobs):
            if kind == "text":
                pages.append(("text", payload))
                notes.append(f"{label}: text layer (exact)")
            else:
                paras, rot = results[i]
                pages.append(("ocr", paras))
                c = [conf for para in paras for line in para for _, conf, _gap in line]
                confs += c
                avg = sum(c) / len(c) if c else 0
                notes.append(f"{label}: OCR, {len(c)} words, average confidence {avg:.0f}"
                             + (f", turned {rot} degrees" if rot else "") + ("" if c else " (no text found)"))
        rid = hashlib.sha1(f"{out.resolve()}|{time.time()}".encode()).hexdigest()[:16]
        words, flagged = _write_docx(pages, out, check, rid)
        _save_record(rid, files, out, pages)
        if txt:
            out.with_suffix(".txt").write_text(_plain(pages), encoding="utf-8")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    avg = sum(confs) / len(confs) if confs else None
    print(f"{out}")
    for n_ in notes:
        print("  " + n_)
    print(f"  {words} words; {flagged} highlighted for checking (confidence under {check:g})"
          + (f"; average OCR confidence {avg:.0f}" if avg is not None else "") + f"; {time.time() - t0:.0f} s")
    if avg is not None and avg < 75:
        print("  POOR SCAN: many words are uncertain. A rescan helps most: 300 dpi, flat page, good even light, no shadow.")
    # Read by the model at the moment it matters (Redline skipped the skill and retyped the scan, adding a silent error).
    print("Next: if the user wants the text, show this Word file with display_file exactly as it is (do not retype, "
          "correct or rebuild it, or check it against the page images; the yellow words are for the user to check). If "
          "they asked a question about the scan, answer from this text (--txt also writes it as .txt). A clean-up only "
          "when asked: edit a copy, drop nothing, then run `officekit ocr-check <copy>` and show its whole list.")
    return out


def main(argv):
    opts = {"lang": DEFAULT_LANG, "out": None, "dpi": 300, "check": DEFAULT_CHECK, "force": False, "txt": False}
    files, it = [], iter(argv)
    for a in it:
        if a == "--lang":
            opts["lang"] = next(it)
        elif a == "--out":
            opts["out"] = next(it)
        elif a == "--dpi":
            opts["dpi"] = int(next(it))
        elif a == "--check":
            opts["check"] = float(next(it))
        elif a == "--force-ocr":
            opts["force"] = True
        elif a == "--txt":
            opts["txt"] = True
        else:
            files.append(a)
    if not files:
        print(__doc__)
        return 2
    ocr(files, **opts)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
