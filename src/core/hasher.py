# src/core/hasher.py
"""Perceptual video hashing and bit-level similarity.

Hash format (v4)::

    v4:<frame_count>:<duration_ms>:<frame>|<frame>|...

Each ``frame`` is 64 hex chars: dHash + pHash + aHash + wHash, 16 hex chars
(64 bits) each. Frames are sampled evenly across the clip, so the signature
keeps temporal information instead of collapsing every frame into one
consensus value.

The version number covers both the layout and the sampling density: bump it
whenever ``DEFAULT_SAMPLE_FRAMES`` changes, otherwise a library would mix
signatures built from different numbers of samples.
"""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

import cv2
import imagehash
import numpy as np
from PIL import Image

HASH_VERSION = 5
HASH_PREFIX = f"v{int(HASH_VERSION)}"

# One sample is enough for re-encoded copies: neighbouring frames of the same
# clip are highly correlated, so extra samples mostly cost seeks. Measured at
# 76 ms/file versus 247 ms for five samples on real 100 MB-2 GB videos.
DEFAULT_SAMPLE_FRAMES = 1

# Where in the clip the sample is taken, as a fraction of the duration.
#
# This is an I/O budget, not an accuracy knob. Files without a usable index
# (fragmented MP4, FLV, some AVI) cannot seek by byte offset, so FFmpeg scans
# from the beginning: seeking to 50 % of a 500 MB file reads 250 MB. On the
# mechanical drives this library lives on (measured 55 MB/s) that is 4.5 s per
# file, and ~14 s when four workers share one spindle. At 10 % the same file
# reads 50 MB, so the scan is five times faster with no measurable loss: the
# position is identical for every file, so re-encoded copies still sample the
# same frame.
SAMPLE_POSITION = 0.10

# When the single sample lands on a fade or black frame the hash is almost the
# same for every video, so the next candidate position is tried instead.
# Ratios are applied to SAMPLE_POSITION, so the ladder follows it.
_SINGLE_SAMPLE_LADDER = (1.0, 0.7, 1.3, 0.4, 1.6)

# Bits contributed by one 8x8 imagehash = 64.
_BITS_PER_HASH = 64
_HEX_PER_HASH = _BITS_PER_HASH // 4
_FRAME_HEX_LEN = _HEX_PER_HASH * 4

# dHash and pHash survive re-encoding best; aHash/wHash are kept as cheap
# tie-breakers. Weights sum to 1.0.
_HASH_WEIGHTS = np.array([0.35, 0.35, 0.15, 0.15], dtype=np.float64)

# A duration gap this large means the clips are not the same edit.
_DURATION_GUARD = 0.95

if hasattr(np, "bitwise_count"):
    _popcount = np.bitwise_count
else:  # NumPy < 2.0
    _POPCOUNT_TABLE = np.array(
        [bin(value).count("1") for value in range(256)], dtype=np.uint8
    )

    def _popcount(values: np.ndarray) -> np.ndarray:
        byte_view = values.view(np.uint8).reshape(values.shape + (8,))
        return _POPCOUNT_TABLE[byte_view].sum(axis=-1)


class PerceptualHasher:
    """Compute multi-frame perceptual signatures for video files."""

    def __init__(
        self, hash_size: int = 8, sample_frames: int = DEFAULT_SAMPLE_FRAMES
    ):
        if hash_size != 8:
            # The 16-hex-char frame layout assumes 8x8 hashes.
            raise ValueError("hash_size must be 8 for the v4 hash format")
        self.hash_size = hash_size
        self.sample_frames = max(1, int(sample_frames))

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def analyze(self, video_path: str) -> Optional[Tuple[str, Dict]]:
        """Return ``(signature, metadata)`` or ``None`` when unreadable.

        Metadata is collected from the same ``VideoCapture`` handle used for
        hashing, so each file is opened exactly once.
        """
        cap = cv2.VideoCapture(video_path)
        if not cap.isOpened():
            cap.release()
            return None
        try:
            frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)

            if not math.isfinite(fps) or fps <= 0:
                fps = 0.0
            duration_ms = int(round(frame_count / fps * 1000)) if fps else 0

            metadata = {
                "width": width,
                "height": height,
                "resolution": f"{width}x{height}",
                "fps": round(fps, 3),
                "frame_count": frame_count,
                "duration": round(duration_ms / 1000.0, 2),
                "duration_ms": duration_ms,
            }

            frames = self._hash_frames(cap, frame_count)
            if not frames:
                return None

            signature = (
                f"{HASH_PREFIX}:{len(frames)}:{duration_ms}:"
                + "|".join(frames)
            )
            return signature, metadata
        finally:
            cap.release()

    def compute_video_hash(self, video_path: str) -> Optional[str]:
        """Signature-only wrapper kept for simple callers and tests."""
        result = self.analyze(video_path)
        return result[0] if result else None

    def compute_similarity(self, hash1: str, hash2: str) -> float:
        """Weighted bit-level similarity in ``[0.0, 1.0]``.

        Returns 0.0 for legacy (v2) or malformed signatures; such rows are
        re-hashed by the scanner instead of being silently mis-scored.
        """
        sig1 = self.parse_signature(hash1)
        sig2 = self.parse_signature(hash2)
        if sig1 is None or sig2 is None:
            return 0.0
        return self.similarity_from_signatures(sig1, sig2)

    def similarity_from_signatures(
        self,
        sig1: Tuple[np.ndarray, int],
        sig2: Tuple[np.ndarray, int],
    ) -> float:
        """Score two already-parsed signatures (used by the comparator)."""
        frames1, duration1 = sig1
        frames2, duration2 = sig2
        base = self._frame_set_similarity(frames1, frames2)
        return self._apply_duration_penalty(base, duration1, duration2)

    # ------------------------------------------------------------------
    # Signature parsing
    # ------------------------------------------------------------------
    @staticmethod
    def parse_signature(hash_str: str) -> Optional[Tuple[np.ndarray, int]]:
        """Parse a v4 signature into ``(uint64[n,4], duration_ms)``."""
        if not hash_str or not hash_str.startswith(HASH_PREFIX + ":"):
            return None

        parts = hash_str.split(":", 3)
        if len(parts) != 4:
            return None

        try:
            frame_count = int(parts[1])
            duration_ms = int(parts[2])
            raw = bytes.fromhex(parts[3].replace("|", ""))
        except ValueError:
            return None

        if frame_count <= 0 or len(raw) != frame_count * _FRAME_HEX_LEN // 2:
            return None

        # One fromhex + frombuffer is ~4x faster than 4 int() per frame.
        frames = (
            np.frombuffer(raw, dtype=">u8")
            .astype(np.uint64)
            .reshape(frame_count, 4)
        )
        return frames, duration_ms

    # ------------------------------------------------------------------
    # Similarity internals
    # ------------------------------------------------------------------
    def _frame_set_similarity(self, frames1: np.ndarray, frames2: np.ndarray) -> float:
        """Average frame similarity, tolerating a one-frame alignment shift."""
        n1, n2 = len(frames1), len(frames2)
        positions = np.arange(n1) * (n2 - 1) / max(n1 - 1, 1)

        best = np.zeros(n1, dtype=np.float64)
        for shift in (-1, 0, 1):
            idx = np.clip(np.rint(positions).astype(np.int64) + shift, 0, n2 - 1)
            best = np.maximum(best, self._compare_frames(frames1, frames2[idx]))

        return float(best.mean())

    @staticmethod
    def _compare_frames(frames1: np.ndarray, frames2: np.ndarray) -> np.ndarray:
        """Per-frame weighted similarity for two aligned frame arrays."""
        diff_bits = _popcount(np.bitwise_xor(frames1, frames2)).astype(np.float64)
        per_hash = 1.0 - diff_bits / _BITS_PER_HASH
        return per_hash @ _HASH_WEIGHTS

    @staticmethod
    def _apply_duration_penalty(base: float, duration1: int, duration2: int) -> float:
        # Unknown duration (broken metadata) must not veto an otherwise
        # strong visual match.
        if duration1 <= 0 or duration2 <= 0:
            return base
        ratio = min(duration1, duration2) / max(duration1, duration2)
        if ratio >= _DURATION_GUARD:
            return base
        # 1 min vs 60 min must not score like a re-encode.
        return base * (ratio ** 2)

    # ------------------------------------------------------------------
    # Frame sampling / hashing
    # ------------------------------------------------------------------
    def _hash_frames(self, cap: cv2.VideoCapture, frame_count: int) -> List[str]:
        positions = self._get_sample_positions(frame_count, self.sample_frames)
        if self.sample_frames == 1 and frame_count > 0:
            positions = self._single_sample_positions(frame_count)

        frames: List[str] = []
        for position in positions:
            if not cap.set(cv2.CAP_PROP_POS_FRAMES, position):
                continue
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            signature = self._hash_frame(frame)
            if not signature:
                continue
            if self.sample_frames == 1:
                # A black or fully faded frame hashes to all zeros and would
                # match every other black frame; try the next position.
                if signature.strip("0"):
                    frames.append(signature)
                    break
                continue
            frames.append(signature)

        if not frames:
            # Some containers refuse frame seeks; fall back to the first frame.
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
            if ok and frame is not None:
                signature = self._hash_frame(frame)
                if signature:
                    frames.append(signature)
        return frames

    @staticmethod
    def _hash_frame(frame: np.ndarray) -> Optional[str]:
        try:
            # 64x64 with INTER_AREA denoises before hashing and is ~10x faster
            # than running imagehash on the full frame.
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            small = cv2.resize(gray, (64, 64), interpolation=cv2.INTER_AREA)
            image = Image.fromarray(small)

            values = (
                imagehash.dhash(image, hash_size=8),
                imagehash.phash(image, hash_size=8),
                imagehash.average_hash(image, hash_size=8),
                imagehash.whash(image, hash_size=8),
            )
            # str(ImageHash) is the 16-hex-char representation for 8x8.
            return "".join(str(value) for value in values)
        except Exception:
            return None

    @staticmethod
    def _get_sample_positions(frame_count: int, sample_count: int) -> List[int]:
        """Evenly spaced frame centres; never loops, never duplicates."""
        if sample_count <= 0 or frame_count <= 0:
            return []
        if frame_count <= sample_count:
            return list(range(frame_count))
        return [int(frame_count * (i + 0.5) / sample_count) for i in range(sample_count)]

    @staticmethod
    def _single_sample_positions(frame_count: int) -> List[int]:
        """Candidate positions for the one-frame mode, most useful first.

        Positions are relative to ``SAMPLE_POSITION``, so changing the sampling
        budget keeps the fallback ladder proportional.
        """
        positions: List[int] = []
        for ratio in _SINGLE_SAMPLE_LADDER:
            position = min(int(frame_count * SAMPLE_POSITION * ratio), frame_count - 1)
            if position >= 0 and position not in positions:
                positions.append(position)
        return positions
