module mid (input logic clk, input logic rst, rv_if.cons i, rv_if.prod o);
  import mini_types_pkg::*;
  always_ff @(posedge clk)
    if (!rst && i.has && o.room) begin : pass
      o.load(i.item); i.pop();
    end
endmodule
