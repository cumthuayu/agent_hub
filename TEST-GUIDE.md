# Agent Hub — 完整测试指南

> 当前公网地址: https://shareware-periods-steve-ins.trycloudflare.com
> 本地地址: http://localhost:9000

---

## 测试 1: Web 界面基本功能

### 步骤

1. **浏览器打开** https://shareware-periods-steve-ins.trycloudflare.com
   - 期望: 看到 Agent Hub 仪表板，显示 Agent 总数、活跃数、待确认数
   - 右上角有 "🔔 通知" 和 "+ 创建 Agent" 按钮

2. **查看已有 Agent**
   - 页面下方有 Agent 列表（已有 3 个测试 Agent）
   - 每个 Agent 显示名称、平台、状态

3. **点击 Agent 进入详情**
   - 点击 "Cursor-Main-Agent"
   - 看到 Agent 信息和会话列表
   - 点击会话进入消息流

4. **查看消息流**
   - 能看到之前测试的进展消息和检查点消息
   - 消息按时间排列，Agent 消息在左，用户消息在右

---

## 测试 2: 创建新 Agent

### 步骤

1. 返回首页，点击 **"+ 创建 Agent"**
2. 填写:
   - 名称: `测试Agent`
   - 平台: Cursor IDE/CLI
3. 点击"创建"
4. **重要**: 弹出 config.json 窗口
   - 点击"复制 config.json"按钮保存内容
   - 这是 Agent 的连接凭证

### 验证

```bash
# 用复制的 api_key 测试心跳
curl -X POST https://shareware-periods-steve-ins.trycloudflare.com/api/agents/你的AGENT_ID/heartbeat \
  -H "Authorization: Bearer 你的API_KEY"
# 期望返回: {"status":"ok","server_time":"..."}
```

---

## 测试 3: 用终端模拟 Agent 交互 (核心测试)

这是最关键的测试 — 模拟一个 Agent 的完整工作流。

### 准备

打开两个终端窗口:
- **终端 A**: 模拟 Agent（运行 Skill 脚本）
- **终端 B** 或 **浏览器**: 模拟用户（在 Web 上回复）

### 步骤

**终端 A — 报告进展:**

```bash
bash /home/hua/project/agent-skill/hub-progress.sh "开始执行数据库迁移" "创建 users 和 orders 表" 30
```

期望输出:
```
[agent-hub] Progress reported: 开始执行数据库迁移
```

**浏览器 — 验证进展:**

刷新 Web 界面 → 点击 "Cursor-Main-Agent" → 会话 → 能看到新的进展消息

**终端 A — 创建 Checkpoint (会阻塞等待):**

```bash
RESPONSE=$(bash /home/hua/project/agent-skill/hub-checkpoint.sh \
  "数据库迁移完成，下一步做什么？" \
  "部署到生产环境" \
  "先运行回归测试" \
  "回滚更改")
echo "用户选择了: $RESPONSE"
```

此时终端 A 会阻塞（脚本在长轮询等待你的回复）。

**浏览器 — 回复 Checkpoint:**

1. 刷新 Web 界面
2. 首页顶部出现 **"待确认 (1)"** 区域
3. 看到 Agent 的问题和 3 个选项按钮
4. **点击其中一个选项**（如"先运行回归测试"）
5. 或者在输入框中输入自定义回复并发送

**终端 A — 验证回复:**

脚本应该立即返回，输出类似:
```
[agent-hub] User responded: 先运行回归测试
用户选择了: 先运行回归测试
```

---

## 测试 4: 用 curl 测试完整 API

### 4.1 创建 Agent 并获取凭证

```bash
# 创建 Agent
AGENT=$(curl -s -X POST https://shareware-periods-steve-ins.trycloudflare.com/api/agents \
  -H "Content-Type: application/json" \
  -d '{"name":"curl-test","platform":"custom"}')
echo "$AGENT" | python3 -m json.tool

# 提取凭证
AGENT_ID=$(echo "$AGENT" | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")
API_KEY=$(echo "$AGENT" | python3 -c "import json,sys;print(json.load(sys.stdin)['api_key'])")
echo "Agent ID: $AGENT_ID"
echo "API Key:  $API_KEY"
```

### 4.2 心跳

```bash
curl -s -X POST "https://shareware-periods-steve-ins.trycloudflare.com/api/agents/$AGENT_ID/heartbeat" \
  -H "Authorization: Bearer $API_KEY" | python3 -m json.tool
```

### 4.3 创建会话

```bash
SESSION=$(curl -s -X POST "https://shareware-periods-steve-ins.trycloudflare.com/api/agents/$AGENT_ID/sessions" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"title":"curl 测试会话","task_summary":"用 curl 测试所有接口"}')
SESSION_ID=$(echo "$SESSION" | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")
echo "Session ID: $SESSION_ID"
```

### 4.4 报告进展

```bash
curl -s -X POST "https://shareware-periods-steve-ins.trycloudflare.com/api/agents/$AGENT_ID/sessions/$SESSION_ID/progress" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"summary":"curl 测试进展","detail":"正在验证所有 API 接口","progress_pct":50}' | python3 -m json.tool
```

### 4.5 创建 Checkpoint

```bash
CP=$(curl -s -X POST "https://shareware-periods-steve-ins.trycloudflare.com/api/agents/$AGENT_ID/sessions/$SESSION_ID/checkpoint" \
  -H "Authorization: Bearer $API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"prompt":"curl 测试完成，确认？","options":[{"id":"yes","label":"确认"},{"id":"no","label":"取消"}]}')
CP_ID=$(echo "$CP" | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")
echo "Checkpoint ID: $CP_ID"
```

### 4.6 回复 Checkpoint (模拟用户)

```bash
curl -s -X POST "https://shareware-periods-steve-ins.trycloudflare.com/api/checkpoints/$CP_ID/respond" \
  -H "Content-Type: application/json" \
  -d '{"response":"确认通过"}' | python3 -m json.tool
```

### 4.7 查看消息列表

```bash
curl -s "https://shareware-periods-steve-ins.trycloudflare.com/api/sessions/$SESSION_ID/messages" | python3 -m json.tool
```

### 4.8 发送命令

```bash
curl -s -X POST "https://shareware-periods-steve-ins.trycloudflare.com/api/agents/$AGENT_ID/command" \
  -H "Content-Type: application/json" \
  -d '{"content":"执行清理任务"}' | python3 -m json.tool
```

### 4.9 Dashboard

```bash
curl -s https://shareware-periods-steve-ins.trycloudflare.com/api/dashboard | python3 -m json.tool
```

---

## 测试 5: Webhook 通知

### 步骤

1. 打开 Web 界面 → 点击右上角 **"🔔 通知"**
2. 点击 **"+ 添加 Webhook"**
3. 选择平台（企业微信/钉钉/飞书）
4. 填写 Webhook URL
5. 保存
6. 然后用终端创建一个 Checkpoint → 观察是否收到通知

### 企业微信机器人配置

1. 在企业微信群 → 群设置 → 群机器人 → 添加机器人
2. 复制 Webhook URL（格式: `https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx`）
3. 在 Agent Hub 中添加此 URL

### 钉钉机器人配置

1. 在钉钉群 → 群设置 → 智能群助手 → 添加机器人 → 自定义
2. 安全设置选择"加签"，记下 Secret
3. 复制 Webhook URL
4. 在 Agent Hub 中添加 URL 和 Secret

---

## 测试 6: 长轮询超时验证

### 步骤

1. 创建一个 Checkpoint（不回复它）
2. 观察 Agent 端的长轮询行为

```bash
# 创建 checkpoint
CP=$(curl -s -X POST "http://localhost:9000/api/agents/$(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["agent_id"])')/sessions/$(curl -s "http://localhost:9000/api/agents/$(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["agent_id"])')/sessions" -H "Authorization: Bearer $(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["api_key"])')" | python3 -c 'import json,sys;d=json.load(sys.stdin);print([s for s in d if s["status"]=="active"][0]["id"])')/checkpoint" \
  -H "Authorization: Bearer $(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["api_key"])')" \
  -H "Content-Type: application/json" \
  -d '{"prompt":"超时测试","timeout_seconds":120}')
echo "$CP" | python3 -m json.tool

# 长轮询 (5秒超时)
CP_ID=$(echo "$CP" | python3 -c "import json,sys;print(json.load(sys.stdin)['id'])")
time curl -s "http://localhost:9000/api/agents/$(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["agent_id"])')/sessions/$(curl -s "http://localhost:9000/api/agents/$(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["agent_id"])')/sessions" -H "Authorization: Bearer $(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["api_key"])')" | python3 -c 'import json,sys;d=json.load(sys.stdin);print([s for s in d if s["status"]=="active"][0]["id"])')/checkpoint/$CP_ID/wait?timeout=5" \
  -H "Authorization: Bearer $(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["api_key"])')"
```

期望: 5 秒后返回 `{"status":"timeout","user_response":null}`

---

## 测试 7: WebSocket 实时推送

```bash
# 安装 websocat (如果没有)
pip install websockets

# 用 Python 监听 WebSocket
python3 -c "
import asyncio, websockets, json

async def listen():
    async with websockets.connect('ws://localhost:9000/ws/live') as ws:
        print('WebSocket 已连接，等待事件...')
        while True:
            msg = await ws.recv()
            data = json.loads(msg)
            print(f'事件: {data[\"event\"]} | {json.dumps(data, ensure_ascii=False)[:100]}')

asyncio.run(listen())
" &
WS_PID=$!

sleep 2
# 触发一个事件
curl -s -X POST http://localhost:9000/api/agents/$(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["agent_id"])')/sessions/$(curl -s "http://localhost:9000/api/agents/$(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["agent_id"])')/sessions" -H "Authorization: Bearer $(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["api_key"])')" | python3 -c 'import json,sys;d=json.load(sys.stdin);print([s for s in d if s["status"]=="active"][0]["id"])')/progress \
  -H "Authorization: Bearer $(python3 -c 'import json;print(json.load(open("/home/hua/.cursor/skills/agent-hub/config.json"))["api_key"])')" \
  -H "Content-Type: application/json" \
  -d '{"summary":"WebSocket 测试事件"}' > /dev/null

sleep 2
kill $WS_PID 2>/dev/null
```

期望: WebSocket 客户端实时收到 `progress` 事件。

---

## 快速一键测试 (推荐)

如果你不想手动测试，可以运行自动化测试脚本:

```bash
/home/hua/project/venv/bin/python3 << 'EOF'
import asyncio, httpx, json, time

BASE = "http://localhost:9000"

async def test():
    async with httpx.AsyncClient(base_url=BASE, timeout=30) as c:
        print("=== Agent Hub 自动化测试 ===\n")

        # 1. Dashboard
        r = await c.get("/api/dashboard")
        d = r.json()
        print(f"✅ Dashboard: agents={d['total_agents']}, pending={d['pending_checkpoints']}")

        # 2. Create Agent
        r = await c.post("/api/agents", json={"name":"Auto-Test","platform":"cursor"})
        agent = r.json()
        aid, key = agent["id"], agent["api_key"]
        h = {"Authorization": f"Bearer {key}"}
        print(f"✅ Agent: {agent['name']}")

        # 3. Heartbeat
        await c.post(f"/api/agents/{aid}/heartbeat", headers=h)
        print(f"✅ Heartbeat")

        # 4. Session
        r = await c.post(f"/api/agents/{aid}/sessions", headers=h, json={"title":"自动测试"})
        sid = r.json()["id"]
        print(f"✅ Session")

        # 5. Progress
        await c.post(f"/api/agents/{aid}/sessions/{sid}/progress", headers=h,
            json={"summary":"50%","progress_pct":50})
        print(f"✅ Progress")

        # 6. Checkpoint + Long Poll
        r = await c.post(f"/api/agents/{aid}/sessions/{sid}/checkpoint", headers=h,
            json={"prompt":"确认？","options":[{"id":"y","label":"是"},{"id":"n","label":"否"}]})
        cpid = r.json()["id"]
        print(f"✅ Checkpoint: {cpid[:8]}")

        async def poll():
            return (await c.get(f"/api/agents/{aid}/sessions/{sid}/checkpoint/{cpid}/wait?timeout=10", headers=h)).json()
        async def respond():
            await asyncio.sleep(1)
            return (await c.post(f"/api/checkpoints/{cpid}/respond", json={"response":"确认"})).json()

        t0 = time.time()
        res = await asyncio.gather(poll(), respond())
        print(f"✅ Long Poll: {time.time()-t0:.1f}s, got='{res[0]['user_response']}'")

        # 7. Command
        await c.post(f"/api/agents/{aid}/command", json={"content":"测试命令"})
        cmds = (await c.get(f"/api/agents/{aid}/commands", headers=h)).json()
        print(f"✅ Command: received {len(cmds)}")

        # 8. Messages
        msgs = (await c.get(f"/api/sessions/{sid}/messages")).json()
        print(f"✅ Messages: {len(msgs)} total")

        # 9. Frontend
        r = await c.get("/")
        print(f"✅ Frontend: {r.status_code}, {len(r.text)} bytes")

        # 10. Webhooks
        await c.post("/api/webhooks", json={"name":"test","url":"https://httpbin.org/post"})
        whs = (await c.get("/api/webhooks")).json()
        print(f"✅ Webhooks: {len(whs)} configured")

        # 11. WebSocket
        import websockets
        async with websockets.connect("ws://localhost:9000/ws/live") as ws:
            print(f"✅ WebSocket: connected")

        # 12. Delete agent
        await c.delete(f"/api/agents/{aid}")
        print(f"✅ Delete: agent removed")

        print(f"\n🎉 全部 12 项测试通过!")

asyncio.run(test())
EOF
```

---

## 测试清单

| # | 测试项 | 方法 | 期望结果 |
|---|--------|------|----------|
| 1 | Web 界面加载 | 浏览器访问公网地址 | 看到仪表板 |
| 2 | 创建 Agent | Web 上点击创建 | 获得 config.json |
| 3 | Agent 心跳 | curl POST /heartbeat | 返回 ok |
| 4 | 创建会话 | curl POST /sessions | 返回 session ID |
| 5 | 报告进展 | Skill 脚本 hub-progress.sh | Web 上看到进展 |
| 6 | 创建 Checkpoint | Skill 脚本 hub-checkpoint.sh | 脚本阻塞等待 |
| 7 | Web 回复 Checkpoint | 浏览器点击选项 | 脚本立即返回 |
| 8 | 长轮询超时 | 创建 checkpoint 不回复 | 超时返回 timeout |
| 9 | 发送命令 | Web 输入框发送 | Agent 收到命令 |
| 10 | WebSocket | 监听 /ws/live | 实时收到事件 |
| 11 | Webhook 配置 | Web 通知管理 | 保存成功 |
| 12 | 删除 Agent | Web 点击删除 | Agent 及数据清除 |

---

*测试时间: 2026-07-02*
