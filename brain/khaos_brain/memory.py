"""Local SQLite FTS5 memory store for episodic interaction history, notes, facts, and tasks."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from khaos_brain.config import get_config_dir

_VALID_KINDS = frozenset({"note", "task", "fact", "episode"})
_TR_FOLD_MAP = str.maketrans("çğıöşü", "cgiosu")


def _fold_tr(text: str) -> str:
    """Fold Turkish letters (including dotless 'ı' -> 'i' and dotted 'İ' -> 'i') for resilient search."""
    lowered = text.replace("İ", "i").replace("I", "i").replace("ı", "i").lower()
    return lowered.translate(_TR_FOLD_MAP)


def get_memory_db_path() -> Path:
    """Return path to the local KhaOS memory SQLite database."""
    return get_config_dir() / "memory.db"


def _sanitize_fts_query(raw: str) -> str:
    """Turn free-form Turkish/English user query into safe FTS5 prefix tokens."""
    raw_tokens = re.findall(r"[^\W_]+", raw, flags=re.UNICODE)
    folded_tokens = re.findall(r"[^\W_]+", _fold_tr(raw), flags=re.UNICODE)
    merged = list(dict.fromkeys([*raw_tokens, *folded_tokens]))
    if not merged:
        return ""
    return " OR ".join(f'"{tok}"*' for tok in merged[:16])


class MemoryStore:
    """Thread-safe SQLite + FTS5 persistent memory for notes, tasks, facts, and past episodes."""

    def __init__(self, db_path: Path | None = None) -> None:
        self._path = db_path or get_memory_db_path()
        self._lock = threading.Lock()
        self._init_db()

    @property
    def path(self) -> Path:
        return self._path

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL DEFAULT 'note',
                    title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    tags TEXT NOT NULL DEFAULT '',
                    search_fold TEXT NOT NULL DEFAULT '',
                    tools_json TEXT NOT NULL DEFAULT '[]',
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    title,
                    content,
                    tags,
                    search_fold,
                    content='memories',
                    content_rowid='id',
                    tokenize='unicode61 remove_diacritics 2'
                );
                CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
                    INSERT INTO memories_fts(rowid, title, content, tags, search_fold)
                    VALUES (new.id, new.title, new.content, new.tags, new.search_fold);
                END;
                CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, title, content, tags, search_fold)
                    VALUES ('delete', old.id, old.title, old.content, old.tags, old.search_fold);
                END;
                CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
                    INSERT INTO memories_fts(memories_fts, rowid, title, content, tags, search_fold)
                    VALUES ('delete', old.id, old.title, old.content, old.tags, old.search_fold);
                    INSERT INTO memories_fts(rowid, title, content, tags, search_fold)
                    VALUES (new.id, new.title, new.content, new.tags, new.search_fold);
                END;
                CREATE INDEX IF NOT EXISTS idx_memories_kind_created
                    ON memories(kind, created_at DESC);
                """
            )

    def save(
        self,
        content: str,
        *,
        kind: str = "note",
        title: str = "",
        tags: str = "",
        tools: list[dict[str, Any]] | None = None,
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Store a new note, task, fact, or interaction episode."""
        clean_content = content.strip()
        if not clean_content:
            raise ValueError("Hafıza içeriği boş olamaz.")
        norm_kind = kind.strip().lower()
        if norm_kind not in _VALID_KINDS:
            norm_kind = "note"
        ts = (created_at or datetime.now()).isoformat(timespec="seconds")
        tools_str = json.dumps(tools or [], ensure_ascii=False)
        fold_blob = _fold_tr(f"{title} {clean_content} {tags}").strip()

        with self._lock, self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO memories (kind, title, content, tags, search_fold, tools_json, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 'open', ?)
                """,
                (norm_kind, title.strip(), clean_content, tags.strip(), fold_blob, tools_str, ts),
            )
            row_id = int(cur.lastrowid or 0)

        return {
            "id": row_id,
            "kind": norm_kind,
            "title": title.strip(),
            "content": clean_content,
            "tags": tags.strip(),
            "created_at": ts,
        }

    def record_episode(
        self,
        user_text: str,
        reply_text: str,
        *,
        tools: list[dict[str, Any]] | None = None,
        created_at: datetime | None = None,
    ) -> dict[str, Any]:
        """Automatically record a completed voice/text interaction for future recall."""
        clean_user = user_text.strip()
        clean_reply = reply_text.strip()
        tool_names = [str(t.get("action") or "") for t in (tools or []) if t.get("action")]
        summary_lines = [f"Kullanıcı: {clean_user}", f"KhaOS: {clean_reply}"]
        if tool_names:
            summary_lines.append(f"Araçlar: {', '.join(tool_names)}")
        return self.save(
            "\n".join(summary_lines),
            kind="episode",
            title=clean_user[:80],
            tags=" ".join(tool_names),
            tools=tools,
            created_at=created_at,
        )

    def _row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        try:
            tools_val = json.loads(row["tools_json"] or "[]")
        except json.JSONDecodeError:
            tools_val = []
        return {
            "id": int(row["id"]),
            "kind": str(row["kind"]),
            "title": str(row["title"]),
            "content": str(row["content"]),
            "tags": str(row["tags"]),
            "status": str(row["status"]),
            "tools": tools_val,
            "created_at": str(row["created_at"]),
        }

    def search(
        self,
        query: str,
        *,
        kind: str = "",
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        """Full-text BM25 search over notes, tasks, facts, and episodic history."""
        lim = max(1, min(30, int(limit)))
        norm_kind = kind.strip().lower()
        fts_q = _sanitize_fts_query(query)
        if not fts_q:
            return self.recent(days=7, kind=norm_kind, limit=lim)

        with self._lock, self._connect() as conn:
            try:
                if norm_kind and norm_kind in _VALID_KINDS:
                    rows = conn.execute(
                        """
                        SELECT m.*
                        FROM memories_fts f
                        JOIN memories m ON m.id = f.rowid
                        WHERE memories_fts MATCH ? AND m.kind = ?
                        ORDER BY bm25(memories_fts), m.created_at DESC
                        LIMIT ?
                        """,
                        (fts_q, norm_kind, lim),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT m.*
                        FROM memories_fts f
                        JOIN memories m ON m.id = f.rowid
                        WHERE memories_fts MATCH ?
                        ORDER BY bm25(memories_fts), m.created_at DESC
                        LIMIT ?
                        """,
                        (fts_q, lim),
                    ).fetchall()
            except sqlite3.OperationalError:
                like_pat = f"%{query.strip()}%"
                if norm_kind and norm_kind in _VALID_KINDS:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        WHERE kind = ? AND (content LIKE ? OR title LIKE ? OR tags LIKE ?)
                        ORDER BY created_at DESC LIMIT ?
                        """,
                        (norm_kind, like_pat, like_pat, like_pat, lim),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT * FROM memories
                        WHERE content LIKE ? OR title LIKE ? OR tags LIKE ?
                        ORDER BY created_at DESC LIMIT ?
                        """,
                        (like_pat, like_pat, like_pat, lim),
                    ).fetchall()

        return [self._row_to_dict(r) for r in rows]

    def recent(
        self,
        *,
        days: int = 2,
        kind: str = "",
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        """Return recent memories/episodes from the last N days (e.g. today & yesterday)."""
        lim = max(1, min(50, int(limit)))
        norm_kind = kind.strip().lower()
        cutoff = (datetime.now() - timedelta(days=max(1, int(days)))).isoformat(timespec="seconds")

        with self._lock, self._connect() as conn:
            if norm_kind and norm_kind in _VALID_KINDS:
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE kind = ? AND created_at >= ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (norm_kind, cutoff, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM memories
                    WHERE created_at >= ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (cutoff, lim),
                ).fetchall()

        return [self._row_to_dict(r) for r in rows]

    def list_open_tasks_and_notes(self, *, limit: int = 10) -> list[dict[str, Any]]:
        """Return open notes/tasks for daily briefings."""
        lim = max(1, min(30, int(limit)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM memories
                WHERE kind IN ('note', 'task') AND status = 'open'
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def delete(self, memory_id: int) -> bool:
        """Delete a memory entry by its ID."""
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM memories WHERE id = ?", (int(memory_id),))
            return cur.rowcount > 0
