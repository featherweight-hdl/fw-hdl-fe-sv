"""fw.hdl.gen.acc: acc accessors (fw-hdl-spec fw_acc.svh) per package and
per design. End to end (compiled into rt-sv, the netlist compared with the
expected one, unmasked) it runs in rt-sv's conformance runner."""
import pytest

from fw.hdl.fe.sv import elaborate
from fw.hdl.fe.sv.api import spec_dir
from fw.hdl.gen.acc import acc_package_name, gen_acc_design, gen_acc_package

PKGS = ["fw_hdl_pkg", "scenario"]


def _rt(name: str):
    try:
        d = spec_dir() / "conformance" / name
    except Exception:
        pytest.skip("no fw-hdl-spec")
    r = elaborate([str(d / "top.sv")], top="scenario::top",
                  incdirs=[str(d), str(d.parent / "_lib")])
    assert r.rt is not None
    return r.rt


def test_package_names_components_params():
    rt = _rt("ctor_choice")
    sv, skipped = gen_acc_package(rt.comp, "scenario")
    assert skipped == []
    assert acc_package_name("scenario") == "scenario_acc"
    assert "package scenario_acc;" in sv
    # self-registering, and init() idempotent
    assert "function automatic void init();" in sv and "if (m_init) return;" in sv
    assert "bit m_static_init = init_static();" in sv
    # names, component classes with their depth
    assert 'fw_hdl_pkg::fw_acc_component_of #(scenario::holder)::register("holder", 3);' in sv
    assert "extends fw_hdl_pkg::fw_acc_value_of #(scenario::impl_a);" in sv
    # a class-local params_t: field by field; a factory by its realization's name
    assert "extends fw_hdl_pkg::fw_acc_value_of #(scenario::holder::params_t);" in sv
    assert "fw_hdl_pkg::fw_acc_ctor_names #(scenario::api)::text(v.h)" in sv
    assert '$sformatf("%0d", {v.depth})' in sv
    assert "%p" not in sv and "__fw_rt" not in sv     # only the spec's API


def test_design_factories_and_specializations():
    rt = _rt("ctor_choice")
    sv, _ = gen_acc_design(rt, "scenario_top_acc", PKGS)
    assert "scenario_acc::init();" in sv and "fw_hdl_pkg_acc::init();" in sv
    assert ('fw_hdl_pkg::fw_acc_ctor_names #(scenario::api)::add('
            'fw_hdl_pkg::fw_ctor_of #(scenario::api, scenario::impl_b)::get(), "impl_b");') in sv
    # covered by scenario_acc: not repeated
    assert "fw_acc_value_of #(scenario::holder::params_t)" not in sv
    rt = _rt("proto_xtor_param")
    sv, _ = gen_acc_design(rt, "scenario_top_acc", PKGS)
    assert "scenario::rv_init_xtor #(8)" in sv and "scenario::rv_init_xtor #(16)" in sv
    assert 'return "rv_init_xtor#(16)";' in sv
    assert "%p" not in sv and "__fw_rt" not in sv


def test_domain_values():
    rt = _rt("dom_pin")
    sv, _ = gen_acc_package(rt.comp, "fw_hdl_pkg")
    # a kind's params: domain handles as paths
    assert "extends fw_hdl_pkg::fw_acc_value_of #(fw_hdl_pkg::fw_clock_kind::params_t);" in sv
    assert "fw_hdl_pkg::fw_acc::path(a[i])" in sv
    assert 'return "fw_clock_kind";' in sv
    assert "__fw" not in sv.replace("__fw_acc_", "")    # no internal names


def test_extern_param_literals():
    rt = _rt("extern_map")
    sv, _ = gen_acc_design(rt, "scenario_top_acc", PKGS)
    # an extern parameter's value: SV literal text
    assert "virtual function string literal(int v);" in sv
