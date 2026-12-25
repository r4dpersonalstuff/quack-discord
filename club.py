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
