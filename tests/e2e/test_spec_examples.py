"""The worked examples of the fw-hdl-spec docs (docs/examples/<name>), run
through their own check.py, so the code the guide literalincludes stays
honest: sbus (GenKit, back to back, against RTL) and apb (hand-written
transactors with task-sync crossings: rt-sv simulation and a mutant that
must fail, static elaboration, lowering to SV)."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SPEC = Path(__file__).resolve().parents[3] / "fw-hdl-spec"


@pytest.mark.skipif(shutil.which("verilator") is None, reason="verilator not on PATH")
@pytest.mark.parametrize("name", ["sbus", "apb"])
def test_spec_example(name, tmp_path):
    check = SPEC / "docs" / "examples" / name / "check.py"
    r = subprocess.run([sys.executable, str(check), str(tmp_path)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
