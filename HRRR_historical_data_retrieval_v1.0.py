#!/usr/bin/env python
"""
HRRR Historical Data Retrieval v1.0

Retrieves historical HRRR wind data using FastHerbie for parallelized downloads.

Features:
- Uses FastHerbie for efficient parallel downloads
- Native Herbie subsetting (cloud-side filtering)
- Optional local area subsetting via wgrib2
- Flexible date range and frequency options
- Named region presets for common sailing areas
- Progress tracking and statistics
- Resume capability via state file

Author: Claude (refactored to FastHerbie)
"""

from herbie import Herbie, FastHerbie
import pandas as pd
from datetime import datetime, timedelta
import argparse
import os
import subprocess
import tempfile
import sys
import time
import logging
import json
import re
from pathlib import Path
import signal
import atexit

# Set up logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    datefmt='%Y-%m-%d %H:%M:%S'
)
logger = logging.getLogger('hrrr_fastherbie')

# Named region presets (north, south, east, west)
REGION_PRESETS = {
    "great-lakes": {"north": 46.5, "south": 41.5, "east": -80.0, "west": -88.0},
    "sf-bay": {"north": 38.5, "south": 37.0, "east": -121.5, "west": -123.5},
    "puget-sound": {"north": 49.0, "south": 47.0, "east": -122.0, "west": -124.0},
    "charleston": {"north": 33.5, "south": 32.0, "east": -79.0, "west": -81.0},
}

# Variable presets
VARIABLE_PRESETS = {
    "wind": ":(?:UGRD|VGRD):10 m above ground:",
    "wind-gust": ":(?:UGRD|VGRD):10 m above ground:|:GUST:surface:",
}

# HRRR data availability start date
HRRR_START_DATE = datetime(2014, 9, 30)

# Global variables for cleanup
temp_dirs = []


def cleanup_temp_dirs():
    """Clean up temporary directories on exit"""
    for temp_dir in temp_dirs:
        try:
            if os.path.exists(temp_dir):
                for file in os.listdir(temp_dir):
                    try:
                        os.remove(os.path.join(temp_dir, file))
                    except OSError:
                        pass
                os.rmdir(temp_dir)
                logger.debug(f"Cleaned up temporary directory: {temp_dir}")
        except Exception as e:
            logger.debug(f"Failed to clean up {temp_dir}: {e}")


atexit.register(cleanup_temp_dirs)


def signal_handler(sig, frame):
    """Handle interruption signals"""
    logger.info("Received interrupt signal, cleaning up and exiting...")
    cleanup_temp_dirs()
    sys.exit(0)


signal.signal(signal.SIGINT, signal_handler)
signal.signal(signal.SIGTERM, signal_handler)


def format_size(size_bytes):
    """Format size in bytes to a human-readable string"""
    if size_bytes < 0:
        return "0 B"
    for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
        if size_bytes < 1024.0 or unit == 'TB':
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0


def find_wgrib2():
    """Find wgrib2 executable"""
    paths_to_try = [
        ["which", "wgrib2"],
        ["ls", "/usr/local/bin/wgrib2"],
        ["ls", "/opt/homebrew/bin/wgrib2"],
        ["ls", "./wgrib2"],
        ["ls", "/usr/bin/wgrib2"],
    ]
    
    for cmd in paths_to_try:
        try:
            result = subprocess.run(cmd, capture_output=True, text=True)
            if result.returncode == 0:
                wgrib2_path = result.stdout.strip() if cmd[0] == "which" else cmd[1]
                logger.info(f"Found wgrib2 at: {wgrib2_path}")
                return wgrib2_path
        except OSError:
            continue
    
    logger.warning("No wgrib2 found in system path or common locations")
    return None


def subset_area_wgrib2(input_file, output_file, bbox, wgrib2_path):
    """Use wgrib2 to subset a GRIB2 file to a bounding box"""
    # bbox format: [west, east, south, north]
    area_cmd = f'{wgrib2_path} {input_file} -small_grib {bbox[0]}:{bbox[1]} {bbox[2]}:{bbox[3]} {output_file}'
    
    try:
        subprocess.run(area_cmd, shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, check=True)
        
        if os.path.exists(output_file) and os.path.getsize(output_file) > 0:
            return True
        return False
    except subprocess.CalledProcessError as e:
        logger.warning(f"wgrib2 area subset failed: {e}")
        return False


def load_state(state_file):
    """Load processing state from file"""
    if os.path.exists(state_file):
        try:
            with open(state_file, 'r') as f:
                return json.load(f)
        except Exception as e:
            logger.warning(f"Could not load state file: {e}")
    return {"processed_dates": []}


def save_state(state_file, state):
    """Save processing state to file"""
    try:
        with open(state_file, 'w') as f:
            json.dump(state, f)
    except Exception as e:
        logger.warning(f"Could not save state file: {e}")


def parse_date(date_str):
    """Parse date string in various formats"""
    formats = ["%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"]
    for fmt in formats:
        try:
            return datetime.strptime(date_str, fmt)
        except ValueError:
            continue
    raise ValueError(f"Could not parse date: {date_str}. Use YYYY-MM-DD format.")


def get_region_presets():
    """Return region presets for UI integration"""
    return REGION_PRESETS


def estimate_file_size(num_hours, include_gust=False, area_subset=True):
    """
    Estimate output file size based on parameters.
    Returns estimate in MB. For UI integration.
    
    Based on observed data:
    - Wind only (UGRD+VGRD), area subset: ~100KB/hour
    - Wind+Gust, area subset: ~155KB/hour
    - Full CONUS would be ~20x larger
    """
    if area_subset:
        kb_per_hour = 155 if include_gust else 100
    else:
        kb_per_hour = 3100 if include_gust else 2000  # Rough estimate for full CONUS
    
    return (num_hours * kb_per_hour) / 1024  # Return MB


def main():
    parser = argparse.ArgumentParser(
        description="Download HRRR wind data using FastHerbie",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    
    # Date range arguments
    parser.add_argument("--start-date", type=str, required=True,
                        help="Start date (YYYY-MM-DD)")
    parser.add_argument("--end-date", type=str, required=True,
                        help="End date (YYYY-MM-DD)")
    
    # Model and source
    parser.add_argument("--model", default="hrrr", choices=["hrrr", "gfs"],
                        help="Model to use")
    parser.add_argument("--source", default="aws",
                        choices=["aws", "google", "azure", "nomads"],
                        help="Data source")
    
    # Time frequency
    parser.add_argument("--freq", default="1h", choices=["1h", "3h", "6h", "12h"],
                        help="Time frequency")
    
    # Region/bounding box - either use preset or specify manually
    parser.add_argument("--region", choices=list(REGION_PRESETS.keys()),
                        help="Named region preset (overrides manual bbox)")
    parser.add_argument("--north", type=float, help="North latitude")
    parser.add_argument("--south", type=float, help="South latitude")
    parser.add_argument("--east", type=float, help="East longitude")
    parser.add_argument("--west", type=float, help="West longitude")
    parser.add_argument("--no-area-subset", action="store_true",
                        help="Skip area subsetting (download full CONUS)")
    
    # Variables
    parser.add_argument("--include-gust", action="store_true",
                        help="Include wind gust data (default: wind only)")
    
    # Output options
    parser.add_argument("--output-dir", default="./wind_data",
                        help="Output directory")
    parser.add_argument("--output-name", type=str, default=None,
                        help="Custom output filename (optional)")
    
    # Processing options
    parser.add_argument("--max-threads", type=int, default=50,
                        help="Maximum threads for downloads")
    parser.add_argument("--batch-size", type=int, default=168,
                        help="Hours per batch (0=all at once)")
    parser.add_argument("--save-dir", default=None,
                        help="Directory for Herbie cache")
    parser.add_argument("--resume", action="store_true",
                        help="Resume from state file")
    
    # Logging
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="Verbose logging")
    parser.add_argument("--log-file", help="Log to file")
    
    args = parser.parse_args()
    
    # Configure logging
    if args.verbose:
        logger.setLevel(logging.DEBUG)
    
    if args.log_file:
        file_handler = logging.FileHandler(args.log_file)
        file_handler.setFormatter(logging.Formatter('%(asctime)s - %(levelname)s - %(message)s'))
        logger.addHandler(file_handler)
        logger.propagate = False
    
    # Parse dates
    try:
        start_date = parse_date(args.start_date)
        end_date = parse_date(args.end_date)
        # Set end_date to end of day
        end_date = end_date.replace(hour=23, minute=0, second=0)
    except ValueError as e:
        logger.error(str(e))
        sys.exit(1)
    
    # Validate date range
    if start_date > end_date:
        logger.error("Start date must be before end date")
        sys.exit(1)
    
    if args.model == "hrrr" and start_date < HRRR_START_DATE:
        logger.error(f"HRRR data not available before {HRRR_START_DATE.strftime('%Y-%m-%d')}")
        sys.exit(1)
    
    # Resolve bounding box
    bbox = None
    if not args.no_area_subset:
        if args.region:
            preset = REGION_PRESETS[args.region]
            bbox = [preset["west"], preset["east"], preset["south"], preset["north"]]
            logger.info(f"Using region preset: {args.region}")
        elif all([args.north, args.south, args.east, args.west]):
            bbox = [args.west, args.east, args.south, args.north]
            logger.info(f"Using custom bbox: W={args.west}, E={args.east}, S={args.south}, N={args.north}")
        else:
            # Default to Great Lakes
            preset = REGION_PRESETS["great-lakes"]
            bbox = [preset["west"], preset["east"], preset["south"], preset["north"]]
            logger.info("Using default region: great-lakes")
    
    # Check for wgrib2 if area subsetting is enabled
    wgrib2_path = None
    if bbox:
        wgrib2_path = find_wgrib2()
        if not wgrib2_path:
            logger.error("wgrib2 required for area subsetting. Use --no-area-subset to skip.")
            sys.exit(1)
    
    # Create output directory
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    
    # Build search string
    search_string = VARIABLE_PRESETS["wind-gust"] if args.include_gust else VARIABLE_PRESETS["wind"]
    
    # Create date range
    date_range = pd.date_range(start_date, end_date, freq=args.freq)
    logger.info(f"Processing {len(date_range)} time points from {start_date} to {end_date}")
    logger.info(f"Frequency: {args.freq}, Variables: {'wind+gust' if args.include_gust else 'wind only'}")
    
    # Estimate file size
    est_size = estimate_file_size(len(date_range), args.include_gust, bbox is not None)
    logger.info(f"Estimated output size: ~{est_size:.1f} MB")
    
    # State file for resume
    state_file_name = f".hrrr_state_{start_date.strftime('%Y%m%d')}_{end_date.strftime('%Y%m%d')}.json"
    state_file = os.path.join(args.output_dir, state_file_name)
    state = {"processed_dates": []}
    
    if args.resume:
        state = load_state(state_file)
        processed_set = set(state["processed_dates"])
        original_count = len(date_range)
        date_range = pd.DatetimeIndex([d for d in date_range if d.isoformat() not in processed_set])
        logger.info(f"Resuming: {original_count - len(date_range)} already done, {len(date_range)} remaining")
    
    if len(date_range) == 0:
        logger.info("All dates already processed!")
        return
    
    # Create temp directory
    temp_dir = tempfile.mkdtemp()
    temp_dirs.append(temp_dir)
    logger.info(f"Using temp directory: {temp_dir}")
    
    save_dir = args.save_dir if args.save_dir else temp_dir
    
    # Test Herbie connection
    logger.info("Testing Herbie connection...")
    try:
        test_h = Herbie(date_range[0], model=args.model, product="sfc", fxx=0, source=args.source)
        logger.info(f"Herbie connection OK: {test_h.grib}")
    except Exception as e:
        logger.error(f"Herbie connection failed: {e}")
        sys.exit(1)
    
    # Stats
    stats = {
        "start_time": time.time(),
        "downloaded_files": 0,
        "downloaded_bytes": 0,
        "final_bytes": 0,
        "failed": 0
    }
    
    # Process in batches
    all_downloaded_files = []
    
    if args.batch_size == 0 or args.batch_size >= len(date_range):
        batches = [date_range]
        logger.info(f"Processing all {len(date_range)} files in a single batch")
    else:
        batches = [date_range[i:i + args.batch_size] for i in range(0, len(date_range), args.batch_size)]
        logger.info(f"Processing {len(batches)} batches of up to {args.batch_size} files each")
    
    logger.info(f"Search string: {search_string}")
    
    date_pattern = re.compile(r'hrrr[./](\d{8})/.*?\.t(\d{2})z')
    
    for batch_num, batch_dates in enumerate(batches):
        batch_start = time.time()
        logger.info(f"\n=== Batch {batch_num + 1}/{len(batches)}: {len(batch_dates)} files ===")
        
        try:
            FH = FastHerbie(
                batch_dates.tolist(),
                model=args.model,
                product="sfc",
                fxx=[0],
                source=args.source,
                max_threads=args.max_threads
            )
            
            existing = FH.file_exists
            logger.info(f"Found {len(existing)}/{len(batch_dates)} files available")
            
            if not existing:
                logger.warning(f"No files found for batch {batch_num + 1}")
                stats["failed"] += len(batch_dates)
                continue
            
            download_threads = min(len(existing), args.max_threads)
            logger.info(f"Downloading ({download_threads} threads)")
            downloaded_paths = FH.download(
                search=search_string,
                max_threads=download_threads,
                save_dir=save_dir
            )
            
            for path in downloaded_paths:
                if path and os.path.exists(path):
                    file_size = os.path.getsize(path)
                    stats["downloaded_bytes"] += file_size
                    stats["downloaded_files"] += 1
                    
                    path_str = str(path)
                    match = date_pattern.search(path_str)
                    if match:
                        date_str = match.group(1)
                        hour_str = match.group(2)
                        file_date = datetime.strptime(f"{date_str}{hour_str}", "%Y%m%d%H")
                    else:
                        file_date = datetime.min
                        logger.warning(f"Could not extract date from path: {path_str}")
                    
                    if bbox and wgrib2_path:
                        area_file = os.path.join(temp_dir, f"area_{os.path.basename(path)}")
                        if subset_area_wgrib2(str(path), area_file, bbox, wgrib2_path):
                            all_downloaded_files.append((file_date, area_file))
                        else:
                            all_downloaded_files.append((file_date, str(path)))
                            logger.warning(f"Area subset failed for {path}")
                    else:
                        all_downloaded_files.append((file_date, str(path)))
                    
                    if file_date and file_date != datetime.min:
                        state["processed_dates"].append(file_date.isoformat())
                else:
                    stats["failed"] += 1
            
            save_state(state_file, state)
            
        except Exception as e:
            logger.error(f"Batch {batch_num + 1} failed: {e}")
            stats["failed"] += len(batch_dates)
            continue
        
        batch_time = time.time() - batch_start
        logger.info(f"Batch {batch_num + 1} completed in {batch_time:.1f}s")
        
        elapsed = time.time() - stats["start_time"]
        remaining_batches = len(batches) - (batch_num + 1)
        if batch_num > 0 and remaining_batches > 0:
            avg_batch_time = elapsed / (batch_num + 1)
            est_remaining = avg_batch_time * remaining_batches
            logger.info(f"Progress: {((batch_num + 1) / len(batches)) * 100:.1f}% - ~{est_remaining/60:.1f}m remaining")
    
    if not all_downloaded_files:
        logger.error("No files were downloaded successfully")
        return
    
    logger.info(f"\nCombining {len(all_downloaded_files)} files...")
    
    # Generate output filename
    if args.output_name:
        output_filename = args.output_name
    else:
        gust_str = "_gust" if args.include_gust else ""
        area_str = f"_{args.region}" if args.region else ("_area" if bbox else "_conus")
        freq_str = f"_{args.freq}"
        date_str = f"_{start_date.strftime('%Y%m%d')}_to_{end_date.strftime('%Y%m%d')}"
        output_filename = f"{args.model}_wind{gust_str}{area_str}{freq_str}_F00{date_str}.grib2"
    
    output_path = os.path.join(args.output_dir, output_filename)
    
    # Concatenate files in chronological order
    all_downloaded_files.sort(key=lambda x: x[0] if x[0] else datetime.min)
    with open(output_path, 'wb') as outfile:
        for file_date, filepath in all_downloaded_files:
            if os.path.exists(filepath):
                with open(filepath, 'rb') as infile:
                    outfile.write(infile.read())
    
    stats["final_bytes"] = os.path.getsize(output_path)
    
    # Cleanup
    logger.info("Cleaning up temporary files...")
    for file_date, filepath in all_downloaded_files:
        try:
            if os.path.exists(filepath) and temp_dir in filepath:
                os.remove(filepath)
        except OSError:
            pass
    
    try:
        if os.path.exists(state_file):
            os.remove(state_file)
    except OSError:
        pass
    
    # Summary
    total_time = time.time() - stats["start_time"]
    
    logger.info("\n===== PROCESSING SUMMARY =====")
    logger.info(f"Completed in {total_time/60:.1f} minutes")
    logger.info(f"Files downloaded: {stats['downloaded_files']}")
    logger.info(f"Files failed: {stats['failed']}")
    logger.info(f"Downloaded: {format_size(stats['downloaded_bytes'])}")
    logger.info(f"Final size: {format_size(stats['final_bytes'])}")
    
    if stats['downloaded_bytes'] > 0 and bbox:
        reduction = 100 * (1 - stats['final_bytes'] / stats['downloaded_bytes'])
        logger.info(f"Size reduction from area subset: {reduction:.1f}%")
    
    if stats['downloaded_files'] > 0 and total_time > 0:
        logger.info(f"Average time per file: {total_time / stats['downloaded_files']:.2f}s")
        logger.info(f"Download speed: {stats['downloaded_bytes'] / (1024*1024) / (total_time/60):.2f} MB/min")
    
    logger.info(f"\nOutput: {output_path}")
    
    print(f"\n✓ Complete! Output: {output_path}")
    print(f"  Size: {format_size(stats['final_bytes'])}")
    print(f"  Files: {stats['downloaded_files']}, Time: {total_time/60:.1f}m")


if __name__ == "__main__":
    main()
