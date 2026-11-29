module lizard_issue_queue #(
    parameter integer SLOTS = 8,
    parameter bit LATE_KILL = 1,
    parameter bit REGISTERED_CREDIT = 0,
    parameter bit BRANCH_BITMAP = 0
) (
    input wire clk, reset,
    input wire [4:0] kill_notify,
    input wire [1:0] notify,
    input wire [5:0] tag0, tag1,
    input wire add_call,
    input wire [166:0] add_value,
    output wire add_ready,
    input wire remove_call,
    output wire remove_ready,
    output wire [166:0] remove_value,
    output wire [SLOTS-1:0] live, ready,
    output wire [SLOTS*167-1:0] slot_values
);
    reg [SLOTS-1:0] occupied;
    wire [SLOTS-1:0] killed, ordered, winner, eligible, allowed, issued;
    wire [SLOTS-1:0] shift_in, shift_out;
    wire [SLOTS-1:0] resident = LATE_KILL ? occupied : live;
    wire [1:0] squash = kill_notify[2:1];
    wire [1:0] clear = kill_notify[4:3];
    wire [1:0] membership [SLOTS-1:0];
    wire [166:0] slot [0:SLOTS];
    wire [166:0] tree [0:2*SLOTS-2];

    function automatic wake(input [5:0] tag);
        wake = (notify[0] && tag == tag0) || (notify[1] && tag == tag1);
    endfunction

    assign live = occupied & ~killed;
    assign remove_ready = |(winner & allowed);
    assign issued = (winner & allowed) & {SLOTS{remove_call}};
    assign remove_value = tree[0];
    // A hole anywhere in the queue lets compaction vacate the tail even
    // when nothing issues. The credit version only uses clocked occupancy.
    assign add_ready = REGISTERED_CREDIT ? !(&occupied) :
                       !resident[SLOTS-1] || issued[SLOTS-1] || shift_out[SLOTS-1];
    assign slot[SLOTS] = {
        add_value[166], add_value[165] || !add_value[166] || wake(add_value[164:159]),
        add_value[164:158], add_value[157] || !add_value[158] || wake(add_value[156:151]),
        add_value[156:0]
    };

    if (BRANCH_BITMAP) begin : bitmap
        reg [SLOTS-1:0] members [1:0];
        assign killed = (members[0] & {SLOTS{squash[0]}}) |
                        (members[1] & {SLOTS{squash[1]}}) | {SLOTS{kill_notify[0]}};
        for (genvar b = 0; b < 2; b = b+1) begin : branch
            wire [SLOTS-1:0] retained = members[b] & {SLOTS{!clear[b]}};
            wire [SLOTS-1:0] inserted = SLOTS'(add_call && add_value[1+b]) << (SLOTS-1);
            always @(posedge clk) begin
                if (reset)
                    members[b] <= 0;
                else
                    members[b] <= (retained & ~shift_in) |
                                  ((retained >> 1) & shift_in) | inserted;
            end
        end
        for (genvar i = 0; i < SLOTS; i = i+1)
            assign membership[i] = {members[1][i], members[0][i]};
    end

    for (genvar i = 0; i < SLOTS; i = i+1) begin : entry
        localparam [SLOTS-1:0] OLDER = SLOTS'((1 << i) - 1);
        reg [166:0] payload;
        reg src0_ready, src1_ready;
        wire wake0 = payload[166] && wake(payload[164:159]);
        wire wake1 = payload[158] && wake(payload[156:151]);
        wire [1:0] remaining = membership[i] & ~clear;

        if (!BRANCH_BITMAP) begin : entry_mask
            reg [1:0] mask;
            assign membership[i] = mask;
            assign killed[i] = kill_notify[0] || |(mask & squash);
            always @(posedge clk)
                if (shift_in[i])
                    mask <= slot[i+1][2:1];
                else
                    mask <= remaining;
        end

        assign slot[i] = {payload[166], src0_ready || wake0, payload[164:158],
                          src1_ready || wake1, payload[156:3], remaining, payload[0]};
        assign slot_values[i*167 +: 167] = slot[i];
        assign ordered[i] = payload[0];
        assign ready[i] = live[i] && src0_ready && src1_ready;
        assign eligible[i] = resident[i] && src0_ready && src1_ready;
        assign winner[i] = eligible[i] && !(|(eligible & OLDER));
        // Stores wait for all older memory operations. A younger load
        // cannot pass an older store still in the queue.
        assign allowed[i] = !(|(resident & OLDER & ordered)) &&
                            (!ordered[i] || !(|(resident & OLDER)));
        // The late-kill dispatcher tests the original mask before clearing it.
        wire [166:0] selected = LATE_KILL ? {slot[i][166:3], membership[i], slot[i][0]} : slot[i];
        assign tree[SLOTS-1+i] = winner[i] ? selected : 167'b0;

        if (i == 0)
            assign shift_out[i] = 1'b0;
        else
            assign shift_out[i] = shift_in[i-1];

        if (i == SLOTS-1) begin : tail
            assign shift_in[i] = add_call;
        end else begin : move
            assign shift_in[i] = (!resident[i] || issued[i] || shift_out[i]) &&
                                  resident[i+1] && !issued[i+1];
        end

        always @(posedge clk) begin
            if (reset) begin
                occupied[i] <= 0;
            end else if (shift_in[i]) begin
                // A newly added operation already carries the rename stage's
                // mask. An old operation moved during recovery can be killed.
                if (i == SLOTS-1)
                    occupied[i] <= 1;
                else
                    occupied[i] <= !killed[i+1];
            end else if (issued[i] || shift_out[i] || killed[i]) begin
                occupied[i] <= 0;
            end
            if (shift_in[i]) begin
                payload <= slot[i+1];
                src0_ready <= slot[i+1][165];
                src1_ready <= slot[i+1][157];
            end else if (occupied[i]) begin
                src0_ready <= src0_ready || wake0;
                src1_ready <= src1_ready || wake1;
            end
        end
    end

    for (genvar i = 0; i < SLOTS-1; i = i+1)
        assign tree[i] = tree[2*i+1] | tree[2*i+2];
endmodule

// Store ID allocation keeps the original four-ID free list and its timing
// rules. Only the information used to undo speculative allocations changes.
module lizard_store_checkpoints #(parameter bit STORE_OWNERS = 0) (
    input wire clk, reset,
    input wire alloc_call, free_call,
    input wire [1:0] free_index,
    output wire [1:0] alloc_index,
    output wire [3:0] alloc_mask, free_state,
    output wire alloc_ready,
    input wire snapshot, snapshot_id, restore, restore_id,
    input wire rollback,
    input wire [3:0] rollback_state,
    input wire [1:0] active_branches, ended_branches
);
    wire [3:0] allocated = alloc_mask & {4{alloc_call}};
    wire [1:0] start_bank = {snapshot && snapshot_id, snapshot && !snapshot_id};
    wire [3:0] release_mask;
    wire release_call = restore && !(snapshot && snapshot_id == restore_id);

    FreeList_0x5e76414d8ced00ac free_list (
        .clk(clk), .reset(reset),
        .alloc_call$000(alloc_call), .alloc_index$000(alloc_index),
        .alloc_mask$000(alloc_mask), .alloc_rdy$000(alloc_ready),
        .free_call$000(free_call), .free_index$000(free_index),
        .get_state_state(free_state),
        .release_call(release_call), .release_mask(release_mask),
        .set_call(rollback), .set_state(rollback_state)
    );

    if (STORE_OWNERS) begin : per_store
        wire [1:0] retain = ~(ended_branches | start_bank);
        for (genvar i = 0; i < 4; i = i+1) begin : slot
            reg [1:0] owner;
            // Restore observes an allocation on this edge, as in the
            // original write-through allocation log.
            wire [1:0] current = allocated[i] ? active_branches : owner;
            assign release_mask[i] = (allocated[i] || !free_state[i]) && current[restore_id];
            always @(posedge clk) begin
                if (reset || rollback || (free_call && free_index == 2'(i)))
                    owner <= 0;
                else
                    owner <= current & retain;
            end
        end
    end else begin : per_branch
        reg [1:0] clear_pending;
        wire [3:0] effective [1:0];
        always @(posedge clk) begin
            if (reset)
                clear_pending <= 0;
            else
                clear_pending <= start_bank;
        end
        for (genvar b = 0; b < 2; b = b+1) begin : bank
            reg [3:0] allocations;
            // A reserved bank is logically empty as soon as it is reused.
            // Merge the first younger store while clearing the old contents.
            assign effective[b] = (allocations & {4{!clear_pending[b]}}) | allocated;
            always @(posedge clk) begin
                if (reset)
                    allocations <= 0;
                else
                    allocations <= effective[b];
            end
        end
        assign release_mask = effective[restore_id];
    end
endmodule
