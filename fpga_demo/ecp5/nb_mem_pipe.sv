// Tagged load slots share Lizard's existing address generation and
// writeback. Killed loads retain their tags until the cache drains them.
module nb_mem_pipe #(
    parameter integer LOAD_SLOTS = 2,
    parameter integer EXTRA_SEQUENCE_BITS = 0
) (
    input wire clk, reset,
    input wire core_turnover,
    input wire [261 + EXTRA_SEQUENCE_BITS:0] in_peek_msg,
    input wire in_peek_rdy,
    output wire in_take_call,
    input wire [4:0] kill_notify_msg,
    output wire [156 + EXTRA_SEQUENCE_BITS:0] peek_msg,
    output wire peek_rdy,
    input wire take_call,
    input wire [63:0] recv_load_data,
    input wire recv_load_rdy,
    input wire [1:0] recv_load_tag,
    output wire recv_load_call,
    output wire [63:0] send_load_addr,
    output wire send_load_call,
    output reg [1:0] send_load_tag,
    input wire send_load_rdy,
    output wire [3:0] send_load_size,
    output wire [63:0] enter_store_address_addr,
    output wire enter_store_address_call,
    output wire [1:0] enter_store_address_id_,
    output wire [3:0] enter_store_address_size,
    output wire [63:0] store_pending_addr,
    output wire [3:0] store_pending_live_mask,
    input wire store_pending_pending,
    output wire [3:0] store_pending_size,
    input wire [3:0] valid_store_mask_mask
);
    localparam integer TAG_BITS = $clog2(LOAD_SLOTS);
    // The sequence field grows with the ROB and shifts the fields above it.
    localparam integer MASK_LOW = 78 + EXTRA_SEQUENCE_BITS;
    localparam integer STORE_BIT = 247 + EXTRA_SEQUENCE_BITS;
    wire [TAG_BITS-1:0] recv_slot = recv_load_tag[TAG_BITS-1:0];
    reg [LOAD_SLOTS-1:0] pending, dead;
    reg [261 + EXTRA_SEQUENCE_BITS:0] load_message [0:LOAD_SLOTS-1];
    reg [1:0] load_mask [0:LOAD_SLOTS-1];
    reg result_valid;
    reg [156 + EXTRA_SEQUENCE_BITS:0] result_message;
    wire [1:0] kill_mask = kill_notify_msg[2:1];
    wire [1:0] clear_mask = kill_notify_msg[4:3];
    wire kill_all = kill_notify_msg[0];

    wire result_killed = kill_all || |(result_message[MASK_LOW +: 2] & kill_mask);
    assign peek_rdy = result_valid && !result_killed;
    assign peek_msg = {result_message[156 + EXTRA_SEQUENCE_BITS:MASK_LOW + 2],
                       result_message[MASK_LOW +: 2] & ~clear_mask, result_message[MASK_LOW - 1:0]};
    wire result_slot_ready = !peek_rdy || take_call;
    wire incoming_killed = kill_all || |(in_peek_msg[MASK_LOW +: 2] & kill_mask);
    wire incoming_load = !in_peek_msg[STORE_BIT];
    wire receiver_live = pending[recv_slot] && !dead[recv_slot] &&
                         !kill_all && !(|(load_mask[recv_slot] & kill_mask));
    assign recv_load_call = recv_load_rdy && (!receiver_live || result_slot_ready);
    wire load_result = recv_load_call && receiver_live;
    wire request_stage_ready;
    wire [261 + EXTRA_SEQUENCE_BITS:0] request_message;
    wire process_request = in_peek_rdy && !incoming_killed &&
                           (incoming_load || (result_slot_ready && !load_result));
    assign in_take_call = in_peek_rdy && (incoming_killed || (process_request && request_stage_ready));
    wire recycle = core_turnover && (&pending) && recv_load_call;
    always @* begin
        send_load_tag = 2'(recv_slot);
        for (integer slot = LOAD_SLOTS - 1; slot >= 0; slot = slot - 1)
            if (!pending[slot])
                send_load_tag = 2'(slot);
    end

    MemRequestStage_0x3915107872e9ba5b request_stage (
        .clk(clk), .reset(reset), .process_call(process_request),
        .process_in_(in_peek_msg), .process_out(request_message),
        .process_accepted(request_stage_ready), .send_load_addr(send_load_addr),
        .send_load_call(send_load_call), .send_load_rdy(send_load_rdy && (!(&pending) || recycle)),
        .send_load_size(send_load_size), .enter_store_address_addr(enter_store_address_addr),
        .enter_store_address_call(enter_store_address_call),
        .enter_store_address_id_(enter_store_address_id_), .enter_store_address_size(enter_store_address_size),
        .store_pending_addr(store_pending_addr), .store_pending_live_mask(store_pending_live_mask),
        .store_pending_pending(store_pending_pending), .store_pending_size(store_pending_size),
        .valid_store_mask_mask(valid_store_mask_mask)
    );

    wire [261 + EXTRA_SEQUENCE_BITS:0] complete_message = load_result ? load_message[recv_slot] : request_message;
    wire [1:0] complete_mask = load_result ? load_mask[recv_slot] : in_peek_msg[MASK_LOW +: 2];
    wire [156 + EXTRA_SEQUENCE_BITS:0] complete_result;
    MemResponseStage_0x15a6673674dcb750 result_format (
        .clk(clk), .reset(reset), .process_call(1'b0), .process_accepted(),
        .process_in_(complete_message), .process_out(complete_result),
        .recv_load_data(recv_load_data), .recv_load_call(), .recv_load_rdy(1'b1)
    );

    always @(posedge clk) begin
        if (reset) begin
            pending <= 0;
            dead <= 0;
            result_valid <= 0;
        end else begin
            for (integer i = 0; i < LOAD_SLOTS; i = i + 1) begin
                if (send_load_call && send_load_tag == 2'(i)) begin
                    pending[i] <= 1;
                    dead[i] <= 0;
                    load_mask[i] <= in_peek_msg[MASK_LOW +: 2] & ~clear_mask;
                    load_message[i] <= request_message;
                end else if (pending[i]) begin
                    if (recv_load_call && recv_slot == TAG_BITS'(i))
                        pending[i] <= 0;
                    dead[i] <= dead[i] || kill_all || |(load_mask[i] & kill_mask);
                    load_mask[i] <= load_mask[i] & ~clear_mask;
                end
            end
            if (load_result || enter_store_address_call) begin
                result_valid <= 1;
                result_message <= {complete_result[156 + EXTRA_SEQUENCE_BITS:MASK_LOW + 2],
                                   complete_mask & ~clear_mask, complete_result[MASK_LOW - 1:0]};
            end else begin
                if (result_slot_ready)
                    result_valid <= 0;
                result_message[MASK_LOW +: 2] <= result_message[MASK_LOW +: 2] & ~clear_mask;
            end
        end
    end
endmodule
