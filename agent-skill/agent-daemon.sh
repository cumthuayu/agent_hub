#!/usr/bin/env bash
# Agent Hub — AI Daemon Agent v3.0
#
# 集成 CodeBuddy CLI，支持 AI 任务 + 系统运维双模式
#
# 用法:
#   bash agent-daemon.sh                          # 前台运行
#   tmux new -d -s agent 'bash agent-daemon.sh'   # tmux 后台
#   nohup bash agent-daemon.sh > /tmp/agent-daemon.log 2>&1 &
#
# 内置命令 (从 Web 端发送):
#   @ai <msg>      — AI 单次对话（CodeBuddy 非交互模式）
#   @ai-bg <task>  — AI 后台任务（CodeBuddy --bg 模式）
#   @ai-ps         — 查看 AI 后台会话
#   @ai-logs <n>   — 查看后台会话日志
#   @ai-kill <n>   — 终止后台会话
#   @restart       — 重启 Daemon
#   @stop          — 停止 Daemon
#   @status        — 查看运行状态
#   @exec <cmd>    — 执行白名单 Shell 命令
#   @ping          — 连通测试
#   @help          — 显示帮助
#   其他消息        — 自动转交 AI 处理

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SELF="$0"
CONFIG="$SCRIPT_DIR/config.json"
PID_FILE="/tmp/agent-daemon.pid"
LOG_FILE="/tmp/agent-daemon.log"
HEARTBEAT_INTERVAL=120
RETRY_DELAY=10
MAX_ERRORS=50
START_TIME=$(date +%s)
AI_TIMEOUT=0           # 0 = 无超时限制，等待 CodeBuddy 自然完成
AI_MAX_TURNS=15        # AI 单次查询最大轮次
AI_WORK_DIR="/home/hua/project"  # CodeBuddy 工作目录

# ── Whitelisted commands ─────────────────────────
ALLOWED_COMMANDS=(
    "df -h"
    "free -m"
    "uptime"
    "top -bn1 | head -20"
    "ps aux --sort=-%mem | head -15"
    "nvidia-smi"
    "docker ps"
    "docker stats --no-stream"
    "ls -la"
    "cat /etc/os-release"
    "hostname"
    "ip addr show"
    "netstat -tlnp"
    "ss -tlnp"
    "du -sh /home/*"
    "date"
    "whoami"
    "lsblk"
    "codebuddy ps"
)

if [ ! -f "$CONFIG" ]; then
    echo "[daemon] ERROR: config.json not found at $CONFIG" >&2
    exit 1
fi

HUB_URL=$(python3 -c "import json;print(json.load(open('$CONFIG'))['hub_url'])")
AGENT_ID=$(python3 -c "import json;print(json.load(open('$CONFIG'))['agent_id'])")
API_KEY=$(python3 -c "import json;print(json.load(open('$CONFIG'))['api_key'])")
AGENT_NAME=$(python3 -c "import json;print(json.load(open('$CONFIG')).get('agent_name','daemon'))")

echo "$$" > "$PID_FILE"

cleanup() {
    echo "[daemon] $(date '+%H:%M:%S') Shutting down..."
    rm -f "$PID_FILE"
    exit 0
}
trap cleanup SIGTERM SIGINT

log() { echo "[daemon] $(date '+%H:%M:%S') $*"; }

has_codebuddy() { command -v codebuddy &>/dev/null || command -v cbc &>/dev/null; }

echo "╔══════════════════════════════════════════════════════╗"
echo "║  Agent Daemon v3.0 (AI + Ops)                       ║"
echo "╠══════════════════════════════════════════════════════╣"
echo "║  Agent:     $AGENT_NAME"
echo "║  Hub:       $HUB_URL"
echo "║  PID:       $$"
if has_codebuddy; then
    CB_VER=$(codebuddy --version 2>/dev/null || echo "?")
    echo "║  CodeBuddy: v$CB_VER ✅"
else
    echo "║  CodeBuddy: ❌ 未安装"
fi
echo "║  工作目录:  $AI_WORK_DIR"
echo "╠══════════════════════════════════════════════════════╣"
echo "║  AI命令:  @ai @ai-bg @ai-ps @ai-logs @ai-kill       ║"
echo "║  系统命令: @restart @stop @status @exec @ping @help  ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""

send_heartbeat() {
    curl -s -X POST "$HUB_URL/api/agents/$AGENT_ID/heartbeat" \
        -H "Authorization: Bearer $API_KEY" > /dev/null 2>&1
}

reply() {
    local summary="$1"
    local detail="${2:-}"
    local sid="$3"
    local pct="${4:-}"
    REPLY_SUMMARY="$summary" REPLY_DETAIL="$detail" REPLY_PCT="$pct" \
    REPLY_URL="${HUB_URL}/api/agents/${AGENT_ID}/sessions/${sid}/progress" \
    REPLY_KEY="${API_KEY}" \
    python3 -c "
import os, json, urllib.request, sys
body = {'summary': os.environ['REPLY_SUMMARY'], 'detail': os.environ['REPLY_DETAIL']}
pct = os.environ.get('REPLY_PCT','')
if pct: body['progress_pct'] = int(pct)
data = json.dumps(body).encode()
req = urllib.request.Request(
    os.environ['REPLY_URL'], data=data,
    headers={'Authorization': 'Bearer '+os.environ['REPLY_KEY'], 'Content-Type': 'application/json'},
    method='POST'
)
try: urllib.request.urlopen(req, timeout=10)
except Exception as e: sys.stderr.write(f'reply error: {e}\n')
" 2>/dev/null
}

get_or_create_session() {
    local sessions=$(curl -s "$HUB_URL/api/agents/$AGENT_ID/sessions" \
        -H "Authorization: Bearer $API_KEY" 2>/dev/null)
    local active_id=$(echo "$sessions" | python3 -c "
import json,sys
try:
    ss=json.load(sys.stdin)
    a=[s for s in ss if s.get('status')=='active']
    print(a[0]['id'] if a else '')
except: print('')
" 2>/dev/null)
    if [ -n "$active_id" ]; then echo "$active_id"; return; fi
    local ns=$(curl -s -X POST "$HUB_URL/api/agents/$AGENT_ID/sessions" \
        -H "Authorization: Bearer $API_KEY" \
        -H "Content-Type: application/json" \
        -d '{"title":"Daemon AI 会话"}' 2>/dev/null)
    echo "$ns" | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])" 2>/dev/null
}

is_allowed() {
    local cmd="$1"
    for allowed in "${ALLOWED_COMMANDS[@]}"; do
        if [ "$cmd" = "$allowed" ]; then return 0; fi
    done
    return 1
}

# ═══════════════════════════════════════════════════════
# AI Functions (CodeBuddy Integration)
# ═══════════════════════════════════════════════════════

parse_model() {
    local text="$1"
    if [[ "$text" == --model=* ]]; then
        local model="${text%%\ *}"
        model="${model#--model=}"
        local rest="${text#*\ }"
        echo "$model"
        echo "$rest"
    else
        echo ""
        echo "$text"
    fi
}

ai_query() {
    local prompt="$1"
    local sid="$2"

    if ! has_codebuddy; then
        reply "❌ CodeBuddy 未安装" "请先运行: npm install -g @tencent-ai/codebuddy-code" "$sid"
        return
    fi

    local model_info
    model_info=$(parse_model "$prompt")
    local model_id=$(echo "$model_info" | head -1)
    local actual_prompt=$(echo "$model_info" | tail -1)

    local model_display=""
    local model_args=""
    if [ -n "$model_id" ] && [ "$model_id" != "default-model" ]; then
        model_display=" [模型: $model_id]"
        model_args="--model $model_id"
    fi

    reply "🤖 AI 正在思考...${model_display}" "问题: $actual_prompt" "$sid"
    log "AI 查询${model_display}: $actual_prompt"

    local output
    output=$(cd "$AI_WORK_DIR" && codebuddy -p -y \
        --max-turns "$AI_MAX_TURNS" \
        --output-format text \
        $model_args \
        "$actual_prompt" 2>&1) || true

    local truncated="${output:0:4000}"

    if [ -z "$output" ]; then
        reply "⚠️ AI 无输出" "CodeBuddy 返回为空，请检查认证状态" "$sid"
    else
        reply "🤖 AI 回复${model_display}" "$truncated" "$sid"
    fi
    log "AI 查询完成 (len=${#output})"
}

ai_bg_task() {
    local task="$1"
    local sid="$2"

    if ! has_codebuddy; then
        reply "❌ CodeBuddy 未安装" "" "$sid"
        return
    fi

    local task_name="hub-$(date +%s)"
    reply "🚀 启动 AI 后台任务" "任务: $task\n名称: $task_name\n\n使用 @ai-ps 查看进度，@ai-logs $task_name 查看日志" "$sid"
    log "启动后台任务: $task_name — $task"

    (cd "$AI_WORK_DIR" && codebuddy --bg --name "$task_name" -y "$task") &
    sleep 2

    local status
    status=$(codebuddy ps 2>&1 | head -20)
    reply "📋 后台任务已提交" "当前会话列表:\n$status" "$sid"
}

ai_list_sessions() {
    local sid="$1"
    local status
    status=$(codebuddy ps 2>&1 | head -30)
    if [ -z "$status" ]; then
        reply "📋 无活跃的 AI 会话" "当前没有运行中的 CodeBuddy 会话" "$sid"
    else
        reply "📋 AI 会话列表" "$status" "$sid"
    fi
}

ai_get_logs() {
    local name="$1"
    local sid="$2"
    local logs
    logs=$(codebuddy logs "$name" 2>&1 | tail -50)
    if [ -z "$logs" ]; then
        reply "📄 无日志" "未找到会话 $name 的日志" "$sid"
    else
        reply "📄 $name 日志" "$logs" "$sid"
    fi
}

ai_kill_session() {
    local name="$1"
    local sid="$2"
    local result
    result=$(codebuddy kill "$name" 2>&1)
    reply "🛑 终止 AI 会话" "目标: $name\n结果: $result" "$sid"
}

# ═══════════════════════════════════════════════════════
# Command Handler
# ═══════════════════════════════════════════════════════

handle_command() {
    local cmd="$1"
    local sid="$2"

    log "收到命令: $cmd"

    case "$cmd" in
        # ── AI Commands ──
        "@ai "*)
            local ai_prompt="${cmd#@ai }"
            ai_query "$ai_prompt" "$sid"
            ;;

        "@ai-bg "*)
            local ai_task="${cmd#@ai-bg }"
            ai_bg_task "$ai_task" "$sid"
            ;;

        @ai-ps|"@ai-ps "*)
            ai_list_sessions "$sid"
            ;;

        "@ai-logs "*)
            local log_name="${cmd#@ai-logs }"
            ai_get_logs "$log_name" "$sid"
            ;;

        "@ai-kill "*)
            local kill_name="${cmd#@ai-kill }"
            ai_kill_session "$kill_name" "$sid"
            ;;

        # ── System Commands ──
        @restart|"@restart "*)
            log "执行系统命令: 重启"
            reply "🔄 Daemon 正在重启..." "PID: $$ → 即将重启" "$sid"
            sleep 1
            log "重启中..."
            exec bash "$SELF"
            ;;

        @stop|"@stop "*)
            log "执行系统命令: 停止"
            reply "⏹ Daemon 已停止" "PID: $$ 已终止。需要手动重新启动。" "$sid"
            sleep 1
            cleanup
            ;;

        @status|"@status "*)
            local now=$(date +%s)
            local uptime_s=$((now - START_TIME))
            local hours=$((uptime_s / 3600))
            local mins=$(((uptime_s % 3600) / 60))
            local mem=$(free -m 2>/dev/null | awk 'NR==2{printf "%.0f%%", $3/$2*100}' || echo "N/A")
            local disk=$(df -h / 2>/dev/null | awk 'NR==2{print $5}' || echo "N/A")
            local load=$(uptime 2>/dev/null | awk -F'load average:' '{print $2}' | xargs || echo "N/A")
            local gpu=$(nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits 2>/dev/null | head -1 || echo "N/A")
            local cb_ver="N/A"
            has_codebuddy && cb_ver=$(codebuddy --version 2>/dev/null || echo "?")
            local ai_sessions=$(codebuddy ps 2>/dev/null | grep -c "running\|background" || echo "0")

            reply "📊 Daemon 状态 (v3.0)" "运行时间: ${hours}h${mins}m | PID: $$\n内存: $mem | 磁盘: $disk | Load: $load\nGPU: $gpu\nCodeBuddy: v$cb_ver | AI会话: $ai_sessions" "$sid"
            ;;

        @ping|"@ping "*)
            reply "🏓 pong!" "延迟测试成功，AI Daemon v3.0 运行正常 (PID: $$)" "$sid"
            ;;

        @exec\ *)
            local shell_cmd="${cmd#@exec }"
            log "请求执行: $shell_cmd"

            if is_allowed "$shell_cmd"; then
                log "白名单通过，执行中..."
                local output=$(eval "$shell_cmd" 2>&1 | head -50)
                reply "✅ $shell_cmd" "$output" "$sid"
            else
                local allowed_list=""
                for a in "${ALLOWED_COMMANDS[@]}"; do allowed_list="$allowed_list- $a"$'\n'; done
                reply "🚫 命令不在白名单中" "拒绝: $shell_cmd\n可用命令:\n$allowed_list" "$sid"
            fi
            ;;

        @help|"@help "*)
            reply "📖 AI Daemon v3.0 帮助" "🤖 AI 命令:\n  @ai <问题> — AI 单次对话\n  @ai-bg <任务> — 启动 AI 后台任务\n  @ai-ps — 查看 AI 会话\n  @ai-logs <名称> — 查看会话日志\n  @ai-kill <名称> — 终止会话\n\n🔧 系统命令:\n  @ping — 连通测试\n  @status — 系统状态\n  @exec <cmd> — 执行白名单命令\n  @restart — 重启 Daemon\n  @stop — 停止 Daemon\n\n💬 直接发消息 → AI 自动回答" "$sid"
            ;;

        # ── Default: route to AI ──
        *)
            if has_codebuddy; then
                ai_query "$cmd" "$sid"
            else
                reply "💬 收到消息" "你说: $cmd\n\nCodeBuddy 未安装，无法执行 AI 任务。\n发 @help 查看可用的系统命令。" "$sid"
            fi
            ;;
    esac
}

# ═══════════════════════════════════════════════════════
# Main Loop
# ═══════════════════════════════════════════════════════

error_count=0
last_heartbeat=0
last_cmd_id=""

log "发送初始心跳..."
send_heartbeat
log "获取/创建会话..."
SESSION_ID=$(get_or_create_session)
if [ -z "$SESSION_ID" ]; then
    log "ERROR: 无法获取会话 ID"
    exit 1
fi
log "会话 ID: $SESSION_ID"

if has_codebuddy; then
    reply "🟢 AI Daemon v3.0 已上线" "PID: $$, CodeBuddy ✅\n直接发消息给 AI，或发 @help 查看所有命令" "$SESSION_ID"
else
    reply "🟢 Daemon v3.0 已上线 (无 AI)" "PID: $$, CodeBuddy ❌ 未安装\n仅支持系统命令，发 @help 查看" "$SESSION_ID"
fi
log "已就绪，开始监听命令..."
echo ""

while true; do
    now=$(date +%s)
    if (( now - last_heartbeat >= HEARTBEAT_INTERVAL )); then
        send_heartbeat
        last_heartbeat=$now
    fi

    RESULT=$(curl -s --max-time 65 \
        "$HUB_URL/api/agents/$AGENT_ID/commands/wait?timeout=60" \
        -H "Authorization: Bearer $API_KEY" 2>/dev/null || echo '{"status":"error"}')

    STATUS=$(echo "$RESULT" | python3 -c "import json,sys;print(json.load(sys.stdin).get('status','error'))" 2>/dev/null || echo "error")

    case "$STATUS" in
        new_command)
            error_count=0
            CMD_DATA=$(echo "$RESULT" | python3 -c "
import json, sys
data = json.load(sys.stdin)
cmds = data.get('commands', [])
if cmds:
    c = cmds[0]
    print(c.get('id', ''))
    print(c.get('content', {}).get('content', ''))
" 2>/dev/null)
            CMD_ID=$(echo "$CMD_DATA" | head -1)
            CMD_TEXT=$(echo "$CMD_DATA" | tail -1)

            if [ -n "$CMD_TEXT" ] && [ "$CMD_ID" != "$last_cmd_id" ]; then
                last_cmd_id="$CMD_ID"
                handle_command "$CMD_TEXT" "$SESSION_ID"
            fi
            ;;
        timeout)
            error_count=0
            ;;
        *)
            error_count=$((error_count + 1))
            delay=$RETRY_DELAY
            if (( error_count > MAX_ERRORS )); then delay=60; fi
            log "连接错误 ($error_count), ${delay}s 后重试..."
            sleep $delay
            ;;
    esac
done
