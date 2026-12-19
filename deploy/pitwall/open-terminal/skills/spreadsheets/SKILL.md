---
name: spreadsheets
description: Excel workbooks and CSV files - budgets, trackers, calculators, lists, data exports. Read this before making or editing any .xlsx or .csv.
---
# Excel and CSV

## Excel (.xlsx), with openpyxl

- Real formulas (`=SUM(B2:B13)`, `=PMT(...)`), never typed totals; a formula per row where a row computes something.
- Bold header row, frozen panes below it, sensible column widths, autofilter on data tables.
- Number formats: rand `"R" #,##0.00`, percentages as `0%`, dates stored as dates (not text), dates shown as
  `d mmmm yyyy` or ISO.
- Charts when they help (openpyxl.chart), placed beside the data, titled, axis titles where needed.
- Several kinds of content: one sheet each, named clearly (Budget, Data, Notes), most important sheet first.
- Header row: the Neutral design's slate `#26394D` with white bold text, unless the user chose one of their kits
  (`officekit brand show "Name"`: its primary colour). Kits exist and the user didn't say: ask first (ask_user).
- Then `officekit recalc /home/.../file.xlsx` so calculated values are stored (previews and some apps show blanks
  otherwise), `officekit check` (fix every ERROR, e.g. #REF! or #DIV/0!), `officekit preview` and look at the PNG.
- Attached workbook (`~/Documents/attachments/`): open that file with openpyxl, keep its sheets and formats, save as
  `<name>-edited.xlsx`.

## CSV

UTF-8, a header row, comma separator, ISO dates (YYYY-MM-DD), one record per row, no totals rows, no merged headers.
`officekit check file.csv` confirms the column counts.
