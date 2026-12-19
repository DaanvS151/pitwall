---
name: presentations
description: PowerPoint decks and slides. Read this before making or editing any .pptx.
---
# PowerPoint (.pptx)

Never start from `Presentation()`: its template is 4:3 and leaves "Click to add text" boxes. Use `officekit.pptx_kit`:

```python
from officekit.pptx_kit import new_deck, add_slide, save
deck = new_deck()                      # real 16:9, Neutral design; new_deck(brand="Name") only for a kit the user chose
add_slide(deck, "Title Slide", "Title", "Subtitle")
add_slide(deck, "Title and Content", "Heading", ["point", "point"])
s = add_slide(deck, "Title Only", "Heading")   # then draw shapes, cards, charts or pictures yourself
save(deck, "/home/.../Documents/<topic>/<name>.pptx")   # also removes empty placeholders
```

- Content area for your own shapes: left 0.6, top 1.6, width 12.1, height 5.4 in (slide 13.333 x 7.5 in). Use all
  of it: spread items, cards, two columns or a visual, not just the top half.
- One idea per slide, at most 5 short bullets; title 32 pt or more, body 18 pt or more, nothing under 12 pt except
  footers; consistent margins and accent colours; simple shapes instead of clip art; speaker notes when useful.
- Pictures: make them with the generate_image tool and place them with `s.shapes.add_picture(...)`, cropped to fill
  their frame; keep the brand's logo off photos.
- Design: Neutral unless the user chose one of their kits; if they have kits and didn't say, ask first (ask_user),
  even with only one kit.
- With a brand kit that has its own template, use its layout names: `[l.name for l in deck.slide_layouts]`.
- Then `officekit check` (fix every ERROR: empty placeholders, text off the slide), `officekit preview` and look at
  every slide in the PNG; fix overlaps and cramped text, check again.
- Attached deck (`~/Documents/attachments/`): edit that file with python-pptx, keep its layouts, save as
  `<name>-edited.pptx`.
