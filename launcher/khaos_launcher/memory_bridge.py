"""Lightweight stdlib SQLite FTS5 bridge for Control Center memory management."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from khaos_launcher.paths import get_config_dir

_VALID_KINDS = frozenset({"note", "task", "fact", "episode"})
_TR_FOLD_MAP = str.maketrans("çğıöşü", "cgiosu")


def _fold_tr(text: str) -> str:
    """Fold Turkish letters (including dotless 'ı' -> 'i' and 'İ' -> 'i') for search."""
    lowered = text.replace("İ", "i").replace("I", "i").replace("ı", "i").lower()
    return lowered.translate(_TR_FOLD_MAP)


def get_memory_db_path() -> Path:
    """Return path to the local KhaOS memory database in config dir."""
    return get_config_dir() / "memory.db"


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=5.0)
    conn.row_factory = sqlite3.Row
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
    return conn


def _sanitize_fts_query(raw: str) -> str:
    raw_tokens = re.findall(r"[^\W_]+", raw, flags=re.UNICODE)
    folded_tokens = re.findall(r"[^\W_]+", _fold_tr(raw), flags=re.UNICODE)
    merged = list(dict.fromkeys([*raw_tokens, *folded_tokens]))
    if not merged:
        return ""
    return " OR ".join(f'"{tok}"*' for tok in merged[:16])


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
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


def count_memories(db_path: Path | None = None) -> int:
    """Return total stored memories count without creating memory.db if absent."""
    target = db_path or get_memory_db_path()
    if not target.exists():
        return 0
    try:
        with sqlite3.connect(str(target), timeout=2.0) as conn:
            row = conn.execute("SELECT COUNT(*) FROM memories").fetchone()
            return int(row[0]) if row else 0
    except Exception:
        return 0


def query_memories(
    *,
    query: str = "",
    kind: str = "",
    limit: int = 40,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Search or list stored memories from memory.db."""
    target = db_path or get_memory_db_path()
    lim = max(1, min(100, int(limit)))
    norm_kind = kind.strip().lower()
    if norm_kind == "all":
        norm_kind = ""
    if not target.exists():
        return {"items": [], "total": 0}

    with _connect(target) as conn:
        total_row = conn.execute("SELECT COUNT(*) FROM memories").fetchone()
        total = int(total_row[0]) if total_row else 0
        fts_q = _sanitize_fts_query(query.strip())
        if fts_q:
            try:
                if norm_kind in _VALID_KINDS:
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
                if norm_kind in _VALID_KINDS:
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
        elif norm_kind in _VALID_KINDS:
            rows = conn.execute(
                "SELECT * FROM memories WHERE kind = ? ORDER BY created_at DESC LIMIT ?",
                (norm_kind, lim),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM memories ORDER BY created_at DESC LIMIT ?",
                (lim,),
            ).fetchall()

    return {"items": [_row_to_dict(r) for r in rows], "total": total}


def save_memory(
    *,
    content: str,
    kind: str = "note",
    title: str = "",
    tags: str = "",
    db_path: Path | None = None,
) -> dict[str, Any]:
    """Insert a new memory item directly from the Control Center."""
    clean_content = content.strip()
    if not clean_content:
        raise ValueError("Hafıza içeriği boş olamaz.")
    norm_kind = kind.strip().lower()
    if norm_kind not in {"note", "task", "fact"}:
        norm_kind = "note"
    clean_title = title.strip()
    clean_tags = tags.strip()
    ts = datetime.now().isoformat(timespec="seconds")
    fold_blob = _fold_tr(f"{clean_title} {clean_content} {clean_tags}").strip()

    target = db_path or get_memory_db_path()
    with _connect(target) as conn:
        cur = conn.execute(
            """
            INSERT INTO memories (kind, title, content, tags, search_fold, tools_json, status, created_at)
            VALUES (?, ?, ?, ?, ?, '[]', 'open', ?)
            """,
            (norm_kind, clean_title, clean_content, clean_tags, fold_blob, ts),
        )
        row_id = int(cur.lastrowid or 0)

    return {
        "id": row_id,
        "kind": norm_kind,
        "title": clean_title,
        "content": clean_content,
        "tags": clean_tags,
        "status": "open",
        "tools": [],
        "created_at": ts,
    }


def delete_memory(memory_id: int, *, db_path: Path | None = None) -> bool:
    """Delete a memory entry by ID."""
    target = db_path or get_memory_db_path()
    if not target.exists():
        return False
    with _connect(target) as conn:
        cur = conn.execute("DELETE FROM memories WHERE id = ?", (int(memory_id),))
        return cur.rowcount > 0
