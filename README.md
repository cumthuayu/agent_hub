# Agent Hub — 中心化 AI Agent 管理与交互平台

让任何 AI Agent（Cursor IDE/CLI、Claude Code、GitHub Copilot、自定义脚本）都能通过统一服务与用户实时交互。

## 功能

- **进展汇报** — Agent 实时报告任务进度，用户在 Web 上查看
- **检查点确认** — Agent 在需要决策时暂停等待用户回复（HTTP 长轮询）
- **命令下发** — 用户在 Web 上向 Agent 发送新指令
- **多 Agent 管理** — 同时管理多个 Agent，保留完整对话记录
- **Agent 记忆系统** — 每个 Agent 自动关联持久化 SKILL.md 文件，记录工作流、凭证、关键信息
- **全文检索 (RAG)** — SQLite FTS5 索引记忆内容，支持中文语义搜索
- **Webhook 通知** — 支持企业微信、钉钉、飞书、Slack 消息推送
- **公网访问** — 通过 Cloudflared 隧道，手机/任何设备都能访问

## 快速开始

### 1. 启动服务

```bash
bash /home/hua/project/agent-hub/start.sh
```

输出：
```
══════════════════════════════════════════════
  ✅ Agent Hub 启动完成
  本地访问:   http://localhost:9000
  公网访问:   https://xxx.trycloudflare.com
══════════════════════════════════════════════
```

### 2. 创建 Agent

打开 Web 界面 → 点击"+ 创建 Agent" → 保存生成的 `config.json`

### 3. 安装 Skill 到 Agent 环境

```bash
mkdir -p ~/.cursor/skills/agent-hub
cp /home/hua/project/agent-skill/* ~/.cursor/skills/agent-hub/
# 把第 2 步的 config.json 覆盖到这里
```

### 4. 在 Agent 中使用

```bash
# 汇报进展
bash ~/.cursor/skills/agent-hub/hub-progress.sh "完成数据库迁移" "详细说明" 50

# 创建 Checkpoint (阻塞等待用户在 Web 上回复)
RESPONSE=$(bash ~/.cursor/skills/agent-hub/hub-checkpoint.sh \
  "任务完成，下一步？" \
  "部署到生产" \
  "运行测试" \
  "回滚")
echo "用户选择: $RESPONSE"
```

### 5. 在 Web 界面上交互

- 查看 Agent 进展消息流
- 回复待确认的检查点
- 向 Agent 下发命令
- 管理 Webhook 通知

## 项目结构

```
/home/hua/project/
├── DESIGN.md                   # 技术设计文档
├── README.md                   # 本文件
├── agent-hub/                  # 后端服务 (FastAPI)
│   ├── app/
│   │   ├── main.py             # 入口 + 静态文件服务
│   │   ├── models.py           # SQLAlchemy 数据模型
│   │   ├── database.py         # SQLite 数据库连接
│   │   ├── schemas.py          # Pydantic 请求/响应模型
│   │   ├── auth.py             # API Key 认证
│   │   ├── routers/
│   │   │   ├── agents.py       # Agent 管理 + Dashboard API
│   │   │   ├── agent_api.py    # Agent 侧 API (心跳/进展/Checkpoint/长轮询)
│   │   │   ├── user_api.py     # 用户侧 API (回复/命令/Webhook)
│   │   │   └── websocket.py    # WebSocket 实时推送
│   │   └── services/
│   │       ├── notification.py # Webhook 通知 + WebSocket 广播
│   │       ├── memory.py       # Agent 记忆文件管理
│   │       └── rag.py          # SQLite FTS5 全文检索
│   ├── static/index.html       # Web 前端 (React + Tailwind, CDN)
│   ├── data/
│   │   ├── hub.db              # SQLite 数据库 (自动创建)
│   │   ├── memory_search.db    # FTS5 检索索引
│   │   └── memories/           # Agent 记忆目录 ({id}/SKILL.md)
│   ├── requirements.txt        # Python 依赖
│   └── start.sh                # 一键启动脚本
├── agent-skill/                # Agent Skill 文件
│   ├── SKILL.md                # Skill 使用文档
│   ├── config.json.template    # 配置模板
│   ├── config.json             # 实际配置 (含密钥，不要提交)
│   ├── hub-checkpoint.sh       # 创建 Checkpoint 并长轮询等待
│   └── hub-progress.sh         # 汇报进展
└── venv/                       # Python 虚拟环境
```

## 架构概览

```
┌────────────┐  HTTP POST   ┌──────────────┐  WebSocket   ┌──────────┐
│  AI Agent  │─────────────→│  FastAPI      │←────────────→│  Web UI  │
│  (Skill)   │←─────────────│  (Port 9000)  │─────────────→│ (浏览器)  │
└────────────┘  Long Poll    │              │  HTTP        └──────────┘
                             │  ┌──────────┐│
                             │  │ SQLite   ││
                             │  └──────────┘│
                             │  ┌──────────┐│
                             │  │ Webhook  ││→ 企业微信/钉钉/飞书/Slack
                             │  └──────────┘│
                             └──────────────┘
                                    │
                              Cloudflared
                                    │
                              公网 HTTPS
```

### 核心交互流程

```
Agent (Skill 脚本)              Server                     User (Web)
      │                            │                           │
      │── POST /checkpoint ──────→│── WS push ──────────────→│
      │   {问题 + 选项}            │── Webhook ──→ 企业微信    │
      │                            │                           │
      │── GET /wait ────────────→│         (用户在 Web 回复)  │
      │   (挂起最多 60s)           │←── POST /respond ────────│
      │←── 200 {response} ───────│                           │
      │                            │                           │
      │   Agent 继续执行           │                           │
```

## API 参考

### Agent 侧 API (需要 Bearer Token)

| Method | Path | 说明 |
|--------|------|------|
| POST | `/api/agents/{id}/heartbeat` | 心跳 |
| POST | `/api/agents/{id}/sessions` | 创建会话 |
| POST | `/api/agents/{id}/sessions/{sid}/progress` | 报告进展 |
| POST | `/api/agents/{id}/sessions/{sid}/checkpoint` | 创建检查点 |
| GET | `/api/agents/{id}/sessions/{sid}/checkpoint/{cid}/wait?timeout=60` | 长轮询等待回复 |
| GET | `/api/agents/{id}/commands` | 获取用户命令 |
| POST | `/api/agents/{id}/sessions/{sid}/complete` | 完成会话 |
| GET | `/api/agents/{id}/memory` | 读取记忆文件 |
| PUT | `/api/agents/{id}/memory` | 覆写记忆文件 |
| POST | `/api/agents/{id}/memory` | 追加记忆 (指定 section) |

### 用户侧 API

| Method | Path | 说明 |
|--------|------|------|
| GET | `/api/dashboard` | 仪表板概览 |
| GET | `/api/agents` | Agent 列表 |
| POST | `/api/agents` | 创建 Agent |
| DELETE | `/api/agents/{id}` | 删除 Agent |
| GET | `/api/sessions/{sid}/messages` | 会话消息 |
| GET | `/api/checkpoints/pending` | 待确认项 |
| POST | `/api/checkpoints/{cid}/respond` | 回复检查点 |
| POST | `/api/agents/{id}/command` | 下发命令 |
| WS | `/ws/live` | WebSocket 实时推送 |
| GET | `/api/webhooks` | Webhook 列表 |
| POST | `/api/webhooks` | 创建 Webhook |
| DELETE | `/api/webhooks/{id}` | 删除 Webhook |
| GET | `/api/agents/{id}/memory` | 读取记忆文件 |
| GET | `/api/agents/{id}/memory/info` | 记忆文件元数据 |
| PUT | `/api/agents/{id}/memory` | 覆写记忆文件 |
| POST | `/api/agents/{id}/memory` | 追加记忆 |
| POST | `/api/agents/{id}/memory/search` | 全文检索记忆 |
| GET | `/api/agents/{id}/memory/recent` | 最近记忆条目 |
| GET | `/api/agents/{id}/memory/stats` | 记忆统计 |
| POST | `/api/agents/{id}/memory/reindex` | 重建检索索引 |

## 运维

### 启动/停止

```bash
# 启动
bash /home/hua/project/agent-hub/start.sh

# 停止
fuser -k 9000/tcp

# 查看日志
tail -f /tmp/agent-hub-logs/backend.log
```

### 数据库

数据存储在 `/home/hua/project/agent-hub/data/hub.db` (SQLite)。

```bash
# 备份
cp /home/hua/project/agent-hub/data/hub.db ~/backup-hub-$(date +%Y%m%d).db

# 重置（清空所有数据）
rm -f /home/hua/project/agent-hub/data/hub.db
# 重启服务会自动重建表
```

### Cloudflared

每次启动 `start.sh` 会自动创建新的 Cloudflared 隧道。URL 是随机的，重启后会变。

如需固定域名：
1. 注册 Cloudflare 账号
2. `cloudflared tunnel login`
3. 创建命名隧道并绑定域名

### 记忆文件系统

每个 Agent 自动关联一个 `SKILL.md` 记忆文件，存储在 `data/memories/{agent_id}/`。

```
data/memories/{agent_id}/
├── SKILL.md       ← 主记忆文件 (Markdown)
└── .meta.json     ← 元数据 (版本/压缩次数)
```

**记忆文件结构：**
- `## 工作流摘要` — Agent 主要任务流程
- `## 关键信息` — 重要配置、路径等
- `## 凭证与密钥` — 账号密码、SSH Key 等
- `## 操作日志` — 时间戳+操作记录（自动入 FTS5 索引）

**大小管理：** 上限 1GB，达到 90% 时自动压缩（保留头部+最新 30% 日志）。

**全文检索：** 追加的记忆自动索引到 SQLite FTS5，支持中文分词搜索。

### 后续可扩展

- **PostgreSQL 迁移** — 改 `DATABASE_URL` 即可，SQLAlchemy 已抽象
- **用户认证** — 添加 JWT 登录
- **向量检索升级** — 替换 FTS5 为 ChromaDB/FAISS 向量语义搜索
- **Agent 日志查看** — 在 Web 上实时看 Agent 执行日志
- **多节点** — 用 Redis 替代内存中的 asyncio.Event
- **固定域名** — Cloudflared Named Tunnel 或 Nginx 反向代理

## 技术栈

| 组件 | 技术 |
|------|------|
| 后端 | Python 3.13 + FastAPI + SQLAlchemy + aiosqlite |
| 前端 | React 18 (CDN) + Tailwind CSS (CDN) |
| 数据库 | SQLite (可迁移 PostgreSQL) |
| 检索 | SQLite FTS5 全文检索 (中文分词) |
| 记忆 | 文件系统 SKILL.md + FTS5 RAG 索引 |
| 通信 | HTTP 长轮询 (Agent) + WebSocket (前端) |
| 通知 | 企业微信 / 钉钉 / 飞书 / Slack / 通用 Webhook |
| 公网 | Cloudflared Tunnel (免费) |
| 认证 | API Key (Agent) |

---

*创建时间: 2026-07-02*
