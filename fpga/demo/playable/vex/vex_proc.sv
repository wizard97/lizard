// Adapt the uncached RV32IM VexRiscv ports to the shared i9 cache wrapper.
`ifndef VEX_STORE_CREDITS
`define VEX_STORE_CREDITS 2
`endif
`ifndef VEX_ACK_TURNOVER
`define VEX_ACK_TURNOVER 1
`endif
module proc (
    input wire clk, reset,
    output wire db_recv_call,
    input wire [63:0] db_recv_msg,
    input wire db_recv_rdy,
    output wire db_send_call,
    output wire [63:0] db_send_msg,
    input wire db_send_rdy,
    output wire mb_send_0_call,
    output wire [135:0] mb_send_0_msg,
    input wire mb_send_0_rdy,
    output wire mb_recv_0_call,
    input wire [75:0] mb_recv_0_msg,
    input wire mb_recv_0_rdy,
    output wire mb_send_1_call,
    output wire [135:0] mb_send_1_msg,
    input wire mb_send_1_rdy,
    output wire mb_recv_1_call,
    input wire [75:0] mb_recv_1_msg,
    input wire mb_recv_1_rdy,
    output wire instruction_invalidate, retired, data_fence_request,
    input wire data_fence_done, core_turnover,
    output wire [2:0] live_loads
);
    wire fetch_valid;
    wire [31:0] pc;
    assign mb_send_0_call = fetch_valid && mb_send_0_rdy;
    assign mb_send_0_msg = {5'b0, 32'b0, pc, 3'd4, 64'b0};
    assign mb_recv_0_call = mb_recv_0_rdy;

    wire data_valid, data_write, fence;
    wire [31:0] address, write_data;
    wire [1:0] size;
    reg load_pending;
    localparam integer STORE_CREDITS = `VEX_STORE_CREDITS;
    localparam integer STORE_COUNT_BITS = $clog2(STORE_CREDITS + 1);
    reg [STORE_COUNT_BITS-1:0] stores_pending;
    reg [1:0] byte_lane;
    wire debug_address = data_write && (address == 32'h30000000 || address == 32'h30000004);
    wire widen = size == 2 &&
        (data_write ? address == 32'h20000018 :
         address == 32'h20000000 || address == 32'h20000008 ||
         address == 32'h20000010 || address == 32'h20000020);
    wire [2:0] length = widen ? 3'd0 : (3'b001 << size);
    wire store_ack = mb_recv_1_rdy && mb_recv_1_msg[72];
    wire load_ack = mb_recv_1_rdy && !mb_recv_1_msg[72];
    wire store_space = stores_pending < STORE_COUNT_BITS'(STORE_CREDITS) ||
                       (`VEX_ACK_TURNOVER && store_ack);
    wire load_space = !load_pending || (`VEX_ACK_TURNOVER && load_ack);
    wire data_ready = !fence && (debug_address ? db_send_rdy :
                      mb_send_1_rdy && (data_write ? store_space : load_space));
    wire data_accepted = data_valid && data_ready;
    wire [31:0] read_data = mb_recv_1_msg[31:0] << {byte_lane, 3'b000};
    assign data_fence_request = fence && !load_pending && stores_pending == 0;
    assign mb_send_1_call = data_accepted && !debug_address;
    assign mb_send_1_msg = {3'b0, data_write, 1'b0, 32'b0, address, length, 32'b0,
                            data_write ? write_data : 32'b0};
    assign mb_recv_1_call = mb_recv_1_rdy;
    assign live_loads = {2'b0, load_pending};

    reg [31:0] debug_high;
    assign db_recv_call = 1'b0;
    assign db_send_call = data_accepted && debug_address && !address[2];
    assign db_send_msg = {debug_high, write_data};

    always @(posedge clk) begin
        if (reset) begin
            load_pending <= 0;
            stores_pending <= 0;
            byte_lane <= 0;
            debug_high <= 0;
        end else begin
            case ({mb_send_1_call && data_write, store_ack})
                2'b10: stores_pending <= stores_pending + 1'b1;
                2'b01: stores_pending <= stores_pending - 1'b1;
                default: begin end
            endcase
            if (load_ack)
                load_pending <= 0;
            if (mb_send_1_call && !data_write) begin
                load_pending <= 1;
                byte_lane <= address[1:0];
            end
            if (data_accepted && debug_address && address[2])
                debug_high <= write_data;
        end
    end

    VexRiscv cpu (
        .clk(clk), .reset(reset),
        .externalInterrupt(1'b0), .timerInterrupt(1'b0), .softwareInterrupt(1'b0),
        .iBus_cmd_valid(fetch_valid), .iBus_cmd_ready(mb_send_0_rdy),
        .iBus_cmd_payload_pc(pc), .iBus_rsp_valid(mb_recv_0_rdy),
        .iBus_rsp_payload_error(|mb_recv_0_msg[68:67]), .iBus_rsp_payload_inst(mb_recv_0_msg[31:0]),
        .dBus_cmd_valid(data_valid), .dBus_cmd_ready(data_ready), .dBus_cmd_payload_wr(data_write),
        .dBus_cmd_payload_address(address), .dBus_cmd_payload_size(size),
        .dBus_cmd_payload_data(write_data), .dBus_cmd_payload_mask(),
        .dBus_rsp_ready(load_ack),
        .dBus_rsp_error(|mb_recv_1_msg[68:67]), .dBus_rsp_data(read_data),
        .fenceRequest(fence), .fenceDone(data_fence_done), .invalidate(instruction_invalidate),
        .retired(retired)
    );
endmodule
