import os
import sqlite3
from datetime import datetime

from core.database import VideoDatabase
from core.hasher import HASH_VERSION


def norm(path: str) -> str:
    """Paths are stored normalised, so assertions must use the same form."""
    return os.path.normpath(path)


def record(path: str, signature: str, duration_ms: int = 6000) -> dict:
    return {
        "file_path": path,
        "file_hash": signature,
        "metadata": {
            "size": 1024,
            "modified": "2026-01-01T00:00:00",
            "created": "2026-01-01T00:00:00",
            "duration_ms": duration_ms,
            "resolution": "1920x1080",
            "duration": 6.0,
            "file_size_mb": 1.0,
        },
    }


def test_batch_store_and_read(tmp_path):
    db = VideoDatabase(str(tmp_path / "cache.db"))
    db.store_file_hashes(
        [record("C:/v/a.mp4", "v4:1:6000:abc"), record("C:/v/b.mp4", "v4:1:6000:def")]
    )
    cached = db.get_cached_hashes()
    assert set(cached) == {norm("C:/v/a.mp4"), norm("C:/v/b.mp4")}
    assert cached[norm("C:/v/a.mp4")][0] == "v4:1:6000:abc"
    assert cached[norm("C:/v/a.mp4")][3] == HASH_VERSION
    metadata = db.get_metadata_map(["C:/v/a.mp4"])[norm("C:/v/a.mp4")]
    assert metadata["resolution"] == "1920x1080"


def test_thumbnail_survives_rehash(tmp_path):
    db = VideoDatabase(str(tmp_path / "cache.db"))
    db.store_file_hashes([record("C:/v/a.mp4", "v4:1:6000:old")])
    db.store_file_thumbnail("C:/v/a.mp4", "C:/thumbs/a.jpg")

    db.store_file_hashes([record("C:/v/a.mp4", "v4:1:6000:new")])

    with sqlite3.connect(db.db_path) as conn:
        thumbnail = conn.execute(
            "SELECT thumbnail_path FROM files WHERE file_path = ?", (norm("C:/v/a.mp4"),)
        ).fetchone()[0]
    assert thumbnail == "C:/thumbs/a.jpg"


def test_old_hash_version_is_invalidated(tmp_path):
    db = VideoDatabase(str(tmp_path / "cache.db"))
    video = tmp_path / "a.mp4"
    video.write_bytes(b"x")
    entry = record(str(video), "v4:1:6000:abc")
    entry["metadata"]["modified"] = datetime.fromtimestamp(
        video.stat().st_mtime
    ).isoformat()
    entry["metadata"]["size"] = video.stat().st_size
    db.store_file_hashes([entry])
    assert db.get_file_hash(str(video)) == "v4:1:6000:abc"

    with sqlite3.connect(db.db_path) as conn:
        conn.execute("UPDATE files SET hash_version = 0")
        conn.commit()
    assert db.get_file_hash(str(video)) is None


def test_cache_can_be_filtered_by_directory(tmp_path):
    db = VideoDatabase(str(tmp_path / "cache.db"))
    inside = str(tmp_path / "videos_a" / "a.mp4")
    outside = str(tmp_path / "videos_ab" / "b.mp4")
    db.store_file_hashes(
        [record(inside, "v4:1:6000:aaa"), record(outside, "v4:1:6000:bbb")]
    )

    # "videos_a" must not match the sibling "videos_ab".
    assert set(db.get_cached_hashes(str(tmp_path / "videos_a"))) == {inside}
    assert set(db.get_cached_hashes(str(tmp_path))) == {inside, outside}


def test_migration_adds_columns_to_legacy_database(tmp_path):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.execute(
            "CREATE TABLE files (id INTEGER PRIMARY KEY, file_path TEXT UNIQUE, "
            "file_hash TEXT, file_size INTEGER, file_modified TEXT, file_created TEXT, "
            "thumbnail_path TEXT, scan_date TEXT, metadata TEXT)"
        )
        conn.execute("INSERT INTO files (file_path) VALUES ('C:/v/old.mp4')")
        conn.commit()

    db = VideoDatabase(str(path))
    columns = {
        row[1] for row in sqlite3.connect(path).execute("PRAGMA table_info(files)")
    }
    assert {"hash_version", "duration_ms"} <= columns
    assert db.get_cached_hashes() == {}

def test_legacy_mixed_separators_are_migrated_and_found(tmp_path):
    """Old rows wrote 'C:/v\a.mp4'; the directory filter must still find them."""
    folder = tmp_path / "v"
    folder.mkdir()
    db = VideoDatabase(str(tmp_path / "cache.db"))
    # Forward slashes in front, backslash after: exactly what v2/v3 wrote.
    legacy = folder.as_posix() + os.sep + "a.mp4"
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            "INSERT INTO files (file_path, file_hash, file_size, file_modified, "
            "hash_version) VALUES (?, ?, ?, ?, ?)",
            (legacy, "v4:1:6000:abc", 1024, "2026-01-01T00:00:00", HASH_VERSION),
        )
        conn.commit()

    reopened = VideoDatabase(str(tmp_path / "cache.db"))

    assert set(reopened.get_cached_hashes(str(folder))) == {norm(legacy)}
    assert set(reopened.get_cached_hashes()) == {norm(legacy)}


def test_directory_filter_ignores_separator_style(tmp_path):
    """A '/' row inserted after migration must still match a backslash prefix."""
    folder = tmp_path / "v"
    folder.mkdir()
    db = VideoDatabase(str(tmp_path / "cache.db"))
    legacy = folder.as_posix() + "/a.mp4"
    with sqlite3.connect(db.db_path) as conn:
        conn.execute(
            "INSERT INTO files (file_path, file_hash, hash_version) VALUES (?, ?, ?)",
            (legacy, "v4:1:6000:abc", HASH_VERSION),
        )
        conn.commit()

    assert set(db.get_cached_hashes(str(folder))) == {legacy}
