"""Emit a G-form or P-form module top as one scored RTL config.

Stable entry points (fw-hdl gpform tracks A and B both use them; keep the
signatures): :func:`channel_joins`, :func:`emit_module_top`, and the
CLI ``python -m fw.hdl.fe.sv.modtop``.

A module top (fw-verilog-axi ``arch/axi_dma/mod/{glib,spec}/src/<top>.sv``)
is a module of ``rv_if`` nets and engine instances (:mod:`.pform`).
:func:`emit_module_top` writes its fw-hdl class package (:func:`.pform.gen_pkg`),
elaborates and lowers it (``to_ir(lower_run=True, pform_top=)``) and emits it
as ``<top>``: every engine port not on a library slot channel is a pin
triple ``<inst>_<port>_{valid,ready,data}``. An ``rv_if`` net that joins two
engine ports directly (G-form's internal channels: ``cmd_a``, ``cmd_d``,
``ent_e``, ``ent_s``) is a ``channel`` connection of the IR's top
(:func:`.pform.record_channels`), and zuspec-synth joins the two ports' pins
on nets inside ``<top>`` (``passes.sync_xing_lower``), named after the producer
end. Each engine port buffers at depth 1 (from_core's FIFO form), as glib's
``rv_if`` does, so the join matches glib cycle for cycle. Cutting a stage out
and sharing a buffer are zuspec-synth's too (``passes.channels``).
"""
import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pyslang

from .pform import _split_engines, engine_channels, gen_pkg, split_pin_names, top_instance

Join = Tuple[str, str, str]     # (net, producer "<inst>_<port>", consumer "<inst>_<port>")


def channel_joins(top_inst) -> List[Join]:
    """``rv_if`` nets of a module top that connect exactly one engine
    producer port (modport ``prod``) to one engine consumer port (``cons``)
    and nothing else (no slot channel, no other instance port). Sorted by net."""
    return [(net, "_".join(p), "_".join(q)) for net, p, q in engine_channels(top_inst)]


def _shared_names(top_inst, split, shared: Sequence[str]) -> List[str]:
    """``shared`` with ``<module>.<port>`` of a split engine as the part's
    ``<module>_s<i>.<port>``."""
    _, _, parts = _split_engines(top_inst, split)
    alias = {f"{pt.inst.definition.name}.{p}": f"{pt.cls}.{p}"
             for pt in parts.values() for p in pt.ports}
    return [alias.get(s, s) for s in shared]


def emit_module_top(sources: Sequence[str], top: str, out_dir, *,
                    defines: Optional[Dict[str, str]] = None,
                    imports: Sequence[str] = (),
                    types_package: Optional[str] = None,
                    work_dir=None, bypass: Sequence[str] = (),
                    shared: Sequence[str] = (), run_precompute: str = "",
                    run_compl: str = "", split: Optional[Dict[str, str]] = None,
                    **emit_kw) -> dict:
    """Emit module top ``top`` (G- or P-form) from ``sources`` (rv_if,
    item-type packages, the engines and the top; in compile order) into
    ``out_dir``: ``<top>.sv``, the engines'
    modules, the types package (``types_package``, default
    ``<top>_types_pkg``) and ``files.f`` (types package, modules, ``<top>.sv``).
    ``imports``: packages the item types come from. ``emit_kw`` goes to
    :func:`.emit.emit_sv`. ``bypass``: pass-through instances cut out of
    their channels (zuspec-synth ``passes.channels.cut_pass_through``: an
    instance that is not a pure pass-through is refused with a ``ValueError``
    that says why; default none).
    ``shared``: joined channels (consumer ``<module>.<port>``, or ``all``)
    given one shared 2-entry buffer (``passes.channels.share_channels``); an explicit
    ``run_port_depth`` entry for the same port wins. ``run_precompute`` /
    ``run_compl``: G-form retiming moves (zuspec-synth
    ``LowerOptions.precompute`` / ``.complement``, ``"comp.action,.."``),
    applied when the engines are mapped. ``split``: engine instance ->
    stream spec (``""`` = automatic): the engine is emitted as one engine
    per independent stream (zuspec-synth ``passes.split``, batch 19.1a);
    the top's pins keep their unsplit names. Returns ``{"joins": [...], "files": [...]}``;
    ``joins`` are the source's channels, before any bypass."""
    from . import elaborate
    from .emit import emit_sv
    defines = dict(defines or {})
    out_dir = Path(out_dir)
    work = Path(work_dir) if work_dir else out_dir.parent / f"{out_dir.name}.work"
    work.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    head = "".join(f"`define {k} {v}\n" for k, v in defines.items())
    c = pyslang.ast.Compilation()
    for f in sources:     # each tree is preprocessed alone: the defines go in each
        c.addSyntaxTree(pyslang.syntax.SyntaxTree.fromText(head + Path(f).read_text(), str(f)))
    errs = [str(x) for x in c.getAllDiagnostics() if x.isError()]
    if errs:
        raise RuntimeError(f"{top}: slang errors {errs[:3]}")
    ti = top_instance(c, top)
    joins = channel_joins(ti)
    pkg = work / f"{top}_pf_pkg.sv"
    pkg.write_text(gen_pkg(ti, f"{top}_pf_pkg", list(imports), split))
    r = elaborate([str(f) for f in sources] + [str(pkg)], top=f"{top}_pf_pkg::top",
                  defines=defines, lower=True)
    if not r.ok:
        raise RuntimeError(f"{top}: elaborate: {r.diags[:5]}")
    lopts = None
    if run_precompute or run_compl:
        from zuspec.synth.proc.lower import LowerOptions
        # 17b (zuspec-synth passes.beatlen) is a map-time move: it runs before precompute
        lopts = LowerOptions(precompute=run_precompute, complement=run_compl,
                             beat_len="17b" in (emit_kw.get("run_q3_fix_on") or ()))
    ctxt, itop = r.to_ir(lower_run=True, pform_top=top, lower_opts=lopts, pform_split=split)
    from zuspec.synth.passes.channels import cut_pass_through, share_channels
    cut_pass_through(ctxt, itop, bypass)
    if shared:
        sd = share_channels(ctxt, itop, _shared_names(ti, split, shared))
        emit_kw["run_port_depth"] = ";".join(x for x in (sd, emit_kw.get("run_port_depth")) if x)
    tp = types_package or f"{top}_types_pkg"
    res = emit_sv(ctxt, itop, out_dir, top_module=top, types_package=tp, **emit_kw)
    top_sv = out_dir / f"{top}.sv"
    if split:
        # split parts' pins <inst>_s<i>_<port>_* -> the unsplit <inst>_<port>_*
        ren = split_pin_names(ti, split)
        if ren:
            pat = re.compile(r"\b(" + "|".join(map(re.escape, sorted(ren, key=len, reverse=True)))
                             + r")_(valid|ready|data)\b")
            top_sv.write_text(pat.sub(lambda m: f"{ren[m.group(1)]}_{m.group(2)}",
                                      top_sv.read_text()))
    mods = [Path(f).name for f in res.files if Path(f).name not in (top_sv.name, f"{tp}.sv")]
    order = ([f"{tp}.sv"] if (out_dir / f"{tp}.sv").exists() else []) + mods + [f"{top}.sv"]
    (out_dir / "files.f").write_text("".join(f"{(out_dir / m).resolve()}\n" for m in order))
    return {"joins": joins, "files": order}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m fw.hdl.fe.sv.modtop",
                                 description="Emit a G/P-form module top (rv_if engines) as RTL, "
                                             "joining engine-to-engine channels.")
    ap.add_argument("sources", nargs="+", help="SV sources in compile order (rv_if, types, engines, top)")
    ap.add_argument("--top", required=True)
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("-D", dest="defines", action="append", default=[], help="NAME=VALUE")
    ap.add_argument("--import", dest="imports", action="append", default=[],
                    help="package the item types come from")
    ap.add_argument("--types-package")
    ap.add_argument("--split", action="append", default=[],
                    help="<inst>[:<spec>]: emit engine <inst> as one engine per stream")
    ap.add_argument("--depth", action="append", default=[],
                    help="<module>.<port>=<n>[;..]: run-port buffering depths (run_port_depth)")
    a = ap.parse_args(argv)
    defs = dict((d.split("=", 1) + ["1"])[:2] for d in a.defines)
    r = emit_module_top(a.sources, a.top, a.out, defines=defs, imports=a.imports,
                        types_package=a.types_package,
                        split=dict((s.split(":", 1) + [""])[:2] for s in a.split),
                        **({"run_port_depth": ";".join(a.depth)} if a.depth else {}))
    print("joins", [j[0] for j in r["joins"]])
    print("files", r["files"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
