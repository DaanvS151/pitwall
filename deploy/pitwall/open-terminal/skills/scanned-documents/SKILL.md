---
name: scanned-documents
description: Scanned PDFs and photos of documents (OCR). Read this when the user wants the text of a scan or photo ("type this out", "convert this scanned PDF to Word"), asks a question about a scanned document, or wants OCR text cleaned up or corrected.
---
# Scanned documents (OCR)

`officekit ocr` reads scanned PDFs and photos of pages with Tesseract 5 (English and Afrikaans) and writes the text
straight into a Word document. The text comes from the OCR, not from you: that is what keeps it exact.

## The text of a scan, in Word

1. Run `officekit ocr "<file>"` on the attached PDF, or on all the photos in page order
   (`officekit ocr page1.jpg page2.jpg ...`). It writes `<name> (text).docx` next to the file and prints a summary.
2. Hand the Word file over as it is with display_file. Never retype, summarise, correct, translate or reformat the
   text yourself, not even an obvious typo or a number that looks wrong: the user needs what the page says. Don't open
   the page images to check or improve it and don't build a Word file of your own: the OCR file is the deliverable
   (its yellow marks show the doubts; your own reading would hide them). Run the command straight away; there is no
   need to inspect the PDF first.
3. Tell the user, in one or two plain sentences, how many words are highlighted yellow: those are the words the OCR was
   unsure of, to check against the original. If the summary says POOR SCAN, say so and suggest a rescan (300 dpi,
   flat page, good even light).

## A question about a scanned PDF

A scanned page has no text for you to read. Run `officekit ocr "<file>" --txt` first, read the `.txt` with read_file
and answer from it, saying which page the answer is on. If the answer rests on a doubtful word (yellow in the Word
file) or a number, say so and quote it as the OCR read it. Don't read the page images or run tesseract yourself
instead: `officekit ocr` turns pages upright and reads tables better.

## Photos in the chat

You can see photos the user attaches, so answer questions about them from the picture yourself. Run `officekit ocr`
on a photo only when the user asks for OCR or for its text in Word (if it isn't in ~/Documents/attachments, fetch it
with `owui files list` / `owui files get <id>`).

## Cleaning up or correcting OCR text (only when the user asks)

Nothing may drop out of the OCR text: not a row number, a digit of an amount, a reference, a page number, a stamp's
words, a header or footer, or anything that looks like metadata. A model tidying a table once turned "R2 850 000,00"
into "R850 000,00" without noticing; this is how that is caught.

1. Work on a copy: open `<name> (text).docx` with python-docx, fix only clear errors in place (junk from stamps or
   signatures may go, but say so), keep everything else, and save it as `<name> (cleaned).docx`. Never overwrite the
   OCR file.
2. Run `officekit ocr-check "<name> (cleaned).docx"`. It compares your file with the OCR text word by word, prints
   every removed, changed and added stretch (numbers first) and writes `<name> (cleaned) (changes).docx`.
3. Put back anything removed that the user did not ask to remove, then run ocr-check again on the final file.
4. In your reply, show the user the whole list (numbers first, nothing left out) and hand over both files with
   display_file: the cleaned document and its changes file.

`officekit check` gives an ERROR for any Word or PDF file made from OCR text until ocr-check has run on its final
version.

## Options and limits

`--lang eng` (English only) or `--lang afr`; `--force-ocr` to OCR a PDF that already has a text layer of doubtful
quality (some scanners add one); `--txt` also writes a .txt; `--check 95` highlights more words (the default, 90,
marks only a few per page). Pages made digitally (not scanned) keep their own text exactly; the summary says which
pages were read which way. Handwriting, stamps and signatures are not read reliably: say so if the user needs them.
