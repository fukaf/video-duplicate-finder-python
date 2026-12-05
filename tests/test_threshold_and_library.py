import logging
import os

import numpy as np

from core.comparator import EfficientComparator
from core.hasher import HASH_PREFIX
from core.scanner import VideoScanner
from gui.main_window import MainWindow


def signature(frames, duration_ms=6000):
    rows = ["".join(f"{int(value):016x}" for value in frame) for frame in frames]
    return f"{HASH_PREFIX}:{len(rows)}:{duration_ms}:" + "|".join(rows)


def test_candidates_keep_scores_below_the_threshold():
    rng = np.random.default_rng(31)
    frames = rng.integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    noisy = frames.copy()
    # 5 frames x 4 hashes x 64 bits = 1280 bits. Flipping exactly 400 distinct
    # bits gives similarity 1 - 400/1280 = 0.6875: above the comparator's
    # similarity_floor (0.60) but below the 0.85 duplicate threshold.
    for flat in rng.choice(5 * 4 * 64, size=400, replace=False):
        frame, slot, bit = int(flat) // 256, (int(flat) % 256) // 64, int(flat) % 64
        noisy[frame, slot] ^= np.uint64(1 << bit)
    hashes = {"C:/v/a.mp4": signature(frames), "C:/v/b.mp4": signature(noisy)}

    comparator = EfficientComparator(0.85)
    candidates = comparator.find_candidates(hashes)
    duplicates = comparator.find_duplicates(hashes)

    assert len(candidates) == 1
    assert 0.60 <= candidates[0][2] < 0.85
    assert duplicates == []


def test_library_comparison_includes_files_outside_the_scanned_folder(tmp_path):
    inside = tmp_path / "scan"
    inside.mkdir()
    outside = tmp_path / "library"
    outside.mkdir()
    for name in ("a.mp4", "b.mp4"):
        (inside / name).write_bytes(b"x")
    library_file = outside / "old.mp4"
    library_file.write_bytes(b"x")

    scanner = VideoScanner(db_path=str(tmp_path / "cache.db"))
    frames = np.random.default_rng(5).integers(0, 2**63, size=(5, 4), dtype=np.uint64)
    value = signature(frames)

    monkeypatch_analyze = lambda path: (  # noqa: E731
        value,
        {"width": 320, "height": 240, "duration_ms": 6000, "duration": 6.0},
    )
    scanner.hasher.analyze = monkeypatch_analyze

    scanner.database.store_file_hashes(
        [
            {
                "file_path": str(library_file),
                "file_hash": value,
                "metadata": {"size": 1, "modified": "", "duration_ms": 6000},
            }
        ]
    )

    without_library = scanner.scan_directory(str(inside), use_cache=False)
    with_library = scanner.scan_directory(
        str(inside), use_cache=False, compare_with_library=True
    )

    assert without_library.library_files == 0
    assert all(str(library_file) not in pair[:2] for pair in without_library.pairs)
    assert with_library.library_files == 1
    assert any(str(library_file) in pair[:2] for pair in with_library.pairs)


def test_relative_scan_directory_produces_absolute_paths(tmp_path, monkeypatch):
    (tmp_path / "clip.mp4").write_bytes(b"x")
    monkeypatch.chdir(tmp_path)

    files = VideoScanner._find_video_files(".")

    assert files
    assert all(os.path.isabs(path) for path in files)
    assert files[0] == os.path.normpath(str(tmp_path / "clip.mp4"))


class _FakeVar:
    """Stand-in for tk.DoubleVar so the state machine runs without a display."""

    def __init__(self, value):
        self._value = value

    def get(self):
        return self._value

    def set(self, value):
        self._value = value


class _WindowStub:
    """MainWindow state machine without the Tk widgets."""

    def __init__(self, threshold):
        self.threshold_var = _FakeVar(threshold)
        self.all_pairs = []
        self.logger = logging.getLogger("stub")
        self.rendered = []

    def _render(self, pairs, threshold):
        self.rendered.append((list(pairs), threshold))

    set_results = MainWindow.set_results
    refresh_results = MainWindow.refresh_results
    on_threshold_release = MainWindow.on_threshold_release


def test_threshold_change_refilters_stored_pairs_without_rescanning():
    pairs = [("C:/v/a.mp4", "C:/v/b.mp4", 0.91), ("C:/v/c.mp4", "C:/v/d.mp4", 0.72)]
    window = _WindowStub(0.85)

    window.set_results(pairs)
    assert window.rendered[-1][0] == [pairs[0]]  # only the 0.91 pair passes

    window.threshold_var.set(0.70)
    window.on_threshold_release()
    assert window.rendered[-1][0] == pairs  # both pairs now pass
    assert len(window.all_pairs) == 2  # stored, not re-computed

    window.threshold_var.set(0.99)
    window.on_threshold_release()
    assert window.rendered[-1][0] == []

