"""Knowledge base manager for RDS learning materials.

Stores administrator-provided materials in SQLite, chunks them, and provides
simple keyword-based retrieval. Designed so embeddings/vector search can replace
the retrieval function later without changing callers.
"""
import re
import sqlite3
import time

from market import DB_NAME

_TABLE_READY = False


def _ensure_table():
    global _TABLE_READY
    if _TABLE_READY:
        return
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS rds_materials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject TEXT NOT NULL,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at REAL NOT NULL
            )"""
        )
        conn.commit()
    _TABLE_READY = True


def _chunk(text: str, size: int = 800) -> list[str]:
    text = (text or "").strip()
    if not text:
        return []
    chunks = []
    rest = text
    while len(rest) > size:
        cut = rest.rfind("\n", 0, size)
        if cut < size // 2:
            cut = rest.rfind(" ", 0, size)
        if cut < size // 2:
            cut = size
        chunks.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)
    return chunks


def add_material(subject: str, title: str, content: str) -> int:
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        cur = conn.execute(
            "INSERT INTO rds_materials (subject, title, content, created_at) VALUES (?,?,?,?)",
            (subject or "general", title or "Untitled", content or "", time.time()),
        )
        conn.commit()
        return cur.lastrowid


def list_materials(subject: str | None = None) -> list[dict]:
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        if subject:
            rows = conn.execute(
                "SELECT id, subject, title, created_at FROM rds_materials WHERE subject=? COLLATE NOCASE ORDER BY id",
                (subject,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, subject, title, created_at FROM rds_materials ORDER BY subject, id"
            ).fetchall()
    return [{"id": r[0], "subject": r[1], "title": r[2], "created_at": r[3]} for r in rows]


def get_material(mat_id: int) -> dict | None:
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT id, subject, title, content FROM rds_materials WHERE id=?", (mat_id,)
        ).fetchone()
    if not row:
        return None
    return {"id": row[0], "subject": row[1], "title": row[2], "content": row[3]}


def remove_material(mat_id: int) -> bool:
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        cur = conn.execute("DELETE FROM rds_materials WHERE id=?", (mat_id,))
        conn.commit()
        return cur.rowcount > 0


def subjects() -> list[str]:
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute("SELECT DISTINCT subject FROM rds_materials ORDER BY subject").fetchall()
    return [r[0] for r in rows]


def seed_from_file(path: str) -> int:
    """Load built-in knowledge entries (JSONL) into the table, skipping titles that already exist. Return how many were added."""
    import json
    import os
    _ensure_table()
    if not os.path.exists(path):
        return 0
    with sqlite3.connect(DB_NAME) as conn:
        existing = {r[0] for r in conn.execute("SELECT title FROM rds_materials").fetchall()}
    added = 0
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            title = (row.get("title") or "").strip()
            content = (row.get("content") or "").strip()
            if not title or not content or title in existing:
                continue
            add_material(row.get("subject") or "general", title, content)
            existing.add(title)
            added += 1
    return added


def retrieve(subject: str, query: str, k: int = 4) -> str:
    """Return a concatenated string of the most relevant chunks."""
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        if subject and subject != "general":
            rows = conn.execute(
                "SELECT title, content FROM rds_materials WHERE subject=? COLLATE NOCASE", (subject,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT title, content FROM rds_materials").fetchall()
    if not rows:
        return ""
    q_tokens = set(re.findall(r"[a-zA-Z0-9_]+", (query or "").lower()))
    scored = []
    for title, content in rows:
        for chunk in _chunk(content):
            c_tokens = set(re.findall(r"[a-zA-Z0-9_]+", chunk.lower()))
            overlap = len(q_tokens & c_tokens)
            scored.append((overlap, title, chunk))
    scored.sort(key=lambda x: x[0], reverse=True)
    picked = []
    seen = set()
    for overlap, title, chunk in scored:
        if chunk in seen:
            continue
        seen.add(chunk)
        picked.append(f"[{title}] {chunk}")
        if len(picked) >= k:
            break
    # If nothing matched, fall back to first chunks.
    if not picked and scored:
        for _, title, chunk in scored[:k]:
            if chunk not in seen:
                seen.add(chunk)
                picked.append(f"[{title}] {chunk}")
    return "\n\n".join(picked)
