// Transfer: rising edge with valid && ready. The module's side has a one-entry buffer; the other side is pins (*_TASK = 0).
interface rv_if #(type T = logic, int unsigned BUF = 1, bit PUT_TASK = 1, bit GET_TASK = 1) (input logic clk, input logic rst);
  bit valid, ready;  T data;
  wire xfer = valid && ready && !rst;
  T pmem, cmem;  bit pwr_b, pwr_q, prd_q, cwr_q, crd_b, crd_q;
  wire room = pwr_q == prd_q;
  wire has = cwr_q != crd_q;
  T item;
  assign item = cmem;
  function automatic void load(input T d); pmem <= d; pwr_q <= !pwr_q; endfunction
  function automatic void pop(); crd_q <= !crd_q; endfunction
  if (PUT_TASK) begin : g_put
    assign valid = pwr_q != prd_q;
    assign data = pmem;
    always_ff @(posedge clk) if (rst) prd_q <= pwr_q; else if (xfer) prd_q <= !prd_q;
  end
  if (GET_TASK) begin : g_get
    assign ready = cwr_q == crd_q;
    always_ff @(posedge clk) if (rst) cwr_q <= crd_q; else if (xfer) begin cmem <= data; cwr_q <= !cwr_q; end
  end
  task automatic put(input T d);     // returns when the item is in the buffer, not when it is taken
    while (rst) @(posedge clk);
    while (pwr_b != (prd_q ^ xfer)) @(posedge clk);
    pmem <= d; pwr_b = !pwr_b; pwr_q <= pwr_b;
  endtask
  task automatic get(output T d);
    while (rst) @(posedge clk);
    while (crd_b == (cwr_q ^ xfer)) @(posedge clk);
    d = (crd_b == cwr_q) ? data : cmem;
    crd_b = !crd_b; crd_q <= crd_b;
  endtask
  modport prod (output valid, output data, input ready, import put, input room, import load);
  modport cons (input valid, input data, output ready, import get, input has, input item, import pop);
endinterface
