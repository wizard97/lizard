// Service instruction, load, and store requests through one DRAM word port.
module lizard_uncached #(parameter integer ADDRESS_BITS = 23) (
    input wire clk, reset,
    output wire mem_valid, mem_write,
    output wire [ADDRESS_BITS-1:0] mem_address,
    output wire [7:0] mem_mask,
    output wire [63:0] mem_wdata,
    input wire mem_ready, mem_done, mem_error,
    input wire [63:0] mem_rdata,
    output reg progress
);
    localparam [2:0] IDLE=0, DECODE=1, SEND=2, WAIT_REPLY=3, REPLY=4;
    localparam [1:0] OK=0, MISALIGNED=1, ACCESS_FAULT=2;
    reg [2:0] state;
    reg prefer_data, data_port;
    reg [135:0] request;
    reg [63:0] reply_data;
    reg [1:0] status;

    wire [1:0] send_call, recv_call;
    wire [135:0] instruction_request, data_request;
    wire [1:0] send_ready = state == IDLE && !reset ?
                            (prefer_data ? 2'b10 : 2'b01) : 2'b00;
    wire [1:0] recv_ready = state == REPLY ?
                            (data_port ? 2'b10 : 2'b01) : 2'b00;
    wire debug_call;
    wire [63:0] debug_data;
    wire [63:0] address = request[130:67];
    wire [2:0] size = request[66:64];
    wire [5:0] shift = {address[2:0], 3'b000};
    wire supported_size = size == 0 || size == 1 || size == 2 || size == 4;
    wire [2:0] align_mask = size - 3'd1;
    wire [7:0] low_mask = size == 1 ? 8'h01 : size == 2 ? 8'h03 :
                          size == 4 ? 8'h0f : 8'hff;
    wire [75:0] reply = {request[135:131], 1'b0, !mem_write && request[0],
                         status, mem_write ? 3'b0 : size, reply_data};

    assign mem_valid = state == SEND;
    assign mem_write = request[135:132] == 4'd1;
    assign mem_address = {address[ADDRESS_BITS-1:3], 3'b0};
    assign mem_mask = low_mask << address[2:0];
    assign mem_wdata = request[63:0] << shift;

    // The word port serves one transaction at a time. Grant committed stores
    // priority when both core data ports can send on the same cycle.
    wire load_send, store_send, load_recv, store_recv;
    wire [135:0] load_request, store_request;
    assign send_call[1] = load_send | store_send;
    assign recv_call[1] = load_recv | store_recv;
    assign data_request = store_send ? store_request : load_request;

    proc cpu (
        .clk(clk), .reset(reset),
        .db_recv_call(), .db_recv_rdy(1'b0), .db_recv_msg(64'b0),
        .db_send_call(debug_call), .db_send_rdy(1'b1), .db_send_msg(debug_data),
        .mb_send_0_call(send_call[0]), .mb_send_0_rdy(send_ready[0]),
        .mb_send_0_msg(instruction_request),
        .mb_recv_0_call(recv_call[0]), .mb_recv_0_rdy(recv_ready[0]),
        .mb_recv_0_msg(reply),
        .mb_send_load_call(load_send), .mb_send_load_rdy(send_ready[1] && !store_send),
        .mb_send_load_msg(load_request),
        .mb_send_store_call(store_send), .mb_send_store_rdy(send_ready[1]),
        .mb_send_store_msg(store_request),
        .mb_recv_load_call(load_recv), .mb_recv_load_rdy(recv_ready[1] && !mem_write),
        .mb_recv_load_msg(reply),
        .mb_recv_store_call(store_recv), .mb_recv_store_rdy(recv_ready[1] && mem_write),
        .instruction_invalidate(), .retired(), .data_fence_request(),
        .data_fence_done(1'b1), .core_turnover(1'b1)
    );

    always @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            prefer_data <= 0;
            progress <= 0;
        end else begin
            if (debug_call)
                progress <= progress ^ (^debug_data);
            case (state)
                IDLE: begin
                    // Core call depends on ready, so polling must be independent of call.
                    prefer_data <= !prefer_data;
                    if (|(send_call & send_ready)) begin
                        data_port <= prefer_data;
                        request <= prefer_data ? data_request : instruction_request;
                        state <= DECODE;
                    end
                end
                DECODE: begin
                    reply_data <= 0;
                    status <= OK;
                    if (request[135:132] > 1 || !supported_size ||
                        (|address[63:ADDRESS_BITS])) begin
                        status <= ACCESS_FAULT;
                        state <= REPLY;
                    end else if (|(address[2:0] & align_mask)) begin
                        status <= MISALIGNED;
                        state <= REPLY;
                    end else begin
                        state <= SEND;
                    end
                end
                SEND: if (mem_ready) state <= WAIT_REPLY;
                WAIT_REPLY: if (mem_done) begin
                    status <= mem_error ? ACCESS_FAULT : OK;
                    if (!mem_write && !mem_error)
                        reply_data <= (mem_rdata >> shift) & {{8{low_mask[7]}},
                            {8{low_mask[6]}}, {8{low_mask[5]}}, {8{low_mask[4]}},
                            {8{low_mask[3]}}, {8{low_mask[2]}}, {8{low_mask[1]}},
                            {8{low_mask[0]}}};
                    state <= REPLY;
                end
                REPLY: if (|(recv_ready & recv_call)) state <= IDLE;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
