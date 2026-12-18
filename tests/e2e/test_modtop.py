"""Module-top emit (``fw.hdl.fe.sv.modtop``, batch 9.0b): fw-verilog-axi's
G-form tops ``rd_eng_top``/``wr_eng_top`` emit as ``<top>_pins`` plus a join
wrapper ``<top>`` that wires the engine-to-engine channels pin to pin; the
wrapper keeps the base pinout and passes Verilator lint. The P-form tops
(channels are library slots) have no joins."""
import re
import shutil
import subprocess
from pathlib import Path

import pyslang
import pytest

AX = Path(__import__("os").environ.get("AX_ROOT") or Path(__file__).resolve().parents[4] / "explore/axi") / "arch"  # fw-verilog-axi copy in the fw-hdl-gpform tree (AX_ROOT overrides)
DMA = AX / "axi_dma"
RV = AX / "elastic/rtl/rv_if.sv"
BASE = DMA / "hand/base/p"
SIDE = {"rd": ("rd_eng_top", ["rd_addr", "rd_cmd_chan", "rd_data"], ["cmd_a", "cmd_d"]),
        "wr": ("wr_eng_top", ["wr_eng", "wr_sts_chan", "wr_sts"], ["ent_e", "ent_s"])}

pytestmark = pytest.mark.skipif(not (DMA / "mod/glib/src/rd_eng_top.sv").is_file(),
                                reason=f"fw-verilog-axi not found at {AX}")

_PORT = re.compile(r"^\s*(input|output)\s+(.*?)\s*(\w+)\s*,?\s*$")


def _pins(text):
    return [m.groups() for m in map(_PORT.match, text.split(");", 1)[0].splitlines()) if m]


def _srcs(form, cfg):
    top, mods, _ = SIDE["wr" if cfg.startswith("wr") else "rd"]
    d = DMA / f"mod/{form}/src" if form == "glib" else DMA / "mod/spec"
    rv = RV if form == "glib" else d / "rv_if.sv"
    return top, mods, [rv, Path(f"{BASE}.{cfg}-emit/{top}_types_pkg.sv")] + \
        [d / f"{m}.sv" for m in mods] + [d / f"{top}.sv"]


@pytest.mark.parametrize("cfg,unal", [("eng-u", "1"), ("wr", "0")])
def test_gform_join(tmp_path, cfg, unal):
    from fw.hdl.fe.sv.modtop import emit_module_top
    top, mods, nets = SIDE["wr" if cfg.startswith("wr") else "rd"]
    _, _, srcs = _srcs("glib", cfg)
    out = tmp_path / "emit"
    r = emit_module_top(srcs, top, out, defines={"HAND_UNAL": unal},
                        imports=[f"{top}_types_pkg"])
    assert [j[0] for j in r["joins"]] == nets
    assert r["files"] == [f"{top}_types_pkg.sv"] + [f"{m}.sv" for m in mods] + [f"{top}.sv"]
    text = (out / f"{top}.sv").read_text()
    assert text.index(f"module {top}(") < text.index(f"module {top}_pins")
    assert _pins(text) == _pins(Path(f"{BASE}.{cfg}-emit/{top}.sv").read_text())
    for n in nets:
        assert f"{n}_valid;" in text and f"{n}_ready;" in text
    if shutil.which("verilator") is None:
        pytest.skip("verilator not on PATH")
    files = [l for l in (out / "files.f").read_text().splitlines() if l]
    p = subprocess.run(["verilator", "--lint-only", "-Wall", "-Wno-fatal", "--top-module", top] + files,
                       capture_output=True, text=True)
    assert p.returncode == 0 and "%Error" not in p.stderr, p.stderr[-2000:]


def test_pform_no_joins():
    from fw.hdl.fe.sv.modtop import channel_joins
    from fw.hdl.fe.sv.pform import top_instance
    top, _, srcs = _srcs("spec", "eng")
    c = pyslang.ast.Compilation()
    for f in srcs:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText("`define HAND_UNAL 0\n" + f.read_text(), str(f)))
    assert channel_joins(top_instance(c, top)) == []


def test_write_join_missing_pin():
    from fw.hdl.fe.sv.modtop import write_join
    hdr = "module t_pins(\n  input logic a_x_valid,\n  output logic a_x_ready\n);\nendmodule\n"
    with pytest.raises(ValueError, match="join n"):
        write_join("t", [("n", "a_x", "b_y")], hdr)


def test_write_join_bypass():
    # batch 10.1a: a pass-through c between joins cmd_a (a -> c) and cmd_d (c -> d) is cut out
    from fw.hdl.fe.sv.modtop import bypass_joins, write_join
    js = [("cmd_a", "a_cmd", "c_i"), ("cmd_d", "c_o", "d_cmd")]
    assert bypass_joins(js, ["c"]) == ([("cmd_a", "a_cmd", "d_cmd")], [("c_i", "c_o")])
    ports = [(d, f"{i}_{r}") for i in ("a_cmd", "c_i") for d, r in (("output", "valid"), ("input", "ready"), ("output", "data"))]
    ports = [("input" if d == "output" else "output", n) if n.startswith("c_") else (d, n) for d, n in ports]
    ports += [(d, f"{i}_{r}") for i in ("c_o",) for d, r in (("output", "valid"), ("input", "ready"), ("output", "data"))]
    ports += [("input", "d_cmd_valid"), ("output", "d_cmd_ready"), ("input", "d_cmd_data")]
    hdr = "module t_pins(\n" + ",\n".join(f"  {d} logic {n}" for d, n in ports) + "\n);\nendmodule\n"
    sv = write_join("t", js, hdr, bypass=["c"])
    assert ".d_cmd_valid(cmd_a_valid)" in sv and ".a_cmd_ready(cmd_a_ready)" in sv
    assert ".c_i_valid(1'b0)" in sv and ".c_o_ready(1'b0)" in sv and ".c_o_valid()" in sv
    assert "module t(\n\n);" in sv          # no outer pins left
    with pytest.raises(ValueError, match="bypass x"):
        bypass_joins(js, ["x"])


def test_shared_depths():
    # batch 12.1: a shared 2-entry buffer per joined channel = producer put depth 2 + consumer get depth 0
    from fw.hdl.fe.sv.modtop import bypass_joins, join_ports, shared_depths
    from fw.hdl.fe.sv.pform import top_instance
    top, _, srcs = _srcs("glib", "eng")
    c = pyslang.ast.Compilation()
    for f in srcs:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText("`define HAND_UNAL 0\n" + f.read_text(), str(f)))
    from fw.hdl.fe.sv.modtop import channel_joins
    ti = top_instance(c, top)
    ports = join_ports(ti)
    assert ports["a_cmd"] == "rd_addr.cmd" and ports["d_cmd"] == "rd_data.cmd"
    js = channel_joins(ti)
    assert shared_depths(js, ports, ["all"]) == \
        "rd_addr.cmd=2;rd_cmd_chan.i=0;rd_cmd_chan.o=2;rd_data.cmd=0"
    assert shared_depths(js, ports, ["rd_data.cmd"]) == "rd_cmd_chan.o=2;rd_data.cmd=0"
    assert shared_depths(bypass_joins(js, ["c"])[0], ports, ["all"]) == "rd_addr.cmd=2;rd_data.cmd=0"
    assert shared_depths(js, ports, []) == ""
    with pytest.raises(ValueError, match="shared"):
        shared_depths(js, ports, ["rd_addr.cmd"])     # a producer end
