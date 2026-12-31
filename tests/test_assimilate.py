"""assimilate.sh: what can be checked without WRFDA."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "assimilate.sh"
pytestmark = pytest.mark.skipif(sys.platform != "linux" or not shutil.which("bash"), reason="needs bash on Linux")


def run(folder, *args):
    return subprocess.run(["bash", str(SCRIPT), *args], cwd=folder, capture_output=True, text=True)


def test_help(tmp_path):
    r = run(tmp_path, "--help")
    assert r.returncode == 0 and "--wrfda" in r.stdout


@pytest.mark.parametrize("args, message", [
    (["missing.csv"], "no file missing.csv"),
    (["obs.csv"], "no wrfinput_d01"),
    (["obs.csv", "-n", "0"], "whole number"),
    (["obs.csv", "--window", "99"], "whole hours"),
    (["obs.csv", "--wind-unit", "kt"], "Unknown option"),
])
def test_stops_with_a_reason(tmp_path, args, message):
    (tmp_path / "obs.csv").write_text("x\n")
    r = run(tmp_path, *args)
    assert r.returncode == 1 and message in r.stderr and "were not changed" in r.stderr
    assert [p.name for p in tmp_path.iterdir()] == ["obs.csv"]
