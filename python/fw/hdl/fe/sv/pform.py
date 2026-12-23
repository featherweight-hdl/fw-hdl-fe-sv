"""P-form tops (fw-hdl gpform-frontend-scoping.md §3, step S4).

A P-form top is a module of ``rv_if`` instances, ``assign`` statements tying
some of them to the top's pins, and child module instances of two kinds:

- an *engine*: one ``always`` with blocking ``get``/``put`` on its ``rv_if``
  ports (zuspec-fe-sv :class:`~zuspec.fe.sv.module_mapper.ModuleMapper`);
- a *slot channel*: a module whose body is one ``rv_slot #(T)`` instance
  (``rd_cmd_chan``, ``wr_sts_chan``).

:func:`gen_pkg` writes it as a fw-hdl class package: an engine becomes a
class with one std get/put port per ``rv_if`` port and an empty ``run()``
(its body comes from the module at IR time: :func:`pform_bodies` and
``to_ir(pform=...)``); a slot channel becomes the depth-1 register slot
library channel (put/get exports, to_sync/from_sync crossings, a step slot,
as fw/proc's ``rd_cmd_chan``), whose calls inline to pins (P6). An engine
port on a channel's net is connected to the channel's export; an engine
port on a net tied to pins stays unbound, so lowering makes it top pins
named ``<inst>_<port>_{valid,ready,data}`` (the P-form top's pinout).
"""
from typing import Dict, List, Optional, Tuple

import pyslang

from zuspec.fe.sv.module_mapper import RV_IF, rv_item_type

_SK = pyslang.ast.SymbolKind
SLOT = "rv_slot"


class PformError(Exception):
    pass


def _is_engine(inst) -> bool:
    return any(m.kind == _SK.ProceduralBlock for m in inst.body)


def _slot(inst):
    """The ``rv_slot`` instance that is the whole body of a slot channel."""
    insts = [m for m in inst.body if m.kind == _SK.Instance]
    if len(insts) == 1 and insts[0].definition.name == SLOT and not _is_engine(inst):
        return insts[0]
    return None


def _ifports(inst) -> List:
    return [m for m in inst.body if m.kind == _SK.InterfacePort]


def _net(inst, port) -> str:
    conn = inst.getPortConnection(port)
    ic = conn.ifaceConn if conn is not None else None
    if not ic or ic[0] is None:
        raise PformError(f"{inst.name}.{port.name}: not connected to an rv_if instance")
    return ic[0].name


def _tname(t) -> str:
    """SV spelling of an item type (a typedef name, package-qualified)."""
    s = str(t)
    return s


def top_instance(comp, top: str):
    for t in comp.getRoot().topInstances:
        if t.name == top or t.definition.name == top:
            return t
    raise PformError(f"top module {top} not found")


def children(top_inst) -> Tuple[Dict[str, object], Dict[str, object]]:
    """(engines, slot channels) of a P-form top, by instance name."""
    eng, chan = {}, {}
    for m in top_inst.body:
        if m.kind != _SK.Instance or m.definition.name == RV_IF:
            continue
        if _slot(m) is not None:
            chan[m.name] = m
        elif _is_engine(m):
            eng[m.name] = m
        else:
            raise PformError(f"{m.name} ({m.definition.name}): neither a P-form engine "
                             "nor an rv_slot channel")
    return eng, chan


def _simple_type(t):
    """Item types for port-grouping only (names matter, not types)."""
    from zuspec.ir.core.data_type import DataTypeInt, DataTypeRef
    if t.canonicalType.kind == _SK.PackedStructType:
        return DataTypeRef(ref_name=str(t))
    return DataTypeInt(bits=t.bitWidth, signed=t.isSigned)


def split_parts(inst, spec: str = "") -> List[List[str]]:
    """Port names of each engine that G-form engine instance ``inst`` splits
    into (zuspec-synth ``passes.split``; ``spec``: ``a,b|c,d`` action groups,
    empty = automatic streams). Raises ``SplitError`` when it cannot split."""
    from zuspec.fe.sv.module_mapper import ModuleMapper
    from zuspec.synth.passes.split import split
    mm = ModuleMapper(_simple_type)
    mc = mm.map(inst)
    if mc is None:
        raise PformError(f"{inst.name}: not a G-form engine ({[e.message for e in mm.reporter.errors][:2]})")
    if spec.startswith("threads"):
        # one module, one run() thread per stream (batch 19.1b): one part
        return [[e.name for e in mc.api_endpoints]]
    return [[e.name for e in c.api_endpoints] for c in split(mc, spec)]


def _split_engines(top_inst, split: Optional[Dict[str, str]]):
    """(engines, slot channels, part info): each engine instance named in
    ``split`` replaced by its parts ``<inst>_s<i>`` (a :class:`_Part`)."""
    eng, chan = children(top_inst)
    if not split:
        return eng, chan, {}
    bad = sorted(set(split) - set(eng))
    if bad:
        raise PformError(f"split {bad}: not engine instances ({sorted(eng)})")
    out, parts = {}, {}
    for name, inst in eng.items():
        if name not in split:
            out[name] = inst
            continue
        for i, ports in enumerate(split_parts(inst, split[name])):
            pn = f"{name}_s{i}"
            out[pn] = inst
            parts[pn] = _Part(inst, split[name], i, f"{inst.definition.name}_s{i}", ports)
    return out, chan, parts


class _Part:
    """One engine of a split: module ``inst``, split ``spec``, index ``i``,
    stand-in class name ``cls``, its rv_if port names ``ports``."""
    def __init__(self, inst, spec, i, cls, ports):
        self.inst, self.spec, self.i, self.cls, self.ports = inst, spec, i, cls, ports


def split_pin_names(top_inst, split: Optional[Dict[str, str]]) -> Dict[str, str]:
    """Pin prefix of each split part's port, ``<inst>_s<i>_<port>`` -> the
    unsplit ``<inst>_<port>`` (so the top keeps its pinout)."""
    _, _, parts = _split_engines(top_inst, split)
    return {f"{pn}_{p}": f"{pt.inst.name}_{p}" for pn, pt in parts.items() for p in pt.ports}


def engine_channels(top_inst, split: Optional[Dict[str, str]] = None
                    ) -> List[Tuple[str, Tuple[str, str], Tuple[str, str]]]:
    """``rv_if`` nets that connect exactly one engine producer port (modport
    ``prod``) to one engine consumer port (``cons``) and nothing else:
    ``(net, (inst, port), (inst, port))``, producer first, sorted by net.
    With ``split``, an end on a split engine names the part that has the port."""
    eng, chan, parts = _split_engines(top_inst, split)
    ends: Dict[str, List[Tuple[Tuple[str, str], str]]] = {}
    for name, inst in list(eng.items()) + list(chan.items()):
        for p in _ifports(inst):
            if name not in parts or p.name in parts[name].ports:
                ends.setdefault(_net(inst, p), []).append(
                    ((name, p.name), p.modport if name in eng else "chan"))
    out = []
    for net, e in sorted(ends.items()):
        prod = [x for x, m in e if m == "prod"]
        cons = [x for x, m in e if m == "cons"]
        if len(e) == 2 and len(prod) == 1 and len(cons) == 1:
            out.append((net, prod[0], cons[0]))
    return out


def record_channels(t, top_inst, split: Optional[Dict[str, str]] = None) -> None:
    """Record each engine-to-engine channel (:func:`engine_channels`) in the
    top component ``t`` of the IR: an ``ApiConnection`` of kind ``channel``
    from the producer's put port to the consumer's get port. (``connect``
    goes from a port to an export; here both ends are ports.) The class
    package cannot state it: fw-hdl has no port-to-port connect."""
    import zuspec.ir.core as ir
    for _, p, q in engine_channels(top_inst, split):
        t.api_connections.append(ir.ApiConnection(kind="channel", src=list(p), dst=list(q)))


def gen_pkg(top_inst, pkg: str, imports: List[str],
            split: Optional[Dict[str, str]] = None) -> str:
    """The fw-hdl class package for P-form top ``top_inst``; its top class
    is ``<pkg>::top``. ``imports``: packages the item types come from.
    ``split``: engine instance -> split spec (batch 19.1a): the engine becomes
    instances ``<inst>_s<i>`` of classes ``<module>_s<i>``, one per stream,
    each with only its stream's ports."""
    eng, chan, parts = _split_engines(top_inst, split)

    def cls_of(n, i):
        return parts[n].cls if n in parts else i.definition.name

    def ports_of(n, i):
        ps = _ifports(i)
        return [p for p in ps if p.name in parts[n].ports] if n in parts else ps
    out = ['`include "fw_hdl_macros.svh"', f"package {pkg};",
           "    import fw_hdl_pkg::*;", "    import fw_hdl_std_pkg::*;"]
    out += [f"    import {p}::*;" for p in imports]
    done = set()
    for name, inst in eng.items():
        cls = cls_of(name, inst)
        if cls in done:
            if name in parts:
                raise PformError(f"split {name}: class {cls} already used (split one instance per module)")
            continue
        done.add(cls)
        decl, build = [], []
        for p in ports_of(name, inst):
            api = {"cons": "fw_get_if", "prod": "fw_put_if"}.get(p.modport)
            if api is None:
                raise PformError(f"{cls}.{p.name}: modport {p.modport}")
            ty = f"fw_port #({api} #({_tname(rv_item_type(inst, p))}))"
            decl.append(f"        {ty} {p.name};")
            build.append(f'            {p.name} = {ty}::create("{p.name}", this);')
        out += [f"    class {cls} extends fw_component implements fw_run_if;",
                f"        `fw_component_utils({cls})"] + decl + [
                "        virtual function void build();"] + build + [
                "        endfunction",
                "        virtual task run();",
                "        endtask",
                "    endclass"]
    for name, inst in chan.items():
        cls = inst.definition.name
        if cls in done:
            continue
        done.add(cls)
        s = _slot(inst)
        tp = next(m for m in s.body if m.kind == _SK.TypeParameter and m.name == "T")
        t = _tname(tp.targetType.type)
        out += _SLOT_CLS.format(cls=cls, T=t).splitlines()
    # top: domains, instances, connections engine port -> channel export
    nets: Dict[str, Tuple[str, str]] = {}      # rv_if net -> (chan inst, export)
    for name, inst in chan.items():
        for p in _ifports(inst):
            # the channel's cons side (i) is where engines put: its put export
            nets[_net(inst, p)] = (name, "pe" if p.modport == "cons" else "ge")
    conns = []
    for name, inst in eng.items():
        for p in ports_of(name, inst):
            n = _net(inst, p)
            if n in nets:
                c, e = nets[n]
                want = "pe" if p.modport == "prod" else "ge"
                if e != want:
                    raise PformError(f"{name}.{p.name}: same direction as channel {c} on {n}")
                conns.append(f"            {name}.{p.name}.connect({c}.{e});")
    out += ["    class top extends fw_component;",
            "        `fw_component_utils(top)",
            "        fw_clock_domain clk;",
            "        fw_reset_domain rst;"]
    out += [f"        {cls_of(n, i)} {n};" for n, i in list(eng.items()) + list(chan.items())]
    out += ["        virtual function void build();",
            '            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));',
            "            fw_clock_domain::set(this, clk);",
            '            rst = fw_reset_domain::create("rst", this, '
            "fw_reset_kind::root(fw_reset_kind::SYNC, clk));",
            "            fw_reset_domain::set(this, rst);"]
    out += [f'            {n} = {cls_of(n, i)}::create("{n}", this);'
            for n, i in list(eng.items()) + list(chan.items())]
    out += ["        endfunction",
            "        virtual function void connect();"] + conns + [
            "        endfunction",
            "    endclass",
            "endpackage", ""]
    return "\n".join(out)


def pform_bodies(comp, top: str, split: Optional[Dict[str, str]] = None) -> Dict[str, object]:
    """Engine class name -> its module instance (one per class) in ``comp``.
    A split part's class maps to ``(module instance, spec, index)``: the
    IR mapper applies zuspec-synth ``passes.split`` and keeps part ``index``."""
    eng, _, parts = _split_engines(top_instance(comp, top), split)
    r = {}
    for n, inst in eng.items():
        if n in parts:
            pt = parts[n]
            r[pt.cls] = (pt.inst, pt.spec, pt.i)
        else:
            r.setdefault(inst.definition.name, inst)
    return r


_SLOT_CLS = """\
    class {cls} extends fw_component
            implements fw_put_if #({T}), fw_get_if #({T}), fw_step_if,
                       fw_reset_state_if;
        `fw_component_utils({cls})
        fw_export    #(fw_put_if #({T})) pe;
        fw_export    #(fw_get_if #({T})) ge;
        fw_to_sync   #({T})              ins;
        fw_from_sync #({T})              outs;
        virtual function void build();
            pe   = fw_export #(fw_put_if #({T}))::create("pe", this);
            ge   = fw_export #(fw_get_if #({T}))::create("ge", this);
            ins  = fw_to_sync #({T})::create("ins", this);
            outs = fw_from_sync #({T})::create("outs", this);
        endfunction
        virtual task put(input {T} t);
            ins.put(t);
        endtask
        virtual task get(output {T} t);
            outs.get(t);
        endtask
        {T} buf_q;
        bit      full;
        virtual function void reset_state();
            full = 1'b0;
        endfunction
        virtual function void step();
            {T} r;
            if (full && outs.ready()) begin
                void'(outs.give(buf_q));
                full = 1'b0;
            end
            if (!full && ins.valid()) begin
                void'(ins.take(r));
                buf_q = r;
                full = 1'b1;
            end
        endfunction
    endclass"""
