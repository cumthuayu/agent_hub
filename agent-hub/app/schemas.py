from pydantic import BaseModel, Field
from typing import Optional, List, Any
from datetime import datetime


# ── Agent ─────────────────────────────────────────

class AgentCreate(BaseModel):
    name: str
    platform: str = "custom"
    description: str = ""

class AgentUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    config: Optional[dict] = None

class AgentOut(BaseModel):
    id: str
    name: str
    platform: str
    description: str
    status: str
    api_key: str
    last_heartbeat: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}

class AgentBrief(BaseModel):
    id: str
    name: str
    platform: str
    status: str
    last_heartbeat: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}


# ── Session ───────────────────────────────────────

class SessionCreate(BaseModel):
    title: str = ""
    task_summary: str = ""

class SessionOut(BaseModel):
    id: str
    agent_id: str
    title: str
    task_summary: str
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ── Message ───────────────────────────────────────

class MessageOut(BaseModel):
    id: str
    session_id: str
    role: str
    type: str
    content: Any
    created_at: datetime

    model_config = {"from_attributes": True}


# ── Checkpoint ────────────────────────────────────

class OptionItem(BaseModel):
    id: str
    label: str

class CheckpointCreate(BaseModel):
    prompt: str
    options: Optional[List[OptionItem]] = None
    context: Optional[dict] = None
    timeout_seconds: int = Field(default=1800, ge=30, le=7200)

class CheckpointOut(BaseModel):
    id: str
    session_id: str
    status: str
    prompt: str
    options: Optional[List[dict]] = None
    user_response: Optional[str] = None
    responded_at: Optional[datetime] = None
    created_at: datetime

    model_config = {"from_attributes": True}

class CheckpointRespond(BaseModel):
    response: str

class CheckpointWaitResult(BaseModel):
    status: str
    user_response: Optional[str] = None


# ── Progress ──────────────────────────────────────

class ProgressReport(BaseModel):
    summary: str
    detail: str = ""
    progress_pct: Optional[float] = None
    files_changed: Optional[List[str]] = None
    metadata: Optional[dict] = None


# ── Command ───────────────────────────────────────

class CommandSend(BaseModel):
    content: str
    priority: str = "normal"


# ── Webhook ───────────────────────────────────────

class WebhookCreate(BaseModel):
    name: str
    url: str
    secret: str = ""
    events: List[str] = ["checkpoint_created"]

class WebhookOut(BaseModel):
    id: str
    name: str
    url: str
    enabled: bool
    events: List[str]
    created_at: datetime

    model_config = {"from_attributes": True}


# ── Memory ────────────────────────────────────────

class MemoryWrite(BaseModel):
    content: str

class MemoryAppend(BaseModel):
    text: str
    section: Optional[str] = None

class MemoryInfo(BaseModel):
    agent_id: str
    path: str
    size_bytes: int
    size_human: str
    max_size_human: str
    usage_pct: float
    modified_at: str
    version: int
    compressions: int

class MemorySearch(BaseModel):
    query: str
    limit: int = 10
    section: Optional[str] = None

class MemoryChunkOut(BaseModel):
    id: int
    section: str
    content: str
    timestamp: Optional[str] = None
    created_at: Optional[str] = None
    relevance: Optional[float] = None


# ── Dashboard ─────────────────────────────────────

class DashboardOut(BaseModel):
    total_agents: int
    active_agents: int
    pending_checkpoints: int
    total_sessions: int
