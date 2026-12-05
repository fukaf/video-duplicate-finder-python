import os

from core.paths import _resolve_frozen_root


def test_frozen_root_is_the_executable_folder(tmp_path):
    exe_dir = tmp_path / "app"
    exe_dir.mkdir()
    (exe_dir / "video_duplicates.db").write_bytes(b"")

    assert _resolve_frozen_root(str(exe_dir / "App.exe")) == str(exe_dir)


def test_frozen_build_in_dist_reuses_the_cache_next_to_the_sources(tmp_path):
    # pyinstaller writes to dist/ by default; an empty cache there would force
    # a full re-hash, so the parent database wins when the local one is absent.
    dist = tmp_path / "dist"
    dist.mkdir()
    (tmp_path / "video_duplicates.db").write_bytes(b"")

    assert _resolve_frozen_root(str(dist / "App.exe")) == str(tmp_path)


def test_frozen_build_keeps_its_own_database_when_present(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "video_duplicates.db").write_bytes(b"")
    (tmp_path / "video_duplicates.db").write_bytes(b"")

    assert _resolve_frozen_root(str(dist / "App.exe")) == str(dist)


def test_source_run_anchors_to_the_project_root():
    from core import paths

    expected = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(paths.__file__)))
    )
    assert paths.APP_ROOT == expected
    assert paths.DEFAULT_DB_PATH == os.path.join(expected, "video_duplicates.db")
