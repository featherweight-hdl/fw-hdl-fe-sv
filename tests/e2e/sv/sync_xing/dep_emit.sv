// What is emitted: dep_xc (dep_mixed.sv's crossing owner) with depth-2
// crossings; they are lowered to the top's u_reqs_* / u_rsps_* ports.
`include "fw_hdl_macros.svh"

package dep_emit;
    import fw_hdl_pkg::*;
    import dep_pkg::*;

    class top extends fw_component;
        `fw_component_utils(top)
        fw_clock_domain clk;
        fw_reset_domain rst;
        dep_xc          u;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            rst = fw_reset_domain::create("rst", this,
                                          fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_reset_domain::set(this, rst);   // lowering needs one (domains.md)
            u = dep_xc::create("u", this);
        endfunction
    endclass
endpackage
