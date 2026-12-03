// A line read issues one command and consumes eight ordered replies.
// A line write carries eight data beats and receives one completion.
// The first write beat uses WRITE_LINE; the other seven use WRITE_BEAT.
module lizard_line_port #(
    parameter STREAM_READ = 0
) (
    input wire clk, reset,
    input wire cache_call, cache_take,
    input wire [135:0] cache_request,
    output wire cache_ready, cache_reply_ready,
    output wire [75:0] cache_reply,
    output wire memory_call, memory_take,
    output wire [135:0] memory_request,
    input wire memory_ready, memory_reply_ready,
    input wire [75:0] memory_reply
);
    localparam [3:0] READ_LINE=2, WRITE_LINE=3, WRITE_BEAT=4;
    localparam [2:0] IDLE=0, SCALAR_REPLY=1, READ_REPLY=2, READ_NEXT=3,
                     WRITE_ACK=4, WRITE_NEXT=5, WRITE_REPLY=6;
    reg [2:0] state, beat;
    wire line_start = cache_request[130:90] == 0 && cache_request[72:64] == 0 &&
                      cache_request[135:133] == 0;
    wire pass_request = state == IDLE || state == WRITE_NEXT;
    wire pass_reply = state == SCALAR_REPLY || state == READ_REPLY || state == WRITE_REPLY;
    wire [3:0] operation = state == WRITE_NEXT ? WRITE_BEAT :
                          line_start ? (cache_request[132] ? WRITE_LINE : READ_LINE) :
                          cache_request[135:132];

    assign cache_ready = (pass_request && memory_ready) || state == READ_NEXT;
    assign memory_call = pass_request && cache_call;
    assign memory_request = {operation, cache_request[131:0]};
    assign cache_reply_ready = state == WRITE_ACK || (pass_reply && memory_reply_ready);
    assign cache_reply = state == WRITE_ACK ? {4'd1, 72'd0} :
                         {state == SCALAR_REPLY ? memory_reply[75:72] :
                          state == WRITE_REPLY ? 4'd1 : 4'd0, memory_reply[71:0]};
    assign memory_take = pass_reply && cache_take;

    always @(posedge clk) begin
        if (reset) begin
            state <= IDLE;
            beat <= 0;
        end else begin
            case (state)
                IDLE: if (cache_call) begin
                    beat <= 0;
                    state <= !line_start ? SCALAR_REPLY :
                             cache_request[132] ? WRITE_ACK : READ_REPLY;
                end
                SCALAR_REPLY, WRITE_REPLY: if (cache_take) state <= IDLE;
                READ_REPLY: if (cache_take) begin
                    beat <= beat + 1'b1;
                    state <= (&beat) || memory_reply[68:67] != 0 ? IDLE :
                             STREAM_READ ? READ_REPLY : READ_NEXT;
                end
                READ_NEXT: if (cache_call) state <= READ_REPLY;
                WRITE_ACK: if (cache_take) begin
                    beat <= beat + 1'b1;
                    state <= WRITE_NEXT;
                end
                WRITE_NEXT: if (cache_call) state <= (&beat) ? WRITE_REPLY : WRITE_ACK;
                default: state <= IDLE;
            endcase
        end
    end
endmodule
