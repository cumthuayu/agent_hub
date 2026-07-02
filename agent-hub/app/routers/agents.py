from datetime import datetime, timezone, timedelta
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Agent, Session, Checkpoint
from app.schemas import (
    AgentCreate, AgentUpdate, AgentOut, AgentBrief,
    SessionCreate, SessionOut, DashboardOut,
)
from app.auth import generate_api_key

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


@router.get("/agents/{agent_id}/sessions", response_model=list[SessionOut])
async def list_sessions(agent_id: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(
        select(Session).where(Session.agent_id == agent_id).order_by(Session.created_at.desc())
    )
    return result.scalars().all()
