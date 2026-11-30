ENTRY(_start)
MEMORY { ram (rwx) : ORIGIN = 0x200, LENGTH = 8M - 0x200 }
SECTIONS {
    .text : { *(.text.start) *(.text .text.*) } > ram
    .rodata : { *(.srodata .srodata.* .rodata .rodata.*) } > ram
    .data : {
        *(.data .data.*)
        PROVIDE(__global_pointer$ = . + 0x800);
        *(.sdata .sdata.*)
    } > ram
    .bss (NOLOAD) : ALIGN(8) {
        __bss_start = .;
        *(.sbss .sbss.* .bss .bss.* COMMON)
        . = ALIGN(16);
        __heap_start = .;
    } > ram
    __stack_top = ORIGIN(ram) + LENGTH(ram);
    __heap_end = __stack_top - 128K;
}
