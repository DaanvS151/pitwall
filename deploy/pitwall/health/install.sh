#!/usr/bin/env bash
# The phone alerts: pitwall-health and its rules, the daily check, and the dashboard's Alerts panel. Touches nothing else:
# no containers, no chat, no data. infra/pitwall/bootstrap.sh installs the same files; its tests compare the two.
#
#   sudo bash deploy/pitwall/health/install.sh --check    what differs; changes nothing
#   sudo bash deploy/pitwall/health/install.sh            install or update, then run it once and show the result
#   sudo bash deploy/pitwall/health/install.sh --undo     put back what was there before the last install
#
# Sends nothing by itself: what the old scripts had already told the phone is taken over as known. (docs/alerts.md)
set -uo pipefail
SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
R=${INSTALL_ROOT:-}                                     # tests only: a folder that stands in for /
STATE=$R/var/lib/pitwall-health
SAVED=$STATE/before-install.tar.gz
OWNER=${INSTALL_OWNER:-root:root}                       # tests only
MODE=apply
case "${1:-}" in
  "") ;; --check) MODE=check ;; --undo) MODE=undo ;;
  *) echo "usage: $0 [--check | --undo]"; exit 2 ;;
esac
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 2; }

FILES=(                                                 # source, destination, mode
  deploy/pitwall/health/incidents.py            /usr/local/lib/pitwall-health/incidents.py            644
  deploy/pitwall/health/health-agent-rules.md   /usr/local/lib/pitwall-health/health-agent-rules.md   644
  deploy/pitwall/health/pitwall-health.py       /usr/local/sbin/pitwall-health                        750
  deploy/pitwall/health/health-agent.py         /usr/local/sbin/pitwall-health-agent                  750
  deploy/pitwall/health/pitwall-health.service  /etc/systemd/system/pitwall-health.service            644
  deploy/pitwall/health/pitwall-health.timer    /etc/systemd/system/pitwall-health.timer              644
  dashboard/alerts.py                           /opt/pitwall-dash/alerts.py                           644
  dashboard/server.py                           /opt/pitwall-dash/server.py                           644
  dashboard/static/index.html                   /opt/pitwall-dash/static/index.html                   644
  dashboard/static/alerts.js                    /opt/pitwall-dash/static/alerts.js                    644
  dashboard/static/dash.js                      /opt/pitwall-dash/static/dash.js                      644
  dashboard/static/app.css                      /opt/pitwall-dash/static/app.css                      644
)
OLD=(/usr/local/sbin/mediaserver-watch /etc/systemd/system/mediaserver-watch.service /etc/systemd/system/mediaserver-watch.timer)

if [ "$MODE" = undo ]; then
  [ -f "$SAVED" ] || { echo "nothing to put back: $SAVED isn't there"; exit 1; }
  systemctl disable --now pitwall-health.timer 2>/dev/null
  for ((i = 0; i < ${#FILES[@]}; i += 3)); do rm -f "$R${FILES[i + 1]}"; done
  tar -xzpf "$SAVED" -C "${R:-/}" || exit 1
  for f in state mediaserver; do [ -f "$STATE/$f.json.old" ] && mv "$STATE/$f.json.old" "$STATE/$f.json"; done
  [ -f "$STATE/alerts.json" ] && mv "$STATE/alerts.json" "$STATE/alerts.json.undone"
  rm -f "$SAVED"
  systemctl daemon-reload
  for t in pitwall-health.timer mediaserver-watch.timer; do [ -f "$R/etc/systemd/system/$t" ] && systemctl enable --now "$t" 2>/dev/null; done
  systemctl restart pitwall-dash
  echo "put back what was there before the last install"
  exit 0
fi

changed=(); dash=0; units=0
for ((i = 0; i < ${#FILES[@]}; i += 3)); do
  src=$SRC/${FILES[i]}; dest=$R${FILES[i + 1]}; mode=${FILES[i + 2]}
  [ -f "$src" ] || { echo "  missing in this copy of the repo: ${FILES[i]}"; exit 2; }
  if ! cmp -s <(sed 's/\r$//' "$src") "$dest" || [ "$(stat -c %a "$dest")" != "$mode" ] || [ "$(stat -c %U:%G "$dest")" != "$OWNER" ]; then
    changed+=("$i")
    case "$dest" in */pitwall-dash/*) dash=1 ;; *.service|*.timer) units=1 ;; esac
  fi
done
old=(); for f in "${OLD[@]}"; do [ -e "$R$f" ] && old+=("$f"); done
topic=$R/etc/pitwall/events-topic

if [ "$MODE" = check ]; then
  n=0
  for i in "${changed[@]}"; do echo "  DRIFT  ${FILES[i + 1]}"; n=$((n + 1)); done
  for f in "${old[@]}"; do echo "  DRIFT  $f is no longer used"; n=$((n + 1)); done
  [ -s "$topic" ] || { echo "  DRIFT  /etc/pitwall/events-topic missing"; n=$((n + 1)); }
  systemctl is-enabled -q pitwall-health.timer 2>/dev/null || { echo "  DRIFT  unit pitwall-health.timer not enabled"; n=$((n + 1)); }
  [ "$n" = 0 ] && echo "  alerts: nothing to do"
  exit $((n > 0))
fi

# The new files have to be valid before anything is replaced.
PYTHONDONTWRITEBYTECODE=1 python3 - "$SRC" <<'PY' || { echo "  not installed: a file in this copy of the repo is damaged"; exit 1; }
import ast, sys
for f in ("deploy/pitwall/health/incidents.py", "deploy/pitwall/health/pitwall-health.py", "deploy/pitwall/health/health-agent.py",
          "dashboard/alerts.py", "dashboard/server.py"):
    ast.parse(open(f"{sys.argv[1]}/{f}", encoding="utf-8").read(), f)
PY

install -d -m 700 "$STATE"
if [ "${#changed[@]}" -gt 0 ] || [ "${#old[@]}" -gt 0 ]; then
  keep=(); for i in "${changed[@]}"; do [ -e "$R${FILES[i + 1]}" ] && keep+=(".${FILES[i + 1]}"); done
  for ((i = 0; i < ${#FILES[@]}; i += 3)); do case " ${changed[*]} " in *" $i "*) ;; *) keep+=(".${FILES[i + 1]}") ;; esac; done
  for f in "${old[@]}"; do keep+=(".$f"); done
  if [ "${#keep[@]}" -gt 0 ]; then
    tar -czpf "$SAVED.new" -C "${R:-/}" "${keep[@]}" && mv "$SAVED.new" "$SAVED" || { echo "  not installed: couldn't save the current files first"; exit 1; }
  fi
fi
for i in "${changed[@]}"; do
  dest=$R${FILES[i + 1]}
  install -d -m 755 "$(dirname "$dest")"
  sed 's/\r$//' "$SRC/${FILES[i]}" > "$dest.new" && chmod "${FILES[i + 2]}" "$dest.new" && chown "$OWNER" "$dest.new" && mv "$dest.new" "$dest" \
    && echo "  fixed  ${FILES[i + 1]}"
done
if [ "${#old[@]}" -gt 0 ]; then                         # MEDIASERVER's watch is part of pitwall-health now
  systemctl disable --now mediaserver-watch.timer 2>/dev/null
  for f in "${old[@]}"; do rm -f "$R$f"; echo "  removed  $f (pitwall-health does this now)"; done
  units=1
fi
if [ ! -s "$topic" ]; then                              # where other machines publish; a secret, like the phone's topic
  install -d -m 755 "$R/etc/pitwall"
  ( umask 077; echo "pitwall-events-$(python3 -c 'import secrets; print(secrets.token_hex(16))')" > "$topic" )
  echo "  fixed  /etc/pitwall/events-topic (new)"
fi
[ "$units" = 1 ] && systemctl daemon-reload
systemctl is-enabled -q pitwall-health.timer 2>/dev/null && [ "$units" = 0 ] || systemctl enable --now pitwall-health.timer 2>/dev/null
[ "$dash" = 1 ] && systemctl restart pitwall-dash && echo "  restarted  the dashboard"
systemctl start pitwall-health.service || { echo "  PROBLEM  installed, but its first run ended with an error: journalctl -u pitwall-health -n 30"; exit 1; }
echo "  alerts: ${#changed[@]} file(s) installed"
exit 0
