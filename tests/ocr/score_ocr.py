"""Score an OCR Word file against truth.json, page by page (run where python-docx is installed, e.g. the Workspace).

    python3 score_ocr.py "RESULT (text).docx" truth.json

Per page: wrong words (word-by-word alignment against the true text), character error rate, yellow marks, and the
wrong words themselves ([word] = it was highlighted yellow). Whitespace and curly quotes are normalised.
"""
import difflib
import json
import re
import sys

from docx import Document
from docx.oxml.ns import qn


def norm(t):
    t = t.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", t).strip()


def edits(a, b):
    n = 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            n += max(i2 - i1, j2 - j1)
    return n


def docx_pages(path):
    """[[(word, highlighted), ...] per page], paragraphs and table cells in document order; pages split at page breaks
    (a paragraph holding only a page break, as officekit writes, or a page break inside a paragraph's runs)."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    doc = Document(path)
    pages, cur = [], []

    def para(p):
        nonlocal cur
        for r in p.runs:
            for child in r._r:
                if child.tag == qn("w:br") and child.get(qn("w:type")) == "page":
                    pages.append(cur)
                    cur = []
            cur += [(w, r.font.highlight_color is not None) for w in r.text.split()]

    for el in doc.element.body.iterchildren():
        if el.tag == qn("w:p"):
            para(Paragraph(el, doc))
        elif el.tag == qn("w:tbl"):
            for row in Table(el, doc).rows:
                seen = set()
                for cell in row.cells:                      # merged cells repeat: read each once
                    if id(cell._tc) in seen:
                        continue
                    seen.add(id(cell._tc))
                    for p in cell.paragraphs:
                        para(p)
    pages.append(cur)
    return [p for i, p in enumerate(pages) if p or i < len(pages) - 1]


def compare(ref, words):
    """(wrong words, character error rate, [differences]) of [(word, highlighted)] against the true text."""
    hyp = [norm(w) for w, _ in words]
    rw = ref.split()
    wrong, detail = 0, []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, rw, hyp, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        wrong += max(i2 - i1, j2 - j1)
        detail.append(f"{' '.join(rw[i1:i2]) or '(nothing)'} -> "
                      + (" ".join(f"[{w}]" if h else w for w, h in words[j1:j2]) or "(missing)"))
    return wrong, edits(ref, " ".join(hyp)) / max(1, len(ref)), detail


def show(label, ref, words, limit=25):
    wrong, cer, detail = compare(ref, words)
    marks = sum(1 for _, h in words if h)
    print(f"  {label}: {wrong} wrong of {len(ref.split())} words, {100 * cer:.2f}% characters, {marks} yellow")
    for d in detail[:limit]:
        print(f"      {d}")
    if len(detail) > limit:
        print(f"      ... {len(detail) - limit} more")


def main(result, truth_path):
    truth = json.load(open(truth_path, encoding="utf-8"))["pages"]
    got = docx_pages(result)
    print(f"{result}: {len(got)} pages (true: {len(truth)})")
    if len(got) == len(truth):
        for i, ref_paras in enumerate(truth):
            show(f"page {i + 1}", norm(" ".join(ref_paras)), got[i])
    show("whole document", norm(" ".join(" ".join(p) for p in truth)), [w for page in got for w in page],
         limit=0 if len(got) == len(truth) else 60)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
