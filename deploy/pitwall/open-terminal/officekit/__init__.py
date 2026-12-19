"""officekit: small, deterministic helpers that make the model's Office files come out right.

The model decides content and design; this kit handles the parts that must never go wrong:
  - pptx_kit: a real 16:9 deck template, layouts picked by name, empty placeholders removed on save
  - check:    a linter for .pptx .docx .xlsx .csv .pdf (empty placeholders, overlaps, off-slide shapes,
              tiny fonts, formula errors, blank pages, ...)
  - preview:  one contact-sheet PNG of every page/slide, to look at with read_file before handing over
  - recalc:   store calculated values in an .xlsx (openpyxl writes formulas without results)
CLI: officekit check FILE... | officekit preview FILE [--out DIR] | officekit recalc FILE.xlsx
"""
__all__ = ["pptx_kit", "check", "preview", "recalc"]
