// The lowered fw_rv_get_ep (rvg_dut, emitted from rvg_emit.sv) against the
// class model. An RTL source offers 1..30 with pseudo-random valid gaps
// (fw-hdl-rt-sv's pin_bridge_rv_tgt.sv); a class run() gets them through
// std's fw_rv_get_ep and blocks two cycles after every fifth.
//
// - rvg_class: the class fw_rv_get_ep on the source's pins.
// - rvg_mixed: the lowered module on the source's pins; its crossing ports
//   go to std's fw_from_sync_ep (the outside of the lowered crossing):
//   xg_rsp_ready is its ready (room), xg_rsp_wait its waiting.
//
// Both print the same: lowering keeps the class model's timing.
`include "fw_hdl_macros.svh"

package rvg_mixed_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

    typedef bit [7:0] byte_t;

    // The get endpoint: fw_rv_get_ep on the pins (rvg_class), or the
    // outside of the lowered one's crossing (rvg_mixed, +lowered).
    class top_c extends fw_component implements fw_run_if;
        `fw_component_utils(top_c)
        fw_clock_domain                   clk;
        fw_mirror #(fw_rv_if #(byte_t))   inp;
        fw_get_if #(byte_t)               g;
        fw_rv_get_ep #(byte_t)            ge;
        fw_from_sync_ep #(byte_t)         xe;
        int                               n_got, bad;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            inp = fw_mirror #(fw_rv_if #(byte_t))::create("inp", this);
            if ($test$plusargs("lowered")) begin
                xe = fw_from_sync_ep #(byte_t)::create("xe", this);
                g  = xe;
            end else begin
                ge = fw_rv_get_ep #(byte_t)::create("g", this);
                g  = ge;
            end
        endfunction
        virtual function void connect();
            if (xe != null) xe.pins.connect_up(inp);
            else            ge.pins.connect_up(inp);
        endfunction
        virtual task run();
            byte_t d;
            for (int i = 1; i <= 30; i++) begin
                g.get(d);
                if (d != byte_t'(i)) bad++;
                n_got++;
                if (i % 5 == 0) repeat (2) fw_clock_domain::tick(this);
            end
        endtask
    endclass
endpackage

// The RTL source and its counters.
module rvg_src(input bit clk, input logic ready, output bit valid,
               output rvg_mixed_pkg::byte_t data, input rvg_mixed_pkg::top_c t);
    bit [7:0] lf = 8'h5a;
    int       cyc, sent, stall, low;
    always @(posedge clk) begin
        cyc++;
        lf <= {lf[6:0], lf[7] ^ lf[5] ^ lf[4] ^ lf[3]};
        if (cyc > 2 && !ready) low++;
        if (valid && ready) sent++;
        if (valid && !ready) stall++;
        if (!valid || ready) begin
            if (sent < 30 && lf[0]) begin
                valid <= 1;
                data  <= rvg_mixed_pkg::byte_t'(sent + 1);
            end else valid <= 0;
        end
        if (cyc == 150) begin
            $display("R sent %0d got %0d bad %0d", sent, t.n_got, t.bad);
            $display("R ready low %0d stall %0d", low, stall);
            foreach (fw_hdl_pkg::__fw_rt::diags[i])
                $display("D %s %s", fw_hdl_pkg::__fw_rt::diags[i].id,
                         fw_hdl_pkg::__fw_rt::diags[i].path);
            $finish;
        end
    end
endmodule

module rvg_class;
    import fw_hdl_pkg::*;
    import rvg_mixed_pkg::*;
    bit clk;
    always #5 clk = ~clk;
    bit valid, ready;
    byte_t data;
    top_c t;
    rvg_src src(.clk(clk), .ready(ready), .valid(valid), .data(data), .t(t));
    fw_pin_bridge #(bit, "top.clk")         b_clk(.i(clk), .o());
    fw_pin_bridge #(bit, "top.inp.valid")   b_v(.i(valid), .o());
    fw_pin_bridge #(byte_t, "top.inp.data") b_d(.i(data), .o());
    fw_pin_bridge #(bit, "top.inp.ready")   b_r(.i(1'b0), .o(ready));
    initial begin
        t = top_c::create("top", null);
        void'(__fw_rt::elaborate(t));
    end
endmodule

module rvg_mixed;
    import fw_hdl_pkg::*;
    import rvg_mixed_pkg::*;
    bit clk;
    always #5 clk = ~clk;
    bit valid;
    logic ready;
    byte_t data;
    logic x_valid;
    logic [7:0] x_data;
    bit x_ready, x_wait;
    top_c t;
    rvg_src src(.clk(clk), .ready(ready), .valid(valid), .data(data), .t(t));
    rvg_dut dut(.inp_valid(valid), .inp_ready(ready), .inp_data(data),
                .xg_rsp_valid(x_valid), .xg_rsp_ready(x_ready), .xg_rsp_data(x_data),
                .xg_rsp_wait(x_wait));
    fw_pin_bridge #(bit, "top.clk")         b_clk(.i(clk), .o());
    fw_pin_bridge #(bit, "top.inp.valid")   b_v(.i(x_valid), .o());
    fw_pin_bridge #(byte_t, "top.inp.data") b_d(.i(x_data), .o());
    fw_pin_bridge #(bit, "top.inp.ready")   b_r(.i(1'b0), .o(x_ready));
    fw_pin_bridge #(bit, "top.xe.waiting")  b_w(.i(1'b0), .o(x_wait));
    initial begin
        t = top_c::create("top", null);
        void'(__fw_rt::elaborate(t));
    end
endmodule
