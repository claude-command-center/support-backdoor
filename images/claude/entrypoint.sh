#!/bin/bash
# Prepares Claude Code (trust, MCP servers, skills, guide) and keeps
# `claude remote-control` running in tmux so the session shows up in the Claude app.
set -u
NAME="${CMDPOST_NAME:-cmdpost}"
CJ="$HOME/.claude.json"
mkdir -p "$HOME/.claude/skills" /work

# 1. Trust /work and skip onboarding (no terminal to answer prompts on).
[ -s "$CJ" ] || echo '{}' > "$CJ"
cdp="${CMDPOST_CDP_URL:-http://172.29.20.2:9223}"
mcp=$(jq -n --arg cdp "$cdp" '{playwright: {type: "stdio", command: "playwright-mcp", args: ["--cdp-endpoint", $cdp]}}')
for f in /opt/cmdpost/addons/*/mcp.json; do
  a=$(basename "$(dirname "$f")")
  grep -qw "$a" /opt/cmdpost/addons.installed 2>/dev/null || continue
  mcp=$(jq -s '.[0] * .[1]' <(echo "$mcp") "$f" 2>/dev/null || echo "$mcp")
done
tmp=$(mktemp)
jq --argjson mcp "$mcp" '
  .hasCompletedOnboarding = true
  | .projects["/work"].hasTrustDialogAccepted = true
  | .projects["/work"].hasCompletedProjectOnboarding = true
  | .mcpServers = ((.mcpServers // {}) + $mcp)' "$CJ" > "$tmp" && mv "$tmp" "$CJ"

# 2. Environment guide + add-on skills (refreshed on every start, user files in /work untouched).
cp /opt/cmdpost/CLAUDE.md "$HOME/.claude/CLAUDE.md"
for a in $(tr ',' ' ' < /opt/cmdpost/addons.installed 2>/dev/null); do
  if [ -f "/opt/cmdpost/addons/$a/SKILL.md" ]; then
    mkdir -p "$HOME/.claude/skills/$a"; cp "/opt/cmdpost/addons/$a/SKILL.md" "$HOME/.claude/skills/$a/SKILL.md"
  fi
done
[ -d /work/.git ] || git -C /work init -q 2>/dev/null || true
# Public half of the warden vault (pub keys, ssh config, known_hosts); private keys stay in the warden.
cmdpost-vault sync >/dev/null 2>&1 || echo "claude: vault sync failed (warden not up yet?)"

# 3. When a session ends, wipe what it left behind: SSH key/cert and each add-on's login caches.
session_active() { jq -e --argjson now "$(date +%s)" '.active == true and (.expires_at // 0) > $now' /run/cmdpost/session.json >/dev/null 2>&1; }
wipe_session() {
  rm -f "$HOME/.ssh/cmdpost_ed25519" "$HOME/.ssh/cmdpost_ed25519.pub" "$HOME/.ssh/cmdpost_ed25519-cert.pub"
  for a in $(tr ',' ' ' < /opt/cmdpost/addons.installed 2>/dev/null); do
    [ -f "/opt/cmdpost/addons/$a/wipe.txt" ] || continue
    while IFS= read -r rel; do
      [ -n "$rel" ] && case "$rel" in /*|*..*) continue ;; esac && rm -rf "${HOME:?}/$rel"
    done < "/opt/cmdpost/addons/$a/wipe.txt"
  done
  printf '{"event":"session_wipe","data":{}}' | curl -s -m 3 -o /dev/null -X POST -H 'Content-Type: application/json' \
    --data-binary @- "${CMDPOST_WARDEN_URL:-http://warden:8090}/audit" || true
  echo "claude: session closed, credentials wiped"
}
was_active=1   # wipe once at start if no session is open

logged_in() { claude auth status --json 2>/dev/null | jq -e '.loggedIn == true' >/dev/null 2>&1; }

# 4. Wait for `cmdpost login`, then keep Remote Control alive.
said=0
while true; do
  if session_active; then was_active=1; elif [ $was_active -eq 1 ]; then wipe_session; was_active=0; fi
  if ! logged_in; then
    [ $said -eq 0 ] && echo "claude: not signed in. On the host run:  cmdpost login" && said=1
    sleep 5; continue
  fi
  said=0
  if ! tmux has-session -t rc 2>/dev/null; then
    echo "claude: starting Remote Control as \"$NAME\""
    tmux new-session -d -s rc -x 200 -y 50 \
      "cd /work && claude remote-control --name '$NAME' --permission-mode '${CMDPOST_PERMISSION_MODE:-default}' --spawn=same-dir 2>&1 | tee -a /tmp/remote-control.log"
  fi
  # First start asks "Enable Remote Control? (y/n)" once: the box exists to run it, so answer yes.
  if tmux capture-pane -p -t rc 2>/dev/null | tail -3 | grep -q 'Enable Remote Control? (y/n) *$'; then
    tmux send-keys -t rc y Enter
  fi
  sleep 3
done
