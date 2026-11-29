module CompactingIssueQueue_0x5432e55168c8a13e
(
  input  logic [   0:0] add_call,
  output logic  [   0:0] add_rdy,
  input  logic [ 166:0] add_value,
  input  logic [   0:0] clk,
  input  logic [   4:0] kill_notify_msg,
  input  logic [   0:0] notify_call$000,
  input  logic [   0:0] notify_call$001,
  input  logic [   5:0] notify_tag$000,
  input  logic [   5:0] notify_tag$001,
  input  logic [   0:0] remove_call,
  output logic  [   0:0] remove_rdy,
  output logic [ 166:0] remove_value,
  input  logic [   0:0] reset
);
  wire [3:0] live, ready;
  wire [667:0] slot_values;
  lizard_issue_queue #(.SLOTS(4), .LATE_KILL(1),
                       .REGISTERED_CREDIT(0),
                       .BRANCH_BITMAP(0)) queue (
    .clk(clk), .reset(reset), .kill_notify(kill_notify_msg),
    .notify({notify_call$001, notify_call$000}),
    .tag0(notify_tag$000), .tag1(notify_tag$001), .add_call(add_call),
    .add_ready(add_rdy), .add_value(add_value), .remove_call(remove_call),
    .remove_ready(remove_rdy), .remove_value(remove_value),
    .live(live), .ready(ready), .slot_values(slot_values)
  );
`ifdef VERILATOR
  wire slots_$000$status_valid = live[0];
  wire slots_$000$status_ready = ready[0];
  wire [166:0] slots_$000$peek_value = slot_values[0*167 +: 167];
  wire slots_$001$status_valid = live[1];
  wire slots_$001$status_ready = ready[1];
  wire [166:0] slots_$001$peek_value = slot_values[1*167 +: 167];
  wire slots_$002$status_valid = live[2];
  wire slots_$002$status_ready = ready[2];
  wire [166:0] slots_$002$peek_value = slot_values[2*167 +: 167];
  wire slots_$003$status_valid = live[3];
  wire slots_$003$status_ready = ready[3];
  wire [166:0] slots_$003$peek_value = slot_values[3*167 +: 167];
`endif
endmodule // CompactingIssueQueue_0x5432e55168c8a13e

module CompactingIssueQueue_0x17399ea35d5e509
(
  input  logic [   0:0] add_call,
  output logic  [   0:0] add_rdy,
  input  logic [ 166:0] add_value,
  input  logic [   0:0] clk,
  input  logic [   4:0] kill_notify_msg,
  input  logic [   0:0] notify_call$000,
  input  logic [   0:0] notify_call$001,
  input  logic [   5:0] notify_tag$000,
  input  logic [   5:0] notify_tag$001,
  input  logic [   0:0] remove_call,
  output logic  [   0:0] remove_rdy,
  output logic [ 166:0] remove_value,
  input  logic [   0:0] reset
);
  wire [5:0] live, ready;
  wire [1001:0] slot_values;
  lizard_issue_queue #(.SLOTS(6), .LATE_KILL(1),
                       .REGISTERED_CREDIT(1),
                       .BRANCH_BITMAP(0)) queue (
    .clk(clk), .reset(reset), .kill_notify(kill_notify_msg),
    .notify({notify_call$001, notify_call$000}),
    .tag0(notify_tag$000), .tag1(notify_tag$001), .add_call(add_call),
    .add_ready(add_rdy), .add_value(add_value), .remove_call(remove_call),
    .remove_ready(remove_rdy), .remove_value(remove_value),
    .live(live), .ready(ready), .slot_values(slot_values)
  );
`ifdef VERILATOR
  wire slots_$000$status_valid = live[0];
  wire slots_$000$status_ready = ready[0];
  wire [166:0] slots_$000$peek_value = slot_values[0*167 +: 167];
  wire slots_$001$status_valid = live[1];
  wire slots_$001$status_ready = ready[1];
  wire [166:0] slots_$001$peek_value = slot_values[1*167 +: 167];
  wire slots_$002$status_valid = live[2];
  wire slots_$002$status_ready = ready[2];
  wire [166:0] slots_$002$peek_value = slot_values[2*167 +: 167];
  wire slots_$003$status_valid = live[3];
  wire slots_$003$status_ready = ready[3];
  wire [166:0] slots_$003$peek_value = slot_values[3*167 +: 167];
  wire slots_$004$status_valid = live[4];
  wire slots_$004$status_ready = ready[4];
  wire [166:0] slots_$004$peek_value = slot_values[4*167 +: 167];
  wire slots_$005$status_valid = live[5];
  wire slots_$005$status_ready = ready[5];
  wire [166:0] slots_$005$peek_value = slot_values[5*167 +: 167];
`endif
endmodule // CompactingIssueQueue_0x17399ea35d5e509

module SnapshottingFreeList_0x77cbd236bae90ed1
(
  input wire [1:0] checkpoint_active, checkpoint_ended,
  input  logic [   0:0] alloc_call$000,
  output logic [   1:0] alloc_index$000,
  output logic [   3:0] alloc_mask$000,
  output logic [   0:0] alloc_rdy$000,
  input  logic [   0:0] clk,
  input  logic [   0:0] free_call$000,
  input  logic [   1:0] free_index$000,
  output logic [   3:0] get_state_state,
  input  logic [   0:0] reset,
  input  logic [   0:0] reset_alloc_tracking_call,
  input  logic [   0:0] reset_alloc_tracking_target_id,
  input  logic [   0:0] revert_allocs_call,
  input  logic [   0:0] revert_allocs_source_id,
  input  logic [   0:0] set_call,
  input  logic [   3:0] set_state
);
  lizard_store_checkpoints #(.STORE_OWNERS(1)) store_checkpoints (
    .clk(clk), .reset(reset),
    .alloc_call(alloc_call$000), .alloc_index(alloc_index$000),
    .alloc_mask(alloc_mask$000), .alloc_ready(alloc_rdy$000),
    .free_call(free_call$000), .free_index(free_index$000), .free_state(get_state_state),
    .snapshot(reset_alloc_tracking_call), .snapshot_id(reset_alloc_tracking_target_id),
    .restore(revert_allocs_call), .restore_id(revert_allocs_source_id),
    .rollback(set_call), .rollback_state(set_state),
    .active_branches(checkpoint_active), .ended_branches(checkpoint_ended)
  );
endmodule // SnapshottingFreeList_0x77cbd236bae90ed1
