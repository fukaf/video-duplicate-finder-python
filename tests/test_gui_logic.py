from core.quality_analyzer import enrich_metadata
from gui.main_window import MainWindow


def make_analysis(best_duration, delete_duration):
    best = {"path": "C:/v/best.mp4", "metadata": {"duration": best_duration}, "quality_score": 1.0}
    other = {"path": "C:/v/other.mp4", "metadata": {"duration": delete_duration}, "quality_score": 0.5}
    return {
        "files": [best, other],
        "recommendation": {"best_file": best, "delete": [other["path"]]},
    }


def test_much_longer_copy_is_never_auto_deleted():
    assert MainWindow._safe_delete_candidates(make_analysis(100, 600)) == []


def test_comparable_copy_is_offered_for_deletion():
    assert MainWindow._safe_delete_candidates(make_analysis(100, 105)) == ["C:/v/other.mp4"]


def test_enrich_metadata_derives_quality_inputs():
    data = enrich_metadata(
        {"width": 1920, "height": 1080, "duration": 60.0}, size_bytes=90 * 1024 * 1024
    )
    assert data["resolution"] == "1920x1080"
    assert data["pixel_count"] == 1920 * 1080
    assert data["file_size_mb"] == 90.0
    assert data["bitrate_kbps"] > 10000
    assert data["duration_formatted"] == "1m 0s"
