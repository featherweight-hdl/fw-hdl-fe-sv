"""Verilog from fe-sv's IR: the Zuspec task-sync crossing lowering and
structural flattening passes, then zuspec-be-sv (core-layer1.md §6.1,
§6.5)."""
from __future__ import annotations

import dataclasses as dc
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import zuspec.ir.core as ir
from zuspec.be.sv import SVGenerator
from zuspec.be.sv.structural import sv_module_name, write_filelist
from zuspec.ir.core.xf import TypeParamWidthReport, lower_type_params_to_widths
from zuspec.synth.passes.struct_flatten import flatten_structure
from zuspec.synth.passes.sync_xing_lower import lower_sync_xings


@dc.dataclass
class EmitResult:
    files: List[Path]           # the generated Verilog
    filelist: Path              # extern RTL first, then the types package, then the
                                # generated modules, children first
    top_module: str
    width_params: Optional[TypeParamWidthReport] = None  # with width_params=True
    bridge: Optional[Path] = None   # emit_xtor: the bridge package (class code, not in
                                    # the filelist; compile it after the API's package),
                                    # or, for cocotb, the bridge's Python module
    api_modules: List[Path] = dc.field(default_factory=list)  # cocotb: the APIs' modules


def emit_sv(ctxt: ir.Context, top: str, out_dir, *, extern_files: Sequence[str] = (),
            top_module: Optional[str] = None, filelist: str = "files.f",
            width_params: bool = False,
            rename: Optional[Dict[str, str]] = None,
            types_package: Optional[str] = None) -> EmitResult:
    """Flatten ``ctxt`` in place and write one ``.sv`` per generated module
    into ``out_dir``, plus ``<top>_types_pkg.sv`` when ports use packed
    structs or enums the RTL does not declare, plus a filelist.
    ``top_module`` renames the top. ``width_params`` first runs Zuspec's
    :class:`~zuspec.ir.core.xf.TypeParamWidthPass`, so packed type
    parameters become int width parameters (``parameter int T_W``) for
    tools without ``parameter type`` (yosys ``read -formal``); the ones it
    keeps are in ``EmitResult.width_params.kept``. ``rename`` renames
    other component types (IR type name -> module name).
    ``types_package`` names the types package (default
    ``<top>_types_pkg``). Legal SV lets a
    module share a class's name, but Verilator 5.055 fails (internal
    error) when both are parameterized and specialized alike, as in a
    mixed bench that runs a class beside its own lowered module; such a
    bench renames the module (reproducer in fw-hdl's
    docs/design/probes/xing-lowering)."""
    return _emit(ctxt, top, out_dir, extern_files, top_module, filelist, width_params,
                 rename, types_package)[0]


def _emit(ctxt, top, out_dir, extern_files, top_module, filelist, width_params, rename,
          types_package, extra=None):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old, new in (rename or {}).items():
        _rename(ctxt, old, new)
    if top_module and top_module != top:
        _rename(ctxt, top, top_module)
        top = top_module
    wp = lower_type_params_to_widths(ctxt) if width_params else None
    lower_sync_xings(ctxt)
    flatten_structure(ctxt, top=top)
    # The packed structs and enums the ports use: one package, named after
    # the top (§6.5).
    pkg = types_package or f"{sv_module_name(top)}_types_pkg"
    gen = SVGenerator(out, types_package=pkg)
    files = [Path(f) for f in gen.generate(ctxt)]
    if extra is not None:
        files += extra(gen)
    fl = write_filelist(out / filelist, files, [str(Path(f).resolve()) for f in extern_files], ctxt)
    return EmitResult(files, fl, top, wp), gen


def emit_xtor(ctxt: ir.Context, top: str, xtor: str, out_dir, *,
              name: Optional[str] = None, bridge: Optional[str] = None,
              flavor: str = "fw-hdl", cocotb_wait: str = "event",
              extern_files: Sequence[str] = (),
              filelist: str = "files.f") -> EmitResult:
    """A transactor's shell and bridge (fw-hdl xtor-shell-plan.md T3, T4):
    emit ``top`` (a component holding transactor class ``xtor``,
    specialized) as :func:`emit_sv` does, the transactor's module named
    ``<name>_core`` (``name`` defaults to ``<xtor>_xtor``), the types
    package ``<name>_types_pkg``, the top ``<name>_lowered`` (unused); then
    the interface ``<name>_if`` (the task side of the core's crossings) and
    the shell module ``<name>`` (core and interface; its ports the core's
    other ports), from the core's ``sync_xings``
    (:class:`zuspec.be.sv.xtor_shell.XtorShellEmitter`). The filelist has
    them after the packages, ahead of the modules.

    The bridge class ``bridge`` (default ``<xtor>_bridge``), the class side
    of the shell, from the core's API endpoints and task code
    (:class:`zuspec.be.sv.xtor_bridge.XtorBridgeEmitter`): package
    ``<bridge>_pkg.sv`` (``EmitResult.bridge``) including ``<bridge>.svh``.
    It is class code, so it is not in the filelist. ``flavor`` is the
    bridge's (D10): ``fw-hdl`` (an ``fw_component``) or ``plain`` (no
    fw-hdl dependency: ``new(vif)``, ``run()``, ``set_<port>()``) or
    ``cocotb`` (D9, T7: no interface or shell; the Python module
    ``<bridge>.py``, built with the core's handle and its clock, and a
    module per API scope, ``EmitResult.api_modules``;
    :class:`zuspec.be.sv.xtor_cocotb.XtorCocotbEmitter`). ``cocotb_wait``
    is how a cocotb bridge waits: ``event`` (wakes only for transfers;
    ready/valid change only at the clock's edges) or ``edge`` (a sample at
    every edge, for signals that change between edges)."""
    from zuspec.be.sv.xtor_bridge import XtorBridgeEmitter
    from zuspec.be.sv.xtor_cocotb import XtorCocotbEmitter
    from zuspec.be.sv.xtor_shell import XtorShellEmitter
    name = name or f"{xtor}_xtor"
    bridge = bridge or f"{xtor}_bridge"
    out = Path(out_dir)
    pkg = out / f"{bridge}_pkg.sv"
    apis: List[Path] = []

    def extra(gen) -> List[Path]:
        core = ctxt.type_m[f"{name}_core"]
        if flavor == "cocotb":
            py = XtorCocotbEmitter(core, bridge, ctxt.type_m, cocotb_wait)
            (out / f"{bridge}.py").write_text(py.module_text())
            for mod, text in py.api_modules().items():
                apis.append(out / f"{mod}.py")
                apis[-1].write_text(text)
            return []
        em = XtorShellEmitter(core, name, gen._types)
        br = XtorBridgeEmitter(core, bridge, f"{name}_if", ctxt.type_m, gen._types,
                               flavor)
        fs = [out / f"{name}_if.sv", out / f"{name}.sv"]
        fs[0].write_text(em.interface())
        fs[1].write_text(em.shell())
        (out / f"{bridge}.svh").write_text(br.class_text())
        for f, text in br.extra_files().items():
            (out / f).write_text(text)
        pkg.write_text(br.package_text())
        return fs

    r = _emit(ctxt, top, out, extern_files, f"{name}_lowered", filelist, False,
              {xtor: f"{name}_core"}, f"{name}_types_pkg", extra)[0]
    r.bridge = out / f"{bridge}.py" if flavor == "cocotb" else pkg
    r.api_modules = apis
    return r


def _rename(ctxt: ir.Context, old: str, new: str) -> None:
    t = ctxt.type_m.pop(old)
    t.name = new
    ctxt.type_m[new] = t
    for other in ctxt.type_m.values():
        for f in getattr(other, "fields", []):
            dt = f.datatype
            if isinstance(dt, ir.DataTypeArray):
                dt = dt.element_type
            if isinstance(dt, ir.DataTypeRef) and dt.ref_name == old:
                dt.ref_name = new
