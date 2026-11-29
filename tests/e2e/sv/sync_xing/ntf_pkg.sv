// A notify crossing (ntf_mixed.sv): the owner, and a subscriber.
`include "fw_hdl_macros.svh"

package ntf_pkg;
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;

    typedef bit [7:0] byte_t;

    // Counts edges, and gives count + 50 at the edges where the count has
    // bit 0 or bit 2 set: runs of gives and gaps.
    class ntf extends fw_component implements fw_step_if;
        `fw_component_utils(ntf)
        fw_sync_notify #(byte_t) seen;
        byte_t k;
        virtual function void build();
            seen = fw_sync_notify #(byte_t)::create("seen", this);
        endfunction
        virtual function void step();
            k = k + 8'd1;
            if (k[0] || k[2])
                seen.give(k + 8'd50);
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

    // Records each item with the edge it arrives at.
    class sub_c implements fw_notify_if #(byte_t);
        cnt_c  c;
        string s = "R";
        virtual function void notify(input byte_t t);
            s = {s, $sformatf(" %0d:%0d", c.n, t)};
        endfunction
    endclass

    // The class model (+lowered: the crossing's outside, for the lowered
    // ntf on its u_seen_* ports).
    class top_c extends fw_component;
        `fw_component_utils(top_c)
        fw_clock_domain             clk;
        fw_input #(bit)             nv;     // from u_seen_valid
        fw_input #(byte_t)          nd;     // from u_seen_data
        ntf                         u;
        fw_sync_notify_ep #(byte_t) en;
        cnt_c                       c;
        sub_c                       s;
        virtual function void build();
            clk = fw_clock_domain::create("clk", this, fw_clock_kind::root(10ns));
            fw_clock_domain::set(this, clk);
            c = cnt_c::create("c", this);
            if ($test$plusargs("lowered")) begin
                nv = fw_input #(bit)::create("nv", this);
                nd = fw_input #(byte_t)::create("nd", this);
                en = fw_sync_notify_ep #(byte_t)::create("en", this);
            end else
                u = ntf::create("u", this);
        endfunction
        virtual function void connect();
            s = new;
            s.c = c;
            if (u != null) begin
                u.seen.subscribe(s);
            end else begin
                en.valid.connect(nv);
                en.data.connect(nd);
                en.subscribe(s);
            end
        endfunction
    endclass
endpackage
