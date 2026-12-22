#!/usr/bin/env bash
# A Workspace folder as a drive on the owner's laptop: Samba on pitwall, reachable over Tailscale only (docs/samba.md).
#
#   sudo bash install.sh                    install or repair; safe to run again
#   sudo bash install.sh --check            only report what differs; changes nothing
#   sudo bash install.sh --show-password    the user name and password to type on the laptop
#   sudo bash install.sh --remove           take Samba off the server again; the shared files stay
#
# Run on pitwall from a copy of this folder. The settings are in the files next to this script: which folder and which
# laptop in smb.conf, what Samba can reach in smbd.service.conf, the login in passwd.
set -uo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
case "${1:-}" in
  "") MODE=apply ;;
  --check) MODE=check ;;
  --show-password) MODE=show ;;
  --remove) MODE=remove ;;
  *) echo "usage: $0 [--check | --show-password | --remove]"; exit 2 ;;
esac
[ "$(id -u)" = 0 ] || { echo "run as root (sudo)"; exit 2; }

# The first version with the December 2026 fixes (CVE-2026-120972: someone else's session can be taken over).
WANT=2:4.19.5+dfsg-4ubuntu9.12
PASSFILE=/etc/pitwall/samba-password      # /etc/pitwall is in the nightly backup, so a rebuild keeps the password
CONF=/etc/samba/smb.conf
ACCOUNTS=/etc/samba/passwd
DROPIN=/etc/systemd/system/smbd.service.d/pitwall.conf

conf() { tr -d '\r' < "$HERE/smb.conf" | sed -n "s/^ *$1 = //p"; }              # one setting from smb.conf
unit() { tr -d '\r' < "$HERE/smbd.service.conf" | sed -n "s/^$1=//p"; }         # one setting from smbd.service.conf
FOLDER=$(conf path)
LOGIN=$(conf "valid users")
ADDRESS=$(conf interfaces | sed 's/^lo //; s|/.*||')
VOLUME=$(unit RequiresMountsFor)
VISIBLE=$(unit BindPaths)
OWNER=$(tr -d '\r' < "$HERE/passwd" | awk -F: -v login="$LOGIN" '$1 == login { print $3 ":" $4 }')

changed=0
drift=0
note()    { printf '  %s\n' "$*"; }
diffs()   { drift=$((drift + 1)); printf '  DRIFT  %s\n' "$*"; }
did()     { changed=$((changed + 1)); printf '  fixed  %s\n' "$*"; }
section() { printf '\n== %s\n' "$*"; }

if [ "$MODE" = show ]; then
  [ -s "$PASSFILE" ] || { echo "no password yet: run install.sh first"; exit 1; }
  printf 'user name  %s\npassword   %s\n' "$LOGIN" "$(cat "$PASSFILE")"
  exit 0
fi

if [ "$MODE" = remove ]; then
  section "removing Samba"
  systemctl disable --now smbd 2>/dev/null
  DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 purge -y -q \
    samba samba-common samba-common-bin smbclient || diffs "the packages could not be removed (see above)"
  rm -f /etc/pitwall/samba-password /etc/samba/passwd /etc/systemd/system/smbd.service.d/pitwall.conf
  rmdir /etc/samba /etc/systemd/system/smbd.service.d 2>/dev/null
  systemctl daemon-reload
  [ -z "$(ss -Hltn 'sport = :445')" ] || diffs "something still listens on port 445: sudo ss -ltnp 'sport = :445'"
  [ "$drift" = 0 ] && end="Samba is off the server. $FOLDER was not touched." || end="$drift problem(s) left."
  printf '\n%s\n' "$end"
  [ "$drift" = 0 ]; exit
fi

# ---------------------------------------------------------------------------------------------------------------------
section "what the drive relies on"
wrong() { if [ "$MODE" = check ]; then diffs "$*"; else drift=$((drift + 1)); printf '  STOP   %s\n' "$*"; fi; }
# every address a settings file names, without localhost
addresses() { grep -oE '[0-9]+(\.[0-9]+){3}' "$HERE/$1" | grep -v '^127\.' | sort -u | paste -sd ' '; }
real=$(readlink -m "$FOLDER")
if ! mountpoint -q "$VOLUME"; then wrong "the Workspace volume is not mounted on $VOLUME"
elif [ "$real" != "$FOLDER" ]; then wrong "$FOLDER is, or passes through, a symlink: it leads to $real"
elif [ ! -d "$FOLDER" ]; then wrong "the folder $FOLDER does not exist"
elif [ "$(stat -c %u:%g "$FOLDER")" != "$OWNER" ]; then
  wrong "$FOLDER belongs to $(stat -c %u:%g "$FOLDER"), but the login $LOGIN is $OWNER (passwd)"
fi
ip -4 -o addr | grep -qF " $ADDRESS/" ||
  wrong "pitwall does not have the Tailscale address $ADDRESS. Tailscale says: $(tailscale ip -4 2>&1 | head -1)"
[[ $FOLDER/ == "$VISIBLE"/* ]] ||
  wrong "smb.conf shares $FOLDER, but smbd.service.conf only lets Samba see $VISIBLE (BindPaths)"
[ "$(addresses smb.conf)" = "$(addresses smbd.service.conf)" ] ||
  wrong "smb.conf has the addresses $(addresses smb.conf), but smbd.service.conf has $(addresses smbd.service.conf)"

version() { dpkg-query -W -f='${db:Status-Status} ${Version}\n' "$1" 2>/dev/null | sed -n 's/^installed //p'; }
patched() { [ -n "$1" ] && dpkg --compare-versions "$1" ge "$WANT"; }
if [ "$MODE" = apply ] && [ "$drift" = 0 ] && ! patched "$(version samba)"; then
  apt-get -q update >/dev/null || note "apt-get update failed, carrying on with the package lists the server has"
  offered=$(apt-cache policy samba | sed -n 's/^ *Candidate: //p')
  patched "$offered" || wrong "Ubuntu offers samba $offered, which is older than $WANT (a security fix)"
fi
if [ "$drift" = 0 ]; then note "folder, owner, addresses: as expected"
elif [ "$MODE" = apply ]; then
  printf '\nStopped, nothing was changed. Fix the above, then run this again (docs/samba.md).\n'; exit 1
fi

section "files"
# put NAME DEST : a file from this folder, 644 root:root
put() {
  local why=
  if [ ! -f "$2" ]; then why=missing
  elif ! cmp -s <(tr -d '\r' < "$HERE/$1") "$2"; then why=content
  elif [ "$(stat -c '%a %U:%G' "$2")" != "644 root:root" ]; then why="mode or owner"; fi
  [ -z "$why" ] && return
  if [ "$MODE" = check ]; then diffs "$2 ($why)"
  else install -D -m 644 -o root -g root <(tr -d '\r' < "$HERE/$1") "$2" && did "$2 ($why)"; fi
}
# Before the package: it starts Samba the moment it is installed, with whatever configuration is there.
put smb.conf $CONF
put passwd $ACCOUNTS
put smbd.service.conf $DROPIN

section "package"
if ! patched "$(version samba)" || [ -z "$(version smbclient)" ]; then
  if [ "$MODE" = check ]; then
    have=$(version samba)
    if patched "$have"; then diffs "smbclient is not installed"
    else diffs "samba is ${have:-not installed}; needed: $WANT or later"; fi
  else
    systemctl daemon-reload
    if out=$(UCF_FORCE_CONFFOLD=1 DEBIAN_FRONTEND=noninteractive \
      apt-get -o DPkg::Lock::Timeout=300 install -y -q --no-install-recommends samba smbclient 2>&1); then
      did "samba $(version samba)"
    else printf '%s\n' "$out" | tail -15; diffs "the installation failed (see above)"; fi
  fi
fi

section "password"
if [ ! -s $PASSFILE ]; then
  if [ "$MODE" = check ]; then diffs "$PASSFILE missing"
  else
    install -D -m 600 -o root -g root /dev/null $PASSFILE
    printf '%s\n' "$(LC_ALL=C tr -dc 'A-HJ-NP-Za-km-z2-9' < /dev/urandom | head -c 24)" > $PASSFILE
    did "$PASSFILE (see it with --show-password)"
  fi
elif [ "$(stat -c '%a %U:%G' $PASSFILE)" != "600 root:root" ]; then
  if [ "$MODE" = check ]; then diffs "$PASSFILE is $(stat -c '%a %U:%G' $PASSFILE), not 600 root:root"
  else chown root:root $PASSFILE; chmod 600 $PASSFILE; did "$PASSFILE mode and owner"; fi
fi

section "service"
running() { [ "$(systemctl is-active smbd 2>/dev/null)" = active ]; }
stale() {   # started before the settings last changed?
  local since
  since=$(systemctl show --timestamp=us+utc -p ExecMainStartTimestamp --value smbd)
  [ -n "$(find $CONF $ACCOUNTS $DROPIN -newermt "$since" 2>/dev/null)" ]
}
if ! running || stale || ! systemctl is-enabled -q smbd 2>/dev/null; then
  if [ "$MODE" = check ]; then diffs "smbd is not running, not enabled at boot, or still has older settings"
  else
    systemctl daemon-reload; systemctl enable -q smbd
    if systemctl restart smbd; then did "smbd restarted"
    else journalctl -u smbd -n 6 -o cat --no-pager | sed 's/^/  /'; diffs "smbd does not start (see above)"; fi
  fi
fi
ss -Hltnp | grep -q " $ADDRESS:445 .*smbd" || diffs "Samba does not listen on $ADDRESS:445"
for s in $(ss -Hltn | awk '{ print $4 }' | grep -E ':(139|445)$'); do
  case $s in "$ADDRESS:445"|127.0.0.1:445|'[::1]:445') ;; *) diffs "something listens on $s" ;; esac
done
[ -z "$(ss -Hlun 'sport = :137 or sport = :138')" ] || diffs "something listens on NetBIOS ports 137/138"

section "sign-in"
signs_in() { PASSWD_FILE=$PASSFILE smbclient //127.0.0.1/pitwall -U "$LOGIN" -c ls >/dev/null 2>&1; }
# smbpasswd looks the login up in /etc/passwd: give it the same private list as smbd has
set_password() {
  printf '%s\n%s\n' "$(cat $PASSFILE)" "$(cat $PASSFILE)" |
    unshare -m sh -c 'mount --bind "$1" /etc/passwd && exec smbpasswd -s -a "$2"' _ $ACCOUNTS "$LOGIN" >/dev/null
}
if ! signs_in; then
  if [ "$MODE" = check ]; then diffs "$LOGIN cannot open the drive with the password in $PASSFILE"
  elif set_password && signs_in; then did "Samba password for $LOGIN"
  else diffs "$LOGIN cannot open the drive with the password in $PASSFILE: see journalctl -u smbd -n 20"; fi
fi

if [ "$MODE" = check ]; then
  [ "$drift" = 0 ] && end="NO DRIFT: the drive is installed and works." || end="$drift difference(s)."
elif [ "$drift" = 0 ]; then
  end="done: $changed change(s). The drive works; for the laptop's side see docs/samba.md.
Its password: sudo bash $HERE/install.sh --show-password"
else end="$changed change(s), $drift problem(s) left."; fi
printf '\n%s\n' "$end"
[ "$drift" = 0 ]
