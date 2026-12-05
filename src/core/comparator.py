# src/core/comparator.py
"""Candidate generation and verification for duplicate detection.

The previous implementation bucketed files by the second field of the hash
string, which for the v2 format was the *frame count* (almost always ``02``).
Every file landed in one bucket and the tool tried to compare ~1.7e10 pairs.

This version blocks on duration, then uses 32-bit band LSH inside each block
to propose only plausible pairs, and finally verifies every proposal with the
bit-level similarity in :mod:`core.hasher`.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

import numpy as np

from .hasher import HASH_VERSION, PerceptualHasher

# Files shorter than this are compared against neighbours one second away.
_BUCKET_MS = 1000
# All-pairs is cheaper than building an index for small blocks.
_ALL_PAIRS_LIMIT = 64
# A band value shared by more files than this is degenerate (e.g. black video).
_MAX_BAND_BUCKET = 256
# Guard against pathological inputs; the caller is told to narrow the scan.
_MAX_CANDIDATES = 5_000_000

# Band width for the LSH index. 32-bit bands only match when almost no bit
# changed: with a single sampled frame there is no spare frame to fall back on,
# so recall collapsed to 42% for copies that still scored 0.92. 16-bit bands
# keep recall at 100% there for about ten times more candidate pairs, which
# verification absorbs easily.
_BAND_BITS = 16
_BANDS_PER_HASH = 64 // _BAND_BITS


@dataclass
class _Item:
    path: str
    frames: np.ndarray
    duration_ms: int
    keys: Tuple[Tuple[int, int, int, int], ...]


class EfficientComparator:
    """Find duplicate pairs without comparing every file to every other file."""

    def __init__(
        self,
        similarity_threshold: float = 0.8,
        num_workers: Optional[int] = None,
        logger: Optional[logging.Logger] = None,
        similarity_floor: float = 0.60,
    ):
        self.similarity_threshold = similarity_threshold
        # Pairs above this floor are kept with their score so the UI can lower
        # the threshold after a scan without re-hashing anything.
        self.similarity_floor = min(similarity_floor, similarity_threshold)
        # Kept for API compatibility; scoring is already vectorised per pair.
        self.num_workers = num_workers
        self.logger = logger or logging.getLogger(__name__)
        self.hasher = PerceptualHasher()
        self.last_stats: Dict[str, int] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def find_duplicates(
        self,
        file_hashes: Dict[str, str],
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> List[Tuple[str, str, float]]:
        """Pairs at or above ``similarity_threshold``."""
        return [
            pair
            for pair in self.find_candidates(file_hashes, should_stop)
            if pair[2] >= self.similarity_threshold
        ]

    def find_candidates(
        self,
        file_hashes: Dict[str, str],
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> List[Tuple[str, str, float]]:
        """All verified pairs at or above ``similarity_floor``, best first."""
        items = self._parse_items(file_hashes)
        if len(items) < 2:
            self.last_stats = {"files": len(items), "candidates": 0, "pairs": 0}
            return []

        by_bucket: Dict[int, List[_Item]] = defaultdict(list)
        for item in items:
            by_bucket[item.duration_ms // _BUCKET_MS].append(item)

        candidates: Set[Tuple[str, str]] = set()
        for bucket in sorted(by_bucket):
            block = by_bucket[bucket] + by_bucket.get(bucket + 1, [])
            if len(block) < 2:
                continue
            candidates.update(self._candidate_pairs(block))
            if len(candidates) > _MAX_CANDIDATES:
                self.logger.warning(
                    "Candidate pairs exceeded %d; narrow the scan directory",
                    _MAX_CANDIDATES,
                )
                break

        by_path = {item.path: item for item in items}
        scored = self._verify(candidates, by_path, should_stop)

        self.last_stats = {
            "files": len(items),
            "candidates": len(candidates),
            "pairs": sum(
                1 for pair in scored if pair[2] >= self.similarity_threshold
            ),
            "scored": len(scored),
        }
        self.logger.info(
            "Compared %d candidate pairs out of %d files, %d scored, %d duplicates",
            len(candidates),
            len(items),
            len(scored),
            self.last_stats["pairs"],
        )
        return scored

    def find_duplicates_parallel(
        self, file_hashes: Dict[str, str]
    ) -> List[Tuple[str, str, float]]:
        """Compatibility alias; verification is vectorised per pair."""
        return self.find_duplicates(file_hashes)

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------
    def _parse_items(self, file_hashes: Dict[str, str]) -> List[_Item]:
        items: List[_Item] = []
        skipped_legacy = 0
        skipped_empty = 0
        for path, signature in file_hashes.items():
            if not signature:
                continue
            parsed = self.hasher.parse_signature(signature)
            if parsed is None:
                skipped_legacy += 1
                continue
            frames, duration_ms = parsed
            if not np.any(frames):
                # Uniform frames carry no information and would all match.
                skipped_empty += 1
                continue
            items.append(_Item(path, frames, duration_ms, self._band_keys(frames)))

        if skipped_legacy:
            self.logger.warning(
                "%d signatures are not v%d and were skipped; re-scan to re-hash",
                skipped_legacy,
                HASH_VERSION,
            )
        if skipped_empty:
            self.logger.warning(
                "%d files have featureless frames and cannot be compared",
                skipped_empty,
            )
        return items

    # ------------------------------------------------------------------
    # Candidate generation
    # ------------------------------------------------------------------
    def _candidate_pairs(self, block: List[_Item]) -> Set[Tuple[str, str]]:
        if len(block) <= _ALL_PAIRS_LIMIT:
            return {
                self._pair_key(block[i].path, block[j].path)
                for i in range(len(block))
                for j in range(i + 1, len(block))
            }

        # Large blocks are usually broken metadata (duration 0). Sub-group by
        # frame count first so the band index stays small.
        sub: Dict[int, List[_Item]] = defaultdict(list)
        for item in block:
            sub[len(item.frames)].append(item)

        pairs: Set[Tuple[str, str]] = set()
        for group in sub.values():
            pairs.update(self._band_pairs(group))
        return pairs

    def _band_pairs(self, items: List[_Item]) -> Set[Tuple[str, str]]:
        if len(items) <= _ALL_PAIRS_LIMIT:
            return {
                self._pair_key(items[i].path, items[j].path)
                for i in range(len(items))
                for j in range(i + 1, len(items))
            }

        index: Dict[Tuple[int, int, int], List[str]] = defaultdict(list)
        for item in items:
            for key in item.keys:
                index[key].append(item.path)

        pairs: Set[Tuple[str, str]] = set()
        for paths in index.values():
            if len(paths) < 2:
                continue
            if len(paths) > _MAX_BAND_BUCKET:
                # Many files sharing one band is usually a stack of identical
                # copies. Chain them to the first entry (O(n)) instead of
                # dropping the bucket and losing the whole group.
                anchor = paths[0]
                for other in paths[1:]:
                    pairs.add(self._pair_key(anchor, other))
                continue
            for i in range(len(paths)):
                for j in range(i + 1, len(paths)):
                    pairs.add(self._pair_key(paths[i], paths[j]))
        return pairs

    @staticmethod
    def _band_keys(frames: np.ndarray) -> Tuple[Tuple[int, int, int, int], ...]:
        """16-bit bands over up to four evenly spaced frames.

        Pure-Python index selection: ``np.linspace`` cost more than the rest
        of the key building combined.
        """
        count = len(frames)
        if count <= 4:
            indexes = range(count)
        else:
            indexes = [round(i * (count - 1) / 3) for i in range(4)]

        mask = (1 << _BAND_BITS) - 1
        keys: List[Tuple[int, int, int, int]] = []
        for frame_index in indexes:
            for column in range(frames.shape[1]):
                value = int(frames[frame_index, column])
                for band in range(_BANDS_PER_HASH):
                    keys.append(
                        (
                            frame_index,
                            column,
                            band,
                            (value >> (band * _BAND_BITS)) & mask,
                        )
                    )
        return tuple(keys)

    @staticmethod
    def _pair_key(path1: str, path2: str) -> Tuple[str, str]:
        return (path1, path2) if path1 <= path2 else (path2, path1)

    # ------------------------------------------------------------------
    # Verification
    # ------------------------------------------------------------------
    def _verify(
        self,
        candidates: Iterable[Tuple[str, str]],
        by_path: Dict[str, _Item],
        should_stop: Optional[Callable[[], bool]] = None,
    ) -> List[Tuple[str, str, float]]:
        results: List[Tuple[str, str, float]] = []
        for checked, (path1, path2) in enumerate(candidates, 1):
            if should_stop and checked % 1024 == 0 and should_stop():
                self.logger.info("Comparison cancelled after %d pairs", checked)
                break
            item1 = by_path.get(path1)
            item2 = by_path.get(path2)
            if item1 is None or item2 is None:
                continue

            if item1.duration_ms > 0 and item2.duration_ms > 0:
                ratio = (
                    min(item1.duration_ms, item2.duration_ms)
                    / max(item1.duration_ms, item2.duration_ms)
                )
                if ratio < 0.95:
                    continue

            similarity = self.hasher.similarity_from_signatures(
                (item1.frames, item1.duration_ms),
                (item2.frames, item2.duration_ms),
            )
            if similarity >= self.similarity_floor:
                results.append((path1, path2, round(similarity, 4)))

        results.sort(key=lambda item: item[2], reverse=True)
        return results
