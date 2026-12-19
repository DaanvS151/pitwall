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

SRV=/srv/pitwall
DASH=/opt/pitwall-dash
U=ubuntu
drift=0
changed=0
note()  { printf '  %s\n' "$*"; }
diffs() { drift=$((drift + 1)); printf '  DRIFT  %s\n' "$*"; }
did()   { changed=$((changed + 1)); printf '  fixed  %s\n' "$*"; }
section() { printf '\n== %s\n' "$*"; }

is_text() { case "$1" in *.png|*.ico|*.jpg|*.jpeg|*.webp|*.gif|*.woff|*.woff2|*.ttf|*.otf|*.pptx|*.potx|*.docx) return 1 ;; esac; return 0; }

# put SRC DEST MODE OWNER:GROUP  - one file, content + mode + owner
put() {
  local src=$1 dest=$2 mode=$3 own=$4 tmp why=""
  tmp=$(mktemp)
  if is_text "$src"; then sed 's/\r$//' "$src" > "$tmp"; else cat "$src" > "$tmp"; fi
  if [ ! -f "$dest" ]; then why="missing"
  else
    cmp -s "$tmp" "$dest" || why="content"
    [ "$(stat -c %a "$dest")" = "$mode" ] || why="${why:+$why, }mode $(stat -c %a "$dest")≠$mode"
    [ "$(stat -c %U:%G "$dest")" = "$own" ] || why="${why:+$why, }owner $(stat -c %U:%G "$dest")≠$own"
  fi
  if [ -n "$why" ]; then
    if [ "$MODE" = check ]; then diffs "$dest ($why)"
    else install -D -m "$mode" -o "${own%:*}" -g "${own#*:}" "$tmp" "$dest"; did "$dest ($why)"; fi
  fi
  rm -f "$tmp"
}

# put_dir SRCDIR DESTDIR OWNER:GROUP [EXEC_GLOB]  - every file under SRCDIR (644, or 755 for EXEC_GLOB matches)
put_dir() {
  local src=$1 dest=$2 own=$3 exe=${4:-} f rel mode
  while IFS= read -r -d '' f; do
    rel=${f#"$src"/}
    mode=644
    [ -n "$exe" ] && case "$rel" in $exe) mode=755 ;; esac
    put "$f" "$dest/$rel" "$mode" "$own"
  done < <(find "$src" -type f -not -path '*/__pycache__/*' -not -name '*.pyc' -print0)
}

# check_perm PATH MODE OWNER:GROUP  - secrets and data: presence + permissions only (never content)
check_perm() {
  local p=$1 mode=$2 own=$3
  if [ ! -e "$p" ]; then diffs "$p missing"; return; fi
  [ "$(stat -c %a "$p")" = "$mode" ] || { if [ "$MODE" = check ]; then diffs "$p mode $(stat -c %a "$p")≠$mode"; else chmod "$mode" "$p"; did "$p mode"; fi; }
  [ "$(stat -c %U:%G "$p")" = "$own" ] || { if [ "$MODE" = check ]; then diffs "$p owner $(stat -c %U:%G "$p")≠$own"; else chown "$own" "$p"; did "$p owner"; fi; }
}

# ---------------------------------------------------------------------------------------------------------------------
section "packages"
for p in age rsync python3 jq unattended-upgrades docker-ce docker-compose-plugin tailscale; do
  dpkg -s "$p" >/dev/null 2>&1 && continue
  if [ "$MODE" = check ]; then diffs "package $p not installed"
  else apt-get install -y -q "$p" >/dev/null && did "package $p"; fi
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
put "$REPO/deploy/pitwall/compose.yaml" $SRV/compose.yaml 644 $U:$U
put "$REPO/deploy/pitwall/image-router/router.py" $SRV/image-router/router.py 644 $U:$U
put "$REPO/deploy/pitwall/search-router/router.py" $SRV/search-router/router.py 644 $U:$U
put "$REPO/deploy/pitwall/open-terminal/Dockerfile" $SRV/open-terminal/Dockerfile 644 $U:$U
put "$REPO/deploy/pitwall/open-terminal/config.toml" $SRV/open-terminal/config.toml 644 $U:$U
put_dir "$REPO/deploy/pitwall/open-terminal/officekit" $SRV/open-terminal/officekit $U:$U
put "$REPO/deploy/pitwall/open-terminal/patch_skills.py" $SRV/open-terminal/patch_skills.py 644 $U:$U
put_dir "$REPO/deploy/pitwall/open-terminal/skills" $SRV/open-terminal/skills $U:$U
put_dir "$REPO/deploy/pitwall/branding/build" $SRV/branding $U:$U

section "secrets (from the backup; checked for presence and permissions only)"
if [ -n "$RESTORE" ]; then
  install -d -m 700 -o $U -g $U $SRV/secrets
  cp -a "$RESTORE/secrets/." $SRV/secrets/ && chown -R $U:$U $SRV/secrets && chmod 644 $SRV/secrets/*
  install -m 600 -o $U -g $U "$RESTORE/.env" $SRV/.env
  install -d -m 755 /etc/pitwall; cp -a "$RESTORE/etc/pitwall/." /etc/pitwall/
  install -d -m 700 /etc/pitwall-dash; cp -a "$RESTORE/etc/pitwall-dash/." /etc/pitwall-dash/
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
check_perm /etc/pitwall-dash 700 root:root
for s in image-router-token openrouter-activity-key openrouter-api-key search-router-token shakedown-wake-token unsloth-api-key; do
  check_perm "/etc/pitwall-dash/$s" 600 root:root
done

section "Workspace volume (40 GB cap)"
if [ "$MODE" = apply ]; then bash "$REPO/infra/pitwall/workspace-volume.sh" | sed 's/^/  /'
else
  mountpoint -q $SRV/data/open-terminal || diffs "Workspace volume not mounted"
  grep -q "^$SRV/workspace.img " /etc/fstab || diffs "Workspace volume missing from /etc/fstab"
  [ -f /etc/systemd/system/docker.service.d/pitwall-workspace.conf ] || diffs "docker drop-in for the Workspace volume missing"
fi

section "data (restored from the backup)"
if [ -n "$RESTORE" ]; then
  ( cd $SRV && docker compose down 2>/dev/null || true )
  rsync -a --numeric-ids "$RESTORE/data/open-webui/" $SRV/data/open-webui/
  rsync -aHAX --numeric-ids "$RESTORE/data/open-terminal/" $SRV/data/open-terminal/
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
put "$REPO/deploy/pitwall/health/pitwall-health.py" /usr/local/sbin/pitwall-health 750 root:root
put "$REPO/deploy/pitwall/health/pitwall-health.service" /etc/systemd/system/pitwall-health.service 644 root:root
put "$REPO/deploy/pitwall/health/pitwall-health.timer" /etc/systemd/system/pitwall-health.timer 644 root:root
put "$REPO/deploy/pitwall/health/mediaserver-watch.py" /usr/local/sbin/mediaserver-watch 750 root:root
put "$REPO/deploy/pitwall/health/mediaserver-watch.service" /etc/systemd/system/mediaserver-watch.service 644 root:root
put "$REPO/deploy/pitwall/health/mediaserver-watch.timer" /etc/systemd/system/mediaserver-watch.timer 644 root:root
put "$REPO/deploy/pitwall/health/health-agent.py" /usr/local/sbin/pitwall-health-agent 750 root:root
put "$REPO/deploy/pitwall/health/health-agent-rules.md" /usr/local/lib/pitwall-health/health-agent-rules.md 644 root:root
put "$REPO/deploy/pitwall/health/health-agent-requirements.txt" /usr/local/lib/pitwall-health/health-agent-requirements.txt 644 root:root
put "$REPO/deploy/pitwall/health/pitwall-health-agent.service" /etc/systemd/system/pitwall-health-agent.service 644 root:root
put "$REPO/deploy/pitwall/health/pitwall-health-agent.timer" /etc/systemd/system/pitwall-health-agent.timer 644 root:root
AGENT_VENV=/opt/pitwall-health-agent/venv
if ! $AGENT_VENV/bin/python -c 'import importlib.metadata as m, sys; sys.exit(m.version("mcp") != "2.3.0")' 2>/dev/null; then
  if [ "$MODE" = check ]; then diffs "health agent venv ($AGENT_VENV, mcp 2.3.0) missing"
  else python3 -m venv $AGENT_VENV && $AGENT_VENV/bin/pip -q install -r /usr/local/lib/pitwall-health/health-agent-requirements.txt && did "health agent venv"; fi
fi
put "$REPO/deploy/pitwall/workspace-firewall/pitwall-workspace-firewall.sh" /usr/local/sbin/pitwall-workspace-firewall.sh 755 root:root
put "$REPO/deploy/pitwall/workspace-firewall/pitwall-workspace-firewall.service" /etc/systemd/system/pitwall-workspace-firewall.service 644 root:root

section "dashboard (/opt/pitwall-dash)"
for f in collect.py local_sources.py oracle_job.py requirements-oracle.txt server.py sources.py README.md; do
  put "$REPO/dashboard/$f" $DASH/$f 644 root:root
done
put_dir "$REPO/dashboard/static" $DASH/static root:root
put "$REPO/dashboard/deploy/pitwall-dash.service" /etc/systemd/system/pitwall-dash.service 644 root:root
if ! $DASH/venv/bin/python -c 'import oci' 2>/dev/null; then
  if [ "$MODE" = check ]; then diffs "dashboard venv (Oracle SDK) missing"
  else python3 -m venv $DASH/venv && $DASH/venv/bin/pip -q install -r $DASH/requirements-oracle.txt && did "dashboard venv"; fi
fi

section "enabled units"
[ "$MODE" = apply ] && [ "$changed" -gt 0 ] && systemctl daemon-reload
for u in pitwall-backup.timer pitwall-health.timer mediaserver-watch.timer pitwall-health-agent.timer pitwall-workspace-firewall.service pitwall-dash.service; do
  systemctl is-enabled -q "$u" 2>/dev/null && continue
  if [ "$MODE" = check ]; then diffs "unit $u not enabled"; else systemctl enable --now "$u" >/dev/null 2>&1 && did "unit $u enabled"; fi
done

section "Tailscale Serve (tailnet-only HTTPS)"
serve=$(tailscale serve status 2>/dev/null)
for want in "443 127.0.0.1:8080" "8443 127.0.0.1:8090"; do
  port=${want%% *}; target=${want#* }
  if [ "$port" = 443 ]; then hit=$(echo "$serve" | grep -A1 -E "ts\.net( |$)" | grep -c "$target")
  else hit=$(echo "$serve" | grep -A1 ":$port" | grep -c "$target"); fi
  [ "$hit" -gt 0 ] && continue
  if [ "$MODE" = check ]; then diffs "Tailscale Serve :$port -> $target missing"
  else tailscale serve --bg --https="$port" "http://$target" >/dev/null && did "Tailscale Serve :$port -> $target"; fi
done

section "containers"
if [ "$MODE" = apply ] && { [ "$changed" -gt 0 ] || [ -n "$RESTORE" ]; }; then
  ( cd $SRV && sudo -u $U docker compose up -d --build 2>&1 | tail -3 | sed 's/^/  /' )
fi
for c in open-webui open-terminal search-router image-router; do
  [ "$(docker inspect -f '{{.State.Status}}' "$c" 2>/dev/null)" = running ] || diffs "container $c not running"
done

printf '\n%s\n' "$( if [ "$MODE" = check ]; then
  [ "$drift" = 0 ] && echo "NO DRIFT: the server matches the repo." || echo "$drift difference(s) between the repo and the server."
else echo "done: $changed change(s); $drift problem(s) left."; fi )"
[ "$drift" = 0 ]
