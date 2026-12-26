ENTRY(h1_bda_main)
SECTIONS {
  . = 0x81000000;
  .entry : { KEEP(*(.text.h1_bda_entry)) }
  .text : { *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) *(.sdata*) }
  .ctors : {
    __ctors_start = .;
    KEEP(*(.ctors)) KEEP(*(SORT(.ctors.*)))
    __ctors_end = .;
  }
  .init_array : {
    __init_array_start = .;
    KEEP(*(SORT_BY_INIT_PRIORITY(.init_array.*))) KEEP(*(.init_array))
    __init_array_end = .;
  }
  .eh_frame : { __eh_frame_start = .; KEEP(*(.eh_frame*)) }
  .gcc_except_table : { *(.gcc_except_table*) }
  .got : { *(.got*) }
  . = ALIGN(16);
  .bss (NOLOAD) : {
    __bss_start = .;
    *(.bss*) *(.sbss*) *(COMMON)
    . = ALIGN(16);
    __app_stack_bottom = .;
    . += 0x100000;
    __app_stack_top = .;
    __bss_end = .;
  }
  /* Frame storage is initialized by the renderer. TLSF initializes its pool
     on demand. Neither needs file space or a startup clear. */
  .flash_workspace (NOLOAD) : ALIGN(64) {
    *(.flash_workspace.*)
  }
  ASSERT((__bss_start & 15) == 0 && (__bss_end & 15) == 0, "BSS clear requires 16-byte boundaries")
  ASSERT(. <= 0x83c00000, "H1 player exceeds the application window")
  ASSERT(h1_bda_main == 0x81000000, "H1 BDA entry moved by input alignment")
  /DISCARD/ : { *(.comment*) *(.note*) *(.MIPS.abiflags*) *(.reginfo*)  }
}
