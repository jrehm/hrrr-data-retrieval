# Changelog

All notable changes to this project are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/). The version lives in one place, `__version__` in
`hrrr_retrieval.py`.

## [Unreleased]

## [2.1.1] - 2026-11-28

### Removed
- `--source azure`. Herbie reaches Azure through a rate-limited signing service, so runs reported
  hours as missing that the archive has (a one-day test found 0 of 24). Use `aws` or `google`.

## [2.1.0] - 2026-11-28

### Added
- Hours that fail are retried automatically at the end of the run, twice by default (`--retries`).
  Runs with hours that are missing from the archive take a few seconds longer.

### Fixed
- A file left half written by a failed download could be reused instead of downloaded again. With
  `--save-dir`, that hour could then fail on every later run. Files already in `--save-dir` are now
  downloaded afresh.

## [2.0.0] - 2026-11-28

### Fixed
- **Output files could silently contain the wrong hours.** The cropped temporary files were named
  after Herbie's download filename, which can repeat on different dates, so one hour overwrote
  another. The output then held some hours twice and lacked others, and the run reported no
  failures. A July 2025 hourly download would have had about 34 of its 744 hours wrong.
  **Check files made with 1.0.0** (see README, Troubleshooting) and download bad ones again.
- `--resume` produced an output holding only the hours fetched after the interruption, because the
  earlier hours were in a temporary directory that had been deleted.
- `--source` had no effect: Herbie ignored the argument and used its own source order.
- A failed area subset put the full-CONUS file into the cropped output.
- Temporary directories and the downloaded files in them were left behind after every run.
- An incomplete or empty result exited with status 0.
- A partial custom bounding box was silently replaced by the Great Lakes region, and a bound of
  exactly 0 counted as not given.
- Paths containing spaces broke the wgrib2 call.
- `--log-file` stopped log messages from appearing in the console.
- The functions documented for UI integration could not be imported (the filename contained a dot).

### Changed
- **Breaking:** the script is now `hrrr_retrieval.py` (was `HRRR_historical_data_retrieval_v1.0.py`).
- Finished hours are kept in a `.work_*` directory inside the output directory until the output is
  complete. This replaces the `.hrrr_state_*.json` state file. `--resume` reuses them only for the
  same dates, variables and area.
- Exit status 3 means the output was written with hours missing (they are listed); 130 means
  interrupted.
- Every hour is checked with wgrib2 for the right time and fields before it enters the output.
- Downloaded files are deleted as soon as they are cropped, unless `--save-dir` is given.
- With the default region, the output filename says `great-lakes` (was `area`); with
  `--no-area-subset` it says `conus` even if `--region` is given.
- Requirements: Python 3.11+, `herbie-data>=2025.11.3`.

### Removed
- `--model`. Its only other choice, `gfs`, failed on every run.

### Added
- `--version`, offline tests, a GitHub Actions workflow, this changelog and an MIT license.

## [1.0.0] - 2025-12-26

First published version: FastHerbie parallel downloads, region presets, wgrib2 area subsetting,
batching and resume. Replaced an earlier manual-threading script.

Measured on July 2025, hourly, Great Lakes, wind and gust (744 hours), against that earlier script:
8.9 min instead of 19.6 min, 3.94 GB downloaded and 114 MB after subsetting.
