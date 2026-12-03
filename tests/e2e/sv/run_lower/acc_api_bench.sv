// The API-port accumulator (acc_api_pkg.sv) on RTL pins: acc_api_class runs
// the class model (fw-hdl-rt-sv: acc_api behind std's fw_rv_get_ep and
// fw_rv_initiator, through fw_pin_bridge), acc_api_rtl the module lowered
// from acc_api_pkg::top (acc_api_dut). The same source (pseudo-random valid
// gaps) and sink (pseudo-random backpressure) drive both, and acc_api_env
// prints every transfer with its cycle: the two print the same lines when
// the lowering keeps the class model's timing, edge for edge.
`include "fw_hdl_macros.svh"

package acc_api_bench_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;
    import acc_api_pkg::*;

    // The class bench's top: as acc_api_pkg::top, with u's ports bound to
    // std's pin endpoints and the reset driven from a pin.
    class tb_top extends fw_component;
        `fw_component_utils(tb_top)
        fw_clock_domain clk;
        fw_reset_domain rst;
        fw_input #(bit) rst_i;
        fw_mirror #(fw_rv_if #(acc_req_t)) req;
        fw_bundle #(fw_rv_if #(acc_rsp_t)) rsp;
        fw_rv_get_ep #(acc_req_t)          u_req;
        fw_rv_initiator #(acc_rsp_t)       u_rsp;
        acc_api u;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
`ifdef ACC_ASYNC
            rst = fw_reset_domain::create("rst", this, fw_reset_kind::root(fw_reset_kind::ASYNC, clk));
`else
            rst = fw_reset_domain::create("rst", this, fw_reset_kind::root(fw_reset_kind::SYNC, clk));
`endif
            fw_reset_domain::set(this, rst);
            rst_i = fw_input #(bit)::create("rst_i", this);
            req   = fw_mirror #(fw_rv_if #(acc_req_t))::create("req", this);
            rsp   = fw_bundle #(fw_rv_if #(acc_rsp_t))::create("rsp", this);
            u_req = fw_rv_get_ep #(acc_req_t)::create("u_req", this);
            u_rsp = fw_rv_initiator #(acc_rsp_t)::create("u_rsp", this);
            fw_param_override #(acc_api::params_t)::set(this, "u", acc_api::mk_params(`ACC_K));
            u = acc_api::create("u", this);
        endfunction
        virtual function void connect();
            rst.drive(rst_i);
            u_req.pins.connect_up(req);
            u_rsp.pins.connect_up(rsp);
            u.req.connect(u_req.t);
            u.rsp.connect(u_rsp.t);
        endfunction
    endclass
endpackage

// Reset for 4 cycles (and cycles 60-63 with +rst2); with +rstneg the reset
// changes at the falling clock edge (asynchronously to the rising edge the
// design runs on), so the first rising edge after deassert is the check.
// N requests offered with gaps (unless +full), every 5th with clr; the
// sink's ready pseudo-random (unless +full); the transfers printed.
module acc_api_env(input bit clk, output bit rst,
                   input logic in_ready, output bit in_valid,
                   output acc_api_pkg::acc_req_t in_data,
                   input logic out_valid, input acc_api_pkg::acc_rsp_t out_data,
                   output bit out_ready);
    localparam int N = 24;
    bit [7:0] lf = 8'h5a, lg = 8'h3c;
    bit       full, rst2, rstneg;
    int       cyc, sent, got;
    initial begin
        rst = 1;
        full = $test$plusargs("full");
        rst2 = $test$plusargs("rst2");
        rstneg = $test$plusargs("rstneg");
    end
    function automatic bit rst_at(int c);
        return c < 4 || (rst2 && c >= 60 && c < 64);
    endfunction
    always @(negedge clk)
        if (rstneg) rst <= rst_at(cyc);
    always @(posedge clk) begin
        cyc++;
        if (!rstneg) rst <= rst_at(cyc);
        lf <= {lf[6:0], lf[7] ^ lf[5] ^ lf[4] ^ lf[3]};
        lg <= {lg[6:0], lg[7] ^ lg[5] ^ lg[4] ^ lg[3]};
        if (in_valid && in_ready) begin
            $display("I %0d %0d %0d", cyc, in_data.clr, in_data.d);
            sent++;
        end
        if (out_valid && out_ready) begin
            $display("O %0d %0d %0d", cyc, out_data.sum, out_data.n);
            got++;
        end
        if (!in_valid || in_ready) begin
            if (cyc > 2 && sent < N && (full || lf[0])) begin
                in_valid   <= 1;
                in_data.d   <= 8'(sent + 1);
                in_data.clr <= (sent % 5) == 4;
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

module acc_api_class;
    import fw_hdl_pkg::*;
    import acc_api_pkg::*;
    import acc_api_bench_pkg::*;
    bit clk, rst;
    always #5 clk = ~clk;
    bit in_valid, out_ready;
    acc_req_t in_data;
    logic in_ready, out_valid;
    acc_rsp_t out_data;
    tb_top t;
    acc_api_env env(.*);
    fw_pin_bridge #(bit, "top.clk")             b_clk(.i(clk), .o());
    fw_pin_bridge #(bit, "top.rst_i")           b_rst(.i(rst), .o());
    fw_pin_bridge #(bit, "top.req.valid")       b_iv(.i(in_valid), .o());
    fw_pin_bridge #(acc_req_t, "top.req.data")  b_id(.i(in_data), .o());
    fw_pin_bridge #(bit, "top.req.ready")       b_ir(.i(1'b0), .o(in_ready));
    fw_pin_bridge #(bit, "top.rsp.valid")       b_ov(.i(1'b0), .o(out_valid));
    fw_pin_bridge #(acc_rsp_t, "top.rsp.data")  b_od(.i('0), .o(out_data));
    fw_pin_bridge #(bit, "top.rsp.ready")       b_or(.i(out_ready), .o());
    initial begin
        t = tb_top::create("top", null);
        void'(__fw_rt::elaborate(t));
    end
endmodule

module acc_api_rtl;
    import acc_api_pkg::*;
    bit clk, rst;
    always #5 clk = ~clk;
    bit in_valid, out_ready;
    acc_req_t in_data;
    logic in_ready, out_valid;
    acc_rsp_t out_data;
    acc_api_env env(.*);
    acc_api_dut dut(.clk(clk),
`ifdef ACC_RST_LOW
                    .rst_n(!rst),
`else
                    .rst(rst),
`endif
                    .u_req_valid(in_valid), .u_req_ready(in_ready), .u_req_data(in_data),
                    .u_rsp_valid(out_valid), .u_rsp_ready(out_ready), .u_rsp_data(out_data));
endmodule
