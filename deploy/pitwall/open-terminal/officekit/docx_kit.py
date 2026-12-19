"""Word documents that start right: A4, 2.5 cm margins, and a brand kit's look when asked.

    from officekit.docx_kit import new_document, style_table
    doc = new_document()                   # A4, the neutral design
    doc = new_document(brand="Office")     # the kit's own Word template (letterhead, styles), body cleared;
                                           # or A4 with the kit's fonts, heading colours and logo in the header
    t = doc.add_table(rows=1, cols=3); style_table(t, brand="Office")   # header row in the primary colour
"""
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor


def _rgb(h):
    return RGBColor.from_string(h.lstrip("#").upper())


def new_document(brand=None):
    """brand=None (or "neutral"): the built-in neutral design; brand="Name": a kit the user chose for this file."""
    from officekit import brand as B
    data = B.load(brand)
    if not B.is_neutral(brand):
        tpl = (data.get("templates") or {}).get("docx")
        if tpl:
            doc = Document(B.path(data, tpl))
            body = doc.element.body
            for child in list(body):
                if child.tag != qn("w:sectPr"):
                    body.remove(child)
            return doc
    doc = Document()
    s = doc.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    for m in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
        setattr(s, m, Cm(2.5))
    normal = doc.styles["Normal"]
    normal.font.size = Pt(11)
    _style(doc, data)
    return doc


def _style(doc, data):
    from officekit import brand as B
    c, f = data.get("colors") or {}, data.get("fonts") or {}
    normal = doc.styles["Normal"]
    if f.get("body"):
        normal.font.name = f["body"]
        normal.element.rPr.rFonts.set(qn("w:eastAsia"), f["body"])
    if c.get("text"):
        normal.font.color.rgb = _rgb(c["text"])
    for name in ("Title", "Heading 1", "Heading 2", "Heading 3"):
        st = doc.styles[name]
        if f.get("heading"):
            st.font.name = f["heading"]
            st.element.rPr.rFonts.set(qn("w:eastAsia"), f["heading"])
        col = c.get("primary") if name != "Heading 3" else (c.get("secondary") or c.get("primary"))
        if col:
            st.font.color.rgb = _rgb(col)
    logo = (data.get("logos") or {}).get("primary")
    if logo and logo.lower().endswith((".png", ".jpg", ".jpeg", ".gif")):
        p = doc.sections[0].header.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        p.add_run().add_picture(B.path(data, logo), height=Cm(1.3))
        if c.get("primary"):    # a thin rule in the primary colour under the letterhead
            ppr = p._p.get_or_add_pPr()
            bdr = OxmlElement("w:pBdr")
            bottom = OxmlElement("w:bottom")
            for k, v in (("w:val", "single"), ("w:sz", "12"), ("w:space", "6"), ("w:color", c["primary"].lstrip("#"))):
                bottom.set(qn(k), v)
            bdr.append(bottom)
            ppr.append(bdr)


def style_table(table, brand=None, header_hex=None):
    """Header row filled (brand primary, or header_hex), white bold text; 'Table Grid' borders."""
    color = header_hex
    if not color:
        from officekit import brand as B
        color = (B.load(brand).get("colors") or {}).get("primary")   # brand=None: the neutral pack
    color = (color or "#26394D").lstrip("#")
    try:
        table.style = "Table Grid"
    except Exception:  # noqa: BLE001 - a user template may not have it
        pass
    for cell in table.rows[0].cells:
        tcpr = cell._tc.get_or_add_tcPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), color)
        tcpr.append(shd)
        for par in cell.paragraphs:
            for run in par.runs:
                run.font.bold = True
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
