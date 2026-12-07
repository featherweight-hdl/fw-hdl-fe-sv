"""run() calling an API task through a bound port (fw-hdl run-lowering-plan.md
P6): ``sv/run_lower/p6_pkg.sv``'s ``caller`` calls ``inc`` through ``p``,
bound to ``inc_srv``'s export. Lowering inlines ``inc`` into ``caller``'s
run() down to its crossings: ``caller``'s lowered run() drives the task side
of ``inc_srv``'s crossings, which stay inside the module (no crossing pins
at the top); only the unbound std put port ``out`` is pins."""
import shutil
import subprocess
from pathlib import Path

import pytest

from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.emit import emit_sv

SRC = Path(__file__).parent / "sv" / "run_lower"

needs_verilator = pytest.mark.skipif(shutil.which("verilator") is None,
                                     reason="verilator not on PATH")


def _emit(tmp_path):
    r = elaborate([str(SRC / "p6_pkg.sv")], top="p6_pkg::top", lower=True)
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir(lower_run=True)
    return emit_sv(ctxt, top, tmp_path / "gen", top_module="p6_dut")


def test_bound_api_call_lowers(tmp_path):
    _emit(tmp_path)
    top = (tmp_path / "gen" / "p6_dut.sv").read_text()
    for decl in ("output logic c_out_valid", "input logic c_out_ready"):
        assert decl in top, top
    # inc_srv's crossings are internal: driven by caller's lowered run().
    assert "s_reqs" not in top.split(");", 1)[0], top


@needs_verilator
def test_bound_api_call_lints(tmp_path):
    _emit(tmp_path)
    files = sorted(str(p) for p in (tmp_path / "gen").glob("*.sv"))
    p = subprocess.run(["verilator", "--lint-only", "-Wno-fatal", "--top-module", "p6_dut"]
                       + files, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
