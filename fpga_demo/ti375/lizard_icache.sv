// Direct-mapped instruction cache. The CPU fetch port can replace a consumed
// response with a new request on the same edge. The refill port has one
// outstanding aligned 64-bit read, with two reads per 16-byte cache line.
module lizard_icache #(
    parameter integer INDEX_BITS = 8,
    parameter integer ADDRESS_BITS = 23
) (
    input wire clk,
    input wire reset,
    input wire invalidate,
    input wire request_call,
    output wire request_ready,
    input wire [135:0] request,
    input wire response_call,
    output wire response_ready,
    output wire [75:0] response,
    output wire refill_call,
    input wire refill_ready,
    output wire [135:0] refill_request,
    output wire refill_response_call,
    input wire refill_response_ready,
    input wire [75:0] refill_response,
    output wire cache_hit,
    output wire cache_miss,
    output wire cache_fill_wait
);
    localparam integer SETS = 1 << INDEX_BITS;
    localparam integer TAG_BITS = ADDRESS_BITS - INDEX_BITS - 4;
    localparam [2:0] IDLE = 0, LOOKUP = 1, FILL_REQUEST = 2,
                     FILL_RESPONSE = 3, REPLY = 4;
    localparam [1:0] OK = 0, MISALIGNED = 1, ACCESS_FAULT = 2;

    reg [2:0] state;
    reg [SETS-1:0] valid;
    reg [TAG_BITS-1:0] tags [0:SETS-1];
    reg [63:0] contents [0:SETS*2-1];

    wire [63:0] address = request[130:67];
    wire [INDEX_BITS-1:0] request_index = address[INDEX_BITS+3:4];
    reg [ADDRESS_BITS-1:0] lookup_address;
    reg opaque;
    reg [1:0] lookup_status;
    reg [TAG_BITS-1:0] lookup_tag;
    reg [63:0] lookup_word;

    reg fill_beat, fill_invalidated;
    reg [31:0] reply_word;
    reg [1:0] reply_status;
    wire [INDEX_BITS-1:0] lookup_index = lookup_address[INDEX_BITS+3:4];
    wire [TAG_BITS-1:0] wanted_tag = lookup_address[ADDRESS_BITS-1:INDEX_BITS+4];
    wire [1:0] refill_status = refill_response[68:67];
    wire fill_received = state == FILL_RESPONSE && refill_response_ready;
    wire fill_write = fill_received && refill_status == OK;
    wire fill_install = fill_write && fill_beat && !fill_invalidated;
    wire [63:0] fill_address = {{(64-ADDRESS_BITS){1'b0}},
                               lookup_address[ADDRESS_BITS-1:4], fill_beat, 3'b000};

    wire hit = lookup_valid && lookup_tag == wanted_tag;
    wire lookup_reply = state == LOOKUP && (lookup_status != OK || hit);
    assign response_ready = lookup_reply || state == REPLY;
    assign request_ready = !reset && (state == IDLE || (response_ready && response_call));
    wire accept = request_call && request_ready;
    wire lookup_valid;
    // Read valid bits in parallel and select the bank with the registered
    // address. This keeps another mux off the next-PC-to-cache request path.
    if (INDEX_BITS == 10 || INDEX_BITS == 11) begin : banked_lookup_valid
        localparam integer BANK_BITS = 5;
        localparam integer ROW_BITS = INDEX_BITS - BANK_BITS;
        localparam integer ROWS = 1 << ROW_BITS;
        localparam integer BANKS = 1 << BANK_BITS;
        reg [BANKS-1:0] bank_result;
        reg lookup_invalidated;

        always @(posedge clk)
            if (!reset && accept)
                lookup_invalidated <= invalidate;

        for (genvar bank = 0; bank < BANKS; bank = bank + 1) begin : read_bank
            wire [ROWS-1:0] bank_valid = valid[bank*ROWS +: ROWS];
            always @(posedge clk)
                if (!reset && accept)
                    bank_result[bank] <= bank_valid[request_index[ROW_BITS-1:0]];
        end
        assign lookup_valid = bank_result[lookup_index[INDEX_BITS-1:ROW_BITS]] &&
                              !lookup_invalidated;
    end else begin : small_lookup_valid
        reg result;
        always @(posedge clk)
            if (!reset && accept)
                result <= valid[request_index] && !invalidate;
        assign lookup_valid = result;
    end
    wire [31:0] hit_word = lookup_address[2] ? lookup_word[63:32] : lookup_word[31:0];
    wire [1:0] status = state == REPLY ? reply_status : lookup_status;
    wire [31:0] word = state == REPLY ? reply_word : hit_word;
    assign response = {4'd0, opaque, 2'b00, status, 3'd4, 32'b0,
                       status == OK ? word : 32'b0};

    assign refill_call = state == FILL_REQUEST && refill_ready;
    assign refill_request = {4'd0, 1'b0, fill_address, 3'd0, 64'b0};
    assign refill_response_call = fill_received;
    assign cache_hit = state == LOOKUP && lookup_status == OK && hit && response_call;
    assign cache_miss = state == LOOKUP && lookup_status == OK && !hit;
    assign cache_fill_wait = state == FILL_REQUEST || state == FILL_RESPONSE;

    // Synchronous tag and data reads map to block RAM.
    always @(posedge clk) begin
        if (accept) begin
            lookup_word <= contents[address[INDEX_BITS+3:3]];
            lookup_tag <= tags[request_index];
        end
        if (fill_write)
            contents[{lookup_index, fill_beat}] <= refill_response[63:0];
        if (fill_install)
            tags[lookup_index] <= wanted_tag;
    end

    always @(posedge clk) begin
        if (reset || invalidate)
            valid <= 0;
        else if (cache_miss)
            valid[lookup_index] <= 0;
        else if (fill_install)
            valid[lookup_index] <= 1;

        if (reset) begin
            state <= IDLE;
            fill_beat <= 0;
            fill_invalidated <= 0;
        end else if (accept) begin
            lookup_address <= address[ADDRESS_BITS-1:0];
            opaque <= request[131];
            lookup_status <= (|address[1:0]) ? MISALIGNED :
                             (|address[63:ADDRESS_BITS]) ? ACCESS_FAULT : OK;
            state <= LOOKUP;
        end else begin
            if (invalidate)
                fill_invalidated <= 1;
            case (state)
                LOOKUP: begin
                    if (cache_miss) begin
                        fill_beat <= 0;
                        fill_invalidated <= invalidate;
                        state <= FILL_REQUEST;
                    end else if (response_call) begin
                        state <= IDLE;
                    end
                end
                FILL_REQUEST: if (refill_call)
                    state <= FILL_RESPONSE;
                FILL_RESPONSE: if (fill_received) begin
                    if (lookup_address[3] == fill_beat)
                        reply_word <= lookup_address[2] ? refill_response[63:32]
                                                       : refill_response[31:0];
                    if (fill_beat || refill_status != OK) begin
                        reply_status <= refill_status;
                        state <= REPLY;
                    end else begin
                        fill_beat <= 1;
                        state <= FILL_REQUEST;
                    end
                end
                REPLY: if (response_call)
                    state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
