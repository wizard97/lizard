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

    li s0, 0x4000
    li s1, 0x5000                 # Collides with 0x4000 in a 4 KiB cache.
    li t0, 0x1122334455667788
    sd t0, 0(s0)                 # Write allocation of an initially empty line.
    li t0, 0x0123456789abcdef
    sd t0, 8(s0)
    li t0, 0xaa
    sb t0, 7(s0)
    li t0, 0x1234
    sh t0, 10(s0)
    li t0, 0xdeadbeef
    sw t0, 12(s0)

    ld t0, 0(s0)
    li t1, 0xaa22334455667788
    bne t0, t1, fail
    lbu t0, 7(s0)
    li t1, 0xaa
    bne t0, t1, fail
    lhu t0, 10(s0)
    li t1, 0x1234
    bne t0, t1, fail
    lwu t0, 12(s0)
    li t1, 0xdeadbeef
    bne t0, t1, fail

    li t0, 1
    sd t0, 0(s1)                 # Evicts both dirty beats of the first line.
    ld t0, 0(s0)                 # Evicts the conflicting dirty line and refills.
    li t1, 0xaa22334455667788
    bne t0, t1, fail
    ld t0, 8(s0)
    li t1, 0xdeadbeef1234cdef
    bne t0, t1, fail
    ld t0, 0(s1)
    li t1, 1
    bne t0, t1, fail

    li t0, 0xfeedface
    sd t0, 8(s1)
    fence rw, rw
    ld t0, 8(s1)
    li t1, 0xfeedface
    bne t0, t1, fail
    li t0, 0x2100000100008000
    csrw 0x7c0, t0
1:  j 1b

fail:
    li t0, 0xef00000000000002
    csrw 0x7c0, t0
2:  j 2b
