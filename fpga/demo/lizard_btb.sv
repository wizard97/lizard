// One asynchronous branch target lookup, with a synchronous update from
// the branch pipe. Keep wide PCs on the interface and store aligned
// addresses in the instruction cache's physical address range.
module lizard_btb #(
    parameter integer INDEX_BITS = 6,
    parameter integer ADDRESS_BITS = 23
) (
    input wire clk, reset, clear_call,
    input wire [63:0] read_key,
    output wire read_valid,
    output wire [63:0] read_value,
    input wire write_call, write_remove,
    input wire [63:0] write_key, write_value
);
    localparam integer ENTRIES = 1 << INDEX_BITS;
    localparam integer TAG_BITS = ADDRESS_BITS - INDEX_BITS - 2;
    reg [ENTRIES-1:0] valid;
    (* ram_style = "distributed" *) reg [TAG_BITS-1:0] tags [0:ENTRIES-1];
    (* ram_style = "distributed" *) reg [ADDRESS_BITS-3:0] targets [0:ENTRIES-1];

    function automatic [INDEX_BITS-1:0] slot(input [63:0] pc);
        slot = pc[2 +: INDEX_BITS] ^ pc[2 + INDEX_BITS +: INDEX_BITS];
    endfunction

    wire [INDEX_BITS-1:0] lookup = slot(read_key);
    wire [INDEX_BITS-1:0] update_index = slot(write_key);
    wire [TAG_BITS-1:0] read_tag = read_key[ADDRESS_BITS-1:INDEX_BITS+2];
    wire [TAG_BITS-1:0] write_tag = write_key[ADDRESS_BITS-1:INDEX_BITS+2];
    wire key_supported = !(|{write_key[63:ADDRESS_BITS], write_key[1:0]});
    wire target_supported = !(|{write_value[63:ADDRESS_BITS], write_value[1:0]});
    wire install = write_call && key_supported && !write_remove && target_supported &&
                   !reset && !clear_call;
    wire remove = write_call && key_supported && (write_remove || !target_supported) &&
                  tags[update_index] == write_tag;

    assign read_valid = valid[lookup] && tags[lookup] == read_tag &&
                        !(|{read_key[63:ADDRESS_BITS], read_key[1:0]});
    assign read_value = {{(64-ADDRESS_BITS){1'b0}}, targets[lookup], 2'b00};

    always @(posedge clk) begin
        if (install) begin
            tags[update_index] <= write_tag;
            targets[update_index] <= write_value[ADDRESS_BITS-1:2];
        end
        if (reset || clear_call)
            valid <= '0;
        else if (install || remove)
            valid[update_index] <= install;
    end
endmodule
