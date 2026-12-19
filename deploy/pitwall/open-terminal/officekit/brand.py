"""Brand kits: a user's own design system, built from the files they upload and what they describe.

A kit is a folder in the user's (private) home:  ~/Brands/<slug>/
    brand.json         name, colours (by role), fonts, logos, templates, voice, rules
    assets/            logos and images (uploaded, or taken out of a template)
    templates/         the user's own PowerPoint / Word templates (.potx/.dotx are stored as .pptx/.docx)
    refs/              brand guidelines (PDF etc.) for the model to read
    brand-sheet.png    the visual summary the user approves

CLI (via `officekit brand ...`):
    list                                   kits and their main colours
    new NAME [--from FILE ...] [--describe TEXT]
                                           create or extend a kit; templates give theme colours, fonts, layouts
                                           and logos; images become logos (and suggest colours); .ttf/.otf fonts
                                           are installed for this user; PDFs go to refs/
    set NAME key=value ...                 colors.primary=#1B4D3E  fonts.heading=Montserrat  logo=assets/x.png
                                           voice="warm, plain English"  rules+="never stretch the logo"
    show NAME                              the brand.json
    sheet NAME                             render brand-sheet.png (palette, type, logos, sample slide + letterhead)
    css NAME                               write brand.css (CSS variables + logo path) for HTML/SVG graphics
In Python: officekit.brand.load(name) -> dict;  new_deck(brand=name);  officekit.docx_kit.new_document(brand=name)
"""
import datetime
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

BRANDS = Path.home() / "Brands"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
ROLES = ("primary", "secondary", "accent", "background", "text", "muted")
IMG = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".emf", ".wmf"}


def slug(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "brand"


def kit_dir(name):
    return BRANDS / slug(name)


# The built-in neutral design pack: what every file gets unless the user chose one of their own kits for it.
NEUTRAL = {
    "name": "Neutral",
    "builtin": True,
    "description": "Pitwall's neutral default: deep slate with a steel-blue accent, Calibri, no logo",
    "colors": {"primary": "#26394D", "secondary": "#5B7083", "accent": "#3D7A8C", "background": "#FFFFFF",
               "text": "#1F2328", "muted": "#6B7280"},
    "fonts": {"heading": "Calibri", "body": "Calibri"},
    "logos": {}, "templates": {}, "rules": [], "voice": "clear, warm and professional",
}
NEUTRAL_NAMES = ("neutral", "default", "none", "no brand", "plain")


def is_neutral(name):
    return name is None or (str(name).strip().lower() in NEUTRAL_NAMES and not kit_dir(str(name)).exists())


def load(name):
    if is_neutral(name):
        data = json.loads(json.dumps(NEUTRAL))
        data["_dir"] = str(Path.home() / ".cache" / "officekit" / "neutral")
        Path(data["_dir"]).mkdir(parents=True, exist_ok=True)
        return data
    d = kit_dir(name)
    p = d / "brand.json"
    if not p.exists():
        have = [k.name for k in BRANDS.iterdir()] if BRANDS.exists() else []
        raise FileNotFoundError(f"no brand kit {name!r} (have: {have or 'none'})")
    data = json.loads(p.read_text(encoding="utf-8"))
    data["_dir"] = str(d)
    return data


def save(data):
    d = kit_dir(data["name"])
    d.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in data.items() if not k.startswith("_")}
    data["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    (d / "brand.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    return d


def path(data, rel):
    """Absolute path of a file inside a kit (logos, templates)."""
    return str(Path(data["_dir"]) / rel) if rel else None


# ---- reading templates ------------------------------------------------------------------------------------------------

def _as_regular(src, dst):
    """Copy an Office file; .potx/.dotx get the regular content type so python-pptx/-docx can open them."""
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                data = (data.replace(b"presentationml.template.main+xml", b"presentationml.presentation.main+xml")
                        .replace(b"wordprocessingml.template.main+xml", b"wordprocessingml.document.main+xml"))
            zout.writestr(item, data)


def _theme(z, prefix):
    import xml.etree.ElementTree as ET
    names = sorted(n for n in z.namelist() if n.startswith(f"{prefix}/theme/theme") and n.endswith(".xml"))
    if not names:
        return {}, {}
    root = ET.fromstring(z.read(names[0]))
    colors = {}
    scheme = root.find(f".//{A}clrScheme")
    if scheme is not None:
        for el in scheme:
            tag = el.tag.replace(A, "")
            srgb, sysc = el.find(f"{A}srgbClr"), el.find(f"{A}sysClr")
            val = srgb.get("val") if srgb is not None else (sysc.get("lastClr") if sysc is not None else None)
            if val:
                colors[tag] = "#" + val.upper()
    fonts = {}
    for kind, key in (("majorFont", "heading"), ("minorFont", "body")):
        latin = root.find(f".//{A}{kind}/{A}latin")
        if latin is not None and latin.get("typeface"):
            fonts[key] = latin.get("typeface")
    return colors, fonts


def _rel_images(z, rels_glob_prefix):
    """Images referenced by masters/layouts (pptx) or headers (docx): usually logos."""
    out = []
    for n in z.namelist():
        if n.startswith(rels_glob_prefix) and n.endswith(".rels"):
            for target in re.findall(rb'Target="([^"]+\.(?:png|jpe?g|svg|emf|wmf|gif))"', z.read(n), re.I):
                t = target.decode()
                base = n.split("/_rels/")[0]
                full = str(Path(base) / t).replace("\\", "/")
                parts = []
                for seg in full.split("/"):
                    if seg == "..":
                        parts.pop() if parts else None
                    elif seg and seg != ".":
                        parts.append(seg)
                full = "/".join(parts)
                if full in z.namelist() and full not in out:
                    out.append(full)
    return out


def _from_office(src, kit, data, notes):
    ext = src.suffix.lower()
    kind = "pptx" if ext in (".pptx", ".potx") else "docx"
    dst = kit / "templates" / f"{src.stem}.{kind}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    _as_regular(src, dst)
    data.setdefault("templates", {})[kind] = str(dst.relative_to(kit))
    with zipfile.ZipFile(dst) as z:
        colors, fonts = _theme(z, "ppt" if kind == "pptx" else "word")
        images = _rel_images(z, "ppt/slideMasters/" if kind == "pptx" else "word/_rels/header")
        if kind == "pptx":
            images += [i for i in _rel_images(z, "ppt/slideLayouts/") if i not in images]
        for i, name in enumerate(images[:6], 1):
            out = kit / "assets" / f"from-{kind}-{i}{Path(name).suffix.lower()}"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(name))
            data.setdefault("logos", {}).setdefault("candidates", []).append(str(out.relative_to(kit)))
    if colors:
        data["theme_colors"] = colors
        c = data.setdefault("colors", {})
        c.setdefault("primary", colors.get("accent1") or colors.get("dk2"))
        c.setdefault("secondary", colors.get("accent2"))
        c.setdefault("accent", colors.get("accent3") or colors.get("accent2"))
        c.setdefault("text", colors.get("dk1", "#000000") if colors.get("dk1", "").upper() != "#000000" else "#1F2328")
        c.setdefault("background", colors.get("lt1", "#FFFFFF"))
        c.setdefault("muted", colors.get("dk2") or "#6B7280")
    if fonts:
        f = data.setdefault("fonts", {})
        for k, v in fonts.items():
            f.setdefault(k, v)
    if kind == "pptx":
        from pptx import Presentation
        prs = Presentation(str(dst))
        data["template_info"] = {"slide_size_in": [round(prs.slide_width / 914400, 2), round(prs.slide_height / 914400, 2)],
                                 "layouts": [lay.name for lay in prs.slide_layouts],
                                 "example_slides": len(prs.slides)}
    notes.append(f"template {src.name}: theme colours {len(colors)}, fonts {fonts or '-'}, {len(images)} image(s) from "
                 f"masters/headers")


def _logo_colors(p, n=5):
    try:
        from PIL import Image
        im = Image.open(p).convert("RGBA")
        im.thumbnail((200, 200))
        px = [(r, g, b) for r, g, b, a in im.getdata() if a > 200 and not (r > 235 and g > 235 and b > 235)
              and not (r < 20 and g < 20 and b < 20)]
        if not px:
            return []
        q = Image.new("RGB", (len(px), 1))
        q.putdata(px)
        q = q.quantize(colors=n)
        pal = q.getpalette()
        counts = sorted(q.getcolors() or [], reverse=True)
        return ["#%02X%02X%02X" % tuple(pal[i * 3:i * 3 + 3]) for _, i in counts]
    except Exception:  # noqa: BLE001
        return []


def new(name, sources=(), describe=None):
    kit = kit_dir(name)
    try:
        data = load(name)
    except FileNotFoundError:
        data = {"name": name, "created": datetime.datetime.now().isoformat(timespec="seconds"), "colors": {},
                "fonts": {}, "logos": {}, "templates": {}, "rules": [], "sources": []}
    notes = []
    for s in sources:
        src = Path(s).expanduser()
        if not src.exists():
            notes.append(f"missing: {s}")
            continue
        ext = src.suffix.lower()
        data.setdefault("sources", []).append(src.name)
        if ext in (".pptx", ".potx", ".docx", ".dotx"):
            _from_office(src, kit, data, notes)
        elif ext in IMG:
            out = kit / "assets" / src.name
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, out)
            if ext == ".svg":   # Office files and Pillow need a bitmap: keep a PNG copy and use that
                png = out.with_suffix(".png")
                subprocess.run(["rsvg-convert", "-h", "400", "-o", str(png), str(out)], capture_output=True)
                if png.exists():
                    out = png
            rel = str(out.relative_to(kit))
            logos = data.setdefault("logos", {})
            logos.setdefault("primary", rel)
            if rel not in logos.get("all", []):
                logos.setdefault("all", []).append(rel)
            cols = _logo_colors(out) if out.suffix.lower() != ".svg" else []
            if cols:
                data.setdefault("logo_colors", {})[src.name] = cols
            notes.append(f"logo {src.name}: main colours {cols or '-'}")
        elif ext in (".ttf", ".otf"):
            fdir = Path.home() / ".local/share/fonts"
            fdir.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, fdir / src.name)
            subprocess.run(["fc-cache", "-f", str(fdir)], capture_output=True)
            data.setdefault("fonts", {}).setdefault("files", []).append(src.name)
            notes.append(f"font {src.name} installed for this user")
        else:
            out = kit / "refs" / src.name
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, out)
            notes.append(f"reference {src.name} kept in refs/ (read it for colours, fonts and rules)")
    if describe:
        data["description"] = describe
    d = save(data)
    return d, notes


def _set(data, key, value):
    if key.endswith("+"):
        data.setdefault(key[:-1], []).append(value)
        return
    parts = key.split(".")
    cur = data
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    if parts[-1] in ("primary", "secondary", "accent", "background", "text", "muted") and parts[0] == "colors":
        if not re.fullmatch(r"#?[0-9A-Fa-f]{6}", value):
            raise ValueError(f"{key} needs a hex colour like #1B4D3E, got {value!r}")
        value = "#" + value.lstrip("#").upper()
    if key == "logo":
        data.setdefault("logos", {})["primary"] = value
        return
    cur[parts[-1]] = value


def installed(font):
    r = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True)
    fams = {f.strip().lower() for line in r.stdout.splitlines() for f in line.split(",")}
    return font.lower() in fams


def check_fonts(data):
    return [f"font '{v}' ({k}) is not installed: previews use a fallback; upload the .ttf/.otf, or pick an installed one"
            for k, v in (data.get("fonts") or {}).items() if k in ("heading", "body") and v and not installed(v)]


def css(name):
    data = load(name)
    c, f = data.get("colors", {}), data.get("fonts", {})
    lines = [":root {"]
    for role in ROLES:
        if c.get(role):
            lines.append(f"  --brand-{role}: {c[role]};")
    lines.append(f"  --brand-font-heading: '{f.get('heading', 'Inter')}', 'Liberation Sans', sans-serif;")
    lines.append(f"  --brand-font-body: '{f.get('body', 'Inter')}', 'Liberation Sans', sans-serif;")
    lines.append("}")
    logo = (data.get("logos") or {}).get("primary")
    if logo:
        lines.append(f"/* logo: {path(data, logo)} */")
    out = Path(data["_dir"]) / "brand.css"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(out)


def sheet(name):
    """Render the brand sheet: palette, type, logos, a sample slide and a sample letterhead."""
    data = load(name)
    d = Path(data["_dir"])
    c = {**{"primary": "#1F3A5F", "secondary": "#3C6E71", "accent": "#D9A441", "background": "#FFFFFF",
            "text": "#1F2328", "muted": "#6B7280"}, **{k: v for k, v in (data.get("colors") or {}).items() if v}}
    f = {"heading": "Inter", "body": "Inter", **{k: v for k, v in (data.get("fonts") or {}).items() if isinstance(v, str)}}
    logos = data.get("logos") or {}
    logo = logos.get("primary") or (logos.get("candidates") or [None])[0]
    logo_tag = f'<img src="{(d / logo).as_uri()}">' if logo else '<div class="nologo">no logo yet</div>'
    extra = [p for p in (logos.get("all") or []) + (logos.get("candidates") or []) if p != logo][:4]
    swatches = "".join(
        f'<div class="sw"><div class="chip" style="background:{c[r]}"></div><b>{r}</b><span>{c[r]}</span></div>'
        for r in ROLES if c.get(r))
    theme = data.get("theme_colors") or {}
    theme_row = "".join(f'<i title="{k}" style="background:{v}"></i>' for k, v in theme.items())
    others = "".join(f'<img src="{(d / p).as_uri()}">' for p in extra)
    rules = "".join(f"<li>{r}</li>" for r in (data.get("rules") or [])[:5])
    warn = "".join(f"<li>{w}</li>" for w in check_fonts(data))
    tpl = data.get("templates") or {}
    tinfo = data.get("template_info") or {}
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>
    body {{ margin:0; width:1400px; background:#EEF0F2; font-family:'{f['body']}', 'Liberation Sans', sans-serif; color:#1F2328 }}
    .page {{ padding:40px 48px }}
    header {{ display:flex; align-items:center; gap:28px; margin-bottom:28px }}
    header img {{ max-height:90px; max-width:300px }}
    h1 {{ font-family:'{f['heading']}', sans-serif; font-size:44px; margin:0 }}
    .sub {{ color:#555; font-size:17px; margin-top:6px; max-width:900px }}
    .grid {{ display:grid; grid-template-columns: 1fr 1fr; gap:24px }}
    .card {{ background:#fff; border-radius:14px; padding:24px 26px; box-shadow:0 1px 3px rgba(0,0,0,.08) }}
    .card h2 {{ font-size:14px; letter-spacing:.12em; text-transform:uppercase; color:#666; margin:0 0 16px }}
    .sws {{ display:flex; flex-wrap:wrap; gap:16px }} .sw {{ width:120px; font-size:14px }}
    .chip {{ height:72px; border-radius:10px; border:1px solid rgba(0,0,0,.08); margin-bottom:6px }}
    .sw b {{ display:block; text-transform:capitalize }} .sw span {{ color:#666; font-family:monospace }}
    .theme {{ margin-top:14px; display:flex; gap:4px }} .theme i {{ width:26px; height:26px; border-radius:4px; display:block }}
    .type .h {{ font-family:'{f['heading']}', sans-serif; font-size:38px; font-weight:700; color:{c['primary']} }}
    .type .b {{ font-size:18px; line-height:1.5; margin-top:8px }} .type small {{ color:#666 }}
    .slide {{ aspect-ratio:16/9; border-radius:8px; background:{c['primary']}; color:#fff; padding:28px 34px; position:relative; box-sizing:border-box }}
    .slide .t {{ font-family:'{f['heading']}', sans-serif; font-size:34px; font-weight:700 }}
    .slide .bar {{ width:80px; height:6px; background:{c['accent']}; margin:14px 0 }}
    .slide .s {{ font-size:17px; opacity:.9 }}
    .slide img {{ position:absolute; right:24px; bottom:18px; max-height:40px; max-width:140px; background:#fff; padding:6px 10px; border-radius:6px }}
    .letter {{ background:#fff; border:1px solid #ddd; border-radius:6px; padding:26px 30px; font-size:14px; line-height:1.55; min-height:300px }}
    .letter .lh {{ display:flex; justify-content:space-between; align-items:center; border-bottom:3px solid {c['primary']}; padding-bottom:10px; margin-bottom:16px }}
    .letter .lh img {{ max-height:46px; max-width:180px }} .letter h3 {{ font-family:'{f['heading']}', sans-serif; color:{c['primary']}; margin:0 0 8px }}
    .others img {{ max-height:60px; max-width:160px; margin:0 14px 10px 0; vertical-align:middle }}
    .nologo {{ color:#999; font-size:15px; border:1px dashed #bbb; padding:20px 26px; border-radius:8px }}
    ul {{ margin:6px 0 0 18px; padding:0 }} .warn li {{ color:#9A3412 }}
    </style></head><body><div class="page">
    <header>{logo_tag}<div><h1>{data['name']}</h1><div class="sub">{data.get('description') or ''}</div></div></header>
    <div class="grid">
      <div class="card"><h2>Colours</h2><div class="sws">{swatches}</div>
        {'<div class="theme">' + theme_row + '</div><small style="color:#666">template theme colours</small>' if theme_row else ''}</div>
      <div class="card type"><h2>Type</h2><div class="h">{f['heading']} for headings</div>
        <div class="b">{f['body']} for body text. The quick brown fox jumps over the lazy dog, 0123456789.</div>
        <small>{('Template: ' + ', '.join(tpl.keys()) + (f" &middot; {len(tinfo.get('layouts', []))} layouts" if tinfo else '')) if tpl else 'No template yet: decks and documents use a clean standard layout with these colours, fonts and logo.'}</small>
        {'<ul class="warn">' + warn + '</ul>' if warn else ''}</div>
      <div class="card"><h2>Sample slide</h2><div class="slide"><div class="t">Quarterly update</div><div class="bar"></div>
        <div class="s">Clear headings, one idea per slide, brand colours throughout.</div>{('<img src="' + (d / logo).as_uri() + '">') if logo else ''}</div></div>
      <div class="card"><h2>Sample letterhead</h2><div class="letter"><div class="lh"><b style="font-family:'{f['heading']}'">{data['name']}</b>
        {('<img src="' + (d / logo).as_uri() + '">') if logo else ''}</div><h3>Subject line in the heading font</h3>
        Body text in {f['body']}, with the primary colour for headings and rules, the accent for highlights.</div></div>
    </div>
    {('<div class="card others" style="margin-top:24px"><h2>Other logos and images</h2>' + others + '</div>') if others else ''}
    {('<div class="card" style="margin-top:24px"><h2>Rules</h2><ul>' + rules + '</ul></div>') if rules else ''}
    </div></body></html>"""
    hp = d / "brand-sheet.html"
    hp.write_text(html, encoding="utf-8")
    out = d / "brand-sheet.png"
    subprocess.run(["chromium", "--headless=new", "--no-sandbox", "--hide-scrollbars", "--disable-gpu",
                    "--allow-file-access-from-files", "--force-device-scale-factor=1", "--window-size=1400,3000",
                    f"--screenshot={out}", hp.as_uri()], capture_output=True, timeout=90)
    try:
        from PIL import Image, ImageChops
        im = Image.open(out).convert("RGB")
        bg = Image.new("RGB", im.size, (0xEE, 0xF0, 0xF2))
        box = ImageChops.difference(im, bg).getbbox()
        if box:
            im.crop((0, 0, im.width, min(im.height, box[3] + 40))).save(out)
    except Exception:  # noqa: BLE001
        pass
    return str(out)


def cli(args):
    if args and (args[0] in ("help", "-h", "--help") or any(a in ("-h", "--help") for a in args)):
        print(__doc__)
        return 0
    if args and args[0] in ("new", "set", "show", "sheet", "css") and len(args) < 2:
        print(f"usage: officekit brand {args[0]} NAME ...  (see: officekit brand --help)")
        return 2
    if not args or args[0] == "list":
        c = NEUTRAL["colors"]
        print(f"Neutral (built-in default, used when the user hasn't chosen a kit): primary {c['primary']}, "
              f"accent {c['accent']}; fonts Calibri/Calibri; no logo")
        if not BRANDS.exists() or not any(BRANDS.iterdir()):
            print("the user has no brand kits of their own (create one: officekit brand new NAME --from FILES)")
            return 0
        print("the user's own kits (apply one only if the user chose it for this file):")
        for k in sorted(BRANDS.iterdir()):
            try:
                data = load(k.name)
                c = data.get("colors") or {}
                print(f"{data['name']}: {', '.join(f'{r} {c[r]}' for r in ROLES[:3] if c.get(r))}; fonts "
                      f"{(data.get('fonts') or {}).get('heading', '-')}/{(data.get('fonts') or {}).get('body', '-')}; "
                      f"templates {list((data.get('templates') or {}).keys()) or '-'}; folder {k}")
            except Exception as e:  # noqa: BLE001
                print(f"{k.name}: unreadable ({e})")
        return 0
    cmd, rest = args[0], args[1:]
    if cmd == "new":
        name = rest[0]
        srcs = rest[rest.index("--from") + 1:] if "--from" in rest else []
        if "--describe" in srcs:
            srcs = srcs[:srcs.index("--describe")]
        desc = rest[rest.index("--describe") + 1] if "--describe" in rest else None
        d, notes = new(name, srcs, desc)
        print(f"brand kit {name!r}: {d}")
        for n in notes:
            print("  " + n)
        data = load(name)
        print(json.dumps({k: data.get(k) for k in ("colors", "fonts", "logos", "templates", "theme_colors", "logo_colors",
                                                    "template_info")}, indent=1))
        for w in check_fonts(data):
            print("  WARN " + w)
        return 0
    if cmd == "set":
        data = load(rest[0])
        for kv in rest[1:]:
            k, _, v = kv.partition("=")
            _set(data, k.strip(), v.strip().strip('"'))
        save(data)
        print(json.dumps({k: v for k, v in load(rest[0]).items() if not k.startswith("_")}, indent=1))
        for w in check_fonts(load(rest[0])):
            print("  WARN " + w)
        return 0
    if cmd == "show":
        print(json.dumps({k: v for k, v in load(rest[0]).items()}, indent=1))
        return 0
    if cmd == "sheet":
        print(sheet(rest[0]), "(show it with display_file(path, inline=true))")
        return 0
    if cmd == "css":
        print(css(rest[0]))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(cli(sys.argv[1:]))
