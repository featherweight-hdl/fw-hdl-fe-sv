"""EmitSV ``block_engines`` (fw-des synthesis-algorithms-plan X1.3e): a
block engine (XLS) builds a per-cycle component, and the emitted module of
the same name becomes a wrapper around the built one."""
import re
from pathlib import Path

import pytest

from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.emit import emit_sv
from zuspec.synth.proc import sched

SRC = Path(__file__).parent / "sv" / "block_engine"

pytestmark = pytest.mark.skipif(sched.catalog().get("xls") != sched.BLOCK,
                                reason="no xls block engine (zuspec-be-xls)")


def _emit(tmp_path, **kw):
    r = elaborate([str(SRC / "bacc_pkg.sv")], top="bacc_pkg::top")
    assert r.ok, "\n".join(map(str, r.diags))
    ctxt, top = r.to_ir()
    return emit_sv(ctxt, top, tmp_path / "gen", top_module="bacc_top", **kw)


def test_block_built_by_xls_is_wrapped(tmp_path):
    from zuspec.be.xls.testing.xlstools import find_tool
    if find_tool("codegen_main") is None:
        pytest.skip("XLS tools not found")
    res = _emit(tmp_path, block_engines={"bacc": "xls"})
    gen = tmp_path / "gen"
    wrap = (gen / "bacc.sv").read_text()
    # same ports as emitted, one instance of the XLS module, reset tied off
    assert re.search(r"output logic \[7:0\] y", wrap), wrap
    assert "bacc_xls u_bacc_xls (.*, .rst(1'b0));" in wrap, wrap
    built = gen / "bacc_xls" / "bacc_xls.sv"
    assert "module bacc_xls" in built.read_text()
    # the built module is compiled before its wrapper
    assert res.files.index(built) < res.files.index(gen / "bacc.sv")


def test_block_engines_refuses_bad_names(tmp_path):
    with pytest.raises(ValueError, match="no component named 'nope'"):
        _emit(tmp_path, block_engines={"nope": "xls"})
    with pytest.raises(ValueError, match="not a block engine"):
        _emit(tmp_path / "l", block_engines={"bacc": "as-written"})
