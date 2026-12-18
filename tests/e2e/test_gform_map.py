"""G-form front end (fw-hdl gpform-frontend-scoping.md): every fw-verilog-axi
glib module (guarded actions in one ``always_ff`` on rv_if's non-blocking
has/item/pop, room/load API) maps to a component with std get/put port
endpoints and one ``actions`` step block: one StmtIf per named action."""
from pathlib import Path

import pyslang
import pytest

AX = Path(__import__("os").environ.get("AX_ROOT") or Path(__file__).resolve().parents[4] / "explore/axi")  # fw-verilog-axi copy in the fw-hdl-gpform tree (AX_ROOT overrides)
GLIB = AX / "arch/axi_dma/mod/glib/src"
RV_IF = AX / "arch/elastic/rtl/rv_if.sv"
BASE = AX / "arch/axi_dma/hand/base"

pytestmark = pytest.mark.skipif(not (GLIB / "rd_addr.sv").is_file(),
                                reason=f"fw-verilog-axi not found at {AX}")

_SK = pyslang.ast.SymbolKind

SIDES = {
    "rd": (["rd_addr.sv", "rd_cmd_chan.sv", "rd_data.sv"],
           "p.eng-emit/rd_eng_top_types_pkg.sv", "rd_eng_top"),
    "wr": (["wr_eng.sv", "wr_sts_chan.sv", "wr_sts.sv"],
           "p.wr-emit/wr_eng_top_types_pkg.sv", "wr_eng_top"),
}

# module -> (endpoints {name: api}, actions in order, module functions)
EXPECT = {
    "rd_addr": ({"desc": "fw_get_if", "cmd": "fw_put_if", "ar": "fw_put_if"},
                ["issue_cmd", "start", "issue_ar", "finish"], ["burst_of"]),
    "rd_cmd_chan": ({"i": "fw_get_if", "o": "fw_put_if"}, ["pass"], []),
    "rd_data": ({"cmd": "fw_get_if", "r": "fw_get_if", "axis": "fw_put_if",
                 "sts": "fw_put_if"}, ["start", "bubble", "beat"], []),
    "wr_eng": ({"desc": "fw_get_if", "aw": "fw_put_if", "axis": "fw_get_if",
                "w": "fw_put_if", "ent": "fw_put_if"},
               ["start", "issue_aw", "beat", "drop", "finish"], ["burst_of"]),
    "wr_sts_chan": ({"i": "fw_get_if", "o": "fw_put_if"}, ["pass"], []),
    "wr_sts": ({"ent": "fw_get_if", "b": "fw_get_if", "sts": "fw_put_if"},
               ["retire"], []),
}

G_API = {"fw_get_if": {"has", "item", "pop"}, "fw_put_if": {"room", "load"}}


def _map_side(side, unal):
    from fw.hdl.fe.sv.ir_map import IrMapper
    from zuspec.fe.sv.module_mapper import ModuleMapper

    files, types, top = SIDES[side]
    c = pyslang.ast.Compilation()
    for f in [RV_IF, BASE / types] + [GLIB / f for f in files]:
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromFile(str(f)))
    src = f"`define HAND_UNAL {unal}\n" + (GLIB / f"{top}.sv").read_text()
    c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(src, f"{top}.sv"))
    assert not [d for d in c.getAllDiagnostics() if d.isError()]
    t = next(x for x in c.getRoot().topInstances if x.name == top)

    class _Rt:
        headers = None
    im = IrMapper(_Rt())
    out = {}
    for m in t.body:
        if m.kind == _SK.Instance and m.definition.name != "rv_if":
            mm = ModuleMapper(im._type)
            comp = mm.map(m)
            assert comp is not None, (m.definition.name,
                                      [e.message for e in mm.reporter.errors])
            out[m.definition.name] = comp
    return out


@pytest.mark.parametrize("side,unal", [("rd", 0), ("rd", 1), ("wr", 0), ("wr", 1)])
def test_glib_modules_map(side, unal):
    from zuspec.ir.core.proc_block import ProcKind
    from zuspec.ir.core.stmt import StmtIf

    comps = _map_side(side, unal)
    assert set(comps) == {f[:-3] for f in SIDES[side][0]}
    for name, comp in comps.items():
        eps, acts, funcs = EXPECT[name]
        assert {e.name: e.api for e in comp.api_endpoints} == eps, name
        assert [f.name for f in comp.proc_funcs] == funcs, name
        (blk,) = comp.proc_blocks
        assert blk.name == "actions" and blk.kind == ProcKind.STEP
        got = [s.pragmas["fw_action"] for s in blk.body if isinstance(s, StmtIf)]
        assert got == acts, name
        # every port used, only through its G-form API
        used = {}
        for p in blk.port_calls:
            used.setdefault(p.path[0], set()).add(p.method)
        assert set(used) == set(eps), name
        for port, meths in used.items():
            assert meths <= G_API[eps[port]], (name, port, meths)
        # each consumer is popped, each producer loaded
        for port, api in eps.items():
            assert ("pop" if api == "fw_get_if" else "load") in used[port], (name, port)
