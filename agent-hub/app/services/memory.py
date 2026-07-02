"""Agent Memory File Service

Each agent gets a persistent memory directory at:
  data/memories/{agent_id}/SKILL.md

The memory file records the agent's workflow, key information,
credentials, and operational notes. Lifecycle follows the agent.
"""

import os
import json
import shutil
import logging
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

MEMORIES_ROOT = Path(os.environ.get(
    "AGENT_HUB_MEMORIES",
    str(Path(__file__).parent.parent.parent / "data" / "memories"),
))

MAX_SIZE_BYTES = 1 * 1024 * 1024 * 1024  # 1 GB
COMPRESS_THRESHOLD = int(MAX_SIZE_BYTES * 0.9)  # trigger at 90%
COMPRESS_TARGET = int(MAX_SIZE_BYTES * 0.5)  # shrink to ~50%

INITIAL_TEMPLATE = """\
# {agent_name} — Agent 记忆

> 平台: {platform} | 创建: {created_at}
> Agent ID: {agent_id}

---

## 工作流摘要

_尚未记录_

## 关键信息

_尚未记录_

## 凭证与密钥

_尚未记录_

## 操作日志

"""


def _agent_dir(agent_id: str) -> Path:
    return MEMORIES_ROOT / agent_id


def _memory_path(agent_id: str) -> Path:
    return _agent_dir(agent_id) / "SKILL.md"


def _meta_path(agent_id: str) -> Path:
    return _agent_dir(agent_id) / ".meta.json"


def init_memory(agent_id: str, agent_name: str, platform: str) -> str:
    """Create the memory directory and initial SKILL.md for a new agent."""
    d = _agent_dir(agent_id)
    d.mkdir(parents=True, exist_ok=True)

    fp = _memory_path(agent_id)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    content = INITIAL_TEMPLATE.format(
        agent_name=agent_name,
        platform=platform,
        created_at=now,
        agent_id=agent_id,
    )
    fp.write_text(content, encoding="utf-8")

    meta = {
        "agent_id": agent_id,
        "agent_name": agent_name,
        "created_at": now,
        "version": 1,
        "compressions": 0,
    }
    _meta_path(agent_id).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    logger.info(f"Memory initialized for agent '{agent_name}' ({agent_id})")
    return content


def delete_memory(agent_id: str):
    """Remove the entire memory directory and RAG index for an agent."""
    d = _agent_dir(agent_id)
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
        logger.info(f"Memory deleted for agent {agent_id}")

    try:
        from app.services.rag import delete_agent_index
        delete_agent_index(agent_id)
    except Exception as e:
        logger.warning(f"RAG cleanup failed for {agent_id}: {e}")


def read_memory(agent_id: str) -> Optional[str]:
    """Read the full memory file content."""
    fp = _memory_path(agent_id)
    if not fp.exists():
        return None
    return fp.read_text(encoding="utf-8")


def write_memory(agent_id: str, content: str) -> dict:
    """Overwrite the memory file. Returns size info."""
    fp = _memory_path(agent_id)
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(content, encoding="utf-8")
    size = fp.stat().st_size
    _update_meta_version(agent_id)
    if size >= COMPRESS_THRESHOLD:
        compress_memory(agent_id)
        size = fp.stat().st_size

    try:
        from app.services.rag import reindex_from_memory_file
        reindex_from_memory_file(agent_id, content)
    except Exception as e:
        logger.warning(f"RAG reindex failed for {agent_id}: {e}")

    return _size_info(agent_id)


def append_memory(agent_id: str, text: str, section: Optional[str] = None) -> dict:
    """Append text to the memory file, optionally under a specific section."""
    fp = _memory_path(agent_id)
    if not fp.exists():
        return {"error": "Memory file not found"}

    content = fp.read_text(encoding="utf-8")
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")

    if section:
        marker = f"## {section}"
        idx = content.find(marker)
        if idx >= 0:
            next_section = content.find("\n## ", idx + len(marker))
            insert_pos = next_section if next_section >= 0 else len(content)
            entry = f"\n- [{timestamp}] {text}\n"
            content = content[:insert_pos] + entry + content[insert_pos:]
        else:
            content += f"\n## {section}\n\n- [{timestamp}] {text}\n"
    else:
        content += f"\n- [{timestamp}] {text}\n"

    fp.write_text(content, encoding="utf-8")
    _update_meta_version(agent_id)

    try:
        from app.services.rag import index_chunk
        index_chunk(agent_id, text, section or "操作日志", timestamp)
    except Exception as e:
        logger.warning(f"RAG index failed for {agent_id}: {e}")

    size = fp.stat().st_size
    if size >= COMPRESS_THRESHOLD:
        compress_memory(agent_id)

    return _size_info(agent_id)


def memory_info(agent_id: str) -> Optional[dict]:
    """Get metadata about the memory file."""
    fp = _memory_path(agent_id)
    if not fp.exists():
        return None

    stat = fp.stat()
    meta = _read_meta(agent_id)

    return {
        "agent_id": agent_id,
        "path": str(fp),
        "size_bytes": stat.st_size,
        "size_human": _human_size(stat.st_size),
        "max_size_human": _human_size(MAX_SIZE_BYTES),
        "usage_pct": round(stat.st_size / MAX_SIZE_BYTES * 100, 2),
        "modified_at": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
        "version": meta.get("version", 1) if meta else 1,
        "compressions": meta.get("compressions", 0) if meta else 0,
    }


def compress_memory(agent_id: str):
    """Compress the memory file when it exceeds the threshold.

    Strategy:
    1. Keep the header (everything before '## 操作日志')
    2. Keep the last 30% of the log section
    3. Summarize the removed portion with a note
    """
    fp = _memory_path(agent_id)
    if not fp.exists():
        return

    content = fp.read_text(encoding="utf-8")
    size = len(content.encode("utf-8"))
    if size < COMPRESS_THRESHOLD:
        return

    logger.info(f"Compressing memory for agent {agent_id}: {_human_size(size)}")

    log_marker = "## 操作日志"
    log_idx = content.find(log_marker)

    if log_idx < 0:
        # no log section — truncate from the end
        target = COMPRESS_TARGET
        content = content[:target] + f"\n\n---\n> [系统] 记忆文件已压缩 ({_human_size(size)} → {_human_size(target)})，较早内容已归档\n"
    else:
        header = content[:log_idx + len(log_marker)]
        log_body = content[log_idx + len(log_marker):]

        lines = log_body.split("\n")
        total_lines = len(lines)
        keep_lines = max(int(total_lines * 0.3), 100)
        removed_count = total_lines - keep_lines

        kept = "\n".join(lines[-keep_lines:])
        now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
        compress_note = f"\n\n> [{now}] [系统] 自动压缩：移除了 {removed_count} 行较早日志 (原始大小 {_human_size(size)})\n"

        content = header + compress_note + kept

    fp.write_text(content, encoding="utf-8")

    meta = _read_meta(agent_id) or {}
    meta["compressions"] = meta.get("compressions", 0) + 1
    meta["last_compressed"] = datetime.now(timezone.utc).isoformat()
    _write_meta(agent_id, meta)

    new_size = fp.stat().st_size
    logger.info(f"Memory compressed: {_human_size(size)} → {_human_size(new_size)}")


def list_all_memories() -> list[dict]:
    """List all agent memory directories with basic info."""
    if not MEMORIES_ROOT.exists():
        return []
    result = []
    for d in sorted(MEMORIES_ROOT.iterdir()):
        if d.is_dir() and (d / "SKILL.md").exists():
            info = memory_info(d.name)
            if info:
                result.append(info)
    return result


# ── Internal helpers ──────────────────────────────

def _size_info(agent_id: str) -> dict:
    fp = _memory_path(agent_id)
    if not fp.exists():
        return {"size_bytes": 0, "size_human": "0 B", "usage_pct": 0}
    size = fp.stat().st_size
    return {
        "size_bytes": size,
        "size_human": _human_size(size),
        "usage_pct": round(size / MAX_SIZE_BYTES * 100, 2),
    }


def _human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}" if unit != "B" else f"{n} B"
        n /= 1024
    return f"{n:.1f} TB"


def _read_meta(agent_id: str) -> Optional[dict]:
    mp = _meta_path(agent_id)
    if mp.exists():
        try:
            return json.loads(mp.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def _write_meta(agent_id: str, meta: dict):
    mp = _meta_path(agent_id)
    mp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


def _update_meta_version(agent_id: str):
    meta = _read_meta(agent_id) or {}
    meta["version"] = meta.get("version", 0) + 1
    meta["last_modified"] = datetime.now(timezone.utc).isoformat()
    _write_meta(agent_id, meta)
