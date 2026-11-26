"""acc accessors (fw-hdl-spec ``fw_acc.svh``, part of ``fw_hdl_pkg``):
optional run-time access to a design's types and values, generated from
fe-sv's static view.

acc is for testing, debug and reporting. Nothing in a design or in a tool's
elaboration uses it; a tool's reporting asks it for names and value text,
and gets null where no accessor was registered.

Two generators, both writing SV that depends only on the spec's API
(``fw_hdl_pkg``'s acc classes) and the design's own packages:

- :func:`gen_acc_package`: per package (beside GenKit's output), a package
  ``<pkg>_acc`` with an accessor for each of its classes (its canonical
  name; a component class is also registered with ``fw_acc_component_of``)
  and for each of its typedefs and class-local typedefs (the text of its
  values). Parameterized classes are skipped: their specializations are
  known only per design.
- :func:`gen_acc_design`: the optional per-design step, a package that
  registers what the per-package ones cannot: the specializations of
  parameterized classes the design uses, built-in types, the constructor
  factories it names, and any type of a package that had none generated.

Each generated package registers its accessors in a static initializer
and also has an idempotent ``init()``; the per-design package's ``init()``
calls the per-package ones first::

    from fw.hdl.fe.sv import elaborate
    from fw.hdl.gen.acc import gen_acc_package, gen_acc_design
    r = elaborate([...], top="my_pkg::top_c")
    sv_pkg, skipped = gen_acc_package(r.rt.comp, "my_pkg")       # my_pkg_acc
    sv_top, skipped = gen_acc_design(r.rt, "top_c_acc", ["my_pkg"])

Each type is named in SV by a package-qualified expression
(``scenario::fifo #(8)``, ``fw_hdl_pkg::fw_clock_kind::params_t``). A type
that cannot be named from outside its scope (declared in a module or
``$unit``) is skipped, and reports leave it as display text or null. The
value text mirrors :func:`fw.hdl.fe.sv.netlist.params_value` (``text``)
and ``_value_text`` (``literal``, an extern parameter's value); an fw object
held in a value is its path in a domain kind's types, else null.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from fw.hdl.fe.sv import types as ty
from fw.hdl.fe.sv.netlist import param_value, spell
from fw.hdl.fe.sv.objects import FwBundle, FwComponent, FwDomain, FwSignal

HDL = "fw_hdl_pkg"
ACC = HDL                     # acc is declared in fw_hdl_pkg


def _is_class(t) -> bool:
    return bool(getattr(t, "isClass", False))


def _is_ctor(c) -> bool:
    """``fw_ctor #(B)``: a constructor factory."""
    return ty.api_name(c) == "fw_ctor"


def _is_fw_object(c) -> bool:
    return any(ty.api_name(x) == "fw_object" for x in ty.class_chain(c))


def _is_component(c) -> bool:
    return any(ty.api_name(x) == "fw_component" for x in ty.class_chain(c))


def _is_kind(c) -> bool:
    return any(ty.api_name(x) == "fw_domain_kind" for x in ty.class_chain(c))


def _internal(name: str) -> bool:
    return name.startswith("__fw")


class _Gen:
    def __init__(self, prefix: str):
        self.prefix = prefix
        self.names: Dict[str, str] = {}         # type expr -> canonical spelling
        self.vals: Dict[str, str] = {}          # type expr -> value accessor class
        self.acc: Dict[str, str] = {}           # type expr -> accessor class (any)
        self.comps: Dict[str, Tuple[str, int]] = {}   # class expr -> (name, depth)
        self.ctors: Dict[Tuple[str, str], str] = {}   # (B expr, D expr) -> D's name
        self.code: List[str] = []
        self.skipped: List[str] = []
        self.owners: List[Any] = []             # classes to look for typedefs in
        self._n = 0

    # -- naming types in SV ------------------------------------------------
    def cls_expr(self, c) -> Optional[str]:
        c = ty.canon(c)
        pkg = ty.package_of(c)
        if pkg is None:
            return None
        g = getattr(c, "genericClass", None)
        if g is None:
            return f"{pkg}::{c.name}"
        args = []
        for m in c:
            k = type(m).__name__
            if k == "TypeParameterSymbol":
                a = self.expr(m.targetType.type)
                if a is None:
                    return None
                args.append(a)
            elif k == "ParameterSymbol" and not m.isLocalParam:
                args.append(param_value(m.value, m.type))
        return f"{pkg}::{g.name} #({', '.join(args)})" if args else f"{pkg}::{g.name}"

    def _owned(self, t) -> Optional[str]:
        """``t`` (a struct, enum or alias of one) as a typedef of one of the
        owner classes: ``<class>::<typedef>``."""
        c = ty.canon(t)
        for o in self.owners:
            for m in ty.class_chain(o):
                for x in m:
                    if type(x).__name__ == "TypeAliasType" and ty.canon(x) is c:
                        e = self.cls_expr(m)
                        if e is not None:
                            return f"{e}::{x.name}"
        return None

    def expr(self, t) -> Optional[str]:
        """``t`` as an SV type expression valid outside its package, or None."""
        if t is None:
            return None
        if getattr(t, "isAlias", False):
            if ty._type_param_alias(t):
                return self.expr(t.targetType.type)
            o = self._owned(t)
            if o is not None:
                return o
            lp = str(getattr(t, "lexicalPath", "") or "")
            if "::" in lp:
                return lp
            return self.expr(t.targetType.type)
        c = ty.canon(t)
        if _is_class(c):
            return self.cls_expr(c)
        if getattr(c, "isStruct", False) or getattr(c, "isEnum", False) or \
                getattr(c, "isPackedUnion", False) or getattr(c, "isUnpackedUnion", False):
            return self._owned(c)
        if getattr(c, "isUnpackedArray", False) or getattr(c, "isQueue", False) or \
                getattr(c, "isDynamicArray", False):
            return None
        return str(c)

    def _fresh(self, base: str) -> str:
        self._n += 1
        return f"__fw_{self.prefix}_{base}{self._n}"

    # -- value text ---------------------------------------------------------
    def text_of(self, x: str, t, dom: bool) -> str:
        """An SV string expression: the JSON of value ``x`` of type ``t``
        (``params_value``; ``dom``: a domain kind's type, whose fw-object
        handles are paths)."""
        c = ty.canon(t)
        if c is None:
            return '"null"'
        if _is_class(c):
            if _is_ctor(c):
                b = self.expr(ty.type_param(c, "B"))
                return f"{ACC}::fw_acc_ctor_names #({b})::text({x})" if b else '"null"'
            if dom and _is_fw_object(c):
                return f"{ACC}::fw_acc::path({x})"
            return '"null"'
        if getattr(c, "isString", False):
            return f"{ACC}::fw_acc::jstr({x})"
        if getattr(c, "isIntegral", False):
            w = int(c.bitWidth)
            if w > 64:
                return f'{{"\\"\'h", $sformatf("%0h", {{{x}}}), "\\""}}'
            return f'$sformatf("%0d", {{{x}}})'
        if getattr(c, "isUnpackedStruct", False):
            cls = self.value(t, dom)
            return f"{cls}::s_text({x})" if cls else '"null"'
        et = getattr(c, "arrayElementType", None)
        if et is not None:
            fn = self._fresh("a")
            dims = "[$]" if getattr(c, "isQueue", False) else \
                "[]" if getattr(c, "isDynamicArray", False) else f"[{int(c.range.width)}]"
            ee = self.expr(et)
            if ee is None:
                return '"null"'
            self.code += [f"    function automatic string {fn}({ee} a{dims});",
                          '        string s = "[";',
                          f'        foreach (a[i]) s = {{s, i ? ", " : "", {self.text_of("a[i]", et, dom)}}};',
                          '        return {s, "]"};',
                          "    endfunction", ""]
            return f"{fn}({x})"
        return '"null"'

    def lit_of(self, x: str, t) -> str:
        """An SV string expression: ``x`` as SV literal text (``_value_text``)."""
        c = ty.canon(t)
        if c is None:
            return '""'
        if getattr(c, "isString", False):
            return f'{{"\\"", {x}, "\\""}}'
        if getattr(c, "isEnum", False):
            return f"{x}.name()"
        if getattr(c, "isStruct", False):          # packed or unpacked: '{a,b}
            fs = [f for f in c if type(f).__name__ == "FieldSymbol"]
            parts = ", \",\", ".join(self.lit_of(f"{x}.{f.name}", f.type) for f in fs)
            return f'{{"\'{{", {parts}, "}}"}}' if fs else '"\'{}"'
        if getattr(c, "isIntegral", False):
            return f'$sformatf("%0d", {x})'
        return '""'

    # -- accessors -----------------------------------------------------------
    def spelling(self, t, e: str) -> str:
        """``t``'s canonical spelling; a struct or enum reached without its
        typedef is spelled by the typedef that names it (``e``'s last part)."""
        c = ty.canon(t)
        if not getattr(t, "isAlias", False) and (
                getattr(c, "isStruct", False) or getattr(c, "isEnum", False) or
                getattr(c, "isPackedUnion", False) or getattr(c, "isUnpackedUnion", False)):
            return e.split("::")[-1]
        return spell(t)

    def name(self, t) -> Optional[str]:
        """A name-only accessor for type ``t`` (a class, a signal's type).
        Returns its type expression, or None."""
        if t is None:
            return None
        e = self.expr(t)
        if e is None:
            self.skipped.append(spell(t))
            return None
        self.names.setdefault(e, self.spelling(t, e))
        return e

    def value(self, t, dom: bool = False) -> Optional[str]:
        """The value accessor of type ``t``; returns its class name, or None
        when ``t`` cannot be named."""
        e = self.expr(t)
        if e is None:
            self.skipped.append(spell(t))
            return None
        if e in self.vals:
            return self.vals[e]
        cls = self._fresh("v")
        self.vals[e] = cls
        self.names.setdefault(e, self.spelling(t, e))
        c = ty.canon(t)
        body = [f"    class {cls} extends {ACC}::fw_acc_value_of #({e});",
                "        virtual function string name();",
                f'            return "{self.names[e]}";',
                "        endfunction"]
        if getattr(c, "isUnpackedStruct", False):
            fs = [f for f in c if type(f).__name__ == "FieldSymbol"]
            items = [(f.name, self.text_of(f"v.{f.name}", f.type, dom)) for f in fs]
            body += [f"        static function string s_text({e} v);",
                     '            string s = "{";']
            for i, (n, j) in enumerate(items):
                sep = '", "' if i else '""'
                body.append(f'            s = {{s, {sep}, "\\"{n}\\": ", {j}}};')
            body += ['            return {s, "}"};', "        endfunction",
                     f"        virtual function bit fields({e} v, ref {ACC}::fw_acc_field out[$]);",
                     f"            {ACC}::fw_acc_field f;"]
            for n, j in items:
                body += ["            f = new;", f'            f.name = "{n}";',
                         f"            f.text = {j};", "            out.push_back(f);"]
            body += ["            return 1;", "        endfunction"]
        else:
            body += [f"        static function string s_text({e} v);",
                     f"            return {self.text_of('v', t, dom)};",
                     "        endfunction"]
        body += [f"        virtual function string text({e} v);",
                 "            return s_text(v);",
                 "        endfunction",
                 f"        virtual function string literal({e} v);",
                 f"            return {self.lit_of('v', t)};",
                 "        endfunction",
                 "    endclass", ""]
        self.code += body
        return cls

    def component(self, c) -> None:
        e = self.cls_expr(c)
        if e is None:
            self.skipped.append(spell(c))
            return
        self.comps.setdefault(e, (spell(c), len(list(ty.class_chain(c)))))

    def ctor(self, cls) -> None:
        """A constructor factory ``fw_ctor_of #(B, D)``: its name, D's."""
        b, d = ty.type_param(cls, "B"), ty.type_param(cls, "D")
        be, de = self.expr(b), self.expr(d)
        if be is None or de is None:
            self.skipped.append(spell(cls))
            return
        self.ctors.setdefault((be, de), spell(d))

    # -- the package ------------------------------------------------------------
    def emit(self, pkg: str, head: List[str], inits: Sequence[str] = ()) -> str:
        lines = list(head) + [f"package {pkg};", ""]
        lines += self.code
        for e in sorted(self.names):
            if e in self.vals:
                continue
            cls = self._fresh("n")
            self.acc[e] = cls
            lines += [f"    class {cls} extends {ACC}::fw_acc_value_of #({e});",
                      "        virtual function string name();",
                      f'            return "{self.names[e]}";',
                      "        endfunction",
                      "    endclass", ""]
        lines += ["    bit m_init;", "",
                  "    // Registers the accessors; idempotent.",
                  "    function automatic void init();",
                  "        if (m_init) return;",
                  "        m_init = 1;"]
        lines += [f"        {p}::init();" for p in inits]
        for e in sorted(set(self.names) | set(self.vals)):
            cls = self.vals.get(e) or self.acc[e]
            lines += ["        begin", f"            {cls} a = new;",
                      f"            {ACC}::fw_acc_value_of #({e})::set(a);", "        end"]
        for e in sorted(self.comps):
            n, d = self.comps[e]
            lines.append(f'        {ACC}::fw_acc_component_of #({e})::register("{n}", {d});')
        for (be, de) in sorted(self.ctors):
            lines.append(f"        {ACC}::fw_acc_ctor_names #({be})::add("
                         f"{HDL}::fw_ctor_of #({be}, {de})::get(), \"{self.ctors[(be, de)]}\");")
        lines += ["    endfunction", "",
                  "    function automatic bit init_static();",
                  "        init();",
                  "        return 1;",
                  "    endfunction",
                  "",
                  "    // Static initialization; init() is also callable explicitly.",
                  "    bit m_static_init = init_static();",
                  "", "endpackage", ""]
        return "\n".join(lines)


def acc_package_name(pkg: str) -> str:
    """The generated acc package of package ``pkg``."""
    return f"{pkg}_acc"


def gen_acc_package(comp, pkg: str) -> Tuple[str, List[str]]:
    """The acc package of package ``pkg`` of compilation ``comp`` (fe-sv's
    ``FeRt.comp``): accessors for its non-parameterized classes (names; a
    component class also as a component) and its typedefs and class-local
    typedefs (values). Returns ``(sv, skipped)``: the source and the
    spellings of the types it could not name."""
    g = _Gen("acc")
    p = comp.getPackage(pkg)
    if p is None:
        raise ValueError(f"no package {pkg}")
    classes, aliases = [], []
    for m in p:
        k = type(m).__name__
        n = getattr(m, "name", "") or ""
        if _internal(n):
            continue
        if k == "ClassType" and getattr(m, "genericClass", None) is None:
            classes.append(m)
        elif k == "TypeAliasType":
            aliases.append(m)
    g.owners = list(classes)
    for c in classes:
        g.name(c)
        if _is_component(c):
            g.component(c)
        for x in c:
            if type(x).__name__ == "TypeAliasType" and not _internal(x.name):
                t = ty.canon(x)
                if _is_class(t):
                    continue
                g.value(x, dom=_is_kind(c))
    for a in aliases:
        t = ty.canon(a)
        if _is_class(t) or getattr(t, "isUnpackedArray", False) or getattr(t, "isQueue", False) \
                or getattr(t, "isDynamicArray", False):
            continue
        g.value(a)
    name = acc_package_name(pkg)
    head = [f"// Generated by fw.hdl.gen.acc: acc accessors of package {pkg}",
            "// (fw-hdl-spec fw_acc.svh). Optional: for testing, debug and",
            "// reporting. Registered by static initialization and by init()."]
    return g.emit(name, head), sorted(set(g.skipped))


def _walk(o, out: List[Any]) -> None:
    out.append(o)
    for c in o.children.values():
        _walk(c, out)


def _covered(e: Optional[str], packages: Sequence[str]) -> bool:
    """Whether a per-package acc package of ``packages`` has the accessor of
    the type SV expression ``e``: a type of one of them that is not a
    specialization (built-in types and specializations are per design)."""
    return e is not None and "::" in e and "#" not in e and e.split("::")[0] in packages


def gen_acc_design(rt, pkg_name: str, packages: Sequence[str] = ()) -> Tuple[str, List[str]]:
    """The per-design acc package of the design ``rt`` (an elaborated
    :class:`FeRt`): accessors that the per-package acc packages of
    ``packages`` do not have (specializations, built-in types, types of
    other packages) and the names of the constructor factories the design
    names. Its ``init()`` calls theirs first. Returns ``(sv, skipped)``."""
    g = _Gen("accd")
    objs: List[Any] = []
    if rt.top is not None:
        _walk(rt.top, objs)
    kinds: Dict[str, Any] = {}
    for o in objs:
        if isinstance(o, FwDomain) and o.kclass is not None:
            kinds[o.kname] = o.kclass
    g.owners = list(kinds.values())

    def name(t):
        if t is not None and not _covered(g.expr(t), packages):
            g.name(t)

    def value(t, dom=False):
        if t is not None and not _covered(g.expr(t), packages):
            g.value(t, dom)

    for o in objs:
        if isinstance(o, FwSignal):
            name(o.dtype)
        elif isinstance(o, FwBundle):
            name(o.btype)
        else:
            name(o.cls)
        if isinstance(o, FwComponent):
            if not _covered(g.cls_expr(o.cls), packages):
                g.component(o.cls)
            if o.params_type is not None:
                g.owners.insert(0, o.cls)
                value(o.params_type)
            rec = o.extern if o.is_extern else None
            if rec is not None:
                for a in rec.params.values():
                    name(a.T)
                    if a.kind == "value":
                        value(a.T)
                for p in rec.dpins:
                    value(p.attr_type, True)
            for (_kn, _an), pt in getattr(o, "provs", {}).items():
                value(pt[1], True)
        if isinstance(o, FwDomain):
            if o.params_type is not None:
                value(o.params_type, True)
            for x in o.drivers:
                value(x.attr_type, True)
    for k in kinds.values():
        name(k)
    proto = rt.proto
    for rec in proto.recs.values():
        name(rec.cls)
        for b in rec.bundle_cls.values():
            name(b)
        for _role, c in rec.conv_cls:
            name(c)
    for a in proto.apis.values():
        name(a.cls)
    for c in proto._conv_cls.values():
        name(c)
    for obj in rt._ctors.values():
        cls = getattr(obj, "cls", None)
        if cls is not None:
            g.ctor(cls)
            d = ty.type_param(cls, "D")
            name(d)
    head = [f"// Generated by fw.hdl.gen.acc: the per-design acc accessors of this",
            "// design (fw-hdl-spec fw_acc.svh): specializations, built-in types",
            "// and constructor factories. Optional: for testing, debug and",
            "// reporting. Registered by static initialization and by init(),",
            "// which also runs the per-package acc packages' init()."]
    return g.emit(pkg_name, head, [acc_package_name(p) for p in packages]), sorted(set(g.skipped))
