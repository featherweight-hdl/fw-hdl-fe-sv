// src s -> duo x (stream 0) -> snk k; stream 1 of x is on the pins
module mini import mini_types_pkg::*; (
  input logic clk, input logic rst,
  input logic s_i_valid, output logic s_i_ready, input it_t s_i_data,
  input logic x_i1_valid, output logic x_i1_ready, input it_t x_i1_data,
  output logic x_o1_valid, input logic x_o1_ready, output it_t x_o1_data,
  output logic k_o_valid, input logic k_o_ready, output it_t k_o_data);
  rv_if #(.T(it_t), .PUT_TASK(0)) a (clk, rst);
  rv_if #(.T(it_t)) b (clk, rst);
  rv_if #(.T(it_t)) c (clk, rst);
  rv_if #(.T(it_t), .GET_TASK(0)) d (clk, rst);
  rv_if #(.T(it_t), .PUT_TASK(0)) e (clk, rst);
  rv_if #(.T(it_t), .GET_TASK(0)) f (clk, rst);
  assign a.valid = s_i_valid; assign a.data = s_i_data; assign s_i_ready = a.ready;
  assign k_o_valid = d.valid; assign k_o_data = d.data; assign d.ready = k_o_ready;
  assign e.valid = x_i1_valid; assign e.data = x_i1_data; assign x_i1_ready = e.ready;
  assign x_o1_valid = f.valid; assign x_o1_data = f.data; assign f.ready = x_o1_ready;
  src s (.clk(clk), .rst(rst), .i(a), .o(b));
  duo x (.clk(clk), .rst(rst), .i0(b), .i1(e), .o0(c), .o1(f));
  snk k (.clk(clk), .rst(rst), .i(c), .o(d));
endmodule
