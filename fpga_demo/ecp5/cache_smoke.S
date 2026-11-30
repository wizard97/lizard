    .section .text
    .option norvc
    .globl _start
_start:
    li t0, 0x2000000000000000
    csrw 0x7c0, t0
    li t0, 0x2100000000008000
    csrw 0x7c0, t0
    li t0, 0x2000000000000001
    csrw 0x7c0, t0

    la s0, target
    jalr ra, s0, 0
    li t1, 17
    bne a0, t1, failed
    jalr ra, s0, 8                 # Return words from both refill beats.
    li t1, 23
    bne a0, t1, failed

    li t0, 0x02a00513             # Encode addi a0, zero, 42.
    sw t0, 0(s0)
    fence.i
    jalr ra, s0, 0
    li t1, 42
    bne a0, t1, failed

    jal ra, conflicting_target    # Same cache index, different tag.
    li t1, 51
    bne a0, t1, failed
    jalr ra, s0, 0
    li t1, 42
    bne a0, t1, failed

    li t0, 0x2100000100008000
    csrw 0x7c0, t0
1:  j 1b

failed:
    li t0, 0xef00000000000001
    csrw 0x7c0, t0
2:  j 2b

    .org 0x100
target:
    li a0, 17
    ret
    li a0, 23
    ret

    .ifndef CACHE_BYTES
    .equ CACHE_BYTES, 4096
    .endif
    .org 0x100 + CACHE_BYTES
conflicting_target:
    li a0, 51
    ret
