// Crossings of depth 2 (dep_mixed.sv): the owner and the task code.
`include "fw_hdl_macros.svh"

package dep_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

    typedef bit [7:0] byte_t;
    localparam int D = 2;
    localparam int N = 8;

    // Takes an item when it can give the answer, item + 100, in the same
    // edge. Its step only hands off: it lowers to comb logic.
    class dep_xc extends fw_component implements fw_step_if;
        `fw_component_utils(dep_xc)
        fw_to_sync #(byte_t)   reqs;
        fw_from_sync #(byte_t) rsps;
        virtual function void build();
            reqs = fw_to_sync #(byte_t)::create("reqs", this, D);
            rsps = fw_from_sync #(byte_t)::create("rsps", this, D);
        endfunction
        virtual function void step();
            byte_t t;
            if (rsps.ready() && reqs.take(t))
                void'(rsps.give(t + 8'd100));
        endfunction
    endclass

    // Counts edges.
    class cnt_c extends fw_component implements fw_step_if;
        `fw_component_utils(cnt_c)
        int n;
        virtual function void step();
            n++;
        endfunction
    endclass

    // Puts 1..N back to back, through the crossing (class model) or its
    // outside (mixed), and records the edge each put returns at.
    class putter_c extends fw_component implements fw_run_if;
        `fw_component_utils(putter_c)
        fw_to_sync #(byte_t)       xq;
        fw_to_sync_ep #(byte_t, D) ep;
        cnt_c                      c;
        int                        at[$];
        virtual task run();
            for (int i = 1; i <= N; i++) begin
                if (xq != null) xq.put(byte_t'(i));
                else            ep.put(byte_t'(i));
                at.push_back(c.n);
            end
        endtask
    endclass

    // Gets N, waiting 3 edges before each odd one so the queues fill, and
    // records the edge each get returns at and the value.
    class getter_c extends fw_component implements fw_run_if;
        `fw_component_utils(getter_c)
        fw_from_sync #(byte_t)       xq;
        fw_from_sync_ep #(byte_t, D) ep;
        cnt_c                        c;
        int                          at[$], bad;
        virtual task run();
            byte_t d;
            for (int i = 1; i <= N; i++) begin
                if (i % 2) repeat (3) fw_clock_domain::tick(this);
                if (xq != null) xq.get(d);
                else            ep.get(d);
                if (d != byte_t'(i + 100)) bad++;
                at.push_back(c.n);
            end
        endtask
    endclass

    // The class model (+lowered: the crossings' outsides, for the lowered
    // dep_xc on q_* / s_*).
    class top_c extends fw_component;
        `fw_component_utils(top_c)
        fw_clock_domain                 clk;
        fw_bundle #(fw_rv_if #(byte_t)) q;      // to u_reqs_*
        fw_mirror #(fw_rv_if #(byte_t)) s;      // from u_rsps_*
        dep_xc                          u;
        fw_to_sync_ep #(byte_t, D)      eq;
        fw_from_sync_ep #(byte_t, D)    es;
        cnt_c                           c;
        putter_c                        p;
        getter_c                        g;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            c = cnt_c::create("c", this);
            p = putter_c::create("p", this);
            g = getter_c::create("g", this);
            p.c = c;
            g.c = c;
            if ($test$plusargs("lowered")) begin
                q  = fw_bundle #(fw_rv_if #(byte_t))::create("q", this);
                s  = fw_mirror #(fw_rv_if #(byte_t))::create("s", this);
                eq = fw_to_sync_ep #(byte_t, D)::create("eq", this);
                es = fw_from_sync_ep #(byte_t, D)::create("es", this);
                p.ep = eq;
                g.ep = es;
            end else begin
                u = dep_xc::create("u", this);
            end
        endfunction
        virtual function void connect();
            if (u != null) begin
                p.xq = u.reqs;
                g.xq = u.rsps;
            end else begin
                eq.pins.connect_up(q);
                es.pins.connect_up(s);
            end
        endfunction
    endclass
endpackage
