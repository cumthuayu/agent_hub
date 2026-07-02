#!/usr/bin/env bash
# Agent Hub — Listen for User Commands
# Usage: COMMAND=$(bash hub-listen.sh)
#
# Blocks until the user sends a command from the Web interface.
# Outputs the command text to stdout.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="$SCRIPT_DIR/config.json"

if [ ! -f "$CONFIG" ]; then
    echo "[agent-hub] ERROR: config.json not found" >&2
    exit 1
fi

HUB_URL=$(python3 -c "import json;print(json.load(open('$CONFIG'))['hub_url'])")
AGENT_ID=$(python3 -c "import json;print(json.load(open('$CONFIG'))['agent_id'])")
API_KEY=$(python3 -c "import json;print(json.load(open('$CONFIG'))['api_key'])")
POLL_TIMEOUT=$(python3 -c "import json;c=json.load(open('$CONFIG'));print(c.get('poll_timeout',60))")
MAX_RETRIES=$(python3 -c "import json;c=json.load(open('$CONFIG'));print(c.get('max_retries',30))")

echo "[agent-hub] Listening for user commands..." >&2

for i in $(seq 1 "$MAX_RETRIES"); do
    RESULT=$(curl -s --max-time $((POLL_TIMEOUT + 5)) \
        "$HUB_URL/api/agents/$AGENT_ID/commands/wait?timeout=$POLL_TIMEOUT" \
        -H "Authorization: Bearer $API_KEY" 2>/dev/null || echo '{"status":"error"}')

    STATUS=$(echo "$RESULT" | python3 -c "import json,sys;print(json.load(sys.stdin).get('status','error'))" 2>/dev/null || echo "error")

    case "$STATUS" in
        new_command)
            CMD=$(echo "$RESULT" | python3 -c "
import json,sys
data = json.load(sys.stdin)
cmds = data.get('commands', [])
if cmds:
    print(cmds[0]['content'].get('content', ''))
" 2>/dev/null)
            if [ -n "$CMD" ]; then
                echo "[agent-hub] New command received: $CMD" >&2
                echo "$CMD"
                exit 0
            fi
            ;;
        timeout)
            echo "[agent-hub] Listen $i/$MAX_RETRIES: no command yet, continuing..." >&2
            ;;
        *)
            echo "[agent-hub] Listen error, retrying in 5s..." >&2
            sleep 5
            ;;
    esac
done

echo "[agent-hub] Max retries reached" >&2
exit 3
