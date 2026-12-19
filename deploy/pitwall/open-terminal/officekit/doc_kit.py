"""Designed Word documents (and the same document as PDF) from Markdown: the model writes the content, officekit does
the design. Typography, spacing, letterheads, tables, page numbers and boxes are code, so every document comes out
consistent, whichever model wrote it.

    officekit doc example letter > ~/Documents/x/letter.md      starter Markdown for a type (front matter + body)
    officekit doc build ~/Documents/x/letter.md --pdf           -> letter.docx (+ letter.pdf), checked
    officekit doc themes | types

Front matter (YAML between --- lines) picks the type, theme or brand kit and holds the fixed parts (title, recipient,
meeting details...). The body is normal Markdown plus: ::: callout / ::: warning / ::: summary boxes, [lines: 3]
answer lines, [pagebreak], task lists (- [ ] item), pipe tables, images.
Fonts are Word's own (Calibri, Cambria, Arial) so a file looks the same in Word on any PC; previews here use their
metric twins (Carlito, Caladea, Liberation Sans). A brand kit swaps in its colours, fonts and logo.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml
from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Emu, Pt, RGBColor

THEMES = {
    "neutral": dict(label="the default: deep slate and steel blue, Calibri, no logo (used unless the user chose a "
                          "brand kit or a style)", heading="Calibri", body="Calibri", size=11, primary="26394D",
                    accent="3D7A8C", light="EEF2F5", text="1F2328", muted="6B7280"),
    "classic": dict(label="navy and blue, Cambria headings: formal letters, reports", heading="Cambria", body="Calibri",
                    size=11, primary="1F3864", accent="2E75B6", light="EAF1FB", text="222222", muted="5F6B7A"),
    "modern": dict(label="deep teal, all Calibri: proposals, plans, business", heading="Calibri", body="Calibri",
                   size=10.5, primary="0F4C5C", accent="2A9D8F", light="E6F2F0", text="1F2933", muted="5B6770"),
    "warm": dict(label="brick and amber, Cambria headings: friendly letters, community", heading="Cambria",
                 body="Calibri", size=11, primary="7A2E1D", accent="C8691C", light="FBF1E6", text="2B2118",
                 muted="6B5B4E"),
    "fresh": dict(label="blue and sunflower: schools, worksheets, notices", heading="Calibri", body="Calibri",
                  size=11, primary="1D4ED8", accent="F59E0B", light="EEF4FF", text="1F2937", muted="4B5563"),
    "minimal": dict(label="black and grey, Arial: plain and sober", heading="Arial", body="Arial", size=10.5,
                    primary="111111", accent="555555", light="F2F2F2", text="111111", muted="666666"),
}
DEFAULT_THEME = {k: "neutral" for k in ("letter", "report", "proposal", "minutes", "worksheet", "notice")}
TYPES = {
    "letter": "letterhead, date, recipient, salutation, subject line, body, sign-off and signature; optional reply slip",
    "report": "title block (or cover page), headings, tables, boxes, page numbers and running header",
    "proposal": "like a report, plus a summary box at the top; for plans, budgets and timelines",
    "minutes": "meeting details table (date, venue, chair, present, apologies), items, action table, next meeting",
    "worksheet": "name / class / date line, title, instructions box, numbered questions, answer lines, tick boxes",
    "notice": "one-page announcement: coloured banner title, key details table, body",
}
MARGIN_CM = {"letter": 2.5, "report": 2.3, "proposal": 2.3, "minutes": 2.2, "worksheet": 2.0, "notice": 2.0}
REF_VERSION = "2"
MONTHS = "January February March April May June July August September October November December".split()


# ------------------------------------------------------------------------------------------------------- helpers
def _today():
    d = datetime.date.today()
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def _rgb(h):
    return RGBColor.from_string(h.lstrip("#").upper())


def _set_font(style_or_run, name):
    """Font for every script (python-docx only sets ascii/hAnsi)."""
    el = style_or_run.element if hasattr(style_or_run, "element") else style_or_run._element
    rpr = el.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.insert(0, fonts)
    for k in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
        fonts.set(qn(k), name)
    for k in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
        if fonts.get(qn(k)) is not None:
            del fonts.attrib[qn(k)]


def _border(ppr_or_tcpr, side, color, size=8, space=4, val="single", tag="w:pBdr"):
    box = ppr_or_tcpr.find(qn(tag))
    if box is None:
        box = OxmlElement(tag)
        ppr_or_tcpr.append(box)
    el = box.find(qn(f"w:{side}"))
    if el is None:
        el = OxmlElement(f"w:{side}")
        box.append(el)
    for k, v in (("w:val", val), ("w:sz", str(size)), ("w:space", str(space)), ("w:color", color)):
        el.set(qn(k), v)


def _shade(ppr_or_tcpr, fill):
    shd = ppr_or_tcpr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        ppr_or_tcpr.append(shd)
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)


def _cell_margins(cell, top=60, bottom=60, left=100, right=100):
    tcpr = cell._tc.get_or_add_tcPr()
    mar = OxmlElement("w:tcMar")
    for side, v in (("top", top), ("bottom", bottom), ("start", left), ("end", right), ("left", left), ("right", right)):
        e = OxmlElement(f"w:{side}")
        e.set(qn("w:w"), str(v))
        e.set(qn("w:type"), "dxa")
        mar.append(e)
    tcpr.append(mar)


def _field(paragraph, instr):
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), f" {instr} ")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "1"
    r.append(t)
    fld.append(r)
    paragraph._p.append(fld)


def _table_borders(table, color="D9DDE3", size=4, inside_v=False):
    tblpr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{side}")
        if side in ("left", "right") or (side == "insideV" and not inside_v):
            e.set(qn("w:val"), "nil")
        else:
            e.set(qn("w:val"), "single")
            e.set(qn("w:sz"), str(size))
            e.set(qn("w:space"), "0")
            e.set(qn("w:color"), color)
        borders.append(e)
    old = tblpr.find(qn("w:tblBorders"))
    if old is not None:
        tblpr.remove(old)
    tblpr.append(borders)


def _table_full_width(table):
    tblpr = table._tbl.tblPr
    w = tblpr.find(qn("w:tblW"))
    if w is None:
        w = OxmlElement("w:tblW")
        tblpr.append(w)
    w.set(qn("w:type"), "pct")
    w.set(qn("w:w"), "5000")


def _no_borders(table):
    _table_borders(table, size=0)
    for side in table._tbl.tblPr.find(qn("w:tblBorders")):
        side.set(qn("w:val"), "nil")


NUMERIC = re.compile(r"^\(?[-+]?\s?(R|\$|€|£)?\s?[\d\s.,]+%?\)?$")


# ------------------------------------------------------------------------------------------- reference document
def _palette(theme_name, brand):
    t = dict(THEMES.get(theme_name) or THEMES["neutral"])
    logo = None
    from officekit import brand as B
    if brand and not B.is_neutral(brand):
        data = B.load(brand)
        c, f = data.get("colors") or {}, data.get("fonts") or {}
        for role in ("primary", "accent", "text"):
            if c.get(role):
                t[role] = c[role].lstrip("#")
        if c.get("secondary") and not c.get("accent"):
            t["accent"] = c["secondary"].lstrip("#")
        if c.get("background") and c["background"].lstrip("#").upper() not in ("FFFFFF", "FFF"):
            t["light"] = c["background"].lstrip("#")
        else:
            t["light"] = _tint(t["primary"], 0.9)
        if f.get("heading"):
            t["heading"] = f["heading"]
        if f.get("body"):
            t["body"] = f["body"]
        lg = (data.get("logos") or {}).get("primary")
        if lg and lg.lower().endswith((".png", ".jpg", ".jpeg", ".gif")):
            logo = str(B.path(data, lg))
        t["brand_name"] = data.get("name")
    return t, logo


def _tint(hexcolor, amount):
    h = hexcolor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    mix = lambda c: round(c + (255 - c) * amount)  # noqa: E731
    return f"{mix(r):02X}{mix(g):02X}{mix(b):02X}"


def _contrast(hexcolor):
    """WCAG contrast ratio of a colour against white."""
    def lin(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    h = hexcolor.lstrip("#")
    r, g, b = (lin(int(h[i:i + 2], 16)) for i in (0, 2, 4))
    return 1.05 / (0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05)


def _style(doc, name, kind=1, base=None):
    for st in doc.styles:
        if st.name and st.name.lower() == name.lower():
            return st
    if True:
        st = doc.styles.add_style(name, kind)
        if base:
            st.base_style = _style(doc, base)
        return st


def _para_style(doc, name, t, *, font=None, size=None, color=None, bold=None, italic=None, before=None, after=None,
                line=None, keep_next=None, base="Normal", align=None):
    st = _style(doc, name, 1, base if name != base else None)
    if font:
        _set_font(st, font)
    if size:
        st.font.size = Pt(size)
    if color:
        st.font.color.rgb = _rgb(color)
    if bold is not None:
        st.font.bold = bold
    if italic is not None:
        st.font.italic = italic
    pf = st.paragraph_format
    if before is not None:
        pf.space_before = Pt(before)
    if after is not None:
        pf.space_after = Pt(after)
    if line is not None:
        pf.line_spacing = line
    if keep_next is not None:
        pf.keep_with_next = keep_next
    if align is not None:
        pf.alignment = align
    return st


def _build_reference(t, out):
    subprocess.run(["pandoc", "-o", str(out), "--print-default-data-file", "reference.docx"], check=True)
    doc = Document(str(out))
    s = doc.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    for m in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
        setattr(s, m, Cm(2.3))
    hf, bf = t["heading"], t["body"]
    _para_style(doc, "Normal", t, font=bf, size=t["size"], color=t["text"], after=6, line=1.15)
    for name in ("Body Text", "First Paragraph"):
        _para_style(doc, name, t, font=bf, size=t["size"], color=t["text"], before=0, after=8, line=1.15)
    _para_style(doc, "Compact", t, font=bf, size=t["size"], color=t["text"], before=0, after=3, line=1.15)
    _para_style(doc, "Title", t, font=hf, size=26, color=t["primary"], bold=False, before=0, after=2,
                align=WD_ALIGN_PARAGRAPH.LEFT)
    _para_style(doc, "Subtitle", t, font=bf, size=13, color=t["muted"], italic=False, before=0, after=6,
                align=WD_ALIGN_PARAGRAPH.LEFT)
    for name in ("Author", "Date"):
        _para_style(doc, name, t, font=bf, size=10, color=t["muted"], before=0, after=0, align=WD_ALIGN_PARAGRAPH.LEFT)
    _para_style(doc, "Heading 1", t, font=hf, size=16, color=t["primary"], bold=True, before=18, after=6,
                keep_next=True)
    h2 = t["accent"] if t["accent"] != t["muted"] and _contrast(t["accent"]) >= 4.5 else t["primary"]
    _para_style(doc, "Heading 2", t, font=hf, size=13, color=h2,
                bold=True, before=12, after=4, keep_next=True)
    _para_style(doc, "Heading 3", t, font=hf, size=11.5, color=t["text"], bold=True, before=10, after=3,
                keep_next=True)
    for n in ("Heading 1", "Heading 2", "Heading 3"):
        _style(doc, n).font.italic = False
    bt = _para_style(doc, "Block Text", t, font=bf, size=t["size"], color=t["muted"], italic=True, before=6, after=8)
    bt.paragraph_format.left_indent = Cm(0.6)
    _border(bt.element.get_or_add_pPr(), "left", t["accent"], size=18, space=10)
    for n in ("Table Caption", "Image Caption", "Caption"):
        _para_style(doc, n, t, font=bf, size=9, color=t["muted"], italic=True, before=3, after=10)
    # boxes: shaded paragraphs with a coloured left rule
    for name, fill, rule in (("Callout", t["light"], t["accent"]),
                             ("Summary Box", t["light"], t["primary"]),
                             ("Warning Box", "FFF4E5", "D97706")):
        st = _para_style(doc, name, t, font=bf, size=t["size"], color=t["text"], before=2, after=2, line=1.15,
                         base="Normal")
        ppr = st.element.get_or_add_pPr()
        _shade(ppr, fill)
        _border(ppr, "left", rule, size=24, space=8)
        for side in ("top", "bottom", "right"):
            _border(ppr, side, fill, size=4, space=6)
        st.paragraph_format.left_indent = Cm(0.35)
        st.paragraph_format.right_indent = Cm(0.2)
    al = _para_style(doc, "Answer Line", t, font=bf, size=t["size"], before=14, after=0)
    for side in ("bottom", "between"):   # Word joins identical paragraph borders: 'between' keeps every line
        _border(al.element.get_or_add_pPr(), side, "9AA3AE", size=4, space=1)
    _para_style(doc, "Meta", t, font=bf, size=9, color=t["muted"], before=0, after=0)
    _para_style(doc, "Small", t, font=bf, size=9, color=t["muted"], before=0, after=0)
    _para_style(doc, "Footer", t, font=bf, size=8.5, color=t["muted"], before=0, after=0)
    _para_style(doc, "Header", t, font=bf, size=8.5, color=t["muted"], before=0, after=0)
    hl = _style(doc, "Hyperlink", 2)
    hl.font.color.rgb = _rgb(t["accent"])
    doc.save(str(out))


def _reference_for(t):
    key = hashlib.sha1((REF_VERSION + json.dumps(t, sort_keys=True)).encode()).hexdigest()[:12]
    cache = Path.home() / ".cache" / "officekit"
    cache.mkdir(parents=True, exist_ok=True)
    ref = cache / f"reference-{key}.docx"
    if not ref.exists():
        # build next to it and move into place only when complete: a crash must never leave a half-made reference
        tmp = cache / f".reference-{key}.{os.getpid()}.docx"
        try:
            _build_reference(t, tmp)
            os.replace(tmp, ref)
        finally:
            tmp.unlink(missing_ok=True)
    return ref


# --------------------------------------------------------------------------------------------- markdown handling
BOXES = {"callout": "Callout", "note": "Callout", "tip": "Callout", "info": "Callout", "summary": "Summary Box",
         "warning": "Warning Box", "important": "Warning Box"}


def _quote_values(raw):
    """Models write `title: Reply slip: Zoo outing`; YAML refuses a second colon. Quote such values."""
    out = []
    for line in raw.splitlines():
        m = re.match(r"^(\s*(?:-\s+)?[\w][\w \-']*?):\s+(.+?)\s*$", line)
        if m:
            value, comment = m.group(2), ""
            if " #" in value:
                value, comment = value.split(" #", 1)
                value, comment = value.rstrip(), "  #" + comment
            if ": " in value and not value.startswith(('"', "'", "[", "{", "|", ">")):
                line = f'{m.group(1)}: "{value.replace(chr(34), chr(92) + chr(34))}"{comment}'
        out.append(line)
    return "\n".join(out)


def split_front_matter(text):
    if text.startswith("\ufeff"):
        text = text[1:]
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if not m:
        return {}, text
    raw = m.group(1)
    try:
        meta = yaml.safe_load(raw) or {}
    except yaml.YAMLError:
        meta = yaml.safe_load(_quote_values(raw)) or {}
    if not isinstance(meta, dict):
        raise SystemExit("front matter must be key: value lines")
    return meta, text[m.end():]


def _preprocess(body):
    out = []
    for line in body.splitlines():
        s = line.strip()
        m = re.match(r"^:::\s*\{?\.?([A-Za-z]+)\}?\s*$", s)
        if m and m.group(1).lower() in BOXES:
            out.append(f'::: {{custom-style="{BOXES[m.group(1).lower()]}"}}')
            continue
        m = re.match(r"^\[lines?:\s*(\d+)\]$", s, re.I)
        if m:
            for _ in range(min(int(m.group(1)), 30)):
                out += ['::: {custom-style="Answer Line"}', "\\ ", ":::", ""]
            continue
        if s.lower() in ("[pagebreak]", "\\newpage", "\\pagebreak"):
            out += ["", "```{=openxml}", '<w:p><w:r><w:br w:type="page"/></w:r></w:p>', "```", ""]
            continue
        out.append(line)
    return "\n".join(out) + "\n"


# ----------------------------------------------------------------------------------------------- post-processing
def _first_block(doc):
    body = doc.element.body
    for child in body:
        if child.tag != qn("w:sectPr"):
            return child
    return None


class _Inserter:
    """Adds paragraphs/tables in order at the top of the body (before pandoc's content)."""

    def __init__(self, doc):
        self.doc = doc
        self.anchor = _first_block(doc)

    def _place(self, el):
        if self.anchor is not None:
            self.anchor.addprevious(el)
        else:
            self.doc.element.body.insert(len(self.doc.element.body) - 1, el)

    def para(self, text="", style="Normal", bold=None, color=None, size=None, align=None, after=None, before=None):
        p = self.doc.add_paragraph(style=_style(self.doc, style) if isinstance(style, str) else style)
        if text:
            r = p.add_run(str(text))
            if bold is not None:
                r.bold = bold
            if color:
                r.font.color.rgb = _rgb(color)
            if size:
                r.font.size = Pt(size)
        if align is not None:
            p.alignment = align
        if after is not None:
            p.paragraph_format.space_after = Pt(after)
        if before is not None:
            p.paragraph_format.space_before = Pt(before)
        self._place(p._p)
        return p

    def table(self, rows, cols):
        tb = self.doc.add_table(rows=rows, cols=cols)
        self._place(tb._tbl)
        return tb


def _rule(paragraph, color, size=12):
    _border(paragraph._p.get_or_add_pPr(), "bottom", color, size=size, space=4)


def _lines(value):
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if str(v).strip()]
    return [s.strip() for s in str(value).replace("\\n", "\n").splitlines() if s.strip()]


def _style_tables(doc, t, skip=()):
    for table in doc.tables:
        if table._tbl in skip:
            continue
        _table_full_width(table)
        _table_borders(table, color="D9DDE3", size=4)
        rows = table.rows
        if not rows:
            continue
        for i, row in enumerate(rows):
            trpr = row._tr.get_or_add_trPr()
            cs = OxmlElement("w:cantSplit")
            trpr.append(cs)
            if i == 0:
                th = OxmlElement("w:tblHeader")
                trpr.append(th)
            for cell in row.cells:
                _cell_margins(cell)
                tcpr = cell._tc.get_or_add_tcPr()
                if i == 0:
                    _shade(tcpr, t["primary"])
                elif i % 2 == 0:
                    _shade(tcpr, _tint(t["primary"], 0.94))
                for p in cell.paragraphs:
                    p.paragraph_format.space_after = Pt(1)
                    p.paragraph_format.space_before = Pt(1)
                    txt = p.text.strip()
                    if i > 0 and txt and NUMERIC.match(txt):
                        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                    for r in p.runs:
                        r.font.size = Pt(max(t["size"] - 1, 9))
                        if i == 0:
                            r.font.bold = True
                            r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        if len(rows) > 1:
            for ci in range(len(rows[0].cells)):
                vals = [r.cells[ci].text.strip().strip("*") for r in rows[1:] if ci < len(r.cells)]
                vals = [v for v in vals if v]
                if vals and sum(bool(NUMERIC.match(v)) for v in vals) >= max(1, len(vals) * 0.6):
                    for par in rows[0].cells[ci].paragraphs:
                        par.alignment = WD_ALIGN_PARAGRAPH.RIGHT


def _tick_boxes(doc):
    """Pandoc renders '- [ ] item' as a bullet followed by a box: keep only the box."""
    for p in doc.paragraphs:
        if p.text.lstrip().startswith(("\u2610", "\u2612")):
            ppr = p._p.get_or_add_pPr()
            num = ppr.find(qn("w:numPr"))
            if num is not None:
                ppr.remove(num)
            p.paragraph_format.left_indent = Cm(0.6)
            p.paragraph_format.first_line_indent = Cm(0)
            p.paragraph_format.space_after = Pt(4)


def _fit_images(doc):
    sec = doc.sections[0]
    max_w = sec.page_width - sec.left_margin - sec.right_margin
    for shape in doc.inline_shapes:
        if shape.width and shape.width > max_w:
            ratio = max_w / shape.width
            shape.width = Emu(int(max_w))
            shape.height = Emu(int(shape.height * ratio))


def _page_footer(section, left_text, t, page_numbers=True):
    f = section.footer
    p = f.paragraphs[0]
    p.style = _style(section.part.document, "Footer")
    p.text = ""
    tabs = p.paragraph_format.tab_stops
    width = section.page_width - section.left_margin - section.right_margin
    tabs.add_tab_stop(width, alignment=2)  # right
    if left_text:
        p.add_run(str(left_text))
    if page_numbers:
        p.add_run("\t")
        p.add_run("Page ")
        _field(p, "PAGE")
        p.add_run(" of ")
        _field(p, "NUMPAGES")
    _border(p._p.get_or_add_pPr(), "top", "D9DDE3", size=4, space=6)


def _first_page_logo(section, logo):
    """A brand kit's logo at the top right of page 1 (reports, proposals, minutes)."""
    if not logo:
        return
    section.different_first_page_header_footer = True
    p = section.first_page_header.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    p.add_run().add_picture(logo, height=Cm(1.3))


def _running_header(section, text, t):
    section.different_first_page_header_footer = True
    h = section.header
    p = h.paragraphs[0]
    p.style = _style(section.part.document, "Header")
    p.text = str(text)
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    # first-page footer = same as the others
    ff = section.first_page_footer
    src = section.footer.paragraphs[0]._p
    import copy as _copy
    ff.paragraphs[0]._p.addprevious(_copy.deepcopy(src))
    ff.paragraphs[-1]._p.getparent().remove(ff.paragraphs[-1]._p)


def _letterhead(doc, section, meta, t, logo):
    section.different_first_page_header_footer = True
    h = section.first_page_header
    org = meta.get("organisation") or meta.get("organization") or meta.get("from_name") or t.get("brand_name") or ""
    lines = _lines(meta.get("from"))
    width = section.page_width - section.left_margin - section.right_margin
    tb = h.add_table(rows=1, cols=2, width=width)
    _no_borders(tb)
    left, right = tb.rows[0].cells
    p = left.paragraphs[0]
    if org:
        r = p.add_run(org)
        _set_font(r, t["heading"])
        r.font.size = Pt(16)
        r.font.color.rgb = _rgb(t["primary"])
        r.bold = t["heading"] != "Cambria"
    for ln in lines:
        q = left.add_paragraph(style=_style(doc, "Small"))
        q.add_run(ln)
    rp = right.paragraphs[0]
    rp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    if logo:
        rp.add_run().add_picture(logo, height=Cm(1.6))
    left.width, right.width = Cm(12), width - Cm(12)
    sep = h.add_paragraph()
    _rule(sep, t["primary"], size=12)
    sep.paragraph_format.space_after = Pt(0)
    first = h.paragraphs[0]
    if not first.text and first._p is not sep._p:
        first._p.getparent().remove(first._p)
    # later pages: small running header with the organisation
    if org:
        hp = section.header.paragraphs[0]
        hp.style = _style(doc, "Header")
        hp.text = org
        hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT


def _signature_block(doc, meta, t):
    signoff = meta.get("signoff") or meta.get("sign_off") or "Kind regards"
    p = doc.add_paragraph(str(signoff) + ("" if str(signoff).endswith(",") else ","), style="Normal")
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.keep_with_next = True
    for _ in range(2):
        q = doc.add_paragraph(style=_style(doc, "Normal"))
        q.paragraph_format.keep_with_next = True
    name = meta.get("signature") or meta.get("author") or ""
    if name:
        r = doc.add_paragraph(style=_style(doc, "Normal")).add_run(str(name))
        r.bold = True
    if meta.get("role"):
        doc.add_paragraph(str(meta["role"]), style="Small")


def _col_widths(table, widths):
    table.autofit = False
    grid = table._tbl.tblGrid
    for gc, w in zip(grid.findall(qn("w:gridCol")), widths):
        gc.set(qn("w:w"), str(int(w.twips if hasattr(w, "twips") else w)))
    for row in table.rows:
        for cell, w in zip(row.cells, widths):
            cell.width = w


def _reply_slip(doc, slip, t):
    if slip is True:
        slip = {}
    cut = doc.add_paragraph(style=_style(doc, "Small"))
    cut.paragraph_format.space_before = Pt(16)
    cut.paragraph_format.space_after = Pt(8)
    cut.paragraph_format.keep_with_next = True
    cut.add_run("\u2702")
    _border(cut._p.get_or_add_pPr(), "bottom", "9AA3AE", size=6, space=2, val="dashed")
    hp = doc.add_paragraph(style=_style(doc, "Heading 3"))
    hp.add_run(str(slip.get("title") or "Reply slip"))
    hp.paragraph_format.keep_with_next = True
    for line in _lines(slip.get("text")):
        q = doc.add_paragraph(line, style=_style(doc, "Normal"))
        q.paragraph_format.keep_with_next = True
    for opt in _lines(slip.get("options")):
        q = doc.add_paragraph("\u2610  " + opt, style=_style(doc, "Normal"))
        q.paragraph_format.keep_with_next = True
    if slip.get("return_by"):
        q = doc.add_paragraph(style=_style(doc, "Small"))
        q.add_run(f"Please return by {slip['return_by']}.")
        q.paragraph_format.keep_with_next = True
    fields = slip.get("fields") or ["Name", "Signature", "Date"]
    tb = doc.add_table(rows=len(fields), cols=2)
    _no_borders(tb)
    _col_widths(tb, [Cm(4.2), Cm(11.8)])
    for i, f in enumerate(fields):
        a, b = tb.rows[i].cells
        a.paragraphs[0].add_run(str(f) + ":")
        a.paragraphs[0].paragraph_format.space_before = Pt(8)
        a.paragraphs[0].paragraph_format.keep_with_next = True
        _border(b._tc.get_or_add_tcPr(), "bottom", "9AA3AE", size=4, space=0, tag="w:tcBorders")
        trpr = tb.rows[i]._tr.get_or_add_trPr()
        trpr.append(OxmlElement("w:cantSplit"))
    return tb._tbl


def _details_table(ins, rows, t, label_width=Cm(3.6)):
    tb = ins.table(len(rows), 2)
    _table_full_width(tb)
    _col_widths(tb, [label_width, Cm(12.6)])
    _table_borders(tb, color="D9DDE3", size=4)
    for i, (k, v) in enumerate(rows):
        a, b = tb.rows[i].cells
        a.width, b.width = label_width, Cm(12.5)
        _shade(a._tc.get_or_add_tcPr(), t["light"])
        _cell_margins(a)
        _cell_margins(b)
        ra = a.paragraphs[0].add_run(str(k))
        ra.bold = True
        ra.font.color.rgb = _rgb(t["primary"])
        b.paragraphs[0].add_run(", ".join(_lines(v)) if isinstance(v, (list, tuple)) else str(v))
        for c in (a, b):
            c.paragraphs[0].paragraph_format.space_after = Pt(1)
    return tb._tbl


def _title_block(ins, meta, t, kind):
    ins.para(meta.get("title", ""), style="Title")
    if meta.get("subtitle"):
        ins.para(meta["subtitle"], style="Subtitle")
    bits = [str(x) for x in (meta.get("author"), meta.get("organisation") or meta.get("organization"),
                             meta.get("date") or _today()) if x]
    p = ins.para(" \u00b7 ".join(bits), style="Meta")
    _rule(p, t["primary"], size=18)
    p.paragraph_format.space_after = Pt(14)


# ------------------------------------------------------------------------------------------------------ the types
def _decorate(doc, kind, meta, t, logo):
    sec = doc.sections[0]
    # pandoc doesn't carry page settings over from the reference document: always set A4 here
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.header_distance, sec.footer_distance = Cm(1.0), Cm(1.0)
    m = Cm(MARGIN_CM.get(kind, 2.3))
    for attr in ("left_margin", "right_margin"):
        setattr(sec, attr, m)
    sec.top_margin, sec.bottom_margin = Cm(2.0), Cm(2.0)
    ins = _Inserter(doc)
    skip = []
    title = meta.get("title", "")
    org = meta.get("organisation") or meta.get("organization") or t.get("brand_name") or ""

    if kind == "letter":
        _letterhead(doc, sec, meta, t, logo)
        ins.para(meta.get("date") or _today(), style="Normal", after=12)
        for i, ln in enumerate(_lines(meta.get("to"))):
            ins.para(ln, style="Normal", after=0 if i < len(_lines(meta.get("to"))) - 1 else 12)
        if meta.get("reference"):
            ins.para(f"Our reference: {meta['reference']}", style="Small", after=10)
        ins.para(str(meta.get("dear") or "Dear Sir or Madam") + ("" if str(meta.get("dear", "")).endswith(",") else ","),
                 style="Normal", after=8)
        if meta.get("subject") or title:
            ins.para(str(meta.get("subject") or title).upper(), style="Normal", bold=True, color=t["primary"], after=10)
        _signature_block(doc, meta, t)
        if meta.get("reply_slip"):
            skip.append(_reply_slip(doc, meta["reply_slip"], t))
        _page_footer(sec, org, t, page_numbers=True)
        # first page footer: contact line only
        fp = sec.first_page_footer.paragraphs[0]
        fp.style = _style(doc, "Footer")
        fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        fp.text = " \u00b7 ".join(_lines(meta.get("footer"))) if meta.get("footer") else ""

    elif kind in ("report", "proposal"):
        if meta.get("cover"):
            for _ in range(6):
                ins.para("", style="Normal")
            if logo:
                ins.para("", style="Normal").add_run().add_picture(logo, height=Cm(2.2))
            ins.para(title, style="Title").runs[0].font.size = Pt(34)
            if meta.get("subtitle"):
                ins.para(meta["subtitle"], style="Subtitle").runs[0].font.size = Pt(16)
            bits = [str(x) for x in (meta.get("author"), org, meta.get("date") or _today()) if x]
            p = ins.para(" \u00b7 ".join(bits), style="Meta", before=18)
            _rule(p, t["primary"], size=24)
            brk = ins.para("", style="Normal")
            brk.add_run().add_break(WD_BREAK.PAGE)
        else:
            _title_block(ins, meta, t, kind)
        if meta.get("summary"):
            ins.para("Summary" if kind == "report" else "At a glance", style="Heading 3", color=t["primary"])
            for ln in _lines(meta["summary"]):
                ins.para(ln, style="Summary Box")
            ins.para("", style="Normal", after=4)
        _page_footer(sec, org or meta.get("author", ""), t)
        _running_header(sec, title, t)
        if not meta.get("cover"):
            _first_page_logo(sec, logo)

    elif kind == "minutes":
        ins.para(title or f"Minutes: {meta.get('meeting', 'meeting')}", style="Title")
        if meta.get("subtitle") or meta.get("meeting"):
            ins.para(meta.get("subtitle") or meta.get("meeting"), style="Subtitle")
        rows = [(k, meta[f]) for k, f in (("Date", "date"), ("Time", "time"), ("Venue", "venue"), ("Chair", "chair"),
                                          ("Minutes by", "minutes_by"), ("Present", "present"),
                                          ("Apologies", "apologies")) if meta.get(f)]
        if not meta.get("date"):
            rows.insert(0, ("Date", _today()))
        if rows:
            skip.append(_details_table(ins, rows, t))
            ins.para("", style="Normal", after=6)
        if meta.get("next_meeting"):
            p = doc.add_paragraph(style=_style(doc, "Callout"))
            r = p.add_run("Next meeting: ")
            r.bold = True
            p.add_run(str(meta["next_meeting"]))
        _page_footer(sec, org, t)
        _running_header(sec, title or "Minutes", t)
        _first_page_logo(sec, logo)

    elif kind == "worksheet":
        tb = ins.table(1, 3)
        _no_borders(tb)
        for cell, label in zip(tb.rows[0].cells, meta.get("fields") or ["Name", "Class", "Date"]):
            cell.paragraphs[0].add_run(f"{label}: ")
            _border(cell._tc.get_or_add_tcPr(), "bottom", "9AA3AE", size=4, space=0, tag="w:tcBorders")
        skip.append(tb._tbl)
        ins.para("", style="Normal", after=6)
        tp = ins.para(title, style="Title")
        tp.runs[0].font.size = Pt(22)
        tp.alignment = WD_ALIGN_PARAGRAPH.CENTER
        if meta.get("subtitle"):
            ins.para(meta["subtitle"], style="Subtitle").alignment = WD_ALIGN_PARAGRAPH.CENTER
        if meta.get("instructions"):
            for ln in _lines(meta["instructions"]):
                ins.para(ln, style="Callout")
            ins.para("", style="Normal", after=4)
        _page_footer(sec, org or meta.get("subtitle", ""), t)

    elif kind == "notice":
        tb = ins.table(1, 1)
        _no_borders(tb)
        cell = tb.rows[0].cells[0]
        _shade(cell._tc.get_or_add_tcPr(), t["primary"])
        _cell_margins(cell, top=300, bottom=300, left=300, right=300)
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(title)
        _set_font(r, t["heading"])
        r.font.size = Pt(30)
        r.bold = True
        r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        if meta.get("subtitle"):
            q = cell.add_paragraph()
            q.alignment = WD_ALIGN_PARAGRAPH.CENTER
            rr = q.add_run(str(meta["subtitle"]))
            rr.font.size = Pt(14)
            rr.font.color.rgb = _rgb(_tint(t["primary"], 0.8))
        skip.append(tb._tbl)
        ins.para("", style="Normal", after=8)
        details = meta.get("details") or {}
        if isinstance(details, dict) and details:
            skip.append(_details_table(ins, list(details.items()), t))
            ins.para("", style="Normal", after=8)
        for tbl in doc.tables:     # a notice is read from a distance: bigger details and body text
            if tbl._tbl in skip:
                for row in tbl.rows:
                    for cell in row.cells:
                        for par in cell.paragraphs:
                            for r in par.runs:
                                if r.font.size is None or r.font.size < Pt(12):
                                    r.font.size = Pt(12)
        for p in doc.paragraphs:
            if p.style.name in ("Body Text", "First Paragraph", "Compact", "Callout"):
                for r in p.runs:
                    r.font.size = Pt(13)
        _page_footer(sec, " \u00b7 ".join(_lines(meta.get("footer"))) if meta.get("footer") else org, t,
                     page_numbers=False)
    return skip


# -------------------------------------------------------------------------------------------------------- build
def build(src, out=None, pdf=False, theme=None, brand=None, kind=None, quiet=False):
    src = Path(src).expanduser().resolve()
    meta, body = split_front_matter(src.read_text(encoding="utf-8"))
    kind = (kind or meta.get("type") or "report").lower()
    if kind not in TYPES:
        raise SystemExit(f"unknown type {kind!r}: one of {', '.join(TYPES)}")
    brand = brand or meta.get("brand")
    theme = (theme or meta.get("theme") or DEFAULT_THEME[kind]).lower()
    if theme not in THEMES:
        raise SystemExit(f"unknown theme {theme!r}: one of {', '.join(THEMES)}")
    t, logo = _palette(theme, brand)
    ref = _reference_for(t)
    out = Path(out).expanduser().resolve() if out else src.with_suffix(".docx")
    with tempfile.TemporaryDirectory() as tmp:
        md = Path(tmp) / "body.md"
        md.write_text(_preprocess(body), encoding="utf-8")
        res = subprocess.run(["pandoc", str(md), "-f",
                              "markdown+pipe_tables+grid_tables+task_lists+fenced_divs+raw_attribute+smart",
                              "-t", "docx", "--reference-doc", str(ref), "--resource-path", str(src.parent),
                              "-o", str(Path(tmp) / "body.docx")], capture_output=True, text=True)
        if res.returncode:
            raise SystemExit("pandoc: " + res.stderr.strip())
        doc = Document(str(Path(tmp) / "body.docx"))
    skip = _decorate(doc, kind, meta, t, logo)
    _style_tables(doc, t, skip={s for s in skip})
    _tick_boxes(doc)
    _fit_images(doc)
    cp = doc.core_properties
    cp.title = str(meta.get("title") or "")
    cp.author = str(meta.get("author") or meta.get("signature") or "")
    doc.save(str(out))
    made = [out]
    if pdf:
        made.append(to_pdf(out))
    if not quiet:
        for f in made:
            print(f)
    return made


def to_pdf(docx_path):
    docx_path = Path(docx_path)
    # a private LibreOffice profile per conversion: two chats converting at once must not trip over one profile lock
    with tempfile.TemporaryDirectory(prefix="officekit-lo-") as prof:
        res = subprocess.run(["soffice", f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to", "pdf",
                              "--outdir", str(docx_path.parent), str(docx_path)],
                             capture_output=True, text=True, timeout=180)
    pdf = docx_path.with_suffix(".pdf")
    if not pdf.exists():
        raise SystemExit("PDF conversion failed: " + (res.stderr or res.stdout).strip()[-400:])
    return pdf


EXAMPLES = {
    "letter": """---
type: letter
# design: the neutral default. Only if the user chose one: brand: "Kit name" (or theme: classic/modern/warm/fresh/minimal)
organisation: Bright Futures Primary School
from: [12 Jacaranda Street, Pretoria 0181, 012 345 6789 · office@brightfutures.example]
date: 18 December 2026
to: [The Parents and Guardians, Grade 4 learners]
dear: Dear Parents and Guardians
subject: Grade 4 outing to the Pretoria Zoo
signoff: Kind regards
signature: Mrs A. Nkosi
role: Grade 4 Head of Department
reply_slip:
  title: "Reply slip: Zoo outing"
  text: I give permission for my child to attend the outing on Friday 6 February 2027.
  fields: [Learner's name, Class, Parent's name, Signature, Date]
  return_by: Friday 30 January 2027
---

We are pleased to invite your child to a Grade 4 outing to the **National Zoological Garden** on Friday,
6 February 2027. The outing supports our Life Skills theme on animals and their habitats.

| Item | Details |
|---|---|
| Departure | 08:00 from the school hall |
| Return | about 14:00 |
| Cost | R120 per learner (entrance, bus and a guided tour) |

::: callout
Please send a packed lunch, a water bottle and a hat. Learners wear full school uniform.
:::

Payment and the signed reply slip are due by **Friday 30 January 2027**. If the cost is a concern, please contact
the school office in confidence.
""",
    "report": """---
type: report
title: Term 4 Reading Programme
subtitle: Results and recommendations
author: A. Nkosi
organisation: Bright Futures Primary School
summary: |
  Reading levels rose in every class; Grade 4B gained most (+1.4 levels).
  Two recommendations: extend paired reading to Grade 5 and buy 40 graded readers (R6,800).
---

# Background
Short paragraphs, real headings and tables. Use ::: callout / ::: warning boxes for what must stand out.

# Results

| Class | Learners | Start level | End level | Change |
|---|---|---|---|---|
| 4A | 31 | 2.1 | 3.0 | +0.9 |
| 4B | 29 | 1.8 | 3.2 | +1.4 |

::: warning
Three learners missed more than half the sessions; their results are not included.
:::

# Recommendations
1. Extend paired reading to Grade 5 in Term 1.
2. Buy 40 graded readers (R6,800).
""",
    "proposal": """---
type: proposal
title: School vegetable garden
subtitle: Proposal to the School Governing Body
author: A. Nkosi
organisation: Bright Futures Primary School
summary: |
  A 60 m² garden run by Grade 4-7 learners; R9,450 once-off, R600 a term after that.
  Produce goes to the feeding scheme; lessons link to Natural Sciences.
---

# Why
...

# Plan and timeline

| When | What | Who |
|---|---|---|
| Feb 2027 | Clear and fence the site | Maintenance + parents |
| Mar 2027 | First planting | Grade 5 |

# Budget

| Item | Cost |
|---|---|
| Fencing | R4,800 |
| **Total** | **R9,450** |
""",
    "minutes": """---
type: minutes
title: "Minutes: Grade 4 staff meeting"
organisation: Bright Futures Primary School
date: 18 December 2026
time: 14:00 to 15:10
venue: Staff room
chair: Mrs A. Nkosi
minutes_by: Mr T. Botha
present: [A. Nkosi, T. Botha, L. Mokoena, S. Naidoo]
apologies: [R. van Wyk]
next_meeting: Wednesday 21 January 2027, 14:00, staff room
---

# 1. Welcome and apologies
Mrs Nkosi welcomed everyone. Apologies from Mr van Wyk.

# 2. Term 1 planning
Discussion summary in a few sentences. Decision: **...**

# Actions

| Action | Who | By when |
|---|---|---|
| Book the zoo bus | T. Botha | 16 Jan 2027 |
""",
    "worksheet": """---
type: worksheet
title: Fractions on a number line
subtitle: Grade 4 Mathematics · Worksheet 3
instructions: Answer all questions. Show your working in the space given.
fields: [Name, Class, Date]
---

## Section A: Write the fraction

1. What fraction of the shape is shaded?

[lines: 2]

2. Tick the fractions that are bigger than one half.

- [ ] 1/3
- [ ] 3/4
- [ ] 5/8

## Section B: Problem solving

3. Thabo ate 2/8 of a pizza and Lerato ate 3/8. How much is left?

[lines: 3]
""",
    "notice": """---
type: notice
title: Family Fun Day
subtitle: Saturday 7 March 2027
details:
  When: 09:00 to 14:00
  Where: School sports field
  Tickets: R50 adults, R20 children, under-5s free
  Contact: Mrs Naidoo, 012 345 6789
footer: Bright Futures Primary School · 12 Jacaranda Street, Pretoria
---

Games, food stalls, a jumping castle and the Grade 7 talent show. All proceeds go to the new library.

::: callout
Volunteers wanted for the food stalls: put your name down at the office by 27 February.
:::
""",
}


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(prog="officekit doc", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="Markdown (+ front matter) -> designed .docx (and --pdf)")
    b.add_argument("src")
    b.add_argument("--out")
    b.add_argument("--pdf", action="store_true", help="also make a PDF of the same document")
    b.add_argument("--theme", choices=sorted(THEMES))
    b.add_argument("--brand", help="a brand kit name (officekit brand list)")
    b.add_argument("--type", dest="kind", choices=sorted(TYPES))
    b.add_argument("--no-check", action="store_true")
    e = sub.add_parser("example", help="print starter Markdown for a type")
    e.add_argument("kind", choices=sorted(TYPES))
    sub.add_parser("themes", help="list the themes")
    sub.add_parser("types", help="list the document types")
    a = ap.parse_args(argv)
    if a.cmd == "themes":
        for k, v in THEMES.items():
            print(f"{k:8} {v['label']}")
    elif a.cmd == "types":
        for k, v in TYPES.items():
            print(f"{k:10} {v}  (default theme: {DEFAULT_THEME[k]})")
    elif a.cmd == "example":
        sys.stdout.write(EXAMPLES[a.kind])
    elif a.cmd == "build":
        made = build(a.src, a.out, a.pdf, a.theme, a.brand, a.kind)
        if not a.no_check:
            from officekit.check import check
            errors = 0
            for f in made:
                results = check(str(f))
                bad = [m for lvl, m in results if lvl in ("ERROR", "WARN")]
                print(f"check {f.name}: {'OK' if not bad else ''}")
                for lvl, m in results:
                    if lvl in ("ERROR", "WARN"):
                        print(f"  {lvl:5} {m}")
                errors += sum(1 for lvl, _ in results if lvl == "ERROR")
            sys.exit(1 if errors else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
