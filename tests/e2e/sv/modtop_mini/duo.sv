module duo (input logic clk, input logic rst, rv_if.cons i0, rv_if.cons i1, rv_if.prod o0, rv_if.prod o1);
  import mini_types_pkg::*;
  always_ff @(posedge clk) begin
    if (!rst && i0.has && o0.room) begin : f0
      o0.load('{v: ~i0.item.v}); i0.pop();
    end
    if (!rst && i1.has && o1.room) begin : f1
      o1.load('{v: i1.item.v + 16'd3}); i1.pop();
    end
  end
endmodule
