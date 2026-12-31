from pathlib import Path
import pytest
from csv2littler.cli import main
from csv2littler.domains import NamelistError, read_wps
from csv2littler.littler import check_littler
from csv2littler import convert_csv

HERE = Path(__file__).parent.parent / "examples"
DEMO = str(HERE / "demo_observations.csv")
WPS = (HERE / "namelist.wps").read_text()


def test_check_then_convert(tmp_path, capsys):
    raw = tmp_path / "obs.csv"
    raw.write_bytes(Path(DEMO).read_bytes())
    assert main(["check", str(raw), "--domains", str(HERE / "namelist.wps")]) == 0
    report = (tmp_path / "obs_report.txt").read_text()
    assert "Rows ready:           12" in report and "d01: 12 of 12" in report
    checked = (tmp_path / "obs_checked.csv").read_text()
    assert ",d01," in checked and ",d02," in checked and "CHECK: pressure" in checked
    assert main(["convert", str(tmp_path / "obs_checked.csv")]) == 0
    assert "Wrote 12 reports" in capsys.readouterr().err
    assert main(["verify", str(tmp_path / "obs.little_r")]) == 0


def test_convert_refuses_an_unchecked_file(tmp_path, capsys):
    out = tmp_path / "x"
    assert main(["convert", DEMO, "-o", str(out)]) == 1
    assert "csv2littler check" in capsys.readouterr().err and not out.exists()


def test_input_is_never_overwritten(tmp_path, capsys):
    f = tmp_path / "a.csv"
    f.write_bytes(Path(DEMO).read_bytes())
    assert main(["check", str(f), "-o", str(f)]) == 1
    assert f.read_bytes() == Path(DEMO).read_bytes()


def test_template_is_not_overwritten(tmp_path, capsys):
    f = str(tmp_path / "t.csv")
    assert main(["template", "-o", f]) == 0 and main(["template", "-o", f]) == 1
    assert main(["convert", f]) == 0


def test_missing_file(capsys):
    assert main(["check", "nope.csv"]) == 1
    assert "No such file" in capsys.readouterr().err


def wps(kind, lat=23.7, lon=90.3, t1=20, t2=27, stand=91):
    return read_wps(f"&geogrid\n e_we=100,\n e_sn=90,\n dx=9000,\n dy=9000,\n map_proj='{kind}',\n ref_lat={lat},\n"
                    f" ref_lon={lon},\n truelat1={t1},\n truelat2={t2},\n stand_lon={stand},\n/\n")


# Expected values come from WRFDA's own module_map_utils.F90 (WRF 4.8.1)
@pytest.mark.parametrize("grid,point,xy", [
    (wps("lambert"), (21, 92.5), (75.1859, 11.7701)), (wps("lambert"), (24, 85), (-9.6638, 50.0916)),
    (wps("polar"), (26.5, 88), (26.8168, 78.3555)), (wps("mercator"), (26.5, 88), (23.3014, 80.8971)),
    (wps("lambert", -25, 30, -20, -30, 31), (-27, 33), (83.0947, 20.2625)),
])
def test_projection_matches_wrf(grid, point, xy):
    assert grid.position(*point) == pytest.approx(xy, abs=.001)


def test_nest():
    d = read_wps(WPS)
    assert d.names() == ["d01", "d02"]
    assert d.inside(23.7, 90.3, 2) and d.inside(21, 92.5, 1) and not d.inside(21, 92.5, 2)
    # with an odd ratio, the middle nest cell shares its centre with the parent cell
    d._to_d01 = lambda lat, lon: (40, 35)
    assert d.position(0, 0, 2) == (2, 2)
    with pytest.raises(NamelistError):
        read_wps("&record1\n/\n")


def test_checker_finds_unit_mistakes():
    good = convert_csv(Path(DEMO).read_bytes()).text
    celsius = good.replace("    300.35000      0", "     27.20000      0", 1)
    assert any("temperature 27.2 is not possible in K" in p for p in check_littler(celsius))
    hpa = good.replace(" 100350.00000", "   1003.50000", 1)
    assert any("sea level pressure 1003.5" in p for p in check_littler(hpa))
