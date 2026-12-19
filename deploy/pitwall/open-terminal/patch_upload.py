"""Build step: attached files keep their real names.

Open WebUI uploads chat attachments into the Workspace with aiohttp, which percent-encodes the file name ("My letter
(scan).pdf" arrives as "My%20letter%20%28scan%29.pdf"), and Open Terminal 0.19.3 saved that name literally, so the file
and everything made from it (e.g. the OCR's "... (text).docx") got mangled names. Decode it on arrival: the exact inverse
of aiohttp's quoting ("50%.pdf" travels as "50%25.pdf"). Fails the image build if Open Terminal's upload code changed,
so an upgrade can't silently drop the fix."""
import pathlib

p = pathlib.Path("/usr/local/lib/python3.12/site-packages/open_terminal/main.py")
s = p.read_text()
old = '    filename = os.path.basename(file.filename or "upload")\n'
new = ('    # Pitwall (patch_upload.py): Open WebUI percent-encodes upload names; save the real name\n'
       '    filename = os.path.basename(unquote(file.filename or "upload"))\n'
       '    if filename in ("", ".", ".."):\n'
       '        filename = "upload"\n')
assert s.count(old) == 1, "open_terminal/main.py upload_file changed: update patch_upload.py"
assert "from urllib.parse import quote as url_quote, unquote" in s, "open_terminal/main.py imports changed: update patch_upload.py"
p.write_text(s.replace(old, new))
print("upload_file now saves the decoded file name")
