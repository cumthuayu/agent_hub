import asyncio
import hashlib
import hmac
import logging
import time
import base64
import urllib.parse
from typing import Any, Dict, Set
from fastapi import WebSocket
import httpx

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import WebhookConfig

logger = logging.getLogger(__name__)

# ── WebSocket connections for live frontend push ──

_ws_clients: Set[WebSocket] = set()


def ws_register(ws: WebSocket):
    _ws_clients.add(ws)


def ws_unregister(ws: WebSocket):
    _ws_clients.discard(ws)


async def ws_broadcast(event: dict):
    dead = []
    for ws in _ws_clients:
        try:
            await ws.send_json(event)
        except Exception:
            dead.append(ws)
    for ws in dead:
        _ws_clients.discard(ws)


# ── Checkpoint wait: asyncio Events per checkpoint id ──

_checkpoint_events: Dict[str, asyncio.Event] = {}


def checkpoint_event(checkpoint_id: str) -> asyncio.Event:
    if checkpoint_id not in _checkpoint_events:
        _checkpoint_events[checkpoint_id] = asyncio.Event()
    return _checkpoint_events[checkpoint_id]


def checkpoint_notify(checkpoint_id: str):
    ev = _checkpoint_events.pop(checkpoint_id, None)
    if ev:
        ev.set()


# ── Command wait: per-agent events for instant command delivery ──

_command_events: Dict[str, asyncio.Event] = {}


def command_event(agent_id: str) -> asyncio.Event:
    if agent_id not in _command_events:
        _command_events[agent_id] = asyncio.Event()
    return _command_events[agent_id]


def command_notify(agent_id: str):
    ev = _command_events.pop(agent_id, None)
    if ev:
        ev.set()


# ── Webhook dispatch ──

async def dispatch_webhook(event_type: str, payload: dict, db: AsyncSession):
    result = await db.execute(
        select(WebhookConfig).where(WebhookConfig.enabled == True)
    )
    hooks = result.scalars().all()

    for hook in hooks:
        if event_type not in (hook.events or []):
            continue
        asyncio.create_task(_send_webhook_typed(hook, event_type, payload))


async def _send_webhook_typed(hook: WebhookConfig, event_type: str, payload: dict):
    """Route to the correct webhook format based on URL pattern or config."""
    url = hook.url
    hook_type = _detect_hook_type(url)

    try:
        if hook_type == "wechat":
            await _send_wechat(url, event_type, payload)
        elif hook_type == "dingtalk":
            await _send_dingtalk(url, hook.secret, event_type, payload)
        elif hook_type == "feishu":
            await _send_feishu(url, hook.secret, event_type, payload)
        elif hook_type == "slack":
            await _send_slack(url, event_type, payload)
        else:
            await _send_generic(url, hook.secret, event_type, payload)
    except Exception as e:
        logger.warning(f"Webhook [{hook_type}:{event_type}] → {url[:50]}... failed: {e}")


def _detect_hook_type(url: str) -> str:
    if "qyapi.weixin.qq.com" in url:
        return "wechat"
    if "oapi.dingtalk.com" in url:
        return "dingtalk"
    if "open.feishu.cn" in url or "open.larksuite.com" in url:
        return "feishu"
    if "hooks.slack.com" in url:
        return "slack"
    return "generic"


def _build_message_text(event_type: str, payload: dict) -> str:
    """Build a human-readable notification message."""
    agent_name = payload.get("agent_name", "Unknown Agent")

    if event_type == "checkpoint_created":
        cp = payload.get("checkpoint", {})
        prompt = cp.get("prompt", "")
        options = cp.get("options", [])
        opt_text = ""
        if options:
            opt_text = "\n选项: " + " | ".join(o.get("label", "") for o in options)
        return f"🤖 {agent_name} 需要你的确认\n\n{prompt}{opt_text}"

    if event_type == "progress":
        msg = payload.get("message", {})
        content = msg.get("content", {})
        summary = content.get("summary", "")
        pct = content.get("progress_pct")
        pct_text = f" ({pct:.0f}%)" if pct is not None else ""
        return f"📋 {agent_name} 进展{pct_text}\n\n{summary}"

    if event_type == "session_created":
        session = payload.get("session", {})
        title = session.get("title", "")
        return f"▶️ {agent_name} 开始新会话: {title}"

    return f"🔔 {agent_name}: {event_type}"


def _build_markdown_text(event_type: str, payload: dict, web_url: str = "") -> str:
    """Build markdown format for platforms that support it."""
    agent_name = payload.get("agent_name", "Unknown Agent")

    if event_type == "checkpoint_created":
        cp = payload.get("checkpoint", {})
        prompt = cp.get("prompt", "")
        options = cp.get("options", [])
        opt_text = ""
        if options:
            opt_text = "\n> 选项: " + " | ".join(f"**{o.get('label', '')}**" for o in options)
        link = f"\n[👉 点击回复]({web_url})" if web_url else ""
        return f"## 🤖 {agent_name} 需要确认\n\n{prompt}{opt_text}{link}"

    text = _build_message_text(event_type, payload)
    return text


# ── 企业微信 ──

async def _send_wechat(url: str, event_type: str, payload: dict):
    """WeChat Work (企业微信) Robot Webhook."""
    text = _build_message_text(event_type, payload)
    markdown = _build_markdown_text(event_type, payload)

    body = {
        "msgtype": "markdown",
        "markdown": {"content": markdown}
    }
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, json=body)
        result = resp.json()
        if result.get("errcode") != 0:
            logger.warning(f"WeChat webhook error: {result}")
        else:
            logger.info(f"WeChat webhook [{event_type}] sent OK")


# ── 钉钉 ──

async def _send_dingtalk(url: str, secret: str, event_type: str, payload: dict):
    """DingTalk Robot Webhook (with optional sign)."""
    text = _build_message_text(event_type, payload)

    if secret:
        timestamp = str(int(time.time() * 1000))
        string_to_sign = f"{timestamp}\n{secret}"
        hmac_code = hmac.new(
            secret.encode(), string_to_sign.encode(), digestmod=hashlib.sha256
        ).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
        url = f"{url}&timestamp={timestamp}&sign={sign}"

    body = {
        "msgtype": "markdown",
        "markdown": {
            "title": f"Agent Hub - {event_type}",
            "text": _build_markdown_text(event_type, payload)
        }
    }
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, json=body)
        result = resp.json()
        if result.get("errcode") != 0:
            logger.warning(f"DingTalk webhook error: {result}")
        else:
            logger.info(f"DingTalk webhook [{event_type}] sent OK")


# ── 飞书 ──

async def _send_feishu(url: str, secret: str, event_type: str, payload: dict):
    """Feishu (Lark) Robot Webhook."""
    text = _build_message_text(event_type, payload)

    body: dict = {
        "msg_type": "interactive",
        "card": {
            "header": {
                "title": {"tag": "plain_text", "content": f"Agent Hub: {event_type}"},
                "template": "blue" if event_type != "checkpoint_created" else "orange"
            },
            "elements": [
                {"tag": "div", "text": {"tag": "lark_md", "content": text}}
            ]
        }
    }

    if secret:
        timestamp = str(int(time.time()))
        string_to_sign = f"{timestamp}\n{secret}"
        hmac_code = hmac.new(
            string_to_sign.encode(), digestmod=hashlib.sha256
        ).digest()
        sign = base64.b64encode(hmac_code).decode()
        body["timestamp"] = timestamp
        body["sign"] = sign

    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, json=body)
        result = resp.json()
        if result.get("code") != 0 and result.get("StatusCode") != 0:
            logger.warning(f"Feishu webhook error: {result}")
        else:
            logger.info(f"Feishu webhook [{event_type}] sent OK")


# ── Slack ──

async def _send_slack(url: str, event_type: str, payload: dict):
    """Slack Incoming Webhook."""
    text = _build_message_text(event_type, payload)
    body = {"text": text}
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, json=body)
        if resp.text != "ok":
            logger.warning(f"Slack webhook error: {resp.text}")
        else:
            logger.info(f"Slack webhook [{event_type}] sent OK")


# ── 通用 Webhook ──

async def _send_generic(url: str, secret: str, event_type: str, payload: dict):
    """Generic webhook — sends raw JSON payload."""
    headers = {"Content-Type": "application/json", "X-Hub-Event": event_type}
    if secret:
        headers["X-Hub-Secret"] = secret
    body = {"event": event_type, **payload}
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, json=body, headers=headers)
        logger.info(f"Webhook [{event_type}] → {url[:50]}... : {resp.status_code}")
