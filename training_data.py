import os
import json
import time
import hashlib
from pathlib import Path

DATA_DIR = Path("data")
DATA_FILE = DATA_DIR / "training.jsonl"


def _enabled() -> bool:
    return os.getenv("TRAINING_DATA_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")


def _log_all() -> bool:
    return os.getenv("TRAINING_DATA_ALL", "0").strip().lower() in ("1", "true", "yes", "on")


def _hash_id(value: int | None) -> str | None:
    if value is None:
        return None
    return hashlib.sha256(str(value).encode()).hexdigest()[:16]


def record_event(event: dict) -> None:
    """Append one JSON object per line to data/training.jsonl."""
    if not _enabled():
        return
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        event = {"ts": time.time(), **event}
        with DATA_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception:
        pass


def record_bot_conversation(user_id: int, user_text: str, bot_reply: str,
                           guild_id: int | None = None, channel_id: int | None = None) -> None:
    record_event({
        "type": "bot_user",
        "user_id": _hash_id(user_id),
        "user_text": user_text,
        "bot_reply": bot_reply,
        "guild_id": _hash_id(guild_id),
        "channel_id": _hash_id(channel_id),
    })


def record_bot_feedback(user_id: int, user_text: str, bot_reply: str, rating: str,
                        guild_id: int | None = None, channel_id: int | None = None) -> None:
    record_event({
        "type": "bot_feedback",
        "user_id": _hash_id(user_id),
        "user_text": user_text,
        "bot_reply": bot_reply,
        "rating": rating,
        "guild_id": _hash_id(guild_id),
        "channel_id": _hash_id(channel_id),
    })


def record_user_message(author_id: int, content: str,
                        guild_id: int | None = None, channel_id: int | None = None) -> None:
    if not _log_all():
        return
    record_event({
        "type": "user_message",
        "author_id": _hash_id(author_id),
        "content": content,
        "guild_id": _hash_id(guild_id),
        "channel_id": _hash_id(channel_id),
    })
