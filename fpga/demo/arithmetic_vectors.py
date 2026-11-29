#!/usr/bin/env python3
"""Generate a self-checking RV64M program for the RTL replay harness."""
from random import Random


def signed(value, width):
    value &= (1 << width) - 1
    return value - (1 << width) if value & (1 << (width - 1)) else value


def result(op, a, b):
    if op == "mul":
        return a * b
    if op == "mulw":
        return signed(a * b, 32)
    if op in ("mulh", "mulhsu", "mulhu"):
        lhs = a if op == "mulhu" else signed(a, 64)
        rhs = signed(b, 64) if op == "mulh" else b
        return (lhs * rhs) >> 64
    width = 32 if op.endswith("w") else 64
    mask = (1 << width) - 1
    if "u" in op:
        lhs, rhs = a & mask, b & mask
    else:
        lhs, rhs = signed(a, width), signed(b, width)
    if rhs == 0:
        quotient, remainder = mask, lhs
    else:
        magnitude = abs(lhs) // abs(rhs)
        quotient = -magnitude if (lhs < 0) != (rhs < 0) else magnitude
        remainder = lhs - quotient * rhs
    value = quotient if op.startswith("div") else remainder
    return signed(value, 32) if width == 32 else value


def main():
    mask = (1 << 64) - 1
    directed = [(0, 0), (1, 0), (mask, 0), (0, 1), (mask, 1), (mask, mask),
                (1 << 63, mask), (1 << 63, 1), (1 << 63, 1 << 63),
                (1 << 31, mask), (1 << 31, 1), (1 << 31, 1 << 31),
                (0x8000000000000001, 0x7fffffffffffffff),
                (0x5555555555555555, 0xaaaaaaaaaaaaaaaa),
                (0x100000000, 0xffffffff), (0xffffffff, 0x100000000)]
    random = Random(47)
    pairs = [(a & mask, b & mask) for a, b in directed]
    for i in range(80):
        bits_a, bits_b = ((64, 64), (32, 64), (64, 32), (32, 32))[i % 4]
        a = random.getrandbits(bits_a)
        b = random.getrandbits(bits_b)
        if i & 4:
            a = -a
        if i & 8:
            b = -b
        pairs.append((a & mask, b & mask))
    ops = ("mul", "mulh", "mulhsu", "mulhu", "mulw", "div", "divu", "rem", "remu",
           "divw", "divuw", "remw", "remuw")
    print("""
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
""")
    for op in ops:
        print(f"""
    la s0, vector_{op}
    li s1, {len(pairs)}
1:
    ld a0, 0(s0)
    ld a1, 8(s0)
    ld t1, 16(s0)
    {op} t2, a0, a1
    bne t1, t2, fail
    addi s0, s0, 24
    addi s1, s1, -1
    bnez s1, 1b
""")
    print("""
    li t0, 0x2100000100008000
    csrw 0x7c0, t0
2:  j 2b
fail:
    li t0, 0xef0000000000000d
    csrw 0x7c0, t0
3:  j 3b
    .section .rodata
    .balign 8
""")
    for op in ops:
        print(f"vector_{op}:")
        for a, b in pairs:
            print(f"    .dword 0x{a:016x}, 0x{b:016x}, 0x{result(op, a, b) & mask:016x}")


if __name__ == "__main__":
    main()
