"""Engine-to-engine channels of a module top (``fw.hdl.fe.sv.modtop``) on a
small self-contained design, ``sv/modtop_mini``: ``src s -> mid m -> snk k``.
``pass.sv``'s ``mid`` passes items on; ``neg.sv``'s inverts them."""
from pathlib import Path

import pytest

SV = Path(__file__).parent / "sv" / "modtop_mini"


def _srcs(mid):
    return [SV / f for f in ("rv_if.sv", "mini_types_pkg.sv", "eng.sv", f"{mid}.sv", "top.sv")]


def _emit(out, mid="pass", **kw):
    from fw.hdl.fe.sv.modtop import emit_module_top
    return emit_module_top(_srcs(mid), "mini", out, imports=["mini_types_pkg"], **kw)


def test_channels_in_ir(tmp_path, monkeypatch):
    """The top component states each channel, producer to consumer; a net
    tied to the top's pins is not one."""
    from fw.hdl.fe.sv import emit
    seen = []
    real = emit.emit_sv

    def spy(ctxt, top, *a, **k):
        seen.extend((c.kind, list(c.src), list(c.dst)) for c in ctxt.type_m[top].api_connections)
        return real(ctxt, top, *a, **k)
    monkeypatch.setattr(emit, "emit_sv", spy)
    r = _emit(tmp_path / "o")
    assert seen == [("channel", ["s", "o"], ["m", "i"]), ("channel", ["m", "o"], ["k", "i"])]
    assert r["joins"] == [("b", "s_o", "m_i"), ("c", "m_o", "k_i")]
