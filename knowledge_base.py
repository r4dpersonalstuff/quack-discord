"""Knowledge base manager for RDS learning materials.

Stores administrator-provided materials in SQLite, chunks them, and provides
keyword-based retrieval. Retrieval gives extra weight to title matches, uses
word frequency with inverse document frequency, ignores common stopwords, and
maps Indonesian-English synonyms so a question in one language finds material
in the other. Designed so embeddings/vector search can replace the retrieval
function later without changing callers.
"""
import math
import re
import sqlite3
import time
from collections import Counter

from market import DB_NAME

_TABLE_READY = False

# How much a title match counts compared to a body match.
TITLE_WEIGHT = 3.0
# A top score at or above this means the material is a strong match, so the
# instructor can skip web search for that question.
STRONG_MATCH_SCORE = 8.0

# Common words in English and Indonesian that carry no topic meaning.
_STOPWORDS = {
    # English
    "the", "and", "for", "you", "your", "yours", "are", "was", "were", "this",
    "that", "these", "those", "with", "have", "has", "had", "not", "but", "can",
    "could", "would", "should", "please", "pls", "plz", "about", "from", "what",
    "when", "where", "who", "whom", "whose", "why", "how", "does", "did", "doing",
    "done", "just", "like", "want", "need", "know", "tell", "really", "very",
    "too", "also", "then", "than", "there", "here", "hey", "hello", "hi", "an",
    "is", "it", "its", "of", "to", "in", "on", "at", "by", "or", "as", "be",
    "if", "do", "my", "me", "we", "us", "our", "they", "them", "their", "he",
    "she", "his", "her", "am", "been", "being", "will", "shall", "may", "might",
    "must", "some", "any", "all", "more", "most", "such", "no", "yes", "ok",
    "okay", "explain", "explanation", "give", "example", "examples", "using",
    "use", "used", "make", "makes", "made", "get", "got", "one", "two", "into",
    "out", "up", "down", "over", "under", "between", "through", "during", "before",
    "after", "above", "below", "own", "same", "other", "another", "each", "few",
    "many", "much", "lot", "good", "best", "better", "bad", "new", "old", "first",
    "last", "way", "ways", "thing", "things", "work", "works", "working",
    # Indonesian
    "yang", "dan", "di", "ke", "dari", "untuk", "dengan", "pada", "dalam", "itu",
    "ini", "adalah", "atau", "juga", "akan", "bisa", "dapat", "tidak", "tak",
    "bukan", "ada", "apa", "apakah", "siapa", "kapan", "dimana", "mana", "mengapa",
    "kenapa", "bagaimana", "gimana", "berapa", "supaya", "agar", "seperti", "saya",
    "aku", "kamu", "anda", "kita", "kami", "mereka", "dia", "pun", "lagi", "sudah",
    "udah", "belum", "masih", "kalau", "jika", "bila", "karena", "sebab", "maka",
    "lalu", "kemudian", "oleh", "para", "si", "sang", "bang", "kak", "kakak",
    "min", "dong", "sih", "deh", "ya", "yah", "buat", "bikin", "cara", "tolong",
    "mohon", "jelaskan", "contoh", "misalnya", "tentang", "mengenai", "bagi",
    "sama", "tapi", "tetapi", "namun", "setelah", "sebelum", "saat", "ketika",
    "waktu", "punya", "mempunyai", "memiliki", "hal", "sesuatu", "orang", "lebih",
    "paling", "sangat", "banget", "sekali", "sebuah", "seorang", "para", "adalah",
    "ialah", "merupakan", "terjadi", "dipakai", "digunakan", "memakai",
}

# Word groups that mean the same topic across Indonesian and English.
_SYNONYM_GROUPS = (
    {"programming", "program", "pemrograman", "coding", "code", "koding", "ngoding"},
    {"drawing", "draw", "menggambar", "gambar", "ilustrasi", "illustration", "sketsa", "sketch"},
    {"animation", "animate", "animasi", "gerakan", "motion"},
    {"sound", "audio", "suara", "bunyi", "musik", "music", "composing", "compose", "komposisi", "menyusun"},
    {"vfx", "effect", "effects", "efek", "visual"},
    {"modeling", "model", "pemodelan", "memodelkan", "blender"},
    {"scripting", "script", "skrip", "luau", "lua"},
    {"variable", "variabel"},
    {"function", "fungsi"},
    {"loop", "perulangan", "pengulangan", "iterasi", "iteration"},
    {"condition", "kondisi", "percabangan", "branching"},
    {"structure", "struktur"},
    {"data", "database", "basisdata"},
    {"debug", "debugging", "error", "kesalahan", "bug", "galat"},
    {"algorithm", "algoritma"},
    {"texture", "texturing", "tekstur", "uv"},
    {"lighting", "pencahayaan", "cahaya", "render", "rendering"},
    {"material", "bahan"},
    {"particle", "partikel"},
    {"explosion", "ledakan", "percikan", "spark", "sparks"},
    {"magic", "sihir", "aura"},
    {"optimization", "optimasi", "optimize", "optimalkan"},
    {"event", "kejadian"},
    {"server", "peladen"},
    {"client", "klien"},
    {"player", "pemain"},
    {"save", "menyimpan", "simpan", "penyimpanan", "storage"},
    {"frame", "frame", "bingkai"},
    {"easing", "kurva", "curve"},
    {"color", "colour", "warna"},
    {"anatomy", "anatomi"},
    {"proportion", "proporsi"},
    {"perspective", "perspektif"},
    {"wave", "gelombang"},
    {"loudness", "mixing", "mix", "volume"},
    {"voice", "vokal"},
    {"line", "garis"},
    {"shape", "bentuk"},
    {"layer", "lapisan"},
    {"brush", "kuas"},
    {"canvas", "kanvas"},
    {"scene", "adegan"},
    {"tool", "alat"},
    {"pattern", "pola"},
    {"character", "karakter"},
    {"dasar", "basic", "basics", "fundamental", "fundamentals"},
    {"membuat", "create", "creating", "buat"},
)


def _build_synonym_map() -> dict[str, str]:
    mapping = {}
    for idx, words in enumerate(_SYNONYM_GROUPS):
        key = f"~{idx}"
        for word in words:
            w = word.lower().strip()
            mapping[w] = key
            if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
                mapping.setdefault(w[:-1], key)
    return mapping


_SYNONYM_MAP = _build_synonym_map()


def _canonical(token: str) -> str:
    """Map a word to its synonym group, or to a simple stem when no group matches."""
    if token in _SYNONYM_MAP:
        return _SYNONYM_MAP[token]
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        base = token[:-1]
        return _SYNONYM_MAP.get(base, base)
    return token


def _canonical_tokens(text: str) -> list[str]:
    out = []
    for tok in re.findall(r"[a-z0-9_]+", (text or "").lower()):
        if len(tok) < 2 or tok in _STOPWORDS or tok.isdigit():
            continue
        out.append(_canonical(tok))
    return out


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


def _format_picked(picked: list[tuple[str, str]]) -> str:
    parts = []
    seen = set()
    for title, chunk in picked:
        if chunk in seen:
            continue
        seen.add(chunk)
        parts.append(f"[{title}] {chunk}")
    return "\n\n".join(parts)


def retrieve_scored(subject: str, query: str, k: int = 4) -> tuple[str, float]:
    """Return (text, top score) of the most relevant chunks."""
    _ensure_table()
    with sqlite3.connect(DB_NAME) as conn:
        if subject and subject != "general":
            rows = conn.execute(
                "SELECT title, content FROM rds_materials WHERE subject=? COLLATE NOCASE OR subject='general' COLLATE NOCASE",
                (subject,),
            ).fetchall()
        else:
            rows = conn.execute("SELECT title, content FROM rds_materials").fetchall()
    if not rows:
        return "", 0.0

    chunks = []
    for title, content in rows:
        title_counter = Counter(_canonical_tokens(title))
        for chunk in _chunk(content):
            chunks.append((title, chunk, title_counter, Counter(_canonical_tokens(chunk))))
    if not chunks:
        return "", 0.0

    q_terms = set(_canonical_tokens(query))
    if not q_terms:
        picked = [(title, chunk) for title, chunk, _, _ in chunks[:k]]
        return _format_picked(picked), 0.0

    # Document frequency of each query term (a chunk counts once per term).
    df = {term: 0 for term in q_terms}
    for _, _, title_counter, body_counter in chunks:
        for term in q_terms:
            if title_counter.get(term) or body_counter.get(term):
                df[term] += 1

    total = len(chunks)
    scored = []
    for title, chunk, title_counter, body_counter in chunks:
        score = 0.0
        for term in q_terms:
            tf_title = title_counter.get(term, 0)
            tf_body = body_counter.get(term, 0)
            if not tf_title and not tf_body:
                continue
            idf = math.log((total + 1) / (df[term] + 1)) + 1.0
            if tf_title:
                score += TITLE_WEIGHT * idf
            if tf_body:
                score += (1.0 + math.log(tf_body)) * idf
        if score > 0:
            scored.append((score, title, chunk))
    scored.sort(key=lambda item: (-item[0], item[1]))
    if not scored:
        picked = [(title, chunk) for title, chunk, _, _ in chunks[:k]]
        return _format_picked(picked), 0.0

    picked = []
    seen = set()
    for score, title, chunk in scored:
        if chunk in seen:
            continue
        seen.add(chunk)
        picked.append((title, chunk))
        if len(picked) >= k:
            break
    return _format_picked(picked), scored[0][0]


def retrieve(subject: str, query: str, k: int = 4) -> str:
    """Return a concatenated string of the most relevant chunks."""
    return retrieve_scored(subject, query, k)[0]
