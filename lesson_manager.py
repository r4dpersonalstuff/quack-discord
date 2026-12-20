"""Lesson session state helpers for RDS weekly classes.

Thin wrapper around instructor lesson state; adds attendance tracking.
"""
import time
import sqlite3

from market import DB_NAME

_ATTENDANCE_READY = False


def _ensure_attendance():
    global _ATTENDANCE_READY
    if _ATTENDANCE_READY:
        return
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS rds_attendance (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                joined_at REAL NOT NULL
            )"""
        )
        conn.commit()
    _ATTENDANCE_READY = True


def record_attendance(guild_id: int, channel_id: int, user_id: int):
    _ensure_attendance()
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT INTO rds_attendance (guild_id, channel_id, user_id, joined_at) VALUES (?,?,?,?)",
            (guild_id, channel_id, user_id, time.time()),
        )
        conn.commit()


def attendance_count(guild_id: int, channel_id: int) -> int:
    _ensure_attendance()
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT COUNT(DISTINCT user_id) FROM rds_attendance WHERE guild_id=? AND channel_id=?",
            (guild_id, channel_id),
        ).fetchone()
    return row[0] if row else 0
