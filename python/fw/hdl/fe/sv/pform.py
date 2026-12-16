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


def gen_pkg(top_inst, pkg: str, imports: List[str]) -> str:
    """The fw-hdl class package for P-form top ``top_inst``; its top class
    is ``<pkg>::top``. ``imports``: packages the item types come from."""
    eng, chan = children(top_inst)
    out = ['`include "fw_hdl_macros.svh"', f"package {pkg};",
           "    import fw_hdl_pkg::*;", "    import fw_hdl_std_pkg::*;"]
    out += [f"    import {p}::*;" for p in imports]
    done = set()
    for name, inst in eng.items():
        cls = inst.definition.name
        if cls in done:
            continue
        done.add(cls)
        decl, build = [], []
        for p in _ifports(inst):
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
        for p in _ifports(inst):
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
    out += [f"        {i.definition.name} {n};" for n, i in list(eng.items()) + list(chan.items())]
    out += ["        virtual function void build();",
            '            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));',
            "            fw_clock_domain::set(this, clk);",
            '            rst = fw_reset_domain::create("rst", this, '
            "fw_reset_kind::root(fw_reset_kind::SYNC, clk));",
            "            fw_reset_domain::set(this, rst);"]
    out += [f'            {n} = {i.definition.name}::create("{n}", this);'
            for n, i in list(eng.items()) + list(chan.items())]
    out += ["        endfunction",
            "        virtual function void connect();"] + conns + [
            "        endfunction",
            "    endclass",
            "endpackage", ""]
    return "\n".join(out)


def pform_bodies(comp, top: str) -> Dict[str, object]:
    """Engine class name -> its module instance (one per class) in ``comp``."""
    eng, _ = children(top_instance(comp, top))
    r = {}
    for inst in eng.values():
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
