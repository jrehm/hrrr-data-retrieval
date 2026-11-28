"""Offline tests: no network, no Herbie downloads, no wgrib2."""
import re
import shutil
import sys
import types
from datetime import datetime
from pathlib import Path

import pandas as pd
import pytest

import hrrr_retrieval as hrrr

ROOT = Path(__file__).resolve().parents[1]


# --- helpers -----------------------------------------------------------------

def test_version_matches_changelog():
    text = (ROOT / "CHANGELOG.md").read_text()
    released = re.search(r"^## \[(\d+\.\d+\.\d+)\]", text, re.M)
    assert released and released.group(1) == hrrr.__version__


@pytest.mark.parametrize("text", ["2025-07-04", "2025/07/04", "20250704"])
def test_parse_date(text):
    assert hrrr.parse_date(text) == datetime(2025, 7, 4)


def test_parse_date_rejects_other_formats():
    with pytest.raises(ValueError):
        hrrr.parse_date("07/04/2025")


def test_estimate_file_size():
    assert hrrr.estimate_file_size(1024) == 100
    assert hrrr.estimate_file_size(1024, include_gust=True) == 155
    assert hrrr.estimate_file_size(1024, area_subset=False) == 2000


def test_region_presets_are_a_copy():
    hrrr.get_region_presets()["sf-bay"]["north"] = 0
    assert hrrr.REGION_PRESETS["sf-bay"]["north"] == 38.5


# --- area selection ----------------------------------------------------------

def test_default_region():
    assert hrrr.resolve_region() == ("great-lakes", [-88.0, -80.0, 41.5, 46.5])


def test_named_region_overrides_manual_bounds():
    label, bbox = hrrr.resolve_region("charleston", north=50, south=40, east=-70, west=-80)
    assert (label, bbox) == ("charleston", [-81.0, -79.0, 32.0, 33.5])


def test_custom_bounds_may_be_zero():
    assert hrrr.resolve_region(north=1, south=0, east=0, west=-1) == ("area", [-1, 0, 0, 1])


def test_partial_bounds_are_an_error():
    with pytest.raises(ValueError, match="--south, --east, --west"):
        hrrr.resolve_region(north=45)


@pytest.mark.parametrize("bounds", [
    dict(north=43, south=45, east=-82, west=-86),
    dict(north=45, south=43, east=-86, west=-82),
])
def test_inverted_bounds_are_an_error(bounds):
    with pytest.raises(ValueError):
        hrrr.resolve_region(**bounds)


def test_no_area_subset():
    assert hrrr.resolve_region("sf-bay", no_area_subset=True) == ("conus", None)


def test_output_filename():
    name = hrrr.output_filename("great-lakes", True, "1h",
                                datetime(2025, 7, 11), datetime(2025, 7, 23, 23))
    assert name == "hrrr_wind_gust_great-lakes_1h_F00_20250711_to_20250723.grib2"


# --- checking one hour -------------------------------------------------------

def fake_inventory(monkeypatch, lines):
    monkeypatch.setattr(hrrr.subprocess, "run",
                        lambda *a, **k: types.SimpleNamespace(stdout="\n".join(lines)))


@pytest.mark.parametrize("lines, problem", [
    (["1:0:d=2025070203:UGRD:10 m above ground:anl:",
      "2:9:d=2025070203:VGRD:10 m above ground:anl:"], None),
    (["1:0:d=2025070303:UGRD:10 m above ground:anl:",
      "2:9:d=2025070303:VGRD:10 m above ground:anl:"], "found d=2025070303"),
    (["1:0:d=2025070203:UGRD:10 m above ground:anl:"], "missing fields: VGRD"),
])
def test_check_hour_file(tmp_path, monkeypatch, lines, problem):
    path = tmp_path / "hour.grib2"
    path.write_bytes(b"GRIB")
    fake_inventory(monkeypatch, lines)
    result = hrrr.check_hour_file(path, datetime(2025, 7, 2, 3), {"UGRD", "VGRD"}, "wgrib2")
    assert result is None if problem is None else problem in result


def test_check_hour_file_rejects_empty_file(tmp_path):
    path = tmp_path / "hour.grib2"
    path.touch()
    assert hrrr.check_hour_file(path, datetime(2025, 7, 2), set(), None)


# --- download ----------------------------------------------------------------

def test_download_batch_uses_the_requested_source(tmp_path, monkeypatch):
    seen = {}

    class FakeHour:
        def __init__(self, date, ok):
            self.date, self.ok = date, ok

        def download(self, search, **kwargs):
            seen["download"] = kwargs
            if not self.ok:
                raise OSError("connection reset")
            return tmp_path / f"{self.date:%H}.grib2"

    times = [pd.Timestamp("2025-07-02 00:00"), pd.Timestamp("2025-07-02 01:00")]

    class FakeFastHerbie:
        def __init__(self, dates, **kwargs):
            seen.update(kwargs)
            self.file_exists = [FakeHour(dates[0], True), FakeHour(dates[1], False)]

    monkeypatch.setitem(sys.modules, "herbie",
                        types.SimpleNamespace(FastHerbie=FakeFastHerbie))
    result = hrrr.download_batch(times, "search", "google", tmp_path, 4)

    assert seen["priority"] == ["google"]
    assert seen["download"]["overwrite"] is True  # never reuse a partial file
    assert result == {times[0]: tmp_path / "00.grib2"}


# --- whole runs --------------------------------------------------------------

class FakeArchive:
    """Stands in for the download and for wgrib2.

    Every file for a given hour of day has the same basename, in a folder per
    date, as can happen with Herbie's subset files.
    """

    def __init__(self, monkeypatch):
        self.absent = set()
        self.bad_subset = set()
        self.fail_once = set()
        self.requested = []
        monkeypatch.setattr(hrrr, "RETRY_PAUSE_S", 0)
        monkeypatch.setattr(hrrr, "download_batch", self.download)
        monkeypatch.setattr(hrrr, "find_wgrib2", lambda: "wgrib2")
        monkeypatch.setattr(hrrr, "subset_area_wgrib2", self.subset)
        monkeypatch.setattr(hrrr, "check_hour_file", lambda *a: None)

    def download(self, times, search, source, save_dir, max_threads):
        self.requested += times
        result = {}
        for t in times:
            if t in self.absent:
                continue
            if t in self.fail_once:
                self.fail_once.remove(t)
                continue
            path = Path(save_dir) / f"{t:%Y%m%d}" / f"subset_same__t{t:%H}z.grib2"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{t:%Y%m%d%H}\n")
            result[t] = path
        return dict(reversed(result.items()))  # downloads finish in any order

    def subset(self, source, target, bbox, wgrib2_path):
        if pd.Timestamp(datetime.strptime(source.read_text().strip(), "%Y%m%d%H")) in self.bad_subset:
            return False
        shutil.copyfile(source, target)
        return True


@pytest.fixture
def archive(monkeypatch):
    return FakeArchive(monkeypatch)


def run(tmp_path, *extra):
    return hrrr.main(["--start-date", "2025-07-02", "--end-date", "2025-07-03",
                      "--freq", "12h", "--output-dir", str(tmp_path),
                      "--output-name", "out.grib2", *extra])


def hours(tmp_path):
    return (tmp_path / "out.grib2").read_text().split()


ALL_HOURS = ["2025070200", "2025070212", "2025070300", "2025070312"]
BAD = pd.Timestamp("2025-07-02 12:00")


def leftovers(tmp_path):
    return sorted(p.name for p in tmp_path.iterdir() if p.name != "out.grib2")


@pytest.mark.parametrize("batch_size", ["0", "1", "3"])
def test_complete_run_keeps_every_hour_in_order(tmp_path, archive, batch_size):
    assert run(tmp_path, "--batch-size", batch_size) == hrrr.EXIT_OK
    assert hours(tmp_path) == ALL_HOURS
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize("failure", ["absent", "bad_subset"])
def test_missing_hour_then_resume(tmp_path, archive, failure):
    getattr(archive, failure).add(BAD)
    assert run(tmp_path) == hrrr.EXIT_INCOMPLETE
    assert hours(tmp_path) == [h for h in ALL_HOURS if h != "2025070212"]
    assert len(leftovers(tmp_path)) == 1  # the work directory

    getattr(archive, failure).clear()
    archive.requested.clear()
    assert run(tmp_path, "--resume") == hrrr.EXIT_OK
    assert archive.requested == [BAD]
    assert hours(tmp_path) == ALL_HOURS
    assert leftovers(tmp_path) == []


@pytest.mark.parametrize("second_run", [[], ["--resume", "--include-gust"],
                                        ["--resume", "--region", "sf-bay"]])
def test_saved_hours_are_not_reused(tmp_path, archive, second_run):
    archive.absent.add(BAD)
    run(tmp_path)
    archive.absent.clear()
    archive.requested.clear()
    assert run(tmp_path, *second_run) == hrrr.EXIT_OK
    assert len(archive.requested) == 4


def test_failed_hour_is_retried_in_the_same_run(tmp_path, archive):
    archive.fail_once.add(BAD)
    assert run(tmp_path) == hrrr.EXIT_OK
    assert archive.requested[4:] == [BAD]  # only the failed hour is fetched again
    assert hours(tmp_path) == ALL_HOURS
    assert leftovers(tmp_path) == []


def test_failed_batch_is_retried(tmp_path, archive, monkeypatch):
    calls = []

    def first_call_fails(times, *args):
        calls.append(list(times))
        if len(calls) == 1:
            raise OSError("network down")
        return archive.download(times, *args)

    monkeypatch.setattr(hrrr, "download_batch", first_call_fails)
    assert run(tmp_path, "--batch-size", "2") == hrrr.EXIT_OK
    assert calls[-1] == calls[0]
    assert hours(tmp_path) == ALL_HOURS


@pytest.mark.parametrize("extra, attempts", [([], 3), (["--retries", "0"], 1),
                                             (["--retries", "4"], 5)])
def test_retry_limit(tmp_path, archive, extra, attempts):
    archive.absent.add(BAD)
    assert run(tmp_path, *extra) == hrrr.EXIT_INCOMPLETE
    assert archive.requested.count(BAD) == attempts
    assert len(archive.requested) == 3 + attempts


def test_retry_pauses_grow(tmp_path, archive, monkeypatch):
    pauses = []
    monkeypatch.setattr(hrrr, "RETRY_PAUSE_S", 5)
    monkeypatch.setattr(hrrr.time, "sleep", pauses.append)
    archive.absent.add(BAD)
    run(tmp_path)
    assert pauses == [5, 10]


def test_interrupt_then_resume(tmp_path, archive, monkeypatch):
    def interrupted(times, *args):
        if BAD in times:
            raise KeyboardInterrupt
        return archive.download(times, *args)

    monkeypatch.setattr(hrrr, "download_batch", interrupted)
    assert run(tmp_path, "--batch-size", "1") == hrrr.EXIT_INTERRUPTED
    assert not (tmp_path / "out.grib2").exists()

    monkeypatch.setattr(hrrr, "download_batch", archive.download)
    archive.requested.clear()
    assert run(tmp_path, "--resume") == hrrr.EXIT_OK
    assert archive.requested[0] == BAD
    assert hours(tmp_path) == ALL_HOURS


def test_nothing_retrieved(tmp_path, archive):
    archive.absent.update(pd.date_range("2025-07-02", periods=4, freq="12h"))
    assert run(tmp_path) == hrrr.EXIT_ERROR
    assert list(tmp_path.iterdir()) == []


def test_save_dir_keeps_downloads(tmp_path, archive):
    cache = tmp_path / "cache"
    assert run(tmp_path, "--save-dir", str(cache)) == hrrr.EXIT_OK
    assert len(list(cache.rglob("*.grib2"))) == 4


def test_azure_is_not_offered(capsys):
    with pytest.raises(SystemExit):
        hrrr.build_parser().parse_args(["--start-date", "2025-07-02", "--end-date", "2025-07-02",
                                        "--source", "azure"])
    assert "invalid choice: 'azure'" in capsys.readouterr().err


def test_date_before_archive(tmp_path):
    assert hrrr.main(["--start-date", "2014-01-01", "--end-date", "2014-01-02",
                      "--output-dir", str(tmp_path)]) == hrrr.EXIT_ERROR
