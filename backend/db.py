"""Local SQLite store: user accounts (both email/password and Microsoft SSO
identities, unified into one table) plus which user uploaded which sales
report file - the basis for role-based access control. See
ACCESS-CONTROL.md for the hierarchy model this supports.
"""

import sqlite3
from contextlib import contextmanager
from pathlib import Path

from src.paths import DATA_ROOT

DB_PATH = DATA_ROOT / "db" / "users.db"

ROLES = {"manager", "senior_executive", "executive"}


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _connect() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                password_hash TEXT,
                role TEXT,
                reports_to_id INTEGER REFERENCES users(id),
                is_admin INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS file_uploads (
                filename TEXT PRIMARY KEY,
                uploaded_by_id INTEGER REFERENCES users(id),
                uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS file_metadata (
                filename TEXT PRIMARY KEY,
                description TEXT,
                period TEXT,
                category TEXT,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                title TEXT NOT NULL DEFAULT 'New chat',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id INTEGER NOT NULL REFERENCES conversations(id),
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        # Upgrade path for a users.db created before is_admin existed -
        # CREATE TABLE IF NOT EXISTS won't add it to an already-existing
        # table. Harmless to re-run - the second+ call always hits the
        # "duplicate column" branch and is ignored.
        try:
            conn.execute("ALTER TABLE users ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        except sqlite3.OperationalError:
            pass


@contextmanager
def _connect(db_path: Path = None):
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


# --- users -------------------------------------------------------------


def get_user_by_email(email: str) -> sqlite3.Row | None:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM users WHERE email = ?", (email.lower(),)
        ).fetchone()


def get_user_by_id(user_id: int) -> sqlite3.Row | None:
    with _connect() as conn:
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def create_user(
    email: str,
    name: str,
    password_hash: str | None,
    role: str | None = None,
    reports_to_id: int | None = None,
) -> sqlite3.Row:
    with _connect() as conn:
        conn.execute(
            """INSERT INTO users (email, name, password_hash, role, reports_to_id)
               VALUES (?, ?, ?, ?, ?)""",
            (email.lower(), name, password_hash, role, reports_to_id),
        )
        return conn.execute(
            "SELECT * FROM users WHERE email = ?", (email.lower(),)
        ).fetchone()


def upsert_sso_profile(
    email: str, name: str, role: str, reports_to_id: int | None
) -> sqlite3.Row:
    """Create-or-update a user by email with a role/reporting-line already
    known (no password) - used by scripts/bulk_import_users.py, the
    explicit-CSV bulk-import path (distinct from backend/admin.py's
    Graph-chain-derived upsert_profile below). Re-running the import
    safely converges (updates name/role/reports_to_id in place) rather
    than duplicating. Never touches password_hash, so an existing
    email/password account sharing this email keeps its password either
    way."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO users (email, name, role, reports_to_id)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(email) DO UPDATE SET
                 name = excluded.name,
                 role = excluded.role,
                 reports_to_id = excluded.reports_to_id""",
            (email.lower(), name, role, reports_to_id),
        )
        return conn.execute(
            "SELECT * FROM users WHERE email = ?", (email.lower(),)
        ).fetchone()


def upsert_profile(email: str, name: str, reports_to_id: int | None) -> sqlite3.Row:
    """Create-or-update a user by email with no role and no password -
    used by backend/admin.py and scripts/make_admin.py, where the
    reporting line is auto-derived from the real M365 manager chain
    rather than self-declared or CSV-supplied. Deliberately never touches
    is_admin on conflict (only gets its column default of 0 on INSERT) -
    an auto-created ancestor profile, or a re-run of an existing one,
    must never silently strip admin rights from someone who already has
    them; the only way to grant/revoke is set_admin() below."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO users (email, name, reports_to_id)
               VALUES (?, ?, ?)
               ON CONFLICT(email) DO UPDATE SET
                 name = excluded.name,
                 reports_to_id = excluded.reports_to_id""",
            (email.lower(), name, reports_to_id),
        )
        return conn.execute(
            "SELECT * FROM users WHERE email = ?", (email.lower(),)
        ).fetchone()


def set_admin(email: str, is_admin: bool) -> sqlite3.Row:
    with _connect() as conn:
        conn.execute(
            "UPDATE users SET is_admin = ? WHERE email = ?",
            (1 if is_admin else 0, email.lower()),
        )
        return conn.execute(
            "SELECT * FROM users WHERE email = ?", (email.lower(),)
        ).fetchone()


def list_all_profiles() -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute(
            "SELECT id, name, email, reports_to_id, is_admin FROM users ORDER BY name"
        ).fetchall()


def update_profile(user_id: int, name: str, reports_to_id: int | None) -> sqlite3.Row:
    """Admin edit of an existing profile - backend/admin.py's PATCH
    endpoint. Unlike upsert_profile, this never creates a row (the id must
    already exist) and never touches is_admin - that's set_admin's job
    alone, kept separate so an unrelated edit can never accidentally grant
    or strip admin rights."""
    with _connect() as conn:
        conn.execute(
            "UPDATE users SET name = ?, reports_to_id = ? WHERE id = ?",
            (name, reports_to_id, user_id),
        )
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def delete_profile(user_id: int):
    """Removes the account/access only - never touches
    data/employees/<name>/ or anything in it (see ACCESS-CONTROL.md and
    backend/admin.py's DELETE /admin/profiles/{id}). Any of the deleted
    user's own reports become orphans, which is safe by construction -
    see get_accessible_user_ids's docstring in backend/access_control.py."""
    with _connect() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


def count_admins() -> int:
    with _connect() as conn:
        return conn.execute("SELECT COUNT(*) c FROM users WHERE is_admin = 1").fetchone()["c"]


def set_role(user_id: int, role: str, reports_to_id: int | None) -> sqlite3.Row:
    with _connect() as conn:
        conn.execute(
            "UPDATE users SET role = ?, reports_to_id = ? WHERE id = ?",
            (role, reports_to_id, user_id),
        )
        return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def list_direct_reports(user_ids: list[int]) -> list[int]:
    """IDs of every user whose reports_to_id is one of user_ids."""
    if not user_ids:
        return []
    with _connect() as conn:
        placeholders = ",".join("?" for _ in user_ids)
        rows = conn.execute(
            f"SELECT id FROM users WHERE reports_to_id IN ({placeholders})",
            user_ids,
        ).fetchall()
        return [r["id"] for r in rows]


# --- file uploads (RBAC data-ownership basis) ---------------------------


def record_file_upload(filename: str, uploaded_by_id: int):
    """Upsert - re-uploading/replacing a file re-attributes it to whoever
    just uploaded it."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO file_uploads (filename, uploaded_by_id)
               VALUES (?, ?)
               ON CONFLICT(filename) DO UPDATE SET
                 uploaded_by_id = excluded.uploaded_by_id,
                 uploaded_at = CURRENT_TIMESTAMP""",
            (filename, uploaded_by_id),
        )


def get_uploader_id(filename: str) -> int | None:
    with _connect() as conn:
        row = conn.execute(
            "SELECT uploaded_by_id FROM file_uploads WHERE filename = ?", (filename,)
        ).fetchone()
        return row["uploaded_by_id"] if row else None


def list_file_uploads() -> dict[str, int | None]:
    """filename -> uploaded_by_id (None if the file predates upload
    attribution and was never re-uploaded since)."""
    with _connect() as conn:
        rows = conn.execute("SELECT filename, uploaded_by_id FROM file_uploads").fetchall()
        return {r["filename"]: r["uploaded_by_id"] for r in rows}


# --- file metadata (optional, user-supplied at upload) ------------------


def set_file_metadata(
    filename: str, description: str | None, period: str | None, category: str | None
):
    """Upsert - called once at upload time. All three fields are optional;
    src/generic_index.py folds whichever ones are present into the actual
    chunk text the LLM retrieves from, so a user can correct what
    automatic detection gets wrong (period) or add context no column name
    could ever carry (description, category)."""
    with _connect() as conn:
        conn.execute(
            """INSERT INTO file_metadata (filename, description, period, category)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(filename) DO UPDATE SET
                 description = excluded.description,
                 period = excluded.period,
                 category = excluded.category,
                 updated_at = CURRENT_TIMESTAMP""",
            (filename, description, period, category),
        )


def get_file_metadata(filename: str) -> sqlite3.Row | None:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM file_metadata WHERE filename = ?", (filename,)
        ).fetchone()


def get_all_file_metadata() -> dict[str, sqlite3.Row]:
    """filename -> its metadata row - used by src/generic_index.py to look
    up every accessible file's metadata in one query rather than one round
    trip per file."""
    with _connect() as conn:
        rows = conn.execute("SELECT * FROM file_metadata").fetchall()
        return {r["filename"]: r for r in rows}


def delete_file_metadata(filename: str):
    with _connect() as conn:
        conn.execute("DELETE FROM file_metadata WHERE filename = ?", (filename,))


# --- chat history (per-user, multiple named conversations) -------------


def create_conversation(user_id: int, title: str = "New chat") -> sqlite3.Row:
    with _connect() as conn:
        cur = conn.execute(
            "INSERT INTO conversations (user_id, title) VALUES (?, ?)",
            (user_id, title),
        )
        return conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (cur.lastrowid,)
        ).fetchone()


def list_conversations(user_id: int) -> list[sqlite3.Row]:
    """Own conversations only - the caller passes their own id, never
    another user's, so this is the actual enforcement point, not just
    something the UI happens to hide."""
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM conversations WHERE user_id = ? ORDER BY updated_at DESC",
            (user_id,),
        ).fetchall()


def get_conversation(conversation_id: int) -> sqlite3.Row | None:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()


def rename_conversation(conversation_id: int, title: str) -> sqlite3.Row:
    with _connect() as conn:
        conn.execute(
            "UPDATE conversations SET title = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (title, conversation_id),
        )
        return conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()


def delete_conversation(conversation_id: int):
    with _connect() as conn:
        conn.execute("DELETE FROM chat_messages WHERE conversation_id = ?", (conversation_id,))
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))


def add_message(conversation_id: int, role: str, content: str):
    with _connect() as conn:
        conn.execute(
            "INSERT INTO chat_messages (conversation_id, role, content) VALUES (?, ?, ?)",
            (conversation_id, role, content),
        )
        conn.execute(
            "UPDATE conversations SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (conversation_id,),
        )


def get_messages(conversation_id: int) -> list[sqlite3.Row]:
    with _connect() as conn:
        return conn.execute(
            "SELECT * FROM chat_messages WHERE conversation_id = ? ORDER BY id ASC",
            (conversation_id,),
        ).fetchall()
