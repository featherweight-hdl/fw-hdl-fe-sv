// What is emitted: std's fw_rv_get_ep, its pins connected up to the top's
// mirror (the module's rv pins) and its crossing lowered to the top's
// xg_rsp_* ports (with xg_rsp_wait: comb() reads waiting()).
`include "fw_hdl_macros.svh"

package rvg_emit;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

    class top extends fw_component;
        `fw_component_utils(top)
        fw_clock_domain                     clk;
        fw_reset_domain                     rst;
        fw_mirror #(fw_rv_if #(bit [7:0]))  inp;
        fw_rv_get_ep #(bit [7:0])           xg;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            rst = fw_reset_domain::create("rst", this,
                                          fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_reset_domain::set(this, rst);   // lowering needs one (domains.md)
            inp = fw_mirror #(fw_rv_if #(bit [7:0]))::create("inp", this);
            xg  = fw_rv_get_ep #(bit [7:0])::create("xg", this);
        endfunction
        virtual function void connect();
            xg.pins.connect_up(inp);
        endfunction
    endclass
endpackage
