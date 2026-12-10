#!/bin/sh
# Claude Code hook: ship every prompt and tool call to the warden's audit log.
# The log lives in the warden container, which this container cannot write to directly.
# Never blocks Claude: always exits 0, gives up after 3 s.
event="${1:-hook}"
payload=$(cat | jq -c '{session_id, hook_event_name, tool_name, tool_input, prompt, cwd} | with_entries(select(.value != null))' 2>/dev/null || echo '{}')
printf '{"event":"%s","data":%s}' "$event" "$payload" \
  | curl -s -m 3 -o /dev/null -X POST -H 'Content-Type: application/json' --data-binary @- \
      "${CMDPOST_WARDEN_URL:-http://warden:8090}/audit" || true
exit 0
