"""FW-E-TASK-SIGNAL (fw-hdl-spec processes.md, "Task code"; fw-hdl
docs/design/protocol-docs-rewrite.md steps 9.2 and 9.6): task code (run(),
what it calls, forked threads, an export's API task, an API function a
task calls through a port) that reads or writes a signal is an error at
elaboration, on the component whose code makes the access, naming the
signal and the task code. Task code that only hands off (task-sync
crossings, component fields, domain operations, API calls) is not. The
check is zuspec-synth's ``check_task_signal``, over the TASK blocks and
API implementations of zuspec-fe-sv's ProcMapper; it runs on designs with
no domains too."""
from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.api import spec_dir

_HEAD = '''`timescale 1ns/1ps
`include "fw_hdl_macros.svh"
package scenario;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;
    `include "test_proc.svh"
    interface class rd_if;
        pure virtual task rd(output bit [7:0] v);
    endclass
    interface class pk_if;
        pure virtual function bit [7:0] peek();
    endclass
'''

_TOP = '''
    class top extends %s;
        `fw_component_utils(top)
        %s
        virtual function void build();
            %s
            %s
        endfunction
        virtual function void connect();
            %s
        endfunction
    endclass
endpackage
'''


def _elab(tmp_path, body, decl, build, connect="", domains=True):
    src = tmp_path / "top.sv"
    if domains:
        top = _TOP % ("test_proc_top", decl, "super.build();", build, "super.connect();\n" + connect)
    else:
        top = _TOP % ("fw_component", decl, "", build, connect)
    src.write_text(_HEAD + body + top)
    lib = spec_dir() / "conformance" / "_lib"
    r = elaborate([str(src)], top="scenario::top", incdirs=[str(tmp_path), str(lib)])
    assert r.rt is not None, "\n".join(map(str, r.diags))
    others = [d for d in r.diags if d.severity == "error" and d.id != "FW-E-TASK-SIGNAL"]
    assert others == [], "\n".join(map(str, others))
    return [d for d in r.diags if d.id == "FW-E-TASK-SIGNAL"]


def test_run_writes_pin(tmp_path):
    """run() writes its output pin, in a forked thread too."""
    w = _elab(tmp_path, '''
    class drv extends fw_component implements fw_run_if;
        `fw_component_utils(drv)
        fw_output #(bit) a;
        fw_output #(bit) b;
        virtual function void build();
            a = fw_output #(bit)::create("a", this);
            b = fw_output #(bit)::create("b", this);
        endfunction
        virtual task run();
            fw_reset_domain::wait_reset_done(this);
            a.write(1'b1);
            fork
                b.write(1'b1);
            join_none
        endtask
    endclass
''', "drv d;", 'd = drv::create("d", this);')
    assert sorted((d.path, d.severity) for d in w) == [("top.d", "error")] * 2
    msgs = sorted(d.msg for d in w)
    assert msgs[0].startswith("task code (run()) writes signal 'a'"), msgs
    assert msgs[1].startswith("task code (run()) writes signal 'b'"), msgs


def test_export_task_reads_pin(tmp_path):
    """An export's API task, with no crossing, reads a pin: the task
    the old crossing-port check could not see."""
    w = _elab(tmp_path, '''
    class tgt extends fw_component implements rd_if;
        `fw_component_utils(tgt)
        fw_export #(rd_if) t;
        fw_input #(bit [7:0]) d;
        virtual function void build();
            t = fw_export #(rd_if)::create("t", this);
            d = fw_input #(bit [7:0])::create("d", this);
        endfunction
        virtual task rd(output bit [7:0] v);
            fw_clock_domain::tick(this);
            v = d.read();
        endtask
    endclass
''', "tgt g;", 'g = tgt::create("g", this);', "g.d.tie(8'h5a);")
    assert [(d.path, d.severity) for d in w] == [("top.g", "error")]
    assert w[0].msg.startswith("task code (rd()) reads signal 'd'"), w[0].msg


def test_handoff_only(tmp_path):
    """run() and an API task that use only crossings, a component field
    and domain operations: no error."""
    w = _elab(tmp_path, '''
    class xc extends fw_component implements fw_step_if, rd_if;
        `fw_component_utils(xc)
        fw_export #(rd_if) t;
        fw_to_sync #(bit [7:0])   reqs;
        fw_from_sync #(bit [7:0]) rsps;
        int n;
        virtual function void build();
            t    = fw_export #(rd_if)::create("t", this);
            reqs = fw_to_sync #(bit [7:0])::create("reqs", this);
            rsps = fw_from_sync #(bit [7:0])::create("rsps", this);
        endfunction
        virtual function void step();
            bit [7:0] v;
            if (rsps.ready() && reqs.take(v))
                void'(rsps.give(v + 8'd1));
        endfunction
        virtual task rd(output bit [7:0] v);
            reqs.put(8'd1);
            rsps.get(v);
            n++;
        endtask
    endclass
    class drv extends fw_component implements fw_run_if;
        `fw_component_utils(drv)
        fw_port #(rd_if) p;
        int last;
        virtual function void build();
            p = fw_port #(rd_if)::create("p", this);
        endfunction
        virtual task run();
            rd_if i = p.get_if();
            bit [7:0] v;
            fw_reset_domain::wait_reset_done(this);
            i.rd(v);
            last = v;
        endtask
    endclass
''', "xc x; drv d;", 'x = xc::create("x", this); d = drv::create("d", this);',
       "d.p.connect(x.t);")
    assert w == []


def test_no_domains(tmp_path):
    """A design with no domain kinds (no clock or reset objects): checked
    all the same (9.2 ran the check only in the domain passes)."""
    w = _elab(tmp_path, '''
    class drv extends fw_component implements fw_run_if;
        `fw_component_utils(drv)
        fw_output #(bit) a;
        virtual function void build();
            a = fw_output #(bit)::create("a", this);
        endfunction
        virtual task run();
            a.write(1'b1);
        endtask
    endclass
''', "drv d;", 'd = drv::create("d", this);', domains=False)
    assert [(d.path, d.severity) for d in w] == [("top.d", "error")]


_PK_TGT = '''
    class tgt extends fw_component implements pk_if;
        `fw_component_utils(tgt)
        fw_export #(pk_if) t;
        fw_input #(bit [7:0]) d;
        virtual function void build();
            t = fw_export #(pk_if)::create("t", this);
            d = fw_input #(bit [7:0])::create("d", this);
        endfunction
        virtual function bit [7:0] peek();
            return d.read();
        endfunction
    endclass
'''

_PK_DRV = '''
    class drv extends fw_component implements fw_run_if;
        `fw_component_utils(drv)
        fw_port #(pk_if) p;
        int last;
        virtual function void build();
            p = fw_port #(pk_if)::create("p", this);
        endfunction
        virtual task run();
            pk_if i = p.get_if();
            fw_reset_domain::wait_reset_done(this);
            %s
        endtask
    endclass
'''


def test_api_function_from_task(tmp_path):
    """An API implemented as a function reads a pin; called from run()
    through a port it runs on run()'s thread, so it is task code: the error
    is on the function's component, naming the caller and the port. The
    caller itself touches no signal."""
    w = _elab(tmp_path, _PK_TGT + _PK_DRV % "last = i.peek();", "tgt g; drv d;",
              'g = tgt::create("g", this); d = drv::create("d", this);',
              "g.d.tie(8'h5a); d.p.connect(g.t);")
    assert [(d.path, d.severity) for d in w] == [("top.g", "error")]
    assert w[0].msg.startswith("task code (peek(), called from top.d run() through p) "
                               "reads signal 'd'"), w[0].msg


def test_api_function_not_from_task(tmp_path):
    """The same function, never called from task code: no error."""
    w = _elab(tmp_path, _PK_TGT + _PK_DRV % "last = 1;", "tgt g; drv d;",
              'g = tgt::create("g", this); d = drv::create("d", this);',
              "g.d.tie(8'h5a); d.p.connect(g.t);")
    assert w == []


_EXPLORE = '''
`include "fw_hdl_macros.svh"
package p;
    import fw_hdl_pkg::*;
    class bad extends fw_component implements fw_run_if;
        `fw_component_utils(bad)
        fw_output #(bit) o;
        virtual function void build();
            o = fw_output #(bit)::create("o", this);
        endfunction
        virtual task run(); o.write(1'b1); endtask
    endclass
    class good extends fw_component;
        `fw_component_utils(good)
        fw_output #(bit) o;
        virtual function void build();
            o = fw_output #(bit)::create("o", this);
        endfunction
    endclass
    class opt extends fw_component;
        typedef struct { bit has; } params_t;
        static function params_t mk_params(bit has = 0);
            params_t p; p.has = has; return p;
        endfunction
        `fw_component_params
        `fw_component_utils(opt)
        fw_component x;
        virtual function void build();
            if (params.has) x = bad::create("x", this);
            else x = good::create("x", this);
        endfunction
    endclass
    class top extends fw_component;
        `fw_component_utils(top)
        opt o;
        virtual function void build();
            o = opt::create("o", this);
        endfunction
    endclass
endpackage
'''


def test_explored_arm(tmp_path):
    """Task code in the arm of a branch on parameters that this design does
    not take: parameterized emission explores the arm (explore()) and
    reports it (9.2 skipped explore() runs); elaboration, which runs only
    the taken arm, does not."""
    import pytest
    from fw.hdl.fe.sv.elab import ElabError
    src = tmp_path / "p.sv"
    src.write_text(_EXPLORE)
    r = elaborate([str(src)], top="p::top")
    assert r.ok, "\n".join(map(str, r.diags))
    with pytest.raises(ElabError, match="FW-E-TASK-SIGNAL"):
        r.to_ir()
    (d,) = [d for d in r.ir_diags if d.id == "FW-E-TASK-SIGNAL"]
    assert d.path == "top.o.x" and "writes signal 'o'" in d.msg
