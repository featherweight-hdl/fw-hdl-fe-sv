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


def _files(out):
    return [Path(f).name for f in (out / "files.f").read_text().split()]


def test_joined_in_top(tmp_path):
    """One module per file and no wrapper; only the outer channels are pins."""
    r = _emit(tmp_path / "o")
    assert r["files"] == _files(tmp_path / "o") == [
        "mini_types_pkg.sv", "src.sv", "mid.sv", "snk.sv", "mini.sv"]
    sv = (tmp_path / "o/mini.sv").read_text()
    assert sv.count("module mini") == 1 and "mini_pins" not in sv
    pins = [l.split()[-1].rstrip(",") for l in sv.split(");")[0].splitlines()[1:] if l.strip()]
    assert pins == ["clk", "rst", "s_i_valid", "s_i_ready", "s_i_data",
                    "k_o_valid", "k_o_ready", "k_o_data"]
    assert ".o_data(s_o_data)" in sv and ".i_data(s_o_data)" in sv


def test_bypass(tmp_path):
    r = _emit(tmp_path / "o", bypass=["m"])
    assert r["files"] == ["mini_types_pkg.sv", "src.sv", "snk.sv", "mini.sv"]
    assert "mid" not in (tmp_path / "o/mini.sv").read_text()


def test_bypass_refused(tmp_path):
    """neg.sv's mid changes the item: cutting it would change the results."""
    with pytest.raises(ValueError, match="cannot cut out 'm': 'mid' is not a pass-through"):
        _emit(tmp_path / "o", mid="neg", bypass=["m"])


def test_shared(tmp_path):
    """shared=all is the depths written by hand; an explicit depth wins."""
    def mods(name, **kw):
        _emit(tmp_path / name, **kw)
        return {f: (tmp_path / name / f).read_text() for f in _files(tmp_path / name)}
    hand = "src.o=2;mid.i=0;mid.o=2;snk.i=0"
    a = mods("a", shared=["all"])
    assert a == mods("b", run_port_depth=hand) != mods("c")
    assert mods("d", shared=["all"], run_port_depth="snk.i=1") == \
        mods("e", run_port_depth=hand[:-1] + "1")
    with pytest.raises(ValueError, match="not the consumer end"):
        _emit(tmp_path / "f", shared=["mid.o"])


def _emit_duo(out, **kw):
    from fw.hdl.fe.sv.modtop import emit_module_top
    srcs = [SV / f for f in ("rv_if.sv", "mini_types_pkg.sv", "eng.sv", "duo.sv", "top_duo.sv")]
    return emit_module_top(srcs, "mini", out, imports=["mini_types_pkg"], split={"x": ""}, **kw)


def test_split_engine_in_channels(tmp_path):
    """An engine split per stream keeps its channels: the part with the stream
    is joined, the other part's pins keep their unsplit names, and ``shared``
    takes the engine's own module name."""
    r = _emit_duo(tmp_path / "o")
    assert r["files"] == ["mini_types_pkg.sv", "src.sv", "duo_s0.sv", "duo_s1.sv", "snk.sv",
                          "mini.sv"]
    sv = (tmp_path / "o/mini.sv").read_text()
    head, body = sv.split(");", 1)
    pins = {l.split()[-1].rstrip(",") for l in head.splitlines()[1:] if l.strip()}
    assert pins == {"clk", "rst"} | {f"{p}_{r}" for p in ("s_i", "x_i1", "x_o1", "k_o")
                                     for r in ("valid", "ready", "data")}
    assert "x_s0_" not in sv and "x_s1_" not in sv
    for c in (".o_data(s_o_data)", ".i0_data(s_o_data)", ".o0_data(x_o0_data)",
              ".i_data(x_o0_data)", ".i1_data(x_i1_data)", ".o1_data(x_o1_data)"):
        assert body.count(c) == 1, c
    _emit_duo(tmp_path / "a", shared=["duo.i0"])
    _emit_duo(tmp_path / "b", run_port_depth="src.o=2;duo_s0.i0=0")
    for f in r["files"]:
        assert (tmp_path / "a" / f).read_text() == (tmp_path / "b" / f).read_text()
    assert (tmp_path / "a/duo_s0.sv").read_text() != (tmp_path / "o/duo_s0.sv").read_text()
