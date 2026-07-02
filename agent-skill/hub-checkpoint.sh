#!/usr/bin/env bash
# Agent Hub — Checkpoint Script
# Usage: RESPONSE=$(bash hub-checkpoint.sh "prompt" "option1" "option2" "option3")
#
# This script:
#   1. Creates a checkpoint on the Hub server
#   2. Long-polls until the user responds
#   3. Outputs the user's response to stdout

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="$SCRIPT_DIR/config.json"

if [ ! -f "$CONFIG" ]; then
    echo "[agent-hub] ERROR: config.json not found at $CONFIG" >&2
    echo "[agent-hub] Copy config.json.template → config.json and fill in your credentials." >&2
    exit 1
fi

HUB_URL=$(python3 -c "import json;print(json.load(open('$CONFIG'))['hub_url'])")
AGENT_ID=$(python3 -c "import json;print(json.load(open('$CONFIG'))['agent_id'])")
API_KEY=$(python3 -c "import json;print(json.load(open('$CONFIG'))['api_key'])")
POLL_TIMEOUT=$(python3 -c "import json;c=json.load(open('$CONFIG'));print(c.get('poll_timeout',60))")
MAX_RETRIES=$(python3 -c "import json;c=json.load(open('$CONFIG'));print(c.get('max_retries',30))")

PROMPT="${1:?Usage: hub-checkpoint.sh \"prompt\" [option1] [option2] ...}"
shift

# Use Python to build safe JSON and make API calls
RESULT=$(python3 - "$HUB_URL" "$AGENT_ID" "$API_KEY" "$POLL_TIMEOUT" "$MAX_RETRIES" "$PROMPT" "$@" << 'PYEOF'
import sys, json, urllib.request, urllib.error, time

hub_url = sys.argv[1]
agent_id = sys.argv[2]
api_key = sys.argv[3]
poll_timeout = int(sys.argv[4])
max_retries = int(sys.argv[5])
prompt = sys.argv[6]
option_labels = sys.argv[7:]

def api(method, path, data=None):
    url = f"{hub_url}{path}"
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, method=method)
    req.add_header("Authorization", f"Bearer {api_key}")
    if body:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=max(poll_timeout + 10, 30)) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        print(f"[agent-hub] API error {e.code}: {body}", file=sys.stderr)
        return None

# Get or create active session
sessions = api("GET", f"/api/agents/{agent_id}/sessions") or []
active = [s for s in sessions if s.get("status") == "active"]
if active:
    session_id = active[0]["id"]
else:
    result = api("POST", f"/api/agents/{agent_id}/sessions", {"title": "Agent Session"})
    if not result:
        print("[agent-hub] Failed to create session", file=sys.stderr)
        sys.exit(1)
    session_id = result["id"]

# Build options
options = []
for i, label in enumerate(option_labels):
    opt_id = f"opt_{i}"
    options.append({"id": opt_id, "label": label})

# Create checkpoint
cp_data = {"prompt": prompt, "timeout_seconds": 1800}
if options:
    cp_data["options"] = options
cp = api("POST", f"/api/agents/{agent_id}/sessions/{session_id}/checkpoint", cp_data)
if not cp or "id" not in cp:
    print("[agent-hub] Failed to create checkpoint", file=sys.stderr)
    sys.exit(1)
cp_id = cp["id"]
print(f"[agent-hub] Checkpoint created: {cp_id} — waiting for user response...", file=sys.stderr)

# Long-poll loop
for i in range(max_retries):
    try:
        result = api("GET", f"/api/agents/{agent_id}/sessions/{session_id}/checkpoint/{cp_id}/wait?timeout={poll_timeout}")
    except Exception as e:
        print(f"[agent-hub] Poll {i+1}/{max_retries}: error {e}", file=sys.stderr)
        time.sleep(5)
        continue

    if not result:
        time.sleep(5)
        continue

    status = result.get("status", "error")
    if status == "responded":
        response = result.get("user_response", "")
        print(f"[agent-hub] User responded: {response}", file=sys.stderr)
        print(response)
        sys.exit(0)
    elif status == "timeout":
        print(f"[agent-hub] Poll {i+1}/{max_retries}: timeout, retrying...", file=sys.stderr)
    elif status == "expired":
        print("[agent-hub] Checkpoint expired", file=sys.stderr)
        sys.exit(2)
    else:
        print(f"[agent-hub] Unexpected status: {status}", file=sys.stderr)
        time.sleep(5)

print("[agent-hub] Max retries reached", file=sys.stderr)
sys.exit(3)
PYEOF
)

echo "$RESULT"
