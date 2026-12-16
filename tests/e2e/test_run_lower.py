"""run() lowered to RTL (fw-hdl run-lowering-plan.md P0-min, P2, P3).

The accumulator of ``sv/run_lower/acc_pkg.sv`` goes through fe-sv with
``to_ir(lower_run=True)``, zuspec-synth's run lowering (``proc.from_core``,
the as-written engine, ``proc.lower``, projected back into the component's
step and comb blocks) and be-sv: one module, its crossings internal. Its
RTL runs against the class model on fw-hdl-rt-sv (``acc_bench.sv``), the
same pins driven, and both print the same transfers on the same cycles.

Variants (SV defines): none (the loop runs in the cycle of the get),
``ACC_TICK`` (a tick per pass: a counter and one pass's datapath),
``ACC_TICK2`` (``tick(this, 2)`` too), ``ACC_TICKC=n`` (a tick every n
passes but the last, as fw_des's ``rounds_per_cycle``), ``ACC_PERM`` (a
function with a ``for`` over a ``localparam`` table and a table read at a
run-time index, as DES's), ``ACC_RESET`` (``reset_state()`` sets run()'s
field, D2); the bench's ``+rst2`` resets mid-run (run() killed and
restarted, R2/R3).

The API-port accumulator of ``sv/run_lower/acc_api_pkg.sv`` (P5, P4): its
std ``fw_get_if``/``fw_put_if`` ports, unbound at the lowering top, become
ready/valid pins with packed-struct data; its param ``k`` (set through
``fw_param_override``) folds to a constant; the reset domain's style
(SYNC, ASYNC) and the polarity of its pin (``ACC_RST_LOW``) come from the
top. ``acc_api_bench.sv`` runs it against the class model behind std's
pin endpoints; ``+rstneg`` changes the reset at the falling edge, so the
first rising edge after deassert is checked as well.
``ACC_TAB`` adds fw_des's index forms (fw-des ppa-plan Q3): the index's step
and start, the registers of values of the index alone, the queue-less get
port and the put's item read from registers."""
import shutil
import subprocess
from pathlib import Path

import pytest

from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.api import spec_dir
from fw.hdl.fe.sv.emit import emit_sv
from fw.hdl.fe.sv.rt import ElabError
from zuspec.synth.proc.from_core import FromCoreError

SRC = Path(__file__).parent / "sv" / "run_lower"
PKGS = Path(__file__).resolve().parents[3]
RT = PKGS / "fw-hdl-rt-sv" / "sv"

needs_verilator = pytest.mark.skipif(shutil.which("verilator") is None,
                                     reason="verilator not on PATH")


def _defs(defs):
    """``NAME`` or ``NAME=value``."""
    return dict((d.split("=", 1) + ["1"])[:2] for d in defs)


def _emit(tmp_path, defs=(), src=None):
    files = [str(src)] if src is not None else [str(SRC / "acc_pkg.sv")]
    r = elaborate(files, top="acc_pkg::top", defines=_defs(defs))
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir(lower_run=True)
    res = emit_sv(ctxt, top, tmp_path / "gen", top_module="acc_dut",
                  rename={"acc": "acc_core"})
    return ctxt, res, (tmp_path / "gen" / "acc_core.sv").read_text()


def _sim(tmp_path, res, top, defs=(), args=()):
    spec = spec_dir()
    obj = tmp_path / f"obj_{top}"
    cmd = ["verilator", "--binary", "-Wno-fatal", "-Wno-lint", "-Wno-style",
           "--top-module", top, "-Mdir", str(obj), "-o", "V" + top,
           f"-I{RT}", f"-I{spec / 'bindings' / 'sv'}", f"-I{spec / 'std'}"] \
        + [f"+define+{k}={v}" for k, v in _defs(defs).items()] \
        + [str(RT / "fw_hdl_pkg.sv"), str(spec / "std" / "fw_hdl_std_pkg.sv"),
           str(RT / "fw_pin_bridge.sv"), str(SRC / "acc_pkg.sv")] \
        + res.filelist.read_text().split() + [str(SRC / "acc_bench.sv")]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == 0, p.stdout[-3000:] + p.stderr[-3000:]
    p = subprocess.run([str(obj / ("V" + top))] + list(args), capture_output=True, text=True)
    return [l for l in p.stdout.splitlines() if l.startswith(("I ", "O ", "R ", "D "))]


def _expect(lines, defs):
    """The responses the class model computes (the sums), in order."""
    ins = [int(l.split()[2]) for l in lines if l.startswith("I ")]
    outs = [int(l.split()[2]) for l in lines if l.startswith("O ")]
    if "ACC_PERM" in defs:
        return outs                          # checked against the class model only
    n = int(_defs(defs).get("ACC_N", 3))
    s, exp = 0x1234 if "ACC_RESET" in defs else 0, []
    for d in ins:
        s = (s + n * d) & 0xffff
        exp.append(s)
    return exp


def test_one_module(tmp_path):
    ctxt, res, text = _emit(tmp_path)
    acc = ctxt.type_m["acc_core"]
    # run() is in the module: no task block, no crossing ports or records
    assert acc.task_blocks == [] and acc.sync_xings == []
    assert {b.name for b in acc.proc_blocks} >= {"run", "run_xing", "step_xing", "comb"}
    for p in ("beats_", "res_"):
        assert f"input logic {p}" not in text and f"output logic {p}" not in text, text
    assert "logic beats_valid;" in text and "logic res_ready;" in text, text
    top = (tmp_path / "gen" / "acc_dut.sv").read_text()
    assert "u_beats" not in top and "u_res" not in top, top
    # sum is the class's field (no reset: reset_state() doesn't set it, D2);
    # the process state and the queues reset
    run = text[text.index("// run\n"):]
    rst = run[run.index("if (rst)"):run.index("end else")]
    assert "sum <=" not in rst and "run_beats_qv <= 1'd0;" in rst, rst
    assert "sum <=" in run


def test_reset_state_field(tmp_path):
    # D2: run()'s field resets when reset_state() sets it; the statement
    # moves from the step block to the lowered block, its one writer.
    _, _, text = _emit(tmp_path, ["ACC_RESET"])
    step = text[text.index("// step\n"):text.index("// step_xing")]
    assert "sum" not in step, step
    run = text[text.index("// run\n"):]
    assert "sum <= 16'd4660;" in run[run.index("if (rst)"):run.index("end else")], run


def test_waitless_loop_is_one_cycle(tmp_path):
    # As written, a loop without a wait runs in one cycle: the three adds
    # are one combinational path, no index register, no state per pass.
    _, _, text = _emit(tmp_path)
    assert "run_i" not in text, text
    assert text.count(" + ") >= 3, text


def test_tick_loop_is_a_counter(tmp_path):
    # A tick in the loop: a 2-bit counter (the index, narrowed to the bits
    # its values need) and one pass's add.
    _, _, text = _emit(tmp_path, ["ACC_TICK"])
    assert "logic [1:0] run_i;" in text, text
    run = text[text.index("// run\n"):text.index("// run_xing")]
    assert run.count("{8'd0, ") == 1, run


@needs_verilator
@pytest.mark.parametrize("defs,args", [
    ((), ()),
    ((), ("+full",)),
    (("ACC_TICK",), ()),
    (("ACC_TICK",), ("+full",)),
    (("ACC_TICK", "ACC_TICK2"), ()),
    (("ACC_PERM",), ()),
    (("ACC_PERM", "ACC_TICK"), ("+full",)),
    (("ACC_N=4", "ACC_TICKC=1"), ()),
    (("ACC_N=8", "ACC_TICKC=2"), ("+full",)),
    (("ACC_RESET",), ()),
    (("ACC_TICK",), ("+rst2",)),
    (("ACC_RESET", "ACC_TICK"), ("+rst2",)),
], ids=["gaps", "full", "tick", "tick-full", "tick2", "perm", "perm-tick-full",
        "tickc1", "tickc2-full", "reset-state", "tick-rst2", "reset-state-tick-rst2"])
def test_edge_for_edge(tmp_path, defs, args):
    _, res, _ = _emit(tmp_path, defs)
    ref = _sim(tmp_path, res, "acc_class", defs, args)
    got = _sim(tmp_path, res, "acc_rtl", defs, args)
    assert ref[-1].startswith("R sent 24 got "), ref
    assert got == ref
    if "+rst2" not in args:                 # a second reset drops items in flight
        assert ref[-1] == "R sent 24 got 24", ref
        outs = [int(l.split()[2]) for l in got if l.startswith("O ")]
        assert outs == _expect(got, defs)


@needs_verilator
def test_timing(tmp_path):
    # At full rate: a get shares its cycle with the code after it (the
    # result of the item taken at edge k is offered after edge k), a put
    # returns at the edge its item is taken, and the next get starts its
    # wait then (ready the cycle after): 2 cycles an item; a tick per pass
    # adds a cycle per pass.
    _, res, _ = _emit(tmp_path)
    got = _sim(tmp_path, res, "acc_rtl", (), ("+full",))
    cyc = [(l[0], int(l.split()[1])) for l in got if l[0] in "IO"]
    assert cyc[:6] == [("I", 6), ("O", 7), ("I", 8), ("O", 9), ("I", 10), ("O", 11)], cyc
    _, res, _ = _emit(tmp_path / "t", ["ACC_TICK"])
    got = _sim(tmp_path / "t", res, "acc_rtl", ("ACC_TICK",), ("+full",))
    cyc = [(l[0], int(l.split()[1])) for l in got if l[0] in "IO"]
    assert cyc[:4] == [("I", 6), ("O", 10), ("I", 11), ("O", 15)], cyc


def test_tick_every_n_passes(tmp_path):
    # fw_des's form, a tick after every n passes but the last: a loop over
    # cycles of n passes each (n copies of the pass, a counter), the last
    # cycle leaving the loop before its tick (zuspec-synth
    # test_proc_from_core counts the adds: n, not 8).
    _, _, text = _emit(tmp_path, ["ACC_N=8", "ACC_TICKC=2"])
    # the counter's top bit is never set (zuspec-synth run_lower project,
    # plan C3.1), and since P6 its low bit, always 0 as i steps by n=2, is
    # not stored either (read back as {run_i, 1'd0}): 2 live bits of i[3:0]
    assert "logic [1:0] run_i;" in text, text


def test_without_the_option(tmp_path):
    # Without lower_run, a run() that does more than hand off stays
    # FW-E-EMIT-RUN, as before.
    r = elaborate([str(SRC / "acc_pkg.sv")], top="acc_pkg::top")
    assert r.ok
    with pytest.raises(ElabError, match="FW-E-EMIT-RUN.*run\\(\\) is not lowered"):
        r.to_ir()


def _variant(tmp_path, *edits):
    text = (SRC / "acc_pkg.sv").read_text()
    for old, new in zip(edits[::2], edits[1::2]):
        assert old in text
        text = text.replace(old, new)
    p = tmp_path / "acc_var.sv"
    p.write_text(text)
    return p


def test_subset_time(tmp_path):
    # fw_time and waits other than tick(this) are outside the subset, named.
    src = _variant(tmp_path, "                sum = y;\n",
                   "                sum = y;\n                fw_time::delay(5ns);\n")
    r = elaborate([str(src)], top="acc_pkg::top")
    assert r.ok
    with pytest.raises(ElabError, match="FW-E-EMIT-RUN.*'fw_time::delay\\(5ns\\)' is not"):
        r.to_ir(lower_run=True)


def test_subset_step_written_field(tmp_path):
    # D1: run() reads only crossings, its locals and its own fields.
    src = _variant(tmp_path, "        bit [15:0] sum;\n", "        bit [15:0] sum, k;\n",
                   "                y = sum;\n", "                y = sum ^ k;\n",
                   "            if (inp.valid.read() && inp.ready.read())",
                   "            k = k + 1;\n            if (inp.valid.read() && inp.ready.read())")
    with pytest.raises(FromCoreError, match="FW-E-EMIT-RUN.*reads field 'k', which a step"):
        _emit(tmp_path, src=src)
    # and a field both write
    src = _variant(tmp_path, "            if (inp.valid.read() && inp.ready.read())",
                   "            sum = 0;\n            if (inp.valid.read() && inp.ready.read())")
    with pytest.raises(FromCoreError, match="field 'sum' is written by task code and by a step"):
        _emit(tmp_path, src=src)


def test_subset_waitless_while(tmp_path):
    src = _variant(tmp_path, "                sum = y;\n",
                   "                while (y > 7) y = y - 1;\n                sum = y;\n")
    with pytest.raises(FromCoreError, match="FW-E-EMIT-RUN.*a while loop that doesn't wait"):
        _emit(tmp_path, src=src)


# -- P5, P4: std API ports to pins; the reset's style and polarity ------------
def _emit_api(tmp_path, defs=(), run_optimize=True, **kw):
    r = elaborate([str(SRC / "acc_api_pkg.sv")], top="acc_api_pkg::top", defines=_defs(defs),
                  lower=True)
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir(lower_run=True)
    res = emit_sv(ctxt, top, tmp_path / "gen", top_module="acc_api_dut",
                  run_optimize=run_optimize, **kw)
    gen = tmp_path / "gen"
    return r, res, (gen / "acc_api.sv").read_text(), (gen / "acc_api_dut.sv").read_text()


def _sim_api(tmp_path, res, top, defs=(), args=()):
    spec = spec_dir()
    obj = tmp_path / f"obj_{top}"
    cmd = ["verilator", "--binary", "-Wno-fatal", "-Wno-lint", "-Wno-style",
           "--top-module", top, "-Mdir", str(obj), "-o", "V" + top,
           f"-I{RT}", f"-I{spec / 'bindings' / 'sv'}", f"-I{spec / 'std'}"] \
        + [f"+define+{k}={v}" for k, v in _defs(defs).items()] \
        + [str(RT / "fw_hdl_pkg.sv"), str(spec / "std" / "fw_hdl_std_pkg.sv"),
           str(RT / "fw_pin_bridge.sv"), str(SRC / "acc_api_pkg.sv")] \
        + res.filelist.read_text().split() + [str(SRC / "acc_api_bench.sv")]
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == 0, p.stdout[-3000:] + p.stderr[-3000:]
    p = subprocess.run([str(obj / ("V" + top))] + list(args), capture_output=True, text=True)
    return [l for l in p.stdout.splitlines() if l.startswith(("I ", "O ", "R ", "D "))]


def test_api_ports_are_pins(tmp_path):
    # Each unbound std port is three pins of the lowered module, the data
    # pin of the item's (packed struct) type; the top lifts them as
    # u_<port>_*. Nothing of the ports is left as an API endpoint.
    r, _, text, top = _emit_api(tmp_path)
    for decl in ("input logic req_valid", "output logic req_ready",
                 "input acc_api_dut_types_pkg::acc_req_t req_data",
                 "output logic rsp_valid", "input logic rsp_ready",
                 "output acc_api_dut_types_pkg::acc_rsp_t rsp_data"):
        assert decl in text, text[:2000]
    for p in ("u_req_valid", "u_req_ready", "u_req_data", "u_rsp_valid", "u_rsp_ready",
              "u_rsp_data"):
        assert p in top, top
    # the param read in run() folds: a specialization, noted
    assert any(d.id == "FW-I-EMIT-SPEC" and "params.k" in d.msg for d in r.ir_diags), \
        r.ir_diags


def test_run_engine_by_name(tmp_path):
    # X1.2: the engine that schedules run() is picked by name. as-written is
    # the default (same SV byte for byte); a local engine with options
    # lowers; a block engine (xls) or an unknown name is refused up front.
    _, _, dflt, _ = _emit_api(tmp_path / "d", run_optimize=False)
    _, _, aw, _ = _emit_api(tmp_path / "aw", run_optimize=False, run_engine="as-written")
    assert aw == dflt
    _, _, rnd, _ = _emit_api(tmp_path / "r", run_optimize=False, run_engine="random:1")
    assert "module acc_api" in rnd
    with pytest.raises(ValueError, match="no engine named 'nope'.*as-written"):
        _emit_api(tmp_path / "n", run_optimize=False, run_engine="nope")
    from zuspec.synth.proc import sched
    if sched.catalog().get("xls") == sched.BLOCK:
        with pytest.raises(ValueError, match="'xls' is a block engine"):
            _emit_api(tmp_path / "x", run_optimize=False, run_engine="xls")


def test_param_folds_to_a_constant(tmp_path):
    # k = 2 and k = 5 adds in one cycle, as written: the param decides the
    # netlist (one module per value), not a run-time input.
    _, _, t2, _ = _emit_api(tmp_path / "k2", ["ACC_K=2"])
    _, _, t5, _ = _emit_api(tmp_path / "k5", ["ACC_K=5"])
    assert "parameter" not in t2 and "k" not in {w.strip(",;()") for w in t2.split()}, t2
    run2 = t2[t2.index("// run\n"):t2.index("// run_xing")]
    run5 = t5[t5.index("// run\n"):t5.index("// run_xing")]
    assert run5.count(" + ") > run2.count(" + "), (run2, run5)


def test_reset_style_from_the_domain(tmp_path):
    # P4: a SYNC reset domain gives a synchronous reset, an ASYNC one an
    # asynchronous one, in the lowered block of the child that inherits it.
    _, _, sync, _ = _emit_api(tmp_path / "s")
    assert "always_ff @(posedge clk) begin" in sync and "posedge rst" not in sync, sync
    _, _, asyn, _ = _emit_api(tmp_path / "a", ["ACC_ASYNC"])
    assert "always_ff @(posedge clk or posedge rst) begin" in asyn, asyn
    # an active-low reset pin: the top's port is rst_n; the child's reset
    # port stays active high (domains.md "Emission": its sinks expect no
    # polarity), on the top's inverted net
    _, _, low, top = _emit_api(tmp_path / "l", ["ACC_RST_LOW"])
    assert "input logic rst_n" in top and ".rst(rst_inv)" in top, top
    assert "always_ff @(posedge clk) begin" in low and "if (rst) begin" in low, low


@needs_verilator
@pytest.mark.parametrize("defs,args", [
    ((), ()),
    ((), ("+full",)),
    (("ACC_TICK",), ()),
    (("ACC_TICK", "ACC_K=4"), ("+full",)),
    (("ACC_K=1",), ("+rst2",)),
    ((), ("+rstneg",)),
    (("ACC_ASYNC",), ("+rstneg",)),
    (("ACC_ASYNC", "ACC_TICK"), ("+rstneg", "+rst2")),
    (("ACC_RST_LOW",), ("+rstneg",)),
    (("ACC_RST_LOW", "ACC_ASYNC", "ACC_TICK"), ("+rst2",)),
], ids=["gaps", "full", "tick", "tick-k4-full", "k1-rst2", "sync-rstneg", "async-rstneg",
        "async-tick-rstneg-rst2", "low-rstneg", "low-async-tick-rst2"])
def test_api_edge_for_edge(tmp_path, defs, args):
    _, res, _, _ = _emit_api(tmp_path, defs)
    ref = _sim_api(tmp_path, res, "acc_api_class", defs, args)
    got = _sim_api(tmp_path, res, "acc_api_rtl", defs, args)
    assert ref[-1].startswith("R sent 24 got "), ref
    assert got == ref
    if "+rst2" not in args:
        assert ref[-1] == "R sent 24 got 24", ref
        # the sums: k adds of each byte, cleared on clr; n counts the items
        k = int(_defs(defs).get("ACC_K", 3))
        s, n, exp = 0, 0, []
        for l in got:
            if l.startswith("I "):
                _, _, clr, d = l.split()
                s = (0 if clr == "1" else s) + k * int(d)
                n += 1
                exp.append((s & 0xffff, n))
        outs = [(int(l.split()[2]), int(l.split()[3])) for l in got if l.startswith("O ")]
        assert outs == exp


@needs_verilator
@pytest.mark.parametrize("defs,args", [
    (("ACC_TAB", "ACC_TICK"), ()),
    (("ACC_TAB", "ACC_TICK", "ACC_K=4"), ("+full",)),
    (("ACC_TAB", "ACC_TICK"), ("+rst2",)),
    (("ACC_TAB",), ("+full",)),
], ids=["tick", "tick-k4-full", "tick-rst2", "one-cycle-full"])
def test_api_iterative_lowering(tmp_path, defs, args):
    # fw-des ppa-plan Q3: the iterative shape's lowering on the API
    # accumulator with fw_des's index forms (a table read at 3 - i through a
    # function, a test i == 0). The index's step is ahead of the tick, its
    # start ahead of the get, and the values of the index alone are
    # registers of their own; the get port has no queue and the put's item
    # is read from the registers that hold it. Edge for edge with the class
    # model. The shape is the lowering's own: the optimizer (on by default)
    # is off here, and may merge the index registers. Fixes 1a, 1b, 3a, 3c
    # are retired (off by default, fw-des G1): turned on here to test them.
    _, res, text, _ = _emit_api(tmp_path, defs, run_optimize=False,
                                run_q3_fix_on=("1a", "1b", "3a", "3c"), run_retime_iv=False)
    run = text[text.index("// run\n"):text.index("// run_xing")]
    assert "run_req_qd" not in text and "run_rsp_qd" not in text, text[:3000]
    if "ACC_TICK" in defs:
        assert "run_i_sh" in text, text[:3000]
        # no subtract left of TAB_T[3 - i] in the step block
        assert " - " not in run, run
    ref = _sim_api(tmp_path, res, "acc_api_class", defs, args)
    got = _sim_api(tmp_path, res, "acc_api_rtl", defs, args)
    assert ref[-1].startswith("R sent 24 got "), ref
    assert got == ref
    if "+rst2" not in args:
        k = int(_defs(defs).get("ACC_K", 3))
        s, n, exp = 0, 0, []
        for l in got:
            if l.startswith("I "):
                _, _, clr, d = l.split()
                s = 0 if clr == "1" else s
                for i in range(k):
                    s += int(d) + [1, 2, 3, 0][3 - i] + (i == 0)
                n += 1
                exp.append((s & 0xffff, n))
        outs = [(int(l.split()[2]), int(l.split()[3])) for l in got if l.startswith("O ")]
        assert outs == exp


def test_api_timing(tmp_path):
    # As fw_des's: the get shares its cycle with the code after it, the put
    # costs an edge, the next get's ready rises after it: 2 cycles an item.
    _, res, _, _ = _emit_api(tmp_path)
    got = _sim_api(tmp_path, res, "acc_api_rtl", (), ("+full",))
    cyc = [(l[0], int(l.split()[1])) for l in got if l[0] in "IO"]
    assert cyc[:4] == [("I", 6), ("O", 7), ("I", 8), ("O", 9)], cyc


def test_api_port_unbound_needs_a_lowering_top():
    # Without lower=True the unbound ports are FW-E-SOCK-UNBOUND, as before.
    r = elaborate([str(SRC / "acc_api_pkg.sv")], top="acc_api_pkg::top")
    assert not r.ok and any(d.id == "FW-E-SOCK-UNBOUND" for d in r.diags), r.diags


def test_api_port_bound_is_inlined(tmp_path):
    # A port bound to an export (here std's own pin endpoint) is a call into
    # another component's task (P6): the export's task is inlined into
    # run(), down to its crossings, which become std get/put pins of the
    # caller (`<port>__<crossing>`), with the callee's item type.
    src = tmp_path / "bound.sv"
    src.write_text("""`include "fw_hdl_macros.svh"
package bound_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;
    import acc_api_pkg::*;
    class btop extends fw_component;
        `fw_component_utils(btop)
        fw_clock_domain clk;
        fw_reset_domain rst;
        fw_mirror #(fw_rv_if #(acc_req_t)) req;
        fw_rv_get_ep #(acc_req_t) u_req;
        acc_api u;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            rst = fw_reset_domain::create("rst", this, fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_reset_domain::set(this, rst);
            req = fw_mirror #(fw_rv_if #(acc_req_t))::create("req", this);
            u_req = fw_rv_get_ep #(acc_req_t)::create("u_req", this);
            u = acc_api::create("u", this);
        endfunction
        virtual function void connect();
            u_req.pins.connect_up(req);
            u.req.connect(u_req.t);
        endfunction
    endclass
endpackage
""")
    r = elaborate([str(SRC / "acc_api_pkg.sv"), str(src)], top="bound_pkg::btop", lower=True)
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir(lower_run=True)
    emit_sv(ctxt, top, tmp_path / "gen")
    hdr = (tmp_path / "gen" / "acc_api.sv").read_text().split(");", 1)[0]
    for decl in ("input logic req__rsp_valid", "output logic req__rsp_ready",
                 "acc_req_t req__rsp_data"):
        assert decl in hdr, hdr
    assert "req_valid" not in hdr, hdr
    # the parent joins u's pins to u_req's crossing on nets: neither is a top port
    top_hdr = (tmp_path / "gen" / "btop.sv").read_text().split(");", 1)[0]
    assert "u_req__rsp_" not in top_hdr and "u_req_rsp_" not in top_hdr, top_hdr
