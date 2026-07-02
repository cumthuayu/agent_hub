#!/usr/bin/env bash
# Agent Hub — 一键启动脚本
set -euo pipefail

PORT="${AGENT_HUB_PORT:-9000}"
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
VENV="$PROJECT_DIR/../venv"
LOG_DIR="/tmp/agent-hub-logs"

mkdir -p "$LOG_DIR"

echo "══════════════════════════════════════════════"
echo "  Agent Hub — 启动中"
echo "══════════════════════════════════════════════"

# 1. 清理旧进程
echo "  → 清理端口 $PORT 上的旧进程..."
fuser -k "$PORT/tcp" 2>/dev/null || true
sleep 1

# 2. 检查虚拟环境
if [ ! -f "$VENV/bin/uvicorn" ]; then
    echo "  → 创建虚拟环境并安装依赖..."
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install -q -r "$PROJECT_DIR/requirements.txt"
fi

# 3. 启动后端
echo "  → 启动 FastAPI 后端..."
cd "$PROJECT_DIR"
nohup "$VENV/bin/uvicorn" app.main:app \
    --host 0.0.0.0 --port "$PORT" --log-level info \
    > "$LOG_DIR/backend.log" 2>&1 &
BACKEND_PID=$!
echo "  → 后端 PID: $BACKEND_PID"

sleep 3
if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo "  ❌ 后端启动失败！查看日志: $LOG_DIR/backend.log"
    exit 1
fi

# 4. 启动 Cloudflared (可选)
if command -v cloudflared &>/dev/null; then
    echo "  → 启动 Cloudflared 公网隧道..."
    nohup cloudflared tunnel --url "http://localhost:$PORT" \
        > "$LOG_DIR/cloudflared.log" 2>&1 &

    TUNNEL_URL=""
    for i in $(seq 1 15); do
        TUNNEL_URL=$(grep -oP 'https://[a-z0-9-]+\.trycloudflare\.com' "$LOG_DIR/cloudflared.log" 2>/dev/null | head -1)
        if [ -n "$TUNNEL_URL" ]; then break; fi
        sleep 2
    done

    if [ -n "$TUNNEL_URL" ]; then
        echo "$TUNNEL_URL" > "$LOG_DIR/tunnel-url.txt"
        echo ""
        echo "  ╔══════════════════════════════════════════════════╗"
        echo "  ║  公网地址: $TUNNEL_URL"
        echo "  ╚══════════════════════════════════════════════════╝"
    else
        echo "  ⏳ 隧道建立中... 查看: grep trycloudflare $LOG_DIR/cloudflared.log"
    fi
else
    echo "  ⚠️ cloudflared 未安装，仅本地访问"
fi

echo ""
echo "══════════════════════════════════════════════"
echo "  ✅ Agent Hub 启动完成"
echo ""
echo "  本地访问:   http://localhost:$PORT"
if [ -f "$LOG_DIR/tunnel-url.txt" ]; then
    echo "  公网访问:   $(cat "$LOG_DIR/tunnel-url.txt")"
fi
echo "  日志目录:   $LOG_DIR/"
echo "  查看日志:   tail -f $LOG_DIR/backend.log"
echo "  停止服务:   fuser -k $PORT/tcp"
echo "══════════════════════════════════════════════"
