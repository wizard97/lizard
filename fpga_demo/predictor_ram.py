"""Lower the synchronous predictor memories for the FPGA synthesis flows."""
import re


def map_predictor_ram(rtl, name, index_bits, data_bits, force_block=False):
    if data_bits == 2 or index_bits == 12:
        lane, address_width = 2, 12
    elif index_bits == 11:
        lane, address_width = 5, 11
    elif index_bits == 10:
        lane, address_width = 10, 10
    else:
        lane, address_width = 20, 9
    lanes = (data_bits + lane - 1) // lane
    depth = 1 << index_bits
    pad_data = lanes * lane - data_bits
    pad_address = address_width - index_bits

    def extend(name, padding):
        if padding == 0:
            return name
        return "{{{}'b0, {}}}".format(padding, name)

    module = """module {name} (
    input wire clk, reset,
    input wire [{index_msb}:0] read_next_addr$000, write_addr$000,
    input wire write_call$000,
    input wire [{data_msb}:0] write_data$000,
    output wire [{data_msb}:0] read_data$000
);
`ifdef LIZARD_EFX_PREDICTOR_RAM
    wire [{packed_msb}:0] write_word = {write_word};
    wire [{packed_msb}:0] read_word;
    assign read_data$000 = read_word[{data_msb}:0];

    for (genvar lane = 0; lane < {lanes}; lane = lane + 1) begin : lane_ram
        EFX_RAM10 #(.READ_WIDTH({lane_width}), .WRITE_WIDTH({lane_width}),
                    .OUTPUT_REG(0)) ram (
            .WCLK(clk), .WE({{2{{write_call$000}}}}), .WCLKE(1'b1), .WADDREN(1'b1),
            .WDATA(write_word[lane*{lane_width} +: {lane_width}]), .WADDR({waddr}),
            .RCLK(clk), .RE(1'b1), .RST(1'b0), .RADDREN(1'b1),
            .RDATA(read_word[lane*{lane_width} +: {lane_width}]), .RADDR({raddr})
        );
    end
`else
    {ram_style}reg [{data_msb}:0] words [0:{last_row}];
    reg [{data_msb}:0] read_word;
    assign read_data$000 = read_word;
    always @(posedge clk) begin
        if (write_call$000)
            words[write_addr$000] <= write_data$000;
        read_word <= words[read_next_addr$000];
    end
`endif
endmodule""".format(
        ram_style='(* ram_style = "block" *) ' if force_block else '',
        name=name, index_msb=index_bits - 1, data_msb=data_bits - 1,
        packed_msb=lanes * lane - 1, write_word=extend('write_data$000', pad_data),
        lanes=lanes, lane_width=lane, last_row=depth - 1,
        waddr=extend('write_addr$000', pad_address),
        raddr=extend('read_next_addr$000', pad_address))
    pattern = r'^module ' + re.escape(name) + r'\b[\s\S]*?^endmodule[^\n]*'
    replaced, count = re.subn(pattern, lambda _: module, rtl, flags=re.M)
    if count != 1:
        raise ValueError("Expected one synchronous predictor RAM module " + name)
    return replaced


def map_predictor_memories(rtl, predictor, force_frontend_block=False):
    memories = []
    forced = set()
    if hasattr(predictor, 'direction'):
        # The prediction and training copies use the same RAM module.
        direction = predictor.direction
        if hasattr(direction, 'banks'):
            weights = direction.banks[0].predict_ram.ram
            memories.append(weights)
            if force_frontend_block:
                forced.add(weights.class_name)
        else:
            memories.append(direction.predict_ram.ram)
    if hasattr(predictor, 'fast_target_ram'):
        fast = (predictor.fast_target_ram.ram, predictor.fast_counter_ram.ram)
        memories.extend(fast)
        if force_frontend_block:
            forced.update(memory.class_name for memory in fast)
    if hasattr(predictor, 'jump_targets'):
        memories.append(predictor.jump_targets.ram.ram)
    if hasattr(predictor.ras, 'checkpoint_ram'):
        memories.append(predictor.ras.checkpoint_ram.ram)
    for memory in memories:
        rtl = map_predictor_ram(rtl, memory.class_name,
                                memory.interface.Addr.nbits,
                                memory.interface.Data.nbits,
                                force_block=memory.class_name in forced)
    return rtl
