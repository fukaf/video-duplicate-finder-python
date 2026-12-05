from core.quality_analyzer import QUALITY_WEIGHTS, VideoQualityAnalyzer


def metadata(resolution, pixels, bitrate_kbps, size_mb, duration=60.0):
    return {
        "resolution": resolution,
        "pixel_count": pixels,
        "bitrate_kbps": bitrate_kbps,
        "file_size_mb": size_mb,
        "duration": duration,
        "duration_formatted": f"{duration:.0f}s",
    }


def test_weights_sum_to_one():
    assert sum(QUALITY_WEIGHTS.values()) == 1.0


def test_higher_resolution_and_bitrate_wins():
    analyzer = VideoQualityAnalyzer()
    high = analyzer.calculate_quality_score(metadata("1920x1080", 1920 * 1080, 6000, 90))
    low = analyzer.calculate_quality_score(metadata("854x480", 854 * 480, 800, 20))
    assert high > low


def test_group_ranking_uses_supplied_metadata_without_opening_files():
    analyzer = VideoQualityAnalyzer()
    paths = ["C:/missing/low.mp4", "C:/missing/high.mp4"]
    metadata_map = {
        paths[0]: metadata("640x360", 640 * 360, 500, 5),
        paths[1]: metadata("1920x1080", 1920 * 1080, 6000, 80),
    }

    analysis = analyzer.analyze_duplicate_group(paths, metadata_map)

    assert analysis["recommendation"]["keep"] == paths[1]
    assert analysis["recommendation"]["delete"] == [paths[0]]
    assert analysis["recommendation"]["space_saved_mb"] == 5
    assert analysis["duration_differences"] == 0.0


def test_raw_cache_metadata_is_enriched_before_ranking():
    # Cache rows written by an older version only carry container facts.
    analyzer = VideoQualityAnalyzer()
    paths = ["C:/v/360p.mp4", "C:/v/1080p.mp4"]
    raw = {
        paths[0]: {"width": 640, "height": 360, "duration": 600.0, "size": 40 * 1024 * 1024},
        paths[1]: {"width": 1920, "height": 1080, "duration": 600.0, "size": 900 * 1024 * 1024},
    }

    analysis = analyzer.analyze_duplicate_group(paths, raw)

    assert analysis["recommendation"]["keep"] == paths[1]
    assert analysis["recommendation"]["delete"] == [paths[0]]
    assert analysis["files"][0]["metadata"]["file_size_mb"] == 900.0


def test_saturated_scores_break_ties_on_bitrate_not_list_order():
    analyzer = VideoQualityAnalyzer()
    # Same resolution and duration: both score 1.0, so bitrate must decide.
    paths = ["C:/v/smaller.mp4", "C:/v/larger.mp4"]
    metadata_map = {
        paths[0]: metadata("1920x1080", 1920 * 1080, 13000, 480),
        paths[1]: metadata("1920x1080", 1920 * 1080, 14000, 500),
    }

    analysis = analyzer.analyze_duplicate_group(paths, metadata_map)

    assert analysis["recommendation"]["keep"] == paths[1]

