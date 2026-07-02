from datetime import datetime, timezone, timedelta
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Agent, Session, Checkpoint
from app.schemas import (
    AgentCreate, AgentUpdate, AgentOut, AgentBrief,
    SessionCreate, SessionOut, DashboardOut,
    MemoryWrite, MemoryAppend, MemoryInfo,
    MemorySearch, MemoryChunkOut,
)
from app.auth import generate_api_key
from app.services.memory import (
    init_memory, delete_memory, read_memory, write_memory,
    append_memory, memory_info, compress_memory,
)
from app.services.rag import (
    search as rag_search, get_recent as rag_recent,
    get_stats as rag_stats, reindex_from_memory_file,
)

router = APIRouter()


@router.get("/dashboard", response_model=DashboardOut)
async def dashboard(db: AsyncSession = Depends(get_db)):
    total = (await db.execute(select(func.count(Agent.id)))).scalar() or 0
    active = (await db.execute(
        select(func.count(Agent.id)).where(Agent.status.in_(["running", "idle"]))
    )).scalar() or 0
    pending = (await db.execute(
        select(func.count(Checkpoint.id)).where(Checkpoint.status == "pending")
    )).scalar() or 0
    sessions = (await db.execute(select(func.count(Session.id)))).scalar() or 0
    return DashboardOut(
        total_agents=total, active_agents=active,
        pending_checkpoints=pending, total_sessions=sessions,
    )


@router.get("/agents", response_model=list[AgentBrief])
async def list_agents(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(Agent).order_by(Agent.created_at.desc()))
    return result.scalars().all()


@router.post("/agents", response_model=AgentOut, status_code=201)
async def create_agent(body: AgentCreate, db: AsyncSession = Depends(get_db)):
    agent = Agent(
        name=body.name, platform=body.platform,
        description=body.description, api_key=generate_api_key(),
    )
    db.add(agent)
    await db.commit()
    await db.refresh(agent)

    init_memory(agent.id, agent.name, agent.platform)

    return agent


@router.get("/agents/{agent_id}", response_model=AgentOut)
async def get_agent(agent_id: str, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    return agent


@router.patch("/agents/{agent_id}", response_model=AgentBrief)
async def update_agent(agent_id: str, body: AgentUpdate, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(agent, k, v)
    agent.updated_at = datetime.now(timezone.utc)
    await db.commit()
    await db.refresh(agent)
    return agent


@router.delete("/agents/{agent_id}", status_code=204)
async def delete_agent(agent_id: str, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    await db.delete(agent)
    await db.commit()

    delete_memory(agent_id)


@router.get("/agents/{agent_id}/sessions", response_model=list[SessionOut])
async def list_sessions(agent_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Session).where(Session.agent_id == agent_id).order_by(Session.created_at.desc())
    )
    return result.scalars().all()


# ── Agent Memory ─────────────────────────────────

@router.get("/agents/{agent_id}/memory/info", response_model=MemoryInfo)
async def get_memory_info(agent_id: str, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    info = memory_info(agent_id)
    if not info:
        init_memory(agent_id, agent.name, agent.platform)
        info = memory_info(agent_id)
    return info


@router.get("/agents/{agent_id}/memory")
async def get_memory(agent_id: str, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    content = read_memory(agent_id)
    if content is None:
        content = init_memory(agent_id, agent.name, agent.platform)
    info = memory_info(agent_id)
    return {"content": content, **info}


@router.put("/agents/{agent_id}/memory")
async def set_memory(agent_id: str, body: MemoryWrite, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    size_info = write_memory(agent_id, body.content)
    return {"status": "ok", **size_info}


@router.post("/agents/{agent_id}/memory")
async def append_to_memory(agent_id: str, body: MemoryAppend, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    content = read_memory(agent_id)
    if content is None:
        init_memory(agent_id, agent.name, agent.platform)
    size_info = append_memory(agent_id, body.text, body.section)
    return {"status": "ok", **size_info}


@router.post("/agents/{agent_id}/memory/compress")
async def trigger_compress(agent_id: str, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    compress_memory(agent_id)
    info = memory_info(agent_id)
    return {"status": "compressed", **info}


@router.post("/agents/{agent_id}/memory/search", response_model=list[MemoryChunkOut])
async def search_memory(agent_id: str, body: MemorySearch, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    results = rag_search(agent_id, body.query, body.limit, body.section)
    return results


@router.get("/agents/{agent_id}/memory/recent", response_model=list[MemoryChunkOut])
async def recent_memory(
    agent_id: str,
    limit: int = 20,
    section: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    return rag_recent(agent_id, limit, section)


@router.get("/agents/{agent_id}/memory/stats")
async def memory_stats(agent_id: str, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    file_info = memory_info(agent_id) or {}
    index_stats = rag_stats(agent_id)
    return {**file_info, "index": index_stats}


@router.post("/agents/{agent_id}/memory/reindex")
async def reindex_memory(agent_id: str, db: AsyncSession = Depends(get_db)):
    agent = await db.get(Agent, agent_id)
    if not agent:
        raise HTTPException(404, "Agent not found")
    content = read_memory(agent_id)
    if not content:
        return {"status": "no_content", "chunks": 0}
    count = reindex_from_memory_file(agent_id, content)
    return {"status": "reindexed", "chunks": count}
