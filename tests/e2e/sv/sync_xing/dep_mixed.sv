// Depth-2 crossings: dep_pkg's owner dep_xc as a class (dep_class) and
// lowered (dep_mixed, +lowered: the module dep_dut from dep_emit.sv, its
// crossing ports on std's fw_to_sync_ep / fw_from_sync_ep of depth 2).
// The putter puts 1..8 back to back; the getter gets with gaps, so the
// queues fill. Both print the edges each put and get returned at: the
// same, since the queues, outside the lowered module, keep their depth.
`include "fw_hdl_macros.svh"

module dep_report(input bit clk, input dep_pkg::top_c t);
    int cyc;
    always @(posedge clk) begin
        cyc++;
        if (cyc == 60) begin
            string s = "R put";
            foreach (t.p.at[i]) s = {s, $sformatf(" %0d", t.p.at[i])};
            $display("%s", s);
            s = "R get";
            foreach (t.g.at[i]) s = {s, $sformatf(" %0d", t.g.at[i])};
            $display("%s bad %0d", s, t.g.bad);
            foreach (fw_hdl_pkg::__fw_rt::diags[i])
                $display("D %s %s", fw_hdl_pkg::__fw_rt::diags[i].id,
                         fw_hdl_pkg::__fw_rt::diags[i].path);
            $finish;
        end
    end
endmodule

module dep_class;
    import fw_hdl_pkg::*;
    import dep_pkg::*;
    bit clk;
    always #5 clk = ~clk;
    top_c t;
    dep_report rep(.clk(clk), .t(t));
    fw_pin_bridge #(bit, "top.clk") b_clk(.i(clk), .o());
    initial begin
        t = top_c::create("top", null);
        void'(__fw_rt::elaborate(t));
    end
endmodule

module dep_mixed;
    import fw_hdl_pkg::*;
    import dep_pkg::*;
    bit clk;
    always #5 clk = ~clk;
    logic  q_valid, q_ready, s_valid, s_ready;
    byte_t q_data;
    logic [7:0] s_data;
    top_c t;
    dep_report rep(.clk(clk), .t(t));
    dep_dut dut(.u_reqs_valid(q_valid), .u_reqs_ready(q_ready), .u_reqs_data(q_data),
                .u_rsps_valid(s_valid), .u_rsps_ready(s_ready), .u_rsps_data(s_data));
    fw_pin_bridge #(bit, "top.clk")         b_clk(.i(clk), .o());
    fw_pin_bridge #(bit, "top.q.valid")     b_qv(.i(1'b0), .o(q_valid));
    fw_pin_bridge #(byte_t, "top.q.data")   b_qd(.i(8'd0), .o(q_data));
    fw_pin_bridge #(bit, "top.q.ready")     b_qr(.i(q_ready), .o());
    fw_pin_bridge #(bit, "top.s.valid")     b_sv(.i(s_valid), .o());
    fw_pin_bridge #(byte_t, "top.s.data")   b_sd(.i(s_data), .o());
    fw_pin_bridge #(bit, "top.s.ready")     b_sr(.i(1'b0), .o(s_ready));
    initial begin
        t = top_c::create("top", null);
        void'(__fw_rt::elaborate(t));
    end
endmodule
