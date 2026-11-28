"""Lowering-only checks (fw-hdl docs/design/protocol-docs-rewrite.md step
9b.2; zuspec-synth ``check_lowering``), reported by ``to_ir()``, not by
elaboration:

- a lowered top whose default reset domain resolves to null is
  ``FW-E-DOM-NONE``, on the top (spec domains.md, "Lookup"): every lowered
  component has a reset domain, at least inherited;
- a target's API port may stay unbound at a lowering top when its run()
  is hand-off only (protocols.md, "Resolution"): lowering drops run(), the
  port's only user. Elaboration of a lowering top (``lower=True``) defers
  it; a run() that does more is ``FW-E-EMIT-RUN``; a component with no
  run() still gets ``FW-E-SOCK-UNBOUND`` from elaboration. Elaboration
  that is not lowering (simulation, a netlist) requires every port bound:
  ``FW-E-SOCK-UNBOUND`` for the hand-off target's port too."""
import pytest

from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.api import spec_dir
from fw.hdl.fe.sv.emit import emit_sv
from fw.hdl.fe.sv.rt import ElabError

_HEAD = '''`timescale 1ns/1ps
`include "fw_hdl_macros.svh"
package scenario;
    import fw_hdl_pkg::*;
    `include "test_proc.svh"
    interface class rd_if;
        pure virtual task rd(output bit [7:0] v);
    endclass
'''

# A target: run() reads through port p and hands the value to its step()
# through a crossing; step() writes it to the output o. RUN is run()'s
# extra code.
_TGT = '''
    class tgt extends fw_component implements fw_run_if, fw_step_if;
        `fw_component_utils(tgt)
        fw_port #(rd_if)        p;
        fw_to_sync #(bit [7:0]) q;
        fw_output #(bit [7:0])  o;
        int n;
        virtual function void build();
            p = fw_port #(rd_if)::create("p", this);
            q = fw_to_sync #(bit [7:0])::create("q", this);
            o = fw_output #(bit [7:0])::create("o", this);
        endfunction
        virtual task run();
            rd_if i = p.get_if();
            bit [7:0] v;
            forever begin
                i.rd(v);
                q.put(v);
                %s
            end
        endtask
        virtual function void step();
            bit [7:0] v;
            if (q.take(v))
                o.write(v);
        endfunction
    endclass
'''

_TOP = '''
    class top extends %s;
        `fw_component_utils(top)
        %s
        tgt t;
        virtual function void build();
            %s
            t = tgt::create("t", this);
        endfunction
    endclass
endpackage
'''

_RESET = ("test_proc_top", "", "super.build();")
_CLOCK_ONLY = ("fw_component", "fw_clock_domain clk;",
               'clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));\n'
               '            fw_clock_domain::set(this, clk);')


def _elab(tmp_path, top=_RESET, run_extra="", lower=True):
    src = tmp_path / "top.sv"
    src.write_text(_HEAD + _TGT % run_extra + _TOP % top)
    lib = spec_dir() / "conformance" / "_lib"
    return elaborate([str(src)], top="scenario::top", incdirs=[str(tmp_path), str(lib)],
                     lower=lower)


def _errors(diags):
    return sorted((d.id, d.path) for d in diags if d.severity == "error")


def test_handoff_port_unbound_not_lowering(tmp_path):
    """Elaborated for a netlist or simulation (no ``lower``), the
    hand-off target's unbound p is FW-E-SOCK-UNBOUND, as in rt-sv."""
    r = _elab(tmp_path, lower=False)
    assert not r.ok
    assert ("FW-E-SOCK-UNBOUND", "top.t.p") in _errors(r.diags), \
        "\n".join(map(str, r.diags))
    assert r.rt.deferred_unbound == []
    with pytest.raises(ElabError, match="FW-E-SOCK-UNBOUND"):
        r.to_ir()


def test_handoff_port_unbound(tmp_path):
    """The hand-off target's p unbound at a lowering top: elaboration
    and lowering are clean."""
    r = _elab(tmp_path)
    assert r.ok, "\n".join(map(str, r.diags))
    assert r.rt.deferred_unbound == ["top.t.p"]
    ctxt, top = r.to_ir()
    assert _errors(r.ir_diags) == []
    res = emit_sv(ctxt, top, tmp_path / "gen", top_module="ltop")
    assert "module ltop(" in (tmp_path / "gen" / "ltop.sv").read_text()


@pytest.mark.parametrize("extra", ["n = n + 1;", "n++;", "--n;", "n += v;"])
def test_run_not_handoff(tmp_path, extra):
    """run() writes component state (an assignment, an increment or
    decrement, a compound assignment): FW-E-EMIT-RUN when lowering."""
    r = _elab(tmp_path, run_extra=extra)
    assert r.ok, "\n".join(map(str, r.diags))
    with pytest.raises(ElabError, match="FW-E-EMIT-RUN"):
        r.to_ir()


def test_no_reset_domain(tmp_path):
    """A top with a clock and no reset domain elaborates (simulation keeps
    null legal) but does not lower: FW-E-DOM-NONE on the top."""
    r = _elab(tmp_path, top=_CLOCK_ONLY)
    assert r.ok, "\n".join(map(str, r.diags))
    with pytest.raises(ElabError, match="FW-E-DOM-NONE"):
        r.to_ir()
    assert _errors(r.ir_diags) == [("FW-E-DOM-NONE", "top")]
