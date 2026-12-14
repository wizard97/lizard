# Run from the processor reset vector. Report success on the debug method.
    .section .text
    .globl _start
_start:
    call target
    li t1, 17
    bne a0, t1, fail

    # Exercise both cache ports, partial stores and dirty conflicts.
    li s0, 0x1000
    li s1, 0x5000
    li s2, 0x9000
    li t0, 0x55
    sd t0, 0(s0)
    sb t0, 1(s0)
    sd t0, 0(s1)
    sd t0, 0(s2)
    ld t1, 0(s0)
    li t2, 0x5555
    bne t1, t2, fail

#ifdef WIDE_RAM
    # Same low bits as s0. Dropping either high address bit must fail.
    li s3, 0x1801000
    li t0, 0x23
    sd t0, 0(s3)
    ld t1, 0(s0)
    bne t1, t2, fail
#endif

    # FENCE.I must drain stores and invalidate the previously cached instruction.
    la t0, target
    li t1, 0x02a00513             # addi a0, zero, 42
    sw t1, 0(t0)
    fence.i
    call target
    li t1, 42
    bne a0, t1, fail

    # The external register must bypass the D-cache.
    li t0, 0x20000000
    ld t1, 0(t0)
    li t2, 0x123
    bne t1, t2, fail
    li a0, 1
    j report
fail:
    li a0, -1
report:
    csrw 0x7c0, a0
1:  j 1b

    .balign 64
target:
    li a0, 17
    ret
