# Agent Hub — 中心化 Agent 管理与交互平台

> 让任何 AI Agent（Cursor、Claude Code、Copilot、自定义 Agent 等）都能通过统一服务与用户实时交互。

---

## 1. 项目目标

| 目标 | 说明 |
|------|------|
| **进展汇报** | Agent 在执行任务时，向服务器报告阶段性进展、请求用户确认或选择方案 |
| **用户交互** | 用户通过 Web 前端查看所有 Agent 状态，回复确认、下发新命令 |
| **多 Agent 管理** | 区分和管理多个 Agent，保留每次对话的关键内容 |
| **生命周期管理** | 用户可创建、暂停、恢复、删除 Agent；Agent 可自动注册和注销 |
| **跨平台兼容** | Cursor IDE/CLI、Claude Code、GitHub Copilot、自定义脚本 — 任何能发 HTTP 请求的 Agent |

---

## 2. 核心问题分析：Agent 如何与服务保持"长连接"

### 2.1 Agent 的技术约束

AI Agent（如 Cursor Agent）的本质是：**一次 turn 内执行多个 tool call，每个 tool call 是独立的**。

| 能力 | 说明 |
|------|------|
| ✅ 执行 Shell 命令 | `curl`、`python` 脚本等 |
| ✅ 读写文件 | 本地文件系统 |
| ✅ HTTP 请求 | 通过 curl 或 Python requests |
| ❌ 跨 tool call 保持状态 | 每次 Shell 调用是独立进程 |
| ❌ 后台守护进程 | Agent 无法启动并管理后台进程 |
| ❌ 真正的 WebSocket | 无法在多个 tool call 之间维持 WS 连接 |

### 2.2 方案对比

| 方案 | 原理 | 实时性 | 跨平台兼容 | 复杂度 | 推荐 |
|------|------|--------|-----------|--------|------|
| **A: HTTP 轮询** | Agent 定期 GET 查询是否有新指令 | 中 (取决于轮询间隔) | ✅ 极好 | 低 | ⭐ |
| **B: HTTP 长轮询** | Agent GET 请求挂起最多 N 秒，有新消息立即返回 | 高 | ✅ 极好 | 低 | ⭐⭐⭐ |
| **C: WebSocket** | 持久双向连接 | 极高 | ❌ 大多数 Agent 不支持 | 高 | ❌ |
| **D: SSE (Server-Sent Events)** | 服务端单向推送 | 高 | ⚠️ 部分支持 | 中 | ⚠️ |
| **E: 本地代理进程** | 在 Agent 机器运行 daemon | 极高 | ⚠️ 需额外部署 | 高 | ⚠️ |

### 2.3 推荐方案：HTTP 长轮询 (Long Polling)

**核心思路**：Agent 使用的 Skill 文件中提供一个 `checkpoint` 函数，该函数：

```
Agent (Skill)                          Server                           User (Web)
    │                                     │                                │
    │─── POST /api/checkpoint ───────────→│                                │
    │    {progress, options, ...}          │──── WebSocket push ──────────→│
    │                                     │     "Agent X 需要你的确认"       │
    │                                     │                                │
    │─── GET /api/checkpoint/{id}/wait ──→│         (用户在 Web 上点击)     │
    │    (挂起最多 60 秒)                  │←── POST /respond ─────────────│
    │←── 200 {user_response} ─────────────│                                │
    │                                     │                                │
    │    (Agent 继续执行)                  │                                │
```

**关键设计**：

1. **Agent → Server**: 始终用 HTTP POST（发送进展/创建 checkpoint）
2. **Server → Agent**: HTTP 长轮询 GET（Agent 等待用户回复，超时后重试）
3. **Server → Web**: WebSocket（前端实时收到 Agent 更新）
4. **Web → Server**: HTTP POST（用户发送回复/命令）

**为什么不用 WebSocket 给 Agent?**

Agent（如 Cursor）的每次 Shell tool call 是一个独立的进程。一个 curl 命令结束后，WebSocket 连接就断了。Agent 无法在下一个 tool call 中"续上"之前的 WebSocket。而 HTTP 长轮询可以在每次 tool call 中发起独立的 HTTP 请求，无需保持连接状态。

**长轮询的 Skill 实现伪代码**：

```bash
# agent_checkpoint.sh — Agent Skill 调用
RESPONSE=$(curl -s -X POST "$HUB_URL/api/agents/$AGENT_ID/checkpoint" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d "{
    \"type\": \"confirm\",
    \"summary\": \"$SUMMARY\",
    \"options\": $OPTIONS_JSON
  }")

CHECKPOINT_ID=$(echo "$RESPONSE" | jq -r '.checkpoint_id')

# 长轮询等待用户回复 (最多重试 N 次，每次挂起 60 秒)
for i in $(seq 1 30); do
  REPLY=$(curl -s --max-time 65 \
    "$HUB_URL/api/agents/$AGENT_ID/checkpoint/$CHECKPOINT_ID/wait" \
    -H "Authorization: Bearer $API_KEY")
  
  STATUS=$(echo "$REPLY" | jq -r '.status')
  if [ "$STATUS" = "responded" ]; then
    echo "$REPLY" | jq -r '.user_response'
    exit 0
  fi
  # status=timeout → 继续轮询
done
```

---

## 3. 系统架构

```
┌─────────────────────────────────────────────────────────────────┐
│                        Agent Hub 系统                            │
│                                                                 │
│  ┌─────────────┐     ┌─────────────────────────────────────┐   │
│  │  Web 前端    │────→│          API Gateway (FastAPI)       │   │
│  │  (React)    │←────│                                     │   │
│  │  Port 3000  │ WS  │  - REST API  (Agent & User)        │   │
│  └─────────────┘     │  - WebSocket (前端实时推送)          │   │
│                      │  - Long Poll  (Agent 等待回复)       │   │
│                      │  - Auth (API Key / JWT)             │   │
│                      └──────────┬──────────────────────────┘   │
│                                 │                               │
│                      ┌──────────▼──────────────────────────┐   │
│                      │        Service Layer                 │   │
│                      │                                     │   │
│                      │  AgentManager    — 生命周期管理      │   │
│                      │  SessionManager  — 会话/对话管理     │   │
│                      │  CheckpointManager — 检查点/确认管理 │   │
│                      │  NotificationService — 通知推送      │   │
│                      └──────────┬──────────────────────────┘   │
│                                 │                               │
│                      ┌──────────▼──────────────────────────┐   │
│                      │       Storage (PostgreSQL/SQLite)     │   │
│                      │                                     │   │
│                      │  agents / sessions / messages        │   │
│                      │  checkpoints / audit_logs            │   │
│                      └─────────────────────────────────────┘   │
│                                                                 │
└─────────────────────────────────────────────────────────────────┘
         ▲                    ▲                    ▲
         │ HTTP               │ HTTP               │ HTTP
    ┌────┴────┐         ┌────┴────┐          ┌────┴────┐
    │ Cursor  │         │ Claude  │          │ Custom  │
    │ Agent   │         │ Code    │          │ Script  │
    │ (Skill) │         │ (Skill) │          │ (SDK)   │
    └─────────┘         └─────────┘          └─────────┘
```

---

## 4. 数据模型

### 4.1 Agent

```sql
CREATE TABLE agents (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          VARCHAR(100) NOT NULL,
    platform      VARCHAR(50) NOT NULL,     -- cursor / claude-code / copilot / custom
    description   TEXT,
    api_key       VARCHAR(64) UNIQUE NOT NULL, -- Agent 认证密钥
    status        VARCHAR(20) DEFAULT 'idle', -- idle / running / paused / error / stopped
    config        JSONB DEFAULT '{}',        -- Agent 特定配置
    last_heartbeat TIMESTAMP,
    created_at    TIMESTAMP DEFAULT NOW(),
    updated_at    TIMESTAMP DEFAULT NOW()
);
```

### 4.2 Session (会话)

```sql
CREATE TABLE sessions (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    agent_id      UUID REFERENCES agents(id) ON DELETE CASCADE,
    title         VARCHAR(200),
    task_summary  TEXT,                       -- 当前任务摘要
    status        VARCHAR(20) DEFAULT 'active', -- active / completed / archived
    metadata      JSONB DEFAULT '{}',
    created_at    TIMESTAMP DEFAULT NOW(),
    updated_at    TIMESTAMP DEFAULT NOW()
);
```

### 4.3 Message (消息)

```sql
CREATE TABLE messages (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id    UUID REFERENCES sessions(id) ON DELETE CASCADE,
    role          VARCHAR(20) NOT NULL,       -- agent / user / system
    type          VARCHAR(30) NOT NULL,       -- progress / checkpoint / command / response / error / heartbeat
    content       JSONB NOT NULL,             -- 结构化内容
    created_at    TIMESTAMP DEFAULT NOW()
);
```

### 4.4 Checkpoint (检查点 — 需要用户回复的消息)

```sql
CREATE TABLE checkpoints (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id      UUID REFERENCES sessions(id) ON DELETE CASCADE,
    message_id      UUID REFERENCES messages(id),
    status          VARCHAR(20) DEFAULT 'pending', -- pending / responded / expired / cancelled
    prompt          TEXT NOT NULL,              -- 问题描述
    options         JSONB,                      -- 选项列表 [{id, label}]
    user_response   TEXT,                       -- 用户回复
    responded_at    TIMESTAMP,
    expires_at      TIMESTAMP,                  -- 超时时间
    created_at      TIMESTAMP DEFAULT NOW()
);
```

---

## 5. API 设计

### 5.1 Agent 端 API (给 Skill 文件用)

| Method | Path | 说明 |
|--------|------|------|
| POST | `/api/agents/register` | Agent 自注册（获取 agent_id + api_key） |
| POST | `/api/agents/{id}/heartbeat` | 心跳 + 状态更新 |
| POST | `/api/agents/{id}/sessions` | 创建新会话 |
| POST | `/api/agents/{id}/sessions/{sid}/progress` | 报告进展 |
| POST | `/api/agents/{id}/sessions/{sid}/checkpoint` | 创建检查点（需要用户确认） |
| GET | `/api/agents/{id}/sessions/{sid}/checkpoint/{cid}/wait?timeout=60` | 长轮询等待用户回复 |
| GET | `/api/agents/{id}/commands` | 获取待处理的用户命令 |
| POST | `/api/agents/{id}/sessions/{sid}/complete` | 标记会话完成 |

### 5.2 Web 前端 API (给用户用)

| Method | Path | 说明 |
|--------|------|------|
| GET | `/api/dashboard` | 仪表板概览 |
| GET | `/api/agents` | 列出所有 Agent |
| POST | `/api/agents` | 创建 Agent (返回 api_key) |
| DELETE | `/api/agents/{id}` | 删除 Agent |
| PATCH | `/api/agents/{id}` | 更新 Agent 配置/状态 |
| GET | `/api/agents/{id}/sessions` | 获取 Agent 的会话列表 |
| GET | `/api/sessions/{sid}/messages` | 获取会话消息 |
| POST | `/api/checkpoints/{cid}/respond` | 回复检查点 |
| POST | `/api/agents/{id}/command` | 向 Agent 下发命令 |
| WS | `/ws/live` | WebSocket 实时推送 |

---

## 6. Agent Skill 文件设计

每个 Agent 需要一个统一的 Skill 文件，定义与 Hub 的交互协议。

### 6.1 Skill 文件结构

```
~/.cursor/skills/agent-hub/
├── SKILL.md              # Skill 说明 + Agent 行为规范
├── config.json           # Hub URL + Agent 凭证
├── hub-checkpoint.sh     # checkpoint 脚本 (Shell 调用)
├── hub-progress.sh       # 进展汇报脚本
├── hub-command.sh        # 获取用户命令脚本
└── hub.py                # Python SDK (可选)
```

### 6.2 config.json

```json
{
  "hub_url": "https://agent-hub.trycloudflare.com",
  "agent_id": "uuid-xxx",
  "api_key": "ak_xxxxxxxxxxxxxxxx",
  "agent_name": "Cursor-Main",
  "platform": "cursor",
  "default_timeout": 60,
  "poll_interval": 5
}
```

### 6.3 Skill 核心协议 (SKILL.md 中定义的行为规范)

```markdown
## Agent Hub 交互协议

当你需要与用户确认时，**不要使用 AskQuestion**，而是调用 Hub checkpoint：

1. 汇报进展:
   bash ~/.cursor/skills/agent-hub/hub-progress.sh "完成了数据库迁移，共处理 150 条记录"

2. 请求用户确认:
   RESPONSE=$(bash ~/.cursor/skills/agent-hub/hub-checkpoint.sh \
     "数据库迁移完成。接下来做什么？" \
     "继续部署到生产环境" \
     "先运行测试" \
     "回滚更改")
   
   # RESPONSE 包含用户选择，继续执行

3. 接收用户新命令:
   COMMAND=$(bash ~/.cursor/skills/agent-hub/hub-command.sh)
```

### 6.4 结构化消息格式

```json
// 进展汇报
{
  "type": "progress",
  "summary": "已完成第 2/5 步：数据库 Schema 创建",
  "detail": "创建了 users, orders, products 三个表",
  "progress_pct": 40,
  "files_changed": ["migrations/001_init.sql"],
  "metadata": {}
}

// 检查点 (需要确认)
{
  "type": "checkpoint",
  "prompt": "发现 3 个 linter 错误，如何处理？",
  "options": [
    {"id": "fix", "label": "自动修复所有错误"},
    {"id": "skip", "label": "跳过，继续其他任务"},
    {"id": "stop", "label": "停止，等待进一步指示"}
  ],
  "context": {
    "errors": ["line 15: unused import", "line 42: type error", "line 89: missing return"]
  }
}

// 用户命令
{
  "type": "command",
  "content": "先修复 type error，其他的忽略",
  "priority": "normal"
}
```

---

## 7. 技术选型

### 7.1 后端

| 组件 | 选型 | 理由 |
|------|------|------|
| Web 框架 | **FastAPI** (Python) | 异步支持好，WebSocket 原生支持，与现有项目一致 |
| 数据库 | **待确认** (SQLite vs PostgreSQL) | 见下方讨论 |
| ORM | **SQLAlchemy** + alembic | 成熟稳定，支持异步 |
| 认证 | **API Key** (Agent) + **JWT** (Web 用户) | Agent 用简单 key，Web 用标准 JWT |
| 实时推送 | **WebSocket** (前端) + **Long Polling** (Agent) | 分别适配两种客户端 |
| 任务队列 | **暂不需要** (后续可加 Celery/Redis) | MVP 阶段简化 |

### 7.2 前端

| 组件 | 选型 | 理由 |
|------|------|------|
| 框架 | **待确认** (React vs Vue vs 纯 HTML) | 见下方讨论 |
| 状态管理 | Zustand / Pinia | 轻量 |
| WebSocket | 原生 WebSocket API | 实时更新 |
| UI 库 | **待确认** | |

### 7.3 部署

| 组件 | 选型 | 理由 |
|------|------|------|
| Web 服务器 | Uvicorn + Nginx | 生产级 |
| 公网访问 | Cloudflared tunnel | 免费，已有经验 |
| 进程管理 | systemd / supervisord | 自动重启 |

---

## 8. 确认记录

| 问题 | 决策 | 日期 |
|------|------|------|
| Agent-Server 通信方式 | **HTTP 长轮询** (Long Polling) | 2026-07-02 |
| 数据库 | **SQLite** 起步，后续可迁移 PostgreSQL (用 SQLAlchemy 抽象层) | 2026-07-02 |
| 前端框架 | **React + Tailwind CSS** | 2026-07-02 |
| 通知能力 | 需要。先实现 **通用 Webhook**，可对接任何平台 | 2026-07-02 |
| Web 用户认证 | 暂不需要（MVP 阶段） | 2026-07-02 |
| Agent 认证 | **API Key** (注册时生成) | 2026-07-02 |
| AI 引擎 | **CodeBuddy CLI** (腾讯 AI，非交互模式 `-p -y`) | 2026-07-02 |

---

## 8.1 通知服务设计

```
Agent 创建 Checkpoint
       │
       ▼
Server 检测到新 Checkpoint
       │
       ├──→ WebSocket 推送给在线 Web 用户
       │
       └──→ Webhook 推送
            POST $WEBHOOK_URL
            {
              "event": "checkpoint_created",
              "agent_name": "Cursor-Main",
              "prompt": "数据库迁移完成，下一步？",
              "options": [...],
              "respond_url": "https://hub.xxx.com/api/checkpoints/{id}/respond",
              "web_url": "https://hub.xxx.com/#/agent/{id}/session/{sid}"
            }
```

Webhook 配置存在 Agent 或全局设置中，用户可配置多个 Webhook URL。

---

## 9. 实施计划

### Phase 1: 后端核心 (Day 1-2)

| 步骤 | 内容 | 产出 |
|------|------|------|
| 1.1 | 项目脚手架 | FastAPI 项目结构、依赖、配置 |
| 1.2 | 数据模型 + DB | SQLAlchemy models + SQLite + alembic 迁移 |
| 1.3 | Agent API | 注册、心跳、Session CRUD |
| 1.4 | Checkpoint API | 创建检查点、长轮询等待、用户回复 |
| 1.5 | WebSocket | 前端实时推送 |
| 1.6 | Webhook 通知 | 异步 HTTP POST 通知 |

### Phase 2: Agent Skill 文件 (Day 2)

| 步骤 | 内容 | 产出 |
|------|------|------|
| 2.1 | SKILL.md | Skill 说明文件（Agent 行为规范） |
| 2.2 | config.json | Hub 连接配置模板 |
| 2.3 | hub-checkpoint.sh | Shell 脚本：创建检查点并等待回复 |
| 2.4 | hub-progress.sh | Shell 脚本：汇报进展 |
| 2.5 | hub.py | Python SDK（可选，方便集成） |
| 2.6 | 端到端验证 | 模拟 Agent 调用 → 创建检查点 → 服务端接收 |

### Phase 3: Web 前端 (Day 3-4)

| 步骤 | 内容 | 产出 |
|------|------|------|
| 3.1 | 项目脚手架 | React + Vite + Tailwind |
| 3.2 | Agent 列表页 | 显示所有 Agent 及状态 |
| 3.3 | Agent 详情/会话页 | 查看会话消息流 |
| 3.4 | Checkpoint 交互 | 用户查看 Agent 的检查点并回复 |
| 3.5 | 命令输入 | 向 Agent 下发新命令 |
| 3.6 | 实时更新 | WebSocket 连接，自动刷新 |
| 3.7 | Agent 管理 | 创建/删除/暂停 Agent |

### Phase 4: 部署与集成 (Day 4-5)

| 步骤 | 内容 | 产出 |
|------|------|------|
| 4.1 | 静态文件服务 | FastAPI 托管 React 构建产物 |
| 4.2 | Cloudflared | 公网隧道，HTTPS 访问 |
| 4.3 | 启动脚本 | 一键启动所有服务 |
| 4.4 | 端到端测试 | 真实 Cursor Agent 完整测试 |
| 4.5 | 文档完善 | README + 部署文档 |

### 项目目录结构 (预期)

```
/home/hua/project/
├── DESIGN.md                     # 本文件 — 技术设计文档
├── agent-hub/                    # 后端服务
│   ├── app/
│   │   ├── main.py               # FastAPI 入口
│   │   ├── models.py             # SQLAlchemy 数据模型
│   │   ├── database.py           # DB 连接 + Session
│   │   ├── routers/
│   │   │   ├── agents.py         # Agent API
│   │   │   ├── sessions.py       # Session API
│   │   │   ├── checkpoints.py    # Checkpoint API (含长轮询)
│   │   │   ├── websocket.py      # WebSocket 前端推送
│   │   │   └── dashboard.py      # 仪表板 API
│   │   ├── services/
│   │   │   ├── agent_manager.py
│   │   │   ├── checkpoint_manager.py
│   │   │   └── notification.py   # Webhook 通知
│   │   └── schemas.py            # Pydantic 请求/响应模型
│   ├── alembic/                  # 数据库迁移
│   ├── requirements.txt
│   └── start.sh
├── agent-hub-web/                # React 前端
│   ├── src/
│   │   ├── App.tsx
│   │   ├── pages/
│   │   │   ├── Dashboard.tsx
│   │   │   ├── AgentList.tsx
│   │   │   ├── AgentDetail.tsx
│   │   │   └── SessionView.tsx
│   │   ├── components/
│   │   │   ├── CheckpointCard.tsx
│   │   │   ├── MessageStream.tsx
│   │   │   └── AgentStatusBadge.tsx
│   │   └── hooks/
│   │       └── useWebSocket.ts
│   ├── package.json
│   └── tailwind.config.js
└── agent-skill/                  # Agent Skill 文件
    ├── SKILL.md
    ├── config.json
    ├── hub-checkpoint.sh
    ├── hub-progress.sh
    └── hub.py
```

---

## 10. 实施状态

| Phase | 内容 | 状态 | 完成时间 |
|-------|------|------|---------|
| Phase 1 | 后端核心 (FastAPI + SQLite + Agent API + Checkpoint 长轮询 + WebSocket) | ✅ 完成 | 2026-07-02 |
| Phase 2 | Agent Skill 文件 (SKILL.md + hub-checkpoint.sh + hub-progress.sh) | ✅ 完成 | 2026-07-02 |
| Phase 3 | Web 前端 (React + Tailwind, Agent 控制台 + 对话界面 + Webhook 管理) | ✅ 完成 | 2026-07-02 |
| Phase 4 | 部署 + 端到端验证 (14 项测试全部通过) | ✅ 完成 | 2026-07-02 |
| 扩展 | Webhook 通知 (企业微信/钉钉/飞书/Slack/通用) | ✅ 完成 | 2026-07-02 |
| 扩展 | Cloudflared 公网隧道 | ✅ 完成 | 2026-07-02 |
| 扩展 | Cursor 环境集成 (Skill 安装到 ~/.cursor/skills/agent-hub/) | ✅ 完成 | 2026-07-02 |
| 扩展 | 命令即时送达 (hub-listen.sh + commands/wait 长轮询) | ✅ 完成 | 2026-07-02 |
| 扩展 | 前端静态资源本地托管 (vendor/) 解决手机黑屏 | ✅ 完成 | 2026-07-02 |
| 优化 | Web UI 全面重设计 (侧栏导航/气泡消息/Toast通知/移动端底部导航) | ✅ 完成 | 2026-07-02 |
| 优化 | API 错误处理 + 加载状态 + 重试机制 | ✅ 完成 | 2026-07-02 |
| 新增 | 心跳超时自动检测 (5分钟无心跳标记 offline) | ✅ 完成 | 2026-07-02 |
| 新增 | Agent 配置一键复制 (CopyConfigBtn 组件) | ✅ 完成 | 2026-07-02 |
| 新增 | Daemon Agent v2.0 (远程控制 + 命令白名单 + @restart/@stop) | ✅ 完成 | 2026-07-02 |
| 新增 | Web 端快捷命令按钮 (Ping/状态/磁盘/内存/GPU/重启/帮助) | ✅ 完成 | 2026-07-02 |
| **核心** | **AI Daemon v3.0** — 集成 CodeBuddy CLI (v2.114.2) | ✅ 完成 | 2026-07-02 |
| 新增 | @ai 单次 AI 对话 (非交互模式 codebuddy -p -y) | ✅ 完成 | 2026-07-02 |
| 新增 | @ai-bg 后台 AI 任务 (codebuddy --bg) | ✅ 完成 | 2026-07-02 |
| 新增 | @ai-ps / @ai-logs / @ai-kill AI 会话管理 | ✅ 完成 | 2026-07-02 |
| 新增 | 自然语言消息自动路由到 AI | ✅ 完成 | 2026-07-02 |
| 新增 | Web 前端 AI 快捷按钮 (AI问答/AI后台/AI会话) | ✅ 完成 | 2026-07-02 |
| **核心** | **Agent 记忆文件系统** — 每个 Agent 关联持久化 SKILL.md 记忆文件 | ✅ 完成 | 2026-07-02 |
| 新增 | 记忆文件 CRUD API (读取/覆写/追加到指定区块) + 1GB 限制自动压缩 | ✅ 完成 | 2026-07-02 |
| 新增 | 创建/删除 Agent 时自动初始化/清理记忆文件 | ✅ 完成 | 2026-07-02 |
| **核心** | **SQLite FTS5 全文检索 (RAG)** — 记忆自动入库+语义搜索 | ✅ 完成 | 2026-07-02 |
| 新增 | 追加记忆自动索引 / 全量重建索引 / 搜索/统计 API | ✅ 完成 | 2026-07-02 |
| 新增 | 前端记忆标签页 (查看/编辑/搜索) | ✅ 完成 | 2026-07-02 |

---

## 11. 项目目录结构 (实际)

```
/home/hua/project/
├── DESIGN.md                     # 技术设计文档（本文件）
├── agent-hub/                    # 后端服务
│   ├── app/
│   │   ├── main.py               # FastAPI 入口 + 心跳检测器
│   │   ├── models.py             # SQLAlchemy 数据模型
│   │   ├── schemas.py            # Pydantic 请求/响应模型
│   │   ├── database.py           # DB 连接 + Session
│   │   ├── auth.py               # API Key 认证
│   │   ├── routers/
│   │   │   ├── agents.py         # Dashboard + Agent CRUD
│   │   │   ├── agent_api.py      # Agent 侧 API (心跳/会话/进展/检查点/命令)
│   │   │   ├── user_api.py       # 用户侧 API (回复/命令/Webhook)
│   │   │   └── websocket.py      # WebSocket 前端推送
│   │   └── services/
│   │       ├── notification.py   # WebSocket + 长轮询事件 + Webhook
│   │       ├── memory.py         # Agent 记忆文件管理 (SKILL.md 生命周期)
│   │       └── rag.py            # SQLite FTS5 全文检索引擎
│   ├── static/
│   │   ├── index.html            # 前端单文件应用 (React + Tailwind)
│   │   └── vendor/               # 本地托管的 JS/CSS (react, babel, tailwind)
│   ├── data/
│   │   ├── hub.db                # SQLite 数据库
│   │   ├── memory_search.db      # FTS5 全文检索索引库
│   │   └── memories/             # Agent 记忆文件 ({agent_id}/SKILL.md)
│   ├── requirements.txt
│   └── start.sh                  # 一键启动脚本
└── agent-skill/                  # Agent Skill 文件
    ├── SKILL.md                  # Skill 使用文档
    ├── config.json.template      # 配置模板
    ├── config.json               # 当前配置
    ├── hub-checkpoint.sh         # 创建检查点并等待回复
    ├── hub-progress.sh           # 汇报进展
    ├── hub-listen.sh             # 监听用户命令（长轮询）
    └── agent-daemon.sh           # 守护进程 Agent（永久运行）
```

---

## 12. 运维指南

### 启动服务

```bash
bash /home/hua/project/agent-hub/start.sh
```

### 启动 Daemon Agent

```bash
# 为指定 Agent 启动 Daemon（需要先创建 config.json）
tmux new -d -s agent 'bash /home/hua/project/agent-skill/agent-daemon.sh'
```

### 查看日志

```bash
tail -f /tmp/agent-hub-logs/backend.log    # 后端日志
tail -f /tmp/agent-hub-logs/cloudflared.log  # 隧道日志
tail -f /tmp/agent-daemon.log              # Daemon 日志
```

### 停止服务

```bash
fuser -k 9000/tcp    # 停止后端
kill $(cat /tmp/agent-daemon.pid)  # 停止 Daemon
```

### 当前公网地址

`https://showers-collaborative-insights-submission.trycloudflare.com`

（每次重启 cloudflared 后 URL 会变化，使用 `--protocol http2` 参数启动更稳定）

---

*文档创建时间：2026-07-02*
*最后更新：2026-07-02 (Agent 记忆文件系统 + FTS5 RAG)*
*项目路径：/home/hua/project*
