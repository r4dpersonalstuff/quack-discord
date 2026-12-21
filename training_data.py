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


def load_events(path=None) -> list[dict]:
    """Read every valid JSON event from the training log."""
    src = Path(path) if path else DATA_FILE
    events = []
    try:
        if not src.exists():
            return events
        with src.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                if isinstance(obj, dict):
                    events.append(obj)
    except Exception:
        pass
    return events


def collect_examples(require_up: bool = False, limit: int = 200, min_chars: int = 12) -> list[dict]:
    """Build user/bot example pairs from logged conversations, skipping disliked replies.

    Pairs with a 👍 (rating "up") come first. Pairs with no rating are kept only
    when require_up is False. Duplicate user questions keep their best reply.
    """
    events = load_events()
    ratings = {}
    for ev in events:
        if ev.get("type") != "bot_feedback":
            continue
        key = (ev.get("user_id"), ev.get("user_text") or "", ev.get("bot_reply") or "")
        ratings[key] = ev.get("rating")
    candidates = {}
    for ev in events:
        if ev.get("type") != "bot_user":
            continue
        user_text = (ev.get("user_text") or "").strip()
        bot_reply = (ev.get("bot_reply") or "").strip()
        if len(user_text) < 3 or len(bot_reply) < min_chars:
            continue
        rating = ratings.get((ev.get("user_id"), user_text, bot_reply))
        if rating == "down":
            continue
        if require_up and rating != "up":
            continue
        rank = 2 if rating == "up" else 1
        existing = candidates.get(user_text)
        if existing is None or rank > existing[0]:
            candidates[user_text] = (rank, bot_reply)
    ordered = sorted(candidates.items(), key=lambda item: (-item[1][0], item[0].lower()))
    return [{"user": u, "bot": v[1]} for u, v in ordered[:limit]]


def export_examples(out_path, require_up: bool = False, limit: int = 200) -> int:
    """Append new example pairs to out_path, skipping pairs already there. Return how many were added."""
    out = Path(out_path)
    existing = set()
    if out.exists():
        with out.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                existing.add((obj.get("user") or "").strip())
    added = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as f:
        for pair in collect_examples(require_up=require_up, limit=limit):
            if pair["user"] in existing:
                continue
            f.write(json.dumps(pair, ensure_ascii=False) + "\n")
            existing.add(pair["user"])
            added += 1
    return added


def _main(argv=None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Review logged conversations and export style examples.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_review = sub.add_parser("review", help="Show candidate example pairs")
    p_review.add_argument("--limit", type=int, default=10)
    p_review.add_argument("--only-up", action="store_true", help="Keep only replies rated up")
    p_export = sub.add_parser("export", help="Append new pairs to an examples JSONL file")
    p_export.add_argument("--out", default="instructor_examples.jsonl")
    p_export.add_argument("--limit", type=int, default=20)
    p_export.add_argument("--only-up", action="store_true", help="Export only replies rated up")
    args = parser.parse_args(argv)
    if args.cmd == "review":
        pairs = collect_examples(require_up=args.only_up, limit=args.limit)
        if not pairs:
            print("No candidate examples found.")
            return 0
        for i, pair in enumerate(pairs, 1):
            print(f"--- {i} ---")
            print("User:", pair["user"])
            print("Bot:", pair["bot"])
        return 0
    added = export_examples(args.out, require_up=args.only_up, limit=args.limit)
    print(f"Added {added} examples to {args.out}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
