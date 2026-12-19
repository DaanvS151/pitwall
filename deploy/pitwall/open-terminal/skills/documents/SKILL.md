---
name: documents
description: Word and PDF documents - letters, reports, proposals, plans, minutes, agendas, worksheets, forms, notices. Read this before making or editing any .docx or document-style PDF.
---
# Word and PDF documents

You write the content as Markdown; `officekit doc` does the design (letterhead, typography, spacing, tables, boxes,
page numbers). The result is the same high quality whichever model writes it. Don't lay documents out by hand in
python-docx; that is only for editing Word files the user gave you.

## Make one

0. Design: the built-in **Neutral** pack unless the user chose a brand kit for this file. If they have kits
   (`officekit brand list`) and haven't said which, ask first (ask_user: "Neutral" first, then their kits),
   even with only one kit. Personal documents must never pick up a work brand by themselves.
1. Pick the type: `letter`, `report`, `proposal`, `minutes`, `worksheet`, `notice` (`officekit doc types`).
   Anything long-form that isn't one of these is a `report`; a plan or budget request is a `proposal`; an agenda is `minutes`.
2. `officekit doc example <type>` prints a starter with every field. Write your version to
   `/home/<you>/Documents/<topic>/<name>.md` (absolute path; run `echo $HOME` once) and replace all the content.
3. `officekit doc build /home/<you>/Documents/<topic>/<name>.md --pdf`
   makes `<name>.docx` and `<name>.pdf` and checks both. Give the user the Word file when they will edit it, the
   PDF when they will print, send or share it as-is (worksheets, notices); both when unsure.
4. `officekit preview /home/.../<name>.pdf` and open the PNG it prints with read_file. Look at every page: wrong
   dates, leftover example text, a line alone on a page, a table that is hard to read. Fix the Markdown, build again.
5. `display_file(path, inline=true)` for each file the user gets (not the .md unless asked). Reply briefly: what
   you made, anything they must fill in.

## Front matter (YAML between the `---` lines)

- `type`. Design: leave it out for the Neutral default (deep slate, Calibri, no logo). `brand: "Kit name"` only
  when the user chose that kit (its colours, fonts and logo). `theme:` only when the user asks for a style: `classic`
  (navy, formal), `modern` (teal), `warm` (brick, friendly), `fresh` (bright blue, schools), `minimal` (black/grey).
- `title`, `subtitle`, `author`, `organisation`, `date` (default today; write dates like 6 February 2027).
- letter: `from: [address, phone · email]`, `to: [recipient lines]`, `dear: Dear Mrs Dlamini`, `subject`, `signoff`,
  `signature`, `role`, `reference`, `footer`, and optionally
  `reply_slip: {title, text, options: [...], fields: [Learner's name, Signature, Date], return_by}`.
- report / proposal: `summary: |` (a short "at a glance" box, 1-3 lines), `cover: true` for a title page.
- minutes: `meeting`, `time`, `venue`, `chair`, `minutes_by`, `present: [...]`, `apologies: [...]`, `next_meeting`.
- worksheet: `instructions`, `fields: [Name, Class, Date]`.
- notice: `details: {When: ..., Where: ..., Cost: ..., Contact: ...}`, `footer`.
- Quote a value that contains a colon: `title: "Minutes: staff meeting"`.

## Body (normal Markdown)

- `# Heading 1`, `## Heading 2`; short paragraphs; **bold** sparingly; real numbered and bulleted lists.
- Tables: pipe tables with a header row. Numbers right-align by themselves; put a totals row in **bold**.
- Boxes: a line `::: callout`, the text, a line `:::` (the key point); also `::: warning` and `::: summary`.
- Worksheets: numbered questions, `[lines: 3]` for writing lines, `- [ ] option` for tick boxes.
- `[pagebreak]` for a new page. Images: `![Caption](picture.png){width=70%}` (path relative to the .md file);
  make pictures with the generate_image tool.
- Notices are read from across a room: keep the text short, and fill the rest of the page with a picture made
  with generate_image (landscape) under the details.
- Don't repeat the title in the body (it comes from the front matter), and don't write the sign-off into a letter's
  body (it comes from `signoff`/`signature`).

## Editing

- A document made here: edit its `.md` and build again under the same name, so the user gets the updated file.
- A Word file the user attached (`~/Documents/attachments/`): change that file with python-docx so its own look
  stays; save it as `<name>-edited.docx` next to the original; check and preview it as above. To give an attached
  document one of these designs instead, put its text into a new `.md` and build it.
- A PDF the user wants changed: rebuild it from its source; never edit a PDF in place.

## Fonts

Themes use Word's own fonts (Calibri, Cambria, Arial), so a file looks the same in Word on any PC. A brand kit may
name other fonts: if the user will edit the Word file on their own PC, mention that the font must be installed there
(the PDF always looks right).
