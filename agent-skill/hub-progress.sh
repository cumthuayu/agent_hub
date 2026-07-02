#!/usr/bin/env bash
# Agent Hub — Progress Report Script
# Usage: bash hub-progress.sh "summary text" ["detail text"] [progress_pct]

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

SUMMARY="${1:?Usage: hub-progress.sh \"summary\" [\"detail\"] [progress_pct]}"
DETAIL="${2:-}"
PROGRESS_PCT="${3:-null}"

# Get active session
SESSION_ID=$(python3 -c "
import json, urllib.request
req = urllib.request.Request('$HUB_URL/api/agents/$AGENT_ID/sessions')
req.add_header('Authorization', 'Bearer $API_KEY')
data = json.loads(urllib.request.urlopen(req, timeout=10).read())
active = [s for s in data if s['status'] == 'active']
print(active[0]['id'] if active else '')
" 2>/dev/null || echo "")

if [ -z "$SESSION_ID" ]; then
    SESSION_ID=$(curl -s -X POST "$HUB_URL/api/agents/$AGENT_ID/sessions" \
        -H "Authorization: Bearer $API_KEY" \
        -H "Content-Type: application/json" \
        -d "{\"title\":\"Agent Session\"}" \
        | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")
fi

curl -s -X POST "$HUB_URL/api/agents/$AGENT_ID/sessions/$SESSION_ID/progress" \
    -H "Authorization: Bearer $API_KEY" \
    -H "Content-Type: application/json" \
    -d "{\"summary\":\"$SUMMARY\",\"detail\":\"$DETAIL\",\"progress_pct\":$PROGRESS_PCT}" > /dev/null

echo "[agent-hub] Progress reported: $SUMMARY" >&2
