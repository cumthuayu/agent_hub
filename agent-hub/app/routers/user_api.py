"""User-side API: endpoints called by Web frontend."""

from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Session, Message, Checkpoint, WebhookConfig
from app.schemas import (
    MessageOut, CheckpointOut, CheckpointRespond,
    CommandSend, WebhookCreate, WebhookOut,
)
from app.services.notification import ws_broadcast, checkpoint_notify, command_notify

router = APIRouter()


# ── Session messages ──────────────────────────────

@router.get("/sessions/{session_id}/messages", response_model=list[MessageOut])
async def list_messages(session_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Message).where(Message.session_id == session_id).order_by(Message.created_at)
    )
    return result.scalars().all()


# ── Pending checkpoints ──────────────────────────

@router.get("/checkpoints/pending", response_model=list[CheckpointOut])
async def list_pending_checkpoints(db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Checkpoint).where(Checkpoint.status == "pending").order_by(Checkpoint.created_at.desc())
    )
    return result.scalars().all()


# ── Respond to checkpoint ────────────────────────

@router.post("/checkpoints/{checkpoint_id}/respond", response_model=CheckpointOut)
async def respond_checkpoint(
    checkpoint_id: str,
    body: CheckpointRespond,
    db: AsyncSession = Depends(get_db),
):
    cp = await db.get(Checkpoint, checkpoint_id)
    if not cp:
        raise HTTPException(404, "Checkpoint not found")
    if cp.status != "pending":
        raise HTTPException(400, f"Checkpoint already {cp.status}")

    cp.user_response = body.response
    cp.status = "responded"
    cp.responded_at = datetime.now(timezone.utc)

    msg = Message(
        session_id=cp.session_id, role="user", type="response",
        content={"checkpoint_id": checkpoint_id, "response": body.response},
    )
    db.add(msg)
    await db.commit()
    await db.refresh(cp)

    checkpoint_notify(checkpoint_id)

    await ws_broadcast({
        "event": "checkpoint_responded",
        "checkpoint_id": checkpoint_id,
        "session_id": cp.session_id,
        "response": body.response,
    })
    return cp


# ── Send command to agent ─────────────────────────

@router.post("/agents/{agent_id}/command", response_model=MessageOut)
async def send_command(
    agent_id: str,
    body: CommandSend,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(Session).where(
            Session.agent_id == agent_id, Session.status == "active"
        ).order_by(Session.created_at.desc()).limit(1)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(404, "No active session for this agent")

    msg = Message(
        session_id=session.id, role="user", type="command",
        content={"content": body.content, "priority": body.priority},
    )
    db.add(msg)
    await db.commit()
    await db.refresh(msg)

    command_notify(agent_id)

    await ws_broadcast({
        "event": "command_sent",
        "agent_id": agent_id, "session_id": session.id,
        "message": MessageOut.model_validate(msg).model_dump(mode="json"),
    })
    return msg


# ── Webhook management ────────────────────────────

@router.get("/webhooks", response_model=list[WebhookOut])
async def list_webhooks(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(WebhookConfig).order_by(WebhookConfig.created_at.desc()))
    return result.scalars().all()


@router.post("/webhooks", response_model=WebhookOut, status_code=201)
async def create_webhook(body: WebhookCreate, db: AsyncSession = Depends(get_db)):
    hook = WebhookConfig(
        name=body.name, url=body.url, secret=body.secret, events=body.events,
    )
    db.add(hook)
    await db.commit()
    await db.refresh(hook)
    return hook


@router.delete("/webhooks/{webhook_id}", status_code=204)
async def delete_webhook(webhook_id: str, db: AsyncSession = Depends(get_db)):
    hook = await db.get(WebhookConfig, webhook_id)
    if not hook:
        raise HTTPException(404, "Webhook not found")
    await db.delete(hook)
    await db.commit()
