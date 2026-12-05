import csv

from core.deleter import SafeDeleter


def test_file_is_quarantined_with_manifest(tmp_path, monkeypatch):
    monkeypatch.setattr(
        SafeDeleter, "_recycle_windows", staticmethod(lambda path: False)
    )
    victim = tmp_path / "video.mp4"
    victim.write_bytes(b"payload")

    deleter = SafeDeleter(app_dir=str(tmp_path / "app"))
    report = deleter.delete(str(victim))

    assert report.count == 1
    assert report.method == "quarantine"
    assert not victim.exists()
    quarantined = list((tmp_path / "app" / ".quarantine").rglob("video.mp4"))
    assert len(quarantined) == 1

    with open(deleter.manifest_path, encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["timestamp", "original_path", "size_bytes", "method", "destination"]
    assert rows[1][1] == str(victim)
    assert rows[1][3] == "quarantine"


def test_directories_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(
        SafeDeleter, "_recycle_windows", staticmethod(lambda path: False)
    )
    folder = tmp_path / "folder"
    folder.mkdir()

    report = SafeDeleter(app_dir=str(tmp_path)).delete(str(folder))
    assert report.count == 0
    assert report.failed[0][1] == "not a regular file"
    assert folder.exists()


def test_batch_reports_missing_files(tmp_path, monkeypatch):
    monkeypatch.setattr(
        SafeDeleter, "_recycle_windows", staticmethod(lambda path: False)
    )
    first = tmp_path / "a.mp4"
    first.write_bytes(b"a")
    second = tmp_path / "b.mp4"
    second.write_bytes(b"bb")

    report = SafeDeleter(app_dir=str(tmp_path / "app")).delete_many(
        [str(first), str(second), str(tmp_path / "missing.mp4")]
    )
    assert report.count == 2
    assert report.freed_bytes == 3
    assert len(report.failed) == 1
