// Exercise the generated processor and both caches through their real ports.
module core_test #(
    parameter integer ICACHE_INDEX_BITS = 10,
    parameter integer DCACHE_INDEX_BITS = 11
);
    reg clk = 0;
    always #5 clk = ~clk;
    reg reset = 1;
    wire debug_send;
    wire [63:0] debug_value;
    wire [1:0] send_call, recv_call;
    reg [1:0] reply_pending = 0;
    wire [135:0] request [0:1];
    reg [75:0] response [0:1];
    reg [63:0] data_word = 0;

    lizard_cached #(.ICACHE_INDEX_BITS(ICACHE_INDEX_BITS), .DCACHE_INDEX_BITS(DCACHE_INDEX_BITS)) dut (
        .clk(clk), .reset(reset), .db_recv_call(), .db_recv_msg(64'b0), .db_recv_rdy(1'b0),
        .db_send_call(debug_send), .db_send_msg(debug_value), .db_send_rdy(1'b1),
        .mb_send_0_call(send_call[0]), .mb_send_0_msg(request[0]), .mb_send_0_rdy(!reply_pending[0]),
        .mb_send_1_call(send_call[1]), .mb_send_1_msg(request[1]), .mb_send_1_rdy(!reply_pending[1]),
        .mb_recv_0_call(recv_call[0]), .mb_recv_0_msg(response[0]), .mb_recv_0_rdy(reply_pending[0]),
        .mb_recv_1_call(recv_call[1]), .mb_recv_1_msg(response[1]), .mb_recv_1_rdy(reply_pending[1]),
        .disable_core_turnover(1'b0), .inspect_address(23'b0),
        .ideal_i_enable(1'b0), .ideal_i_ready(1'b0), .ideal_i_reply_valid(1'b0), .ideal_i_reply(76'b0),
        .ideal_d_enable(1'b0), .ideal_d_ready(1'b0), .ideal_d_reply_valid(1'b0), .ideal_d_reply(76'b0),
        .split_data_enable(1'b0), .split_load_ready(1'b0), .split_store_ready(1'b0),
        .model_fence_done(1'b0), .oracle_enable(1'b0), .oracle_target(64'b0)
    );

    function automatic [63:0] read_word(input [63:0] address);
        case (address)
            64'h200: read_word = 64'h05a00113_40000093; // addi x1, x0, 0x400; addi x2, x0, 0x5a
            64'h208: read_word = 64'h0000b183_0020b023; // sd x2, 0(x1); ld x3, 0(x1)
            64'h210: read_word = 64'h0330000f_00311863; // bne x2, x3, failure; fence rw, rw
            64'h218: read_word = 64'h0000006f_7c019073; // report x3; loop
            64'h220: read_word = 64'h0000006f_7c001073; // failure: report zero; loop
            64'h400: read_word = data_word;
            default: read_word = 0;
        endcase
    endfunction

    for (genvar port_id = 0; port_id < 2; port_id = port_id + 1) begin : memory_port
        wire [63:0] address = request[port_id][130:67];
        wire store = request[port_id][132];
        always @(posedge clk) begin
            if (reset) begin
                reply_pending[port_id] <= 0;
            end else if (send_call[port_id]) begin
                assert (!reply_pending[port_id] && address[2:0] == 0);
                response[port_id] <= {request[port_id][135:131], 7'b0,
                    store ? 64'b0 : read_word(address)};
                reply_pending[port_id] <= 1;
            end else if (recv_call[port_id]) begin
                reply_pending[port_id] <= 0;
            end
        end
    end

    always @(posedge clk) begin
        if (!reset && send_call[1] && request[1][132] && request[1][130:67] == 64'h400)
            data_word <= request[1][63:0];
        if (!reset && debug_send) begin
            assert (debug_value == 64'h5a && data_word == 64'h5a)
                else $fatal(1, "Unexpected load result or missing fence writeback");
            $display("PASS: generated core, I-cache refill, D-cache store/load and fence");
            $finish;
        end
    end

    initial begin
        repeat (4) @(negedge clk);
        reset = 0;
        repeat (15000) @(negedge clk);
        $fatal(1, "Timed out waiting for the core/cache smoke result");
    end
endmodule
