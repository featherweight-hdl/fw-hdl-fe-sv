"""Task-sync crossings lowered to ready/valid ports (xing-lowering-plan.md
S4; zuspec-synth ``sync_xing_lower``): the ports, the comb block that
drives the handshake from a step's control flow, port lifting to the top,
and that the result lints clean under ``verilator -Wall``."""
import shutil
import subprocess

import pytest

from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.api import spec_dir
from fw.hdl.fe.sv.emit import emit_sv
from zuspec.synth.passes.sync_xing_lower import SyncXingLowerError

needs_verilator = pytest.mark.skipif(shutil.which("verilator") is None,
                                     reason="verilator not on PATH")

LIB = spec_dir() / "conformance" / "_lib"

HEAD = """
`timescale 1ns/1ps
`include "fw_hdl_macros.svh"
package xs;
    import fw_hdl_pkg::*;
    `include "test_proc.svh"
"""

TAIL = """
    class top extends test_proc_top;
        `fw_component_utils(top)
        own u;
        virtual function void build();
            super.build();
            u = own::create("u", this);
        endfunction
    endclass
endpackage
"""

# A counter with a reset branch: every third edge out of reset it gives
# the count, if the outside is waiting; n is a state variable written
# before the give reads it. It takes from reqs while it has nothing to give.
OWN = """
    class own extends fw_component implements fw_step_if, fw_comb_if;
        `fw_component_utils(own)
        fw_to_sync #(bit [7:0])   reqs;
        fw_from_sync #(bit [7:0]) rsps;
        fw_output #(bit [7:0]) last;
        fw_output #(bit) w;
        bit [1:0] n;
        virtual function void build();
            reqs = fw_to_sync #(bit [7:0])::create("reqs", this);
            rsps = fw_from_sync #(bit [7:0])::create("rsps", this);
            last = fw_output #(bit [7:0])::create("last", this);
            w    = fw_output #(bit)::create("w", this);
        endfunction
        virtual function void comb();
            w.write(rsps.waiting());
        endfunction
        virtual function void step();
            bit [7:0] t;
            if (fw_reset_domain::in_reset(this)) begin
                n = 0;
                last.write(0);
            end else begin
                n = n + 2'd1;
                if (n == 2'd3 && rsps.waiting())
                    void'(rsps.give(last.read()));
                else if (reqs.take(t))
                    last.write(t);
            end
        endfunction
    endclass
"""


def _emit(tmp_path, own=OWN):
    src = tmp_path / "xs.sv"
    src.write_text(HEAD + own + TAIL)
    r = elaborate([str(src)], top="xs::top", incdirs=[str(LIB)])
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    res = emit_sv(ctxt, top, tmp_path / "gen", top_module="ptop")
    return res, (tmp_path / "gen" / "own.sv").read_text()


def test_ports_and_slice(tmp_path):
    _, text = _emit(tmp_path)
    for p in ("input logic reqs_valid", "output logic reqs_ready",
              "input logic [7:0] reqs_data", "output logic rsps_valid",
              "input logic rsps_ready", "output logic [7:0] rsps_data",
              "input logic rsps_wait"):
        assert p in text, text
    # The step keeps its writes; the take's output is the default when
    # nothing is taken.
    assert "always_ff @(posedge clk)" in text, text
    assert "t = reqs_valid ? reqs_data : 8'(0);" in text, text
    # The comb block: the step's control flow (its in_reset test too), n
    # as a local copy that the step's write updates.
    comb = text[text.index("// step_xing"):]
    comb = comb[:comb.index("\n  end\n")]
    assert "n__xs = n;" in comb and "n__xs = n__xs + 1;" in comb, comb
    assert "if (rst) begin" in comb and "n__xs = 0;" in comb, comb
    assert "if ((n__xs == 3) && rsps_wait) begin" in comb, comb
    assert "rsps_valid = 1;" in comb and "rsps_data = last;" in comb, comb
    assert "reqs_ready = 1;" in comb, comb
    assert "last <=" not in comb and "n <=" not in comb, comb


def test_lifted_to_top(tmp_path):
    res, _ = _emit(tmp_path)
    top = (tmp_path / "gen" / "ptop.sv").read_text()
    for p in ("input logic u_reqs_valid", "output logic u_reqs_ready",
              "output logic [7:0] u_rsps_data", "input logic u_rsps_wait"):
        assert p in top, top
    assert ".reqs_valid(u_reqs_valid)" in top, top


@needs_verilator
def test_lint(tmp_path):
    res, _ = _emit(tmp_path)
    files = res.filelist.read_text().split()
    p = subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", "ptop"] + files,
                       capture_output=True, text=True, cwd=tmp_path)
    msgs = [l for l in p.stderr.splitlines() if l.startswith("%Warning")]
    # Only rsps_ready, which nothing reads: the step discards give's
    # result (the handshake is still valid && ready at the edge).
    assert len(msgs) == 1 and "'rsps_ready'" in msgs[0] and "own.sv" in msgs[0], p.stderr


def test_take_into_field_is_an_error(tmp_path):
    own = OWN.replace("else if (reqs.take(t))\n                    last.write(t);",
                      "else if (reqs.take(st))\n                    last.write(st);") \
             .replace("bit [1:0] n;", "bit [1:0] n;\n        bit [7:0] st;")
    with pytest.raises(SyncXingLowerError, match="FW-E-XING-LOWER.*take"):
        _emit(tmp_path, own)


def test_xing_records(tmp_path):
    # The lowering records each crossing's ports (T1 of fw-hdl's
    # xtor-shell-plan.md): a back end builds the task side from these.
    import zuspec.ir.core as ir
    src = tmp_path / "xs.sv"
    src.write_text(HEAD + OWN + TAIL)
    r = elaborate([str(src)], top="xs::top", incdirs=[str(LIB)])
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    emit_sv(ctxt, top, tmp_path / "gen", top_module="ptop")
    own = {"/".join(x.path): x for x in ctxt.type_m["own"].sync_xings}
    assert list(own) == ["reqs", "rsps"], own
    assert own["reqs"].direction == ir.SyncXingDir.TO_SYNC
    assert own["reqs"].ports == {"valid": "reqs_valid", "ready": "reqs_ready",
                                 "data": "reqs_data"}
    assert own["rsps"].direction == ir.SyncXingDir.FROM_SYNC
    assert own["rsps"].ports == {"valid": "rsps_valid", "ready": "rsps_ready",
                                 "data": "rsps_data", "wait": "rsps_wait"}
    assert own["rsps"].depth == 1
    assert own["rsps"].element_type.bits == 8, own["rsps"].element_type
    lifted = {"/".join(x.path): x for x in ctxt.type_m["ptop"].sync_xings}
    assert list(lifted) == ["u/reqs", "u/rsps"], lifted
    assert lifted["u/rsps"].ports["wait"] == "u_rsps_wait"
    assert lifted["u/reqs"].direction == ir.SyncXingDir.TO_SYNC


# own with task code: run() feeds rsps back to reqs (the task side of
# both crossings); last is a field after the crossings, its index moves.
OWN_RUN = OWN.replace("implements fw_step_if, fw_comb_if;",
                      "implements fw_step_if, fw_comb_if, fw_run_if;").replace(
    "    endclass", """        virtual task run();
            bit [7:0] x;
            forever begin rsps.get(x); reqs.put(x); end
        endtask
    endclass""")


def test_task_blocks_kept(tmp_path):
    # Lowering keeps task code apart from the RTL blocks (T1/T2 follow-up
    # of fw-hdl's xtor-shell-plan.md): a crossing is named by its path,
    # the sync_xings record's.
    import zuspec.ir.core as ir
    src = tmp_path / "xs.sv"
    src.write_text(HEAD + OWN_RUN + TAIL)
    r = elaborate([str(src)], top="xs::top", incdirs=[str(LIB)])
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    emit_sv(ctxt, top, tmp_path / "gen", top_module="ptop")
    own = ctxt.type_m["own"]
    assert all(b.kind != ir.ProcKind.TASK for b in own.proc_blocks)
    (t,) = own.task_blocks
    (w,) = [s for s in t.body if isinstance(s, ir.StmtWhile)]
    calls = [s.expr.value for s in w.body]
    assert [([e.name for e in c.func.value.elements], c.func.attr) for c in calls] == [
        (["rsps"], "get"), (["reqs"], "put")]
    assert {"/".join(x.path) for x in own.sync_xings} == {"reqs", "rsps"}
    assert ctxt.type_m["ptop"].task_blocks == []


def _xtor(tmp_path):
    from fw.hdl.fe.sv.emit import emit_xtor
    src = tmp_path / "xs.sv"
    src.write_text(HEAD + OWN + TAIL)
    r = elaborate([str(src)], top="xs::top", incdirs=[str(LIB)])
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    return emit_xtor(ctxt, top, "own", tmp_path / "gen")


def test_xtor_shell(tmp_path):
    # T3 of fw-hdl's xtor-shell-plan.md: interface and shell from the
    # core's sync_xings. own has a clock (its step), so the shell's clock
    # is the core's; rsps has a wait port, driven by the interface.
    res = _xtor(tmp_path)
    gen = tmp_path / "gen"
    names = [f.name for f in res.files]
    for n in ("own_xtor_core.sv", "own_xtor_if.sv", "own_xtor.sv"):  # no packed types: no package
        assert n in names, names
    itf = (gen / "own_xtor_if.sv").read_text()
    assert "interface own_xtor_if(input logic clock);" in itf, itf
    assert "task automatic reqs_put(input logic [7:0] item);" in itf, itf
    assert "task automatic rsps_get(output logic [7:0] item);" in itf, itf
    assert "logic rsps_gave, rsps_got, rsps_wait;" in itf, itf
    sh = (gen / "own_xtor.sv").read_text()
    assert "own_xtor_if u_if(.clock(clk));" in sh, sh
    assert "own_xtor_core u_core(" in sh, sh
    for c in (".clk(clk)", ".last(last)", ".rsps_wait(u_if.rsps_wait)",
              ".reqs_data(u_if.reqs_data)"):
        assert c in sh, sh
    assert "input logic clk" in sh and "reqs_valid" not in sh.split(");")[0], sh


def test_xtor_bridge(tmp_path):
    # T4 of fw-hdl's xtor-shell-plan.md: the bridge class from the core's
    # task code; run() is its run(), each crossing call the interface's
    # task through vif.
    from fw.hdl.fe.sv.emit import emit_xtor
    src = tmp_path / "xs.sv"
    src.write_text(HEAD + OWN_RUN + TAIL)
    r = elaborate([str(src)], top="xs::top", incdirs=[str(LIB)])
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    res = emit_xtor(ctxt, top, "own", tmp_path / "gen")
    assert res.bridge == tmp_path / "gen" / "own_bridge_pkg.sv"
    assert str(res.bridge) not in res.filelist.read_text()
    pkg = res.bridge.read_text()
    assert "package own_bridge_pkg;" in pkg and '`include "own_bridge.svh"' in pkg, pkg
    cls = (tmp_path / "gen" / "own_bridge.svh").read_text()
    assert "class own_bridge extends fw_component implements fw_run_if;" in cls, cls
    assert "virtual own_xtor_if vif;" in cls, cls
    body = cls[cls.index("virtual task run();"):cls.index("endtask")]
    assert [l.strip() for l in body.splitlines()[1:]] == [
        "logic [7:0] x;", "forever begin", "vif.rsps_get(x);", "vif.reqs_put(x);",
        "end", ""], cls


@needs_verilator
def test_xtor_shell_lint(tmp_path):
    res = _xtor(tmp_path)
    files = [f for f in res.filelist.read_text().split() if not f.endswith("_lowered.sv")]
    p = subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", "own_xtor"] + files,
                       capture_output=True, text=True, cwd=tmp_path)
    msgs = [l for l in p.stderr.splitlines() if l.startswith("%Warning")]
    # The core's rsps_ready as in test_lint; nothing in the interface or shell.
    assert all("own_xtor_core.sv" in m and "'rsps_ready'" in m for m in msgs), p.stderr
