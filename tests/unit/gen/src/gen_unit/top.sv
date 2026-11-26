// FW-E-GEN-PKG: a protocol declared outside any package.
`include "fw_hdl_macros.svh"
    import fw_hdl_pkg::*;
    import fw_hdl_std_pkg::*;
    class so_proto extends fw_protocol;
        `fw_protocol_utils(so_proto, fw_put_if #(byte))
    endclass
