# HRRR Historical Data Retrieval - Project Summary

## Overview

This project provides a Python tool for retrieving historical HRRR (High-Resolution Rapid Refresh) weather model data, specifically 10m wind components (U, V) and optionally wind gust, for sailing applications. The primary use case is analyzing wind patterns for race planning, particularly the BYC Mac Race on Lake Huron (July 11-23 window).

**Current Version:** `HRRR_historical_data_retrieval_v1.0.py`

---

## Project Evolution

### Starting Point
- Original script used manual `ThreadPoolExecutor` with direct byte-range downloads from GRIB2 index files
- ~800 lines of code
- 19.6 minutes to process one month of hourly data

### Refactoring to FastHerbie
We refactored to use Herbie's built-in `FastHerbie` class for parallel downloads:

| Metric | Original | FastHerbie v1.0 |
|--------|----------|-----------------|
| Processing time (1 month) | 19.6 min | 8.9 min |
| Download speed | ~87 MB/min | 453 MB/min |
| Lines of code | ~800 | ~450 |
| Avg time per file | ~1.6s | 0.72s |

**Key insight:** `FastHerbie` handles parallelization internally and more efficiently. Using `--batch-size 0` (single batch for all files) eliminated overhead from creating multiple FastHerbie objects.

---

## Current Features (v1.0)

### Command Line Arguments

```
Date Range:
  --start-date          Start date (YYYY-MM-DD) [required]
  --end-date            End date (YYYY-MM-DD) [required]

Region (choose one):
  --region              Preset: great-lakes, sf-bay, puget-sound, charleston
  --north/south/east/west   Manual bounding box coordinates
  --no-area-subset      Skip area subsetting (full CONUS)

Variables:
  --include-gust        Include wind gust (default: wind only - UGRD/VGRD)

Frequency:
  --freq                1h (default), 3h, 6h, or 12h

Output:
  --output-dir          Output directory (default: ./wind_data)
  --output-name         Custom output filename (optional)

Processing:
  --model               hrrr (default) or gfs
  --source              aws (default), google, azure, nomads
  --max-threads         Max download threads (default: 50)
  --batch-size          Hours per batch, 0=all at once (default: 168)
  --resume              Resume from state file if interrupted

Logging:
  --verbose, -v         Debug logging
  --log-file            Log to file
```

### Example Usage

```bash
# Mac Race window with gust data
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2025-07-11 \
  --end-date 2025-07-23 \
  --region great-lakes \
  --include-gust \
  --batch-size 0

# Full month, wind only, SF Bay
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2025-08-01 \
  --end-date 2025-08-31 \
  --region sf-bay \
  --freq 3h

# Custom bounding box
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2025-07-01 \
  --end-date 2025-07-07 \
  --north 45.0 --south 43.0 --east -82.0 --west -86.0
```

### Region Presets

| Region | North | South | East | West |
|--------|-------|-------|------|------|
| great-lakes | 46.5 | 41.5 | -80.0 | -88.0 |
| sf-bay | 38.5 | 37.0 | -121.5 | -123.5 |
| puget-sound | 49.0 | 47.0 | -122.0 | -124.0 |
| charleston | 33.5 | 32.0 | -79.0 | -81.0 |

---

## Technical Details

### Dependencies
- `herbie-data` - Core library for HRRR data access
- `pandas` - Date range handling
- `wgrib2` - Required for area subsetting (external binary)

### Key Technical Decisions

1. **FastHerbie `fxx` parameter** - Must be a list, not int: `fxx=[0]` not `fxx=0`

2. **Search strings for variables:**
   - Wind only: `:(?:UGRD|VGRD):10 m above ground:`
   - Wind + gust: `:(?:UGRD|VGRD):10 m above ground:|:GUST:surface:`
   - Note: GUST is at `surface` level, not `10 m above ground`
   - Use non-capturing groups `(?:...)` to avoid pandas warnings

3. **File ordering** - FastHerbie returns files in completion order (parallel), not chronological. We extract dates from file paths using regex and sort before concatenation:
   ```python
   date_pattern = re.compile(r'hrrr[./](\d{8})/.*?\.t(\d{2})z')
   ```

4. **HRRR data availability** - Archive starts September 30, 2014. Early data (2014-2016) may have gaps.

5. **wgrib2 area subsetting** - Command format:
   ```bash
   wgrib2 input.grib2 -small_grib west:east south:north output.grib2
   ```

### UI Integration Provisions

Two functions exposed for future Streamlit UI:

```python
get_region_presets()  # Returns dict of region presets for dropdown population

estimate_file_size(num_hours, include_gust=False, area_subset=True)
# Returns estimated MB based on:
# - Wind only, area subset: ~100 KB/hour
# - Wind+gust, area subset: ~155 KB/hour
# - Full CONUS: ~20x larger
```

---

## Planned Next Steps

### 1. Streamlit Web UI
- Form-based interface for all arguments
- Region preset dropdown that auto-fills lat/lon fields
- Date pickers for start/end dates
- Real-time log streaming during processing
- File size estimator based on selected parameters
- Download button for resulting GRIB2 file

### 2. Deployment via Tailscale
- Run Streamlit on dedicated Mac
- Use Tailscale for private network access
- Remote users install Tailscale client and access via browser
- No port forwarding or firewall configuration needed
- Zero cloud hosting costs

### 3. Future Enhancements (discussed but not implemented)
- Forecast hours beyond F00 (`--fxx` argument exists but locked to 0)
- Additional variable presets (temperature, etc.)
- Product types beyond surface (pressure levels, etc.)

---

## Performance Benchmarks

Test: July 2025, hourly, Great Lakes region, wind+gust

```
Files: 744
Downloaded: 3.94 GB (cloud-filtered)
Final size: 113.84 MB (after area subset)
Size reduction: 97.2%
Time: 8.9 minutes
Speed: 453 MB/min
Avg per file: 0.72s
```

---

## File Outputs

Output filename format (auto-generated):
```
{model}_wind[_gust]_{region|area|conus}_{freq}_F00_{startdate}_to_{enddate}.grib2
```

Example: `hrrr_wind_gust_great-lakes_1h_F00_20250711_to_20250723.grib2`

Verify contents with:
```bash
wgrib2 -s output.grib2 | head -20
```

Expected output shows chronological GUST/UGRD/VGRD triplets:
```
1:0:d=2025071100:GUST:surface:anl:
2:51812:d=2025071100:UGRD:10 m above ground:anl:
3:110077:d=2025071100:VGRD:10 m above ground:anl:
4:168342:d=2025071101:GUST:surface:anl:
...
```

---

## Known Issues / Considerations

1. **Archive gaps** - Early HRRR data (2014-2016) has missing hours. Script handles gracefully but reports failures.

2. **RRFS transition** - HRRR will eventually be replaced by RRFS. May need future updates for RRFS compatibility.

3. **Memory usage** - Large single batches (744+ files) work fine on 16GB+ RAM. Use `--batch-size` to reduce if needed.

4. **Network throttling** - No explicit rate limiting implemented. AWS seems tolerant at 50 threads. Reduce `--max-threads` if issues arise.

---

## Repository Files

- `HRRR_historical_data_retrieval_v1.0.py` - Main script (current)
- Original ThreadPoolExecutor version archived separately

---

*Last updated: December 6, 2025*
