// One asynchronous branch target lookup, with a synchronous update from
// the branch pipe. Keep wide PCs on the interface and store aligned
// addresses in the instruction cache's physical address range.
module lizard_btb #(
    parameter integer INDEX_BITS = 6,
    parameter integer ADDRESS_BITS = 23,
    parameter integer DIRECTION_INDEX_BITS = 0
) (
    input wire clk, reset, clear_call,
    input wire [63:0] read_key,
    output wire read_valid,
    output wire [63:0] read_value,
    input wire write_call, write_remove, write_conditional,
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
    wire target_hit = valid[lookup] && tags[lookup] == read_tag &&
                      !(|{read_key[63:ADDRESS_BITS], read_key[1:0]});
    wire remove;

    if (DIRECTION_INDEX_BITS == 0) begin : target_only
        assign remove = write_call && key_supported && (write_remove || !target_supported) &&
                        tags[update_index] == write_tag;
        assign read_valid = target_hit;
    end else begin : direction
        localparam integer BITS = DIRECTION_INDEX_BITS;
        localparam integer ENTRIES = 1 << BITS;
        (* ram_style = "distributed" *) reg [1:0] counters [0:ENTRIES-1];
        (* ram_style = "distributed" *) reg is_conditional [0:(1 << INDEX_BITS)-1];
        reg [BITS-1:0] clear_index;
        reg clearing;

        function automatic [BITS-1:0] direction_slot(input [63:0] pc);
            direction_slot = pc[2 +: BITS] ^ pc[2+BITS +: BITS];
        endfunction

        wire [BITS-1:0] predict_index = direction_slot(read_key);
        wire [BITS-1:0] train_index = direction_slot(write_key);
        wire [1:0] prior = counters[train_index];
        wire [1:0] updated = write_remove ? (prior == 0 ? prior : prior - 2'd1) :
                                           (prior == 3 ? prior : prior + 2'd1);
        wire train = write_call && write_conditional && key_supported;

        // A not-taken conditional branch ages its counter and retains its target.
        assign remove = write_call && key_supported && !write_remove && !target_supported &&
                        tags[update_index] == write_tag;
        assign read_valid = target_hit && (!is_conditional[lookup] ||
                                           (!clearing && counters[predict_index][1]));

        // Clear through the write port so the counters can stay in LUT RAM.
        // During the sweep, conditional branches predict fallthrough.
        always @(posedge clk) begin
            if (install)
                is_conditional[update_index] <= write_conditional;
            if (reset || clear_call) begin
                clear_index <= 0;
                clearing <= 1;
            end else if (clearing) begin
                counters[clear_index] <= 2'b01;
                clear_index <= clear_index + 1'b1;
                if (&clear_index)
                    clearing <= 0;
            end else if (train) begin
                counters[train_index] <= updated;
            end
        end
    end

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
