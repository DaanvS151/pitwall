#!/bin/bash
# Stands in for docker, systemctl, tailscale, apt-get, dpkg, mountpoint, python3, pip, rsync and sudo in the throwaway
# root of test_bootstrap.py, which installs it under each of those names. Every call is written to /t/calls, and just
# enough is remembered under /t to answer like the real thing. The test can ask for trouble: a call listed in /t/fail
# fails, and at the one in /t/cut the whole run is killed, as when the connection drops.
umask 0
name=${0##*/}; call="$name $*"
if [ "$name" = sudo ]; then export USER=$2; shift 2; exec setpriv --reuid="$USER" --regid="$USER" --init-groups "$@"; fi
echo "${USER:-root} $PWD $call" >> /t/calls
[ -e /t/cut ] && grep -qxF -e "$call" /t/cut && kill -9 0
[ -e /t/fail ] && grep -qxF -e "$call" /t/fail && { echo "stand-in: told to fail" >&2; exit 1; }

case "$call" in
  "dpkg -s "*) [ -e "/t/packages/$2" ] ;;
  "apt-get install -y -q "*) touch "/t/packages/$4" ;;
  "mountpoint -q "*) [ -d "$2" ] ;;
  "rsync "*) mkdir -p "${*: -1}" && cp -a "${*: -2:1}." "${*: -1}" ;;

  "systemctl is-enabled -q "*) [ -e "/t/enabled/$3" ] ;;
  "systemctl enable --now "*) touch "/t/enabled/$3" ;;
  "systemctl disable --now "*) rm -f "/t/enabled/$3" ;;
  "systemctl restart "*|"systemctl daemon-reload") ;;

  "tailscale serve status") cat /t/serve 2>/dev/null ;;
  "tailscale serve --bg --https="*)
    port=${3#--https=}; [ "$port" = 443 ] && port= || port=:$port
    printf 'https://pitwall.example.ts.net%s (tailnet only)\n|-- / proxy %s\n\n' "$port" "$4" >> /t/serve ;;

  "docker inspect -f {{.Config.Image}} "*) cat "/t/containers/$4" 2>/dev/null || { echo; exit 1; } ;;
  "docker inspect -f {{.State.Status}} "*) [ -e "/t/containers/$4" ] && echo running || { echo; exit 1; } ;;
  "docker compose down") rm -f /t/containers/* ;;
  "docker rm -f "*) for c in "${@:3}"; do rm -f "/t/containers/$c"; done ;;
  "docker compose "*)
    [ -f .env ] || { echo "required variable WEBUI_SECRET_KEY is missing a value: set in .env" >&2; exit 1; }
    case "$call" in
      "docker compose restart "*) ;;   # the real one also succeeds when there is no container
      "docker compose up -d"|"docker compose up -d --build "*)   # image, then container_name, as in compose.yaml
        while read -r image container; do
          [ -n "${5:-}" ] && [ "$container" != "$5" ] || echo "$image" > "/t/containers/$container"
        done < <(awk '$1 == "image:" {i = $2} $1 == "container_name:" {print i, $2}' compose.yaml) ;;
      *) echo "stand-in: unknown call: $call" >&2; exit 1 ;;
    esac ;;

  "python3 -m venv "*)   # its python is the real one, seeing only the packages "installed" below
    mkdir -p "$3/bin" "$3/site"; cp "$0" "$3/bin/pip"
    printf '#!/bin/bash\nPYTHONPATH=%s/site exec %s "$@"\n' "$3" "$(cat /t/python)" > "$3/bin/python"
    chmod 755 "$3/bin/python" ;;
  "pip -q install -r "*)
    site=${0%/bin/pip}/site
    while IFS== read -r package _ version; do
      info="${site:?}/${package:?}-$version.dist-info"
      rm -rf "${site:?}/${package:?}"-*; mkdir "$info"
      printf 'Metadata-Version: 2.1\nName: %s\nVersion: %s\n' "$package" "$version" > "$info/METADATA"
    done < "$4" ;;
  *) echo "stand-in: unknown call: $call" >&2; exit 1 ;;
esac
