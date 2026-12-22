#!/usr/bin/env bash
# Pitwall's host layer as code. Puts every file, service, account and setting the pitwall VM needs in place from this
# repo, idempotently; or, with --check, only reports what differs on the server (a drift check that changes nothing).
#
#   sudo bash infra/pitwall/bootstrap.sh --check                   drift check (safe on the live server)
#   sudo bash infra/pitwall/bootstrap.sh --restore /root/restore    rebuild: install everything + put back secrets and
#                                                                   data from a decrypted backup (docs/rebuild.md)
#   sudo bash infra/pitwall/bootstrap.sh                            install/repair files and services only
#
# Run on the VM from a copy of this repo (Windows line endings are handled). Secrets never come from the repo:
# they come from the decrypted nightly backup (secrets/, .env, etc/pitwall*, see deploy/pitwall/backup/).
# Docker and Tailscale come from infra/oracle/cloud-init.yaml; joining the tailnet is a manual login.
#
# Since 2026-12-22 it restarts or rebuilds only what a changed file needs, and otherwise touches no container. It also
# refuses to put an older Open WebUI on the server. Tests: sudo python3 infra/pitwall/tests/test_bootstrap.py
#
# To add a file: one `put` line in its section. The last word says what must follow a change, if anything:
#   restart:search-router           restart that container (for a file it mounts)
#   restart:pitwall-dash.service    restart that service (for a file it reads when it starts)
#   build:open-terminal             rebuild that image and replace its container (for a file its Dockerfile copies)
#   up                              docker compose up -d (for compose.yaml itself)
# A script that a timer starts needs nothing; a file under /etc/systemd/system gets its daemon-reload by itself.
# A new package also goes in the list under "packages", a new timer or service in the list under "units".
# To remove a file or a unit: delete its lines and add it to RETIRED, under "no longer used".
set -uo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
MODE=apply; RESTORE=
case "${1:-}" in
  --check) MODE=check ;;
  --restore) MODE=apply; RESTORE=${2:?usage: --restore <decrypted backup folder>} ;;
  "") ;;
  *) echo "usage: $0 [--check | --restore DIR]"; exit 2 ;;
esac
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 2; }
# One run at a time: after a lost connection, the first one can still be building. What it started holds the lock too.
if [ "$MODE" = apply ]; then
  exec 9> /run/pitwall-bootstrap.lock
  flock -n 9 || { echo "BUSY, nothing was changed: an earlier run is still working. Wait a few minutes and run this again."; exit 2; }
fi

SRV=/srv/pitwall
DASH=/opt/pitwall-dash
U=ubuntu
CONTAINERS="open-webui open-terminal search-router image-router"
drift=0
changed=0
note()  { printf '  %s\n' "$*"; }
diffs() { drift=$((drift + 1)); printf '  DRIFT  %s\n' "$*"; }
did()   { changed=$((changed + 1)); printf '  fixed  %s\n' "$*"; }
section() { printf '\n== %s\n' "$*"; }

is_text() { case "$1" in *.png|*.ico|*.jpg|*.jpeg|*.webp|*.gif|*.woff|*.woff2|*.ttf|*.otf|*.pptx|*.potx|*.docx) return 1 ;; esac; return 0; }

# later WHAT  - what a changed file needs afterwards (the words above); `follow` does each one once, at the end. It's
# noted on disk until it has worked, so the next run finishes what a cut-off run or a failed build left undone.
DUE=/var/lib/pitwall-bootstrap
declare -A due=()
for f in "$DUE"/*; do [ -e "$f" ] && due[${f##*/}]=1; done
later() { due[$1]=1; [ "$MODE" = check ] || { mkdir -p "$DUE"; : > "$DUE/$1"; }; }

# follow WHAT COMMAND...  - do what is due: follow 'restart:*' docker compose restart  runs it for each such container
follow() {
  local what=$1 w cmd; shift
  for w in $(printf '%s\n' "${!due[@]}" | sort); do
    case "$w" in $what) unset "due[$w]" ;; *) continue ;; esac
    cmd=("$@"); case "$w" in *:*) cmd+=("${w#*:}") ;; esac
    if [ "$MODE" = check ]; then note "a normal run would then do: ${cmd[*]}"; continue; fi
    note "${cmd[*]}"
    ( cd $SRV && "${cmd[@]}" 2>&1 | tail -3 | sed 's/^/    /' ) && rm -f "${DUE:?}/${w:?}"
  done
}

# put SRC DEST MODE OWNER:GROUP [WHAT]  - one file, content + mode + owner; WHAT must follow a change
put() {
  local src=$1 dest=$2 mode=$3 own=$4 what=${5:-} tmp why=""
  tmp=$(mktemp)
  if is_text "$src"; then sed 's/\r$//' "$src" > "$tmp"; else cat "$src" > "$tmp"; fi || {   # never install half a file
    diffs "$dest left as it was: couldn't copy ${src#"$REPO"/} (not in this copy of the repo, or the disk is full)"
    rm -f "$tmp"; return; }
  if [ ! -f "$dest" ]; then why="missing"
  else
    cmp -s "$tmp" "$dest" || why="content"
    [ "$(stat -c %a "$dest")" = "$mode" ] || why="${why:+$why, }mode $(stat -c %a "$dest")≠$mode"
    [ "$(stat -c %U:%G "$dest")" = "$own" ] || why="${why:+$why, }owner $(stat -c %U:%G "$dest")≠$own"
  fi
  if [ -n "$why" ]; then
    case "$dest" in /etc/systemd/system/*) later daemon-reload ;; esac
    [ -z "$what" ] || later "$what"
    if [ "$MODE" = check ]; then diffs "$dest ($why)"
    elif install -D -m "$mode" -o "${own%:*}" -g "${own#*:}" "$tmp" "$dest"; then did "$dest ($why)"
    else diffs "$dest not installed"; fi
  fi
  rm -f "$tmp"
}

# put_dir SRCDIR DESTDIR OWNER:GROUP [EXEC_GLOB] [WHAT]  - every file under SRCDIR (644, or 755 for EXEC_GLOB matches)
put_dir() {
  local src=$1 dest=$2 own=$3 exe=${4:-} what=${5:-} f rel mode
  [ -d "$src" ] || { diffs "$dest left as it was: ${src#"$REPO"/} is not in this copy of the repo"; return; }
  while IFS= read -r -d '' f; do
    rel=${f#"$src"/}
    mode=644
    [ -n "$exe" ] && case "$rel" in $exe) mode=755 ;; esac
    put "$f" "$dest/$rel" "$mode" "$own" "$what"
  done < <(find "$src" -type f -not -path '*/__pycache__/*' -not -name '*.pyc' -print0)
}

# retire NAME  - a unit of ours that is no longer used (stop, disable, delete), or one other file by its full path
retire() {
  local f=${1:?}; [[ $f = /* ]] || f=/etc/systemd/system/$f
  [ -e "$f" ] || return 0
  unset "due[restart:$1]"   # a restart that never worked must not be tried for ever
  case "$f" in /etc/systemd/system/*) later daemon-reload ;; esac
  if [ "$MODE" = check ]; then diffs "$f no longer used"
  elif [ "$f" != "$1" ] && ! systemctl disable --now "$1" >/dev/null 2>&1; then diffs "unit $1 not stopped, so not removed"
  elif rm -f "${f:?}" "${DUE:?}/restart:$1"; then did "$f removed (no longer used)"
  else diffs "$f not removed"; fi
}

# venv DIR REQUIREMENTS NAME  - a Python venv holding exactly the pinned versions (name==version, one a line)
venv() {
  "$1/bin/python" -c 'import importlib.metadata as m, sys
for line in open(sys.argv[1]):
    name, _, version = line.strip().partition("==")
    if version and m.version(name) != version: sys.exit(1)' "$2" 2>/dev/null && return 0
  if [ "$MODE" = check ]; then diffs "$3 venv ($1) missing or not at the pinned versions"
  elif python3 -m venv "$1" && "$1/bin/pip" -q install -r "$2"; then did "$3 venv"
  else diffs "$3 venv not installed"; fi
}

# check_perm PATH MODE OWNER:GROUP  - secrets and data: presence + permissions only (never content)
check_perm() {
  local p=$1 mode=$2 own=$3
  if [ ! -e "$p" ]; then diffs "$p missing"; return; fi
  [ "$(stat -c %a "$p")" = "$mode" ] || { if [ "$MODE" = check ]; then diffs "$p mode $(stat -c %a "$p")≠$mode"; else chmod "$mode" "$p"; did "$p mode"; fi; }
  [ "$(stat -c %U:%G "$p")" = "$own" ] || { if [ "$MODE" = check ]; then diffs "$p owner $(stat -c %U:%G "$p")≠$own"; else chown "$own" "$p"; did "$p owner"; fi; }
}

# ---------------------------------------------------------------------------------------------------------------------
section "Open WebUI version"
# An older Open WebUI can't open a database that a newer one has upgraded (0.14.1 doesn't start on 0.14.3's). So stop,
# before anything is changed, if the repo's is older than the server's or, for a restore, than the backup's.
owui() { sed -nE 's|^( *image: *)?ghcr\.io/open-webui/open-webui:v?([0-9.]+).*|\2|p'; }
want=$(owui < "$REPO/deploy/pitwall/compose.yaml")
if [ -z "$RESTORE" ]; then
  who="this server runs"
  image=$(docker inspect -f '{{.Config.Image}}' open-webui 2>/dev/null || cat $SRV/compose.yaml 2>/dev/null)
elif [ -f "$RESTORE/compose.yaml" ]; then who="the backup in $RESTORE has"; image=$(cat "$RESTORE/compose.yaml")
else echo "REFUSED, nothing was changed: $RESTORE isn't a decrypted backup (it has no compose.yaml)."; exit 2; fi
have=$(owui <<< "$image")
if [ -n "$image" ] && { [ -z "$have" ] || [ "$(printf '%s\n' "$have" "$want" | sort -V | tail -1)" != "$want" ]; }; then
  why="this copy of the repo has Open WebUI ${want:-(no version found)}, but $who ${have:-a version without a number}"
  if [ "$MODE" = check ]; then diffs "$why: a normal run refuses"
  else
    printf '%s\n' "REFUSED, nothing was changed: $why." \
      "An older Open WebUI can't open a database that a newer one has upgraded: the chat would stay down." \
      "Get the newest repo, or correct the image line in deploy/pitwall/compose.yaml, and run this again."
    exit 2
  fi
fi

section "packages"
for p in age rsync python3 python3-venv jq unattended-upgrades docker-ce docker-compose-plugin tailscale; do
  dpkg -s "$p" >/dev/null 2>&1 && continue
  if [ "$MODE" = check ]; then diffs "package $p not installed"
  else apt-get install -y -q "$p" >/dev/null && did "package $p" || diffs "package $p not installed"; fi
done
grep -q 'Unattended-Upgrade "1"' /etc/apt/apt.conf.d/20auto-upgrades 2>/dev/null || {
  if [ "$MODE" = check ]; then diffs "unattended-upgrades not enabled"
  else printf 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n' > /etc/apt/apt.conf.d/20auto-upgrades; did "unattended-upgrades enabled"; fi; }
# reboot at 02:00 UTC when an update needs it; updates install at 01:30 UTC (2026-12-19)
put "$REPO/infra/pitwall/apt/52pitwall-auto-reboot" /etc/apt/apt.conf.d/52pitwall-auto-reboot 644 root:root
put "$REPO/infra/pitwall/apt/apt-daily-upgrade.timer.conf" /etc/systemd/system/apt-daily-upgrade.timer.d/pitwall.conf 644 root:root

section "backup pull account (MEDIASERVER, read-only SFTP)"
if ! id pitbackup >/dev/null 2>&1; then
  if [ "$MODE" = check ]; then diffs "user pitbackup missing"; else useradd --system --create-home --shell /bin/sh pitbackup; did "user pitbackup"; fi
fi
if id pitbackup >/dev/null 2>&1; then
  if [ "$MODE" = apply ]; then install -d -m 700 -o pitbackup -g pitbackup /home/pitbackup/.ssh; install -d -m 750 -o root -g pitbackup /srv/pitwall-backups; fi
  put "$REPO/infra/pitwall/pitbackup.authorized_keys" /home/pitbackup/.ssh/authorized_keys 600 pitbackup:pitbackup
  check_perm /srv/pitwall-backups 750 root:pitbackup
fi

section "stack files (/srv/pitwall)"
[ "$MODE" = apply ] && install -d -m 755 -o $U -g $U $SRV $SRV/data
put "$REPO/deploy/pitwall/compose.yaml" $SRV/compose.yaml 644 $U:$U up
put "$REPO/deploy/pitwall/image-router/router.py" $SRV/image-router/router.py 644 $U:$U restart:image-router
put "$REPO/deploy/pitwall/search-router/router.py" $SRV/search-router/router.py 644 $U:$U restart:search-router
put "$REPO/deploy/pitwall/open-terminal/config.toml" $SRV/open-terminal/config.toml 644 $U:$U restart:open-terminal
# the Workspace's Dockerfile and everything it copies (a test checks that none is forgotten)
put "$REPO/deploy/pitwall/open-terminal/Dockerfile" $SRV/open-terminal/Dockerfile 644 $U:$U build:open-terminal
put "$REPO/deploy/pitwall/open-terminal/get_tessdata.py" $SRV/open-terminal/get_tessdata.py 644 $U:$U build:open-terminal
put_dir "$REPO/deploy/pitwall/open-terminal/officekit" $SRV/open-terminal/officekit $U:$U "" build:open-terminal
put_dir "$REPO/deploy/pitwall/open-terminal/skills" $SRV/open-terminal/skills $U:$U "" build:open-terminal
put "$REPO/deploy/pitwall/open-terminal/patch_skills.py" $SRV/open-terminal/patch_skills.py 644 $U:$U build:open-terminal
put "$REPO/deploy/pitwall/open-terminal/patch_upload.py" $SRV/open-terminal/patch_upload.py 644 $U:$U build:open-terminal
# branding: Open WebUI mounts favicon.png and static/; scripts/owui_config.py sends the other two over from the repo
put "$REPO/deploy/pitwall/branding/build/favicon.png" $SRV/branding/favicon.png 644 $U:$U restart:open-webui
put_dir "$REPO/deploy/pitwall/branding/build/static" $SRV/branding/static $U:$U "" restart:open-webui
put "$REPO/deploy/pitwall/branding/build/chat-watermark.png" $SRV/branding/chat-watermark.png 644 $U:$U
put_dir "$REPO/deploy/pitwall/branding/build/models" $SRV/branding/models $U:$U

section "secrets (from the backup; checked for presence and permissions only)"
# a restore that can't put everything back stops, before it starts a chat with half its data
stopped() { printf '\nSTOPPED: %s.\nThe chat was not started. Put that right, then run the same command again.\n' "$1"; exit 1; }
if [ -n "$RESTORE" ]; then
  install -d -m 700 -o $U -g $U $SRV/secrets
  cp -a "$RESTORE/secrets/." $SRV/secrets/ && chown -R $U:$U $SRV/secrets && chmod 644 $SRV/secrets/* &&
    install -m 600 -o $U -g $U "$RESTORE/.env" $SRV/.env &&
    install -d -m 755 /etc/pitwall && cp -a "$RESTORE/etc/pitwall/." /etc/pitwall/ &&
    install -d -m 700 /etc/pitwall-dash && cp -a "$RESTORE/etc/pitwall-dash/." /etc/pitwall-dash/ ||
    stopped "not every secret could be put back from $RESTORE (see above)"
  later up; later restart:pitwall-dash.service   # both read their secrets when they start
  did "secrets restored from $RESTORE"
fi
check_perm $SRV/.env 600 $U:$U
check_perm $SRV/secrets 700 $U:$U
for s in exa-api-key image-router-token keenable-api-key open-terminal-key openrouter-api-key search-router-token; do
  check_perm "$SRV/secrets/$s" 644 $U:$U
done
for s in shakedown-token openwebui-agent-key; do   # the daily health agent's (root only)
  check_perm "$SRV/secrets/$s" 600 root:root
done
put "$REPO/infra/pitwall/backup-recipient.txt" /etc/pitwall/backup-recipient.txt 644 root:root
check_perm /etc/pitwall/alerts-topic 600 root:root
if [ ! -s /etc/pitwall/events-topic ] && [ "$MODE" = apply ]; then   # where other machines send their messages; as secret as the phone's
  ( umask 077; echo "pitwall-events-$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')" > /etc/pitwall/events-topic )
  did "/etc/pitwall/events-topic (new)"
fi
check_perm /etc/pitwall/events-topic 600 root:root
check_perm /etc/pitwall-dash 700 root:root
for s in image-router-token openrouter-activity-key openrouter-api-key search-router-token shakedown-wake-token unsloth-api-key; do
  check_perm "/etc/pitwall-dash/$s" 600 root:root
done

section "Workspace volume (40 GB cap)"
if [ "$MODE" = apply ]; then
  bash "$REPO/infra/pitwall/workspace-volume.sh" 2>&1 | sed 's/^/  /' || diffs "the Workspace volume (see above)"
else
  mountpoint -q $SRV/data/open-terminal || diffs "Workspace volume not mounted"
  grep -q "^$SRV/workspace.img " /etc/fstab || diffs "Workspace volume missing from /etc/fstab"
  [ -f /etc/systemd/system/docker.service.d/pitwall-workspace.conf ] || diffs "docker drop-in for the Workspace volume missing"
fi

section "data (restored from the backup)"
if [ -n "$RESTORE" ]; then
  mountpoint -q $SRV/data/open-terminal || stopped "the Workspace volume isn't there (see above)"
  # never put data under a running chat: `down` fails if .env misses a key, so then remove the containers by name
  ( cd $SRV && docker compose down ) >/dev/null 2>&1 || docker rm -f $CONTAINERS >/dev/null 2>&1
  # a hard stop leaves the old databases' journals; beside the restored ones they would bring newer data back
  rm -f $SRV/data/open-webui/{webui.db,vector_db/chroma.sqlite3}-{wal,shm,journal}
  rsync -a --numeric-ids "$RESTORE/data/open-webui/" $SRV/data/open-webui/ &&
    rsync -aHAX --numeric-ids "$RESTORE/data/open-terminal/" $SRV/data/open-terminal/ ||
    stopped "not all data could be put back from $RESTORE (see above)"
  for d in image-router search-router; do [ -d "$RESTORE/data/$d" ] && rsync -a "$RESTORE/data/$d/" $SRV/data/$d/; done
  if [ -f "$RESTORE/state/pitwall-dash/engine-days.json" ]; then   # the dashboard's Redline history
    install -d -m 700 /var/lib/private && install -d -m 755 /var/lib/private/pitwall-dash
    install -m 644 "$RESTORE/state/pitwall-dash/engine-days.json" /var/lib/private/pitwall-dash/engine-days.json
  fi
  did "data restored from $RESTORE"
fi
for d in open-webui image-router search-router; do
  if [ -d $SRV/data/$d ]; then [ "$(stat -c %U:%G $SRV/data/$d)" = root:root ] || diffs "$SRV/data/$d not owned by root"
  elif [ "$MODE" = apply ]; then install -d -m 755 $SRV/data/$d; did "$SRV/data/$d"
  else diffs "$SRV/data/$d missing"; fi
done

section "host services"
put "$REPO/deploy/pitwall/backup/pitwall-backup.sh" /usr/local/sbin/pitwall-backup 750 root:root
put "$REPO/deploy/pitwall/backup/pitwall-backup.service" /etc/systemd/system/pitwall-backup.service 644 root:root
put "$REPO/deploy/pitwall/backup/pitwall-backup.timer" /etc/systemd/system/pitwall-backup.timer 644 root:root
# the phone alerts; deploy/pitwall/health/install.sh installs the same files on their own (docs/alerts.md)
put "$REPO/deploy/pitwall/health/incidents.py" /usr/local/lib/pitwall-health/incidents.py 644 root:root
put "$REPO/deploy/pitwall/health/pitwall-health.py" /usr/local/sbin/pitwall-health 750 root:root
put "$REPO/deploy/pitwall/health/pitwall-health.service" /etc/systemd/system/pitwall-health.service 644 root:root
put "$REPO/deploy/pitwall/health/pitwall-health.timer" /etc/systemd/system/pitwall-health.timer 644 root:root
put "$REPO/deploy/pitwall/health/health-agent.py" /usr/local/sbin/pitwall-health-agent 750 root:root
put "$REPO/deploy/pitwall/health/health-agent-rules.md" /usr/local/lib/pitwall-health/health-agent-rules.md 644 root:root
put "$REPO/deploy/pitwall/health/health-agent-requirements.txt" /usr/local/lib/pitwall-health/health-agent-requirements.txt 644 root:root
put "$REPO/deploy/pitwall/health/pitwall-health-agent.service" /etc/systemd/system/pitwall-health-agent.service 644 root:root
put "$REPO/deploy/pitwall/health/pitwall-health-agent.timer" /etc/systemd/system/pitwall-health-agent.timer 644 root:root
venv /opt/pitwall-health-agent/venv "$REPO/deploy/pitwall/health/health-agent-requirements.txt" "health agent"
put "$REPO/deploy/pitwall/workspace-firewall/pitwall-workspace-firewall.sh" /usr/local/sbin/pitwall-workspace-firewall.sh 755 root:root restart:pitwall-workspace-firewall.service
put "$REPO/deploy/pitwall/workspace-firewall/pitwall-workspace-firewall.service" /etc/systemd/system/pitwall-workspace-firewall.service 644 root:root restart:pitwall-workspace-firewall.service

section "dashboard (/opt/pitwall-dash)"
for f in server.py sources.py local_sources.py alerts.py; do   # loaded when the service starts
  put "$REPO/dashboard/$f" $DASH/$f 644 root:root restart:pitwall-dash.service
done
for f in collect.py oracle_job.py requirements-oracle.txt README.md; do
  put "$REPO/dashboard/$f" $DASH/$f 644 root:root
done
put_dir "$REPO/dashboard/static" $DASH/static root:root   # read from disk for every page
put "$REPO/dashboard/deploy/pitwall-dash.service" /etc/systemd/system/pitwall-dash.service 644 root:root restart:pitwall-dash.service
venv $DASH/venv "$REPO/dashboard/requirements-oracle.txt" "dashboard (Oracle SDK)"

section "no longer used"
# Units by name (a timer before its service), other files by full path, never a folder. Also delete their lines above
# and their name under "units". Example: RETIRED=(old.timer old.service /usr/local/sbin/old /var/lib/old/state.json)
# 2026-12-22: pitwall-health watches MEDIASERVER itself now.
RETIRED=(mediaserver-watch.timer mediaserver-watch.service /usr/local/sbin/mediaserver-watch)
for r in "${RETIRED[@]}"; do retire "$r"; done

section "units"
follow daemon-reload systemctl daemon-reload
follow 'restart:*.service' systemctl restart
for u in pitwall-backup.timer pitwall-health.timer pitwall-health-agent.timer pitwall-workspace-firewall.service pitwall-dash.service; do
  systemctl is-enabled -q "$u" 2>/dev/null && continue
  if [ "$MODE" = check ]; then diffs "unit $u not enabled"; else systemctl enable --now "$u" >/dev/null 2>&1 && did "unit $u enabled" || diffs "unit $u not enabled"; fi
done

section "Tailscale Serve (tailnet-only HTTPS)"
serve=$(tailscale serve status 2>/dev/null)
for want in "443 127.0.0.1:8080" "8443 127.0.0.1:8090"; do
  port=${want%% *}; target=${want#* }
  if [ "$port" = 443 ]; then hit=$(echo "$serve" | grep -A1 -E "ts\.net( |$)" | grep -c "$target")
  else hit=$(echo "$serve" | grep -A1 ":$port" | grep -c "$target"); fi
  [ "$hit" -gt 0 ] && continue
  if [ "$MODE" = check ]; then diffs "Tailscale Serve :$port -> $target missing"
  else tailscale serve --bg --https="$port" "http://$target" >/dev/null && did "Tailscale Serve :$port -> $target" || diffs "Tailscale Serve :$port -> $target missing"; fi
done

section "the Workspace as a drive (docs/samba.md)"
# Only where it has been set up: then its password is in /etc/pitwall, and in the backup, so a rebuild brings it back.
if [ ! -s /etc/pitwall/samba-password ]; then note "not set up on this server"
else
  how=; [ "$MODE" = check ] && how=--check
  bash "$REPO/deploy/pitwall/samba/install.sh" $how | sed 's/^/  /'
  [ "${PIPESTATUS[0]}" = 0 ] || diffs "the drive (see above)"
fi

section "containers"
# restarts first: right after an `up`, Open WebUI can be in the middle of a database migration
follow 'restart:*' sudo -u $U docker compose restart
follow 'build:*' sudo -u $U docker compose up -d --build
follow up sudo -u $U docker compose up -d
for c in $CONTAINERS; do
  [ "$(docker inspect -f '{{.State.Status}}' "$c" 2>/dev/null)" = running ] || diffs "container $c not running (to start it: cd $SRV && docker compose up -d)"
done
for f in "$DUE"/*; do [ -e "$f" ] && diffs "not done yet: ${f##*/} (the next normal run tries again)"; done

printf '\n%s\n' "$( if [ "$MODE" = check ]; then
  [ "$drift" = 0 ] && echo "NO DRIFT: the server matches the repo." || echo "$drift difference(s) between the repo and the server."
else echo "done: $changed change(s); $drift problem(s) left."; fi )"
[ "$drift" = 0 ]
