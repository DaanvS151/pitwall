"""officekit ocr-check: every difference between the OCR text of a scan and a later version of it (a clean-up, a
retyped, reformatted or restructured copy). Nothing may silently drop out of OCR text: not a row number, a digit of an
amount, a stamp's words, a page number or anything that looks like metadata.

    officekit ocr-check EDITED [--ocr ORIGINAL.docx]

EDITED is a .docx, .pdf, .txt or .md made from OCR text. The original OCR text comes from the record `officekit ocr`
keeps for every run (~/.cache/officekit/ocr): found through the Word file's identifier when EDITED is an edited copy of
the OCR file, otherwise by matching the text. Compares word by word, prints every removed, changed and added stretch
(numbers first) and writes "<EDITED name> (changes).docx" next to EDITED for the user.

`officekit check` gives an ERROR for a file made from OCR text until ocr-check has been run on its final text: a
deterministic guard, because a model tidying a table once turned "R2 850 000,00" into "R850 000,00" without a word.
"""
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

RECORDS = Path(os.path.expanduser("~/.cache/officekit/ocr"))
QUOTES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u00a0": " "})
MATCH = 0.4                     # share of distinct words in common for "made from this OCR text" (no identifier)


def tokens_of(text):
    return text.translate(QUOTES).split()


def _docx_blocks(path):
    """Text of paragraphs and table cells in document order, then headers and footers; plus the core identifier."""
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    doc = Document(path)
    blocks = []

    def walk(el_parent):
        for el in el_parent.iterchildren():
            if el.tag == qn("w:p"):
                blocks.append(Paragraph(el, doc).text)
            elif el.tag == qn("w:tbl"):
                for row in Table(el, doc).rows:
                    seen = []
                    for cell in row.cells:              # a merged cell repeats across the row: read it once
                        if any(cell._tc is s for s in seen):
                            continue
                        seen.append(cell._tc)
                        walk(cell._tc)
            elif el.tag == qn("w:sdt"):                 # content controls hold paragraphs too
                content = el.find(qn("w:sdtContent"))
                if content is not None:
                    walk(content)

    walk(doc.element.body)
    for s in doc.sections:
        for part in (s.header, s.footer):
            if not part.is_linked_to_previous:
                blocks += [p.text for p in part.paragraphs]
    return blocks, (doc.core_properties.identifier or "")


def file_tokens(path):
    """(words, identifier) of a .docx, .pdf or text file."""
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".docx":
        blocks, ident = _docx_blocks(p)
        return tokens_of("\n".join(blocks)), ident
    if ext == ".pdf":
        txt = subprocess.run(["pdftotext", "-enc", "UTF-8", str(p), "-"], capture_output=True, text=True).stdout
        return tokens_of(txt), ""
    return tokens_of(p.read_text(encoding="utf-8", errors="replace")), ""


def records(limit=200):
    if not RECORDS.is_dir():
        return []
    out = []
    for f in sorted(RECORDS.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True)[:limit]:
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    return out


def record_tokens(rec):
    """[(word, page)] of a record's OCR text."""
    return [(t, pi) for pi, paras in enumerate(rec["pages"], 1) for para in paras for t in tokens_of(para)]


def text_hash(tokens):
    return hashlib.sha1(" ".join(tokens).encode()).hexdigest()


def find_record(tokens, ident="", ocr_path=None):
    if ocr_path:
        otoks, oident = file_tokens(ocr_path)
        rec = _by_ident(oident)
        return rec or {"id": None, "created": "", "sources": [str(ocr_path)], "pages": [[" ".join(otoks)]],
                       "reviewed": {}}
    rec = _by_ident(ident)
    if rec:
        return rec
    mine, best, score = set(tokens), None, 0.0
    for r in records():
        theirs = {t for t, _ in record_tokens(r)}
        if mine and theirs:
            j = len(mine & theirs) / len(mine | theirs)
            if j > score:
                best, score = r, j
    return best if score >= MATCH else None


def _by_ident(ident):
    if ident.startswith("officekit-ocr:"):
        f = RECORDS / f"{ident.split(':', 1)[1]}.json"
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
    return None


def compare(orig, new):
    """orig [(word, page)] vs new [word] -> changes, numbers first, then removed, changed, added (each in text order)."""
    a = [t for t, _ in orig]
    changes = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, new, autojunk=False).get_opcodes():
        if op == "equal":
            continue
        old, now = a[i1:i2], new[j1:j2]
        changes.append({"kind": {"delete": "removed", "insert": "added", "replace": "changed"}[op],
                        "old": " ".join(old), "new": " ".join(now),
                        "page": orig[min(i1, len(orig) - 1)][1] if orig else 1,
                        "before": " ".join(a[max(0, i1 - 5):i1]), "after": " ".join(a[i2:i2 + 5]),
                        "number": any(re.search(r"\d", t) for t in old + now)})
    rank = {"removed": 1, "changed": 2, "added": 3}
    return sorted(changes, key=lambda c: (0 if c["number"] else rank[c["kind"]]))


def _sources(rec):
    return ", ".join(Path(s).name for s in rec.get("sources", [])) or "the scan"


def _line(i, c):
    if c["kind"] == "removed":
        what, mid = f'REMOVED "{c["old"]}"', f'[[{c["old"]}]]'
    elif c["kind"] == "added":
        what, mid = f'ADDED "{c["new"]}"', f'[[+ {c["new"]}]]'
    else:
        what, mid = f'CHANGED "{c["old"]}" -> "{c["new"]}"', f'[[{c["old"]}]]'
    flag = "  NUMBER" if c["number"] else ""
    return f'  {i}. {what}{flag}   (page {c["page"]}: ...{c["before"]} {mid} {c["after"]}...)'


def write_review(changes, rec, edited, path):
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    from docx.shared import Pt
    d = Document()
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)
    d.add_heading("Changes from the scanned text", level=1)
    d.add_paragraph(f'"{Path(edited).name}" compared word by word with the OCR text of "{_sources(rec)}". '
                    f'{len(changes)} difference(s), numbers first. Check each one against the original page; '
                    f'anything removed that should stay must be put back.')
    if not changes:
        d.add_paragraph("No differences: every word and number of the scanned text is there, unchanged.")
    else:
        t = d.add_table(rows=1, cols=5)
        t.style = "Table Grid"
        for cell, head in zip(t.rows[0].cells, ("#", "Page", "What", "Scanned text (OCR), in context", "Now")):
            cell.text = ""
            cell.paragraphs[0].add_run(head).bold = True
        for i, c in enumerate(changes, 1):
            cells = t.add_row().cells
            cells[0].text, cells[1].text = str(i), str(c["page"])
            cells[2].text = c["kind"] + (", number" if c["number"] else "")
            p = cells[3].paragraphs[0]
            p.add_run(f'...{c["before"]} ')
            mark = p.add_run(c["old"] or "(nothing here)")
            mark.bold = True
            p.add_run(f' {c["after"]}...')
            now = cells[4].paragraphs[0].add_run(c["new"] or "(removed)")
            now.bold = True
            if c["number"]:
                for run in (mark, now):
                    run.font.highlight_color = WD_COLOR_INDEX.YELLOW
    d.save(path)


def guard(path):
    """For `officekit check`: ("ERROR" | "INFO", message) when the file was made from OCR text, else None."""
    toks, ident = file_tokens(path)
    if not toks:
        return None
    rec = find_record(toks, ident)
    if not rec:
        return None
    orig = record_tokens(rec)
    if [t for t, _ in orig] == toks:
        return ("INFO", f'OCR text of "{_sources(rec)}", unchanged')
    seen = (rec.get("reviewed") or {}).get(text_hash(toks))
    if seen:
        return ("INFO", f'made from the OCR text of "{_sources(rec)}"; its {seen["differences"]} difference(s) are '
                        f'listed in "{seen["review"]}": the user must see that list')
    changes = compare(orig, toks)
    nums = sum(c["number"] for c in changes)
    rem = sum(c["kind"] == "removed" for c in changes)
    return ("ERROR", f'made from the OCR text of "{_sources(rec)}" and differs from it in {len(changes)} place(s) '
                     f'({nums} with numbers, {rem} removal(s)) the user has not seen: run '
                     f'`officekit ocr-check "{path}"` and show the user its whole list before handing this over')


def main(argv):
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    edited, ocr_path = argv[0], None
    if "--ocr" in argv:
        ocr_path = argv[argv.index("--ocr") + 1]
    toks, ident = file_tokens(edited)
    rec = find_record(toks, ident, ocr_path)
    if not rec:
        print(f'"{edited}": no OCR text found that this was made from (officekit ocr keeps a record of every run; '
              f'pass the OCR Word file with --ocr if it was made elsewhere)')
        return 1
    changes = compare(record_tokens(rec), toks)
    review = Path(edited).with_name(f"{Path(edited).stem} (changes).docx")
    write_review(changes, rec, edited, review)
    n = len(changes)
    kinds = {k: sum(c["kind"] == k for c in changes) for k in ("removed", "changed", "added")}
    print(f'OCR check: "{Path(edited).name}" against the OCR text of "{_sources(rec)}"'
          + (f' (read {rec["created"]})' if rec.get("created") else ""))
    if not n:
        print("  No differences: every word and number of the OCR text is there, unchanged.")
    else:
        print(f'  {n} difference(s): {kinds["removed"]} removed, {kinds["changed"]} changed, {kinds["added"]} added; '
              f'{sum(c["number"] for c in changes)} involve numbers.')
        for i, c in enumerate(changes, 1):
            print(_line(i, c))
    print(f"Review file: {review}")
    print("Next: show the user this whole list in your reply (numbers first, nothing left out) and hand over the review "
          "file with display_file next to the document. Put back anything removed that the user did not ask to remove: "
          "row numbers, digits, stamps, page numbers and reference numbers are content too.")
    if rec.get("id"):
        rec.setdefault("reviewed", {})[text_hash(toks)] = {"file": str(Path(edited).resolve()), "review": str(review),
                                                         "when": time.strftime("%Y-%m-%d %H:%M"), "differences": n}
        (RECORDS / f'{rec["id"]}.json').write_text(json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
