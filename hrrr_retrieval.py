#!/usr/bin/env python3
"""
HRRR Historical Data Retrieval

Downloads historical HRRR analysis (F00) 10 m wind, and optionally surface gust,
from the NOAA archives, crops it to a bounding box with wgrib2 and writes one
chronologically ordered GRIB2 file.

Pipeline: FastHerbie finds the files -> Herbie downloads only the requested
fields -> wgrib2 crops each hour -> the hours are checked and concatenated.

Hours that fail are retried at the end of the run (--retries).

Each finished hour is saved as its own file, named by its valid time, in a work
directory inside the output directory. That makes an interrupted or incomplete
run resumable (--resume); the work directory is removed once every hour is in
the output.

Exit codes: 0 complete, 1 error or nothing retrieved, 2 bad arguments,
3 output written but some hours are missing, 130 interrupted.
"""

import argparse
import hashlib
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import pandas as pd

__version__ = "2.1.0"

logger = logging.getLogger("hrrr_retrieval")

# Named region presets (degrees; west and east are negative in the western hemisphere)
REGION_PRESETS = {
    "great-lakes": {"north": 46.5, "south": 41.5, "east": -80.0, "west": -88.0},
    "sf-bay": {"north": 38.5, "south": 37.0, "east": -121.5, "west": -123.5},
    "puget-sound": {"north": 49.0, "south": 47.0, "east": -122.0, "west": -124.0},
    "charleston": {"north": 33.5, "south": 32.0, "east": -79.0, "west": -81.0},
}
DEFAULT_REGION = "great-lakes"

# Variable presets: Herbie search regex, and the fields every hour must contain
VARIABLE_PRESETS = {
    "wind": ":(?:UGRD|VGRD):10 m above ground:",
    "wind-gust": ":(?:UGRD|VGRD):10 m above ground:|:GUST:surface:",
}
REQUIRED_FIELDS = {
    "wind": {"UGRD", "VGRD"},
    "wind-gust": {"UGRD", "VGRD", "GUST"},
}

# Azure is not offered: Herbie reaches it through a rate-limited signing service, so most of a
# batch is reported as missing.
SOURCES = ["aws", "google", "nomads"]

# Pause before retry number n is n times this many seconds
RETRY_PAUSE_S = 5

# HRRR data availability start date
HRRR_START_DATE = datetime(2014, 9, 30)

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_INCOMPLETE = 3
EXIT_INTERRUPTED = 130


def format_size(size_bytes):
    """Format size in bytes to a human-readable string"""
    if size_bytes < 0:
        return "0 B"
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size_bytes < 1024.0 or unit == "TB":
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0


def parse_date(date_str):
    """Parse date string in various formats"""
    for fmt in ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"]:
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    raise ValueError(f"Could not parse date: {date_str}. Use YYYY-MM-DD format.")


def get_region_presets():
    """Return a copy of the region presets, for UI integration"""
    return {name: dict(bounds) for name, bounds in REGION_PRESETS.items()}


def estimate_file_size(num_hours, include_gust=False, area_subset=True):
    """
    Estimate output file size in MB. For UI integration.

    Based on observed sizes for the great-lakes region:
    - Wind only (UGRD+VGRD), area subset: ~100 KB/hour
    - Wind+gust, area subset: ~155 KB/hour
    - Full CONUS is roughly 20x larger
    """
    if area_subset:
        kb_per_hour = 155 if include_gust else 100
    else:
        kb_per_hour = 3100 if include_gust else 2000

    return (num_hours * kb_per_hour) / 1024


def resolve_region(region=None, north=None, south=None, east=None, west=None,
                   no_area_subset=False):
    """
    Work out the area to extract.

    Returns (label, bbox) where bbox is [west, east, south, north], or None for
    the full CONUS grid. A named region takes precedence over manual bounds.
    Raises ValueError for incomplete or impossible manual bounds.
    """
    if no_area_subset:
        return "conus", None

    manual = {"north": north, "south": south, "east": east, "west": west}
    given = [name for name, value in manual.items() if value is not None]

    if region:
        if given:
            logger.warning(f"--region {region} overrides the manual bounds")
        label, bounds = region, REGION_PRESETS[region]
    elif given:
        if len(given) < 4:
            absent = ", ".join(f"--{name}" for name in manual if name not in given)
            raise ValueError(f"A custom bounding box needs all four bounds; missing {absent}")
        label, bounds = "area", manual
    else:
        label, bounds = DEFAULT_REGION, REGION_PRESETS[DEFAULT_REGION]

    if not -90 <= bounds["south"] < bounds["north"] <= 90:
        raise ValueError("Latitudes must satisfy -90 <= south < north <= 90")
    if not -180 <= bounds["west"] < bounds["east"] <= 360:
        raise ValueError("Longitudes must satisfy -180 <= west < east <= 360")

    return label, [bounds["west"], bounds["east"], bounds["south"], bounds["north"]]


def output_filename(label, include_gust, freq, start_date, end_date):
    """Auto-generated output filename"""
    gust = "_gust" if include_gust else ""
    return (f"hrrr_wind{gust}_{label}_{freq}_F00_"
            f"{start_date:%Y%m%d}_to_{end_date:%Y%m%d}.grib2")


def work_dir_for(output_dir, start_date, end_date, variables, bbox):
    """
    Directory holding the finished hours of one request.

    The name includes a hash of the variables and area, so that --resume never
    mixes hours extracted with different settings.
    """
    settings = hashlib.sha1(f"{variables}|{bbox}".encode()).hexdigest()[:8]
    return Path(output_dir) / f".work_{start_date:%Y%m%d}_{end_date:%Y%m%d}_{settings}"


def hour_path(work_dir, valid_time):
    """File holding one finished hour. Named by valid time, so it is unique."""
    return Path(work_dir) / f"{valid_time:%Y%m%d%H}.grib2"


def find_wgrib2():
    """Find the wgrib2 executable"""
    candidates = [
        "wgrib2",
        "/opt/homebrew/bin/wgrib2",
        "/usr/local/bin/wgrib2",
        "/usr/bin/wgrib2",
        "./wgrib2",
    ]
    for candidate in candidates:
        found = shutil.which(candidate)
        if found:
            return found
    return None


def subset_area_wgrib2(input_file, output_file, bbox, wgrib2_path):
    """Use wgrib2 to subset a GRIB2 file to a bounding box [west, east, south, north]"""
    command = [
        wgrib2_path, str(input_file), "-small_grib",
        f"{bbox[0]}:{bbox[1]}", f"{bbox[2]}:{bbox[3]}", str(output_file),
    ]
    try:
        subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       text=True, check=True)
    except (subprocess.CalledProcessError, OSError) as e:
        detail = getattr(e, "stderr", None) or e
        logger.warning(f"wgrib2 area subset failed: {str(detail).strip()}")
        return False

    return os.path.exists(output_file) and os.path.getsize(output_file) > 0


def check_hour_file(path, valid_time, required_fields, wgrib2_path):
    """
    Check that a GRIB2 file holds the required fields, all for the expected hour.

    Returns None if the file is good, otherwise a description of the problem.
    Without wgrib2 only the file's presence and size can be checked.
    """
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return "file is missing or empty"
    if not wgrib2_path:
        return None

    try:
        result = subprocess.run([wgrib2_path, str(path), "-s"], capture_output=True,
                                text=True, check=True)
    except (subprocess.CalledProcessError, OSError) as e:
        return f"wgrib2 could not read the file ({e})"

    # Inventory lines look like 1:0:d=2025071100:UGRD:10 m above ground:anl:
    records = [line.split(":") for line in result.stdout.splitlines() if line.strip()]
    expected = f"d={valid_time:%Y%m%d%H}"
    wrong_times = sorted({r[2] for r in records if r[2] != expected})
    if wrong_times:
        return f"expected {expected}, found {', '.join(wrong_times)}"
    absent = required_fields - {r[3] for r in records}
    if absent:
        return f"missing fields: {', '.join(sorted(absent))}"
    return None


def download_batch(times, search, source, save_dir, max_threads):
    """
    Download the requested fields for a batch of hours.

    Returns {valid time: downloaded path}. Hours that are not in the archive or
    fail to download are simply absent from the result.
    """
    from herbie import FastHerbie  # imported here so that importing this module stays light

    herbie_files = FastHerbie(
        list(times),
        model="hrrr",
        product="sfc",
        fxx=[0],
        priority=[source],  # Herbie ignores a `source` argument here
        save_dir=save_dir,
        max_threads=max_threads,
    ).file_exists

    logger.info(f"Found {len(herbie_files)}/{len(times)} files available")
    if not herbie_files:
        return {}

    threads = min(len(herbie_files), max_threads)
    logger.info(f"Downloading ({threads} threads)")

    downloaded = {}
    pool = ThreadPoolExecutor(threads)
    try:
        futures = {
            # overwrite: Herbie would otherwise hand back a partial file left by a failed attempt
            pool.submit(h.download, search, save_dir=save_dir, overwrite=True,
                        errors="raise", verbose=False): h
            for h in herbie_files
        }
        for future in as_completed(futures):
            valid_time = pd.Timestamp(futures[future].date)
            try:
                downloaded[valid_time] = Path(future.result())
            except Exception as e:
                logger.warning(f"Download failed for {valid_time:%Y-%m-%d %H}Z: "
                               f"{type(e).__name__}: {e}")
    finally:
        # On an interrupt, drop the queued downloads and wait only for those in flight
        pool.shutdown(wait=True, cancel_futures=True)
    return downloaded


def save_hour(raw_file, valid_time, work_dir, bbox, required_fields, wgrib2_path):
    """
    Crop (if requested) and check one downloaded hour, then store it in the work directory.

    The file appears under its final name only if it passed, so every file found
    there on --resume is complete. Returns True on success.
    """
    final = hour_path(work_dir, valid_time)
    partial = final.with_suffix(".part")
    label = f"{valid_time:%Y-%m-%d %H}Z"

    try:
        if not raw_file.is_file():
            logger.warning(f"No file was downloaded for {label}")
            return False
        if bbox:
            if not subset_area_wgrib2(raw_file, partial, bbox, wgrib2_path):
                logger.warning(f"Area subset failed for {label}")
                return False
        else:
            shutil.copyfile(raw_file, partial)

        problem = check_hour_file(partial, valid_time, required_fields, wgrib2_path)
        if problem:
            logger.warning(f"Rejected {label}: {problem}")
            return False

        os.replace(partial, final)
        return True
    finally:
        partial.unlink(missing_ok=True)


def concatenate(files, output_path):
    """Concatenate GRIB2 files in the given order, replacing output_path only when done"""
    output_path = Path(output_path)
    partial = output_path.with_name(output_path.name + ".part")
    try:
        with open(partial, "wb") as outfile:
            for path in files:
                with open(path, "rb") as infile:
                    shutil.copyfileobj(infile, outfile)
        os.replace(partial, output_path)
    finally:
        partial.unlink(missing_ok=True)


def fetch_pass(times, args, variables, bbox, work_dir, save_dir, wgrib2_path, stats):
    """Go through the given hours once, in batches, storing each good one in the work directory"""
    size = args.batch_size or len(times)
    batches = [times[i:i + size] for i in range(0, len(times), size)]
    search = VARIABLE_PRESETS[variables]
    logger.info(f"Processing {len(batches)} batch(es) of up to {min(size, len(times))} files")

    started = time.time()
    for number, batch in enumerate(batches, start=1):
        logger.info(f"=== Batch {number}/{len(batches)}: {len(batch)} files ===")
        try:
            downloaded = download_batch(batch, search, args.source, save_dir,
                                        args.max_threads)
        except ImportError:
            raise
        except Exception as e:
            logger.error(f"Batch {number} failed: {e}")
            continue

        for valid_time, raw_file in sorted(downloaded.items()):
            if raw_file.is_file():
                stats["downloaded_files"] += 1
                stats["downloaded_bytes"] += raw_file.stat().st_size
            save_hour(raw_file, valid_time, work_dir, bbox,
                      REQUIRED_FIELDS[variables], wgrib2_path)
            if not args.save_dir:
                raw_file.unlink(missing_ok=True)

        if number < len(batches):
            per_batch = (time.time() - started) / number
            remaining = per_batch * (len(batches) - number)
            logger.info(f"Progress: {number / len(batches):.0%} - "
                        f"~{remaining / 60:.1f}m remaining")


def fetch_hours(times, args, bbox, variables, work_dir, wgrib2_path, stats):
    """Fetch the given hours, then go back for any that failed, up to args.retries times"""
    logger.info(f"Search string: {VARIABLE_PRESETS[variables]}")

    with tempfile.TemporaryDirectory(prefix="hrrr_", ignore_cleanup_errors=True) as temp_dir:
        save_dir = Path(args.save_dir or temp_dir)

        pending = times
        for attempt in range(args.retries + 1):
            if attempt:
                pause = RETRY_PAUSE_S * attempt
                logger.info(f"Retry {attempt}/{args.retries} in {pause}s, "
                            f"hours left: {len(pending)}")
                time.sleep(pause)
            fetch_pass(pending, args, variables, bbox, work_dir, save_dir,
                       wgrib2_path, stats)
            pending = [t for t in pending if not hour_path(work_dir, t).exists()]
            if not pending:
                break


def run(args):
    """Carry out one retrieval request. Returns an exit code."""
    try:
        start_date = parse_date(args.start_date)
        end_date = parse_date(args.end_date).replace(hour=23)
        label, bbox = resolve_region(args.region, args.north, args.south, args.east,
                                     args.west, args.no_area_subset)
    except ValueError as e:
        logger.error(str(e))
        return EXIT_ERROR

    if start_date > end_date:
        logger.error("Start date must be before end date")
        return EXIT_ERROR
    if start_date < HRRR_START_DATE:
        logger.error(f"HRRR data not available before {HRRR_START_DATE:%Y-%m-%d}")
        return EXIT_ERROR

    wgrib2_path = find_wgrib2()
    if wgrib2_path:
        logger.info(f"Found wgrib2 at: {wgrib2_path}")
    elif bbox:
        logger.error("wgrib2 required for area subsetting. Use --no-area-subset to skip.")
        return EXIT_ERROR
    else:
        logger.warning("wgrib2 not found: downloaded files cannot be checked")

    variables = "wind-gust" if args.include_gust else "wind"
    requested = list(pd.date_range(start_date, end_date, freq=args.freq))
    logger.info(f"Area: {label}" + (f" W={bbox[0]} E={bbox[1]} S={bbox[2]} N={bbox[3]}"
                                    if bbox else ""))
    logger.info(f"{len(requested)} time points from {start_date} to {end_date} UTC, "
                f"every {args.freq}, variables: {variables}")
    estimate = estimate_file_size(len(requested), args.include_gust, bbox is not None)
    logger.info(f"Estimated output size: ~{estimate:.1f} MB")

    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / (
        args.output_name
        or output_filename(label, args.include_gust, args.freq, start_date, end_date))

    work_dir = work_dir_for(output_dir, start_date, end_date, variables, bbox)
    if work_dir.exists() and not args.resume:
        logger.info(f"Discarding hours saved by an earlier run (use --resume to keep them): "
                    f"{work_dir}")
        shutil.rmtree(work_dir)
    elif args.resume and not work_dir.exists():
        logger.info("Nothing to resume for these settings; starting from the beginning")
    work_dir.mkdir(exist_ok=True)

    todo = [t for t in requested if not hour_path(work_dir, t).exists()]
    if len(todo) < len(requested):
        logger.info(f"Resuming: {len(requested) - len(todo)} already done, "
                    f"{len(todo)} remaining")

    stats = {"downloaded_files": 0, "downloaded_bytes": 0}
    started = time.time()

    now = pd.Timestamp.now("UTC").tz_localize(None)
    past = [t for t in todo if t <= now]
    if len(past) < len(todo):
        logger.warning(f"{len(todo) - len(past)} requested hours are in the future")
    if past:
        fetch_hours(past, args, bbox, variables, work_dir, wgrib2_path, stats)

    saved = [t for t in requested if hour_path(work_dir, t).exists()]
    missing = [t for t in requested if not hour_path(work_dir, t).exists()]

    if not saved:
        logger.error("No files were retrieved")
        shutil.rmtree(work_dir)
        return EXIT_ERROR

    logger.info(f"Combining {len(saved)} files...")
    concatenate([hour_path(work_dir, t) for t in saved], output_path)
    final_bytes = output_path.stat().st_size
    elapsed = time.time() - started

    logger.info("===== PROCESSING SUMMARY =====")
    logger.info(f"Completed in {elapsed / 60:.1f} minutes")
    logger.info(f"Hours in output: {len(saved)}/{len(requested)}")
    logger.info(f"Files downloaded this run: {stats['downloaded_files']}")
    logger.info(f"Downloaded: {format_size(stats['downloaded_bytes'])}")
    logger.info(f"Final size: {format_size(final_bytes)}")
    if stats["downloaded_files"] and elapsed > 0:
        logger.info(f"Average time per file: {elapsed / stats['downloaded_files']:.2f}s")
        logger.info(f"Download speed: "
                    f"{stats['downloaded_bytes'] / 1024**2 / (elapsed / 60):.2f} MB/min")

    if missing:
        logger.warning(f"{len(missing)} hours are missing from the output:")
        for t in missing[:10]:
            logger.warning(f"  {t:%Y-%m-%d %H}Z")
        for t in missing[10:]:
            logger.debug(f"  {t:%Y-%m-%d %H}Z")
        if len(missing) > 10:
            logger.warning(f"  ... and {len(missing) - 10} more (--verbose lists them all)")
        logger.warning("Run the same command with --resume to retry only the missing hours")
        print(f"\n! Incomplete ({len(missing)} hours missing). Output: {output_path}")
    else:
        shutil.rmtree(work_dir)
        print(f"\n✓ Complete! Output: {output_path}")

    print(f"  Size: {format_size(final_bytes)}")
    print(f"  Hours: {len(saved)}/{len(requested)}, Time: {elapsed / 60:.1f}m")
    return EXIT_INCOMPLETE if missing else EXIT_OK


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return number


def non_negative_int(value):
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be 0 or more")
    return number


def build_parser():
    parser = argparse.ArgumentParser(
        description="Download historical HRRR wind data (analysis hour, F00)",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    # Date range arguments
    parser.add_argument("--start-date", required=True, help="Start date, UTC (YYYY-MM-DD)")
    parser.add_argument("--end-date", required=True,
                        help="End date, UTC, inclusive (YYYY-MM-DD)")

    # Source and frequency
    parser.add_argument("--source", default="aws", choices=SOURCES,
                        help="Data source (nomads keeps only recent days)")
    parser.add_argument("--freq", default="1h", choices=["1h", "3h", "6h", "12h"],
                        help="Time frequency")

    # Region/bounding box - either use preset or specify manually
    parser.add_argument("--region", choices=list(REGION_PRESETS),
                        help=f"Named region preset (overrides manual bounds; "
                             f"{DEFAULT_REGION} if no area is given)")
    parser.add_argument("--north", type=float, help="North latitude")
    parser.add_argument("--south", type=float, help="South latitude")
    parser.add_argument("--east", type=float, help="East longitude")
    parser.add_argument("--west", type=float, help="West longitude")
    parser.add_argument("--no-area-subset", action="store_true",
                        help="Skip area subsetting (keep full CONUS)")

    # Variables
    parser.add_argument("--include-gust", action="store_true",
                        help="Include surface wind gust (default: 10 m wind only)")

    # Output options
    parser.add_argument("--output-dir", default="./wind_data", help="Output directory")
    parser.add_argument("--output-name", help="Custom output filename (optional)")

    # Processing options
    parser.add_argument("--max-threads", type=positive_int, default=50,
                        help="Maximum threads for downloads")
    parser.add_argument("--batch-size", type=non_negative_int, default=168,
                        help="Files per batch (0=all at once)")
    parser.add_argument("--retries", type=non_negative_int, default=2,
                        help="Extra attempts for hours that fail")
    parser.add_argument("--save-dir",
                        help="Keep the downloaded full-area files here "
                             "(default: temporary, deleted after use)")
    parser.add_argument("--resume", action="store_true",
                        help="Keep the hours already saved and fetch only the rest")

    # Logging
    parser.add_argument("--verbose", "-v", action="store_true", help="Verbose logging")
    parser.add_argument("--log-file", help="Also write the log to this file")

    return parser


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv=None):
    args = build_parser().parse_args(argv)

    logging.basicConfig(format="%(asctime)s - %(levelname)s - %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")
    logger.setLevel(logging.DEBUG if args.verbose else logging.INFO)
    file_handler = None
    if args.log_file:
        file_handler = logging.FileHandler(args.log_file)
        file_handler.setFormatter(
            logging.Formatter("%(asctime)s - %(levelname)s - %(message)s"))
        logger.addHandler(file_handler)

    # Treat termination like Ctrl+C so temporary files are cleaned up
    previous_handler = signal.signal(signal.SIGTERM, _interrupt)
    try:
        return run(args)
    except KeyboardInterrupt:
        logger.warning("Interrupted. Run the same command with --resume to continue.")
        return EXIT_INTERRUPTED
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        if file_handler:
            logger.removeHandler(file_handler)
            file_handler.close()


if __name__ == "__main__":
    sys.exit(main())
