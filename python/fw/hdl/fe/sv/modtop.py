"""Emit a G-form or P-form module top as one scored RTL config.

Stable entry points (fw-hdl gpform tracks A and B both use them; keep the
signatures): :func:`channel_joins`, :func:`write_join`, :func:`emit_module_top`,
and the CLI ``python -m fw.hdl.fe.sv.modtop``.

A module top (fw-verilog-axi ``arch/axi_dma/mod/{glib,spec}/src/<top>.sv``)
is a module of ``rv_if`` nets and engine instances (:mod:`.pform`).
:func:`emit_module_top` writes its fw-hdl class package (:func:`.pform.gen_pkg`),
elaborates and lowers it (``to_ir(lower_run=True, pform_top=)``) and emits it
as ``<top>_pins``: every engine port not on a library slot channel is a pin
triple ``<inst>_<port>_{valid,ready,data}``. An ``rv_if`` net that joins two
engine ports directly (G-form's internal channels: ``cmd_a``, ``cmd_d``,
``ent_e``, ``ent_s``) is then wired pin to pin in a generated wrapper
``<top>`` (:func:`write_join`): producer valid/data to consumer, consumer
ready to producer. Each engine port buffers at depth 1 (from_core's FIFO
form), as glib's ``rv_if`` does, so the join matches glib cycle for cycle.
The wrapper keeps the spec pinout. Both modules go in ``<top>.sv`` (wrapper
first: benches take files by module name).
"""
import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

import pyslang

from .pform import _SK, _ifports, _net, children, gen_pkg, split_pin_names, top_instance

Join = Tuple[str, str, str]     # (net, producer "<inst>_<port>", consumer "<inst>_<port>")


def channel_joins(top_inst) -> List[Join]:
    """``rv_if`` nets of a module top that connect exactly one engine
    producer port (modport ``prod``) to one engine consumer port (``cons``)
    and nothing else (no slot channel, no other instance port). Sorted by net."""
    eng, chan = children(top_inst)
    ends: Dict[str, List[Tuple[str, str]]] = {}
    for name, inst in list(eng.items()) + list(chan.items()):
        for p in _ifports(inst):
            ends.setdefault(_net(inst, p), []).append(
                (f"{name}_{p.name}", p.modport if name in eng else "chan"))
    out = []
    for net, e in sorted(ends.items()):
        prod = [x for x, m in e if m == "prod"]
        cons = [x for x, m in e if m == "cons"]
        if len(e) == 2 and len(prod) == 1 and len(cons) == 1:
            out.append((net, prod[0], cons[0]))
    return out


_PORT = re.compile(r"^\s*(input|output)\s+(.*?)\s*(\w+)\s*,?\s*$", re.M)


def _pins(pins_sv: str) -> Dict[str, Tuple[str, str]]:
    """Port name -> (direction, type text) of the first module header in an
    emitted file (emit's one-port-per-line ANSI header)."""
    return {n: (d, t) for d, t, n in _PORT.findall(pins_sv.split(");")[0])}


def bypass_joins(joins: Sequence[Join], bypass: Sequence[str]) -> Tuple[List[Join], List[Tuple[str, str]]]:
    """Joins with each instance in ``bypass`` (a pass-through stage between two
    joins: ``net1: p -> <b>_<x>`` and ``net2: <b>_<y> -> q``) cut out: one
    join ``net1: p -> q``. Returns (joins, [(b_x, b_y), ...]) (batch 10.1a)."""
    out, cut = list(joins), []
    for b in bypass:
        ins = [j for j in out if j[2].startswith(f"{b}_")]
        outs = [j for j in out if j[1].startswith(f"{b}_")]
        if len(ins) != 1 or len(outs) != 1:
            raise ValueError(f"bypass {b}: want one joined input and one joined output, "
                             f"got {[j[0] for j in ins]} / {[j[0] for j in outs]}")
        (n1, p, bx), (_, by, q) = ins[0], outs[0]
        out = [j for j in out if j not in (ins[0], outs[0])] + [(n1, p, q)]
        cut.append((bx, by))
    return sorted(out), cut


def join_ports(top_inst) -> Dict[str, str]:
    """Engine port ``<inst>_<port>`` -> ``<module>.<port>`` (the
    RunLowerOptions.port_depth key) of a module top."""
    eng, _ = children(top_inst)
    return {f"{n}_{p.name}": f"{i.definition.name}.{p.name}"
            for n, i in eng.items() for p in _ifports(i)}


def shared_depths(joins: Sequence[Join], ports: Dict[str, str],
                  shared: Sequence[str]) -> str:
    """port_depth entries giving each joined channel picked by ``shared`` one
    2-entry buffer (fw-hdl-model's RV_SHARED=1 RV_BUF=2): depth 2 on the
    producer's put port (room = not full, registered), depth 0 on the
    consumer's get port (has/item = the producer's valid/data, ready = the
    pop). One item per clock, 1 cycle load-to-has. ``shared``: consumer ends
    as ``<module>.<port>``, or ``all``. ``joins``: after any bypass (batch 12.1)."""
    want = set(shared)
    out, seen = [], set()
    for _, p, q in joins:
        if "all" in want or ports[q] in want:
            out += [f"{ports[p]}=2", f"{ports[q]}=0"]
            seen.add(ports[q])
    bad = sorted(want - seen - {"all"})
    if bad:
        raise ValueError(f"shared {bad}: not the consumer end of a joined channel "
                         f"(have {sorted(ports[q] for _, _, q in joins)})")
    return ";".join(out)


def write_join(top: str, joins: Sequence[Join], pins_sv: str,
               bypass: Sequence[str] = ()) -> str:
    """SV of module ``top`` wrapping ``<top>_pins`` (header text ``pins_sv``):
    each join's pin triples become one internal net; other pins pass through.
    ``bypass``: instances cut out of their channel (:func:`bypass_joins`);
    their inputs are tied off (valid/ready 0) and outputs left open, so
    synthesis removes them."""
    ports = _pins(pins_sv)
    wires, conn = [], {}
    joins, cut = bypass_joins(joins, bypass)
    for bx, by in cut:
        conn.update({f"{bx}_valid": "1'b0", f"{bx}_data": "'0", f"{by}_ready": "1'b0",
                     f"{bx}_ready": "", f"{by}_valid": "", f"{by}_data": ""})
    for net, p, q in joins:
        for r in ("valid", "data", "ready"):
            if f"{p}_{r}" not in ports or f"{q}_{r}" not in ports:
                raise ValueError(f"join {net}: pin {p}_{r} or {q}_{r} not on {top}_pins")
            wires.append(f"  {ports[f'{p}_{r}'][1]} {net}_{r};")
            conn[f"{p}_{r}"] = conn[f"{q}_{r}"] = f"{net}_{r}"
    outer = [n for n in ports if n not in conn]
    hdr = ",\n".join(f"  {ports[n][0]} {ports[n][1]} {n}" for n in outer)
    inst = ",\n".join(f"    .{n}({conn.get(n, n)})" for n in ports)
    return (f"module {top}(\n{hdr}\n);\n\n" + "\n".join(wires)
            + f"\n\n  {top}_pins u (\n{inst}\n  );\nendmodule\n")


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
    ``out_dir``: ``<top>.sv`` (join wrapper + ``<top>_pins``), the engines'
    modules, the types package (``types_package``, default
    ``<top>_types_pkg``) and ``files.f`` (types package, modules, ``<top>.sv``).
    ``imports``: packages the item types come from. ``emit_kw`` goes to
    :func:`.emit.emit_sv`. ``bypass``: pass-through instances cut out of
    their channels in the wrapper (:func:`write_join`; default none).
    ``shared``: joined channels (consumer ``<module>.<port>``, or ``all``)
    given one shared 2-entry buffer (:func:`shared_depths`); an explicit
    ``run_port_depth`` entry for the same port wins. ``run_precompute`` /
    ``run_compl``: G-form retiming moves (zuspec-synth
    ``LowerOptions.precompute`` / ``.complement``, ``"comp.action,.."``),
    applied when the engines are mapped. ``split``: engine instance ->
    stream spec (``""`` = automatic): the engine is emitted as one engine
    per independent stream (zuspec-synth ``passes.split``, batch 19.1a);
    the top's pins keep their unsplit names. Returns ``{"joins": [...], "files": [...]}``."""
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
    if shared:
        sd = shared_depths(bypass_joins(joins, bypass)[0], join_ports(ti), shared)
        emit_kw["run_port_depth"] = ";".join(x for x in (sd, emit_kw.get("run_port_depth")) if x)
    pkg =work / f"{top}_pf_pkg.sv"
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
    tp = types_package or f"{top}_types_pkg"
    res = emit_sv(ctxt, itop, out_dir, top_module=f"{top}_pins", types_package=tp, **emit_kw)
    pins = out_dir / f"{top}_pins.sv"
    pins_sv = pins.read_text()
    if split:
        # split parts' pins <inst>_s<i>_<port>_* -> the unsplit <inst>_<port>_*
        ren = split_pin_names(ti, split)
        if ren:
            pat = re.compile(r"\b(" + "|".join(map(re.escape, sorted(ren, key=len, reverse=True)))
                             + r")_(valid|ready|data)\b")
            pins_sv = pat.sub(lambda m: f"{ren[m.group(1)]}_{m.group(2)}", pins_sv)
    (out_dir / f"{top}.sv").write_text(write_join(top, joins, pins_sv, bypass) + "\n" + pins_sv)
    pins.unlink()
    mods = [Path(f).name for f in res.files if Path(f).name not in (pins.name, f"{tp}.sv")]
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
