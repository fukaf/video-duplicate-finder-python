# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project adheres to [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-05

First tagged release. The detection pipeline was rewritten end to end; caches
built by earlier versions are invalidated and rebuilt on the next scan.

### Added

- Recoverable deletion: Windows Recycle Bin, `send2trash` elsewhere, and a
  quarantine folder plus CSV manifest as the last resort.
- Star-shaped grouping, with supplemental groups so no duplicate is ever
  dropped from the results.
- Comparison scope switch: this folder only, or the entire cached library.
- Threshold slider that re-filters and re-groups existing results without
  rescanning a single file.
- Per-group quality ranking, duration-mismatch warnings, and batch deletion of
  the lower-quality copies only.
- Recycle-bin-safe "delete all low quality" over ticked groups.
- 50 pytest cases covering sampling, scoring, grouping, cache migration,
  path normalisation, threshold re-filtering and deletion fallback.
- GitHub Actions release workflow: a `v*` tag builds the exe, writes
  `SHA256SUMS.txt` and publishes the GitHub Release.

### Changed

- Sampling reduced from five frames to one at 10 % of the clip, with a
  proportional fallback ladder for fade/black frames. Measured 633 ms per cold
  file against 2 781 ms at the old 50 % position, with identical accuracy.
- Signature format is now `v5`; 16-bit LSH bands replace the redundancy the
  extra frames used to provide (32-bit bands missed 58 % of 0.92-similarity
  copies).
- Hashing runs on four worker threads; comparison is single-threaded and
  vectorised, because per-pair scoring costs microseconds.
- Quality weights are 0.45 / 0.35 / 0.20 (resolution / bitrate / size) and
  sum to 1.0; duration no longer counts as quality.
- The cache key is the absolute normalised path, so mixed `/` and `\`
  separators no longer defeat cache lookups.

### Fixed

- Cache never hit on Windows: stored paths mixed separators, so every scan
  re-hashed the whole library (186 327 rows merged down to 167 846).
- Quality score of 0.00 for files with unknown bitrate, which kept a 360p copy
  and deleted the 1080p one.
- Candidate generation bucketed on frame count, putting 186 k files in one
  bucket and requiring ~1.7e10 comparisons.
- Similarity was compared character-wise on hex, so re-encoded copies scored
  0.66 and were missed; scoring is now bit-level Hamming.
- `INSERT OR REPLACE` wiped `thumbnail_path` whenever a hash was re-stored.
- Frozen builds wrote the database into the PyInstaller `_MEIxxxx` temp folder,
  losing the cache on every exit.
- Thumbnail failures printed to a console the windowed build does not have.

### Removed

- Two dead features (colour hash truncated to 32 chars, edge hash that only
  read the top four rows) that contributed noise instead of signal.
- `src/core/hasher_backup.py` and the empty `src/utils/` package.
- `duplicate_groups` table, replaced by recomputing groups from scored pairs.

[1.0.0]: https://github.com/fukaf/video-duplicate-finder-python/releases/tag/v1.0.0
