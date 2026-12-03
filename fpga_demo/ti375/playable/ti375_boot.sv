module ti375_boot #(
    parameter integer GAME_LINES=1, WAD_LINES=1
) (
    input wire clk, reset,
    input wire [7:0] rx_data,
    input wire rx_valid, rx_error,
    input wire tx_ready,
    output reg tx_valid,
    output reg [7:0] tx_data,
    output reg loaded, boot_error,
    output reg [7:0] buttons,
    output wire command, write,
    output wire [32:0] address,
    output reg [511:0] write_data,
    input wire ready, done, failed,
    input wire [511:0] read_data
);
    localparam [3:0] WAIT_HOST=0, INGEST=1, PUSH=2, PUSH_WAIT=3, PULL=4,
                     PULL_WAIT=5, AFTER_LINE=6, CHECK_CRC=7, RUN=8, FAILED=9;
    reg [3:0] state;
    reg [16:0] line;
    reg [5:0] byte_index;
    reg wad;
    reg [31:0] crc;
    reg [1:0] crc_index;
    reg [23:0] host_crc;
    reg mismatch;
    assign address = (wad ? 33'h800000 : 33'h200) + {10'b0, line, 6'b0};
    assign command = (state == PUSH || state == PULL) && ready;
    assign write = state == PUSH;

    function automatic [31:0] crc_next(input [31:0] previous, input [7:0] data);
        reg [31:0] c;
        begin
            c = previous ^ {24'b0, data};
            for (integer i=0; i<8; i=i+1)
                c = (c >> 1) ^ (c[0] ? 32'hedb88320 : 32'b0);
            crc_next = c;
        end
    endfunction

    always @(posedge clk) begin
        if (reset) begin
            state <= WAIT_HOST;
            line <= 0;
            byte_index <= 0;
            wad <= 0;
            crc <= '1;
            crc_index <= 0;
            loaded <= 0;
            boot_error <= 0;
            buttons <= 0;
            tx_valid <= 0;
        end else begin
            if (tx_valid && tx_ready)
                tx_valid <= 0;
            case (state)
                WAIT_HOST: if (rx_valid && rx_data == 8'ha5 && !tx_valid) begin
                    tx_data <= 8'h52;
                    tx_valid <= 1;
                    state <= INGEST;
                end
                INGEST: if (rx_valid) begin
                    write_data <= {rx_data, write_data[511:8]};
                    crc <= crc_next(crc, rx_data);
                    byte_index <= byte_index + 1'b1;
                    if (&byte_index)
                        state <= PUSH;
                end
                PUSH: if (command) state <= PUSH_WAIT;
                PUSH_WAIT: if (done) state <= failed ? FAILED : PULL;
                PULL: if (command) state <= PULL_WAIT;
                PULL_WAIT: if (done) begin
                    mismatch <= failed || read_data != write_data;
                    state <= AFTER_LINE;
                end
                AFTER_LINE: begin
                    if (mismatch)
                        state <= FAILED;
                    else if (wad && line == 17'(WAD_LINES - 1))
                        state <= CHECK_CRC;
                    else begin
                        if (!wad && line == 17'(GAME_LINES - 1)) begin
                            wad <= 1;
                            line <= 0;
                        end else
                            line <= line + 1'b1;
                        state <= INGEST;
                    end
                end
                CHECK_CRC: if (rx_valid) begin
                    host_crc <= {rx_data, host_crc[23:8]};
                    crc_index <= crc_index + 1'b1;
                    if (&crc_index) begin
                        if ({rx_data, host_crc} == ~crc) begin
                            loaded <= 1;
                            state <= RUN;
                            tx_data <= 8'h4f;
                            tx_valid <= 1;
                        end else
                            state <= FAILED;
                    end
                end
                RUN: if (rx_valid) buttons <= rx_data;
                FAILED: if (!boot_error) begin
                    boot_error <= 1;
                    tx_data <= 8'h45;
                    tx_valid <= 1;
                end
                default: state <= FAILED;
            endcase
            if ((rx_error && state != RUN) ||
                (rx_valid && state >= PUSH && state <= AFTER_LINE))
                state <= FAILED;
        end
    end
endmodule
