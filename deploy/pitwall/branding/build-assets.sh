#!/usr/bin/env bash
# Build Pitwall's UI branding files from the brand SVGs.
# Needs rsvg-convert (librsvg2-bin) and ImageMagick (convert). Runs on pitwall:
#   build-assets.sh <assets/brand dir> <output dir>
# Output (mounted read-only over Open WebUI's built-in files by compose.yaml):
#   <out>/static/*            -> /app/build/static/*   (favicons, app icons, splash, logo, manifest)
#   <out>/favicon.png         -> /app/build/favicon.png
#   <out>/models/*.png        -> model avatars (embedded by scripts/owui_config.py)
#   <out>/chat-watermark.png  -> chat background (uploaded by scripts/owui_config.py)
set -euo pipefail
SRC=$1
OUT=$2
INK='#111110'
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$OUT/static" "$OUT/models"

ICON_DARK="$SRC/pitwall-icon-dark.svg"
ICON_LIGHT="$SRC/pitwall-icon-light.svg"
ICON_ROUND="$SRC/derived/icon-round.svg"   # no frame, fits inside a circle: Open WebUI crops favicons round
png() { rsvg-convert -w "$2" -h "$2" "$1" -o "$3"; }              # square render, transparent
on_ink() { # icon scaled to $3 px, centred on an opaque INK square of $2 px
  png "$1" "$3" "$TMP/i.png"
  convert -size "$2x$2" "xc:$INK" "$TMP/i.png" -gravity center -composite "$4"
}
on_clear() { # icon scaled to $3 px, centred on a transparent square of $2 px
  png "$1" "$3" "$TMP/i.png"
  convert -size "$2x$2" xc:none "$TMP/i.png" -gravity center -composite "$4"
}

# Browser: favicons + logo (circle-safe: the sidebar, login page and default avatars crop them round)
png "$ICON_ROUND" 512 "$OUT/static/favicon.png"
png "$ICON_ROUND" 96 "$OUT/static/favicon-96x96.png"
png "$ICON_ROUND" 500 "$OUT/static/logo.png"
for s in 16 32 48; do png "$ICON_ROUND" "$s" "$TMP/f$s.png"; done
convert "$TMP/f16.png" "$TMP/f32.png" "$TMP/f48.png" "$OUT/static/favicon.ico"
cp "$ICON_ROUND" "$OUT/static/favicon.svg"

# Wordmark + stylesheet for the sidebar header (custom.css sits next to this script)
cp "$SRC/pitwall-wordmark-dark.svg" "$OUT/static/pitwall-wordmark-dark.svg"
cp "$(dirname "$0")/custom.css" "$OUT/static/custom.css"
cp "$OUT/static/favicon.png" "$OUT/favicon.png"

# Phone: iOS rounds the corners itself -> opaque square; Android maskable -> icon inside the 80% safe zone
on_ink "$ICON_DARK" 180 180 "$OUT/static/apple-touch-icon.png"
on_ink "$ICON_DARK" 192 154 "$OUT/static/web-app-manifest-192x192.png"
on_ink "$ICON_DARK" 512 410 "$OUT/static/web-app-manifest-512x512.png"

# Loading splash (light / dark theme)
on_clear "$ICON_LIGHT" 500 300 "$OUT/static/splash.png"
on_clear "$ICON_DARK" 500 300 "$OUT/static/splash-dark.png"

# Model avatars and chat background
png "$SRC/derived/avatar-redline.svg" 256 "$OUT/models/avatar-redline.png"
png "$SRC/derived/avatar-slipstream.svg" 256 "$OUT/models/avatar-slipstream.png"
png "$SRC/derived/avatar-scramble.svg" 256 "$OUT/models/avatar-scramble.png"
rsvg-convert -w 2560 -h 1440 "$SRC/derived/chat-watermark.svg" -o "$OUT/chat-watermark.png"

# Install manifest: the phone app is called plain "Pitwall"
cat > "$OUT/static/pitwall.webmanifest" <<JSON
{
  "name": "Pitwall",
  "short_name": "Pitwall",
  "description": "Pitwall, a private AI assistant.",
  "start_url": "/",
  "display": "standalone",
  "background_color": "$INK",
  "theme_color": "$INK",
  "icons": [
    {"src": "/static/web-app-manifest-192x192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
    {"src": "/static/web-app-manifest-512x512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    {"src": "/static/favicon.png", "sizes": "512x512", "type": "image/png", "purpose": "any"}
  ]
}
JSON
ls -la "$OUT" "$OUT/static" "$OUT/models"
