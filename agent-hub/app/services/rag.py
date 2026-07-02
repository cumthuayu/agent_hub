"""Agent Memory RAG Service — SQLite FTS5 based full-text search

Hybrid architecture:
  - Structured sections (workflow, credentials) → full SKILL.md in prompt
  - Operation logs → chunked into FTS5 for keyword/semantic search

Each agent gets its own FTS5 table in a shared search database.
"""

import re
import sqlite3
import logging
from pathlib import Path
from datetime import datetime, timezone
from typing import Optional

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).parent.parent.parent / "data" / "memory_search.db"


def _get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS memory_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            agent_id TEXT NOT NULL,
            section TEXT NOT NULL DEFAULT 'log',
            content TEXT NOT NULL,
            timestamp TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    conn.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts
        USING fts5(content, agent_id UNINDEXED, section UNINDEXED, chunk_id UNINDEXED)
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS chunk_stats (
            agent_id TEXT PRIMARY KEY,
            total_chunks INTEGER DEFAULT 0,
            last_indexed TEXT
        )
    """)
    conn.commit()
    return conn


def _tokenize_chinese(text: str) -> str:
    """Simple Chinese tokenization for FTS5 by inserting spaces between CJK chars."""
    result = []
    for ch in text:
        if '\u4e00' <= ch <= '\u9fff' or '\u3400' <= ch <= '\u4dbf':
            result.append(f' {ch} ')
        else:
            result.append(ch)
    return ''.join(result)


def index_chunk(agent_id: str, content: str, section: str = "log", timestamp: str = None):
    """Index a single memory chunk for an agent."""
    if not content.strip():
        return

    if not timestamp:
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")

    conn = _get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO memory_chunks (agent_id, section, content, timestamp) VALUES (?, ?, ?, ?)",
            (agent_id, section, content.strip(), timestamp),
        )
        chunk_id = cur.lastrowid

        tokenized = _tokenize_chinese(content.strip())
        conn.execute(
            "INSERT INTO memory_fts (content, agent_id, section, chunk_id) VALUES (?, ?, ?, ?)",
            (tokenized, agent_id, section, str(chunk_id)),
        )

        conn.execute("""
            INSERT INTO chunk_stats (agent_id, total_chunks, last_indexed)
            VALUES (?, 1, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
                total_chunks = total_chunks + 1,
                last_indexed = excluded.last_indexed
        """, (agent_id, timestamp))

        conn.commit()
        return chunk_id
    finally:
        conn.close()


def index_bulk(agent_id: str, entries: list[dict]):
    """Bulk index multiple chunks. Each entry: {content, section?, timestamp?}"""
    conn = _get_conn()
    try:
        for entry in entries:
            content = entry.get("content", "").strip()
            if not content:
                continue
            section = entry.get("section", "log")
            ts = entry.get("timestamp", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))

            cur = conn.execute(
                "INSERT INTO memory_chunks (agent_id, section, content, timestamp) VALUES (?, ?, ?, ?)",
                (agent_id, section, content, ts),
            )
            chunk_id = cur.lastrowid
            tokenized = _tokenize_chinese(content)
            conn.execute(
                "INSERT INTO memory_fts (content, agent_id, section, chunk_id) VALUES (?, ?, ?, ?)",
                (tokenized, agent_id, section, str(chunk_id)),
            )

        conn.execute("""
            INSERT INTO chunk_stats (agent_id, total_chunks, last_indexed)
            VALUES (?, ?, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
                total_chunks = total_chunks + ?,
                last_indexed = excluded.last_indexed
        """, (agent_id, len(entries), datetime.now(timezone.utc).isoformat(), len(entries)))

        conn.commit()
        return len(entries)
    finally:
        conn.close()


def search(agent_id: str, query: str, limit: int = 10, section: Optional[str] = None) -> list[dict]:
    """Search agent memory using FTS5.

    Returns list of matching chunks with relevance rank.
    """
    if not query.strip():
        return []

    conn = _get_conn()
    try:
        tokenized_query = _tokenize_chinese(query.strip())
        tokens = tokenized_query.split()
        fts_query = " OR ".join(f'"{t}"' for t in tokens if t.strip())

        if not fts_query:
            return []

        if section:
            rows = conn.execute("""
                SELECT mc.id, mc.section, mc.content, mc.timestamp, mc.created_at,
                       rank
                FROM memory_fts
                JOIN memory_chunks mc ON mc.id = CAST(memory_fts.chunk_id AS INTEGER)
                WHERE memory_fts MATCH ?
                  AND memory_fts.agent_id = ?
                  AND memory_fts.section = ?
                ORDER BY rank
                LIMIT ?
            """, (fts_query, agent_id, section, limit)).fetchall()
        else:
            rows = conn.execute("""
                SELECT mc.id, mc.section, mc.content, mc.timestamp, mc.created_at,
                       rank
                FROM memory_fts
                JOIN memory_chunks mc ON mc.id = CAST(memory_fts.chunk_id AS INTEGER)
                WHERE memory_fts MATCH ?
                  AND memory_fts.agent_id = ?
                ORDER BY rank
                LIMIT ?
            """, (fts_query, agent_id, limit)).fetchall()

        return [
            {
                "id": row[0],
                "section": row[1],
                "content": row[2],
                "timestamp": row[3],
                "created_at": row[4],
                "relevance": round(-row[5], 4),
            }
            for row in rows
        ]
    finally:
        conn.close()


def get_recent(agent_id: str, limit: int = 20, section: Optional[str] = None) -> list[dict]:
    """Get most recent memory chunks for an agent."""
    conn = _get_conn()
    try:
        if section:
            rows = conn.execute(
                "SELECT id, section, content, timestamp, created_at FROM memory_chunks "
                "WHERE agent_id = ? AND section = ? ORDER BY id DESC LIMIT ?",
                (agent_id, section, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, section, content, timestamp, created_at FROM memory_chunks "
                "WHERE agent_id = ? ORDER BY id DESC LIMIT ?",
                (agent_id, limit),
            ).fetchall()

        return [
            {"id": r[0], "section": r[1], "content": r[2], "timestamp": r[3], "created_at": r[4]}
            for r in rows
        ]
    finally:
        conn.close()


def get_stats(agent_id: str) -> dict:
    """Get indexing statistics for an agent."""
    conn = _get_conn()
    try:
        row = conn.execute(
            "SELECT total_chunks, last_indexed FROM chunk_stats WHERE agent_id = ?",
            (agent_id,),
        ).fetchone()

        section_counts = conn.execute(
            "SELECT section, COUNT(*) FROM memory_chunks WHERE agent_id = ? GROUP BY section",
            (agent_id,),
        ).fetchall()

        return {
            "agent_id": agent_id,
            "total_chunks": row[0] if row else 0,
            "last_indexed": row[1] if row else None,
            "sections": {r[0]: r[1] for r in section_counts},
        }
    finally:
        conn.close()


def delete_agent_index(agent_id: str):
    """Remove all indexed data for an agent."""
    conn = _get_conn()
    try:
        chunk_ids = conn.execute(
            "SELECT id FROM memory_chunks WHERE agent_id = ?", (agent_id,)
        ).fetchall()

        for (cid,) in chunk_ids:
            conn.execute(
                "DELETE FROM memory_fts WHERE chunk_id = ?", (str(cid),)
            )

        conn.execute("DELETE FROM memory_chunks WHERE agent_id = ?", (agent_id,))
        conn.execute("DELETE FROM chunk_stats WHERE agent_id = ?", (agent_id,))
        conn.commit()
        logger.info(f"RAG index cleared for agent {agent_id}")
    finally:
        conn.close()


def reindex_from_memory_file(agent_id: str, content: str) -> int:
    """Parse a SKILL.md file and (re)index its log entries.

    Extracts lines matching `- [timestamp] text` pattern from log sections.
    """
    delete_agent_index(agent_id)

    entries = []
    current_section = "general"

    for line in content.split("\n"):
        section_match = re.match(r'^##\s+(.+)', line)
        if section_match:
            current_section = section_match.group(1).strip()
            continue

        log_match = re.match(r'^-\s+\[([^\]]+)\]\s+(.+)', line)
        if log_match:
            entries.append({
                "content": log_match.group(2).strip(),
                "section": current_section,
                "timestamp": log_match.group(1).strip(),
            })
            continue

        stripped = line.strip()
        if stripped and not stripped.startswith('#') and not stripped.startswith('>') \
           and not stripped.startswith('---') and stripped != '_尚未记录_':
            if len(stripped) > 10:
                entries.append({
                    "content": stripped,
                    "section": current_section,
                })

    if entries:
        index_bulk(agent_id, entries)

    logger.info(f"Reindexed {len(entries)} chunks for agent {agent_id}")
    return len(entries)
