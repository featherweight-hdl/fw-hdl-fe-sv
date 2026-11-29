// A notify crossing: ntf_pkg's owner ntf as a class (ntf_class) and lowered
// (ntf_mixed, +lowered: the module ntf_dut from ntf_emit.sv, its crossing
// ports on std's fw_sync_notify_ep). Both print each item with the edge
// the subscriber got it at: the same, since the endpoint gives at the edge
// the lowered owner gave (N2).
`include "fw_hdl_macros.svh"

module ntf_report(input bit clk, input ntf_pkg::top_c t);
    int cyc;
    always @(posedge clk) begin
        cyc++;
        if (cyc == 20) begin
            $display("%s", t.s.s);
            foreach (fw_hdl_pkg::__fw_rt::diags[i])
                $display("D %s %s", fw_hdl_pkg::__fw_rt::diags[i].id,
                         fw_hdl_pkg::__fw_rt::diags[i].path);
            $finish;
        end
    end
endmodule

module ntf_class;
    import fw_hdl_pkg::*;
    import ntf_pkg::*;
    bit clk;
    always #5 clk = ~clk;
    top_c t;
    ntf_report rep(.clk(clk), .t(t));
    fw_pin_bridge #(bit, "top.clk") b_clk(.i(clk), .o());
    initial begin
        t = top_c::create("top", null);
        void'(__fw_rt::elaborate(t));
    end
endmodule

module ntf_mixed;
    import fw_hdl_pkg::*;
    import ntf_pkg::*;
    bit clk;
    always #5 clk = ~clk;
    logic       n_valid;
    logic [7:0] n_data;
    top_c t;
    ntf_report rep(.clk(clk), .t(t));
    ntf_dut dut(.clk(clk), .u_seen_valid(n_valid), .u_seen_data(n_data));
    fw_pin_bridge #(bit, "top.clk")          b_clk(.i(clk), .o());
    fw_pin_bridge #(bit, "top.nv")           b_nv(.i(n_valid), .o());
    fw_pin_bridge #(byte_t, "top.nd")        b_nd(.i(n_data), .o());
    initial begin
        t = top_c::create("top", null);
        void'(__fw_rt::elaborate(t));
    end
endmodule
