#!/usr/bin/env python3
"""
Agent Hub — AI Daemon Agent v3.0 (Python 跨平台版)

支持 Windows / macOS / Linux，不依赖 bash/curl。
依赖：Python 3.8+（标准库即可，CodeBuddy 可选）

用法:
    python agent-daemon.py                    # 前台运行
    pythonw agent-daemon.py                   # Windows 后台
    start /b python agent-daemon.py           # Windows 后台(cmd)
    nohup python agent-daemon.py &            # Linux 后台

Web 端命令:
    @ai <msg>      — AI 单次对话（CodeBuddy）
    @ai-bg <task>  — AI 后台任务
    @ai-ps         — 查看 AI 后台会话
    @ai-kill <n>   — 终止 AI 会话
    @restart       — 重启 Daemon
    @stop          — 停止 Daemon
    @status        — 系统状态
    @exec <cmd>    — 执行白名单命令
    @ping          — 连通测试
    @help          — 帮助
    其他消息        — 自动交给 AI
"""

import json
import os
import platform
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent.resolve()
CONFIG_PATH = SCRIPT_DIR / "config.json"
PID_FILE = Path("/tmp/agent-daemon.pid") if platform.system() != "Windows" else Path(os.environ.get("TEMP", ".")) / "agent-daemon.pid"
HEARTBEAT_INTERVAL = 120
RETRY_DELAY = 10
MAX_ERRORS = 50
AI_TIMEOUT = None  # 无超时限制
AI_MAX_TURNS = 15
AI_WORK_DIR = str(Path.home() / "project")
START_TIME = time.time()

ALLOWED_COMMANDS = [
    "df -h", "free -m", "uptime", "nvidia-smi",
    "docker ps", "docker stats --no-stream",
    "ls -la", "hostname", "date", "whoami",
    "dir", "systeminfo", "tasklist",
    "codebuddy ps",
]

if platform.system() == "Windows":
    ALLOWED_COMMANDS.extend([
        "wmic cpu get loadpercentage",
        "wmic memorychip get capacity",
        "powershell Get-Process | Sort-Object -Property WS -Descending | Select-Object -First 10",
    ])


def load_config():
    if not CONFIG_PATH.exists():
        print(f"[daemon] ERROR: config.json not found at {CONFIG_PATH}")
        sys.exit(1)
    with open(CONFIG_PATH) as f:
        return json.load(f)


CFG = load_config()
HUB_URL = CFG["hub_url"].rstrip("/")
AGENT_ID = CFG["agent_id"]
API_KEY = CFG["api_key"]
AGENT_NAME = CFG.get("agent_name", "daemon")


def log(msg):
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[daemon] {ts} {msg}", flush=True)


def api_request(method, path, data=None, timeout=15):
    url = f"{HUB_URL}{path}"
    headers = {
        "Authorization": f"Bearer {API_KEY}",
        "Content-Type": "application/json",
    }
    body = json.dumps(data).encode() if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        log(f"API error ({method} {path}): {e}")
        return None


def send_heartbeat():
    api_request("POST", f"/api/agents/{AGENT_ID}/heartbeat")


def reply(summary, detail="", sid="", pct=None):
    body = {"summary": summary, "detail": detail}
    if pct is not None:
        body["progress_pct"] = int(pct)
    api_request("POST", f"/api/agents/{AGENT_ID}/sessions/{sid}/progress", body)


def get_or_create_session():
    sessions = api_request("GET", f"/api/agents/{AGENT_ID}/sessions")
    if sessions:
        for s in sessions:
            if s.get("status") == "active":
                return s["id"]
    result = api_request("POST", f"/api/agents/{AGENT_ID}/sessions", {"title": "Daemon AI 会话"})
    return result["id"] if result else None


def has_codebuddy():
    return shutil.which("codebuddy") is not None or shutil.which("cbc") is not None


def get_codebuddy_cmd():
    return shutil.which("codebuddy") or shutil.which("cbc") or "codebuddy"


def run_command(cmd, timeout=30):
    try:
        shell = platform.system() != "Windows"
        result = subprocess.run(
            cmd if isinstance(cmd, list) else cmd,
            shell=True, capture_output=True, text=True, timeout=timeout,
            cwd=AI_WORK_DIR if os.path.isdir(AI_WORK_DIR) else None,
        )
        output = result.stdout + result.stderr
        return output[:4000]
    except subprocess.TimeoutExpired:
        return f"[超时] 命令执行超过 {timeout}s"
    except Exception as e:
        return f"[错误] {e}"


def ai_query(prompt, sid):
    if not has_codebuddy():
        reply("❌ CodeBuddy 未安装", "请先运行: npm install -g @tencent-ai/codebuddy-code", sid)
        return

    reply("🤖 AI 正在思考...", f"问题: {prompt}", sid)
    log(f"AI 查询: {prompt}")

    cb = get_codebuddy_cmd()
    cmd = [cb, "-p", "-y", "--max-turns", str(AI_MAX_TURNS), "--output-format", "text", prompt]
    output = run_command(cmd, timeout=AI_TIMEOUT)

    if not output.strip():
        reply("⚠️ AI 无输出", "CodeBuddy 返回为空", sid)
    else:
        reply("🤖 AI 回复", output[:4000], sid)
    log(f"AI 查询完成 (len={len(output)})")


def ai_bg_task(task, sid):
    if not has_codebuddy():
        reply("❌ CodeBuddy 未安装", "", sid)
        return

    task_name = f"hub-{int(time.time())}"
    reply("🚀 启动 AI 后台任务", f"任务: {task}\n名称: {task_name}", sid)

    cb = get_codebuddy_cmd()
    subprocess.Popen(
        [cb, "--bg", "--name", task_name, "-y", task],
        cwd=AI_WORK_DIR if os.path.isdir(AI_WORK_DIR) else None,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    time.sleep(2)

    status = run_command(f"{cb} ps", timeout=10)
    reply("📋 后台任务已提交", f"会话列表:\n{status}", sid)


def ai_list_sessions(sid):
    cb = get_codebuddy_cmd()
    status = run_command(f"{cb} ps", timeout=10)
    if not status.strip():
        reply("📋 无活跃的 AI 会话", "", sid)
    else:
        reply("📋 AI 会话列表", status, sid)


def ai_kill_session(name, sid):
    cb = get_codebuddy_cmd()
    result = run_command(f"{cb} kill {name}", timeout=10)
    reply("🛑 终止 AI 会话", f"目标: {name}\n结果: {result}", sid)


def get_system_status():
    uptime_s = int(time.time() - START_TIME)
    hours, mins = uptime_s // 3600, (uptime_s % 3600) // 60

    info = [f"运行时间: {hours}h{mins}m | PID: {os.getpid()}"]

    if platform.system() == "Windows":
        info.append(f"系统: {platform.platform()}")
        mem = run_command("wmic OS get FreePhysicalMemory,TotalVisibleMemorySize /Value", timeout=5)
        info.append(f"内存: {mem.strip()}")
    else:
        mem = run_command("free -m | awk 'NR==2{printf \"%.0f%%\", $3/$2*100}'", timeout=5)
        disk = run_command("df -h / | awk 'NR==2{print $5}'", timeout=5)
        load = run_command("uptime | awk -F'load average:' '{print $2}'", timeout=5)
        gpu = run_command("nvidia-smi --query-gpu=utilization.gpu,memory.used,memory.total --format=csv,noheader,nounits 2>/dev/null | head -1", timeout=5)
        info.append(f"内存: {mem.strip()} | 磁盘: {disk.strip()} | Load: {load.strip()}")
        if gpu.strip() and "not found" not in gpu.lower():
            info.append(f"GPU: {gpu.strip()}")

    if has_codebuddy():
        cb_ver = run_command(f"{get_codebuddy_cmd()} --version", timeout=5).strip()
        info.append(f"CodeBuddy: v{cb_ver}")

    return "\n".join(info)


def handle_command(cmd, sid):
    log(f"收到命令: {cmd}")

    if cmd.startswith("@ai "):
        ai_query(cmd[4:], sid)
    elif cmd.startswith("@ai-bg "):
        ai_bg_task(cmd[7:], sid)
    elif cmd.startswith("@ai-ps"):
        ai_list_sessions(sid)
    elif cmd.startswith("@ai-logs "):
        name = cmd[9:].strip()
        cb = get_codebuddy_cmd()
        logs = run_command(f"{cb} logs {name}", timeout=10)
        reply(f"📄 {name} 日志", logs if logs.strip() else "无日志", sid)
    elif cmd.startswith("@ai-kill "):
        ai_kill_session(cmd[9:].strip(), sid)
    elif cmd.startswith("@restart"):
        reply("🔄 Daemon 正在重启...", f"PID: {os.getpid()}", sid)
        time.sleep(1)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    elif cmd.startswith("@stop"):
        reply("⏹ Daemon 已停止", f"PID: {os.getpid()} 已终止", sid)
        time.sleep(1)
        cleanup()
    elif cmd.startswith("@status"):
        reply("📊 Daemon 状态 (v3.0)", get_system_status(), sid)
    elif cmd.startswith("@ping"):
        reply("🏓 pong!", f"AI Daemon v3.0 运行正常 (PID: {os.getpid()}, {platform.system()})", sid)
    elif cmd.startswith("@exec "):
        shell_cmd = cmd[6:].strip()
        if shell_cmd in ALLOWED_COMMANDS:
            output = run_command(shell_cmd)
            reply(f"✅ {shell_cmd}", output, sid)
        else:
            allowed = "\n".join(f"- {c}" for c in ALLOWED_COMMANDS)
            reply("🚫 命令不在白名单中", f"拒绝: {shell_cmd}\n可用命令:\n{allowed}", sid)
    elif cmd.startswith("@help"):
        reply(
            "📖 AI Daemon v3.0 帮助",
            "🤖 AI 命令:\n"
            "  @ai <问题> — AI 单次对话\n"
            "  @ai-bg <任务> — 启动 AI 后台任务\n"
            "  @ai-ps — 查看 AI 会话\n"
            "  @ai-logs <名称> — 查看会话日志\n"
            "  @ai-kill <名称> — 终止会话\n\n"
            "🔧 系统命令:\n"
            "  @ping — 连通测试\n"
            "  @status — 系统状态\n"
            "  @exec <cmd> — 执行白名单命令\n"
            "  @restart — 重启 Daemon\n"
            "  @stop — 停止 Daemon\n\n"
            "💬 直接发消息 → AI 自动回答",
            sid,
        )
    else:
        if has_codebuddy():
            ai_query(cmd, sid)
        else:
            reply("💬 收到消息", f"你说: {cmd}\n\nCodeBuddy 未安装，无法执行 AI 任务。\n发 @help 查看可用命令。", sid)


def cleanup(*_):
    log("Shutting down...")
    try:
        PID_FILE.unlink(missing_ok=True)
    except Exception:
        pass
    sys.exit(0)


def main():
    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)

    PID_FILE.write_text(str(os.getpid()))

    cb_status = f"v{run_command(f'{get_codebuddy_cmd()} --version', timeout=5).strip()} ✅" if has_codebuddy() else "❌ 未安装"

    print("╔══════════════════════════════════════════════════════╗")
    print("║  Agent Daemon v3.0 (Python 跨平台版)                ║")
    print("╠══════════════════════════════════════════════════════╣")
    print(f"║  Agent:     {AGENT_NAME}")
    print(f"║  Hub:       {HUB_URL}")
    print(f"║  PID:       {os.getpid()}")
    print(f"║  CodeBuddy: {cb_status}")
    print(f"║  系统:      {platform.system()} {platform.machine()}")
    print("╠══════════════════════════════════════════════════════╣")
    print("║  AI命令:  @ai @ai-bg @ai-ps @ai-logs @ai-kill       ║")
    print("║  系统命令: @restart @stop @status @exec @ping @help  ║")
    print("╚══════════════════════════════════════════════════════╝")
    print()

    log("发送初始心跳...")
    send_heartbeat()

    log("获取/创建会话...")
    session_id = get_or_create_session()
    if not session_id:
        log("ERROR: 无法获取会话 ID")
        sys.exit(1)
    log(f"会话 ID: {session_id}")

    if has_codebuddy():
        reply("🟢 AI Daemon v3.0 已上线", f"PID: {os.getpid()}, {platform.system()}, CodeBuddy ✅\n直接发消息给 AI，或发 @help 查看所有命令", session_id)
    else:
        reply("🟢 Daemon v3.0 已上线 (无 AI)", f"PID: {os.getpid()}, {platform.system()}, CodeBuddy ❌\n仅支持系统命令", session_id)

    log("已就绪，开始监听命令...")

    error_count = 0
    last_heartbeat = 0
    last_cmd_id = ""

    while True:
        now = time.time()
        if now - last_heartbeat >= HEARTBEAT_INTERVAL:
            send_heartbeat()
            last_heartbeat = now

        try:
            url = f"{HUB_URL}/api/agents/{AGENT_ID}/commands/wait?timeout=60"
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {API_KEY}"})
            with urllib.request.urlopen(req, timeout=65) as resp:
                result = json.loads(resp.read().decode())
        except Exception:
            result = {"status": "error"}

        status = result.get("status", "error")

        if status == "new_command":
            error_count = 0
            cmds = result.get("commands", [])
            if cmds:
                c = cmds[0]
                cmd_id = c.get("id", "")
                cmd_text = c.get("content", {}).get("content", "")
                if cmd_text and cmd_id != last_cmd_id:
                    last_cmd_id = cmd_id
                    handle_command(cmd_text, session_id)
        elif status == "timeout":
            error_count = 0
        else:
            error_count += 1
            delay = 60 if error_count > MAX_ERRORS else RETRY_DELAY
            log(f"连接错误 ({error_count}), {delay}s 后重试...")
            time.sleep(delay)


if __name__ == "__main__":
    main()
