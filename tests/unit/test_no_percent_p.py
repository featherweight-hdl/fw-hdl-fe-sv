"""No ``%p`` in the SV that runs (fw-hdl-spec semantics/netlist.md, "Type
text at run time is informative"): Verilator can crash on it, and its text
is the simulator's own. Checked in rt-sv, the spec's bindings and std, and
the generators' output (the golden packages)."""
import re
from pathlib import Path

import pytest

from fw.hdl.fe.sv.api import spec_dir

HERE = Path(__file__).resolve().parent


def _code(text: str) -> str:
    """``text`` without ``//`` comments (a ``//`` inside a string is rare
    enough in these sources to ignore)."""
    return "\n".join(re.sub(r"//.*", "", ln) for ln in text.splitlines())


def _files():
    try:
        spec = spec_dir()
    except Exception:
        return []
    pkgs = spec.parent
    roots = [pkgs / "fw-hdl-rt-sv" / "sv", spec / "bindings" / "sv", spec / "std",
             HERE / "gen" / "golden"]
    out = []
    for r in roots:
        if r.is_dir():
            out += sorted(p for p in r.rglob("*") if p.suffix in (".sv", ".svh"))
    return out


@pytest.mark.parametrize("f", _files(), ids=lambda p: f"{p.parent.name}/{p.name}")
def test_no_percent_p(f: Path):
    code = _code(f.read_text())
    hits = [i + 1 for i, ln in enumerate(code.splitlines()) if "%p" in ln]
    assert not hits, f"%p in {f} at lines {hits}"
