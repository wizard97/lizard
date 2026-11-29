// M12L64322A with CAS latency 2. Four 32-bit beats per read
// fill a 16-byte cache line. Writes use two consecutive single-word commands.
// The board ties DQM low. Partial writes merge the bytes of a preceding read.
module i9_sdram #(
    parameter integer STARTUP_CYCLES = 5250,
    parameter integer REFRESH_CYCLES = 300,
    parameter integer CLOCK_KHZ = 25000
) (
    input wire clk, reset,
    input wire valid, write,
    input wire [22:3] addr,
    input wire [7:0] mask,
    input wire [63:0] wdata,
    output wire ready,
    output wire done,
    output reg [127:0] rdata,
    output reg [2:0] command,
    output reg [1:0] bank,
    output reg [10:0] address,
    output wire dq_oe,
    output wire [31:0] dq_out,
    input wire [31:0] dq_in
);
    localparam [2:0] NOP=3'b111, ACT=3'b011, PRE=3'b010, REF=3'b001,
                     MRS=3'b000, RD=3'b101, WR=3'b100;
    localparam [4:0] INIT=0, INIT_PRE=1, INIT_REF1=2, INIT_REF2=3, INIT_MODE=4,
        IDLE=5, PRE_BANK=6, ACT_ROW=7, READ_2=8, READ_CMD=9,
        CAS_WAIT=10, READ_LOW=11, READ_HIGH=12, MERGE=13, WRITE_CMD=14,
        WRITE_HIGH=15, COMPLETE=16, REF_PRE=17, REF_CMD=18, WAIT=19, READ_3=20;
    reg [4:0] state, after_wait;
    // Allow 21 ns for precharge and activate-to-column and 64 ns for refresh.
    localparam integer ROW_DELAY = (21 * CLOCK_KHZ + 999999) / 1000000;
    localparam integer PRE_DELAY = ROW_DELAY > 2 ? ROW_DELAY : 2;
    localparam integer REF_DELAY_MIN = (64 * CLOCK_KHZ + 999999) / 1000000;
    localparam integer REF_DELAY = REF_DELAY_MIN > 3 ? REF_DELAY_MIN : 3;
    localparam integer WAIT_BITS = $clog2(STARTUP_CYCLES + 1);
    localparam integer REFRESH_BITS = $clog2(REFRESH_CYCLES + 1);
    reg [WAIT_BITS-1:0] wait_count;
    reg [REFRESH_BITS-1:0] refresh_age;
    reg [3:0] row_open;
    reg [10:0] open_rows [0:3];
    reg [1:0] req_bank;
    reg [10:0] req_row;
    reg [7:0] req_col;
    reg [7:0] req_mask;
    reg req_write;
    reg [63:0] req_data;
    wire refresh_due = refresh_age >= REFRESH_BITS'(REFRESH_CYCLES);

    assign ready = state == IDLE && !refresh_due && !reset;
    assign done = state == COMPLETE;
    assign dq_oe = state == WRITE_CMD || state == WRITE_HIGH;
    assign dq_out = state == WRITE_CMD ? req_data[31:0] : req_data[63:32];

    always @* begin
        command = NOP;
        bank = req_bank;
        address = 0;
        case (state)
            INIT_PRE, REF_PRE: begin command = PRE; address[10] = 1; end
            PRE_BANK: command = PRE;
            INIT_REF1, INIT_REF2, REF_CMD: command = REF;
            INIT_MODE: begin command = MRS; bank = 0; address = 11'h222; end
            ACT_ROW: begin command = ACT; address = req_row; end
            READ_CMD: begin command = RD; address[7:0] = {req_col[7:2], 2'b0}; end
            WRITE_CMD, WRITE_HIGH: begin
                command = WR;
                address[7:0] = {req_col[7:1], state == WRITE_HIGH};
            end
            default: ;
        endcase
    end

    always @(posedge clk) begin
        if (reset) begin
            state <= INIT;
            wait_count <= WAIT_BITS'(STARTUP_CYCLES);
            refresh_age <= 0;
            row_open <= 0;
        end else begin
            if (!(&refresh_age))
                refresh_age <= refresh_age + 1'b1;
            case (state)
                INIT: begin state <= WAIT; after_wait <= INIT_PRE; end
                INIT_PRE: begin
                    state <= WAIT; wait_count <= WAIT_BITS'(PRE_DELAY - 2); after_wait <= INIT_REF1;
                end
                INIT_REF1: begin
                    state <= WAIT; wait_count <= WAIT_BITS'(REF_DELAY - 2); after_wait <= INIT_REF2;
                end
                INIT_REF2: begin
                    state <= WAIT; wait_count <= WAIT_BITS'(REF_DELAY - 2); after_wait <= INIT_MODE;
                end
                INIT_MODE: begin
                    state <= WAIT; wait_count <= 1; after_wait <= IDLE;
                    refresh_age <= 0;
                end
                IDLE: if (refresh_due) begin
                    state <= REF_PRE;
                end else if (valid) begin
                    {req_row, req_bank, req_col[7:1]} <= addr;
                    req_col[0] <= 0;
                    req_write <= write;
                    req_mask <= mask;
                    req_data <= wdata;
                    if (!row_open[addr[11:10]])
                        state <= ACT_ROW;
                    else if (open_rows[addr[11:10]] == addr[22:12])
                        state <= write && (&mask) ? WRITE_CMD : READ_CMD;
                    else
                        state <= PRE_BANK;
                end
                PRE_BANK: if (ROW_DELAY == 1) begin
                    state <= ACT_ROW;
                end else begin
                    state <= WAIT;
                    wait_count <= WAIT_BITS'(ROW_DELAY - 2);
                    after_wait <= ACT_ROW;
                end
                ACT_ROW: begin
                    row_open[req_bank] <= 1;
                    open_rows[req_bank] <= req_row;
                    if (ROW_DELAY == 1) begin
                        state <= req_write && (&req_mask) ? WRITE_CMD : READ_CMD;
                    end else begin
                        state <= WAIT;
                        wait_count <= WAIT_BITS'(ROW_DELAY - 2);
                        after_wait <= req_write && (&req_mask) ? WRITE_CMD : READ_CMD;
                    end
                end
                READ_CMD: state <= CAS_WAIT;
                CAS_WAIT: state <= READ_LOW;
                READ_LOW: begin rdata[31:0] <= dq_in; state <= READ_HIGH; end
                READ_HIGH: begin rdata[63:32] <= dq_in; state <= READ_2; end
                READ_2: begin rdata[95:64] <= dq_in; state <= READ_3; end
                READ_3: begin
                    rdata[127:96] <= dq_in;
                    state <= req_write ? MERGE : COMPLETE;
                end
                MERGE: begin
                    for (integer lane = 0; lane < 8; lane = lane + 1)
                        if (!req_mask[lane])
                            req_data[lane*8 +: 8] <= req_col[1] ?
                                rdata[64 + lane*8 +: 8] : rdata[lane*8 +: 8];
                    state <= WRITE_CMD;
                end
                WRITE_CMD: state <= WRITE_HIGH;
                // COMPLETE and IDLE leave at least two clocks before precharge.
                WRITE_HIGH: state <= COMPLETE;
                COMPLETE: state <= IDLE;
                REF_PRE: begin
                    row_open <= 0;
                    state <= WAIT; wait_count <= WAIT_BITS'(PRE_DELAY - 2); after_wait <= REF_CMD;
                end
                REF_CMD: begin
                    refresh_age <= 0;
                    state <= WAIT; wait_count <= WAIT_BITS'(REF_DELAY - 2); after_wait <= IDLE;
                end
                WAIT: if (wait_count == 0)
                    state <= after_wait;
                else
                    wait_count <= wait_count - 1'b1;
                default: state <= INIT;
            endcase
        end
    end
endmodule
