// What is emitted: std's fw_rv_initiator, its pins connected up to the
// top's bundle (the module's rv pins) and its crossing lowered to the
// top's xi_req_* ports.
`include "fw_hdl_macros.svh"

package rvi_emit;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

    class top extends fw_component;
        `fw_component_utils(top)
        fw_clock_domain                     clk;
        fw_reset_domain                     rst;
        fw_bundle #(fw_rv_if #(bit [7:0]))  out;
        fw_rv_initiator #(bit [7:0])        xi;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            rst = fw_reset_domain::create("rst", this,
                                          fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_reset_domain::set(this, rst);   // lowering needs one (domains.md)
            out = fw_bundle #(fw_rv_if #(bit [7:0]))::create("out", this);
            xi  = fw_rv_initiator #(bit [7:0])::create("xi", this);
        endfunction
        virtual function void connect();
            xi.pins.connect_up(out);
        endfunction
    endclass
endpackage
