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
            types_package: Optional[str] = None,
            run_optimize: bool = True,
            run_optimize_budget_s: Optional[float] = 180.0,
            run_q3_fix_off: Sequence[str] = (), run_q3_fix_on: Sequence[str] = (),
            run_retime_iv: bool = True,
            run_loop_attrs: Optional[str] = None,
            run_port_depth: Optional[str] = None,
            run_pass_log: Optional[str] = None,
            run_engine: str = "as-written",
            block_engines: Optional[Dict[str, str]] = None,
            run_timing_model: Optional[str] = None,
            run_timing_period_ns: Optional[float] = None,
            run_retime: bool = False,
            run_goal_period_ns: Optional[float] = None,
            run_goal_rate: Optional[float] = None) -> EmitResult:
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
    docs/design/probes/xing-lowering). ``run_optimize`` runs zuspec-synth's
    netlist optimizer (``proc.lower.optimize``) on each lowered ``run()``
    (``to_ir(lower_run=True)``); on by default, with a 180 s budget.
    ``run_optimize_budget_s`` stops that optimizer after so many seconds,
    keeping the (correct, less optimized) netlist so far; None = no limit.
    ``run_q3_fix_off`` turns off point fixes of that lowering
    (``zuspec.synth.proc.from_core.Q3_FIXES``), to measure what a general
    pass must recover; ``run_q3_fix_on`` turns on retired ones (on by
    default: ``Q3_FIXES_DEFAULT``, fixes 2 and 3b); off wins. ``run_retime_iv``
    runs the lowering's retime_iv stage (``zuspec.synth.proc.retime_iv``; on
    by default). ``run_loop_attrs`` sets directives on the source loops of
    run() (``RunLowerOptions.loop_attrs``: "0:fw_ii=1;0.0:fw_unroll"). ``run_port_depth``
    sets the buffer depth of engine ports (``RunLowerOptions.port_depth``:
    "rd_data.cmd=0;..."; 0 on a get port: no buffer of its own, it reads the
    producer's; default 1). ``run_pass_log`` names a file the optimizer appends
    one JSON line per pass application to (name, time, sizes before and
    after; ``zuspec.synth.proc.equiv.run_checked``). ``run_engine`` names
    the engine that schedules each ``run()`` (``zuspec.synth.proc.sched``
    ``catalog()``; ``name`` or ``name:k=v,...``, e.g. ``random:seed=1``);
    only local engines for now: a block engine (``xls``) is refused.
    ``block_engines`` maps a component type name to a block engine
    (``{"des_q1_round": "xls"}``): that engine builds the component's
    module (``<module>_xls``, in ``<out_dir>/<module>_xls/``) and the
    emitted ``<module>`` becomes a wrapper with the same ports that
    instantiates it (:func:`_splice_blocks`).
    ``run_timing_model`` names a delay model (``zuspec.synth.proc.delay``
    ``DelayModel.load``: ``ecp5-s6``, ``ecp5-s8``, ``aig``, ``unit`` or a
    path): each lowered ``run()`` is analyzed (``proc.timing.analyze``) and
    the reports are written to ``<out_dir>/<top>.timing.txt`` (readable,
    with critical paths in source terms) and ``<top>.timing.json``;
    ``run_timing_period_ns`` sets the slack. ``run_retime`` moves the stage
    registers of a pipelined loop to the minimum period (ECP5 -s6 delays),
    then to the fewest register bits there (zuspec-synth ``proc.retime``).
    ``run_goal_period_ns`` / ``run_goal_rate`` (items per cycle) set a goal:
    with no ``run_loop_attrs`` the lowering picks the least-area shape that
    meets it (``RunLowerOptions.goal``); the shapes it weighed are written
    to ``<out_dir>/<top>.shapes.txt``."""
    return _emit(ctxt, top, out_dir, extern_files, top_module, filelist, width_params,
                 rename, types_package, run_optimize=run_optimize,
                 run_optimize_budget_s=run_optimize_budget_s,
                 run_q3_fix_off=run_q3_fix_off, run_q3_fix_on=run_q3_fix_on,
                 run_retime_iv=run_retime_iv, run_loop_attrs=run_loop_attrs,
                 run_port_depth=run_port_depth,
                 run_pass_log=run_pass_log,
                 run_engine=run_engine, block_engines=block_engines,
                 run_timing_model=run_timing_model, run_retime=run_retime,
                 run_timing_period_ns=run_timing_period_ns,
                 run_goal_period_ns=run_goal_period_ns, run_goal_rate=run_goal_rate)[0]


def _write_timing(out: Path, top: str, reports) -> None:
    """``<top>.timing.txt`` and ``<top>.timing.json`` in ``out``: the timing
    report of each lowered block (``RunLowerOptions.timing_reports``)."""
    import json
    txt: List[str] = []
    for name, rep in reports:
        txt += [f"#### {name}"] + rep.detail() + [""]
    if not reports:
        txt.append("timing: no lowered run() blocks")
    (out / f"{top}.timing.txt").write_text("\n".join(txt) + "\n")
    (out / f"{top}.timing.json").write_text(json.dumps(
        {name: rep.to_json() for name, rep in reports}, indent=1) + "\n")


def _emit(ctxt, top, out_dir, extern_files, top_module, filelist, width_params, rename,
          types_package, extra=None, run_optimize: bool = True,
          run_optimize_budget_s: Optional[float] = 180.0,
          run_q3_fix_off: Sequence[str] = (), run_q3_fix_on: Sequence[str] = (),
          run_retime_iv: bool = True, run_pass_log: Optional[str] = None,
          run_loop_attrs: Optional[str] = None,
          run_port_depth: Optional[str] = None,
          run_engine: str = "as-written", block_engines: Optional[Dict[str, str]] = None,
          run_timing_model: Optional[str] = None,
          run_timing_period_ns: Optional[float] = None,
          run_retime: bool = False,
          run_goal_period_ns: Optional[float] = None,
          run_goal_rate: Optional[float] = None):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old, new in (rename or {}).items():
        _rename(ctxt, old, new)
    if top_module and top_module != top:
        _rename(ctxt, top, top_module)
        top = top_module
    wp = lower_type_params_to_widths(ctxt) if width_params else None
    from zuspec.synth.passes.run_lower import RunLowerOptions
    from zuspec.synth.proc import sched
    from zuspec.synth.proc.from_core import KNOWN_FIXES as Q3_FIXES, Q3_FIXES_DEFAULT
    for pname, fixes in (("run_q3_fix_off", run_q3_fix_off), ("run_q3_fix_on", run_q3_fix_on)):
        bad = set(fixes) - Q3_FIXES
        if bad:
            raise ValueError(f"{pname}: unknown fixes {sorted(bad)} "
                             f"(known: {', '.join(sorted(Q3_FIXES))})")
    eng = sched.resolve(run_engine)   # unknown names fail here, listing the catalog
    if eng.kind != sched.LOCAL:
        raise ValueError(f"run_engine: {eng.name!r} is a {eng.kind} engine; "
                         f"EmitSV runs only local engines "
                         f"({', '.join(n for n, k in sched.catalog().items() if k == sched.LOCAL)})")
    # block engines build from the component as elaborated, before flattening
    blocks = _build_blocks(ctxt, block_engines or {}, out)
    period = None
    if run_timing_model and run_timing_period_ns:
        from zuspec.synth.proc.delay import DelayModel
        units = DelayModel.load(run_timing_model).units
        period = run_timing_period_ns * (1000.0 if units == "ps" else 1.0)
    ropts = RunLowerOptions(engine=run_engine, optimize=run_optimize,
                            optimize_budget_s=run_optimize_budget_s,
                            q3_fix=(Q3_FIXES_DEFAULT | set(run_q3_fix_on))
                                   - set(run_q3_fix_off),
                            retime_iv=run_retime_iv,
                            loop_attrs=run_loop_attrs,
                            port_depth=run_port_depth,
                            pass_log=run_pass_log,
                            timing_model=run_timing_model or None,
                            timing_period=period,
                            retime=run_retime)
    if run_goal_period_ns or run_goal_rate:
        from zuspec.synth.proc.shape_search import Goal
        ropts.goal = Goal(period_ns=run_goal_period_ns or None, rate=run_goal_rate or None)
    lower_sync_xings(ctxt, ropts)
    if ropts.goal_result is not None:
        r = ropts.goal_result
        g = r.goal
        (out / f"{sv_module_name(top)}.shapes.txt").write_text(
            f"goal: period {g.period_ns} ns, rate {g.rate}\n"
            f"picked: {r.pick.shape.name if r.pick else 'none meets the goal'}\n"
            f"(> picked, * on the area/period/rate curve)\n{r.table()}\n")
    if run_timing_model:
        _write_timing(out, sv_module_name(top), ropts.timing_reports)
    flatten_structure(ctxt, top=top)
    # The packed structs and enums the ports use: one package, named after
    # the top (§6.5).
    pkg = types_package or f"{sv_module_name(top)}_types_pkg"
    gen = SVGenerator(out, types_package=pkg)
    files = [Path(f) for f in gen.generate(ctxt)]
    files = _splice_blocks(files, blocks)
    if extra is not None:
        files += extra(gen)
    fl = write_filelist(out / filelist, files, [str(Path(f).resolve()) for f in extern_files], ctxt)
    return EmitResult(files, fl, top, wp), gen


#: Per-engine build options so the built module's ports match the generated
#: module's by name (the wrapper connects them with ``.*``): fe-sv names a
#: ready/valid port's signals ``<p>_data``, ``<p>_valid``, ``<p>_ready``.
_BLOCK_ENGINE_OPTS = {"xls": dict(data_suffix="_data", valid_suffix="_valid",
                                  ready_suffix="_ready")}


def _build_blocks(ctxt: ir.Context, block_engines: Dict[str, str], out: Path) -> Dict[str, Path]:
    """Build each component named in ``block_engines`` with its block
    engine; returns ``{module name: the built module's .sv}`` (module
    ``<module>_xls`` for engine ``xls``)."""
    from zuspec.ir.core.anchor import AnchorTable
    from zuspec.ir.core.engine import Constraints
    from zuspec.synth.proc import sched
    built: Dict[str, Path] = {}
    for name, spec in block_engines.items():
        eng = sched.resolve(spec)
        if eng.kind != sched.BLOCK:
            raise ValueError(f"block_engines: {name}: {eng.name!r} is not a block engine")
        types_ = list(ctxt.type_m.values())
        comp = next((t for t in types_ if isinstance(t, ir.DataTypeComponent)
                     and t.name == name), None)
        if comp is None:
            raise ValueError(f"block_engines: no component named {name!r}")
        mod = sv_module_name(name)
        e = eng.engine()
        roots = [comp] + [t for t in types_ if t is not comp]
        v = e.accepts(roots, name)
        if not v.ok:
            raise ValueError(f"block_engines: {eng.name} rejects {name}: {v.reasons}")
        r = e.build(roots, name, AnchorTable(),
                    Constraints(module_name=f"{mod}_{eng.name}",
                                extra={**_BLOCK_ENGINE_OPTS.get(eng.name, {}), **eng.opts}),
                    str(out / f"{mod}_{eng.name}"))
        built[mod] = Path(r.rtl[0])
    return built


def _splice_blocks(files: List[Path], built: Dict[str, Path]) -> List[Path]:
    """Replace each built block's generated module by a wrapper: the same
    header (ports), and one instance of the built module, ports by name
    (``.*``); a reset the generated module lacks is tied inactive. The built
    module goes in the file list just before its wrapper."""
    import re
    out = list(files)
    for mod, rtl in built.items():
        f = next((f for f in out if re.search(rf"^module\s+{mod}\b", f.read_text(), re.M)), None)
        if f is None:
            raise ValueError(f"block_engines: no generated module {mod!r}")
        text = f.read_text()
        m = re.search(rf"^module\s+{mod}\b.*?\);", text, re.M | re.S)
        inner = re.search(r"^module\s+(\w+)", rtl.read_text(), re.M).group(1)
        ties = "" if re.search(r"\brst\b", m.group(0)) else ", .rst(1'b0)"
        f.write_text(f"// {mod}: built by a block engine ({rtl.name}); ports by name\n"
                     f"{m.group(0)}\n  {inner} u_{inner} (.*{ties});\nendmodule\n")
        out.insert(out.index(f), rtl)
    return out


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
