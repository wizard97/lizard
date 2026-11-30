    .section .text
    .option norvc
    .globl _start
_start:
    li t0, 0x2000000000000000
    csrw 0x7c0, t0
    li t1, 0x8000
    li t2, 64000
    add t2, t2, t1
    li t3, 0x0123456789abcdef
1:
    sd t3, 0(t1)
    addi t1, t1, 8
    bne t1, t2, 1b

    # The CPU can see framebuffer data that is still dirty in its cache.
    li t0, 0x2100000000008000
    csrw 0x7c0, t0
    li t0, 0x2000000000000001
    csrw 0x7c0, t0
    fence rw, rw
    li t0, 0x2100000100008000
    csrw 0x7c0, t0
2:
    j 2b
