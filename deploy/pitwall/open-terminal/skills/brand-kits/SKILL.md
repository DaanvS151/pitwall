---
name: brand-kits
description: The user's own brand kits (design systems - colours, fonts, logos, templates). Read this to create, update or use one, e.g. "make a brand kit", "use our brand", "on our letterhead".
---
# Brand kits

Each user keeps kits in `~/Brands/<name>/` (brand.json, assets/, templates/, brand-sheet.png).
`officekit brand list` shows them; `python3 -c "import officekit.brand as b; help(b)"` explains everything.

## Create or update (often via the /brand-kit prompt)

1. `officekit brand new "Name" --from <attached templates, logos, fonts, guideline PDFs> --describe "<one line>"`.
   It reads the real theme colours, fonts, layouts and logos out of .pptx/.potx/.docx/.dotx templates.
2. Apply what the user described in words:
   `officekit brand set "Name" colors.primary=#hex colors.secondary=#hex colors.accent=#hex fonts.heading=... fonts.body=... voice="..." rules+="..."`.
   Turn words like "deep green" into specific hex values and say which you chose. Read any guideline PDF in `refs/`
   for exact values. If a named font isn't installed, say so and offer the closest installed one or ask for the .ttf.
3. `officekit brand sheet "Name"`, show the PNG with display_file(inline=true), ask the user to approve or adjust,
   and update the kit until they're happy.

## Starting from nothing: walk them through it

Many people say "help me make a brand kit" with nothing prepared. Guide them in plain words, one short step at a time
(on a phone, ask_user with two or three options and allow_other is easiest). Never ask for hex codes or font files.

1. What it's for and what to call it (e.g. their practice or business name).
2. The best source: an existing Word document with their letterhead or logo (.docx/.dotx). Ask them to attach it; the
   kit takes the colours, fonts and logo from it. No document? A logo image works (a clear photo or screenshot is
   fine): `brand new` reports its main colours ("logo ...: main colours").
3. Colours: confirm what you found in plain words ("navy and gold from your logo"), or, with no logo, offer two or
   three suitable palettes to pick from.
4. Fonts: suggest a pair Word has on every PC (Calibri, Cambria, Arial) so documents look the same everywhere; offer a
   more distinctive font only for slides or graphics.
5. Optional: the feel (e.g. calm and professional) and any rules (e.g. logo top right).
6. Build it (steps below), show the brand sheet, adjust until they're happy, then tell them how to use it: say "use my
   (kit name) brand" when asking for a document.

## Use one (only when the user chose it)

- Never apply a kit by itself: if the user has kits and didn't say which design to use for a file, ask (ask_user:
  "Neutral" first, then up to two kits, allow_other), even when there is only one kit. Remember the answer for the
  rest of the chat. Without kits, or when they say plain/no brand: the built-in Neutral design (`brand: neutral`).

- Word and PDF documents: `brand: "Name"` in the document's front matter (see the documents skill).
- Decks: `new_deck(brand="Name")`. Excel: header fills in the kit's primary colour. Graphics: `officekit brand css "Name"`
  and the logo file from the kit.
- "Our brand" with more than one kit: ask which. A kit that doesn't exist: offer to create one; never invent a
  brand's look.
