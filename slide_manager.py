"""Slideshow manager for the RDS AI Instructor.

Stores uploaded slide decks (PDF or image), renders each page to a PNG, extracts
page text, and builds a per-page spoken narration for TTS playback.
"""
import io
import os
import re
import sqlite3
import time

from market import DB_NAME

_TABLE_READY = False

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}

# Common Indonesian words used for a small language hint.
_ID_WORDS = {
    "yang", "dan", "di", "ke", "dari", "untuk", "dengan", "adalah", "ini", "itu",
    "tidak", "pada", "dalam", "akan", "bisa", "harus", "kita", "kamu", "saya",
    "apa", "bagaimana", "mengapa", "karena", "atau", "juga", "sudah", "belum",
    "halaman", "materi", "siswa", "guru", "pelajaran", "contoh", "fungsi",
}


def _ensure_tables():
    global _TABLE_READY
    if _TABLE_READY:
        return
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS rds_slides_decks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                page_count INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS rds_slides_pages (
                deck_id INTEGER NOT NULL,
                page_no INTEGER NOT NULL,
                image_path TEXT NOT NULL,
                text TEXT NOT NULL,
                PRIMARY KEY (deck_id, page_no)
            )"""
        )
        conn.commit()
    _TABLE_READY = True


def _slides_root() -> str:
    return os.path.join(os.path.dirname(os.path.abspath(DB_NAME)), "slides")


def _deck_dir(guild_id: int, deck_id: int) -> str:
    path = os.path.join(_slides_root(), str(guild_id), str(deck_id))
    os.makedirs(path, exist_ok=True)
    return path


def _save_pdf_pages(data: bytes, folder: str) -> list[tuple[int, str, str]]:
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz  # older PyMuPDF
        except ImportError:
            raise RuntimeError("PDF support is not installed on the server (PyMuPDF missing).")
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as e:
        raise RuntimeError(f"Could not read PDF: {e}")
    pages = []
    try:
        if doc.page_count == 0:
            raise RuntimeError("PDF has no pages.")
        for i in range(doc.page_count):
            page = doc.load_page(i)
            text = (page.get_text("text") or "").strip()
            pix = page.get_pixmap(dpi=150)
            img_path = os.path.join(folder, f"page_{i + 1}.png")
            pix.save(img_path)
            pages.append((i + 1, img_path, text))
    finally:
        doc.close()
    return pages


def _save_image_page(data: bytes, folder: str) -> list[tuple[int, str, str]]:
    try:
        from PIL import Image
    except ImportError:
        raise RuntimeError("Image support is not installed on the server (Pillow missing).")
    try:
        im = Image.open(io.BytesIO(data))
        im = im.convert("RGB")
    except Exception as e:
        raise RuntimeError(f"Could not read image: {e}")
    max_dim = 1600
    if max(im.size) > max_dim:
        im.thumbnail((max_dim, max_dim))
    img_path = os.path.join(folder, "page_1.png")
    im.save(img_path, "PNG")
    return [(1, img_path, "")]


def add_deck(guild_id: int, title: str, filename: str, data: bytes) -> tuple[int | None, str]:
    """Parse an uploaded file and store its pages. Returns (deck_id, error)."""
    _ensure_tables()
    if not data:
        return None, "File is empty."
    ext = os.path.splitext(filename or "")[1].lower()
    if ext != ".pdf" and ext not in _IMAGE_EXTS:
        return None, "Unsupported file type. Upload a PDF or an image (PNG/JPG/WEBP/GIF/BMP)."

    with sqlite3.connect(DB_NAME) as conn:
        cur = conn.execute(
            "INSERT INTO rds_slides_decks (guild_id, title, page_count, created_at) VALUES (?,?,?,?)",
            (guild_id, (title or "Untitled").strip()[:200] or "Untitled", 0, time.time()),
        )
        conn.commit()
        deck_id = cur.lastrowid

    folder = _deck_dir(guild_id, deck_id)
    try:
        if ext == ".pdf":
            pages = _save_pdf_pages(data, folder)
        else:
            pages = _save_image_page(data, folder)
    except Exception as e:
        remove_deck(deck_id)
        return None, str(e)

    with sqlite3.connect(DB_NAME) as conn:
        conn.executemany(
            "INSERT INTO rds_slides_pages (deck_id, page_no, image_path, text) VALUES (?,?,?,?)",
            [(deck_id, no, path, text) for no, path, text in pages],
        )
        conn.execute("UPDATE rds_slides_decks SET page_count=? WHERE id=?", (len(pages), deck_id))
        conn.commit()
    return deck_id, ""


def list_decks(guild_id: int) -> list[dict]:
    _ensure_tables()
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute(
            "SELECT id, title, page_count, created_at FROM rds_slides_decks WHERE guild_id=? ORDER BY id",
            (guild_id,),
        ).fetchall()
    return [{"id": r[0], "title": r[1], "page_count": r[2], "created_at": r[3]} for r in rows]


def get_deck(deck_id: int) -> dict | None:
    _ensure_tables()
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT id, guild_id, title, page_count FROM rds_slides_decks WHERE id=?",
            (deck_id,),
        ).fetchone()
    if not row:
        return None
    return {"id": row[0], "guild_id": row[1], "title": row[2], "page_count": row[3]}


def get_page(deck_id: int, page_no: int) -> dict | None:
    _ensure_tables()
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT page_no, image_path, text FROM rds_slides_pages WHERE deck_id=? AND page_no=?",
            (deck_id, page_no),
        ).fetchone()
    if not row:
        return None
    return {"page_no": row[0], "image_path": row[1], "text": row[2]}


def remove_deck(deck_id: int) -> bool:
    _ensure_tables()
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute("SELECT guild_id FROM rds_slides_decks WHERE id=?", (deck_id,)).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM rds_slides_pages WHERE deck_id=?", (deck_id,))
        conn.execute("DELETE FROM rds_slides_decks WHERE id=?", (deck_id,))
        conn.commit()
    folder = os.path.join(_slides_root(), str(row[0]), str(deck_id))
    try:
        for name in os.listdir(folder):
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
        os.rmdir(folder)
    except OSError:
        pass
    return True


def detect_lang(text: str) -> str:
    words = re.findall(r"[a-zA-Z]+", (text or "").lower())
    if not words:
        return "en"
    hits = sum(1 for w in words if w in _ID_WORDS)
    if hits >= 2 and hits / len(words) >= 0.08:
        return "id"
    return "en"


async def narrate_page(deck_id: int, page_no: int) -> tuple[str, str]:
    """Return (narration_text, lang) for one slide."""
    from chat import _ai_request

    deck = get_deck(deck_id)
    page = get_page(deck_id, page_no)
    if not deck or not page:
        return "", "en"
    text = (page.get("text") or "").strip()
    total = deck.get("page_count") or 1
    title = deck.get("title") or "Lesson"
    lang = detect_lang(text)
    if not text:
        return f"Slide {page_no} of {total}.", lang

    system = (
        "You are the RDS AI Instructor, a friendly teacher. You narrate slides for a "
        "voice lesson. Write a short spoken narration for the current slide only. "
        "Use 2 to 4 short sentences. Explain the slide's key points in simple words. "
        "Do not read the slide text word for word. Do not mention 'slide text' or "
        "formatting. Reply in the same language as the slide text. No bullet points, "
        "no markdown, no headings. Output only the narration."
    )
    user = (
        f"Lesson: {title}\nSlide {page_no} of {total}\n"
        f"Slide content:\n{text[:3000]}"
    )
    try:
        reply = await _ai_request(system, [{"role": "user", "content": user}])
    except Exception as e:
        print(f"Slide narration error: {type(e).__name__}: {e}")
        reply = None
    if not reply:
        reply = text[:500]
    return reply.strip(), detect_lang(reply) if not lang else lang
