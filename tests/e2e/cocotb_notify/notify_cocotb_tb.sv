// The notify core (test_sync_xing_emit.py NOTIFY) alone, for its cocotb
// bridge: no interface or shell.
module notify_cocotb_tb(input logic clk, input logic rst, output logic [7:0] cnt);
    logic       seen_valid;
    logic [7:0] seen_data;
    own_xtor_core core(.clk(clk), .rst(rst), .seen_valid(seen_valid),
                       .seen_data(seen_data), .cnt(cnt));
endmodule
