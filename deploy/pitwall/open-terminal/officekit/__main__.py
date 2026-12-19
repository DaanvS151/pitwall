"""officekit CLI: doc build|example|themes|types ... | check FILE... | preview FILE [--out DIR] | recalc FILE.xlsx | ocr FILE..."""
import sys

from officekit.check import check
from officekit.preview import preview, recalc

USAGE = ("usage: officekit doc build FILE.md [--pdf] | officekit doc example TYPE | officekit check FILE... | officekit preview FILE [--out DIR] | officekit recalc FILE.xlsx | "
         "officekit brand list|new|set|show|sheet|css ... | officekit ocr FILE... (scanned PDF or photos -> Word) | "
         "officekit ocr-check EDITED (every difference from the OCR text: run it on any cleaned-up copy)")


def main(argv):
    if argv and argv[0] == "doc":
        from officekit.doc_kit import main as doc_main
        return doc_main(argv[1:])
    if argv and argv[0] == "brand":
        from officekit.brand import cli
        return cli(argv[1:])
    if argv and argv[0] == "ocr":
        from officekit.ocr import main as ocr_main
        return ocr_main(argv[1:])
    if argv and argv[0] == "ocr-check":
        from officekit.ocrcheck import main as ocrcheck_main
        return ocrcheck_main(argv[1:])
    if len(argv) < 2:
        print(USAGE)
        return 2
    cmd, args = argv[0], argv[1:]
    if cmd == "check":
        bad = 0
        for f in args:
            results = check(f)
            errors = [m for lvl, m in results if lvl == "ERROR"]
            warns = [m for lvl, m in results if lvl == "WARN"]
            print(f"{f}: {'OK' if not errors and not warns else f'{len(errors)} error(s), {len(warns)} warning(s)'}")
            for lvl, m in results:
                print(f"  {lvl:5} {m}")
            bad += len(errors)
        return 1 if bad else 0
    if cmd == "preview":
        out = args[args.index("--out") + 1] if "--out" in args else None
        path, n = preview(args[0], out)
        print(f"{path}  ({n} page(s); open it with read_file and look before handing over)")
        return 0
    if cmd == "recalc":
        for f in args:
            print("recalculated:", recalc(f))
        return 0
    print(USAGE)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
