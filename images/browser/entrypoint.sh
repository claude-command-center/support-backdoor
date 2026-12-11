#!/bin/sh
# Runs the virtual display + noVNC all the time, and Chromium ONLY while the warden
# says a session is active. Every session starts with an empty profile in /tmp and
# the profile is deleted when the session ends (expiry or "End now").
set -eu

STATE=/run/cmdpost/session.json
PROFILE=/tmp/cmdpost-profile
RES="${CMDPOST_BROWSER_RES:-1280x800}"
W="${RES%x*}"; H="${RES#*x}"
AGENT_IP="${CMDPOST_BROWSER_AGENT_IP:?set CMDPOST_BROWSER_AGENT_IP}"
export DISPLAY=:1

log() { echo "browser: $*"; }

# Optional force-installed extensions (e.g. a password manager), comma separated Web Store IDs.
if [ -n "${CMDPOST_BROWSER_EXTENSIONS:-}" ]; then
  list=$(printf '%s' "$CMDPOST_BROWSER_EXTENSIONS" | tr ',' '\n' | sed '/^$/d' \
        | sed 's#$#;https://clients2.google.com/service/update2/crx#' | jq -R . | jq -s .)
  jq -n --argjson l "$list" '{ExtensionInstallForcelist: $l}' > /etc/chromium/policies/managed/extensions.json
fi

mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix 2>/dev/null || true
EDGE_IP="${CMDPOST_BROWSER_EDGE_IP:?set CMDPOST_BROWSER_EDGE_IP}"
# Display + VNC server in one (TigerVNC): the viewer may resize the screen (noVNC resize=remote),
# so a phone gets a phone-sized desktop instead of a shrunken PC screen. No VNC password: it listens
# on localhost only, and noVNC only on the internal edge network, where the warden's gate is the one
# way in (Tailscale identity in CMDPOST_ADMINS + active session).
Xvnc :1 -geometry "${W}x${H}" -depth 24 -localhost -rfbport 5900 -SecurityTypes None \
  -AcceptSetDesktopSize=1 -AlwaysShared -nolisten tcp >/tmp/xvnc.log 2>&1 &
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -S /tmp/.X11-unix/X1 ] && break; sleep 0.5; done
openbox >/dev/null 2>&1 &

websockify --web /usr/share/novnc "${EDGE_IP}:6080" 127.0.0.1:5900 >/dev/null 2>&1 &
# Phone mode: a narrow remote screen (phone viewer) makes every tab present itself as an Android
# phone with touch; a wide one goes back to desktop. Set CMDPOST_MOBILE_MODE=0 to turn it off.
[ "${CMDPOST_MOBILE_MODE:-1}" = "1" ] && /usr/local/bin/cmdpost-mobile-mode >/tmp/mobile-mode.log 2>&1 &
# CDP for Claude, only on the agent network address (not on the tailnet, not on the edge network).
socat "TCP-LISTEN:9223,bind=${AGENT_IP},fork,reuseaddr" TCP:127.0.0.1:9222 &

is_active() {
  [ -f "$STATE" ] || return 1
  jq -e --argjson now "$(date +%s)" '.active == true and (.expires_at // 0) > $now' "$STATE" >/dev/null 2>&1
}

banner_pid=""
show_banner() {
  [ -n "$banner_pid" ] && kill -0 "$banner_pid" 2>/dev/null && return
  xmessage -center -buttons "" -fn 10x20 \
    "No active session. Open the warden page (port ${CMDPOST_WARDEN_PORT:-8443}) and start one." >/dev/null 2>&1 &
  banner_pid=$!
}
hide_banner() { [ -n "$banner_pid" ] && kill "$banner_pid" 2>/dev/null || true; banner_pid=""; }

chrome_pid=""
profile_session=""
session_id() { jq -r '.started_at // ""' "$STATE" 2>/dev/null; }
start_chrome() {
  # Fresh profile per session; a crash/restart inside the same session keeps the logins.
  sid=$(session_id)
  if [ "$sid" != "$profile_session" ]; then rm -rf "$PROFILE"; profile_session="$sid"; fi
  mkdir -p "$PROFILE"
  sandbox=""
  [ "${CMDPOST_BROWSER_NO_SANDBOX:-1}" = "1" ] && sandbox="--no-sandbox --test-type"  # --test-type: no "unsupported flag" bar
  # shellcheck disable=SC2086
  chromium $sandbox --user-data-dir="$PROFILE" --no-first-run --no-default-browser-check \
    --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 \
    --window-position=0,0 --start-maximized \
    --disable-dev-shm-usage --password-store=basic --disable-features=Translate \
    ${CMDPOST_BROWSER_FLAGS:-} "${CMDPOST_BROWSER_HOME:-about:blank}" >/tmp/chromium.log 2>&1 &
  chrome_pid=$!
  log "session active: chromium started (pid $chrome_pid)"
}
stop_chrome() {
  if [ -n "$chrome_pid" ]; then
    kill "$chrome_pid" 2>/dev/null || true
    sleep 2; kill -9 "$chrome_pid" 2>/dev/null || true
    pkill -9 -f "user-data-dir=$PROFILE" 2>/dev/null || true
    log "session closed: chromium stopped"
  fi
  chrome_pid=""
  rm -rf "$PROFILE"
  profile_session=""
}

trap 'stop_chrome; exit 0' INT TERM
while true; do
  if is_active; then
    hide_banner
    if [ -z "$chrome_pid" ] || ! kill -0 "$chrome_pid" 2>/dev/null; then start_chrome; fi
  else
    [ -n "$chrome_pid" ] && stop_chrome
    show_banner
  fi
  sleep 3
done
