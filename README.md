# hrrr-data-retrieval

High-performance Python tool for downloading historical HRRR (High-Resolution Rapid Refresh) weather model data from NOAA archives. Optimized for sailing weather analysis with support for wind speed, wind gust, and regional subsetting.

## Features

- **FastHerbie Integration** - Leverages Herbie's parallel download engine for optimal performance
- **Regional Presets** - Pre-configured regions for Great Lakes, San Francisco Bay, Puget Sound, Charleston
- **Area Subsetting** - wgrib2 integration for local geographic filtering (97%+ size reduction)
- **Flexible Date Ranges** - Download any period from 2014 to present
- **Configurable Frequency** - Hourly, 3-hourly, 6-hourly, or 12-hourly data
- **Resume Capability** - Automatic state saving for interrupted downloads
- **Progress Tracking** - Real-time statistics and ETA estimates
- **Cloud-Side Filtering** - Efficient variable selection before download

## Performance

Optimized through refactoring from manual threading to FastHerbie:

| Metric | Original | v1.0 (FastHerbie) | Improvement |
|--------|----------|-------------------|-------------|
| Processing time (1 month) | 19.6 min | 8.9 min | **2.2x faster** |
| Download speed | 87 MB/min | 453 MB/min | **5.2x faster** |
| Lines of code | ~800 | ~450 | 44% reduction |
| Avg time per file | 1.6s | 0.72s | **2.2x faster** |

**Test case:** July 2025, hourly, Great Lakes, wind+gust
- Files: 744 hours
- Downloaded: 3.94 GB (cloud-filtered)
- Final size: 113.84 MB (after area subsetting)
- Size reduction: **97.2%**

## Installation

### Prerequisites

- Python 3.7+
- wgrib2 (for area subsetting)

### Install wgrib2

**macOS (Homebrew):**
```bash
brew install wgrib2
```

**Linux:**
```bash
# Ubuntu/Debian
sudo apt-get install wgrib2

# From source
wget https://www.ftp.cpc.ncep.noaa.gov/wd51we/wgrib2/wgrib2.tgz
tar -xzf wgrib2.tgz
cd grib2
export FC=gfortran CC=gcc
make
sudo cp wgrib2/wgrib2 /usr/local/bin/
```

### Python Dependencies

```bash
pip install herbie-data pandas
```

### Requirements File

Create `requirements.txt`:
```
herbie-data>=0.0.10
pandas>=2.0.0
```

Then install:
```bash
pip install -r requirements.txt
```

## Quick Start

### Basic Usage

Download July 2025 wind data for Great Lakes:

```bash
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2025-07-01 \
  --end-date 2025-07-31 \
  --region great-lakes
```

### With Wind Gust

Add gust data to the download:

```bash
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2025-07-11 \
  --end-date 2025-07-23 \
  --region great-lakes \
  --include-gust
```

### Custom Region

Define a custom bounding box:

```bash
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2025-08-01 \
  --end-date 2025-08-07 \
  --north 45.0 \
  --south 43.0 \
  --east -82.0 \
  --west -86.0
```

### Full CONUS (No Subsetting)

Download the complete continental US domain:

```bash
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2025-07-01 \
  --end-date 2025-07-02 \
  --no-area-subset
```

## Command Line Options

### Required Arguments

```
--start-date YYYY-MM-DD    Start date for data retrieval
--end-date YYYY-MM-DD      End date for data retrieval
```

### Region Selection (choose one)

```
--region NAME              Use preset region (great-lakes, sf-bay, puget-sound, charleston)
--north LAT --south LAT    Manual bounding box with east/west
--east LON --west LON
--no-area-subset           Download full CONUS (no geographic filtering)
```

### Variables

```
--include-gust             Add wind gust to output (default: wind only - UGRD/VGRD)
```

### Time Options

```
--freq FREQ                Time frequency: 1h, 3h, 6h, or 12h (default: 1h)
```

### Output Options

```
--output-dir DIR           Output directory (default: ./wind_data)
--output-name FILE         Custom output filename (auto-generated if not specified)
```

### Processing Options

```
--model MODEL              Weather model: hrrr or gfs (default: hrrr)
--source SOURCE            Data source: aws, google, azure, nomads (default: aws)
--max-threads N            Maximum parallel downloads (default: 50)
--batch-size N             Hours per batch, 0=single batch (default: 168)
--save-dir DIR             Herbie cache directory (default: temp dir)
--resume                   Resume from state file if interrupted
```

### Logging

```
--verbose, -v              Enable debug logging
--log-file FILE            Write logs to file
```

## Region Presets

Pre-configured regions optimized for common sailing areas:

| Region | North | South | East | West | Coverage |
|--------|-------|-------|------|------|----------|
| great-lakes | 46.5 | 41.5 | -80.0 | -88.0 | All Great Lakes |
| sf-bay | 38.5 | 37.0 | -121.5 | -123.5 | San Francisco Bay Area |
| puget-sound | 49.0 | 47.0 | -122.0 | -124.0 | Puget Sound & Strait of Juan de Fuca |
| charleston | 33.5 | 32.0 | -79.0 | -81.0 | Charleston SC coastal waters |

**Add custom regions** by editing `REGION_PRESETS` dictionary in the script (lines 44-49).

## Output

### File Naming Convention

Auto-generated filenames follow this pattern:

```
{model}_wind[_gust]_{region|area|conus}_{freq}_F00_{startdate}_to_{enddate}.grib2
```

**Examples:**
- `hrrr_wind_gust_great-lakes_1h_F00_20250711_to_20250723.grib2`
- `hrrr_wind_sf-bay_3h_F00_20250801_to_20250831.grib2`
- `hrrr_wind_area_1h_F00_20250601_to_20250607.grib2` (custom bbox)
- `hrrr_wind_gust_conus_1h_F00_20250701_to_20250702.grib2` (full domain)

### GRIB2 File Contents

Output files contain chronologically ordered fields:

**Wind only (UGRD, VGRD):**
```
1:0:d=2025071100:UGRD:10 m above ground:anl:
2:58265:d=2025071100:VGRD:10 m above ground:anl:
3:116530:d=2025071101:UGRD:10 m above ground:anl:
4:174795:d=2025071101:VGRD:10 m above ground:anl:
```

**Wind + gust (GUST, UGRD, VGRD):**
```
1:0:d=2025071100:GUST:surface:anl:
2:51812:d=2025071100:UGRD:10 m above ground:anl:
3:110077:d=2025071100:VGRD:10 m above ground:anl:
4:168342:d=2025071101:GUST:surface:anl:
```

### Verify Downloaded Data

```bash
# View first 20 fields
wgrib2 -s output.grib2 | head -20

# Count total fields
wgrib2 -s output.grib2 | wc -l

# Check date range
wgrib2 -s output.grib2 | head -1
wgrib2 -s output.grib2 | tail -1

# Extract specific variable
wgrib2 output.grib2 -match "UGRD" -netcdf ugrd.nc
```

## Technical Details

### Data Processing Pipeline

1. **Date Range Generation**
   - Parse start/end dates and frequency
   - Create pandas DatetimeIndex
   - Validate against HRRR archive availability (Sep 30, 2014+)

2. **FastHerbie Download**
   - Batch dates (default: 168-hour batches = 1 week)
   - Parallel download with configurable threads
   - Cloud-side filtering with regex search strings
   - Automatic retry on failure

3. **Area Subsetting (if enabled)**
   - Use wgrib2 `-small_grib` for geographic filtering
   - Process each file: `wgrib2 input.grib2 -small_grib west:east south:north output.grib2`
   - Typical size reduction: 95-98%

4. **File Concatenation**
   - Extract timestamps from filenames using regex
   - Sort files chronologically
   - Binary concatenation into single GRIB2 file

5. **Cleanup**
   - Remove temporary files
   - Delete state file on successful completion
   - Preserve output in specified directory

### Search String Patterns

Variables are selected using regex patterns:

```python
# Wind only (U and V components at 10m)
":(?:UGRD|VGRD):10 m above ground:"

# Wind + gust (U/V at 10m, gust at surface)
":(?:UGRD|VGRD):10 m above ground:|:GUST:surface:"
```

**Note:** GUST is at `surface` level, not `10 m above ground` in HRRR GRIB2 files.

### Batch Processing

Control memory usage and resume capability:

- **Batch size 0** (single batch): Fastest for small-medium datasets
- **Batch size 168** (1 week): Good balance for large downloads
- **Smaller batches**: Better for constrained memory or unreliable connections

Progress is saved after each batch, enabling resume with `--resume` flag.

### File Ordering

FastHerbie downloads in parallel, so files complete in non-chronological order. The script:
1. Extracts date/hour from each file path: `hrrr.YYYYMMDD/hrrr.tHHz.wrfsfcf00.grib2`
2. Sorts by parsed datetime
3. Concatenates in chronological order

This ensures correct time-series ordering in the output GRIB2 file.

## Use Cases

### Sailing Race Planning
Download historical data for race windows to analyze:
- Typical wind patterns during race period
- Diurnal variations
- Storm frequency
- Calm vs. windy conditions

**Example - BYC Mac Race (July 11-23):**
```bash
python HRRR_historical_data_retrieval_v1.0.py \
  --start-date 2024-07-11 --end-date 2024-07-23 \
  --region great-lakes --include-gust --batch-size 0
```

### Seasonal Analysis
Download multiple years to study:
- Year-to-year variability
- Climate trends
- Seasonal transitions

**Example - Compare 3 years of August:**
```bash
for year in 2022 2023 2024; do
  python HRRR_historical_data_retrieval_v1.0.py \
    --start-date ${year}-08-01 --end-date ${year}-08-31 \
    --region sf-bay --freq 3h
done
```

### Model Validation
Download HRRR analysis (F00) for comparison with observations:
- Correlate with buoy data
- Assess model accuracy
- Identify systematic biases

### Weather Research
Retrieve data for:
- Lake effect studies
- Coastal wind analysis
- Diurnal cycle research
- Extreme event case studies

## Troubleshooting

### wgrib2 Not Found
**Error:** "wgrib2 required for area subsetting"

**Solutions:**
- Install wgrib2 (see Installation section)
- Use `--no-area-subset` to skip geographic filtering
- Check PATH: `which wgrib2`

### No Files Available
**Error:** "No files found for batch"

**Causes:**
- Date range before HRRR archive start (Sep 30, 2014)
- Archive gaps in early HRRR data (2014-2016)
- Future dates not yet available
- Network connectivity issues

**Solutions:**
- Verify dates: `--start-date 2020-01-01` (use recent data)
- Check HRRR availability: https://registry.opendata.aws/noaa-hrrr-pds/
- Test network: try single day first

### Slow Downloads
**Issue:** Download speed < 100 MB/min

**Solutions:**
- Increase threads: `--max-threads 100`
- Use `--batch-size 0` for single-batch processing
- Switch sources: `--source google` or `--source azure`
- Check internet connection speed
- Verify AWS region (closer = faster)

### Memory Issues
**Error:** Out of memory or system slowdown

**Solutions:**
- Reduce batch size: `--batch-size 24` (1 day at a time)
- Process shorter date ranges
- Close other applications
- Monitor with: `top` or `htop`

### Interrupted Downloads
**Issue:** Process killed or terminated

**Solutions:**
- Use `--resume` flag to continue from last successful batch
- State file saved in output directory: `.hrrr_state_*.json`
- Automatic cleanup on Ctrl+C (SIGINT/SIGTERM)

### File Size Larger Than Expected
**Issue:** Output file much larger than estimate

**Causes:**
- Area subsetting disabled (`--no-area-subset`)
- Large geographic region
- High temporal frequency (hourly vs. 6-hourly)
- Including gust data

**Solutions:**
- Enable area subsetting with `--region` or custom bbox
- Use coarser frequency: `--freq 3h` or `--freq 6h`
- Download wind-only (omit `--include-gust`)

## Performance Optimization

### Fastest Configuration
For maximum speed on reliable connection:

```bash
--batch-size 0 --max-threads 100 --source aws
```

### Memory-Constrained Systems
For systems with limited RAM:

```bash
--batch-size 24 --max-threads 20
```

### Unreliable Connections
For unstable internet or remote servers:

```bash
--batch-size 24 --max-threads 10 --resume
```

### Recommended Settings by Use Case

| Use Case | Batch Size | Threads | Notes |
|----------|------------|---------|-------|
| Single day | 0 | 50 | Fast, minimal memory |
| Week (racing) | 0 | 50-100 | Optimal for race windows |
| Month | 168 | 50 | Balance speed/memory |
| Multiple months | 168 | 30-50 | Use resume for safety |
| Year+ | 168 | 30 | Process in chunks |

## Data Sources

- **NOAA HRRR Archive (AWS):** https://registry.opendata.aws/noaa-hrrr-pds/
- **HRRR Documentation:** https://rapidrefresh.noaa.gov/hrrr/
- **Herbie Library:** https://github.com/blaylockbk/Herbie
- **wgrib2 Documentation:** https://www.cpc.ncep.noaa.gov/products/wesley/wgrib2/

## API for UI Integration

Two functions exposed for Streamlit or web UI integration:

### get_region_presets()
Returns dictionary of region presets for dropdown population:

```python
from HRRR_historical_data_retrieval_v1 import get_region_presets

regions = get_region_presets()
# {'great-lakes': {'north': 46.5, 'south': 41.5, ...}, ...}
```

### estimate_file_size(num_hours, include_gust, area_subset)
Estimates output file size in MB:

```python
from HRRR_historical_data_retrieval_v1 import estimate_file_size

# 744 hours, wind+gust, area subset
size_mb = estimate_file_size(744, include_gust=True, area_subset=True)
# Returns: ~114 MB
```

## Planned Enhancements

### Streamlit Web UI (Planned)
- Form-based interface for all parameters
- Region preset dropdown
- Date pickers
- Real-time log streaming
- File size estimator
- Download button for output

### Deployment Options (Planned)
- Tailscale for private network access
- Docker containerization
- Cloud hosting (AWS Lambda, Google Cloud Run)

### Future Features (Under Consideration)
- Support for forecast hours beyond F00 (fxx > 0)
- Additional variables (temperature, precipitation, etc.)
- Automated quality control checks
- NetCDF output option
- Batch processing multiple regions

## Known Limitations

1. **HRRR Archive Start:** Data availability begins September 30, 2014
2. **Early Data Gaps:** 2014-2016 archive has some missing hours
3. **RRFS Transition:** HRRR will eventually be replaced by RRFS (future update needed)
4. **F00 Only:** Current version locked to analysis time (forecast hour 0)
5. **Surface Variables:** Limited to near-surface meteorology (10m winds, surface gust)

## Contributing

Contributions welcome! Areas for improvement:
- Additional region presets
- New variable presets (temp, precip, etc.)
- Output format converters (NetCDF, CSV)
- Automated testing suite
- Performance benchmarking
- Documentation examples

## License

[Please specify license - MIT, Apache 2.0, GPL, etc.]

## Acknowledgments

- Brian Blaylock for the Herbie library
- NOAA NCEP for HRRR model and AWS archive
- wgrib2 developers for GRIB2 processing tools
- AWS Open Data Program for hosting HRRR archive

## Author

J. Rehm (with Claude AI assistance for FastHerbie refactoring)

## Version History

- **v1.0 (Dec 2024)** - FastHerbie integration, 2.2x performance improvement, resume capability
- **v0.x (Nov 2024)** - Original manual threading implementation (deprecated)

## Support

For issues or questions:
- Check Troubleshooting section above
- Review Herbie documentation: https://herbie.readthedocs.io/
- Test with small date range first (single day)
- Enable verbose logging: `--verbose --log-file debug.log`
