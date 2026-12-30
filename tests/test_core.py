import os, re, shutil, subprocess
from pathlib import Path
import pytest
from csv2littler import ConversionError, Options, check_littler, convert_csv

HERE = Path(__file__).parent.parent / "examples"
DEMO = (HERE / "demo_observations.csv").read_bytes()
KT = Options(wind_unit="kt")
HEAD = "Station ID,Lat,Lon,Altitude,Time,Temperature,Wind Speed (m/s),Wind Direction\n"


def one(row, head=HEAD, **kw):
    return convert_csv(head + row + "\n", Options(**kw))


def test_demo_sample():
    r = convert_csv(DEMO, KT)
    assert len(r.reports) == 12 and not r.skipped and check_littler(r.text) == []
    assert "\r" not in r.text and "-0.00000" not in r.text
    line = r.text.splitlines()[0]
    assert line[320:340] == "      20240819000000"
    assert [w[:5] for w in r.warnings] == ["9008:"]


def test_real_bmd_sample():
    r = convert_csv((HERE / "bmd_2024081900.csv").read_bytes(), KT)
    assert len(r.reports) == 43 and not r.skipped and check_littler(r.text) == []
    assert [w[:6] for w in r.warnings] == ["41980:"]


def test_wind_unit_is_never_guessed():
    with pytest.raises(ConversionError, match="wind speed unit"):
        convert_csv(DEMO)


def test_wind_values():
    r = one("1,23,90,5,2024-08-19 00:00,27,10,90").reports[0]
    assert r.wind_speed == 10
    kt = convert_csv(DEMO, KT).reports[1]
    assert kt.wind_speed == pytest.approx(4 * 0.514444, abs=1e-5)


@pytest.mark.parametrize("text,order,want", [
    ("19/8/2024 0:00", None, "2024081900"), ("8/19/2024 6:00", None, "2024081906"),
    ("1/8/2024 0:00", "DMY", "2024080100"), ("1/8/2024 0:00", "MDY", "2024010800"),
    ("2024-08-19T06:00:00Z", None, "2024081906"), ("2024-08-19 06:00+06:00", None, "2024081900"),
    ("2024081906", None, "2024081906"), ("19-Aug-2024 06:00", None, "2024081906"),
    ("8/19/2024 12:00 AM", None, "2024081900"), ("8/19/2024 3:30 PM", None, "2024081915"),
    ("20240819", None, "2024081900"),
])
def test_dates(text, order, want):
    r = one(f"1,23,90,5,{text},27,1,90", date_order=order)
    assert r.reports[0].time.strftime("%Y%m%d%H") == want


def test_ambiguous_date_is_refused():
    with pytest.raises(ConversionError, match="day/month or month/day"):
        one("1,23,90,5,1/8/2024 0:00,27,1,90")


def test_local_time():
    r = one("1,23,90,5,2024-08-19 06:00,27,1,90", utc_offset=6)
    assert r.reports[0].time.hour == 0


def test_separate_date_and_time_columns():
    r = convert_csv("id,lat,lon,date,time,temp_c\n1,23,90,2024-08-19,0600,27\n")
    assert r.reports[0].time.hour == 6
    r = convert_csv("id,lat,lon,year,month,day,hour,temp_c\n1,23,90,2024,8,19,18,27\n")
    assert r.reports[0].time.hour == 18


def test_units():
    r = convert_csv("id;lat;lon;alt (ft);date;temp (F);pressure (inHg)\n1;23,5;90;100;2024-08-19 00:00;86;29,92\n").reports[0]
    assert r.lat == 23.5 and r.elevation == pytest.approx(30.48)
    assert r.temperature == pytest.approx(303.15) and r.psfc == pytest.approx(101320.8, abs=1)
    r = convert_csv("id,lat,lon,date,temp,slp\n1,23,90,2024-08-19 00:00,300.15,100350\n").reports[0]
    assert r.temperature == 300.15 and r.slp == 100350


def test_bad_rows_are_reported_not_zeroed():
    r = one("1,23,90,5,2024-08-19 00:00,27,1,90\n2,,90,5,2024-08-19 00:00,27,1,90\n"
            "3,23,90,,2024-08-19 00:00,-999,1,90\n4,23,90,5,nonsense,27,1,90\n5,23,90,5,2024-08-19 00:00,9999,1,90")
    assert [x.station_id for x in r.reports] == ["1", "3", "5"]
    assert [line for line, _ in r.skipped] == [3, 5]
    assert r.reports[1].temperature is None and r.reports[1].elevation is None
    assert r.reports[2].temperature is None and any("possible range" in w for w in r.warnings)


def test_station_list_fills_position():
    st = (HERE / "demo_stations.csv").read_bytes()
    r = convert_csv("Station ID,Time,Temperature\n9002,2024-08-19 00:00,27\n", stations=st).reports[0]
    assert (r.lat, r.elevation, r.name) == (22.76, 60, "Birch Hill")


def test_names_with_accents_keep_widths():
    r = convert_csv("id,name,lat,lon,date,temp\n1,São Paulo – Centro,-23,313,2024-08-19 00:00,20\n")
    assert check_littler(r.text) == [] and r.reports[0].lon == -47


def test_checker_finds_left_justified_date():
    bad = convert_csv(DEMO, KT).text.replace("      20240819000000", "20240819000000      ")
    assert "drop the report" in check_littler(bad)[0]


OBSPROC = os.environ.get("OBSPROC_EXE")


@pytest.mark.skipif(not OBSPROC, reason="set OBSPROC_EXE to test against the real OBSPROC")
def test_real_obsproc(tmp_path):
    def run(text):
        for f in tmp_path.glob("obs_gts_*"): f.unlink()
        (tmp_path / "obs.little_r").write_bytes(text.encode())
        subprocess.run([OBSPROC], cwd=tmp_path, capture_output=True)
        out = list(tmp_path.glob("obs_gts_*.3DVAR"))
        return out[0].read_text() if out else ""

    shutil.copy(HERE / "namelist.obsproc", tmp_path)
    shutil.copy(Path(OBSPROC).parent.parent / "obserr.txt", tmp_path)
    good = convert_csv(DEMO, KT)
    out = run(good.text)
    assert "SYNOP =     12" in out
    # every value that OBSPROC writes back must equal what was converted
    lines = out.splitlines()
    by_id = {r.station_id: r for r in good.reports}
    n = 0
    for i, line in enumerate(lines):
        if not line.startswith("FM-12"):
            continue
        r = by_id[line.split()[-1]]
        slp = float(lines[i + 1][:12])
        # EACH_FMT: 3(F12.3,I4,F7.2),11X,3(...),11X,3(...)
        v = [float(lines[i + 2][s:s + 12]) for s in (0, 23, 46, 80, 103, 126, 160)]
        assert slp == pytest.approx(r.slp, abs=1) and v[0] == pytest.approx(r.psfc, abs=1)
        if r.wind_speed:      # OBSPROC itself sets calm wind to missing
            assert v[1] == pytest.approx(r.wind_speed, abs=.01) and v[2] == pytest.approx(r.wind_dir, abs=.01)
        assert v[3] == pytest.approx(r.elevation) and v[4] == pytest.approx(r.temperature, abs=.01)
        assert v[5] == pytest.approx(r.dewpoint, abs=.01)
        n += 1
    assert n == 12
    assert run(good.text.replace("      20240819000000", "20240819000000      ")) == ""
    sparse = convert_csv("id,lat,lon,alt,date,temp,slp\n1,23,90,5,2024-08-19 00:00,27,\n"
                         "2,24,90,,2024-08-19 00:00,27,1003\n3,24,91,9,2024-08-19 00:00,,1003\n")
    assert "SYNOP =      3" in run(sparse.text)
