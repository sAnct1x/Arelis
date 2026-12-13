"""SQLite DDL schemas and numbered schema migrations for MemoryStore."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from arelis.memory.store import MemoryStore

# Bump when the on-disk shape changes, and add a _migrate_to_N step. Opening an
# older file without this is what turns a weekend of chat into a hard error.
SCHEMA_VERSION = 13

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    title TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    ordinal INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_session_ordinal
    ON messages(session_id, ordinal);

CREATE TABLE IF NOT EXISTS summaries (
    session_id TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    text TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_facts_status ON facts(status);

CREATE TABLE IF NOT EXISTS embeddings (
    message_id INTEGER PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    dims INTEGER NOT NULL,
    vector BLOB NOT NULL
);
"""

_SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    root_name TEXT NOT NULL,
    rel_path TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL,
    indexed_at TEXT NOT NULL,
    UNIQUE(root_name, rel_path)
);

CREATE TABLE IF NOT EXISTS document_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    content TEXT NOT NULL,
    UNIQUE(document_id, ordinal)
);

CREATE INDEX IF NOT EXISTS idx_document_chunks_document
    ON document_chunks(document_id);

CREATE TABLE IF NOT EXISTS document_embeddings (
    chunk_id INTEGER PRIMARY KEY REFERENCES document_chunks(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    dims INTEGER NOT NULL,
    vector BLOB NOT NULL
);
"""

_SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS mail_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    uid TEXT NOT NULL UNIQUE,
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    date_text TEXT NOT NULL,
    unread INTEGER NOT NULL DEFAULT 0,
    body TEXT NOT NULL,
    indexed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mail_embeddings (
    mail_id INTEGER PRIMARY KEY REFERENCES mail_messages(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    dims INTEGER NOT NULL,
    vector BLOB NOT NULL
);
"""

_SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    status TEXT NOT NULL,
    due TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    source TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
"""

_SCHEMA_V5 = """
CREATE TABLE IF NOT EXISTS preferences (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project TEXT NOT NULL,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_decisions_project ON decisions(project);
"""

_SCHEMA_V7 = """
CREATE TABLE IF NOT EXISTS episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL,
    session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL,
    source TEXT NOT NULL,
    project TEXT
);

CREATE INDEX IF NOT EXISTS idx_episodes_created ON episodes(created_at);
CREATE INDEX IF NOT EXISTS idx_episodes_project ON episodes(project)
    WHERE project IS NOT NULL;
"""

_SCHEMA_V8 = """
CREATE TABLE IF NOT EXISTS goals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    horizon TEXT,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    source TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_goals_status ON goals(status);
CREATE INDEX IF NOT EXISTS idx_goals_kind ON goals(kind);
"""

# v9: optional link from a chore to a durable goal (no progress %).
_SCHEMA_V9 = """
CREATE INDEX IF NOT EXISTS idx_tasks_goal_id ON tasks(goal_id)
    WHERE goal_id IS NOT NULL;
"""

# v11: priority / recurrence / parent_id. Additive — old rows default.
_SCHEMA_V11 = """
CREATE INDEX IF NOT EXISTS idx_tasks_parent_id ON tasks(parent_id)
    WHERE parent_id IS NOT NULL;
"""

_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content,
    note,
    content='messages',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content, note)
    VALUES (new.id, new.content, new.note);
END;

CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content, note)
    VALUES ('delete', old.id, old.content, old.note);
END;

CREATE TRIGGER IF NOT EXISTS messages_fts_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content, note)
    VALUES ('delete', old.id, old.content, old.note);
    INSERT INTO messages_fts(rowid, content, note)
    VALUES (new.id, new.content, new.note);
END;
"""

_DOC_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS document_chunks_fts USING fts5(
    content,
    content='document_chunks',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS document_chunks_fts_ai AFTER INSERT ON document_chunks BEGIN
    INSERT INTO document_chunks_fts(rowid, content)
    VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS document_chunks_fts_ad AFTER DELETE ON document_chunks BEGIN
    INSERT INTO document_chunks_fts(document_chunks_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
END;

CREATE TRIGGER IF NOT EXISTS document_chunks_fts_au AFTER UPDATE ON document_chunks BEGIN
    INSERT INTO document_chunks_fts(document_chunks_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
    INSERT INTO document_chunks_fts(rowid, content)
    VALUES (new.id, new.content);
END;
"""

_MAIL_FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS mail_messages_fts USING fts5(
    subject,
    sender,
    body,
    content='mail_messages',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS mail_messages_fts_ai AFTER INSERT ON mail_messages BEGIN
    INSERT INTO mail_messages_fts(rowid, subject, sender, body)
    VALUES (new.id, new.subject, new.sender, new.body);
END;

CREATE TRIGGER IF NOT EXISTS mail_messages_fts_ad AFTER DELETE ON mail_messages BEGIN
    INSERT INTO mail_messages_fts(mail_messages_fts, rowid, subject, sender, body)
    VALUES ('delete', old.id, old.subject, old.sender, old.body);
END;

CREATE TRIGGER IF NOT EXISTS mail_messages_fts_au AFTER UPDATE ON mail_messages BEGIN
    INSERT INTO mail_messages_fts(mail_messages_fts, rowid, subject, sender, body)
    VALUES ('delete', old.id, old.subject, old.sender, old.body);
    INSERT INTO mail_messages_fts(rowid, subject, sender, body)
    VALUES (new.id, new.subject, new.sender, new.body);
END;
"""


def migrate_to_1(store: MemoryStore) -> None:
    """Initial archive shape: sessions, messages, FTS, facts, embeddings."""
    store._conn.executescript(_SCHEMA_V1)
    if store._fts:
        store._conn.executescript(_FTS_SCHEMA)


def migrate_to_2(store: MemoryStore) -> None:
    """Workspace document chunks for recall beyond chat."""
    store._conn.executescript(_SCHEMA_V2)
    if store._fts:
        store._conn.executescript(_DOC_FTS_SCHEMA)


def migrate_to_3(store: MemoryStore) -> None:
    """Indexed mail peeks for recall (opt-in; never marks messages read)."""
    store._conn.executescript(_SCHEMA_V3)
    if store._fts:
        store._conn.executescript(_MAIL_FTS_SCHEMA)


def migrate_to_4(store: MemoryStore) -> None:
    """Local task list (open/done) for briefing and the tasks tool."""
    store._conn.executescript(_SCHEMA_V4)


def migrate_to_5(store: MemoryStore) -> None:
    """Typed memory v1: key/value preferences and project-scoped decisions."""
    store._conn.executescript(_SCHEMA_V5)


def migrate_to_6(store: MemoryStore) -> None:
    """Optional fact keys so a new active fact can supersede siblings."""
    store._conn.execute("ALTER TABLE facts ADD COLUMN key TEXT")
    store._conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_facts_key ON facts(key) "
        "WHERE key IS NOT NULL"
    )


def migrate_to_7(store: MemoryStore) -> None:
    """Typed memory episodes: short confirmed summaries of a moment."""
    store._conn.executescript(_SCHEMA_V7)


def migrate_to_8(store: MemoryStore) -> None:
    """Goals and commitments (durable outcomes beyond checkable tasks)."""
    store._conn.executescript(_SCHEMA_V8)


def migrate_to_9(store: MemoryStore) -> None:
    """Optional tasks.goal_id → goals.id (SET NULL on goal delete)."""
    # Synthetic older-archive tests may skip v4; ensure tasks exists first.
    store._conn.executescript(_SCHEMA_V4)
    cols = {
        str(row[1])
        for row in store._conn.execute("PRAGMA table_info(tasks)").fetchall()
    }
    if "goal_id" not in cols:
        store._conn.execute(
            "ALTER TABLE tasks ADD COLUMN goal_id INTEGER "
            "REFERENCES goals(id) ON DELETE SET NULL"
        )
    store._conn.executescript(_SCHEMA_V9)


def migrate_to_10(store: MemoryStore) -> None:
    """Which room a conversation belongs to. Empty string means general.

    A nullable column would make "general" and "unknown" the same value, and
    every existing archive is general by definition, it predates rooms.
    """
    cols = {
        str(row[1])
        for row in store._conn.execute("PRAGMA table_info(sessions)").fetchall()
    }
    if "room_id" not in cols:
        store._conn.execute(
            "ALTER TABLE sessions ADD COLUMN room_id TEXT NOT NULL DEFAULT ''"
        )
    store._conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_sessions_room ON sessions(room_id)"
    )


def migrate_to_11(store: MemoryStore) -> None:
    """Task/goal priority, named task recurrence, and task parent_id.

    Old archives have none of these. Defaults: priority=normal, the
    rest NULL. parent_id is another task, not a second goal link
    goal_id stays the durable-outcome pointer.
    """
    store._conn.executescript(_SCHEMA_V4)
    store._conn.executescript(_SCHEMA_V8)
    task_cols = {
        str(row[1])
        for row in store._conn.execute("PRAGMA table_info(tasks)").fetchall()
    }
    if "priority" not in task_cols:
        store._conn.execute(
            "ALTER TABLE tasks ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'"
        )
    if "recurrence" not in task_cols:
        store._conn.execute("ALTER TABLE tasks ADD COLUMN recurrence TEXT")
    if "parent_id" not in task_cols:
        store._conn.execute(
            "ALTER TABLE tasks ADD COLUMN parent_id INTEGER "
            "REFERENCES tasks(id) ON DELETE SET NULL"
        )
    goal_cols = {
        str(row[1])
        for row in store._conn.execute("PRAGMA table_info(goals)").fetchall()
    }
    if "priority" not in goal_cols:
        store._conn.execute(
            "ALTER TABLE goals ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'"
        )
    store._conn.executescript(_SCHEMA_V11)


def migrate_to_12(store: MemoryStore) -> None:
    """Remember which conversations are pinned.

    Older profiles have no such column. Adding it with a default of 0
    leaves every existing chat in place, and none of them start pinned.
    """
    cols = {
        str(row[1])
        for row in store._conn.execute("PRAGMA table_info(sessions)").fetchall()
    }
    if "pinned" not in cols:
        store._conn.execute(
            "ALTER TABLE sessions ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0"
        )


def migrate_to_13(store: MemoryStore) -> None:
    """Deduplicate live facts and keep proposed ones as durable memory.

    Older archives only matched exact text, so near-duplicates piled up as
    new rows. Pending proposals also sat unseen until a History click, then
    aged out. This pass merges live near-duplicates into one dated row and
    promotes leftover pending facts to active so they are not lost.
    """
    from arelis.memory import store_facts

    store_facts.dedupe_and_promote_existing(store)
