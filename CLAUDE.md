# HRRR Data Retrieval - Claude Context

High-performance tool for downloading historical HRRR weather model data from NOAA archives. Optimized for sailing weather analysis on Lake Huron/Michigan.

## Project State

**Current version**: 1.0  
**Status**: Stable, single-script tool  
**Stack**: Python 3.7+, Herbie/FastHerbie, wgrib2

This is a focused utility—one main script with comprehensive CLI. No reorganization needed.

## Purpose

Downloads HRRR analysis data (F00) for wind pattern analysis, specifically for:
- BYC Mac race window planning (July)
- Comparing model predictions to buoy observations
- Multi-year seasonal analysis

## Architecture

Single script design:
```
CLI args → FastHerbie parallel download → wgrib2 area subset → concatenated GRIB2
```

Key components within the script:
- `REGION_PRESETS` - Bounding boxes for Great Lakes, SF Bay, etc.
- `VARIABLE_PRESETS` - Regex patterns for wind/gust extraction
- FastHerbie batching with configurable parallelism
- State file for resume capability

## Key Design Decisions

### FastHerbie over manual threading
Refactored from ~800 lines with manual threading to ~450 lines using FastHerbie. Result: 2.2x faster downloads, 5.2x better throughput.

### Cloud-side filtering first, then local subset
1. Herbie filters variables before download (UGRD/VGRD/GUST only)
2. wgrib2 subsets geographic area locally
3. Result: 97%+ size reduction (3.94 GB → 114 MB for a month)

### F00 only (analysis time)
Locked to forecast hour 0 because we're validating against observations, not using forecasts. Adding fxx support would be a future enhancement.

## Data Source Quirks

### HRRR Archive
- Available from Sep 30, 2014 (some gaps in 2014-2016)
- AWS is fastest source, Google/Azure as fallbacks
- GUST is at `surface` level, not `10 m above ground`

### wgrib2
- Required for area subsetting
- `-small_grib` syntax: `west:east south:north` (note order)
- Installed via Homebrew on macOS: `brew install wgrib2`

## Common Tasks

### Download race window data
```bash
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2024-07-11 --end-date 2024-07-23 \
  --region great-lakes --include-gust
```

### Custom bounding box
```bash
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2025-08-01 --end-date 2025-08-07 \
  --north 45.0 --south 43.0 --east -82.0 --west -86.0
```

### Resume interrupted download
```bash
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2024-07-01 --end-date 2024-07-31 \
  --region great-lakes --resume
```

### Adding a new region preset
Edit `REGION_PRESETS` dict around line 44:
```python
"new-region": {"north": 45.0, "south": 43.0, "east": -82.0, "west": -86.0},
```

## Performance Tuning

| Scenario | Settings |
|----------|----------|
| Fast reliable connection | `--batch-size 0 --max-threads 100` |
| Limited memory | `--batch-size 24 --max-threads 20` |
| Unreliable connection | `--batch-size 24 --resume` |

## Output Format

GRIB2 files with chronologically ordered wind fields:
```
1:0:d=2025071100:UGRD:10 m above ground:anl:
2:58265:d=2025071100:VGRD:10 m above ground:anl:
...
```

Verify with: `wgrib2 -s output.grib2 | head -20`

## Integration Points

Two functions exposed for UI integration:
- `get_region_presets()` - Returns region dict for dropdowns
- `estimate_file_size(num_hours, include_gust, area_subset)` - Size estimate in MB

## Known Limitations

- F00 only (no forecast hours)
- Surface variables only (10m wind, surface gust)
- HRRR will eventually be replaced by RRFS (future migration needed)
- No NetCDF output (GRIB2 only)

## Related Projects

- `hrrr-noaa-buoy-correlation-analysis/` - Compares HRRR output to buoy observations
- `buoy-wind-analysis/` - Analyzes NOAA buoy wind data for Lake Huron

## Roadmap

- [ ] Streamlit UI for non-CLI users
- [ ] Support forecast hours (fxx > 0)
- [ ] NetCDF output option
- [ ] Additional variables (temperature, precip)
