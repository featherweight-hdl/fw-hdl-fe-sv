"""Module-top emit (``fw.hdl.fe.sv.modtop``, batch 9.0b): fw-verilog-axi's
G-form tops ``rd_eng_top``/``wr_eng_top`` emit with the engine-to-engine channels
joined on nets of the top, which keeps the base pinout and passes Verilator
lint (test_modtop_channels.py has a self-contained design). The P-form tops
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
    assert f"module {top}(" in text and f"{top}_pins" not in text
    assert _pins(text) == _pins(Path(f"{BASE}.{cfg}-emit/{top}.sv").read_text())
    for _, p, _ in r["joins"]:
        assert f"{p}_valid;" in text and f"{p}_ready;" in text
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
