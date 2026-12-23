module tb;
  import mini_types_pkg::*;
  bit clk, rst = 1; int n, cyc; logic iv, ir, ov, ordy; it_t id, od; string s;
  mini dut (.clk(clk), .rst(rst), .s_i_valid(iv), .s_i_ready(ir), .s_i_data(id),
    .k_o_valid(ov), .k_o_ready(ordy), .k_o_data(od));
  int sent;
  always #5 clk = !clk;
  assign iv = !rst && sent < 4; assign id = 16'(sent); assign ordy = cyc[0];
  always_ff @(posedge clk) begin
    cyc <= cyc + 1; if (cyc == 3) rst <= 0;
    if (iv && ir) sent <= sent + 1;
    if (!rst && ov && ordy) begin s = {s, $sformatf(" %h", od)}; n <= n + 1; end
    if (n == 4) begin $display("items%s", s); $finish; end
    if (cyc == 200) begin $display("HANG%s", s); $finish; end
  end
endmodule
