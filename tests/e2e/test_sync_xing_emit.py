"""Task-sync crossings lowered to ready/valid ports (xing-lowering-plan.md
S4; zuspec-synth ``sync_xing_lower``): the ports, the comb block that
drives the handshake from a step's control flow, port lifting to the top,
and that the result lints clean under ``verilator -Wall``."""
import importlib.util
import shutil
import subprocess
from pathlib import Path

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
    assert "n__xs = n;" in comb and "n__xs = n__xs + 2'd1;" in comb, comb
    # The reset's write to n__xs is read by nothing after it: dropped
    assert "if (rst) begin" in comb and "n__xs = 0;" not in comb, comb
    assert "if ((n__xs == 2'd3) && rsps_wait) begin" in comb, comb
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


# A notify crossing (processes.md, "Notify crossings"): out of reset, give
# each edge the count is odd; no ready port, the subscribers are not in the
# module.
NOTIFY = """
    class own extends fw_component implements fw_step_if;
        `fw_component_utils(own)
        fw_sync_notify #(bit [7:0]) seen;
        fw_output #(bit [7:0]) cnt;
        virtual function void build();
            seen = fw_sync_notify #(bit [7:0])::create("seen", this);
            cnt  = fw_output #(bit [7:0])::create("cnt", this);
        endfunction
        virtual function void step();
            if (fw_reset_domain::in_reset(this))
                cnt.write(0);
            else begin
                cnt.write(cnt.read() + 8'd1);
                if (cnt.read()[0])
                    seen.give(cnt.read());
            end
        endfunction
    endclass
"""


def test_notify_ports(tmp_path):
    _, text = _emit(tmp_path, NOTIFY)
    assert "output logic seen_valid" in text, text
    assert "output logic [7:0] seen_data" in text, text
    assert "seen_ready" not in text, text
    comb = text[text.index("// step_xing"):]
    assert "seen_valid = 1;" in comb and "seen_data = cnt;" in comb, comb
    top = (tmp_path / "gen" / "ptop.sv").read_text()
    assert "output logic u_seen_valid" in top, top


@needs_verilator
def test_notify_lint(tmp_path):
    res, _ = _emit(tmp_path, NOTIFY)
    files = res.filelist.read_text().split()
    p = subprocess.run(["verilator", "--lint-only", "-Wall", "--top-module", "ptop"] + files,
                       capture_output=True, text=True, cwd=tmp_path)
    msgs = [l for l in p.stderr.splitlines() if l.startswith("%Warning")]
    assert msgs == [], p.stderr


def _notify_xtor(tmp_path, flavor):
    from fw.hdl.fe.sv.emit import emit_xtor
    src = tmp_path / "xs.sv"
    src.write_text(HEAD + NOTIFY + TAIL)
    r = elaborate([str(src)], top="xs::top", incdirs=[str(LIB)])
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    return emit_xtor(ctxt, top, "own", tmp_path / "gen", flavor=flavor)


def test_notify_xtor(tmp_path):
    # Step 5 of sync-fn-crossing.md: the interface's seen_next returns the
    # item of the next edge with one; the bridge holds the subscribers
    # (fw_notify_if, typed as the class model's item) and run() forks the
    # delivery.
    _notify_xtor(tmp_path, "fw-hdl")
    gen = tmp_path / "gen"
    itf = (gen / "own_xtor_if.sv").read_text()
    assert "task automatic seen_next(output logic [7:0] item);" in itf, itf
    assert "seen_ready" not in itf, itf
    sh = (gen / "own_xtor.sv").read_text()
    assert ".seen_valid(u_if.seen_valid)" in sh and ".seen_data(u_if.seen_data)" in sh, sh
    cls = (gen / "own_bridge.svh").read_text()
    assert "class own_bridge extends fw_component implements fw_run_if;" in cls, cls
    assert "function void seen_subscribe(fw_notify_if #(bit [7:0]) s);" in cls, cls
    assert "vif.seen_next(item);" in cls and "seen_deliver();" in cls, cls


# A plain-SV bench for the plain bridge: out of reset, the core gives its
# count at each edge where the count is odd; the subscriber checks each
# item against the core's cnt as it arrives (cnt changes at the edge after
# the delivery, so a late item would not match).
NOTIFY_TB = """
`timescale 1ns/1ps
module tb;
    import own_bridge_pkg::*;
    bit clk;
    logic rst = 1;
    logic [7:0] cnt;
    always #5 clk = ~clk;
    own_xtor dut(.clk(clk), .rst(rst), .cnt(cnt));
    class rec implements own_bridge_seen_sub;
        string s = "R";
        int bad;
        virtual function void notify(input bit [7:0] t);
            s = {s, $sformatf(" %0d", t)};
            if (t != tb.cnt) bad++;
        endfunction
    endclass
    own_bridge b;
    rec r;
    initial begin
        b = new(dut.u_if);
        r = new;
        b.seen_subscribe(r);
        fork b.run(); join_none
        repeat (3) @(posedge clk);
        rst <= 0;
        repeat (12) @(posedge clk);
        $display("%s bad %0d", r.s, r.bad);
        $finish;
    end
endmodule
"""


@needs_verilator
def test_notify_xtor_plain_sim(tmp_path):
    res = _notify_xtor(tmp_path, "plain")
    gen = tmp_path / "gen"
    (tmp_path / "tb.sv").write_text(NOTIFY_TB)
    files = res.filelist.read_text().split() + [str(res.bridge), str(tmp_path / "tb.sv")]
    obj = tmp_path / "obj"
    p = subprocess.run(["verilator", "--binary", "-Wno-fatal", "-Wno-lint", "-Wno-style",
                        f"-I{gen}", "--top-module", "tb", "-Mdir", str(obj), "-o", "Vtb"]
                       + files, capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    p = subprocess.run([str(obj / "Vtb")], capture_output=True, text=True)
    got = [l for l in p.stdout.splitlines() if l.startswith("R ")]
    assert got == ["R 1 3 5 7 9 bad 0"], p.stdout


# The fw-hdl bridge on fw-hdl-rt-sv: the same check, the subscriber an
# fw_notify_if of the class model's item type.
NOTIFY_FW_TB = """
`timescale 1ns/1ps
`include "fw_hdl_macros.svh"
package ntb_pkg;
    import fw_hdl_pkg::*;
    import own_bridge_pkg::*;
    class top_c extends fw_component;
        `fw_component_utils(top_c)
        fw_clock_domain clk;
        own_bridge      b;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            b = own_bridge::create("b", this);
        endfunction
    endclass
endpackage

module tb;
    import fw_hdl_pkg::*;
    import ntb_pkg::*;
    bit clk;
    logic rst = 1;
    logic [7:0] cnt;
    always #5 clk = ~clk;
    own_xtor dut(.clk(clk), .rst(rst), .cnt(cnt));
    fw_pin_bridge #(bit, "top.clk") b_clk(.i(clk), .o());
    class rec implements fw_notify_if #(bit [7:0]);
        string s = "R";
        int bad;
        virtual function void notify(input bit [7:0] t);
            s = {s, $sformatf(" %0d", t)};
            if (t != tb.cnt) bad++;
        endfunction
    endclass
    top_c t;
    rec r;
    initial begin
        t = top_c::create("top", null);
        void'(__fw_rt::elaborate(t));
        t.b.vif = dut.u_if;
        r = new;
        t.b.seen_subscribe(r);
        repeat (3) @(posedge clk);
        rst <= 0;
        repeat (12) @(posedge clk);
        $display("%s bad %0d", r.s, r.bad);
        foreach (__fw_rt::diags[i]) $display("D %s %s", __fw_rt::diags[i].id, __fw_rt::diags[i].path);
        $finish;
    end
endmodule
"""


@needs_verilator
def test_notify_xtor_fw_sim(tmp_path):
    res = _notify_xtor(tmp_path, "fw-hdl")
    gen = tmp_path / "gen"
    rt = Path(__file__).resolve().parents[3] / "fw-hdl-rt-sv" / "sv"
    spec = spec_dir()
    (tmp_path / "tb.sv").write_text(NOTIFY_FW_TB)
    files = [str(rt / "fw_hdl_pkg.sv"), str(rt / "fw_pin_bridge.sv")] \
        + res.filelist.read_text().split() + [str(res.bridge), str(tmp_path / "tb.sv")]
    obj = tmp_path / "obj"
    p = subprocess.run(["verilator", "--binary", "-Wno-fatal", "-Wno-lint", "-Wno-style",
                        f"-I{gen}", f"-I{rt}", f"-I{spec / 'bindings' / 'sv'}",
                        "--top-module", "tb", "-Mdir", str(obj), "-o", "Vtb"]
                       + files, capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == 0, p.stdout + p.stderr
    p = subprocess.run([str(obj / "Vtb")], capture_output=True, text=True)
    got = [l for l in p.stdout.splitlines() if l.startswith(("R ", "D "))]
    assert got == ["R 1 3 5 7 9 bad 0"], p.stdout


@needs_verilator
@pytest.mark.skipif(importlib.util.find_spec("cocotb") is None, reason="cocotb not installed")
@pytest.mark.parametrize("wait", ["event", "edge"])
def test_notify_xtor_cocotb(tmp_path, monkeypatch, wait):
    # The cocotb bridge: seen_subscribe(fn), fn called with each item
    # after the edge the core gives it at, in both wait modes.
    from cocotb_tools.runner import get_runner
    from fw.hdl.fe.sv.emit import emit_xtor
    src = tmp_path / "xs.sv"
    src.write_text(HEAD + NOTIFY + TAIL)
    r = elaborate([str(src)], top="xs::top", incdirs=[str(LIB)])
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    gen = tmp_path / "gen"
    res = emit_xtor(ctxt, top, "own", gen, flavor="cocotb", cocotb_wait=wait)
    here = Path(__file__).parent / "cocotb_notify"
    srcs = [l for l in res.filelist.read_text().split() if not l.endswith("_lowered.sv")]
    runner = get_runner("verilator")
    log = tmp_path / "build.log"
    runner.build(sources=srcs + [str(here / "notify_cocotb_tb.sv")],
                 hdl_toplevel="notify_cocotb_tb", build_dir=str(tmp_path / "sim_build"),
                 build_args=["-Wno-fatal", "-Wno-lint", "-Wno-style"],
                 always=True, log_file=str(log))
    monkeypatch.syspath_prepend(str(gen))     # the runner passes sys.path as PYTHONPATH
    monkeypatch.syspath_prepend(str(here))
    log = tmp_path / "run.log"
    runner.test(hdl_toplevel="notify_cocotb_tb", test_module="notify_cocotb",
                build_dir=str(tmp_path / "sim_build"), test_dir=str(tmp_path),
                log_file=str(log), results_xml=str(tmp_path / "results.xml"))
    got = [l for l in log.read_text().splitlines() if l.startswith("R ")]
    assert got == ["R 1 3 5 7 9 bad 0"], log.read_text()[-3000:]


HELD = """
    // A held crossing (fw-hdl docs/design/held-crossing.md): run() reads
    // the given value in place from get to done.
    class own extends fw_component implements fw_step_if, fw_run_if;
        `fw_component_utils(own)
        fw_from_sync_held #(bit [7:0]) starts;
        fw_to_sync #(bit [7:0])        outs;
        fw_output #(bit)       b;
        fw_output #(bit [7:0]) o;
        virtual function void build();
            starts = fw_from_sync_held #(bit [7:0])::create("starts", this);
            outs   = fw_to_sync #(bit [7:0])::create("outs", this);
            b      = fw_output #(bit)::create("b", this);
            o      = fw_output #(bit [7:0])::create("o", this);
        endfunction
        virtual function void step();
            bit [7:0] t;
            b.write(starts.busy());
            if (starts.ready()) void'(starts.give(8'd5));
            if (outs.take(t)) o.write(t);
        endfunction
        virtual task run();
            bit [7:0] s;
            forever begin
                starts.get(s);
                fw_clock_domain::tick(this);
                outs.put(s + 8'd1);
                starts.done();
            end
        endtask
    endclass
"""


def test_held_lowered(tmp_path):
    # No queue register for starts: run() reads starts_data; the window
    # is starts_busy, which the step reads through busy().
    src = tmp_path / "xs.sv"
    src.write_text(HEAD + HELD + TAIL)
    r = elaborate([str(src)], top="xs::top", incdirs=[str(LIB)], lower=True)
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir(lower_run=True)
    emit_sv(ctxt, top, tmp_path / "gen", top_module="ptop")
    text = (tmp_path / "gen" / "own.sv").read_text()
    assert "b <= starts_busy;" in text, text
    assert "starts_data = 8'd5;" in text and "starts_busy = run__state" in text, text
    assert "(starts_data + 8'd1)" in text and "run_starts_q" not in text, text
