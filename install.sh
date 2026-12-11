#!/bin/sh
# cmdpost installer: one command turns a Linux machine (or WSL2 / small VM) into a
# command post you control from the Claude app, reachable only over Tailscale.
#
#   curl -fsSL https://github.com/claude-command-center/support-backdoor/releases/latest/download/install.sh \
#     | sudo sh -s -- --name cmdpost-acme --admins you@company.com --ts-key tskey-auth-...
#
# Options:
#   --name NAME            box name (tailnet machine + Claude session)   [cmdpost-<hostname>]
#   --admins a@x,b@y       tailnet logins allowed to open sessions       (required)
#   --ts-key KEY           Tailscale auth key (or env TS_AUTHKEY); removed from disk after join
#   --tags tag:a,tag:b     Tailscale tags to advertise                    [tag:cmdpost]
#   --ttl HOURS            max session length                             [4]
#   --ssh-principals u,v   users the box may get SSH certs for            [none]
#   --addons a,b           add-ons to install (see addons/)               [none]
#   --extensions id,id     browser extensions to force-install            [none]
#   --version vX.Y.Z       release to install                             [latest]
#   --sha256 HASH          expected sha256 of the release tarball (pin it)
#   --repo OWNER/REPO      GitHub repo with the releases                  [claude-command-center/support-backdoor]
#   --dir PATH             install directory                              [/opt/cmdpost]
#   --source PATH          install from a local checkout instead of a release
#   --no-start             install only, do not start
#   --update               update an existing install (keeps .env and data)
set -eu

REPO="${CMDPOST_REPO:-claude-command-center/support-backdoor}"
DIR=/opt/cmdpost
VERSION=latest
NAME=""; ADMINS=""; TS_KEY="${TS_AUTHKEY:-}"; TAGS="tag:cmdpost"; TTL=4; PRINCIPALS=""; ADDONS=""; EXTENSIONS=""
SHA=""; SOURCE=""; START=1; UPDATE=0

say()  { printf '%s\n' "$*"; }
step() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
die()  { printf '\033[31merror:\033[0m %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
  case "$1" in
    --name) NAME="$2"; shift 2 ;;
    --admins) ADMINS="$2"; shift 2 ;;
    --ts-key) TS_KEY="$2"; shift 2 ;;
    --tags) TAGS="$2"; shift 2 ;;
    --ttl) TTL="$2"; shift 2 ;;
    --ssh-principals) PRINCIPALS="$2"; shift 2 ;;
    --addons) ADDONS="$2"; shift 2 ;;
    --extensions) EXTENSIONS="$2"; shift 2 ;;
    --version) VERSION="$2"; shift 2 ;;
    --sha256) SHA="$2"; shift 2 ;;
    --repo) REPO="$2"; shift 2 ;;
    --dir) DIR="$2"; shift 2 ;;
    --source) SOURCE="$2"; shift 2 ;;
    --no-start) START=0; shift ;;
    --update) UPDATE=1; shift ;;
    -h|--help) sed -n '2,26p' "$0" 2>/dev/null || true; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "run as root (pipe to 'sudo sh -s -- ...')"
case "$NAME" in ""|[a-z0-9]*) ;; *) die "--name: lowercase letters, digits and dashes only" ;; esac
[ -n "$NAME" ] || NAME="cmdpost-$(hostname -s | tr 'A-Z_' 'a-z-')"
printf '%s' "$NAME" | grep -Eq '^[a-z0-9][a-z0-9-]{0,62}$' || die "--name: lowercase letters, digits and dashes only"
if [ $UPDATE -eq 0 ] && [ ! -f "$DIR/.env" ]; then
  [ -n "$ADMINS" ] || die "--admins is required (tailnet login(s) allowed to open sessions)"
fi

# ---------------------------------------------------------------- host checks + dependencies
step "Checking the host"
IS_WSL=0; grep -qi microsoft /proc/version 2>/dev/null && IS_WSL=1
[ "$(uname -m)" = "x86_64" ] || [ "$(uname -m)" = "aarch64" ] || die "unsupported CPU $(uname -m)"
pkg_install() {
  if command -v apt-get >/dev/null; then apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "$@" >/dev/null
  elif command -v dnf >/dev/null; then dnf install -y -q "$@"
  elif command -v yum >/dev/null; then yum install -y -q "$@"
  elif command -v apk >/dev/null; then apk add --no-cache "$@" >/dev/null
  elif command -v zypper >/dev/null; then zypper -q install -y "$@"
  else die "no supported package manager: install $* by hand"; fi
}
missing=""
for b in curl jq tar openssl; do command -v $b >/dev/null || missing="$missing $b"; done
[ -z "$missing" ] || { say "installing:$missing"; pkg_install $missing ca-certificates; }

if ! command -v docker >/dev/null; then
  step "Installing Docker Engine (get.docker.com)"
  curl -fsSL https://get.docker.com -o /tmp/get-docker.sh
  sh /tmp/get-docker.sh >/tmp/get-docker.log 2>&1 || { tail -20 /tmp/get-docker.log >&2; die "Docker install failed"; }
  rm -f /tmp/get-docker.sh /tmp/get-docker.log
fi
if [ "$(ps -p 1 -o comm= 2>/dev/null)" = "systemd" ]; then
  systemctl enable --now docker >/dev/null 2>&1 || true
elif [ $IS_WSL -eq 1 ]; then
  die "WSL without systemd: add '[boot]\\nsystemd=true' to /etc/wsl.conf, run 'wsl --shutdown' and retry (install.ps1 does this)"
fi
docker info >/dev/null 2>&1 || die "Docker is installed but not running"
docker compose version >/dev/null 2>&1 || pkg_install docker-compose-plugin
say "docker $(docker version --format '{{.Server.Version}}'), $( [ $IS_WSL -eq 1 ] && echo WSL2 || echo native)"

# ---------------------------------------------------------------- fetch + verify
step "Getting cmdpost ($( [ -n "$SOURCE" ] && echo "local source $SOURCE" || echo "$VERSION"))"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
if [ -n "$SOURCE" ]; then
  [ -f "$SOURCE/compose.yaml" ] || die "--source $SOURCE is not a cmdpost checkout"
  mkdir -p "$WORK/src"
  (cd "$SOURCE" && tar --exclude=.git --exclude=.env --exclude=state -cf - .) | (cd "$WORK/src" && tar -xf -)
  SRC="$WORK/src"
else
  if [ "$VERSION" = latest ]; then
    VERSION="$(curl -fsSL "https://api.github.com/repos/$REPO/releases/latest" | jq -r .tag_name)"
    [ -n "$VERSION" ] && [ "$VERSION" != null ] || die "could not find the latest release of $REPO"
  fi
  base="https://github.com/$REPO/releases/download/$VERSION"
  tgz="cmdpost-$VERSION.tar.gz"
  curl -fsSL "$base/$tgz" -o "$WORK/$tgz" || die "download failed: $base/$tgz"
  curl -fsSL "$base/SHA256SUMS" -o "$WORK/SHA256SUMS" || die "download failed: SHA256SUMS"
  got="$(sha256sum "$WORK/$tgz" | cut -d' ' -f1)"
  want="$(grep " $tgz\$" "$WORK/SHA256SUMS" | cut -d' ' -f1)"
  [ "$got" = "$want" ] || die "checksum mismatch for $tgz"
  if [ -n "$SHA" ]; then [ "$got" = "$SHA" ] || die "tarball sha256 $got does not match the pinned --sha256"; fi
  say "sha256 ok: $got"
  tar -xzf "$WORK/$tgz" -C "$WORK"
  SRC="$WORK/cmdpost-$VERSION"
fi

# ---------------------------------------------------------------- install files
step "Installing to $DIR"
mkdir -p "$DIR"
# Replace code, keep .env and state/.
find "$DIR" -mindepth 1 -maxdepth 1 ! -name .env ! -name state -exec rm -rf {} +
(cd "$SRC" && tar -cf - .) | (cd "$DIR" && tar -xf -)
chmod 755 "$DIR/cmdpost" "$DIR/install.sh"
ln -sf "$DIR/cmdpost" /usr/local/bin/cmdpost

if [ ! -f "$DIR/.env" ]; then
  cp "$DIR/.env.example" "$DIR/.env"
  chmod 600 "$DIR/.env"
  set_env() {
    tmp="$(mktemp)"
    awk -v k="$1" -v v="$2" 'BEGIN{FS=OFS="="} $1==k {print k "=" v; next} {print}' "$DIR/.env" > "$tmp"
    cat "$tmp" > "$DIR/.env"; rm -f "$tmp"
  }
  set_env CMDPOST_NAME "$NAME"
  set_env CMDPOST_ADMINS "$(printf '%s' "$ADMINS" | tr 'A-Z' 'a-z')"
  set_env TS_AUTHKEY "$TS_KEY"
  set_env TS_EXTRA_ARGS "--advertise-tags=$TAGS"
  set_env CMDPOST_TTL_HOURS "$TTL"
  set_env CMDPOST_SSH_PRINCIPALS "$PRINCIPALS"
  set_env CMDPOST_ADDONS "$ADDONS"
  set_env CMDPOST_BROWSER_EXTENSIONS "$EXTENSIONS"
  set_env CMDPOST_VNC_PASSWORD "$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-8)"
  say "wrote $DIR/.env (600)"
else
  say "kept existing $DIR/.env"
fi

# ---------------------------------------------------------------- start
if [ $START -eq 1 ]; then
  step "Starting"
  "$DIR/cmdpost" up
  cat <<EOF

Next:
  1. cmdpost login        sign Claude in with the company account (once)
  2. In the Claude app, open the Remote Control session "$NAME"
  3. Open the warden URL above on your phone and press "Start session" when you need the browser or SSH
EOF
else
  say "installed. Start with: cmdpost up"
fi
