"""Lower the synchronous predictor memories for the FPGA synthesis flows."""
import re


def ram_module(name, index_bits, data_bits, force_block):
    """Emit a synchronous read-first RAM using RAM10 lanes or ECP5 inference."""
    # RAM10 supports 512x20, 1024x10, 2048x5 or 4096x2. The counters
    # always fit in one narrow lane regardless of BTB depth.
    if not 1 <= index_bits <= 12:
        raise ValueError('Unsupported predictor address width')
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

    return """module {name} (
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


def map_synchronous_memory(rtl, memory, force_block):
    """Replace only the array, preserving SynchronousRAM's forwarding logic."""
    name = memory.class_name
    storage = name + "_fpga_storage"
    source = re.search(r"(?ms)^module " + re.escape(name) + r"\b.*?^endmodule", rtl)
    if source is None:
        raise ValueError("Missing translated predictor memory " + name)
    block = source.group()
    pattern = r"(?ms)^  always @.*?\n  end\n"
    arrays = [node for node in re.finditer(pattern, block)
              if 'regs[' in node.group() and 'ram_word' in node.group()]
    if (len(arrays) != 1 or memory.interface.ReadEnable or memory.interface.ByteEnable
            or len(memory.read_result_data) != 1 or len(memory.write_data) != 1):
        raise ValueError("Expected one ungated 1R1W array in " + name)
    array = arrays[0]
    inst = """  {storage} fpga_storage (
      .clk(clk), .reset(reset),
      .read_next_addr$000(set_read_address_addr$000),
      .write_call$000(write_call$000), .write_addr$000(write_addr$000),
      .write_data$000(write_data$000), .read_data$000(ram_word)
  );
""".format(storage=storage)
    block = block[:array.start()] + inst + block[array.end():]
    block = re.sub(r"(?m)^  logic[^;\n]*\bregs\s*\[[^\n]+\n", "", block)
    primitive = ram_module(storage, memory.interface.Addr.nbits,
                           memory.interface.Data.nbits, force_block)
    return rtl[:source.start()] + block + rtl[source.end():] + "\n" + primitive + "\n"


def map_predictor_memories(rtl, predictor, board):
    """Map the cached board profiles' fast BTB, weight, RAS and target RAMs."""
    fast = [predictor.btb.fetch_targets, predictor.btb.fetch_counters,
            predictor.direction.banks[0].predict_ram]
    # One translated module serves all instances of the same geometry.
    mapped = set()
    for memory in fast + [predictor.ras.snapshot, predictor.jump_targets.ram]:
        if memory.class_name not in mapped:
            rtl = map_synchronous_memory(rtl, memory, board == 'i9' and memory in fast)
            mapped.add(memory.class_name)
    return rtl
