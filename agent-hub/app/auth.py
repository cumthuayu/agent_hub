import secrets
from fastapi import Header, HTTPException, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import Agent


def generate_api_key() -> str:
    return "ahk_" + secrets.token_hex(24)


async def get_agent_by_key(
    authorization: str = Header(..., description="Bearer <api_key>"),
    db: AsyncSession = Depends(get_db),
) -> Agent:
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Invalid authorization header")
    key = authorization[7:]
    result = await db.execute(select(Agent).where(Agent.api_key == key))
    agent = result.scalar_one_or_none()
    if not agent:
        raise HTTPException(401, "Invalid API key")
    return agent
