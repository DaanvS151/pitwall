"""One contact-sheet PNG of a file's pages or slides, rendered by LibreOffice/pdftoppm, to look at with read_file.
Note: LibreOffice does not draw empty placeholders; `officekit check` catches those."""
import glob
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

OFFICE = {".pptx", ".ppt", ".docx", ".doc", ".xlsx", ".xls", ".odt", ".ods", ".odp", ".rtf"}


def to_pdf(path, workdir):
    # a private LibreOffice profile per run: two chats previewing at once must not trip over one profile lock
    with tempfile.TemporaryDirectory(prefix="officekit-lo-") as prof:
        r = subprocess.run(["soffice", f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to", "pdf",
                            "--outdir", workdir, str(path)], capture_output=True, text=True, timeout=180)
    pdf = Path(workdir) / (Path(path).stem + ".pdf")
    if not pdf.exists():
        raise RuntimeError(f"LibreOffice could not convert {path}: {r.stderr.strip()[:300]}")
    return pdf


def preview(path, out_dir=None, max_pages=12):
    path = Path(path)
    ext = path.suffix.lower()
    work = tempfile.mkdtemp(prefix="officekit-")
    # Default: a hidden folder in the user's home, which the file tools (read_file) can open; /tmp is out of reach.
    out_dir = Path(out_dir or Path.home() / ".cache" / "officekit-previews")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{path.stem}.preview.png"
    try:
        if ext in (".png", ".jpg", ".jpeg", ".webp"):
            shutil.copy(path, target)
            return str(target), 1
        if ext == ".svg":
            subprocess.run(["rsvg-convert", "-o", str(target), str(path)], check=True, timeout=60)
            return str(target), 1
        pdf = to_pdf(path, work) if ext in OFFICE else path
        if pdf.suffix.lower() != ".pdf":
            raise RuntimeError(f"no preview for {ext} files")
        subprocess.run(["pdftoppm", "-r", "55", "-png", "-f", "1", "-l", str(max_pages), str(pdf),
                        os.path.join(work, "page")], check=True, timeout=180)
        pages = sorted(glob.glob(os.path.join(work, "page*.png")))
        if not pages:
            raise RuntimeError("nothing rendered")
        cols = 1 if len(pages) == 1 else 2 if len(pages) <= 4 else 3
        subprocess.run(["montage", *pages, "-tile", f"{cols}x", "-geometry", "+10+10", "-background", "#6b6b6b",
                        str(target)], check=True, timeout=120)
        return str(target), len(pages)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def recalc(path):
    """Store calculated values in an .xlsx (in place), keeping the formulas: LibreOffice opens, recalculates, saves."""
    path = Path(path)
    work = tempfile.mkdtemp(prefix="officekit-recalc-")
    try:
        prof = Path(work) / "lo-profile"   # private LibreOffice profile (no lock shared with other chats)
        subprocess.run(["soffice", f"-env:UserInstallation=file://{prof}", "--headless", "--convert-to", "xlsx",
                        "--outdir", work, str(path)], capture_output=True, text=True, timeout=180)
        out = Path(work) / path.name
        if not out.exists():
            raise RuntimeError("LibreOffice could not recalculate the workbook")
        shutil.copy(out, path)
        return str(path)
    finally:
        shutil.rmtree(work, ignore_errors=True)
