"""Lowered task-sync crossings against the class model
(xing-lowering-plan.md S6): std's fw_rv_initiator and fw_rv_get_ep are
emitted with their crossings as ready/valid ports, and each runs in a
mixed simulation (fw-hdl-rt-sv, fw_pin_bridge) whose task side is std's
class transactor on the crossing ports. The results are the class model's.

Sources in ``sv/sync_xing``: ``rvi_emit.sv``/``rvg_emit.sv`` are what is
emitted; ``rvi_mixed.sv``/``rvg_mixed.sv`` the benches. The emitted
modules are renamed (``*_rtl``): std's classes of the same names are
compiled with them."""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.api import spec_dir
from fw.hdl.fe.sv.emit import emit_sv

SRC = Path(__file__).parent / "sv" / "sync_xing"
PKGS = Path(__file__).resolve().parents[3]
RT = PKGS / "fw-hdl-rt-sv" / "sv"

needs_verilator = pytest.mark.skipif(shutil.which("verilator") is None,
                                     reason="verilator not on PATH")


def _emit(tmp_path, name, pkg, cls, pre=()):
    r = elaborate([str(SRC / f) for f in pre] + [str(SRC / f"{name}_emit.sv")],
                  top=f"{pkg}::top")
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    assert r.ir_diags == []
    res = emit_sv(ctxt, top, tmp_path / "gen", top_module=f"{name}_dut",
                  rename={cls: f"{cls}_rtl"})
    return res


def _sim(tmp_path, res, bench, top, args=(), pre=()):
    spec = spec_dir()
    obj = tmp_path / f"obj_{top}"
    cmd = ["verilator", "--binary", "-Wno-fatal", "-Wno-lint", "-Wno-style",
           "--top-module", top, "-Mdir", str(obj), "-o", "V" + top,
           f"-I{RT}", f"-I{spec / 'bindings' / 'sv'}", f"-I{spec / 'std'}",
           str(RT / "fw_hdl_pkg.sv"), str(spec / "std" / "fw_hdl_std_pkg.sv"),
           str(RT / "fw_pin_bridge.sv")] + [str(SRC / f) for f in pre] \
        + res.filelist.read_text().split() + [str(bench)]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    p = subprocess.run([str(obj / ("V" + top))] + list(args), capture_output=True, text=True)
    return [l for l in p.stdout.splitlines() if l.startswith(("R ", "D "))]


def test_rv_initiator_ports(tmp_path):
    res = _emit(tmp_path, "rvi", "rvi_emit", "fw_rv_initiator")
    text = (tmp_path / "gen" / "fw_rv_initiator_rtl.sv").read_text()
    assert "parameter type T = bit" in text, text
    for p in ("input logic req_valid", "output logic req_ready", "input T req_data"):
        assert p in text, text
    assert "always_ff" not in text, text     # the step only handed off


@needs_verilator
def test_rv_initiator_mixed(tmp_path):
    res = _emit(tmp_path, "rvi", "rvi_emit", "fw_rv_initiator")
    # fw-hdl-rt-sv's class-only pin_bridge_rv gives the same line.
    assert _sim(tmp_path, res, SRC / "rvi_mixed.sv", "rvi_mixed") == [
        "R got 20 span 26 stall 6 drops 0 bad 0",
        "R done 20",
    ]


@needs_verilator
def test_rv_initiator_one_per_cycle(tmp_path):
    # Back to back: an always-ready target takes one item per cycle, valid
    # high throughout (20 items, a span of 20 cycles, no drops).
    res = _emit(tmp_path, "rvi", "rvi_emit", "fw_rv_initiator")
    assert _sim(tmp_path, res, SRC / "rvi_mixed.sv", "rvi_mixed", ["+always_ready"]) == [
        "R got 20 span 20 stall 0 drops 0 bad 0",
        "R done 20",
    ]


@needs_verilator
def test_rv_get_ep_mixed(tmp_path):
    res = _emit(tmp_path, "rvg", "rvg_emit", "fw_rv_get_ep")
    text = (tmp_path / "gen" / "fw_rv_get_ep_rtl.sv").read_text()
    assert "input logic rsp_wait" in text and "pins_ready = rsp_wait;" in text, text
    ref = _sim(tmp_path, res, SRC / "rvg_mixed.sv", "rvg_class")
    got = _sim(tmp_path, res, SRC / "rvg_mixed.sv", "rvg_mixed", ["+lowered"])
    assert ref[0] == "R sent 30 got 30 bad 0", ref
    assert got == ref


@needs_verilator
def test_depth2_mixed(tmp_path):
    # Depth-2 crossings: the queues are outside the lowered module, in std's
    # fw_to_sync_ep / fw_from_sync_ep of the crossing's depth, so puts
    # return once queued and gets find what was given early, as in the
    # class model.
    res = _emit(tmp_path, "dep", "dep_emit", "dep_xc", pre=["dep_pkg.sv"])
    ref = _sim(tmp_path, res, SRC / "dep_mixed.sv", "dep_class", pre=["dep_pkg.sv"])
    got = _sim(tmp_path, res, SRC / "dep_mixed.sv", "dep_mixed", ["+lowered"],
               pre=["dep_pkg.sv"])
    assert ref[1].endswith("bad 0") and len(ref[0].split()) == 2 + 8, ref
    assert got == ref


@needs_verilator
def test_notify_mixed(tmp_path):
    # A notify crossing (sync-fn-crossing.md): the owner lowered to
    # u_seen_valid / u_seen_data, its subscriber on std's fw_sync_notify_ep,
    # gets each item at the edge the class model delivers it at.
    res = _emit(tmp_path, "ntf", "ntf_emit", "ntf", pre=["ntf_pkg.sv"])
    ref = _sim(tmp_path, res, SRC / "ntf_mixed.sv", "ntf_class", pre=["ntf_pkg.sv"])
    got = _sim(tmp_path, res, SRC / "ntf_mixed.sv", "ntf_mixed", ["+lowered"],
               pre=["ntf_pkg.sv"])
    assert ref[0].startswith("R 1:51 ") and len(ref) == 1, ref
    assert got == ref
