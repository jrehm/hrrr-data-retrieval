# hrrr-data-retrieval

Command-line tool that downloads historical HRRR (High-Resolution Rapid Refresh) wind data from the
NOAA archives, crops it to a sailing area and writes one chronologically ordered GRIB2 file.

- 10 m wind (UGRD/VGRD), optionally surface gust, at the analysis hour (F00)
- Only the requested fields are downloaded, in parallel, through
  [Herbie](https://herbie.readthedocs.io/)
- Cropping with wgrib2 (about 97% smaller for the Great Lakes region)
- Every hour is checked before it enters the output; missing hours are listed
- Failed hours are retried automatically, and interrupted or incomplete runs can be resumed

> **Used the old script**, `HRRR_historical_data_retrieval_v1.0.py`? Its output files can contain
> wrong hours. [Check them](#checking-files-made-with-100).

## Install

Needs Python 3.11 or later and, for area subsetting, wgrib2.

```bash
git clone https://github.com/jrehm/hrrr-data-retrieval.git
cd hrrr-data-retrieval
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

### wgrib2

Homebrew has no `wgrib2` formula. Two ways to get it:

- conda-forge (macOS and Linux): `conda install -c conda-forge wgrib2`
- Build from source: [NOAA-EMC/wgrib2](https://github.com/NOAA-EMC/wgrib2)

Check with `which wgrib2`. Without it the tool only runs with `--no-area-subset`, and cannot check
the downloaded files.

## Usage

```bash
# A race window, with gust
python hrrr_retrieval.py --start-date 2025-07-11 --end-date 2025-07-23 \
  --region great-lakes --include-gust

# Custom bounding box
python hrrr_retrieval.py --start-date 2025-08-01 --end-date 2025-08-07 \
  --north 45.0 --south 43.0 --east -82.0 --west -86.0

# Full CONUS grid, no cropping
python hrrr_retrieval.py --start-date 2025-07-01 --end-date 2025-07-02 --no-area-subset

# The same window in several years
for year in 2023 2024 2025; do
  python hrrr_retrieval.py --start-date ${year}-08-01 --end-date ${year}-08-31 \
    --region sf-bay --freq 3h
done
```

Dates are UTC and the end date is included (through 23Z).

### Options

| Option | Default | Meaning |
|---|---|---|
| `--start-date`, `--end-date` | required | `YYYY-MM-DD` |
| `--freq` | `1h` | `1h`, `3h`, `6h` or `12h` |
| `--region` | `great-lakes` if no area is given | Named preset; overrides manual bounds |
| `--north` `--south` `--east` `--west` | | Custom box; all four are needed. West longitudes are negative |
| `--no-area-subset` | off | Keep the full CONUS grid |
| `--include-gust` | off | Add surface gust |
| `--output-dir` | `./wind_data` | Output directory |
| `--output-name` | generated | Custom filename |
| `--source` | `aws` | `aws`, `google`, `azure` or `nomads` (recent days only). Only this source is used |
| `--max-threads` | `50` | Parallel downloads |
| `--batch-size` | `168` | Files per batch; `0` for one batch |
| `--retries` | `2` | Extra attempts for hours that fail, after pauses of 5 s, 10 s and so on; `0` turns this off |
| `--save-dir` | temporary | Keep the downloaded full-area files here |
| `--resume` | off | Keep hours already saved and fetch only the rest |
| `--verbose`, `-v` | off | Debug logging, including the full list of missing hours |
| `--log-file` | | Also write the log to a file |
| `--version` | | Print the version |

### Region presets

| Region | North | South | East | West | Covers |
|---|---|---|---|---|---|
| `great-lakes` | 46.5 | 41.5 | −80.0 | −88.0 | Lakes Michigan, Huron, St. Clair and Erie west of 80°W (not Superior or Ontario) |
| `sf-bay` | 38.5 | 37.0 | −121.5 | −123.5 | San Francisco Bay area |
| `puget-sound` | 49.0 | 47.0 | −122.0 | −124.0 | Puget Sound and the eastern Strait of Juan de Fuca |
| `charleston` | 33.5 | 32.0 | −79.0 | −81.0 | Charleston, SC coastal waters |

To add one, edit `REGION_PRESETS` near the top of `hrrr_retrieval.py`.

## Output

The filename is
`hrrr_wind[_gust]_{region|area|conus}_{freq}_F00_{start}_to_{end}.grib2`, for example
`hrrr_wind_gust_great-lakes_1h_F00_20250711_to_20250723.grib2`. An existing file of the same name
is replaced. All custom boxes are labelled `area`, so use `--output-name` or separate output
directories to keep two of them for the same dates.

Fields are in time order. Within an hour, gust comes first when included:

```
1:0:d=2025071100:GUST:surface:anl:
2:51812:d=2025071100:UGRD:10 m above ground:anl:
3:110077:d=2025071100:VGRD:10 m above ground:anl:
4:168342:d=2025071101:GUST:surface:anl:
```

Wind components are in m/s on the HRRR 3 km Lambert grid, and are **grid-relative**: U and V follow
the grid axes, not true east and north. Over the Great Lakes region grid north is about 6–10° east
of true north, so rotate the components before computing wind direction. Speed is unaffected.

Approximate size for the Great Lakes region: 100 KB per hour for wind, 155 KB with gust (about
115 MB for a month of hourly wind and gust).

```bash
wgrib2 -s output.grib2 | head -20                        # first fields
wgrib2 -s output.grib2 | wc -l                           # field count
wgrib2 output.grib2 -match ":UGRD:" -netcdf ugrd.nc      # extract one variable
```

### Missing hours and resuming

Each finished hour is saved in a `.work_*` directory inside the output directory. If every
requested hour is retrieved, the output is written and that directory is removed. Otherwise:

- **Interrupted** (Ctrl+C or termination): no output yet. Run the same command with `--resume`.
- **Hours missing** after the retries: the output is written without them, they are listed, and the exit status is 3.
  `--resume` retries only those hours and rewrites the output. If they are gaps in the archive,
  delete the `.work_*` directory when you are done.

Without `--resume`, saved hours for that request are discarded and it starts again. Changing the
dates, variables or area starts a separate work directory.

| Exit status | Meaning |
|---|---|
| 0 | Complete |
| 1 | Error, or nothing retrieved |
| 2 | Invalid arguments |
| 3 | Output written, some hours missing |
| 130 | Interrupted |

## Troubleshooting

| Problem | What to do |
|---|---|
| "wgrib2 required for area subsetting" | Install wgrib2 or use `--no-area-subset` |
| Hours missing | Retry with `--resume`, or try another `--source`. The 2014–2016 archive has real gaps, and the latest hours take a while to appear |
| "No files were retrieved" | Check the dates and your connection; try a single recent day |
| Slow downloads | Raise `--max-threads`, or switch `--source` |
| Unreliable connection | `--batch-size 24 --max-threads 10 --retries 5`, then `--resume` if needed |
| High disk or memory use | Lower `--batch-size` |

### Checking files made with 1.0.0

This lists fields that appear more than once. A good file prints nothing:

```bash
wgrib2 -s file.grib2 | cut -d: -f3-5 | sort | uniq -d
```

Each repeated hour has displaced another hour that is now missing. Download the affected date range
again with the current version.

## Use from Python

```python
from hrrr_retrieval import estimate_file_size, get_region_presets, main

get_region_presets()                            # {'great-lakes': {'north': 46.5, ...}, ...}
estimate_file_size(744, include_gust=True)      # about 113 (MB)
status = main(["--start-date", "2025-07-11", "--end-date", "2025-07-11"])  # exit status
```

## Tests

```bash
pip install -r requirements-dev.txt
python -m pytest -q        # offline: no downloads, wgrib2 not needed
```

## Limitations

- Analysis hour (F00) only; no forecast hours
- 10 m wind and surface gust only; GRIB2 output only
- HRRR data start on 2014-09-30
- HRRR is due to be replaced by RRFS, which will need changes here

## Related repositories

- [hrrr-location-analysis](https://github.com/jrehm/hrrr-location-analysis): HRRR wind climatology
  for sailing venues, forked from this tool
- [hrrr-noaa-buoy-correlation-analysis](https://github.com/jrehm/hrrr-noaa-buoy-correlation-analysis):
  HRRR compared with buoy observations
- [buoy-wind-analysis](https://github.com/jrehm/buoy-wind-analysis): NOAA buoy wind analysis

## Data sources and credits

- [NOAA HRRR archive on AWS Open Data](https://registry.opendata.aws/noaa-hrrr-pds/)
- [HRRR](https://rapidrefresh.noaa.gov/hrrr/), NOAA
- [Herbie](https://github.com/blaylockbk/Herbie) by Brian Blaylock
- [wgrib2](https://www.cpc.ncep.noaa.gov/products/wesley/wgrib2/), NOAA

Author: J. Rehm, with Claude. [MIT license](LICENSE).
