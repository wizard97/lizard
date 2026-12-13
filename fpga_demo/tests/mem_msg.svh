// Packed reference layout for the processor's MemMsg(1, 2, 64, 8).
// Keep this independent of the PyMTL decoder under test.
localparam logic [3:0] READ = 4'd0;

typedef struct packed {
    logic [3:0] opcode;
    logic opaque;
    logic [63:0] addr;
    logic [2:0] length;
    logic [63:0] data;
} request_t;

typedef struct packed {
    logic [3:0] opcode;
    logic opaque;
    logic [1:0] test;
    logic [1:0] status;
    logic [2:0] length;
    logic [63:0] data;
} response_t;
