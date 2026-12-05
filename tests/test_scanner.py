import os
import threading
import time

import pytest

from core.scanner import VideoScanner


def test_stop_does_not_wait_for_queued_files(tmp_path, monkeypatch):
    for index in range(40):
        (tmp_path / f"{index:02d}.mp4").write_bytes(b"x")

    scanner = VideoScanner(db_path=str(tmp_path / "cache.db"), num_workers=2)

    def slow_analyze(path):
        time.sleep(0.05)
        return None

    monkeypatch.setattr(scanner.hasher, "analyze", slow_analyze)

    result = {}

    def run():
        result["value"] = scanner.scan_directory(str(tmp_path), use_cache=False)

    worker = threading.Thread(target=run)
    started = time.perf_counter()
    worker.start()
    time.sleep(0.12)
    scanner.stop()
    worker.join(timeout=3.0)
    elapsed = time.perf_counter() - started

    assert not worker.is_alive()
    assert result["value"].stopped is True
    # 40 files x 50 ms / 2 workers = 1.0 s if every task ran.
    assert elapsed < 0.6


@pytest.mark.skipif(os.name != "nt", reason="drive letters only exist on Windows")
def test_unplugged_drive_is_detected_before_statting_every_file(monkeypatch):
    real_exists = os.path.exists
    monkeypatch.setattr(
        os.path, "exists", lambda path: real_exists(path) if path != "Z:\\" else False
    )

    offline = VideoScanner._offline_drives(["Z:/movies/a.mp4", "Z:/movies/b.mp4"])

    assert offline == {"Z:"}
