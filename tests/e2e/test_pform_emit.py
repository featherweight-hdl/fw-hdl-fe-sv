"""P-form front end, emit (fw-hdl gpform-frontend-scoping.md §3): fw-verilog-axi's
spec engines ``rd_eng_top``/``wr_eng_top`` (two P-form engines joined by an
``rv_slot`` channel each) goes through ``pform.gen_pkg`` -> elaborate -> run()
lowering -> SV emit, for all 8 configs. The emitted top has the same pins
as the base (fw/proc) emit's top and passes Verilator lint."""
import re
import shutil
import subprocess
from pathlib import Path

import pyslang
import pytest

AX = Path(__import__("os").environ.get("AX_ROOT") or Path(__file__).resolve().parents[4] / "explore/axi") / "arch/axi_dma"  # fw-verilog-axi copy in the fw-hdl-gpform tree (AX_ROOT overrides)
SPEC = AX / "mod/spec"
BASE = AX / "hand/base/p"
SIDE = {"rd": ("rd_eng_top", ["rd_addr", "rd_cmd_chan", "rd_data"]),
        "wr": ("wr_eng_top", ["wr_eng", "wr_sts_chan", "wr_sts"])}

pytestmark = pytest.mark.skipif(not (SPEC / "rd_eng_top.sv").is_file(),
                                reason=f"fw-verilog-axi not found at {AX}")

_PORT = re.compile(r"^\s*(input|output)\s+(.*?)\s*(\w+)\s*,?\s*$")


def _pins(path):
    hdr = path.read_text().split(");", 1)[0]
    return [m.groups() for m in map(_PORT.match, hdr.splitlines()) if m]


@pytest.mark.parametrize("cfg,unal", [("eng", "0"), ("eng-u", "1"), ("eng-a64", "0"), ("eng-w", "1"),
                                      ("wr", "0"), ("wr-u", "1"), ("wr-a64", "0"), ("wr-w", "1")])
def test_pform_eng_emit(tmp_path, cfg, unal):
    from fw.hdl.fe.sv import elaborate
    from fw.hdl.fe.sv.emit import emit_sv
    from fw.hdl.fe.sv.pform import gen_pkg, top_instance

    top_name, MODS = SIDE["wr" if cfg.startswith("wr") else "rd"]

    types = Path(f"{BASE}.{cfg}-emit/{top_name}_types_pkg.sv")
    c = pyslang.ast.Compilation()
    for f in [SPEC / "rv_if.sv", types] + [SPEC / f"{m}.sv" for m in MODS]:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromFile(str(f)))
    src = f"`define HAND_UNAL {unal}\n" + (SPEC / f"{top_name}.sv").read_text()
    c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(src, f"{top_name}.sv"))
    assert not [d for d in c.getAllDiagnostics() if d.isError()]
    pkg = tmp_path / f"{top_name}_pf_pkg.sv"
    pkg.write_text(gen_pkg(top_instance(c, top_name), f"{top_name}_pf_pkg",
                           [f"{top_name}_types_pkg"]))

    files = [str(f) for f in [SPEC / "rv_if.sv", types] + [SPEC / f"{m}.sv" for m in MODS]
             + [SPEC / f"{top_name}.sv", pkg]]
    r = elaborate(files, top=f"{top_name}_pf_pkg::top", defines={"HAND_UNAL": unal}, lower=True)
    assert r.ok, r.diags[:5]
    ctxt, top = r.to_ir(lower_run=True, pform_top=top_name)
    out = tmp_path / "gen"
    emit_sv(ctxt, top, out, top_module=top_name)

    for m in MODS + [top_name, f"{top_name}_types_pkg"]:
        assert (out / f"{m}.sv").is_file(), m
    assert _pins(out / f"{top_name}.sv") == _pins(Path(f"{BASE}.{cfg}-emit/{top_name}.sv"))

    if shutil.which("verilator") is None:
        pytest.skip("verilator not on PATH")
    order = [f"{top_name}_types_pkg"] + MODS + [top_name]
    p = subprocess.run(["verilator", "--lint-only", "-Wall", "-Wno-fatal", "--top-module", top_name]
                       + [str(out / f"{m}.sv") for m in order], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr[-2000:]
    assert "%Error" not in p.stderr, p.stderr[-2000:]
