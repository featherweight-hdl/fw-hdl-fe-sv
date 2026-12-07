"""Task-sync crossings as Zuspec IR (xing-lowering-plan.md S1, S2): each
``fw_to_sync``/``fw_from_sync`` is a ``DataTypeSyncXing`` field of its
owner, and each process block lists the crossing methods it calls
(``xing_uses``); in a step or comb body a call is an ``ExprCall`` on the
field. The side checks (S3) are the ``sync_xing_*`` conformance scenarios."""
import zuspec.ir.core as ir

from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.api import spec_dir
from fw.hdl.fe.sv.ir_map import to_ir


def _ir(files, top, incdirs, parameterize=False):
    r = elaborate([str(f) for f in files], top=top, incdirs=[str(d) for d in incdirs])
    assert r.ok, "\n".join(map(str, r.diags))
    # to_ir directly: a run() component is FW-E-EMIT-RUN, which is the
    # emit path's error, not elaboration's.
    ctxt, top, _ = to_ir(r.rt, parameterize, False)
    return r, ctxt


def _xings(t):
    return {f.name: f.datatype for f in t.fields if isinstance(f.datatype, ir.DataTypeSyncXing)}


def _uses(t):
    return {b.name: (b.kind, [(list(u.path), u.method) for u in b.xing_uses])
            for b in t.proc_blocks}


def _calls(x, out):
    if isinstance(x, ir.ExprCall) and isinstance(x.func, ir.ExprAttribute):
        out.append(x)
    if isinstance(x, list):
        for y in x:
            _calls(y, out)
    elif hasattr(x, "__dataclass_fields__"):
        for k in x.__dataclass_fields__:
            _calls(getattr(x, k), out)
    return out


def _scenario(name):
    d = spec_dir() / "conformance" / name
    return _ir([d / "top.sv"], "scenario::top", [d, d.parent / "_lib"])


def test_fields_and_uses():
    r, ctxt = _scenario("sync_xing_ok")
    xc = ctxt.type_m["xc"]
    xs = _xings(xc)
    assert {n: t.direction for n, t in xs.items()} == {
        "reqs": ir.SyncXingDir.TO_SYNC, "rsps": ir.SyncXingDir.FROM_SYNC}
    assert xs["reqs"].element_type.bits == 8 and xs["reqs"].depth == 1
    assert _uses(xc) == {
        "step": (ir.ProcKind.STEP, [(["rsps"], "ready"), (["reqs"], "take"),
                                    (["rsps"], "give")]),
        "look": (ir.ProcKind.COMB, [(["reqs"], "valid"), (["reqs"], "peek")]),
    }
    # The non-owner's run(): the process side, on its child's crossings.
    assert _uses(ctxt.type_m["drv"]) == {
        "run": (ir.ProcKind.TASK, [(["x", "reqs"], "put"), (["x", "rsps"], "get")])}
    # The netlist lists each crossing.
    objs = {o["path"]: o for o in r.netlist()["objects"]}
    assert objs["top.dr.x.reqs"] == {"path": "top.dr.x.reqs", "kind": "xing",
                                     "dir": "to_sync", "type": "bit[7:0]", "depth": 1}


def test_step_calls():
    _, ctxt = _scenario("sync_xing_ok")
    xc = ctxt.type_m["xc"]
    step = [b for b in xc.proc_blocks if b.name == "step"][0]
    ix = {f.name: i for i, f in enumerate(xc.fields)}
    calls = {c.func.attr: c for c in _calls(step.body, [])}
    assert sorted(calls) == ["give", "ready", "take"]
    take = calls["take"]
    assert isinstance(take.func.value, ir.ExprRefField) and take.func.value.index == ix["reqs"]
    # take's output argument: the local it writes
    assert [type(a).__name__ for a in take.args] == ["ExprRefLocal"]
    assert take.args[0].name == "t"
    assert calls["give"].func.value.index == ix["rsps"]


SRC = """
`include "fw_hdl_macros.svh"
package xs;
    import fw_hdl_pkg::*;
    typedef struct packed { bit [7:0] a; bit b; } pay_t;
    // A class-local payload type (its name holds '::' in the crossing's
    // specialization), the calls in a local's initializer and an export
    // task that is not run().
    class own #(int W = 8) extends fw_component implements fw_step_if, fw_comb_if;
        `fw_component_utils(own #(W))
        typedef struct packed { bit [W-1:0] d; } item_t;
        fw_to_sync #(item_t) reqs;
        fw_from_sync #(pay_t) rsps;
        fw_output #(bit [W-1:0]) o;
        virtual function void build();
            reqs = fw_to_sync #(item_t)::create("reqs", this, 2);
            rsps = fw_from_sync #(pay_t)::create("rsps", this);
            o = fw_output #(bit [W-1:0])::create("o", this);
        endfunction
        virtual function void comb();
            item_t h = reqs.peek();
            o.write(h.d);
        endfunction
        virtual function void step();
            item_t t;
            pay_t p;
            if (reqs.take(t)) begin
                p.a = t.d;
                void'(rsps.give(p));
            end
        endfunction
        task access(input item_t i, output pay_t r);
            reqs.put(i);
            rsps.get(r);
        endtask
    endclass
    class top extends fw_component;
        `fw_component_utils(top)
        fw_clock_domain clk;
        fw_reset_domain rst;
        own #(8) u;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            rst = fw_reset_domain::create("rst", this,
                                          fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_clock_domain::set(this, clk);
            fw_reset_domain::set(this, rst);
            u = own #(8)::create("u", this);
        endfunction
    endclass
endpackage
"""


def test_class_local_type_and_export_task(tmp_path):
    f = tmp_path / "xs.sv"
    f.write_text(SRC)
    for par in (False, True):
        _, ctxt = _ir([f], "xs::top", [tmp_path], parameterize=par)
        t = [t for n, t in ctxt.type_m.items() if n.startswith("own")][0]
        xs = _xings(t)
        assert isinstance(xs["reqs"].element_type, ir.DataTypeRef)
        assert xs["reqs"].depth == 2
        assert _uses(t) == {
            "comb": (ir.ProcKind.COMB, [(["reqs"], "peek")]),
            "step": (ir.ProcKind.STEP, [(["reqs"], "take"), (["rsps"], "give")]),
            "access": (ir.ProcKind.TASK, [(["reqs"], "put"), (["rsps"], "get")]),
        }


_HELD = """
`timescale 1ns/1ps
`include "fw_hdl_macros.svh"
package hp;
    import fw_hdl_pkg::*;
    class xc extends fw_component implements fw_step_if;
        `fw_component_utils(xc)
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
    endclass
    class top extends fw_component implements fw_run_if;
        `fw_component_utils(top)
        xc x;
        virtual function void build();
            x = xc::create("x", this);
        endfunction
        virtual task run();
            bit [7:0] s;
            forever begin
                x.starts.get(s);
                x.outs.put(s);
                x.starts.done();
            end
        endtask
    endclass
endpackage
"""


def test_held_crossing(tmp_path):
    # fw_from_sync_held (fw-hdl docs/design/held-crossing.md): a from_sync
    # crossing with held=True; the process side calls get and done, the
    # sync side busy, ready and give.
    f = tmp_path / "hp.sv"
    f.write_text(_HELD)
    r, ctxt = _ir([f], "hp::top", [])
    xs = _xings(ctxt.type_m["xc"])
    assert xs["starts"].direction == ir.SyncXingDir.FROM_SYNC and xs["starts"].held
    assert _uses(ctxt.type_m["xc"])["step"][1] == [
        (["starts"], "busy"), (["starts"], "ready"), (["starts"], "give"), (["outs"], "take")]
    assert [m for _, m in _uses(ctxt.type_m["top"])["run"][1]] == ["get", "put", "done"]
    objs = {o["path"]: o for o in r.netlist()["objects"]}
    assert objs["top.x.starts"]["held"] is True and objs["top.x.starts"]["dir"] == "from_sync"
