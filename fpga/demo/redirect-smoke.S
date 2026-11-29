    .section .text
    .globl _start
    .option norvc
_start:
    li t0, 0x2000000000000000
    csrw 0x7c0, t0                 # Start dummy frame 0.
    li t0, 0x2100000000004000
    csrw 0x7c0, t0                 # Finish dummy frame 0.
    li t0, 0x2000000000000001
    csrw 0x7c0, t0                 # Start frame 1 and switch to slow memory.
    li a0, 0
    jal ra, target
    li t1, 42
    bne a0, t1, failed
    li t0, 0x2100000100004000
    csrw 0x7c0, t0                 # Report success with an empty framebuffer.
1:  j 1b

    .balign 4
target:
    li a0, 42                     # A delayed redirect must fetch this first.
    ret

failed:
    li t0, 0xef00000000000001
    csrw 0x7c0, t0
2:  j 2b
