"""Storage for the club system: fixed club roles per server and saved club images."""
import os
import sqlite3

from market import DB_NAME


def migrate_club_db(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS club_roles (
        guild_id INTEGER NOT NULL,
        role_id INTEGER NOT NULL,
        position INTEGER NOT NULL,
        PRIMARY KEY (guild_id, role_id)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS club_panels (
        guild_id INTEGER NOT NULL,
        channel_id INTEGER NOT NULL,
        message_id INTEGER NOT NULL,
        PRIMARY KEY (channel_id, message_id)
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS club_meta (
        guild_id INTEGER PRIMARY KEY
    )''')


def get_club_roles(guild_id: int) -> list[int]:
    """Return the fixed club role IDs of a server, in saved order."""
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute(
            "SELECT role_id FROM club_roles WHERE guild_id = ? ORDER BY position",
            (guild_id,),
        ).fetchall()
    return [row[0] for row in rows]


def set_club_roles(guild_id: int, role_ids: list[int]):
    """Replace the fixed club role list of a server."""
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute("DELETE FROM club_roles WHERE guild_id = ?", (guild_id,))
        conn.executemany(
            "INSERT INTO club_roles (guild_id, role_id, position) VALUES (?, ?, ?)",
            [(guild_id, role_id, index) for index, role_id in enumerate(role_ids)],
        )


def add_club_panel(guild_id: int, channel_id: int, message_id: int):
    """Remember a posted club panel so its role dropdown can be updated later."""
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO club_panels (guild_id, channel_id, message_id) VALUES (?, ?, ?)",
            (guild_id, channel_id, message_id),
        )


def get_club_panels(guild_id: int) -> list[tuple[int, int]]:
    """Return (channel_id, message_id) of every saved club panel of a server."""
    with sqlite3.connect(DB_NAME) as conn:
        rows = conn.execute(
            "SELECT channel_id, message_id FROM club_panels WHERE guild_id = ? "
            "ORDER BY channel_id, message_id",
            (guild_id,),
        ).fetchall()
    return [(row[0], row[1]) for row in rows]


def remove_club_panel(channel_id: int, message_id: int):
    """Forget a club panel that no longer exists."""
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "DELETE FROM club_panels WHERE channel_id = ? AND message_id = ?",
            (channel_id, message_id),
        )


def is_club_panels_scanned(guild_id: int) -> bool:
    """True after old club panels of a server were searched once in channel history."""
    with sqlite3.connect(DB_NAME) as conn:
        row = conn.execute(
            "SELECT 1 FROM club_meta WHERE guild_id = ?", (guild_id,)
        ).fetchone()
    return row is not None


def mark_club_panels_scanned(guild_id: int):
    with sqlite3.connect(DB_NAME) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO club_meta (guild_id) VALUES (?)", (guild_id,)
        )


def club_image_dir(guild_id: int) -> str:
    """Folder on the bot storage for one server's club images."""
    path = os.path.join(os.path.dirname(os.path.abspath(DB_NAME)), "club_images", str(guild_id))
    os.makedirs(path, exist_ok=True)
    return path


def save_club_image(guild_id: int, data: bytes, filename: str) -> str:
    """Store uploaded image bytes on the bot storage. Return the saved file path."""
    path = os.path.join(club_image_dir(guild_id), os.path.basename(filename))
    with open(path, "wb") as f:
        f.write(data)
    return path
