import numpy as np

from core.comparator import EfficientComparator
from core.hasher import HASH_PREFIX


def signature(frames: np.ndarray, duration_ms: int = 6000) -> str:
    rows = ["".join(f"{int(value):016x}" for value in frame) for frame in frames]
    return f"{HASH_PREFIX}:{len(rows)}:{duration_ms}:" + "|".join(rows)


def build_corpus(duplicates: int = 150, others: int = 100):
    rng = np.random.default_rng(7)
    base = rng.integers(0, 2**63, size=(duplicates, 5, 4), dtype=np.uint64)
    hashes = {}
    truth = set()
    for index in range(duplicates):
        hashes[f"C:/v/base{index}.mp4"] = signature(base[index])
        copy = base[index].copy()
        for _ in range(13):  # ~4% of 320 bits
            frame = int(rng.integers(0, 5))
            column = int(rng.integers(0, 4))
            bit = int(rng.integers(0, 64))
            copy[frame, column] ^= np.uint64(1 << bit)
        hashes[f"C:/v/dup{index}.mp4"] = signature(copy)
        truth.add(tuple(sorted((f"C:/v/base{index}.mp4", f"C:/v/dup{index}.mp4"))))
    for index in range(others):
        frames = rng.integers(0, 2**63, size=(5, 4), dtype=np.uint64)
        hashes[f"C:/v/other{index}.mp4"] = signature(frames)
    return hashes, truth


def test_finds_all_reencoded_copies_without_quadratic_scan():
    hashes, truth = build_corpus()
    comparator = EfficientComparator(0.8)
    pairs = comparator.find_duplicates(hashes)
    found = {tuple(sorted((a, b))) for a, b, _ in pairs}

    assert truth <= found
    assert found == truth
    # 400 files would be 79,800 brute-force pairs; blocking keeps it tiny.
    assert comparator.last_stats["candidates"] < 500


def test_duration_gap_excludes_pairs():
    rng = np.random.default_rng(11)
    frames = rng.integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    hashes = {
        "C:/v/a.mp4": signature(frames, 10_000),
        "C:/v/b.mp4": signature(frames, 600_000),
    }
    assert EfficientComparator(0.8).find_duplicates(hashes) == []


def test_legacy_and_empty_signatures_are_skipped():
    hashes = {
        "C:/v/old1.mp4": "v2:02:00:800:0123456789abcdef",
        "C:/v/old2.mp4": "v2:02:00:800:0123456789abcdef",
        "C:/v/blank.mp4": signature(np.zeros((5, 4), dtype=np.uint64)),
    }
    comparator = EfficientComparator(0.8)
    assert comparator.find_duplicates(hashes) == []
    assert comparator.last_stats["files"] == 0


def test_threshold_is_respected():
    rng = np.random.default_rng(13)
    frames = rng.integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    noisy = frames.copy()
    noisy[0, 0] ^= np.uint64(0xFFFFFFFF)  # 32 of 320 bits
    hashes = {"C:/v/a.mp4": signature(frames), "C:/v/b.mp4": signature(noisy)}
    assert EfficientComparator(0.8).find_duplicates(hashes)
    assert EfficientComparator(0.99).find_duplicates(hashes) == []
