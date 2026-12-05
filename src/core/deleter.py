# src/core/deleter.py
"""Recoverable file deletion.

The GUI used to call ``os.remove`` directly, which is permanent and has no
record of what was removed. Every deletion now goes through
:class:`SafeDeleter`:

1. Windows Recycle Bin (``SHFileOperationW`` with ``FOF_ALLOWUNDO``);
2. ``send2trash`` when available on other platforms;
3. otherwise a local quarantine folder plus a CSV manifest.

The manifest is append-only, so a batch can be reviewed or restored later.
"""

from __future__ import annotations

import csv
import ctypes

import shutil
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable, List, Optional

from .paths import QUARANTINE_DIR

_MANIFEST_HEADER = ["timestamp", "original_path", "size_bytes", "method", "destination"]

if sys.platform == "win32":
    from ctypes import wintypes

    class _SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ("hwnd", wintypes.HWND),
            ("wFunc", wintypes.UINT),
            ("pFrom", wintypes.LPCWSTR),
            ("pTo", wintypes.LPCWSTR),
            ("fFlags", ctypes.c_uint16),
            ("fAnyOperationsAborted", wintypes.BOOL),
            ("hNameMappings", ctypes.c_void_p),
            ("lpszProgressTitle", wintypes.LPCWSTR),
        ]

    _FO_DELETE = 3
    _FOF_ALLOWUNDO = 0x0040
    _FOF_NOCONFIRMATION = 0x0010
    _FOF_SILENT = 0x0004
    _FOF_NOERRORUI = 0x0400


@dataclass
class DeleteReport:
    deleted: List[str] = field(default_factory=list)
    failed: List[tuple] = field(default_factory=list)
    freed_bytes: int = 0
    method: str = ""

    @property
    def count(self) -> int:
        return len(self.deleted)


class SafeDeleter:
    """Delete files through the Recycle Bin, falling back to quarantine."""

    def __init__(self, app_dir: Optional[str] = None):
        self.quarantine_dir = (
            Path(app_dir) / ".quarantine" if app_dir else Path(QUARANTINE_DIR)
        )
        self.manifest_path = self.quarantine_dir / "manifest.csv"

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def delete(self, file_path: str) -> DeleteReport:
        return self.delete_many([file_path])

    def delete_many(self, file_paths: Iterable[str]) -> DeleteReport:
        report = DeleteReport()
        for file_path in file_paths:
            path = Path(file_path)
            if not path.is_file():
                report.failed.append((file_path, "not a regular file"))
                continue
            try:
                size = path.stat().st_size
                method, destination = self._delete_one(path)
            except Exception as exc:  # noqa: BLE001 - report, never abort batch
                report.failed.append((file_path, str(exc)))
                continue

            report.deleted.append(file_path)
            report.freed_bytes += size
            report.method = method
            self._record(file_path, size, method, destination)
        return report

    # ------------------------------------------------------------------
    # Backends
    # ------------------------------------------------------------------
    def _delete_one(self, path: Path) -> tuple:
        if sys.platform == "win32":
            if self._recycle_windows(path):
                return "recycle_bin", ""
        else:
            try:
                from send2trash import send2trash

                send2trash(str(path))
                return "trash", ""
            except Exception:
                pass
        return "quarantine", str(self._quarantine(path))

    @staticmethod
    def _recycle_windows(path: Path) -> bool:
        """Send a file to the Recycle Bin without extra dependencies."""
        operation = _SHFILEOPSTRUCTW()
        operation.hwnd = None
        operation.wFunc = _FO_DELETE
        # pFrom must be double-NUL terminated.
        operation.pFrom = str(path.resolve()) + "\0\0"
        operation.pTo = None
        operation.fFlags = (
            _FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT | _FOF_NOERRORUI
        )
        result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(operation))
        return result == 0 and not operation.fAnyOperationsAborted

    def _quarantine(self, path: Path) -> Path:
        day = datetime.now().strftime("%Y%m%d")
        target_dir = self.quarantine_dir / day
        target_dir.mkdir(parents=True, exist_ok=True)

        target = target_dir / path.name
        counter = 1
        while target.exists():
            target = target_dir / f"{path.stem}_{counter}{path.suffix}"
            counter += 1
        shutil.move(str(path), str(target))
        return target

    # ------------------------------------------------------------------
    # Manifest
    # ------------------------------------------------------------------
    def _record(
        self, original: str, size: int, method: str, destination: str
    ) -> None:
        self.quarantine_dir.mkdir(parents=True, exist_ok=True)
        new_file = not self.manifest_path.exists()
        with open(self.manifest_path, "a", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            if new_file:
                writer.writerow(_MANIFEST_HEADER)
            writer.writerow(
                [
                    datetime.now().isoformat(timespec="seconds"),
                    original,
                    size,
                    method,
                    destination,
                ]
            )
