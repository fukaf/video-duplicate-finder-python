# src/core/paths.py
"""Filesystem anchors that work both from source and from a frozen build.

Running from source, the application root is the folder above ``src/``. Running
from a PyInstaller executable, modules are unpacked into a temporary
``_MEIxxxx`` folder, so ``__file__`` cannot be used: the executable's own
folder is the only stable location. Every runtime artefact (cache database,
thumbnails, quarantine, deletion manifest) is placed there, so the same folder
always holds the same data regardless of the current working directory.
"""

from __future__ import annotations

import os
import sys

DB_FILENAME = "video_duplicates.db"


def _resolve_frozen_root(exe_path: str) -> str:
    """Folder that owns the cache for a packaged build.

    A build placed in ``dist/`` would otherwise start with an empty database
    and re-hash the whole library, so when the executable has no database of
    its own the parent folder is used if it has one.
    """
    exe_dir = os.path.dirname(os.path.abspath(exe_path))
    if not os.path.exists(os.path.join(exe_dir, DB_FILENAME)):
        parent = os.path.dirname(exe_dir)
        if parent and os.path.exists(os.path.join(parent, DB_FILENAME)):
            return parent
    return exe_dir


def _app_root() -> str:
    if getattr(sys, "frozen", False):
        return _resolve_frozen_root(sys.executable)
    return os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )


APP_ROOT = _app_root()
DEFAULT_DB_PATH = os.path.join(APP_ROOT, DB_FILENAME)
THUMBNAIL_DIR = os.path.join(APP_ROOT, "thumbnails")
QUARANTINE_DIR = os.path.join(APP_ROOT, ".quarantine")
