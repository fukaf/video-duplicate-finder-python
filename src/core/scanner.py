# src/core/scanner.py
"""Directory scanning: hash in parallel, cache in SQLite, then compare."""

from __future__ import annotations

import logging
import os
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from .comparator import EfficientComparator
from .database import VideoDatabase
from .hasher import HASH_VERSION, PerceptualHasher
from .quality_analyzer import enrich_metadata

Pair = Tuple[str, str, float]


@dataclass
class ScanResult:
    """Duplicate pairs plus scan statistics.

    Grouping is deliberately left to the caller: safe groups must be centred
    on the copy that will actually be kept, which depends on quality scoring
    that the scanner does not own.
    """

    pairs: List[Pair] = field(default_factory=list)
    # Every scored pair at or above the comparator floor. The UI can lower the
    # threshold and re-group from these without re-hashing anything.
    candidates: List[Pair] = field(default_factory=list)
    scanned: int = 0
    library_files: int = 0
    cached: int = 0
    hashed: int = 0
    failed: int = 0
    elapsed: float = 0.0
    stopped: bool = False


class VideoScanner:
    """Scan a directory tree and return verified duplicate pairs."""

    SUPPORTED_FORMATS = {
        ".mp4",
        ".avi",
        ".mkv",
        ".mov",
        ".wmv",
        ".flv",
        ".webm",
        ".m4v",
        ".3gp",
    }
    _FLUSH_EVERY = 200

    def __init__(
        self,
        similarity_threshold: float = 0.8,
        progress_callback: Optional[Callable[[int, int], None]] = None,
        db_path: Optional[str] = None,
        num_workers: Optional[int] = None,
        logger: Optional[logging.Logger] = None,
        phase_callback: Optional[Callable[[str], None]] = None,
    ):
        self.similarity_threshold = similarity_threshold
        self.progress_callback = progress_callback
        self.phase_callback = phase_callback
        # Measured knee: 1 -> 4 workers gives ~2.3x, 6+ workers adds nothing
        # because OpenCV already parallelises decoding internally.
        self.num_workers = max(1, int(num_workers or min(4, os.cpu_count() or 4)))
        self.logger = logger or logging.getLogger(__name__)
        self.hasher = PerceptualHasher()
        self.comparator = EfficientComparator(
            similarity_threshold, self.num_workers, self.logger
        )
        self.database = VideoDatabase(db_path)
        self._stop_requested = False
        self._last_report = 0.0

    # ------------------------------------------------------------------
    # Scan
    # ------------------------------------------------------------------
    def scan_directory(
        self,
        directory: str,
        use_cache: bool = True,
        compare_with_library: bool = False,
    ) -> ScanResult:
        """Scan ``directory`` and return scored duplicate pairs.

        ``compare_with_library`` also compares the scanned files against every
        usable signature already stored in the database (not just each other).
        """
        started = time.perf_counter()
        self._stop_requested = False

        video_files = self._find_video_files(directory)
        self.logger.info("Found %d video files in %s", len(video_files), directory)
        if not video_files:
            return ScanResult(elapsed=time.perf_counter() - started)

        self._emit_phase("hashing")
        hashes, cached, hashed, failed = self._collect_hashes(
            video_files, use_cache, directory
        )
        if self._stop_requested:
            self.logger.info("Scan stopped by user")
            return ScanResult(
                scanned=len(video_files),
                cached=cached,
                hashed=hashed,
                failed=failed,
                elapsed=time.perf_counter() - started,
                stopped=True,
            )

        library_files = 0
        if compare_with_library:
            library_files = self._merge_library_hashes(hashes)

        if len(hashes) < 2:
            return ScanResult(
                scanned=len(video_files),
                library_files=library_files,
                cached=cached,
                hashed=hashed,
                failed=failed,
                elapsed=time.perf_counter() - started,
            )

        self._emit_phase("comparing")
        candidates = self.comparator.find_candidates(
            hashes, should_stop=lambda: self._stop_requested
        )
        if self._stop_requested:
            self.logger.info("Comparison stopped by user")
            return ScanResult(
                scanned=len(video_files),
                library_files=library_files,
                cached=cached,
                hashed=hashed,
                failed=failed,
                elapsed=time.perf_counter() - started,
                stopped=True,
            )

        pairs = [
            pair for pair in candidates if pair[2] >= self.similarity_threshold
        ]
        result = ScanResult(
            pairs=pairs,
            candidates=candidates,
            scanned=len(video_files),
            library_files=library_files,
            cached=cached,
            hashed=hashed,
            failed=failed,
            elapsed=time.perf_counter() - started,
        )
        self.logger.info(
            "Scan complete: %d files (%d cached, %d hashed, %d failed, "
            "%d library), %d pairs >= %.2f, %.1fs",
            result.scanned,
            result.cached,
            result.hashed,
            result.failed,
            result.library_files,
            len(result.pairs),
            self.similarity_threshold,
            result.elapsed,
        )
        return result

    @staticmethod
    def _offline_drives(paths: Iterable[str]) -> Set[str]:
        """Drive roots that are not currently mounted.

        Checking each file with ``os.path.exists`` is fine for a folder, but a
        library-wide comparison hits every cached path. If an external drive is
        unplugged, each of those stat calls can block for seconds, so the drive
        is probed once and its files are skipped.
        """
        if os.name != "nt":
            return set()
        roots = {
            os.path.splitdrive(path)[0].upper()
            for path in paths
            if os.path.splitdrive(path)[0]
        }
        return {
            root for root in roots if not os.path.exists(root + os.sep)
        }

    def _merge_library_hashes(self, hashes: Dict[str, str]) -> int:
        """Add unchanged library signatures so the scan can compare against them."""
        cached = self.database.get_cached_hashes(hash_version=HASH_VERSION)
        offline = self._offline_drives(cached)
        if offline:
            self.logger.warning(
                "Skipping library files on disconnected drive(s): %s",
                ", ".join(sorted(offline)),
            )

        added = 0
        for path, (file_hash, _modified, _size, _version) in cached.items():
            if path in hashes or not file_hash:
                continue
            if os.path.splitdrive(path)[0].upper() in offline:
                continue
            if not os.path.exists(path):
                continue
            hashes[path] = file_hash
            added += 1
        self.logger.info("Comparing against %d additional library files", added)
        return added

    def compare_existing_database(self) -> ScanResult:
        started = time.perf_counter()
        rows = self.database.get_all_files()
        offline = self._offline_drives(row["file_path"] for row in rows)
        if offline:
            self.logger.warning(
                "Skipping files on disconnected drive(s): %s",
                ", ".join(sorted(offline)),
            )

        file_hashes: Dict[str, str] = {}
        stale = 0
        for row in rows:
            file_hash = row["file_hash"]
            path = row["file_path"]
            if not file_hash:
                continue
            if os.path.splitdrive(path)[0].upper() in offline:
                continue
            if not os.path.exists(path):
                continue
            if not file_hash.startswith(f"v{HASH_VERSION}:"):
                stale += 1
                continue
            file_hashes[path] = file_hash

        if stale:
            self.logger.warning(
                "%d cached signatures are outdated; run a scan to refresh them", stale
            )
        if len(file_hashes) < 2:
            return ScanResult(scanned=len(rows), elapsed=time.perf_counter() - started)

        candidates = self.comparator.find_candidates(file_hashes)
        pairs = [
            pair for pair in candidates if pair[2] >= self.similarity_threshold
        ]
        return ScanResult(
            pairs=pairs,
            candidates=candidates,
            scanned=len(rows),
            cached=len(file_hashes),
            elapsed=time.perf_counter() - started,
        )

    # ------------------------------------------------------------------
    # Hashing
    # ------------------------------------------------------------------
    def _collect_hashes(
        self, video_files: List[str], use_cache: bool, directory: Optional[str] = None
    ) -> Tuple[Dict[str, str], int, int, int]:
        # Callers may pass paths straight from the database, where older rows
        # still mix '/' and '\'; normalise once so cache keys always match.
        video_files = [os.path.normpath(path) for path in video_files]
        # Only load the cache for the subtree being scanned.
        cache = self.database.get_cached_hashes(directory) if use_cache else {}
        hashes: Dict[str, str] = {}
        pending: List[Dict] = []
        cached = hashed = failed = 0
        total = len(video_files)
        done = 0

        def flush() -> None:
            if pending:
                self.database.store_file_hashes(pending)
                pending.clear()

        to_hash: List[Tuple[str, os.stat_result]] = []
        durations: List[Tuple[float, str]] = []
        hash_elapsed = 0.0
        workers = 0
        for file_path in video_files:
            if self._stop_requested:
                break
            try:
                stat = os.stat(file_path)
            except OSError:
                failed += 1
                done += 1
                self._report(done, total)
                continue

            entry = cache.get(file_path)
            if entry:
                file_hash, modified, size, version = entry
                current = datetime.fromtimestamp(stat.st_mtime).isoformat()
                if (
                    modified == current
                    and size == stat.st_size
                    and version == HASH_VERSION
                ):
                    hashes[file_path] = file_hash
                    cached += 1
                    done += 1
                    self._report(done, total)
                    continue
            to_hash.append((file_path, stat))

        if to_hash and not self._stop_requested:
            workers = min(self.num_workers, len(to_hash))
            pool = ThreadPoolExecutor(max_workers=workers)
            futures: Dict[object, Tuple[str, os.stat_result]] = {}
            queue = iter(to_hash)
            window = workers * 2
            hash_started = time.perf_counter()

            def fill() -> None:
                while len(futures) < window:
                    try:
                        path, stat = next(queue)
                    except StopIteration:
                        return
                    futures[pool.submit(self._timed_analyze, self.hasher, path)] = (
                        path,
                        stat,
                    )

            try:
                fill()
                while futures and not self._stop_requested:
                    completed, _ = wait(
                        list(futures), return_when=FIRST_COMPLETED
                    )
                    for future in completed:
                        path, stat = futures.pop(future)
                        try:
                            analysis, seconds = future.result()
                        except Exception as exc:  # noqa: BLE001 - one bad file
                            self.logger.warning("Hash failed for %s: %s", path, exc)
                            analysis, seconds = None, 0.0

                        durations.append((seconds, path))

                        if analysis is None:
                            failed += 1
                        else:
                            signature, metadata = analysis
                            hashes[path] = signature
                            hashed += 1
                            info = enrich_metadata(metadata, stat.st_size)
                            info.update(
                                {
                                    "modified": datetime.fromtimestamp(
                                        stat.st_mtime
                                    ).isoformat(),
                                    "created": datetime.fromtimestamp(
                                        stat.st_ctime
                                    ).isoformat(),
                                }
                            )
                            pending.append(
                                {
                                    "file_path": path,
                                    "file_hash": signature,
                                    "metadata": info,
                                }
                            )
                            if len(pending) >= self._FLUSH_EVERY:
                                flush()

                        done += 1
                        self._report(done, total)
                    fill()
            finally:
                if self._stop_requested:
                    # Drop the queue so "Stop" does not wait for every file.
                    for future in futures:
                        future.cancel()
                pool.shutdown(wait=True, cancel_futures=self._stop_requested)
            hash_elapsed = time.perf_counter() - hash_started

        flush()
        self._report(total, total, force=True)
        self._log_hash_timings(durations, hash_elapsed, workers)
        return hashes, cached, hashed, failed

    @staticmethod
    def _timed_analyze(hasher, path: str):
        """``hasher.analyze`` plus its own duration, for the scan summary."""
        started = time.perf_counter()
        return hasher.analyze(path), time.perf_counter() - started

    def _log_hash_timings(
        self, durations: List[Tuple[float, str]], elapsed: float, workers: int
    ) -> None:
        """Report where the hashing time went; a slow scan must be explainable."""
        if not durations:
            return
        ordered = sorted(durations, reverse=True)
        times = sorted(seconds for seconds, _ in durations)
        median = times[len(times) // 2]
        self.logger.info(
            "Hashed %d files in %.1fs wall (%d workers, %.0f ms/file effective, "
            "median %.0f ms per file, slowest %.1fs)",
            len(times),
            elapsed,
            workers,
            elapsed / len(times) * 1000,
            median * 1000,
            ordered[0][0],
        )
        if ordered[0][0] >= 1.0:
            for seconds, path in ordered[:3]:
                self.logger.info("  slow file: %.1fs  %s", seconds, path)

    def _report(self, done: int, total: int, force: bool = False) -> None:
        if not self.progress_callback:
            return
        now = time.monotonic()
        # 10 updates per second is enough for a progress bar; without this the
        # queue receives one callback per file (186k closures on a full scan).
        if not force and done < total and now - self._last_report < 0.1:
            return
        self._last_report = now
        try:
            self.progress_callback(done, total)
        except Exception:  # noqa: BLE001 - UI callback must not break scanning
            pass

    def _emit_phase(self, phase: str) -> None:
        if self.phase_callback:
            try:
                self.phase_callback(phase)
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _find_video_files(directory: str) -> List[str]:
        video_files: List[str] = []
        # Absolute root so a relative input (".", "..\\videos") still produces
        # paths that match the cache and display consistently.
        root_dir = os.path.abspath(directory)
        for root, dirs, files in os.walk(root_dir):
            dirs[:] = [d for d in dirs if not d.startswith(".")]
            for name in files:
                if Path(name).suffix.lower() in VideoScanner.SUPPORTED_FORMATS:
                    # Normalised so cache prefixes match on every platform.
                    video_files.append(os.path.normpath(os.path.join(root, name)))
        video_files.sort()
        return video_files

    # ------------------------------------------------------------------
    # Thumbnails / stats
    # ------------------------------------------------------------------
    def get_file_thumbnail(self, file_path: str) -> Optional[str]:
        return self.database.get_file_thumbnail(file_path)

    def generate_thumbnails(
        self,
        file_paths: List[str],
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> int:
        from .thumbnail import ThumbnailGenerator

        generator = ThumbnailGenerator()
        created = 0
        total = len(file_paths)

        for index, file_path in enumerate(file_paths, 1):
            if self._stop_requested:
                break
            try:
                thumbnail_path = generator.generate_thumbnail(file_path)
                if thumbnail_path:
                    self.database.store_file_thumbnail(file_path, thumbnail_path)
                    created += 1
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("Thumbnail failed for %s: %s", file_path, exc)
            if progress_callback:
                progress_callback(index, total)
        return created

    def get_database_stats(self) -> Dict:
        rows = self.database.get_all_files()
        existing = [row for row in rows if os.path.exists(row["file_path"])]
        total_size = 0
        for row in existing:
            try:
                total_size += os.path.getsize(row["file_path"])
            except OSError:
                pass
        return {
            "total_files": len(rows),
            "files_with_hashes": sum(1 for row in rows if row["file_hash"]),
            "existing_files": len(existing),
            "missing_files": len(rows) - len(existing),
            "total_size_mb": total_size / (1024 * 1024),
            "database_path": self.database.db_path,
        }

    def clear_cache(self) -> None:
        self.database.clear_all()

    def stop(self) -> None:
        self._stop_requested = True
