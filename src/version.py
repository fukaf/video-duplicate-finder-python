# src/version.py
"""Single source of truth for the application version.

``HASH_VERSION`` in :mod:`core.hasher` is a different thing: it versions the
signature format so old caches can be invalidated. This module versions the
application, and must match the git tag (``v1.0.0``) and ``version_info.txt``.
"""

APP_NAME = "Video Duplicate Finder"
__version__ = "1.0.0"
