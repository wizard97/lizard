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

    li s0, 0x8000
    li s1, 42
    li s2, 17
    sd s1, 0(s0)
    li t0, 345345
    li t1, 7
    li t2, 49335
    divu t3, t0, t1
    # The first encounter predicts fall-through while the divide is busy.
    beq t3, t2, recovered
    li s2, 99
    sd zero, 0(s0)
    beq t1, t1, younger
    li s2, 100
younger:
    li s2, 101
    sd s2, 8(s0)
    j fail

recovered:
    li t0, 17
    bne s2, t0, fail
    fence rw, rw
    ld t1, 0(s0)
    bne t1, s1, fail
    ld t1, 8(s0)
    bnez t1, fail
    li t0, 0x2100000100008000
    csrw 0x7c0, t0
1:  j 1b

fail:
    li t0, 0xef00000000000004
    csrw 0x7c0, t0
2:  j 2b
