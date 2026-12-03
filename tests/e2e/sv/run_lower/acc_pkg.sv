// The accumulator of fw-hdl's run-lowering-plan.md (§1, P2/P3): run() gets
// a byte from `beats`, adds it to `sum` three times in a for loop (through
// a package function), and puts the new sum on `res`. step() and comb()
// are the pin side, as std's fw_rv_target and fw_rv_initiator: ready while
// run() waits in its get, the result offered while its put waits.
//
// ACC_N passes (3 by default). ACC_TICK puts `tick(this)` in the loop (a
// cycle per pass), ACC_TICK2 `tick(this, 2)` after it as well, ACC_TICKC=n a
// tick after every n passes but the last (as fw_des's rounds_per_cycle);
// ACC_PERM makes mix() a table-driven permutation and table lookup, as
// DES's functions are; ACC_RESET resets sum in reset_state(). With fw-hdl-fe-sv's lower_run, run() is
// lowered into the module; top is the lowering top.
`include "fw_hdl_macros.svh"
`ifndef ACC_N
`define ACC_N 3
`endif
package acc_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

`ifdef ACC_PERM
    // As DES's des_pc2 and S-boxes: a bit permutation from a table, in a
    // for loop, and a table read at a run-time index.
    localparam bit [3:0] PERM_T [16] = '{3, 14, 7, 0, 9, 12, 5, 10, 1, 15, 6, 2, 13, 4, 11, 8};
    localparam bit [7:0] SB_T [16] = '{8'h63, 8'h7c, 8'h77, 8'h7b, 8'hf2, 8'h6b, 8'h6f, 8'hc5,
                                       8'h30, 8'h01, 8'h67, 8'h2b, 8'hfe, 8'hd7, 8'hab, 8'h76};

    function automatic bit [15:0] mix(bit [15:0] a, bit [7:0] d);
        bit [15:0] p;
        for (int i = 0; i < 16; i++)
            p[15 - i] = a[15 - PERM_T[i]];
        return p ^ {SB_T[d[3:0]], d};
    endfunction
`else
    function automatic bit [15:0] mix(bit [15:0] a, bit [7:0] d);
        return a + {8'h0, d};
    endfunction
`endif

`ifdef ACC_RESET
    class acc extends fw_component implements fw_run_if, fw_comb_if, fw_step_if,
                                              fw_reset_state_if;
`else
    class acc extends fw_component implements fw_run_if, fw_comb_if, fw_step_if;
`endif
        `fw_component_utils(acc)
        fw_mirror #(fw_rv_if #(bit [7:0]))  inp;
        fw_bundle #(fw_rv_if #(bit [15:0])) outp;
        fw_from_sync #(bit [7:0])  beats;
        fw_to_sync #(bit [15:0])   res;
        bit [15:0] sum;
        virtual function void build();
            inp   = fw_mirror #(fw_rv_if #(bit [7:0]))::create("inp", this);
            outp  = fw_bundle #(fw_rv_if #(bit [15:0]))::create("outp", this);
            beats = fw_from_sync #(bit [7:0])::create("beats", this);
            res   = fw_to_sync #(bit [15:0])::create("res", this);
        endfunction
        virtual task run();
            bit [7:0] d;
            bit [15:0] y;
            forever begin
                beats.get(d);
                y = sum;
                for (int i = 0; i < `ACC_N; i++) begin
                    y = mix(y, d);
`ifdef ACC_TICK
                    fw_clock_domain::tick(this);
`endif
`ifdef ACC_TICK2
                    fw_clock_domain::tick(this, 2);
`endif
`ifdef ACC_TICKC
                    // as fw_des: a cycle after every ACC_TICKC passes but the last
                    if ((i + 1) % `ACC_TICKC == 0 && i != `ACC_N - 1)
                        fw_clock_domain::tick(this);
`endif
                end
                sum = y;
                res.put(y);
            end
        endtask
`ifdef ACC_RESET
        // run()'s field, reset by reset_state() (D2: only then)
        virtual function void reset_state();
            sum = 16'h1234;
        endfunction
`endif
        virtual function void comb();
            inp.ready.write(beats.waiting());
            outp.valid.write(res.valid());
            outp.data.write(res.peek());
        endfunction
        virtual function void step();
            bit [15:0] t;
            if (inp.valid.read() && inp.ready.read()) void'(beats.give(inp.data.read()));
            if (outp.valid.read() && outp.ready.read()) void'(res.take(t));
        endfunction
    endclass

    class top extends fw_component;
        `fw_component_utils(top)
        fw_clock_domain clk;
        fw_reset_domain rst;
        fw_mirror #(fw_rv_if #(bit [7:0]))  inp;
        fw_bundle #(fw_rv_if #(bit [15:0])) outp;
        acc u;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            rst = fw_reset_domain::create("rst", this,
                                          fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_reset_domain::set(this, rst);
            inp  = fw_mirror #(fw_rv_if #(bit [7:0]))::create("inp", this);
            outp = fw_bundle #(fw_rv_if #(bit [15:0]))::create("outp", this);
            u = acc::create("u", this);
        endfunction
        virtual function void connect();
            u.inp.connect_up(inp);
            u.outp.connect_up(outp);
        endfunction
    endclass
endpackage
