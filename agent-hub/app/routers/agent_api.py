"""Agent-side API: endpoints called by Agent Skill scripts via HTTP."""

import asyncio
from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Agent, Session, Message, Checkpoint
from app.schemas import (
    SessionCreate, SessionOut, ProgressReport, CheckpointCreate,
    CheckpointOut, CheckpointWaitResult, MessageOut,
    MemoryWrite, MemoryAppend,
)
from app.auth import get_agent_by_key
from app.services.notification import (
    ws_broadcast, checkpoint_event, dispatch_webhook, command_event,
)
from app.services.memory import read_memory, write_memory, append_memory, memory_info

router = APIRouter()


# ── Heartbeat ─────────────────────────────────────

@router.post("/agents/{agent_id}/heartbeat")
async def heartbeat(
    agent_id: str,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    agent.last_heartbeat = datetime.now(timezone.utc)
    agent.status = "running"
    await db.commit()
    return {"status": "ok", "server_time": datetime.now(timezone.utc).isoformat()}


# ── Sessions ──────────────────────────────────────

@router.post("/agents/{agent_id}/sessions", response_model=SessionOut, status_code=201)
async def create_session(
    agent_id: str,
    body: SessionCreate,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    session = Session(agent_id=agent_id, title=body.title, task_summary=body.task_summary)
    db.add(session)
    agent.status = "running"
    await db.commit()
    await db.refresh(session)
    await ws_broadcast({
        "event": "session_created",
        "agent_id": agent_id, "agent_name": agent.name,
        "session": SessionOut.model_validate(session).model_dump(mode="json"),
    })
    return session


@router.post("/agents/{agent_id}/sessions/{session_id}/complete")
async def complete_session(
    agent_id: str,
    session_id: str,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    session = await db.get(Session, session_id)
    if not session or session.agent_id != agent_id:
        raise HTTPException(404, "Session not found")
    session.status = "completed"
    agent.status = "idle"
    await db.commit()
    await ws_broadcast({"event": "session_completed", "agent_id": agent_id, "session_id": session_id})
    return {"status": "completed"}


# ── Progress ──────────────────────────────────────

@router.post("/agents/{agent_id}/sessions/{session_id}/progress", response_model=MessageOut)
async def report_progress(
    agent_id: str,
    session_id: str,
    body: ProgressReport,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    session = await db.get(Session, session_id)
    if not session or session.agent_id != agent_id:
        raise HTTPException(404, "Session not found")

    msg = Message(
        session_id=session_id, role="agent", type="progress",
        content=body.model_dump(),
    )
    db.add(msg)
    if body.summary:
        session.task_summary = body.summary
    await db.commit()
    await db.refresh(msg)

    await ws_broadcast({
        "event": "progress",
        "agent_id": agent_id, "agent_name": agent.name, "session_id": session_id,
        "message": MessageOut.model_validate(msg).model_dump(mode="json"),
    })
    return msg


# ── Checkpoint ────────────────────────────────────

@router.post("/agents/{agent_id}/sessions/{session_id}/checkpoint", response_model=CheckpointOut, status_code=201)
async def create_checkpoint(
    agent_id: str,
    session_id: str,
    body: CheckpointCreate,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    session = await db.get(Session, session_id)
    if not session or session.agent_id != agent_id:
        raise HTTPException(404, "Session not found")

    msg = Message(
        session_id=session_id, role="agent", type="checkpoint",
        content={
            "prompt": body.prompt,
            "options": [o.model_dump() for o in body.options] if body.options else None,
            "context": body.context,
        },
    )
    db.add(msg)
    await db.flush()

    expires = datetime.utcnow() + timedelta(seconds=body.timeout_seconds)
    cp = Checkpoint(
        session_id=session_id, message_id=msg.id,
        prompt=body.prompt,
        options=[o.model_dump() for o in body.options] if body.options else None,
        expires_at=expires,
    )
    db.add(cp)
    await db.commit()
    await db.refresh(cp)

    event_payload = {
        "agent_id": agent_id, "agent_name": agent.name, "session_id": session_id,
        "checkpoint": CheckpointOut.model_validate(cp).model_dump(mode="json"),
    }
    await ws_broadcast({"event": "checkpoint_created", **event_payload})
    await dispatch_webhook("checkpoint_created", event_payload, db)

    return cp


@router.get("/agents/{agent_id}/sessions/{session_id}/checkpoint/{checkpoint_id}/wait", response_model=CheckpointWaitResult)
async def wait_checkpoint(
    agent_id: str,
    session_id: str,
    checkpoint_id: str,
    timeout: int = Query(default=60, ge=5, le=120),
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    """Long-poll: blocks until user responds or timeout."""
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")

    cp = await db.get(Checkpoint, checkpoint_id)
    if not cp or cp.session_id != session_id:
        raise HTTPException(404, "Checkpoint not found")

    if cp.status == "responded":
        return CheckpointWaitResult(status="responded", user_response=cp.user_response)

    if cp.expires_at:
        exp = cp.expires_at.replace(tzinfo=None) if cp.expires_at.tzinfo else cp.expires_at
        now = datetime.utcnow()
        if now > exp:
            cp.status = "expired"
            await db.commit()
            return CheckpointWaitResult(status="expired")

    ev = checkpoint_event(checkpoint_id)
    try:
        await asyncio.wait_for(ev.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        return CheckpointWaitResult(status="timeout")

    await db.refresh(cp)
    return CheckpointWaitResult(status=cp.status, user_response=cp.user_response)


# ── Commands (Agent polls for user commands) ──────

@router.get("/agents/{agent_id}/commands", response_model=list[MessageOut])
async def get_commands(
    agent_id: str,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    result = await db.execute(
        select(Message).join(Session).where(
            Session.agent_id == agent_id,
            Message.role == "user",
            Message.type == "command",
        ).order_by(Message.created_at.desc()).limit(10)
    )
    return result.scalars().all()


@router.get("/agents/{agent_id}/commands/wait")
async def wait_command(
    agent_id: str,
    timeout: int = Query(default=60, ge=5, le=120),
    after: str = Query(default="", description="Only return commands after this message ID"),
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    """Long-poll: blocks until a new user command arrives or timeout."""
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")

    ev = command_event(agent_id)
    try:
        await asyncio.wait_for(ev.wait(), timeout=timeout)
    except asyncio.TimeoutError:
        return {"status": "timeout", "commands": []}

    query = select(Message).join(Session).where(
        Session.agent_id == agent_id,
        Message.role == "user",
        Message.type == "command",
    ).order_by(Message.created_at.desc()).limit(5)

    result = await db.execute(query)
    cmds = result.scalars().all()
    return {
        "status": "new_command",
        "commands": [MessageOut.model_validate(c).model_dump(mode="json") for c in cmds],
    }


# ── Agent Memory (Agent-side) ────────────────────

@router.get("/agents/{agent_id}/memory")
async def agent_get_memory(
    agent_id: str,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    content = read_memory(agent_id)
    info = memory_info(agent_id) or {}
    return {"content": content or "", **info}


@router.put("/agents/{agent_id}/memory")
async def agent_set_memory(
    agent_id: str,
    body: MemoryWrite,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    size_info = write_memory(agent_id, body.content)
    return {"status": "ok", **size_info}


@router.post("/agents/{agent_id}/memory")
async def agent_append_memory(
    agent_id: str,
    body: MemoryAppend,
    agent: Agent = Depends(get_agent_by_key),
    db: AsyncSession = Depends(get_db),
):
    if agent.id != agent_id:
        raise HTTPException(403, "Agent ID mismatch")
    size_info = append_memory(agent_id, body.text, body.section)
    return {"status": "ok", **size_info}
