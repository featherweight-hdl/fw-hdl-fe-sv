// The lowered fw_rv_initiator (rvi_dut, emitted from rvi_emit.sv) in a
// mixed simulation: its crossing ports are driven by the task side, here
// std's class fw_rv_initiator through fw_pin_bridge, whose run() puts
// 1..20; its rv pins go to the RTL target of fw-hdl-rt-sv's
// pin_bridge_rv.sv (a stalling comb ready). The class-only bench there
// gives the same results: lowering keeps the class model's timing.
// +always_ready: the target never stalls, so one item moves per cycle.
`include "fw_hdl_macros.svh"

package rvi_mixed_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

    typedef bit [7:0] byte_t;

    class top_c extends fw_component implements fw_run_if;
        `fw_component_utils(top_c)
        fw_clock_domain                   clk;
        fw_bundle #(fw_rv_if #(byte_t))   q;      // to the module's xi_req_*
        fw_rv_initiator #(byte_t)         xi;
        int                               n_done;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            q  = fw_bundle #(fw_rv_if #(byte_t))::create("q", this);
            xi = fw_rv_initiator #(byte_t)::create("xi", this);
        endfunction
        virtual function void connect();
            xi.pins.connect_up(q);
        endfunction
        virtual task run();
            for (int i = 1; i <= 20; i++) begin
                xi.put(byte_t'(i));
                n_done++;
            end
        endtask
    endclass
endpackage

module rvi_mixed;
    import fw_hdl_pkg::*;
    import rvi_mixed_pkg::*;

    bit clk;
    always #5 clk = ~clk;

    bit       q_valid, q_ready;
    byte_t    q_data;
    logic     valid, ready;
    logic [7:0] data;
    bit [3:0] rc;                          // RTL stall pattern
    int       cyc, got, first, last, stall, drops, bad;
    top_c     t;

    bit       always_ready = $test$plusargs("always_ready");
    assign ready = always_ready || ((rc != 4'd3) && (rc != 4'd7) && (rc != 4'd8));

    rvi_dut dut(.out_valid(valid), .out_ready(ready), .out_data(data),
                .xi_req_valid(q_valid), .xi_req_ready(q_ready), .xi_req_data(q_data));

    fw_pin_bridge #(bit, "top.clk")       b_clk(.i(clk), .o());
    fw_pin_bridge #(bit, "top.q.valid")   b_v(.i(1'b0), .o(q_valid));
    fw_pin_bridge #(byte_t, "top.q.data") b_d(.i(8'd0), .o(q_data));
    fw_pin_bridge #(bit, "top.q.ready")   b_r(.i(q_ready), .o());

    initial begin
        t = top_c::create("top", null);
        void'(__fw_rt::elaborate(t));
    end

    always @(posedge clk) begin
        cyc++;
        rc <= rc + 4'd1;
        if (valid) begin
            if (got == 0 && first == 0) first = cyc;
            if (!ready) stall++;
            else begin
                if (data != byte_t'(got + 1)) bad++;
                got++;
                last = cyc;
            end
        end else if (got > 0 && got < 20) drops++;
        if (cyc == 40) begin
            $display("R got %0d span %0d stall %0d drops %0d bad %0d", got,
                     last - first + 1, stall, drops, bad);
            $display("R done %0d", t.n_done);
            foreach (__fw_rt::diags[i]) $display("D %s %s", __fw_rt::diags[i].id, __fw_rt::diags[i].path);
            $finish;
        end
    end
endmodule
