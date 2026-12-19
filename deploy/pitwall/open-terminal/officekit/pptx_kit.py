"""Decks that open cleanly in PowerPoint, Keynote and Google Slides.

python-pptx's built-in template is 4:3; switching a deck to 16:9 leaves every layout's boxes in their 4:3 places,
and any placeholder left empty shows "Click to add text" in PowerPoint. This module fixes both:

    from officekit.pptx_kit import new_deck, add_slide, save
    deck = new_deck()                                  # 16:9 template, layouts scaled to fit
    deck = new_deck(brand="Office")                    # a brand kit: its own template, or its colours/fonts/logo
    s = add_slide(deck, "Title Slide", "Q1 plans", "Team meeting, 12 January")
    s = add_slide(deck, "Title Only", "Agenda")        # real title placeholder; add your own shapes below it
    s = add_slide(deck, "Title and Content", "Goals", ["First", "Second"])   # body placeholder filled
    save(deck, "/home/.../deck.pptx")                  # removes every placeholder still empty, then saves

Layouts: Title Slide, Title and Content, Section Header, Two Content, Comparison, Title Only, Blank,
Content with Caption, Picture with Caption. Content area under a "Title Only" title: left 0.6 in, top 1.6 in,
width 12.1 in, height 5.4 in (slide is 13.333 x 7.5 in).
"""
import os
import sys

from pptx import Presentation
from pptx.util import Emu, Inches

TEMPLATE = "/usr/local/share/officekit/blank-16x9.pptx"
W169, H169 = Emu(12192000), Emu(6858000)       # 13.333 x 7.5 in
CONTENT = {"left": Inches(0.6), "top": Inches(1.6), "width": Inches(12.1), "height": Inches(5.4)}


def make_template(path=TEMPLATE):
    """Build the 16:9 template once (image build): scale every master and layout shape horizontally."""
    prs = Presentation()
    fx = W169 / prs.slide_width
    prs.slide_width, prs.slide_height = W169, H169
    # Layouts first: a layout placeholder without its own position inherits the master's, so scaling the master
    # first would scale those twice. Each shape ends up with its own (scaled once) position.
    for shapes in [layout.shapes for layout in prs.slide_layouts] + [prs.slide_master.shapes]:
        for sh in shapes:
            if sh.left is not None and sh.width is not None:
                # Read all four (possibly inherited) values first: setting only left/width on an inheriting
                # placeholder creates a position with top = 0 and height = 0.
                left, top, width, height = sh.left, sh.top, sh.width, sh.height
                sh.left, sh.top = Emu(int(left * fx)), Emu(top)
                sh.width, sh.height = Emu(int(width * fx)), Emu(height)
    # Slide titles left-aligned (modern decks, and it lines up with content and accent shapes); the title slide's
    # centred title is left as it is.
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main",
          "p": "http://schemas.openxmlformats.org/presentationml/2006/main"}
    for lvl in prs.slide_master._element.findall("./p:txStyles/p:titleStyle/a:lvl1pPr", ns):
        lvl.set("algn", "l")
    _title_slide_design(prs, ns)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    prs.save(path)
    return path


def _title_slide_design(prs, ns):
    """Title slide: subtitle left-aligned under the (left-aligned) title, and a short accent rule between them in the
    theme's accent colour, so it follows the Neutral design or whichever brand kit is applied."""
    from lxml import etree
    from pptx.enum.shapes import PP_PLACEHOLDER
    layout = prs.slide_layouts[0]
    title = sub = None
    for ph in layout.placeholders:
        kind = ph.placeholder_format.type
        if kind in (PP_PLACEHOLDER.CENTER_TITLE, PP_PLACEHOLDER.TITLE):
            title = ph
        elif kind == PP_PLACEHOLDER.SUBTITLE:
            sub = ph
    if sub is not None:
        for lvl in sub._element.findall(".//a:lstStyle/a:lvl1pPr", ns):
            lvl.set("algn", "l")
        if title is not None:
            sub.left, sub.width = title.left, title.width
    if title is None:
        return
    top = title.top + title.height + Emu(Inches(0.12))
    left = title.left + Emu(Inches(0.1))
    sp = etree.fromstring(
        '<p:sp xmlns:p="{p}" xmlns:a="{a}"><p:nvSpPr><p:cNvPr id="90" name="Accent rule"/><p:cNvSpPr/><p:nvPr/>'
        '</p:nvSpPr><p:spPr><a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:schemeClr val="accent3"/></a:solidFill>'
        '<a:ln><a:noFill/></a:ln></p:spPr></p:sp>'.format(p=ns["p"], a=ns["a"], x=int(left), y=int(top),
                                                         w=int(Inches(1.4)), h=int(Inches(0.06))))
    layout.shapes._spTree.append(sp)


def new_deck(brand=None):
    """A new deck in the neutral design pack, or brand="Name" (a kit the user chose): the kit's own PowerPoint template if it has one (its masters, layouts and
    fonts; its example slides removed), else the 16:9 base with the kit's colours, fonts and logo applied."""
    from officekit import brand as B
    if not B.is_neutral(brand):
        data = B.load(brand)
        tpl = (data.get("templates") or {}).get("pptx")
        if tpl:
            prs = Presentation(B.path(data, tpl))
            _drop_slides(prs)
            return prs
        prs = Presentation(TEMPLATE if os.path.exists(TEMPLATE) else make_template("/tmp/officekit-16x9.pptx"))
        _apply_brand(prs, data)
        return prs
    prs = Presentation(TEMPLATE if os.path.exists(TEMPLATE) else make_template("/tmp/officekit-16x9.pptx"))
    _apply_brand(prs, B.load(None))      # the neutral design pack: colours and fonts, no logo
    return prs


def _drop_slides(prs):
    ids = prs.slides._sldIdLst
    for sld in list(ids):
        prs.part.drop_rel(sld.rId)
        ids.remove(sld)


def _apply_brand(prs, data):
    """Theme colours + fonts into the deck's theme, slide titles in the primary colour, logo on the master."""
    from lxml import etree
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from officekit import brand as B
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    theme = prs.slide_master.part.part_related_by(RT.THEME)
    root = etree.fromstring(theme.blob)
    c, f = data.get("colors") or {}, data.get("fonts") or {}
    mapping = {"dk1": c.get("text"), "lt1": c.get("background"), "dk2": c.get("primary"), "accent1": c.get("primary"),
               "accent2": c.get("secondary"), "accent3": c.get("accent"), "accent4": c.get("muted")}
    for tag, val in mapping.items():
        el = root.find(f".//{{{a}}}clrScheme/{{{a}}}{tag}")
        if val and el is not None:
            for child in list(el):
                el.remove(child)
            etree.SubElement(el, f"{{{a}}}srgbClr", val=val.lstrip("#").upper())
    for kind, key in (("majorFont", "heading"), ("minorFont", "body")):
        latin = root.find(f".//{{{a}}}{kind}/{{{a}}}latin")
        if latin is not None and f.get(key):
            latin.set("typeface", f[key])
    theme._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)
    p_ns = "http://schemas.openxmlformats.org/presentationml/2006/main"
    for clr in prs.slide_master._element.findall(f"./{{{p_ns}}}txStyles/{{{p_ns}}}titleStyle//{{{a}}}schemeClr"):
        clr.set("val", "tx2")      # titles in the primary colour (dk2)
    logo = (data.get("logos") or {}).get("primary")
    if logo and logo.lower().endswith((".png", ".jpg", ".jpeg", ".gif")):
        from PIL import Image
        lp = B.path(data, logo)
        h = Inches(0.45)
        with Image.open(lp) as im:
            w = min(int(h * im.width / im.height), Inches(2.2))
        add_master_picture(prs, lp, prs.slide_width - w - Inches(0.35), prs.slide_height - h - Inches(0.25), w, h)


def add_master_picture(prs, image_path, left, top, width, height):
    """Put a picture (e.g. a logo) on the slide master, so it shows on every slide. python-pptx has no public call
    for this; the master's own image relationship + picture element does exactly what add_picture does on slides."""
    master = prs.slide_master
    _, rId = master.part.get_or_add_image_part(image_path)
    shapes = master.shapes
    return shapes._spTree.add_pic(shapes._next_shape_id, "Logo", "logo", rId, left, top, width, height)


def layout(deck, name):
    for lay in deck.slide_layouts:
        if lay.name.lower() == name.lower():
            return lay
    raise KeyError(f"no layout {name!r}; have: {[lay.name for lay in deck.slide_layouts]}")


def add_slide(deck, layout_name="Title Only", title=None, body=None):
    """Add a slide by layout name. title fills the title placeholder; body (str or list of str) fills the first
    body/content placeholder. Anything you don't fill is removed by save()."""
    slide = deck.slides.add_slide(layout(deck, layout_name))
    if title is not None and slide.shapes.title is not None:
        slide.shapes.title.text = title
    if body is not None:
        target = next((ph for ph in slide.placeholders
                       if ph.placeholder_format.idx != 0 and ph.has_text_frame and ph != slide.shapes.title), None)
        if target is None:
            raise ValueError(f"layout {layout_name!r} has no body placeholder; use 'Title and Content'")
        items = [body] if isinstance(body, str) else list(body)
        tf = target.text_frame
        tf.text = items[0] if items else ""
        for item in items[1:]:
            tf.add_paragraph().text = item
    return slide


def remove_empty_placeholders(deck):
    removed = 0
    for slide in deck.slides:
        for ph in list(slide.placeholders):
            empty_text = ph.has_text_frame and not ph.text_frame.text.strip()
            if empty_text:
                ph._element.getparent().remove(ph._element)
                removed += 1
    return removed


def save(deck, path):
    removed = remove_empty_placeholders(deck)
    deck.save(path)
    return removed


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--make-template":
        print(make_template(sys.argv[2]))
