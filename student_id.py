"""Student ID RoSchool: RS-<tahun join>-<001..099><A, B, C, ...>.

Nomor diberikan berurutan per server dan per tahun join, disimpan permanen di
database, dan tidak pernah dipakai ulang (member yang keluar lalu masuk lagi
tetap memakai ID lamanya).
"""
import sqlite3
from datetime import datetime, timedelta, timezone

from market import DB_NAME

NUMBERS_PER_LETTER = 99
WIB = timezone(timedelta(hours=7))  # pergantian tahun mengikuti waktu Indonesia


def migrate_student_id_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS student_ids (
        guild_id INTEGER NOT NULL,
        user_id INTEGER NOT NULL,
        year INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id),
        UNIQUE (guild_id, year, seq)
    )''')


def format_student_id(year: int, seq: int) -> str:
    """seq 1 -> 001A, 99 -> 099A, 100 -> 001B. Setelah Z lanjut AA, AB, ..."""
    block, number = divmod(seq - 1, NUMBERS_PER_LETTER)
    letters = ""
    block += 1
    while block:
        block, rest = divmod(block - 1, 26)
        letters = chr(ord("A") + rest) + letters
    return f"RS-{year}-{number + 1:03d}{letters}"


def _join_time(member):
    return member.joined_at or datetime.now(timezone.utc)


def assign_student_ids(guild_id: int, members) -> None:
    """Beri ID ke semua member (non-bot) yang belum punya, urut waktu join."""
    queue = sorted((m for m in members if not m.bot), key=lambda m: (_join_time(m), m.id))
    conn = sqlite3.connect(DB_NAME, timeout=10)
    try:
        conn.execute("BEGIN IMMEDIATE")
        have = {row[0] for row in conn.execute(
            "SELECT user_id FROM student_ids WHERE guild_id = ?", (guild_id,))}
        for member in queue:
            if member.id in have:
                continue
            year = _join_time(member).astimezone(WIB).year
            seq = conn.execute(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM student_ids WHERE guild_id = ? AND year = ?",
                (guild_id, year)).fetchone()[0]
            conn.execute("INSERT INTO student_ids VALUES (?, ?, ?, ?)",
                         (guild_id, member.id, year, seq))
            have.add(member.id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


async def sync_student_ids(guild) -> None:
    # Daftar member harus lengkap dulu, kalau tidak urutannya bisa salah.
    if not guild.chunked:
        await guild.chunk()
    assign_student_ids(guild.id, guild.members)


async def get_student_id(member) -> str:
    await sync_student_ids(member.guild)
    assign_student_ids(member.guild.id, [member])  # jaga-jaga kalau belum ada di cache
    with sqlite3.connect(DB_NAME) as conn:
        year, seq = conn.execute(
            "SELECT year, seq FROM student_ids WHERE guild_id = ? AND user_id = ?",
            (member.guild.id, member.id)).fetchone()
    return format_student_id(year, seq)
