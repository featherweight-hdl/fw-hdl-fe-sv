// X1.3e: a per-cycle block on wires, for EmitSV's block_engines (XLS builds
// `bacc`; the emitted module wraps it). y holds the sum of a while en is set.
`include "fw_hdl_macros.svh"

package bacc_pkg;
    import fw_hdl_pkg::*;

    class bacc extends fw_component implements fw_step_if;
        `fw_component_utils(bacc)
        fw_input  #(bit)       en;
        fw_input  #(bit [7:0]) a;
        fw_output #(bit [7:0]) y;

        virtual function void build();
            en = fw_input  #(bit)::create("en", this);
            a  = fw_input  #(bit [7:0])::create("a", this);
            y  = fw_output #(bit [7:0])::create("y", this);
        endfunction

        virtual function void step();
            if (en.read())
                y.write(y.read() + a.read());
        endfunction
    endclass

    class top extends fw_component;
        `fw_component_utils(top)
        fw_input  #(bit)       en;
        fw_input  #(bit [7:0]) a;
        fw_output #(bit [7:0]) y;
        bacc                   u;
        fw_clock_domain        clk;
        fw_reset_domain        rst;
        fw_input #(bit)        reset;
        virtual function void build();
            super.build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            rst = fw_reset_domain::create("rst", this,
                                          fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_clock_domain::set(this, clk);
            fw_reset_domain::set(this, rst);
            reset = fw_input #(bit)::create("reset", this);
            en = fw_input  #(bit)::create("en", this);
            a  = fw_input  #(bit [7:0])::create("a", this);
            y  = fw_output #(bit [7:0])::create("y", this);
            u  = bacc::create("u", this);
        endfunction
        virtual function void connect();
            super.connect();
            rst.drive(reset);
            u.en.connect(en);
            u.a.connect(a);
            y.connect(u.y);
        endfunction
    endclass
endpackage
