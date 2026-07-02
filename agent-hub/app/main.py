"""Agent Hub — 中心化 Agent 管理与交互平台"""

import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from sqlalchemy import select, update

from app.database import engine, async_session
from app.models import Base, Agent
from app.routers import agents, agent_api, user_api, websocket

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

HEARTBEAT_TIMEOUT = timedelta(minutes=5)


async def heartbeat_checker():
    """Background task: mark agents as offline if no heartbeat for 5 minutes."""
    while True:
        await asyncio.sleep(60)
        try:
            async with async_session() as db:
                cutoff = datetime.now(timezone.utc) - HEARTBEAT_TIMEOUT
                result = await db.execute(
                    select(Agent).where(
                        Agent.status == "running",
                        Agent.last_heartbeat != None,
                        Agent.last_heartbeat < cutoff,
                    )
                )
                stale = result.scalars().all()
                for a in stale:
                    a.status = "offline"
                    logger.info(f"Agent '{a.name}' marked offline (no heartbeat since {a.last_heartbeat})")
                if stale:
                    await db.commit()
        except Exception as e:
            logger.warning(f"Heartbeat checker error: {e}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("=== Agent Hub Starting ===")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("Database tables ready")
    task = asyncio.create_task(heartbeat_checker())
    logger.info("Heartbeat checker started (timeout: 5 min)")
    yield
    task.cancel()
    logger.info("=== Agent Hub Shutting Down ===")


app = FastAPI(
    title="Agent Hub",
    description="中心化 AI Agent 管理与交互平台",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API routes
app.include_router(agents.router, prefix="/api", tags=["Dashboard & Agents"])
app.include_router(agent_api.router, prefix="/api", tags=["Agent API"])
app.include_router(user_api.router, prefix="/api", tags=["User API"])
app.include_router(websocket.router, tags=["WebSocket"])

STATIC_DIR = Path(__file__).parent.parent / "static"

VENDOR_DIR = STATIC_DIR / "vendor"
if VENDOR_DIR.exists():
    app.mount("/vendor", StaticFiles(directory=VENDOR_DIR), name="vendor")


@app.get("/")
async def serve_index():
    return FileResponse(STATIC_DIR / "index.html")
