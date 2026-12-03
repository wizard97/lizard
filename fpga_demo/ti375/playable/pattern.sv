module adv7511_config #(
    parameter integer QUARTER = 186,
    parameter integer WAIT_TICKS = 40000
)(
    input wire clk, scl_in, sda_in,
    output reg scl_low, sda_low,
    output reg configured, nack_seen
);
    localparam [3:0] WAIT_BUS=0, START=1, BIT_SETUP=2, SCL_RELEASE=3,
                     BIT_SAMPLE=4, BIT_FALL=5, STOP_SETUP=6,
                     STOP_CLOCK=7, STOP_RELEASE=8, NEXT=9, FINISHED=10;
    localparam [4:0] LAST_REGISTER = 26;
    localparam integer DIV_BITS = QUARTER <= 1 ? 1 : $clog2(QUARTER);
    localparam integer WAIT_BITS = WAIT_TICKS <= 1 ? 1 : $clog2(WAIT_TICKS);
    reg [DIV_BITS-1:0] divider = 0;
    reg [WAIT_BITS-1:0] delay_count = 0;
    reg [3:0] state = WAIT_BUS;
    reg [4:0] index = 0;
    reg [1:0] byte_index = 0;
    reg [3:0] bit_index = 7;
    reg [7:0] pending_byte = 0;
    reg transaction_nack = 0;
    reg [1:0] scl_sync = 2'b11, sda_sync = 2'b11;
    initial begin
        scl_low = 0;
        sda_low = 0;
        configured = 0;
        nack_seen = 0;
    end

    function automatic [15:0] register_write(input [4:0] i);
        case (i)
            0: register_write = 16'hd6c0; // force internal HPD for a standalone test
            1: register_write = 16'h4110; // power up the transmitter
            2: register_write = 16'h9803;
            3: register_write = 16'h9c30;
            4: register_write = 16'h9d61; // input clock x1
            5: register_write = 16'ha2a4;
            6: register_write = 16'ha3a4;
            7: register_write = 16'hde10;
            8: register_write = 16'he0d0;
            9: register_write = 16'hf900;
            10: register_write = 16'h1501; // YCbCr 4:2:2, separate sync
            11: register_write = 16'h16b8; // 8-bit components, style 1, 4:2:2 output
            12: register_write = 16'h1702; // sync passthrough, aspect controls
            13: register_write = 16'h1846; // CSC disabled
            14: register_write = 16'h4808; // right justified, normal bit order
            15: register_write = 16'h4c04; // 8-bit output
            16: register_write = 16'h5528; // AVI color space and active format
            17: register_write = 16'h56a8; // BT.709, 16:9, same active aspect
            18: register_write = 16'h5700;
            19: register_write = 16'h5804; // 720p60 VIC
            20: register_write = 16'h5900;
            21: register_write = 16'h4410; // send the AVI InfoFrame
            22: register_write = 16'h4080; // general control packets
            23: register_write = 16'haf16; // HDMI, HDCP off
            24: register_write = 16'hba60; // zero input clock delay
            25: register_write = 16'he460;
            26: register_write = 16'hfa7d;
            default: register_write = 0;
        endcase
    endfunction
    wire [15:0] entry = register_write(index);

    always @(posedge clk) begin
        scl_sync <= {scl_sync[0], scl_in};
        sda_sync <= {sda_sync[0], sda_in};
        if (divider != DIV_BITS'(QUARTER-1))
            divider <= divider + 1'b1;
        else begin
            divider <= 0;
            case (state)
                WAIT_BUS: if (delay_count != WAIT_BITS'(WAIT_TICKS-1))
                    delay_count <= delay_count + 1'b1;
                else if (scl_sync[1] && sda_sync[1]) begin
                    delay_count <= 0;
                    transaction_nack <= 0;
                    sda_low <= 1; // START while SCL is high
                    pending_byte <= 8'h72; // seven-bit address 0x39, write
                    bit_index <= 7;
                    byte_index <= 0;
                    state <= START;
                end
                START: begin scl_low <= 1; state <= BIT_SETUP; end
                BIT_SETUP: begin
                    sda_low <= bit_index <= 7 && !pending_byte[bit_index[2:0]];
                    state <= SCL_RELEASE;
                end
                SCL_RELEASE: begin scl_low <= 0; state <= BIT_SAMPLE; end
                BIT_SAMPLE: if (scl_sync[1]) begin
                    if (bit_index == 8 && sda_sync[1]) begin
                        transaction_nack <= 1;
                        nack_seen <= 1;
                    end
                    state <= BIT_FALL;
                end
                BIT_FALL: begin
                    scl_low <= 1;
                    if (bit_index == 8) begin
                        if (transaction_nack || byte_index == 2)
                            state <= STOP_SETUP;
                        else begin
                            pending_byte <= byte_index == 0 ? entry[15:8] : entry[7:0];
                            byte_index <= byte_index + 1'b1;
                            bit_index <= 7;
                            state <= BIT_SETUP;
                        end
                    end else begin
                        bit_index <= bit_index == 0 ? 4'd8 : bit_index - 1'b1;
                        state <= BIT_SETUP;
                    end
                end
                STOP_SETUP: begin sda_low <= 1; state <= STOP_CLOCK; end
                STOP_CLOCK: begin scl_low <= 0; state <= STOP_RELEASE; end
                STOP_RELEASE: if (scl_sync[1]) begin sda_low <= 0; state <= NEXT; end
                NEXT: begin
                    if (transaction_nack) begin
                        index <= 0;
                        state <= WAIT_BUS;
                    end else if (index == LAST_REGISTER) begin
                        configured <= 1;
                        nack_seen <= 0;
                        state <= FINISHED;
                    end else begin
                        index <= index + 1'b1;
                        delay_count <= WAIT_BITS'(WAIT_TICKS-1);
                        state <= WAIT_BUS;
                    end
                end
                default: ;
            endcase
        end
    end
endmodule
