// The accumulator (acc_pkg.sv) on RTL pins: acc_class runs the class model
// (fw-hdl-rt-sv, through fw_pin_bridge), acc_rtl the module lowered from it
// (acc_dut, run() lowered into it). The same source (pseudo-random valid
// gaps) and sink (pseudo-random backpressure) drive both, and acc_mon
// prints every transfer at either side with its cycle: the two benches
// print the same lines when the lowering keeps the class model's timing,
// edge for edge.
`include "fw_hdl_macros.svh"

package acc_bench_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;
    import acc_pkg::*;

    // The class bench's top: as acc_pkg::top, with its reset driven from a
    // pin.
    class tb_top extends fw_component;
        `fw_component_utils(tb_top)
        fw_clock_domain clk;
        fw_reset_domain rst;
        fw_input #(bit) rst_i;
        fw_mirror #(fw_rv_if #(bit [7:0]))  inp;
        fw_bundle #(fw_rv_if #(bit [15:0])) outp;
        acc u;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            rst = fw_reset_domain::create("rst", this,
                                          fw_reset_kind::root(fw_reset_kind::SYNC, clk));
            fw_reset_domain::set(this, rst);
            rst_i = fw_input #(bit)::create("rst_i", this);
            inp  = fw_mirror #(fw_rv_if #(bit [7:0]))::create("inp", this);
            outp = fw_bundle #(fw_rv_if #(bit [15:0]))::create("outp", this);
            u = acc::create("u", this);
        endfunction
        virtual function void connect();
            rst.drive(rst_i);
            u.inp.connect_up(inp);
            u.outp.connect_up(outp);
        endfunction
    endclass
endpackage

// Reset for 4 cycles (and cycles 60-63 with +rst2: run() is killed and
// restarted, the crossings emptied); N items 1..N offered with gaps (unless
// +full); the sink's ready pseudo-random (unless +full); the transfers
// printed.
module acc_env(input bit clk, output bit rst,
               input logic in_ready, output bit in_valid, output bit [7:0] in_data,
               input logic out_valid, input logic [15:0] out_data, output bit out_ready);
    localparam int N = 24;
    bit [7:0] lf = 8'h5a, lg = 8'h3c;
    bit       full, rst2;
    int       cyc, sent, got;
    initial begin
        rst = 1;
        full = $test$plusargs("full");
        rst2 = $test$plusargs("rst2");
    end
    always @(posedge clk) begin
        cyc++;
        rst <= cyc < 4 || (rst2 && cyc >= 60 && cyc < 64);
        lf <= {lf[6:0], lf[7] ^ lf[5] ^ lf[4] ^ lf[3]};
        lg <= {lg[6:0], lg[7] ^ lg[5] ^ lg[4] ^ lg[3]};
        if (in_valid && in_ready) begin
            $display("I %0d %0d", cyc, in_data);
            sent++;
        end
        if (out_valid && out_ready) begin
            $display("O %0d %0d", cyc, out_data);
            got++;
        end
        if (!in_valid || in_ready) begin
            if (cyc > 2 && sent < N && (full || lf[0])) begin
                in_valid <= 1;
                in_data  <= 8'(sent + 1);
            end else in_valid <= 0;
        end
        out_ready <= full || lg[1] || lg[4];
        if (cyc == 400) begin
            $display("R sent %0d got %0d", sent, got);
            foreach (fw_hdl_pkg::__fw_rt::diags[i])
                $display("D %s %s", fw_hdl_pkg::__fw_rt::diags[i].id,
                         fw_hdl_pkg::__fw_rt::diags[i].path);
            $finish;
        end
    end
endmodule

module acc_class;
    import fw_hdl_pkg::*;
    import acc_bench_pkg::*;
    bit clk, rst;
    always #5 clk = ~clk;
    bit in_valid, out_ready;
    bit [7:0] in_data;
    logic in_ready, out_valid;
    logic [15:0] out_data;
    tb_top t;
    acc_env env(.*);
    fw_pin_bridge #(bit, "top.clk")             b_clk(.i(clk), .o());
    fw_pin_bridge #(bit, "top.rst_i")           b_rst(.i(rst), .o());
    fw_pin_bridge #(bit, "top.inp.valid")       b_iv(.i(in_valid), .o());
    fw_pin_bridge #(bit [7:0], "top.inp.data")  b_id(.i(in_data), .o());
    fw_pin_bridge #(bit, "top.inp.ready")       b_ir(.i(1'b0), .o(in_ready));
    fw_pin_bridge #(bit, "top.outp.valid")      b_ov(.i(1'b0), .o(out_valid));
    fw_pin_bridge #(bit [15:0], "top.outp.data") b_od(.i(16'h0), .o(out_data));
    fw_pin_bridge #(bit, "top.outp.ready")      b_or(.i(out_ready), .o());
    initial begin
        t = tb_top::create("top", null);
        void'(__fw_rt::elaborate(t));
    end
endmodule

module acc_rtl;
    bit clk, rst;
    always #5 clk = ~clk;
    bit in_valid, out_ready;
    bit [7:0] in_data;
    logic in_ready, out_valid;
    logic [15:0] out_data;
    acc_env env(.*);
    acc_dut dut(.clk(clk), .rst(rst), .inp_valid(in_valid), .inp_ready(in_ready),
                .inp_data(in_data), .outp_valid(out_valid), .outp_ready(out_ready),
                .outp_data(out_data));
endmodule
