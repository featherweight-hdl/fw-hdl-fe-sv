module mini import mini_types_pkg::*; (
  input logic clk, input logic rst,
  input logic s_i_valid, output logic s_i_ready, input it_t s_i_data,
  output logic k_o_valid, input logic k_o_ready, output it_t k_o_data);
  rv_if #(.T(it_t), .PUT_TASK(0)) a (clk, rst);
  rv_if #(.T(it_t)) b (clk, rst);
  rv_if #(.T(it_t)) c (clk, rst);
  rv_if #(.T(it_t), .GET_TASK(0)) d (clk, rst);
  assign a.valid = s_i_valid; assign a.data = s_i_data; assign s_i_ready = a.ready;
  assign k_o_valid = d.valid; assign k_o_data = d.data; assign d.ready = k_o_ready;
  src s (.clk(clk), .rst(rst), .i(a), .o(b));
  mid m (.clk(clk), .rst(rst), .i(b), .o(c));
  snk k (.clk(clk), .rst(rst), .i(c), .o(d));
endmodule
