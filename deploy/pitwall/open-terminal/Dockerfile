# Pitwall's Open Terminal: the pinned upstream image plus the fonts real-world documents and graphics need,
# and Tesseract 5 OCR (English, Afrikaans, orientation detection) for `officekit ocr`.
# Upstream ships DejaVu, Carlito/Caladea (Calibri/Cambria metrics), Latin Modern and Noto CJK only.
# Built by `docker compose build open-terminal` on pitwall. To upgrade: change the FROM tag, rebuild, retest.
FROM ghcr.io/open-webui/open-terminal:0.19.3

USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      fonts-liberation2 \
      fonts-inter fonts-roboto fonts-open-sans fonts-lato fonts-montserrat fonts-league-spartan fonts-cantarell \
      fonts-ebgaramond fonts-noto-core fonts-firacode \
      librsvg2-bin \
      tesseract-ocr tesseract-ocr-eng tesseract-ocr-afr tesseract-ocr-osd \
 && rm -rf /var/lib/apt/lists/* \
 && fc-cache -f
# Tesseract's "best" English and Afrikaans models over Debian's "fast" ones (fewer OCR errors; pinned, SHA-256 checked).
COPY get_tessdata.py /tmp/get_tessdata.py
RUN python3 /tmp/get_tessdata.py && rm /tmp/get_tessdata.py
# QR codes for flyers and posters (pure Python).
RUN python3 -m pip install --no-cache-dir "qrcode[pil]==8.2"
# officekit (ours, ./officekit): real 16:9 deck template, empty-placeholder cleanup, a file checker and page previews.
COPY officekit /usr/local/lib/python3.12/site-packages/officekit
RUN printf '#!/bin/sh\nexec python3 -m officekit "$@"\n' > /usr/local/bin/officekit \
 && chmod 755 /usr/local/bin/officekit \
 && python3 -m officekit.pptx_kit --make-template /usr/local/share/officekit/blank-16x9.pptx
# Skills (./skills): the per-format know-how (documents, spreadsheets, presentations, graphics, brand-kits), read by
# the model only when it makes that kind of file, instead of a long always-on prompt. Open Terminal links its own
# skills into each user's home; patch_skills.py makes that include ours (and fails the build if its code changed).
COPY skills /usr/local/lib/python3.12/site-packages/open_terminal/skills/
COPY patch_skills.py /tmp/patch_skills.py
RUN python3 /tmp/patch_skills.py && rm /tmp/patch_skills.py
# Attached files keep their real names (Open WebUI percent-encodes them on the way in; fails the build if upstream changed).
COPY patch_upload.py /tmp/patch_upload.py
RUN python3 /tmp/patch_upload.py && rm /tmp/patch_upload.py

USER user
