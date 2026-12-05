import numpy as np
import pytest

from core.hasher import HASH_PREFIX, SAMPLE_POSITION, PerceptualHasher


def signature(frames: np.ndarray, duration_ms: int = 6000) -> str:
    rows = ["".join(f"{int(value):016x}" for value in frame) for frame in frames]
    return f"{HASH_PREFIX}:{len(rows)}:{duration_ms}:" + "|".join(rows)


@pytest.fixture()
def hasher() -> PerceptualHasher:
    return PerceptualHasher()


def test_sample_positions_are_unique_and_bounded(hasher):
    for count in (1, 2, 5, 8, 20):
        positions = hasher._get_sample_positions(300, count)
        assert len(positions) == count
        assert positions == sorted(set(positions))
        assert all(0 <= position < 300 for position in positions)


def test_sample_positions_do_not_hang_when_count_exceeds_available(hasher):
    assert hasher._get_sample_positions(3, 10) == [0, 1, 2]
    assert hasher._get_sample_positions(0, 5) == []


def test_identical_signatures_score_one(hasher):
    frames = np.random.default_rng(1).integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    value = signature(frames)
    assert hasher.compute_similarity(value, value) == pytest.approx(1.0)


def test_legacy_signature_is_rejected(hasher):
    legacy = "v2:02:00:800:0123456789abcdef:0123456789abcdef"
    value = signature(
        np.random.default_rng(2).integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    )
    assert hasher.compute_similarity(legacy, value) == 0.0


def test_bit_flips_reduce_similarity_proportionally(hasher):
    rng = np.random.default_rng(3)
    frames = rng.integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    perturbed = frames.copy()
    perturbed[0, 0] ^= np.uint64(0xFFFF)  # 16 of 320 bits
    score = hasher.compute_similarity(signature(frames), signature(perturbed))
    assert 0.97 < score < 0.99


def test_duration_mismatch_is_penalised(hasher):
    frames = np.random.default_rng(4).integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    short = signature(frames, duration_ms=60_000)
    long = signature(frames, duration_ms=3_600_000)
    assert hasher.compute_similarity(short, long) < 0.01


def test_unknown_duration_does_not_veto_visual_match(hasher):
    frames = np.random.default_rng(5).integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    unknown = signature(frames, duration_ms=0)
    known = signature(frames, duration_ms=6000)
    assert hasher.compute_similarity(unknown, known) == pytest.approx(1.0)


def test_malformed_signature_returns_zero(hasher):
    assert hasher.compute_similarity(f"{HASH_PREFIX}:5:1000:zz", f"{HASH_PREFIX}:5:1000:zz") == 0.0
    assert hasher.compute_similarity("", "") == 0.0


def test_one_frame_is_the_default():
    hasher = PerceptualHasher()
    assert hasher.sample_frames == 1


def test_single_sample_ladder_starts_at_the_configured_position(hasher):
    positions = hasher._single_sample_positions(1000)
    assert positions[0] == int(1000 * SAMPLE_POSITION)
    assert len(positions) == len(set(positions))
    assert all(0 <= position < 1000 for position in positions)


def test_single_sample_ladder_is_bounded_for_short_clips(hasher):
    assert hasher._single_sample_positions(1) == [0]
    assert all(0 <= position < 2 for position in hasher._single_sample_positions(2))


class _FakeCapture:
    """Minimal VideoCapture stand-in that serves prepared frames."""

    def __init__(self, frames):
        self.frames = frames
        self.position = 0

    def set(self, _prop, value):
        self.position = int(value)
        return True

    def read(self):
        return True, self.frames[self.position]


def _frames(count, detail_at=None):
    rng = np.random.default_rng(11)
    black = np.zeros((64, 64, 3), dtype=np.uint8)
    noise = rng.integers(0, 255, size=(64, 64, 3), dtype=np.uint8)
    return [noise if index == detail_at else black for index in range(count)]


def test_black_sample_falls_through_to_the_next_position(hasher):
    # The primary position is black; the next ladder step (0.7x) has detail.
    primary = int(1000 * SAMPLE_POSITION)
    fallback = int(1000 * SAMPLE_POSITION * 0.7)
    result = hasher._hash_frames(_FakeCapture(_frames(1000, detail_at=fallback)), 1000)
    assert fallback != primary

    assert len(result) == 1
    assert result[0].strip("0") != ""


def test_all_black_clip_still_returns_one_frame(hasher):
    result = hasher._hash_frames(_FakeCapture(_frames(10)), 10)

    assert len(result) == 1
    assert result[0] == "0" * 64
