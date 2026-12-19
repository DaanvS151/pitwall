"""Lint Office files the way a picky reviewer would. ERROR = must fix before handing over; WARN = look at the
preview and fix if it shows. Exit code 1 if any ERROR."""
import csv
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path

EMU_IN, EMU_PT = 914400, 12700
XL_ERRORS = ("#REF!", "#DIV/0!", "#NAME?", "#VALUE!", "#N/A", "#NUM!", "#NULL!")


def _pptx(path, out):
    from pptx import Presentation
    from pptx.util import Pt
    prs = Presentation(path)
    W, H = prs.slide_width, prs.slide_height
    if abs(W / H - 16 / 9) > 0.02:
        out.append(("WARN", f"slide size {W / EMU_IN:.2f} x {H / EMU_IN:.2f} in is not 16:9"))
    tol = int(0.05 * EMU_IN)
    for n, slide in enumerate(prs.slides, 1):
        where = f"slide {n}"
        title = slide.shapes.title
        if title is None or not title.text_frame.text.strip():
            out.append(("WARN", f"{where}: no slide title in a title placeholder (outline view, screen readers)"))
        texts = []
        for sh in slide.shapes:
            is_ph = sh.is_placeholder
            has_text = sh.has_text_frame and sh.text_frame.text.strip() != ""
            if is_ph and sh.has_text_frame and not has_text:
                out.append(("ERROR", f"{where}: empty placeholder '{sh.name}' shows \"Click to add text\" in PowerPoint "
                                     f"(fill it, or save with officekit.pptx_kit.save, which removes empty ones)"))
                continue
            if sh.left is None or sh.width is None:
                continue
            l, t, r, b = sh.left, sh.top, sh.left + sh.width, sh.top + sh.height
            if has_text and sh.height < int(0.1 * EMU_IN):
                out.append(("ERROR", f"{where}: text box '{sh.text_frame.text.strip()[:30]}' has (almost) no height"))
            if has_text and (l < -tol or t < -tol or r > W + tol or b > H + tol):
                out.append(("ERROR", f"{where}: text '{sh.text_frame.text.strip()[:30]}' runs off the slide"))
            if has_text:
                texts.append((sh, l, t, r, b))
                sizes = [run.font.size for p in sh.text_frame.paragraphs for run in p.runs if run.font.size] + \
                    [p.font.size for p in sh.text_frame.paragraphs if p.font.size]
                if sizes and min(sizes) < Pt(10):
                    out.append(("WARN", f"{where}: text under 10 pt in '{sh.text_frame.text.strip()[:30]}'"))
                _overflow(sh, where, out)
        for i in range(len(texts)):
            for j in range(i + 1, len(texts)):
                a, b2 = texts[i], texts[j]
                ix = max(0, min(a[3], b2[3]) - max(a[1], b2[1]))
                iy = max(0, min(a[4], b2[4]) - max(a[2], b2[2]))
                small = min((a[3] - a[1]) * (a[4] - a[2]), (b2[3] - b2[1]) * (b2[4] - b2[2])) or 1
                if ix * iy / small > 0.35:
                    out.append(("WARN", f"{where}: text boxes overlap: '{a[0].text_frame.text.strip()[:24]}' and "
                                        f"'{b2[0].text_frame.text.strip()[:24]}'"))
    out.append(("INFO", f"{len(prs.slides)} slides, {W / EMU_IN:.2f} x {H / EMU_IN:.2f} in"))


def _overflow(sh, where, out):
    """Rough estimate: proportional text averages ~0.5 em per character, lines ~1.2 em high."""
    tf = sh.text_frame
    if tf.auto_size not in (None, 0) or tf.word_wrap is False:
        return
    width_pt = sh.width / EMU_PT - 14
    height_pt = sh.height / EMU_PT - 7
    if width_pt <= 20 or height_pt <= 10:
        return
    need, lines, size = 0.0, 0, 18.0
    for p in tf.paragraphs:
        size = next((r.font.size.pt for r in p.runs if r.font.size), None) or \
            (p.font.size.pt if p.font.size else None) or size
        chars = len("".join(r.text for r in p.runs)) or 1
        per_line = max(1, int(width_pt / (0.5 * size)))
        n = math.ceil(chars / per_line)
        lines += n
        need += n * 1.2 * size
    # One-line labels in tight boxes render fine (PowerPoint doesn't clip); only multi-line text that clearly
    # doesn't fit is worth a look.
    if lines >= 2 and need > height_pt * 1.3 + 0.6 * size:
        out.append(("WARN", f"{where}: text may overflow its box: '{tf.text.strip()[:30]}' "
                            f"(needs ~{need:.0f} pt, box {height_pt:.0f} pt); check the preview"))


def _docx(path, out):
    import docx
    d = docx.Document(path)
    s = d.sections[0]
    if abs(s.page_width.cm - 21.0) > 0.3 or abs(s.page_height.cm - 29.7) > 0.3:
        out.append(("WARN", f"page is {s.page_width.cm:.1f} x {s.page_height.cm:.1f} cm, not A4"))
    text = "\n".join(p.text for p in d.paragraphs)
    for pat, what in ((r"(?i)lorem ipsum", "lorem ipsum"), (r"\{\{|\}\}", "template braces {{ }}")):
        if re.search(pat, text):
            out.append(("ERROR", f"leftover {what} in the text"))
    heads = [p for p in d.paragraphs if p.style.name.startswith(("Heading", "Title"))]
    empty_heads = [p for p in heads if not p.text.strip()]
    if empty_heads:
        out.append(("ERROR", f"{len(empty_heads)} empty heading(s)"))
    run_blank = longest = 0
    for p in d.paragraphs:
        deliberate = p.style.name in ("Answer Line",)   # officekit doc: lines to write on
        run_blank = run_blank + 1 if not p.text.strip() and not deliberate else 0
        longest = max(longest, run_blank)
    if longest >= 3:
        out.append(("WARN", f"{longest} empty paragraphs in a row: use spacing or page breaks instead"))
    out.append(("INFO", f"{len(heads)} headings, {len(d.tables)} tables, {len(d.paragraphs)} paragraphs"))
    _ocr_guard(path, out)


def _ocr_guard(path, out):
    """Made from OCR text? Then every difference from it must have been listed for the user (officekit ocr-check)."""
    try:
        from officekit.ocrcheck import guard
        g = guard(path)
    except Exception as e:  # noqa: BLE001 - the guard must never hide the other findings
        g = ("WARN", f"OCR comparison could not run: {type(e).__name__}: {e}")
    if g:
        out.append(g)


def _xlsx(path, out):
    import openpyxl
    wf, wv = openpyxl.load_workbook(path), openpyxl.load_workbook(path, data_only=True)
    total = uncached = 0
    for ws in wf.worksheets:
        vs = wv[ws.title]
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                if isinstance(v, str) and v.startswith("="):
                    total += 1
                    cached = vs[c.coordinate].value
                    if cached is None:
                        uncached += 1
                    elif isinstance(cached, str) and cached in XL_ERRORS:
                        out.append(("ERROR", f"{ws.title}!{c.coordinate}: {cached} from {v[:50]}"))
                elif isinstance(v, str) and v in XL_ERRORS:
                    out.append(("ERROR", f"{ws.title}!{c.coordinate}: {v}"))
        out.append(("INFO", f"sheet '{ws.title}': {ws.dimensions}, {len(ws._charts)} chart(s), "
                            f"freeze {ws.freeze_panes or '-'}"))
    if uncached:
        out.append(("ERROR", f"{uncached} of {total} formulas have no calculated value yet: run `officekit recalc {path}` "
                             f"(previews and some apps show them blank)"))


def _csv(path, out):
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        out.append(("ERROR", "not UTF-8"))
        return
    rows = list(csv.reader(text.splitlines()))
    widths = {len(r) for r in rows if r}
    if len(widths) > 1:
        out.append(("ERROR", f"rows have different column counts: {sorted(widths)}"))
    out.append(("INFO", f"{len(rows)} rows incl. header, {max(widths) if widths else 0} columns"))


def _pdf(path, out):
    from pypdf import PdfReader
    rd = PdfReader(path)
    for n, page in enumerate(rd.pages, 1):
        has_text = bool((page.extract_text() or "").strip())
        res = page.get("/Resources") or {}
        has_img = bool(res.get("/XObject")) if hasattr(res, "get") else False
        if not has_text and not has_img:
            out.append(("WARN", f"page {n} looks blank"))
    box = rd.pages[0].mediabox
    out.append(("INFO", f"{len(rd.pages)} pages, {float(box.width) * 25.4 / 72:.0f} x {float(box.height) * 25.4 / 72:.0f} mm"))
    _ocr_guard(path, out)


def _svg(path, out):
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as e:
        out.append(("ERROR", f"invalid SVG: {e}"))
        return
    if not (root.get("viewBox") or (root.get("width") and root.get("height"))):
        out.append(("WARN", "no viewBox or width/height: it may render at a random size"))
    out.append(("INFO", f"viewBox {root.get('viewBox')}, size {root.get('width')} x {root.get('height')}"))


def _image(path, out):
    from PIL import Image
    with Image.open(path) as im:
        out.append(("INFO", f"{im.width} x {im.height} px, {im.mode}"))


CHECKS = {".pptx": _pptx, ".docx": _docx, ".xlsx": _xlsx, ".csv": _csv, ".pdf": _pdf, ".svg": _svg,
          ".png": _image, ".jpg": _image, ".jpeg": _image, ".webp": _image}


def check(path):
    out = []
    fn = CHECKS.get(Path(path).suffix.lower())
    if fn is None:
        return [("INFO", "no checks for this file type")]
    try:
        fn(str(path), out)
    except Exception as e:  # noqa: BLE001 - a file that can't be opened is itself the finding
        out.append(("ERROR", f"could not open: {type(e).__name__}: {e}"))
    return out
