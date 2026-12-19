"""Build the hard OCR test PDF (run inside the Workspace container: python-docx, LibreOffice, poppler, Pillow).

    python3 make_hard_pdf.py OUTDIR

Writes OUTDIR/"Estate Coetzee - documents for OCR test.pdf" and OUTDIR/truth.json (the true text per page). All names,
ID numbers, amounts and addresses are invented. Four pages, each hard in a different way:
  1. digital cover letter with a real text layer (must come through exactly, no OCR)
  2. scanned asset table, 300 dpi, slightly skewed (table reading order, amounts with spaces and commas)
  3. Afrikaans notice scanned upside down (orientation, accents: ná, sê, lê, beëindiging, Brönn)
  4. poor photocopy, 200 dpi, low contrast, speckles, uneven light, a stamp over the text, a signature scribble
"""
import io, json, random, subprocess, sys
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/hardpdf"); OUT.mkdir(parents=True, exist_ok=True)
W = OUT / "work"; W.mkdir(exist_ok=True)
NAME = "Estate Coetzee - documents for OCR test.pdf"
random.seed(7)

P1 = [
    ("h", "MARULA ESTATES (PTY) LTD"),
    ("s", "Deceased estates · Trusts · Wills   |   Reg. no. 2019/123456/07   |   Tel. 011 555 0192"),
    ("", "12 October 2026"),
    ("", "Our ref: MC/0451/26          Master's ref: 004567/2026 (Johannesburg)"),
    ("", "Mrs A. M. Lombard\n18 Protea Close\nRandpark Ridge\n2169"),
    ("", "Dear Mrs Lombard"),
    ("b", "ESTATE LATE MARIA MAGDALENA COETZEE (ID 4807150082087)"),
    ("", "We confirm that the Master of the High Court, Johannesburg, issued letters of executorship to our Mr J. H. "
         "Pretorius on 9 October 2026. Enclosed please find the inventory of assets, the notice to creditors and "
         "debtors as it will be published, and the executor's acceptance of trust."),
    ("", "As one of the three heirs you are entitled to one third of the residue. Before the liquidation and "
         "distribution account can be drawn, we need a certified copy of your identity document and a bank "
         "confirmation letter not older than three months."),
    ("", "Please note that the estate's cheque account at FNB (62012345678) has been frozen; household accounts in "
         "the late Mrs Coetzee's name must be paid from the estate late account, number 63098765432."),
    ("", "Yours faithfully"),
    ("", "Elmarie Fourie\nEstate Administrator, for Marula Estates (Pty) Ltd"),
]
TABLE = [
    ("No.", "Description", "Value (R)"),
    ("1", "Erf 5521, Parkhurst, Title Deed T12345/2004", "2 850 000,00"),
    ("2", "FNB cheque account 62012345678", "143 287,61"),
    ("3", "Old Mutual unit trusts (policy UT-55190)", "412 905,33"),
    ("4", "Toyota Fortuner 2.8 GD-6 (2019), reg. FKZ 551 GP", "365 000,00"),
    ("5", "Household contents (per appraiser's list)", "48 500,00"),
    ("6", "Krugerrands (4 × 1 oz)", "172 640,00"),
    ("7", "Loan account: Coetzee Family Trust (IT 1234/2011)", "95 000,00"),
    ("8", "SARS refund, 2026 tax year", "6 812,44"),
    ("", "Total", "4 094 145,38"),
]
P2 = [
    ("b", "INVENTORY OF ASSETS"),
    ("", "Estate late Maria Magdalena Coetzee, ID 4807150082087, Master's ref. 004567/2026"),
    ("table", TABLE),
    ("", "Values as at the date of death, 3 September 2026. The immovable property was valued by a sworn appraiser "
         "(J. P. de Wet, appraiser no. 2231) on 21 September 2026."),
]
P3 = [
    ("b", "KENNISGEWING AAN SKULDEISERS EN SKULDENAARS"),
    ("", "(Artikel 29 van die Boedelwet, 1965)"),
    ("", "Boedel wyle Maria Magdalena Coetzee, identiteitsnommer 4807150082087, oorlede op 3 September 2026, wie se "
         "laaste adres Jan Smutslaan 112, Parkhurst, Johannesburg was."),
    ("", "Alle persone wat vorderings teen die boedel het, word versoek om dit binne 30 dae ná publikasie hiervan by "
         "die eksekuteur in te dien. Die eksekuteur sê dat eise wat ná die sperdatum ontvang word, nie oorweeg sal "
         "word nie. Skuldenaars moet hul skulde onverwyld betaal."),
    ("", "Die boedel se rekening sal daarna ter insae lê by die kantoor van die Meester van die Hooggeregshof, "
         "Johannesburg. Ons is reeds besig met die beëindiging van die beredding; die erfgename se aandele word in "
         "die volgende fase verdeel."),
    ("", "Navrae: mev. A. Brönn, tel. 011 555 0192, e-pos boedels@marula.example"),
    ("", "J. H. Pretorius, eksekuteur, p/a Marula Estates (Edms) Bpk, Posbus 4417, Parkhurst, 2120."),
]
P4 = [
    ("b", "ACCEPTANCE OF TRUST AS EXECUTOR"),
    ("", "Estate late Maria Magdalena Coetzee, ID 4807150082087. Master's reference 004567/2026."),
    ("", "I, the undersigned, Johannes Hendrik Pretorius, identity number 7206115123081, of Marula Estates (Pty) "
         "Ltd, 31 Seventh Street, Parkhurst, hereby accept the trust as executor of the estate of the late Maria "
         "Magdalena Coetzee and undertake to administer it faithfully and according to law."),
    ("", "I declare that I am not disqualified from acting as executor and that the information I have given to the "
         "Master is true and correct. My domicilium citandi et executandi is the address above."),
    ("", "Signed at Johannesburg on 12 October 2026."),
    ("sig", "Signature: ______________________________"),
    ("", "Sworn to and signed before me at Johannesburg on 12 October 2026, the deponent having acknowledged that he "
         "knows and understands the contents of this declaration."),
    ("small", "Marula Estates (Pty) Ltd · Reg. no. 2019/123456/07 · Directors: E. Fourie, J. H. Pretorius · Page 4 of 4"),
]
PAGES = [P1, P2, P3, P4]


def build_docx(path):
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Pt, Cm
    d = Document()
    sec = d.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.3)
    st = d.styles["Normal"]; st.font.name = "Liberation Serif"; st.font.size = Pt(11)
    for i, page in enumerate(PAGES):
        if i:
            d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
        for kind, text in page:
            if kind == "table":
                t = d.add_table(rows=0, cols=3); t.style = "Table Grid"; t.alignment = WD_TABLE_ALIGNMENT.CENTER
                t.autofit = False
                for r, row in enumerate(text):
                    cells = t.add_row().cells
                    for c, val in enumerate(row):
                        p = cells[c].paragraphs[0]; run = p.add_run(val); run.font.size = Pt(10.5)
                        run.bold = r == 0 or row[1] == "Total"
                        if c == 2:
                            p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                for i, w in enumerate((Cm(1.2), Cm(11.0), Cm(3.6))):
                    t.columns[i].width = w
                    for cell in t.columns[i].cells:
                        cell.width = w
                continue
            p = d.add_paragraph()
            for li, line in enumerate(text.split("\n")):
                if li:
                    p.add_run().add_break()
                run = p.add_run(line)
                if kind == "h":
                    run.bold = True; run.font.size = Pt(18); run.font.name = "Liberation Sans"
                elif kind == "s":
                    run.font.size = Pt(8.5); run.font.name = "Liberation Sans"
                elif kind == "b":
                    run.bold = True
                elif kind == "small":
                    run.font.size = Pt(7.5)
    d.save(path)


def truth_text(page):
    out = []
    for kind, text in page:
        if kind == "table":
            out += [" ".join(c for c in row if c) for row in text]
        else:
            out.append(text.replace("\n", " "))
    return out


def degrade(im, rot, blur, contrast, noise, jpeg, light=0.0, speckle=0):
    im = im.convert("L").rotate(rot, resample=Image.BICUBIC, expand=True, fillcolor=255)
    if light:                                   # light falls off towards the bottom right, as under a desk lamp
        v = Image.linear_gradient("L").resize(im.size)
        h = Image.linear_gradient("L").rotate(90).resize(im.size)
        im = ImageChops.multiply(im, ImageChops.add(v, h, scale=2.0).point(lambda p: 255 - int(p * light)))
    if blur:
        im = im.filter(ImageFilter.GaussianBlur(blur))
    if contrast != 1:
        im = ImageEnhance.Contrast(im).enhance(contrast)
    if noise:
        im = ImageChops.add(im, Image.effect_noise(im.size, noise), scale=1.0, offset=-128)
    if speckle:
        dr = ImageDraw.Draw(im)
        for _ in range(speckle):
            x, y, r = random.randrange(im.width), random.randrange(im.height), random.choice((1, 1, 2, 3))
            dr.ellipse((x, y, x + r, y + r), fill=random.choice((40, 70, 110)))
    buf = io.BytesIO(); im.save(buf, "JPEG", quality=jpeg)
    return Image.open(io.BytesIO(buf.getvalue())).convert("L")


def word_boxes(pdf, page):
    """[(word, xMin, yMin, xMax, yMax)] in points, from the source PDF's text layer."""
    import re
    html = subprocess.run(["pdftotext", "-f", str(page), "-l", str(page), "-bbox", str(pdf), "-"],
                          capture_output=True, text=True).stdout
    return [(m.group(5), *map(float, m.groups()[:4])) for m in
            re.finditer(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">([^<]*)</word>', html)]


def stamp_and_sign(im, dpi, boxes):
    """A rubber stamp over the oath paragraph and a signature scribble on the signature line (page 4)."""
    import math
    s, k = dpi / 300, dpi / 72
    sig = next(b for b in boxes if b[0] == "Signature:")
    sworn = next(b for b in boxes if b[0] == "Sworn")
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", int(34 * s))
    small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", int(26 * s))
    st = Image.new("L", (int(820 * s), int(330 * s)), 0)
    d = ImageDraw.Draw(st)
    d.rounded_rectangle((6, 6, st.width - 6, st.height - 6), radius=int(30 * s), outline=255, width=int(9 * s))
    for y, text, f in ((40, "COMMISSIONER OF OATHS", font), (110, "Ex Officio · Practising Attorney RSA", small),
                       (165, "12 OCT 2026", font), (235, "Parkhurst, Johannesburg", small)):
        w = d.textlength(text, font=f); d.text(((st.width - w) / 2, int(y * s)), text, fill=255, font=f)
    st = st.rotate(9, expand=True, resample=Image.BICUBIC)
    ink = Image.new("L", st.size, 105)                      # stamp ink: mid grey once scanned
    page_text = im.copy()
    x, y = int(im.width * 0.50), int(sworn[2] * k - st.height * 0.30)   # over the right half of the oath paragraph
    im.paste(ink, (x, y), st.point(lambda v: int(v * 0.8)))
    im = ImageChops.darker(im, page_text)                   # ink only darkens: text under the stamp stays visible
    d = ImageDraw.Draw(im)                                  # signature: loops on the signature line, over the rule
    sx, sy = int(sig[3] * k + 30 * s), int(sig[4] * k - 18 * s)
    pts = [(sx + i * 6 * s, sy + 34 * s * math.sin(i / 4.0) - i * 0.5 * s) for i in range(75)]
    d.line(pts, fill=30, width=max(2, int(5 * s)), joint="curve")
    d.line([(sx + 50 * s, sy + 28 * s), (sx + 400 * s, sy - 30 * s)], fill=30, width=max(2, int(4 * s)))
    return im


if __name__ == "__main__":
    build_docx(W / "source.docx")
    subprocess.run(["soffice", f"-env:UserInstallation=file://{W}/lo", "--headless", "--convert-to", "pdf",
                    "--outdir", str(W), str(W / "source.docx")], capture_output=True, check=True)
    src = W / "source.pdf"
    n = int(next(l.split()[-1] for l in subprocess.run(["pdfinfo", str(src)], capture_output=True, text=True).stdout.splitlines() if l.startswith("Pages:")))
    assert n == 4, f"source PDF has {n} pages, expected 4: adjust the text"
    subprocess.run(["pdfseparate", "-f", "1", "-l", "1", str(src), str(W / "p1.pdf")], check=True)
    plan = {2: (300, dict(rot=1.2, blur=0.4, contrast=1.0, noise=6, jpeg=80)),
            3: (300, dict(rot=180.5, blur=0.5, contrast=0.95, noise=8, jpeg=75)),
            4: (200, dict(rot=-1.8, blur=0.9, contrast=0.65, noise=14, jpeg=50, light=0.28, speckle=900))}
    parts = [str(W / "p1.pdf")]
    for page, (dpi, opts) in plan.items():
        subprocess.run(["pdftoppm", "-r", str(dpi), "-gray", "-singlefile", "-f", str(page), "-l", str(page),
                        str(src), str(W / f"r{page}")], check=True)
        im = Image.open(W / f"r{page}.pgm").convert("L")
        if page == 4:
            im = stamp_and_sign(im, dpi, word_boxes(src, 4))
        im = degrade(im, **opts)
        im.save(W / f"p{page}.pdf", resolution=dpi)
        parts.append(str(W / f"p{page}.pdf"))
    subprocess.run(["pdfunite", *parts, str(OUT / NAME)], check=True)
    (OUT / "truth.json").write_text(json.dumps({"file": NAME, "pages": [truth_text(p) for p in PAGES],
                                                "not_text": ["stamp: COMMISSIONER OF OATHS / Ex Officio · Practising Attorney RSA / 12 OCT 2026 / Parkhurst, Johannesburg",
                                                             "signature scribble"]}, ensure_ascii=False, indent=1))
    print(OUT / NAME, (OUT / NAME).stat().st_size, "bytes")
