"""Engine split at emit (batch 19.1a): ``emit_module_top(split={inst: spec})``
emits a G-form engine that serves independent streams as one engine per
stream (zuspec-synth ``passes.split``), instances ``<inst>_s<i>`` of modules
``<module>_s<i>``, with the top's pinout unchanged. Block: the held-out
desc mux (fw-hdl-gpform explore/held/axi_dma_desc_mux; its check_ref.sh
with SPLIT=x compares the split emit against verilog-axi by simulation)."""
import re
from pathlib import Path

import pyslang
import pytest

ROOT = Path(__file__).resolve().parents[4]
D = ROOT / "explore/held/axi_dma_desc_mux"
RV = ROOT / "explore/axi/arch/elastic/rtl/rv_if.sv"
SRCS = [RV, D / "dm_types_pkg.sv", D / "dmux.sv", D / "axi_dma_desc_mux_g.sv"]
TOP = "axi_dma_desc_mux_g"

pytestmark = pytest.mark.skipif(not all(p.is_file() for p in SRCS),
                                reason=f"desc mux sources not found under {ROOT}")

_PORT = re.compile(r"^\s*(input|output)\s+(.*?)\s*(\w+)\s*,?\s*$")


def _pins(path):
    hdr = path.read_text().split(");", 1)[0]
    return sorted(m.groups() for m in map(_PORT.match, hdr.splitlines()) if m)


def _top():
    from fw.hdl.fe.sv.pform import top_instance
    c = pyslang.ast.Compilation()
    for f in SRCS:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromFile(str(f)))
    return c, top_instance(c, TOP)


def test_split_parts_and_pkg():
    from fw.hdl.fe.sv.pform import PformError, gen_pkg, split_parts, split_pin_names
    c, ti = _top()
    x = next(m for m in ti.body if m.kind == pyslang.ast.SymbolKind.Instance and m.name == "x")
    assert split_parts(x) == [["s0", "s1", "s2", "s3", "m"], ["si", "o0", "o1", "o2", "o3"]]
    pkg = gen_pkg(ti, "p", ["dm_types_pkg"], {"x": ""})
    assert "class dmux_s0 " in pkg and "class dmux_s1 " in pkg and "class dmux " not in pkg
    assert 'x_s1 = dmux_s1::create("x_s1", this);' in pkg
    assert split_pin_names(ti, {"x": ""})["x_s1_o2"] == "x_o2"
    with pytest.raises(PformError):
        gen_pkg(ti, "p", [], {"nope": ""})


def test_split_emit_keeps_pins(tmp_path):
    from fw.hdl.fe.sv.modtop import emit_module_top
    from zuspec.synth.passes.split import SplitError
    a = emit_module_top([str(s) for s in SRCS], TOP, tmp_path / "a", imports=["dm_types_pkg"])
    b = emit_module_top([str(s) for s in SRCS], TOP, tmp_path / "b", imports=["dm_types_pkg"],
                        split={"x": ""})
    assert "dmux.sv" in a["files"]
    assert "dmux_s0.sv" in b["files"] and "dmux_s1.sv" in b["files"] and "dmux.sv" not in b["files"]
    assert _pins(tmp_path / "b" / f"{TOP}.sv") == _pins(tmp_path / "a" / f"{TOP}.sv")
    # a grouping that cuts the grant stream (g* share the arbiter state) is refused
    with pytest.raises(SplitError):
        emit_module_top([str(s) for s in SRCS], TOP, tmp_path / "c", imports=["dm_types_pkg"],
                        split={"x": "g0,t0,t1,t2,t3|g1,g2,g3"})
