---
name: graphics
description: Designed one-page graphics as PNG/SVG - posters, flyers, social posts, invitations, cards, certificates, infographics, simple diagrams. Read this before making any of them.
---
# Graphics (PNG and SVG)

Build one self-contained HTML/CSS file (or an SVG) at the exact size, then render it:

```sh
chromium --headless=new --no-sandbox --hide-scrollbars --disable-gpu --force-device-scale-factor=2 \
  --window-size=W,H --screenshot=/home/.../out.png /home/.../page.html
rsvg-convert -z 2 in.svg -o out.png          # SVG only
```

- Sizes (CSS px): square post 1080x1080, story/status 1080x1920, landscape 1200x630, A4 portrait 794x1123 (use
  `--force-device-scale-factor=3` for print), A5 flyer 559x794.
- Design: clear hierarchy (one big message), generous whitespace, 2-3 colours, at most two typefaces (installed ones:
  `fc-list : family | sort -u`). Text large enough to read on a phone.
- Pictures: make them with the generate_image tool; QR codes with Python `qrcode`; keep image files next to the HTML.
  Never draw a real company's logo: leave a labelled placeholder (or use the user's own logo from their brand kit).
- Design: `officekit brand css neutral` (the default) or `officekit brand css "Name"` for a kit the user chose (ask
  first if they have kits and didn't say); it prints CSS variables (colours, fonts); a kit's logo is in its `assets/`.
  An invitation or poster may of course use its own playful colours when the user asks for a look.
- Look at the PNG yourself with read_file before handing it over; fix clipping, overlaps and empty areas.
- Deliver the PNG (plus the SVG for vector art) with display_file(inline=true). A printable document-style page
  (notice, letter, worksheet) belongs in the documents skill instead.
