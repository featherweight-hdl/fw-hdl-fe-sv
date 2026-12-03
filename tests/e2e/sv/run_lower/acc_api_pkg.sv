// An accumulator on std API ports (fw-hdl run-lowering-plan.md P5, P4): run()
// gets an acc_req_t through `req` (a fw_port of fw_get_if), adds its byte to
// `sum` K times (K the component param `k`, folded at elaboration), clears
// first when the request says so, and puts an acc_rsp_t through `rsp` (a
// fw_port of fw_put_if). The payloads are packed structs; run() reads and
// writes their fields.
//
// At the lowering top (`top`) both ports stay unbound, and the lowering turns
// each into ready/valid pins with the timing of std's pin endpoints
// (fw_rv_get_ep, fw_rv_initiator): `req_valid`/`req_ready`/`req_data`,
// `rsp_*`, lifted to the top as `u_req_*`, `u_rsp_*`. The class bench
// (acc_api_bench.sv) puts the same ports through those endpoints instead.
//
// Defines: ACC_K (the param through fw_param_override, default 3), ACC_TICK
// (a tick after every pass but the last), ACC_ASYNC (the reset domain is
// ASYNC; default SYNC), ACC_RST_LOW (the reset domain is driven from an
// active-low pin, `rst_n`), ACC_TAB (each pass also adds TAB_T[3 - i]
// through a package function, and 1 on the first pass: fw_des's key
// schedule's form, for fw-des ppa-plan Q3's lowering of the index).
`include "fw_hdl_macros.svh"
`ifndef ACC_K
`define ACC_K 3
`endif
package acc_api_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

    typedef struct packed {
        bit       clr;
        bit [7:0] d;
    } acc_req_t;

    typedef struct packed {
        bit [15:0] sum;
        bit [7:0]  n;
    } acc_rsp_t;

    localparam bit [1:0] TAB_T [4] = '{1, 2, 3, 0};
    function automatic bit [1:0] tab(int i);
        return TAB_T[3 - i];
    endfunction

    class acc_api extends fw_component implements fw_run_if;
        typedef struct { int k; } params_t;
        static function params_t mk_params(int k = 1);
            params_t p;
            p.k = k;
            return p;
        endfunction
        `fw_component_params
        `fw_component_utils(acc_api)

        fw_port #(fw_get_if #(acc_req_t)) req;
        fw_port #(fw_put_if #(acc_rsp_t)) rsp;

        virtual function void build();
            req = fw_port #(fw_get_if #(acc_req_t))::create("req", this);
            rsp = fw_port #(fw_put_if #(acc_rsp_t))::create("rsp", this);
        endfunction

        virtual task run();
            fw_get_if #(acc_req_t) gi = req.get_if();
            fw_put_if #(acc_rsp_t) pi = rsp.get_if();
            int        k = params.k;
            acc_req_t  r;
            acc_rsp_t  y;
            bit [15:0] sum;
            bit [7:0]  n;
            sum = 0;
            n = 0;
            forever begin
                gi.get(r);
                if (r.clr)
                    sum = 0;
                for (int i = 0; i < k; i++) begin
                    sum = sum + {8'h0, r.d};
`ifdef ACC_TAB
                    sum = sum + {14'h0, tab(i)};
                    if (i == 0)
                        sum = sum + 16'd1;
`endif
`ifdef ACC_TICK
                    if (i != k - 1)
                        fw_clock_domain::tick(this);
`endif
                end
                n = n + 1;
                y.sum = sum;
                y.n = n;
                pi.put(y);
            end
        endtask
    endclass

    // The lowering top: the domains, the param, u's ports unbound.
    class top extends fw_component;
        `fw_component_utils(top)
        fw_clock_domain clk;
        fw_reset_domain rst;
`ifdef ACC_RST_LOW
        fw_input #(bit) rst_n;
`endif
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
`ifdef ACC_RST_LOW
            rst_n = fw_input #(bit)::create("rst_n", this);
`endif
            fw_param_override #(acc_api::params_t)::set(this, "u", acc_api::mk_params(`ACC_K));
            u = acc_api::create("u", this);
        endfunction
`ifdef ACC_RST_LOW
        virtual function void connect();
            rst.drive(rst_n, fw_reset_kind::active_low());
        endfunction
`endif
    endclass
endpackage
