import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    filename TEXT NOT NULL,
    ext TEXT,
    size INTEGER,
    mtime REAL,
    sha256 TEXT,
    phash INTEGER,
    width INTEGER,
    height INTEGER,
    camera_make TEXT,
    camera_model TEXT,
    exif_date TEXT,
    exif_offset TEXT,
    file_date TEXT,
    date_taken TEXT,
    date_offset TEXT,
    date_source TEXT,
    date_precision TEXT DEFAULT 'exact',
    date_from TEXT,
    date_to TEXT,
    lat REAL,
    lon REAL,
    place_city TEXT,
    place_admin TEXT,
    place_country TEXT,
    country_code TEXT,
    is_scan INTEGER DEFAULT 0,
    description TEXT,
    back_note TEXT,
    rejected INTEGER DEFAULT 0,
    blur_score REAL,
    is_corrupt INTEGER DEFAULT 0,
    error TEXT,
    missing INTEGER DEFAULT 0,
    faces_done INTEGER DEFAULT 0,
    clip_done INTEGER DEFAULT 0,
    avg_color TEXT,
    added_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_photos_date ON photos(date_taken);
CREATE INDEX IF NOT EXISTS idx_photos_sha ON photos(sha256);
CREATE INDEX IF NOT EXISTS idx_photos_country ON photos(place_country);

CREATE TABLE IF NOT EXISTS date_edits (
    id INTEGER PRIMARY KEY,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    old_date TEXT, new_date TEXT,
    old_source TEXT, new_source TEXT,
    old_precision TEXT, new_precision TEXT,
    reason TEXT,
    edited_at TEXT
);

CREATE TABLE IF NOT EXISTS keywords (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE
);
CREATE TABLE IF NOT EXISTS photo_keywords (
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    keyword_id INTEGER NOT NULL REFERENCES keywords(id) ON DELETE CASCADE,
    PRIMARY KEY (photo_id, keyword_id)
);

CREATE TABLE IF NOT EXISTS albums (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    query TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS album_photos (
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    PRIMARY KEY (album_id, photo_id)
);

CREATE TABLE IF NOT EXISTS persons (
    id INTEGER PRIMARY KEY,
    name TEXT,
    hidden INTEGER DEFAULT 0,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS faces (
    id INTEGER PRIMARY KEY,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    x REAL, y REAL, w REAL, h REAL,
    score REAL,
    embedding BLOB,
    person_id INTEGER REFERENCES persons(id) ON DELETE SET NULL,
    confirmed INTEGER DEFAULT 0,
    ignored INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_faces_photo ON faces(photo_id);
CREATE INDEX IF NOT EXISTS idx_faces_person ON faces(person_id);

CREATE TABLE IF NOT EXISTS clip_embeddings (
    photo_id INTEGER PRIMARY KEY REFERENCES photos(id) ON DELETE CASCADE,
    vec BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS dup_groups (
    group_id INTEGER NOT NULL,
    photo_id INTEGER NOT NULL REFERENCES photos(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    PRIMARY KEY (group_id, photo_id)
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

_local = threading.local()
_write_lock = threading.RLock()


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def connect(path: Path | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or config.DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def get() -> sqlite3.Connection:
    """Per-thread connection."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        conn = connect()
        _local.conn = conn
    return conn


@contextmanager
def tx():
    """Serialized write transaction on the thread's connection."""
    conn = get()
    with _write_lock:
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def init() -> None:
    config.ensure_dirs()
    conn = get()
    conn.executescript(SCHEMA)
    conn.commit()


def get_setting(key: str, default=None):
    row = get().execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    with tx() as c:
        c.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def backup(keep: int = 10) -> Path:
    """Copy the database into the backup folder using SQLite's online backup API."""
    config.ensure_dirs()
    target = config.BACKUP_DIR / f"library-{datetime.now():%Y%m%d-%H%M%S}.db"
    dst = sqlite3.connect(target)
    with dst:
        get().backup(dst)
    dst.close()
    backups = sorted(config.BACKUP_DIR.glob("library-*.db"))
    for old in backups[:-keep]:
        old.unlink()
    return target
