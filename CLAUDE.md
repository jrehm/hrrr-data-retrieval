# HRRR Data Retrieval - Claude Context

Command-line tool that downloads historical HRRR wind data from NOAA archives, crops it with wgrib2
and writes one GRIB2 file. Used for sailing weather analysis on Lakes Huron and Michigan.

## Project State

**Current version**: 2.1.0
**Status**: Maintenance
**Stack**: Python 3.11+, Herbie/FastHerbie, pandas, wgrib2

## Purpose

Downloads HRRR analysis data (F00) for:
- BYC Mac race window planning (July)
- Comparing model analyses with buoy observations
- Multi-year seasonal analysis

## Architecture

```
CLI args -> per batch: FastHerbie finds files -> Herbie downloads the wanted fields
         -> per hour: wgrib2 crop -> check -> <output-dir>/.work_*/YYYYMMDDHH.grib2
         -> retry unsaved hours -> concatenate in time order -> output .grib2
```

**Key files**:
- `hrrr_retrieval.py` - the whole tool
- `tests/test_hrrr_retrieval.py` - offline tests (download and wgrib2 are faked)

This is a deliberate single-script project: no `src/` layout (the template allows this).

## Key Design Decisions

### One file per hour, named by valid time
Never name or identify data by Herbie's local filenames. Its subset names carry only an 8-bit hash
of the date, so the same basename recurs on different dates. 1.0.0 used the basename for its
temporary files and silently duplicated and dropped hours.

### The work directory is the resume state
An hour's file is renamed into place only after it passes `check_hour_file`, so its presence means
it is done. No separate state file. The directory name hashes variables and area so that settings
are never mixed.

### Own download pool instead of `FastHerbie.download`
`FastHerbie.download` returns paths in completion order with failures dropped. Calling each
`Herbie.download` ourselves keeps the hour attached to its file.

### Cloud-side filtering, then local subset
Herbie fetches only UGRD/VGRD/GUST by byte range; wgrib2 crops locally (about 97% smaller).

### F00 only
Locked to the analysis hour because the use is validation against observations.

## Data/API Quirks

- **Herbie source selection**: use `priority=[source]`. A `source=` argument to `Herbie` or
  `FastHerbie` is accepted and ignored.
- **Herbie and Azure**: Herbie signs each Azure URL through a rate-limited service. Single lookups
  work, but batches come back mostly empty (`KeyError: 'href'`), so `azure` is not in `SOURCES`.
- **Herbie partial files**: `download` returns an existing subset file without checking it, and a
  failed download can leave one half written. Pass `overwrite=True`.
- **Herbie errors**: `download` only warns by default; pass `errors="raise"`.
- **NOMADS**: Herbie drops it for dates older than 14 days.
- **HRRR archive**: from 2014-09-30, with gaps in 2014-2016.
- **GUST** is at `surface`, not `10 m above ground`.
- **wgrib2** syntax is `-small_grib west:east south:north`. Homebrew has no formula.

## Unit Conventions

- **Wind and gust**: m/s, as stored in GRIB2 (no conversion here).
- **U/V are grid-relative** on the Lambert grid. Grid north is about 6-10° east of true north over
  the Great Lakes region, so rotate to earth-relative before computing direction (speed is
  unaffected). The tool writes the values unrotated.
- **Times**: UTC.
- **Bounding box**: `[west, east, south, north]` in degrees, west negative.

## Common Tasks

```bash
# Race window
python hrrr_retrieval.py --start-date 2025-07-11 --end-date 2025-07-23 \
  --region great-lakes --include-gust

# Resume an interrupted or incomplete run (same arguments plus --resume)
python hrrr_retrieval.py --start-date 2025-07-01 --end-date 2025-07-31 --resume
```

**Add a region**: add an entry to `REGION_PRESETS` and a row to the README table.

## Configuration

Command-line options only. Herbie also reads `~/.config/herbie/config.toml`; this tool passes
`save_dir` and `priority` explicitly so those two defaults do not apply.

## Testing

```bash
python -m pytest -q                          # offline
```

After changing download or subsetting code, also run a short real download and check that every
requested hour appears exactly once:

```bash
python hrrr_retrieval.py --start-date 2025-07-02 --end-date 2025-07-03 --freq 3h \
  --output-dir /tmp/hrrr_check
wgrib2 -s /tmp/hrrr_check/*.grib2 | cut -d: -f3-5 | sort | uniq -d   # must print nothing
wgrib2 -s /tmp/hrrr_check/*.grib2 | wc -l                            # 32
```

## Code Style

- Standard library plus pandas; functions with docstrings, `logger` for messages
- Importing the module must have no side effects and must not import Herbie

## Versioning

Semantic versioning; `__version__` in `hrrr_retrieval.py` is the only place the number is set.
Add user-visible changes under `[Unreleased]` in `CHANGELOG.md`. To release: rename that section to
the version and date, bump `__version__`, commit, `git tag -a vX.Y.Z`. The repo is public: do not
push or tag without asking.

## Integration Points

`get_region_presets()`, `estimate_file_size(num_hours, include_gust, area_subset)` and
`main(argv)` (returns the exit status).

## Known Limitations

- F00 only
- 10 m wind and surface gust only; GRIB2 output only
- HRRR will be replaced by RRFS

## Related Projects

- `hrrr-location-analysis/` - venue wind climatology, forked from this tool
- `hrrr-noaa-buoy-correlation-analysis/` - compares HRRR output with buoy observations
- `buoy-wind-analysis/` - NOAA buoy wind analysis for Lake Huron

## Roadmap

- [ ] Streamlit UI for non-CLI users
- [ ] Forecast hours (fxx > 0)
- [ ] NetCDF output option
- [ ] Additional variables (temperature, precipitation)
