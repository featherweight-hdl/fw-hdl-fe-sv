// P6 (run-lowering-plan.md): a run() calling an API task through a port
// bound to another component's export. `inc_srv` is a transactor-shaped
// callee: its `inc` task only hands `a` to the sync code and waits for the
// answer, through two crossings (as fw-proto-wb's wb_initiator::access);
// `step()` answers a+1. `caller` calls `inc` through `p` and puts each
// answer through `out` (a std put port, unbound: pins at the lowering top).
// `top` binds `c.p` to `s.t`. Lowering inlines `inc` into caller's run()
// down to its crossings.
`include "fw_hdl_macros.svh"
package p6_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

    interface class inc_if;
        pure virtual task inc(input bit [7:0] a, output bit [7:0] d);
    endclass

    class inc_srv extends fw_component implements inc_if, fw_step_if;
        `fw_component_utils(inc_srv)
        fw_export    #(inc_if)    t;
        fw_to_sync   #(bit [7:0]) reqs;
        fw_from_sync #(bit [7:0]) rsps;
        virtual function void build();
            t    = fw_export    #(inc_if)   ::create("t", this);
            reqs = fw_to_sync   #(bit [7:0])::create("reqs", this);
            rsps = fw_from_sync #(bit [7:0])::create("rsps", this);
        endfunction
        virtual task inc(input bit [7:0] a, output bit [7:0] d);
            reqs.put(a);
            rsps.get(d);
        endtask
        virtual function void step();
            bit [7:0] r;
            if (reqs.valid() && rsps.ready()) begin
                void'(reqs.take(r));
                void'(rsps.give(r + 8'd1));
            end
        endfunction
    endclass

    class caller extends fw_component implements fw_run_if;
        `fw_component_utils(caller)
        fw_port #(inc_if)               p;
        fw_port #(fw_put_if #(bit [7:0])) out;
        virtual function void build();
            p   = fw_port #(inc_if)::create("p", this);
            out = fw_port #(fw_put_if #(bit [7:0]))::create("out", this);
        endfunction
        virtual task run();
            inc_if                i = p.get_if();
            fw_put_if #(bit [7:0]) o = out.get_if();
            bit [7:0] x = 8'd0;
            forever begin
                bit [7:0] y;
                i.inc(x, y);
                o.put(y);
                x = y;
            end
        endtask
    endclass

    class top extends fw_component;
        `fw_component_utils(top)
        fw_clock_domain clk;
        fw_reset_domain rst;
        caller  c;
        inc_srv s;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            rst = fw_reset_domain::create("rst", this, fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_reset_domain::set(this, rst);
            c = caller::create("c", this);
            s = inc_srv::create("s", this);
        endfunction
        virtual function void connect();
            c.p.connect(s.t);
        endfunction
    endclass
endpackage
