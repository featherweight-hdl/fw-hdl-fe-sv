module src (input logic clk, input logic rst, rv_if.cons i, rv_if.prod o);
  import mini_types_pkg::*;
  always_ff @(posedge clk)
    if (!rst && i.has && o.room) begin : fwd
      o.load('{v: i.item.v + 16'd1}); i.pop();
    end
endmodule
module snk (input logic clk, input logic rst, rv_if.cons i, rv_if.prod o);
  import mini_types_pkg::*;
  always_ff @(posedge clk)
    if (!rst && i.has && o.room) begin : fwd
      o.load('{v: i.item.v << 1}); i.pop();
    end
endmodule
