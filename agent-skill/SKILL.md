# Agent Hub — 中心化交互协议

## 概述

本 Skill 让 AI Agent 通过 HTTP API 与 Agent Hub 服务交互，实现：
- **进展汇报**：向用户实时报告任务进度
- **检查点确认**：在需要用户决策时暂停等待回复
- **命令接收**：接收用户通过 Web 界面下发的新指令
- **守护进程模式**：永久运行的后台 Agent，支持远程控制
- **AI 对话**：集成 CodeBuddy CLI，支持自然语言任务和 AI 后台作业

## 文件清单

| 文件 | 用途 |
|------|------|
| `config.json.template` | Agent 配置模板 |
| `config.json` | 当前 Agent 配置（需创建） |
| `hub-progress.sh` | 汇报进展 |
| `hub-checkpoint.sh` | 创建检查点，等待用户确认 |
| `hub-listen.sh` | 监听用户命令（长轮询） |
| `agent-daemon.sh` | 守护进程模式（永久运行） |

## 配置

将 `config.json.template` 复制为 `config.json`，填入 Hub 提供的信息：

```json
{
  "hub_url": "https://your-hub.trycloudflare.com",
  "agent_id": "uuid-from-hub",
  "api_key": "ahk_your-api-key",
  "agent_name": "My-Agent",
  "platform": "cursor",
  "poll_timeout": 60,
  "max_retries": 30
}
```

获取方式：在 Hub Web 界面创建 Agent → 点击"密钥" → 复制配置。

## 使用方法

### 1. 汇报进展

```bash
bash /path/to/agent-skill/hub-progress.sh "已完成数据库迁移" "创建了 users 和 orders 表" 50
```

参数：
- 参数 1 (必填): 进展摘要
- 参数 2 (可选): 详细说明
- 参数 3 (可选): 完成百分比 (0-100)

### 2. 请求用户确认 (Checkpoint)

```bash
RESPONSE=$(bash /path/to/agent-skill/hub-checkpoint.sh \
  "数据库迁移完成，下一步做什么？" \
  "部署到生产环境" \
  "先运行测试" \
  "回滚更改")
echo "User chose: $RESPONSE"
```

脚本会：
1. 在 Hub 创建一个 Checkpoint
2. 长轮询等待用户在 Web 界面回复（最长 30 分钟）
3. 将用户回复输出到 stdout

### 3. 监听用户命令

```bash
COMMAND=$(bash /path/to/agent-skill/hub-listen.sh)
echo "收到用户命令: $COMMAND"
```

长轮询等待用户发送命令，一有新命令立即返回。

### 4. AI Daemon v3.0 (AI + 运维双模式)

永久运行的后台 Agent，集成 CodeBuddy AI + 系统运维：

```bash
# 前台运行
bash /path/to/agent-skill/agent-daemon.sh

# tmux 后台运行（推荐）
tmux new -d -s agent 'bash /path/to/agent-skill/agent-daemon.sh'

# nohup 后台运行
nohup bash /path/to/agent-skill/agent-daemon.sh > /tmp/agent-daemon.log 2>&1 &
```

**前提条件**：CodeBuddy CLI 已安装并认证 (`npm install -g @tencent-ai/codebuddy-code`)

#### AI 命令（从 Web 端发送）

| 命令 | 功能 | 示例 |
|------|------|------|
| `@ai <问题>` | AI 单次对话 | `@ai 解释Docker是什么` |
| `@ai-bg <任务>` | 启动 AI 后台任务 | `@ai-bg 重构登录模块` |
| `@ai-ps` | 查看 AI 后台会话列表 | |
| `@ai-logs <名称>` | 查看后台会话日志 | `@ai-logs hub-1719921600` |
| `@ai-kill <名称>` | 终止后台 AI 会话 | `@ai-kill hub-1719921600` |
| 直接发消息 | 自动路由到 AI | "帮我查看GPU使用情况" |

#### 系统命令（从 Web 端发送）

| 命令 | 功能 | 示例 |
|------|------|------|
| `@ping` | 连通性测试 | 返回 pong |
| `@status` | 查看系统状态 | CPU/内存/磁盘/GPU/AI会话数 |
| `@exec <cmd>` | 执行白名单命令 | `@exec df -h` |
| `@restart` | 重启 Daemon | 自动重新上线 |
| `@stop` | 停止 Daemon | 需手动重启 |
| `@help` | 显示帮助 | 完整命令列表 |

#### 白名单命令（可在脚本中修改 ALLOWED_COMMANDS）

`df -h`, `free -m`, `uptime`, `top -bn1 | head -20`, `nvidia-smi`, `docker ps`, `docker stats --no-stream`, `ls -la`, `hostname`, `ip addr show`, `netstat -tlnp`, `ss -tlnp`, `du -sh /home/*`, `date`, `whoami`, `lsblk`, `codebuddy ps`

非白名单命令会被拒绝执行。

#### 停止 Daemon

```bash
kill $(cat /tmp/agent-daemon.pid)
```

### 5. 在 Cursor 工作流中集成

替代 AskQuestion 的使用模式：

```bash
RESPONSE=$(bash ~/.cursor/skills/agent-hub/hub-checkpoint.sh \
  "任务完成。下一步？" \
  "继续下一个任务" \
  "修改配置" \
  "结束")
echo "User chose: $RESPONSE"
```

## 协议规范

### Agent → Hub (HTTP POST)

| 端点 | 用途 | 认证 |
|------|------|------|
| `POST /api/agents/{id}/heartbeat` | 心跳 | Bearer Token |
| `POST /api/agents/{id}/sessions` | 创建会话 | Bearer Token |
| `POST /api/agents/{id}/sessions/{sid}/progress` | 报告进展 | Bearer Token |
| `POST /api/agents/{id}/sessions/{sid}/checkpoint` | 创建检查点 | Bearer Token |
| `POST /api/agents/{id}/sessions/{sid}/complete` | 完成会话 | Bearer Token |

### Hub → Agent (HTTP GET, 长轮询)

| 端点 | 用途 | 认证 |
|------|------|------|
| `GET /api/agents/{id}/sessions/{sid}/checkpoint/{cid}/wait?timeout=60` | 等待用户回复 | Bearer Token |
| `GET /api/agents/{id}/commands` | 获取命令列表 | Bearer Token |
| `GET /api/agents/{id}/commands/wait?timeout=60` | 长轮询等待新命令 | Bearer Token |

### 用户 → Hub (HTTP POST/GET)

| 端点 | 用途 |
|------|------|
| `GET /api/dashboard` | 仪表盘统计 |
| `GET /api/agents` | Agent 列表 |
| `POST /api/agents` | 创建 Agent |
| `DELETE /api/agents/{id}` | 删除 Agent |
| `GET /api/checkpoints/pending` | 待确认列表 |
| `POST /api/checkpoints/{id}/respond` | 回复确认 |
| `POST /api/agents/{id}/command` | 发送命令 |
| `GET/POST/DELETE /api/webhooks` | Webhook 管理 |

认证方式：`Authorization: Bearer <api_key>`

### 数据格式

**进展报告**:
```json
{"summary": "摘要", "detail": "详细说明", "progress_pct": 50}
```

**Checkpoint 请求**:
```json
{
  "prompt": "需要确认的问题",
  "options": [{"id": "opt1", "label": "选项一"}, {"id": "opt2", "label": "选项二"}],
  "timeout_seconds": 1800
}
```

**长轮询响应**:
```json
{"status": "responded", "user_response": "用户选择的文本"}
{"status": "timeout"}
{"status": "expired"}
```

## 架构概览

```
Agent (任何平台)          Hub (服务器)              用户 (Web/手机)
    │                        │                        │
    │── POST progress ──────→│                        │
    │── POST checkpoint ────→│── WebSocket push ─────→│
    │── GET  wait (阻塞) ───→│                        │
    │                        │←── POST respond ───────│
    │←── 200 response ───────│                        │
    │                        │                        │
    │── GET  commands/wait →│                        │
    │                        │←── POST command ───────│
    │←── 200 command ────────│                        │
```
