#!/usr/bin/env bash
# Installs Office Sentry on a Linux server, from nothing to the page that creates the first admin:
#
#   curl -fsSLo install.sh https://github.com/JackD99/OfficeSentry/releases/latest/download/install.sh
#   sudo bash install.sh
#
# It asks for the portal's address, a timezone and whether the portal may install updates. Then it installs Docker
# if the server has none, downloads this release's docker-compose.yml, Caddyfile and env.example into
# /opt/officesentry, writes .env from them, starts Office Sentry with automatic HTTPS and prints the one-time link
# that creates the first admin. Nothing can be opened with a default password: there isn't one.
#
# Answers can be given up front instead (a cloud's start-up file does):
#   --domain NAME        the address people open, such as sentry.yourmsp.com
#   --timezone ZONE      such as Europe/London. Left out, it's the server's own
#   --update-button      let administrators install updates from Settings > Updates. This runs the updater
#                        container, which has the Docker socket: as good as root on this server
#   --no-update-button   update by hand instead. What you get if nobody is there to ask
#   --own-proxy          you have a reverse proxy: leave out Caddy, and point yours at http://127.0.0.1:8000
#
# Run again, it finishes an install that was interrupted. It never changes an .env that exists and never updates
# an install: Settings > Updates and v2/docs/updating.md do that.
set -euo pipefail
umask 022

RELEASE=latest  # the release workflow writes the release's own tag here
REPO=https://github.com/JackD99/OfficeSentry
DIR=${OFFICESENTRY_DIR:-/opt/officesentry}

say() { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'Note: %s\n' "$*" >&2; }
stop() { printf '\nStopped: %s\n' "$*" >&2; exit 1; }

usage() { sed -n '2,/^set -euo/{/^set -euo/d;s/^# \{0,1\}//;p;}' "$0"; }

# "https://Sentry.YourMSP.com/" is what people paste. Prints the name alone, or nothing when it isn't one.
clean_domain() {
  local name=${1,,}
  name=${name#http://}; name=${name#https://}; name=${name%%/*}; name=${name%.}
  local label='[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?'
  [[ ${#name} -le 253 && $name =~ ^($label\.)+[a-z]([a-z0-9-]{0,61}[a-z0-9])$ ]] || return 0
  case $name in example.com | *.example.com | yourmsp.com | *.yourmsp.com) return 0 ;; esac
  printf '%s' "$name"
}

good_timezone() {
  [[ $1 =~ ^[A-Za-z][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+)*$ ]] || return 1
  [ ! -d /usr/share/zoneinfo ] || [ -f "/usr/share/zoneinfo/$1" ]
}

server_timezone() {
  local zone
  zone=$(timedatectl show -p Timezone --value 2>/dev/null || cat /etc/timezone 2>/dev/null || true)
  if [ -n "$zone" ] && good_timezone "$zone"; then printf '%s' "$zone"; else printf 'UTC'; fi
}

in_use() { [ -n "$(ss -Hltn "sport = :$1" 2>/dev/null)" ]; }

points_at() { getent ahosts "$1" 2>/dev/null | awk '{print $1}' | sort -u | paste -sd' ' -; }

# This server's address when its own network card has the public one. Never asks an outside service.
own_address() {
  local ip
  ip=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  case $ip in
    '' | 10.* | 192.168.* | 169.254.* | 172.1[6-9].* | 172.2[0-9].* | 172.3[01].* | 100.6[4-9].* | 100.[7-9][0-9].* | 100.1[01][0-9].* | 100.12[0-7].*)
      printf "this server's public address" ;;
    *) printf '%s' "$ip" ;;
  esac
}

check_server() {
  [ "$(uname -s)" = Linux ] || stop "this installs on a Linux server. For a Mac or Windows computer, see \"Try it on your own computer\" in $REPO/blob/main/v2/DEPLOY.md"
  [ "$(id -u)" = 0 ] || stop "it needs to be root, to install Docker and write to $DIR. Run: sudo bash install.sh"
  case $(uname -m) in
    x86_64 | amd64 | aarch64 | arm64) ;;
    *) stop "Office Sentry runs on 64-bit Intel, AMD and Arm servers. This one is $(uname -m)." ;;
  esac
  local memory disk
  memory=$(awk '/^MemTotal/{print int($2 / 1024)}' /proc/meminfo)
  [ "$memory" -ge 3400 ] || warn "this server has ${memory} MB of memory. Office Sentry needs 4 GB for real clients."
  disk=$(df -Pm "$(dirname "$DIR")" | awk 'NR==2{print int($4 / 1024)}')
  [ "$disk" -ge 15 ] || warn "only ${disk} GB of disk is free. Plan for 20 GB for 25 clients."
}

# Anything here already that an install would write over, or take over because Compose gives it the same name.
check_nothing_there() {
  local place
  [ ! -e "$DIR/docker-compose.yml" ] || stop "$DIR has a docker-compose.yml but no .env, so it's half set up by hand. Finish it by hand, or move that file away and run this again."
  command -v docker >/dev/null || return 0
  place=$(docker ps -a --filter label=com.docker.compose.project=officesentry \
    --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null | head -n 1)
  [ -z "$place" ] || stop "Office Sentry is already installed in $place. To update it, use Settings > Updates."
  if docker volume inspect officesentry_officesentry-data >/dev/null 2>&1; then
    stop "an earlier install's data is still on this server (docker volume ls). Put its .env back in $DIR to use it again. Nothing was changed."
  fi
}

check_ports() {
  local port
  if in_use 8000; then stop "something else on this server already uses port 8000, which the portal needs."; fi
  [ "$own_proxy" = no ] || return 0
  for port in 80 443; do
    if in_use "$port"; then
      stop "something else on this server already uses port $port. If that's your own reverse proxy, run this again with --own-proxy. If not, turn it off first."
    fi
  done
}

ask() {  # ask VARIABLE "question"
  local typed  # not "answer": that would hide the caller's own, which this sets
  read -r -p "$2 " typed || stop "no answer."
  printf -v "$1" '%s' "$typed"
}

ask_questions() {
  local answer default
  while [ -z "$domain" ]; do
    ask answer "What address will people open it on, such as sentry.yourmsp.com?"
    domain=$(clean_domain "$answer")
    [ -n "$domain" ] || say "That isn't a domain name of your own. Type the name alone, such as sentry.yourmsp.com."
  done
  default=$(server_timezone)
  while [ -z "$timezone" ]; do
    ask answer "Which timezone, such as Europe/London? [$default]"
    answer=${answer:-$default}
    if good_timezone "$answer"; then timezone=$answer; else say "That isn't a timezone's name. It looks like Europe/London."; fi
  done
  if [ -z "$update_button" ]; then
    say
    say "Should administrators be able to install updates from inside the portal?"
    say "  yes: an Update button in Settings > Updates. A separate container installs signed releases when it's"
    say "       pressed. That container controls Docker, which is as good as root on this server."
    say "  no:  you update by hand on this server. You can turn the button on later."
  fi
  while [ -z "$update_button" ]; do
    ask answer "yes or no?"
    case ${answer,,} in y | yes) update_button=yes ;; n | no) update_button=no ;; esac
  done
}

wait_for_dns() {
  local answer
  [ "$own_proxy" = no ] || return 0
  while [ -z "$(points_at "$domain")" ]; do
    say
    say "$domain isn't in DNS yet. Where your domain's DNS is managed, add an A record for it:"
    say "  $domain  ->  $(own_address)"
    say "Also check that ports 80 and 443 are open to this server. The HTTPS certificate needs both."
    ask answer "Press Enter to look again, or type skip to carry on without it:"
    [ "${answer,,}" != skip ] || return 0
  done
  say "$domain points at $(points_at "$domain")."
}

install_docker() {
  if command -v docker >/dev/null; then
    case $(readlink -f "$(command -v docker)") in
      */snap*) stop "Docker here is the snap, which can't read $DIR. Remove it (sudo snap remove docker) and run this again." ;;
    esac
    if docker compose version >/dev/null 2>&1; then
      docker info >/dev/null 2>&1 || stop "Docker is installed but isn't running. Start it (sudo systemctl start docker) and run this again."
      return 0
    fi
    stop "Docker is here without Docker Compose. Install its Compose plugin (https://docs.docker.com/compose/install/linux/) and run this again."
  fi
  step "Installing Docker"
  command -v apt-get >/dev/null || stop "install Docker first (https://docs.docker.com/engine/install/), then run this again."
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  # Only from the server's own distribution. Debian has no such package yet, and gets Docker's own steps.
  [[ $(apt-cache -q policy docker-compose-v2 2>/dev/null) =~ Candidate:\ [0-9] ]] ||
    stop "this system's own packages don't have Docker Compose. Install Docker first (https://docs.docker.com/engine/install/), then run this again."
  if [ ! -e /etc/docker/daemon.json ]; then  # logs that can't fill the disk
    mkdir -p /etc/docker
    printf '%s\n' '{"log-driver": "local", "log-opts": {"max-size": "20m", "max-file": "5"}, "live-restore": true}' \
      > /etc/docker/daemon.json
  fi
  apt-get install -yq docker.io docker-compose-v2
  systemctl enable --now docker
}

fetch() { curl -fsSL --proto '=https' --tlsv1.2 --retry 5 --retry-connrefused "$@"; }

write_files() {
  local tag=$RELEASE file profiles
  if [ "$tag" = latest ]; then
    tag=$(fetch -I -o /dev/null -w '%{url_effective}' "$REPO/releases/latest")
    tag=${tag##*/}
  fi
  [[ $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[a-z0-9.]+)?$ ]] || stop "couldn't tell which release is the newest."
  step "Downloading Office Sentry ${tag#v}"
  mkdir -p "$DIR"
  work=$(mktemp -d "$DIR/.install-XXXXXX")
  trap 'rm -rf "$work"' EXIT
  for file in docker-compose.yml Caddyfile env.example; do
    fetch -o "$work/$file" "$REPO/releases/download/$tag/$file" || stop "couldn't download $file. Nothing was installed."
  done
  profiles=https
  [ "$own_proxy" = no ] || profiles=
  [ "$update_button" = no ] || profiles=${profiles:+$profiles,}updater
  sed -e "s#^OFFICESENTRY_DOMAIN=.*#OFFICESENTRY_DOMAIN=$domain#" \
    -e "s#^OFFICESENTRY_TIMEZONE=.*#OFFICESENTRY_TIMEZONE=$timezone#" \
    -e "s#^COMPOSE_PROFILES=.*#COMPOSE_PROFILES=$profiles#" "$work/env.example" > "$work/.env"
  for file in "OFFICESENTRY_DOMAIN=$domain" "OFFICESENTRY_TIMEZONE=$timezone" "COMPOSE_PROFILES=$profiles"; do
    grep -qxF "$file" "$work/.env" || stop "the release's env.example isn't what this expects. Nothing was installed."
  done
  chmod 644 "$work/docker-compose.yml" "$work/Caddyfile" "$work/env.example"
  chmod 600 "$work/.env"
  mv "$work/Caddyfile" "$work/env.example" "$DIR/"
  mv "$work/docker-compose.yml" "$DIR/"
  mv "$work/.env" "$DIR/"  # last: an .env here means the other files are too
}

start() {
  cd "$DIR"
  step "Starting Office Sentry. The first time, this takes a minute or two"
  if ! docker compose up -d --quiet-pull; then
    # Like first_admin: the portal's own log can hold the one-time link, so it stays out of a cloud's log.
    [ "$attended" = yes ] || stop "the portal didn't start. On the server, this says why: cd $DIR && sudo docker compose logs web"
    docker compose logs --tail 5 web >&2 || true
    stop "the portal didn't start. The lines above say why. Put it right, then run this again."
  fi
}

first_admin() {  # first_admin [setup-link's options]
  local command="cd $DIR && sudo docker compose exec web python -m officesentry setup-link"
  if [ "$attended" = no ]; then
    # This output ends up in the cloud's logs, and the link makes an administrator: never print it here.
    step "Office Sentry is running"
    say "To create the first admin, run this on the server. It prints a one-time link:"
    say "  $command"
    return 0
  fi
  step "Creating the first admin"
  if docker compose exec -T web python -m officesentry setup-link "$@"; then
    say
    say "Then follow Get started on your home page. To see the link again:"
    say "  $command"
  else
    say "If you've made your admin already, there's nothing left to do here."
  fi
}

main() {
  local domain="" timezone="" update_button="" own_proxy=no attended=yes
  while [ $# -gt 0 ]; do
    case $1 in
      --domain | --timezone)
        [ $# -ge 2 ] || stop "$1 needs a value."
        if [ "$1" = --timezone ]; then
          timezone=$2
        else
          domain=$(clean_domain "$2")
          [ -n "$domain" ] || stop "$2 isn't a domain name of your own, such as sentry.yourmsp.com."
        fi
        shift ;;
      --update-button) update_button=yes ;;
      --no-update-button) update_button=no ;;
      --own-proxy) own_proxy=yes ;;
      -h | --help) usage; exit 0 ;;
      *) stop "$1 isn't an option. --help lists them." ;;
    esac
    shift
  done
  # Piped into bash, standard input is this script: ask at the terminal, if there is one.
  if [ ! -t 0 ]; then
    if [ -t 1 ] && { : < /dev/tty; } 2>/dev/null; then exec < /dev/tty; else attended=no; fi
  fi

  check_server
  if [ -e "$DIR/.env" ]; then
    say "Office Sentry is already set up in $DIR. Its settings stay as they are; this only makes sure it's running."
    install_docker
    start
    first_admin
    return 0
  fi
  check_nothing_there
  check_ports
  if [ -n "$timezone" ] && ! good_timezone "$timezone"; then
    [ "$attended" = no ] || stop "$timezone isn't a timezone's name. It looks like Europe/London."
    warn "$timezone isn't a timezone's name, so this uses UTC. OFFICESENTRY_TIMEZONE in $DIR/.env changes it."
    timezone=UTC
  fi
  if [ "$attended" = yes ]; then
    say "This installs Office Sentry in $DIR."
    say
    ask_questions
    wait_for_dns
  else
    [ -n "$domain" ] || stop "nobody is here to ask, so give the address with --domain."
    timezone=${timezone:-$(server_timezone)}
    update_button=${update_button:-no}
  fi
  install_docker
  write_files
  start
  if [ "$own_proxy" = yes ]; then
    say "Point your reverse proxy at http://127.0.0.1:8000 for $domain."
    first_admin
  elif [ -z "$(points_at "$domain")" ]; then
    first_admin  # DNS was skipped, so waiting wouldn't help
  else
    first_admin --wait 180  # the certificate usually takes a few seconds more
  fi
}

# Last, so that a download cut short runs nothing. One line, because piped into bash there is no more of this script
# to read once standard input is the terminal.
main "$@"; exit
