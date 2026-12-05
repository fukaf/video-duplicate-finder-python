# src/core/database.py
"""SQLite cache for video signatures and metadata."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

from .hasher import HASH_VERSION
from .paths import APP_ROOT, DEFAULT_DB_PATH, THUMBNAIL_DIR

__all__ = ["VideoDatabase", "DEFAULT_DB_PATH", "APP_ROOT"]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_path TEXT NOT NULL UNIQUE,
    file_hash TEXT,
    file_size INTEGER,
    file_modified TEXT,
    file_created TEXT,
    thumbnail_path TEXT,
    scan_date TEXT,
    metadata TEXT,
    hash_version INTEGER,
    duration_ms INTEGER
)
"""

_UPSERT = """
INSERT INTO files (
    file_path, file_hash, file_size, file_modified, file_created,
    scan_date, metadata, hash_version, duration_ms
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(file_path) DO UPDATE SET
    file_hash = excluded.file_hash,
    file_size = excluded.file_size,
    file_modified = excluded.file_modified,
    file_created = excluded.file_created,
    scan_date = excluded.scan_date,
    metadata = excluded.metadata,
    hash_version = excluded.hash_version,
    duration_ms = excluded.duration_ms
"""


class VideoDatabase:
    """Persistent hash cache; one connection per operation, WAL enabled."""

    def __init__(self, db_path: Optional[str] = None):
        # Anchored to the project, not the current working directory.
        self.db_path = db_path or DEFAULT_DB_PATH
        self._init_database()

    # ------------------------------------------------------------------
    # Schema
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_database(self) -> None:
        with self._connect() as conn:
            conn.execute(_SCHEMA)
            self._migrate(conn)
            conn.execute("CREATE INDEX IF NOT EXISTS idx_file_hash ON files(file_hash)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_duration_ms ON files(duration_ms)"
            )
            conn.commit()

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Add columns introduced after the first release."""
        existing = {row[1] for row in conn.execute("PRAGMA table_info(files)")}
        if "hash_version" not in existing:
            conn.execute("ALTER TABLE files ADD COLUMN hash_version INTEGER")
        if "duration_ms" not in existing:
            conn.execute("ALTER TABLE files ADD COLUMN duration_ms INTEGER")
        # Old rows have no version; marking them v0 forces a re-hash.
        conn.execute("UPDATE files SET hash_version = 0 WHERE hash_version IS NULL")
        # This table was written once and never read; groups are recomputed
        # from signatures on every comparison.
        conn.execute("DROP TABLE IF EXISTS duplicate_groups")
        VideoDatabase._normalise_paths(conn)

    @staticmethod
    def _normalise_paths(conn: sqlite3.Connection) -> None:
        """Rewrite ``F:/a/b`` to ``F:\\a\\b`` and merge the resulting duplicates.

        Earlier releases joined path fragments with ``/`` while the scanner
        stores ``os.path.normpath`` output, so the same file could sit in the
        table twice. A second row is harmless for lookups by exact path, but
        it makes the directory prefix filter miss the ``/`` variant, which
        silently disabled the cache and re-hashed every file on every scan.
        """
        if os.sep == "/":
            return
        dirty = conn.execute(
            "SELECT COUNT(*) FROM files WHERE instr(file_path, '/') > 0"
        ).fetchone()[0]
        if not dirty:
            return

        groups: Dict[str, List[Tuple[int, str, int, int]]] = {}
        for row in conn.execute(
            "SELECT id, file_path, hash_version, thumbnail_path FROM files"
        ):
            row_id, path, version, thumbnail = row
            if not path:
                continue
            key = os.path.normpath(path)
            groups.setdefault(key, []).append(
                (row_id, path, int(version or 0), 1 if thumbnail else 0)
            )

        deletes: List[Tuple[int]] = []
        updates: List[Tuple[str, int]] = []
        for key, members in groups.items():
            # Keep the row that is most useful: newest signature version, then
            # one that still has a thumbnail, then the most recent insert.
            members.sort(key=lambda item: (item[2], item[3], item[0]), reverse=True)
            keep_id, keep_path = members[0][0], members[0][1]
            deletes.extend((item[0],) for item in members[1:])
            if keep_path != key:
                updates.append((key, keep_id))

        if deletes:
            conn.executemany("DELETE FROM files WHERE id = ?", deletes)
        if updates:
            conn.executemany("UPDATE files SET file_path = ? WHERE id = ?", updates)

    # ------------------------------------------------------------------
    # Writes
    # ------------------------------------------------------------------
    def store_file_hashes(self, records: Iterable[Dict]) -> int:
        """Upsert many rows in one transaction; preserves thumbnail_path."""
        rows = []
        now = datetime.now().isoformat()
        for record in records:
            metadata = record.get("metadata") or {}
            rows.append(
                (
                    os.path.normpath(record["file_path"]),
                    record["file_hash"],
                    metadata.get("size", record.get("size", 0)),
                    metadata.get("modified", record.get("modified", "")),
                    metadata.get("created", record.get("created", "")),
                    now,
                    json.dumps(metadata),
                    HASH_VERSION,
                    int(metadata.get("duration_ms", 0) or 0),
                )
            )
        if not rows:
            return 0
        with self._connect() as conn:
            conn.executemany(_UPSERT, rows)
            conn.commit()
        return len(rows)

    def store_file_hash(self, file_path: str, file_hash: str, file_info: Dict) -> None:
        """Single-row convenience wrapper."""
        self.store_file_hashes(
            [{"file_path": file_path, "file_hash": file_hash, "metadata": file_info}]
        )

    def store_file_thumbnail(self, file_path: str, thumbnail_path: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE files SET thumbnail_path = ? WHERE file_path = ?",
                (thumbnail_path, os.path.normpath(file_path)),
            )
            conn.commit()

    # ------------------------------------------------------------------
    # Reads
    # ------------------------------------------------------------------
    def get_cached_hashes(
        self, directory: Optional[str] = None, hash_version: Optional[int] = None
    ) -> Dict[str, Tuple[str, str, int, int]]:
        """One query returning ``path -> (hash, modified, size, version)``.

        ``directory`` restricts the load to one subtree so scanning a small
        folder does not pull a 186k-row cache into memory. ``hash_version``
        filters in SQL, which keeps the library-wide merge cheap even when the
        cache still holds thousands of legacy signatures.
        """
        query = (
            "SELECT file_path, file_hash, file_modified, file_size, hash_version "
            "FROM files WHERE file_hash IS NOT NULL"
        )
        params: List = []
        if hash_version is not None:
            query += " AND hash_version = ?"
            params.append(int(hash_version))
        if directory:
            prefix = os.path.normpath(os.path.abspath(directory)).rstrip(os.sep) + os.sep
            escaped = (
                prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_")
            )
            # Rows written by older releases may still contain '/', so compare
            # on a normalised copy of the column instead of the raw value.
            column = (
                f"replace(file_path, '/', '{os.sep}')" if os.sep != "/" else "file_path"
            )
            query += f" AND {column} LIKE ? ESCAPE '!'"
            params.append(escaped + "%")

        with self._connect() as conn:
            rows = conn.execute(query, params).fetchall()
        return {
            path: (file_hash, modified or "", int(size or 0), int(version or 0))
            for path, file_hash, modified, size, version in rows
        }

    def get_file_hash(self, file_path: str) -> Optional[str]:
        """Cached hash for an unchanged file on the current hash version."""
        if not os.path.exists(file_path):
            return None
        try:
            stat = os.stat(file_path)
        except OSError:
            return None
        modified = datetime.fromtimestamp(stat.st_mtime).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT file_hash, file_modified, file_size, hash_version "
                "FROM files WHERE file_path = ?",
                (os.path.normpath(file_path),),
            ).fetchone()
        if not row:
            return None
        file_hash, stored_modified, stored_size, version = row
        if (
            stored_modified == modified
            and int(stored_size or 0) == stat.st_size
            and int(version or 0) == HASH_VERSION
        ):
            return file_hash
        return None

    def get_file_thumbnail(self, file_path: str) -> Optional[str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT thumbnail_path FROM files WHERE file_path = ?",
                (os.path.normpath(file_path),),
            ).fetchone()
        if not row or not row[0]:
            return None
        if os.path.exists(row[0]):
            return row[0]
        self.store_file_thumbnail(file_path, "")
        return None

    def get_metadata_map(self, file_paths: Iterable[str]) -> Dict[str, Dict]:
        """Metadata for the given paths, in chunks small enough for SQLite.

        Rows written by older versions carry no size in their JSON blob, so the
        ``file_size`` column is merged in as a fallback. Without it the quality
        score is 0 for every file and "keep the best copy" picks arbitrarily.
        """
        paths = list(dict.fromkeys(os.path.normpath(p) for p in file_paths))
        result: Dict[str, Dict] = {}
        with self._connect() as conn:
            for start in range(0, len(paths), 800):
                chunk = paths[start : start + 800]
                placeholders = ",".join("?" * len(chunk))
                rows = conn.execute(
                    f"SELECT file_path, metadata, file_size FROM files "
                    f"WHERE file_path IN ({placeholders})",
                    chunk,
                ).fetchall()
                for path, raw, file_size in rows:
                    try:
                        data = json.loads(raw) if raw else {}
                    except (TypeError, ValueError):
                        data = {}
                    if not isinstance(data, dict):
                        data = {}
                    if file_size and not (data.get("size") or data.get("file_size")):
                        data["size"] = int(file_size)
                        data["file_size"] = int(file_size)
                    result[path] = data
        return result

    def get_all_files(self) -> List[Dict]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT file_path, file_hash, file_size, file_modified,
                       thumbnail_path, scan_date, metadata, duration_ms
                FROM files ORDER BY file_path
                """
            ).fetchall()

        files = []
        for row in rows:
            try:
                metadata = json.loads(row[6]) if row[6] else {}
            except (TypeError, ValueError):
                metadata = {}
            files.append(
                {
                    "file_path": row[0],
                    "file_hash": row[1],
                    "file_size": row[2],
                    "file_modified": row[3],
                    "thumbnail_path": row[4],
                    "scan_date": row[5],
                    "metadata": metadata,
                    "duration_ms": row[7],
                }
            )
        return files

    def get_files_count(self) -> int:
        with self._connect() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])

    # ------------------------------------------------------------------
    # Maintenance
    # ------------------------------------------------------------------
    def clear_all(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM files")
            conn.commit()

    def remove_file(self, file_path: str) -> None:
        """Drop a row and its cached thumbnail (never touches the video)."""
        thumbnail_path = self.get_file_thumbnail(file_path)
        with self._connect() as conn:
            conn.execute("DELETE FROM files WHERE file_path = ?", (file_path,))
            conn.commit()
        if thumbnail_path and os.path.exists(thumbnail_path):
            try:
                os.remove(thumbnail_path)
            except OSError:
                pass

    # Backwards-compatible private alias used by the GUI.
    _remove_file = remove_file

    def cleanup_missing_files(self) -> Tuple[int, int]:
        """Remove rows for deleted files and orphaned thumbnails."""
        files = self.get_all_files()
        missing = [f["file_path"] for f in files if not os.path.exists(f["file_path"])]
        valid_thumbnails = [
            f["thumbnail_path"]
            for f in files
            if f["thumbnail_path"] and os.path.exists(f["thumbnail_path"])
        ]

        if missing:
            with self._connect() as conn:
                conn.executemany(
                    "DELETE FROM files WHERE file_path = ?",
                    [(path,) for path in missing],
                )
                conn.commit()

        orphaned = self._cleanup_orphaned_thumbnails(valid_thumbnails)
        return len(missing), orphaned

    @staticmethod
    def _thumbnail_dir() -> str:
        return THUMBNAIL_DIR

    def _cleanup_orphaned_thumbnails(self, valid_thumbnails: Iterable[str]) -> int:
        thumbnail_dir = self._thumbnail_dir()
        if not os.path.isdir(thumbnail_dir):
            return 0

        keep = {os.path.basename(path) for path in valid_thumbnails if path}
        removed = 0
        for filename in os.listdir(thumbnail_dir):
            if not filename.endswith(".jpg") or filename in keep:
                continue
            try:
                os.remove(os.path.join(thumbnail_dir, filename))
                removed += 1
            except OSError:
                pass
        return removed
