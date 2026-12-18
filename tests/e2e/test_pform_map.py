"""P-form front end (fw-hdl gpform-frontend-scoping.md §3): fw-verilog-axi's
spec ``rd_addr`` module (one ``always`` with blocking get/put on ``rv_if``)
maps to the same component shape as fw/proc's ``rd_addr`` class with a
``run()`` task: the same std get/put port endpoints and item types, and a
lowered run() task block calling the same ports."""
from pathlib import Path

import pyslang
import pytest

AX = Path(__import__("os").environ.get("AX_ROOT") or Path(__file__).resolve().parents[4] / "explore/axi")  # fw-verilog-axi copy in the fw-hdl-gpform tree (AX_ROOT overrides)
SPEC = AX / "arch/axi_dma/mod/spec"
TYPES = AX / "arch/axi_dma/hand/base/p.eng-emit/rd_eng_top_types_pkg.sv"
PROC = AX / "arch/axi_dma/fw/proc/rd_eng_pkg.sv"

pytestmark = pytest.mark.skipif(not (SPEC / "rd_addr.sv").is_file() or not PROC.is_file(),
                                reason=f"fw-verilog-axi not found at {AX}")

_SK = pyslang.ast.SymbolKind


def _base(t):
    return t.ref_name.split("::")[-1]


def _spec_rd_addr():
    from fw.hdl.fe.sv.ir_map import IrMapper
    from zuspec.fe.sv.module_mapper import ModuleMapper

    c = pyslang.ast.Compilation()
    for f in (SPEC / "rv_if.sv", TYPES, SPEC / "rd_addr.sv", SPEC / "rd_cmd_chan.sv",
              SPEC / "rd_data.sv"):
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromFile(str(f)))
    src = "`define HAND_UNAL 0\n" + (SPEC / "rd_eng_top.sv").read_text()
    c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(src, "rd_eng_top.sv"))
    assert not [d for d in c.getAllDiagnostics() if d.isError()]
    top = c.getRoot().topInstances[0]
    inst = next(m for m in top.body
                if m.kind == _SK.Instance and m.definition.name == "rd_addr")

    class _Rt:
        headers = None
    im = IrMapper(_Rt())
    mm = ModuleMapper(im._type)
    comp = mm.map(inst)
    assert comp is not None, [e.message for e in mm.reporter.errors]
    return comp, im


def _proc_rd_addr():
    from fw.hdl.fe.sv import elaborate
    r = elaborate([str(PROC)], top="rd_eng_pkg::top_rd", lower=True)
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, _ = r.to_ir(lower_run=True)
    return next(t for n, t in ctxt.type_m.items() if n.split("::")[-1] == "rd_addr")


def test_spec_rd_addr_matches_proc():
    comp, im = _spec_rd_addr()
    ref = _proc_rd_addr()
    eps = [(e.name, e.kind, e.api, e.api_scope, _base(e.api_params["T"]))
           for e in comp.api_endpoints]
    ref_eps = [(e.name, e.kind, e.api, e.api_scope, _base(e.api_params["T"]))
               for e in ref.api_endpoints]
    assert sorted(eps) == sorted(ref_eps)
    (blk,), (rblk,) = comp.proc_blocks, ref.proc_blocks
    assert (blk.name, blk.kind, blk.lower) == (rblk.name, rblk.kind, rblk.lower)
    assert [(p.path, p.method) for p in blk.port_calls] == \
        [(p.path, p.method) for p in rblk.port_calls]
    # An endpoint's item type is a key of the mapper's type table (8.3 glue
    # resolves T through it).
    for e in comp.api_endpoints:
        assert e.api_params["T"].ref_name in im.ctxt.type_m


_ENGINES = {"rd": ("rd_eng_top", ["rd_addr", "rd_cmd_chan", "rd_data"], ["rd_addr", "rd_data"]),
            "wr": ("wr_eng_top", ["wr_eng", "wr_sts_chan", "wr_sts"], ["wr_eng", "wr_sts"])}


@pytest.mark.parametrize("unal", ["0", "1"])
@pytest.mark.parametrize("cfg", ["", "-a64", "-u", "-w"])
@pytest.mark.parametrize("side", ["rd", "wr"])
def test_spec_engines_map(side, cfg, unal):
    """Every spec P-form engine maps in every type configuration, aligned
    or not: '0/'1, reductions, module-level state (wr_sts.bresp) and a
    port call after a comment (wr_eng) are covered (step 8.2)."""
    from fw.hdl.fe.sv.ir_map import IrMapper
    from zuspec.fe.sv.module_mapper import ModuleMapper

    top, files, engines = _ENGINES[side]
    tdir = AX / "arch/axi_dma/hand/base" / f"p.{'eng' if side == 'rd' else 'wr'}{cfg}-emit"
    c = pyslang.ast.Compilation()
    for f in [SPEC / "rv_if.sv", tdir / f"{top}_types_pkg.sv", *[SPEC / f"{m}.sv" for m in files]]:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromFile(str(f)))
    src = f"`define HAND_UNAL {unal}\n" + (SPEC / f"{top}.sv").read_text()
    c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(src, f"{top}.sv"))
    assert not [d for d in c.getAllDiagnostics() if d.isError()]
    insts = {m.definition.name: m for m in c.getRoot().topInstances[0].body
             if m.kind == _SK.Instance}

    class _Rt:
        headers = None
    for e in engines:
        mm = ModuleMapper(IrMapper(_Rt())._type)
        comp = mm.map(insts[e])
        assert comp is not None and not mm.reporter.errors, \
            (e, [x.message for x in mm.reporter.errors])
        assert comp.proc_blocks[0].port_calls
