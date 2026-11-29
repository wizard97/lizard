    .section .text.start,"ax"
    .globl _start
    .option norvc
_start:
    .option push
    .option norelax
    la gp, __global_pointer$
    .option pop
    la sp, __stack_top
    la t0, trap
    csrw mtvec, t0
#ifdef I9_PLAYABLE
    la t0, __bss_start
    la t1, __heap_start
1:  bgeu t0, t1, 2f
    sd zero, 0(t0)
    addi t0, t0, 8
    j 1b
2:
#endif
    call main
1:  j 1b

    .balign 4
trap:
    csrr t0, mcause
    li t1, 0xf000000000000000
    or t0, t0, t1
    csrw 0x7c0, t0
    csrr t0, mepc
    li t1, 0xf100000000000000
    or t0, t0, t1
    csrw 0x7c0, t0
    csrr t0, mtval
    li t1, 0xf200000000000000
    or t0, t0, t1
    csrw 0x7c0, t0
2:  j 2b
