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


def assign_student_ids(guild_id: int, members, years=None) -> None:
    """Beri ID hanya kepada member yang tercantum sebagai siswa diterima."""
    """years: {user_id: angkatan}. Kalau diisi, hanya member itu yang diberi ID."""
    queue = sorted((m for m in members if not m.bot and (years is None or m.id in years)),
                   key=lambda m: (_join_time(m), m.id))
    conn = sqlite3.connect(DB_NAME, timeout=10)
    try:
        conn.execute("BEGIN IMMEDIATE")
        have = {row[0] for row in conn.execute(
            "SELECT user_id FROM student_ids WHERE guild_id = ?", (guild_id,))}
        for member in queue:
            if member.id in have:
                continue
            year = years[member.id] if years else _join_time(member).astimezone(WIB).year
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
    # Student ID hanya untuk siswa yang sudah diterima. Jangan membuat ID
    # sebelum sistem aktif atau untuk seluruh anggota server.
    years = school_years(guild.id)
    if years is None or not years:
        return
    if not guild.chunked:
        await guild.chunk()
    assign_student_ids(guild.id, guild.members, years)


def school_years(guild_id: int):
    """None kalau sistem sekolah belum aktif; kalau aktif, {user_id: angkatan}."""
    with sqlite3.connect(DB_NAME) as conn:
        active = conn.execute(
            "SELECT 1 FROM school_config WHERE guild_id = ? AND activated_at IS NOT NULL",
            (guild_id,)).fetchone()
        if not active:
            return None
        return dict(conn.execute(
            "SELECT user_id, cohort FROM school_students WHERE guild_id = ?", (guild_id,)))


async def get_student_id(member):
    """Student ID member, atau None kalau belum diterima."""
    years = school_years(member.guild.id)
    if years is None or member.id not in years:
        return None
    await sync_student_ids(member.guild)
    years = school_years(member.guild.id)
    if not years or member.id not in years:
        return None
    assign_student_ids(member.guild.id, [member], years)
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT year, seq FROM student_ids WHERE guild_id = ? AND user_id = ?",
            (member.guild.id, member.id)).fetchone()
    return format_student_id(*row) if row else None
