# Video Duplicate Finder

A desktop tool (Python + tkinter) that finds duplicate videos in large
collections, including copies that were re-encoded, resized, or re-compressed.

## Install

```bash
python -m venv venv
venv\Scripts\activate        # Windows
pip install -r requirements.txt
```

No FFmpeg installation is required; decoding uses OpenCV. Python 3.9+ (tested
on 3.11).

## Run

Three ways in, same application:

| How | Command | Needs Python? |
| --- | --- | --- |
| Double-click the exe | `VideoDuplicateFinder.exe` | No |
| Double-click the launcher | `run_video_duplicate_finder.bat` (exe first, then venv, then system Python) | Only if the exe is absent |
| From source | `venv\Scripts\python.exe src\main.py` | Yes |

The exe is a one-file PyInstaller build (~95 MB). It is **not committed to this
repository** (binary, and it changes on every build) — build it with the command
below if you want one. It reads and writes the same cache database, thumbnails
and quarantine folder as the source version, so you can switch between them
without losing anything.

Rebuild it after changing code:

```bash
venv\Scripts\pyinstaller.exe main.spec --noconfirm --clean --distpath .
```

`--distpath .` keeps the executable next to `video_duplicates.db`. A build in
`dist/` also works: when it has no database of its own it uses the one in the
parent folder instead of starting empty.

### Releasing

1. Bump `__version__` in `src/version.py` and the four version numbers in
   `version_info.txt`; add a `CHANGELOG.md` entry.
2. Commit on `dev`, open a pull request, merge it into `main`.
3. Tag the merge commit and push the tag:

   ```bash
   git tag -a v1.0.0 -m "Release 1.0.0"
   git push origin v1.0.0
   ```

4. The **Release** workflow (`.github/workflows/release.yml`) runs the tests on
   `windows-latest`, builds the exe, writes `SHA256SUMS.txt` and publishes both
   to the GitHub Release. Nothing is built on a developer machine, so the asset
   always matches the tag.
5. Fast-forward `dev` to `main` so the two branches stay level.

The cache database (`video_duplicates.db`), `thumbnails/` and `.quarantine/`
always live next to the executable, or in the project root one level above
`src/` when running from source — never in the current working directory.

1. Choose the folder to scan.
2. Adjust the similarity threshold (default `0.85`, range `0.60 – 0.99`).
3. Pick the comparison scope: **this folder only** (default) or
   **Compare with entire library** (every file already in the cache).
4. Optionally change **Worker threads** (default `min(4, cores)`).
5. **Start Scan**. Cached files are re-used unless they changed.
6. Review groups; each group keeps the highest-quality copy and flags the rest.
7. Delete through **Delete File** (one row), **Auto-Delete Lower Quality** (one
   group) or **Delete All Low Quality** (every ticked group). Files go to the
   Recycle Bin and every action is written to a CSV manifest.

### Adjusting the threshold without rescanning

The scan keeps every scored pair, including pairs below the threshold, so the
slider can be moved after the scan finishes. Dragging it re-filters and
re-groups the existing results instantly; no file is read again.

The group row shows the file count, the space that would be freed and whether
the durations match; its **Similarity** cell holds the range of scores inside
the group. Each child row shows its own similarity to the kept file, the quality
score, resolution, size and duration — so the decision stays with you.

### Comparison scopes

| Scope | How | What it answers |
| --- | --- | --- |
| Folder only | default | Are there duplicates inside this folder? |
| Entire library | **Compare with entire library** checkbox | Is this folder already duplicated somewhere in the cache? |
| Whole cache | **Compare Database** button | Which duplicates already exist across everything scanned so far? |

Library comparison uses the cache, so it only knows about files scanned by the
current signature version (`v5`). Legacy rows are re-hashed on their next scan
instead of being compared with the wrong algorithm.

### Other controls

| Control | What it does | Cost |
| --- | --- | --- |
| **Clear Cache** | drops every cached signature | the next scan re-hashes everything |
| **Generate Thumbnails** | builds previews for the current results only, existing ones are skipped | opens each video once |
| **Compare Database** | compares everything already cached, no folder needed | reads signatures only, never videos |
| **Database Stats** | file count, missing count, total size | instant |
| **Clean Database** | removes rows for missing files and orphaned thumbnails | one `stat` per cached path |

## How detection works

| Stage | What happens |
| --- | --- |
| Sampling | 1 frame at 10% of the clip (falls back to 7/13/4/16% if that frame is a fade or black) |
| Signature | dHash + pHash + aHash + wHash per frame, 64 bits each (`v5:` format) |
| Candidate search | Duration blocking (1 s buckets), then 16-bit band LSH |
| Verification | Bit-level Hamming distance, weighted 0.35/0.35/0.15/0.15 |
| Grouping | Star groups centred on the best-ranked copy |

Why this matters: the comparison is bit-level, not hex-character level, so a
single bit difference costs 1/64 instead of 1/16. Duration is part of the
signature and gates candidates, so a 1-minute clip can never score 0.98
against a 60-minute one.

One sample per file is enough because neighbouring frames of the same clip are
highly correlated: five samples cost 247 ms per file against 76 ms for one, and
scored within 0.005 of each other on real re-encodes. 16-bit LSH bands replace
the redundancy that the extra frames used to provide — 32-bit bands missed 58%
of copies that still scored 0.92.

Every member of a group has a verified similarity edge to that group's centre,
and the centre is normally the copy that will be kept. Groups where durations
differ by more than 2 seconds are unchecked by default and skipped by batch
deletion.

A chain such as `A~B~C~D` cannot be covered by non-overlapping stars, so the
files left over get their own group centred on the copy they were actually
compared with. Groups may therefore share one file; that is deliberate, because
the alternative is hiding a duplicate from you.

## External drives and the cache

- The cache key is the **absolute normalised path** (`E:\Movies\a.mp4`).
- A cached signature is reused only when path, size, modification time and
  signature version all match.
- Changing the drive letter (`E:` → `F:`) makes it a different entry, so those
  files are hashed again once. This is intentional: no drive serial is trusted,
  so a stale signature can never be matched to the wrong file.
- Several drives can be scanned into the same cache and are compared against
  each other — that is what the library scope is for.
- If a drive is unplugged, library comparison probes the drive letter once and
  skips that whole drive (with a warning) instead of blocking on thousands of
  failing `stat` calls.

## Re-scanning is free

The first scan of a folder hashes everything; every later scan reads the cache.
Measured on 158 large files (1.6 GB each):

| Run | Time | Work |
| --- | --- | --- |
| First scan | 36.2 s | 158 hashed |
| Second scan | 0.50 s | 158 cached, 0 hashed |

Each scan logs where the time went, so a slow run is explainable instead of a
mystery:

```
Hashed 158 files in 35.7s wall (4 workers, 226 ms/file effective,
median 694 ms per file, slowest 7.4s)
```

Hashing cost is dominated by reading to the sample position, not by hashing:
`open` is ~7 %, the seek ~80 %, the four hashes ~10 %. A file with a usable
index (most MP4) seeks in ~30 ms; a file without one (fragmented MP4, FLV, some
AVI/MOV) must be scanned from the beginning, so the cost is
`position × file size ÷ throughput`. On the mechanical drives this library lives
on (measured **55 MB/s**), sampling at 50 % of a 500 MB file meant reading
250 MB — 4.5 s per file, and ~14 s when four workers share one spindle.

Sampling at **10 %** reads a fifth as much and measured the same accuracy
(duplicate pairs 0.978 vs 0.978, different clips 0.58 vs 0.55), because every
file uses the same position, so copies still sample the same frame.


## Threshold guide

Measured on synthetic re-encodes (downscale + brightness shift + recompress):

- identical file: `1.00`
- re-encoded/resized copy: `0.96 – 0.98`
- different clip: `0.55 – 0.65`

| Threshold | Behaviour |
| --- | --- |
| `0.90 – 0.99` | Near-identical only |
| `0.85` (default) | Re-encodes and resizes included, distinct clips excluded |
| `0.75 – 0.84` | Looser; review results before deleting |

## Deletion safety

- Windows: `SHFileOperationW` with undo enabled → Recycle Bin.
- Other platforms: `send2trash` if installed, otherwise quarantine.
- Fallback: files move to `.quarantine/<date>/` next to the executable;
  nothing is unlinked.
- Manifest: `.quarantine/manifest.csv` records timestamp, original path,
  size, method, and destination for every deletion.

## Performance

Measured on 24 clips (640×480, 15 s) with the project venv:

| Workers | Wall time | Speed-up |
| --- | --- | --- |
| 1 | 0.74 s | 1.0× |
| 2 | 0.41 s | 1.8× |
| 4 (default) | 0.32 s | 2.3× |
| 8 | 0.34 s | 2.2× |

Four workers is the knee: OpenCV already parallelises decoding internally, so
extra threads only add contention. A process pool was measured at 0.8–0.9×
(slower) because of start-up and pickling cost, so hashing uses threads.

Comparison cost is algorithmic, not parallel: 10,000 files with 5,000 duplicate
pairs are compared in about 0.75 s (5,000 candidate pairs instead of 50 million).

## Project structure

```
src/
├── core/
│   ├── hasher.py            # v5 signatures + bit-level similarity
│   ├── comparator.py        # duration blocking + band LSH + verification
│   ├── grouper.py           # star-shaped, delete-safe groups
│   ├── scanner.py           # parallel hashing, batching, ScanResult
│   ├── database.py          # SQLite cache with schema migration
│   ├── deleter.py           # Recycle Bin / quarantine + manifest
│   ├── quality_analyzer.py  # quality score and keep/delete ranking
│   ├── thumbnail.py         # thumbnail generation
│   └── paths.py             # app root, cache/thumbnail/quarantine locations
├── gui/main_window.py       # tkinter interface
├── version.py               # application version, must match the git tag
└── main.py                  # entry point
tests/                       # pytest suite (no video files required)
main.spec                    # PyInstaller build definition
version_info.txt             # Windows version resource embedded in the exe
CHANGELOG.md                 # release notes per version
FIXES.md                     # what was fixed, in order, with measurements
PROJECT_REVIEW.md            # audit snapshot taken before the fixes
.github/workflows/release.yml  # tag -> test -> build -> publish
```

## Tests

```bash
python -m pytest tests/ -q
```

The suite covers sampling bounds, signature parsing, bit-level scoring,
duration penalties, LSH recall, threshold re-filtering without a rescan,
folder-vs-library scope, grouping safety (including the guarantee that no
duplicate is dropped), database migration and thumbnail preservation, and the
deletion fallback.

## Limitations

- Duplicates are matched by visual content, not audio (audio is out of scope).
- Clips with different edits (intro/outro, ads) are not grouped; that is
  intentional, because deleting the longer cut would lose content.
- Signatures from older versions (`v2:` / `v3:` / `v4:`) are ignored and
  re-hashed on the next scan, so a freshly upgraded cache has no library data
  until the first scan.
- Quality scoring can be fooled by upscaled low-resolution files; check the
  resolution column before batch deleting.
