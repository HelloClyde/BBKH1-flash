    .set noreorder
    .section .text.h1_bda_entry,"ax",@progbits
    .align 2
    .globl h1_bda_main
    .type h1_bda_main,@function
h1_bda_main:
    addiu $sp,$sp,-32
    sw $ra,28($sp)
    lui $t0,%hi(__bss_start)
    addiu $t0,$t0,%lo(__bss_start)
    lui $t1,%hi(__bss_end)
    addiu $t1,$t1,%lo(__bss_end)
    /* Both BSS boundaries are 16-byte aligned. The stack is part of BSS. */
1:
    sw $zero,0($t0)
    sw $zero,4($t0)
    sw $zero,8($t0)
    addiu $t0,$t0,16
    bne $t0,$t1,1b
    sw $zero,-4($t0)
    move $t3,$sp
    lui $sp,%hi(__app_stack_top)
    addiu $sp,$sp,%lo(__app_stack_top)
    addiu $sp,$sp,-32
    sw $t3,24($sp)
    addiu $a0,$t3,32
    jal flash_native_begin
    nop
    jal h1_app_main
    nop
    jal flash_native_report_error
    nop
    lw $sp,24($sp)
    lw $ra,28($sp)
    jr $ra
    addiu $sp,$sp,32
    .size h1_bda_main,.-h1_bda_main

    /* Copied to the ordinary BDA window; only fixed firmware addresses. */
    .section .text.flash_native_return_trampoline,"ax",@progbits
    .align 2
    .globl flash_native_return_trampoline
    .globl flash_native_return_trampoline_end
flash_native_return_trampoline:
    addiu $sp,$sp,-32
    sw $v0,24($sp)
    lui $t0,0x83c0
    ori $t1,$zero,0x600d
    sw $t1,0x1e8($t0)
    lui $t0,0x8086
    sw $zero,-0x6564($t0)
    /* Same native desktop resource refresh used by the verified H1 shell.
     * The large-program area is no longer executing at this point. */
    lui $t9,0x8007
    ori $t9,$t9,0x8968
    jalr $t9
    nop
    lui $t9,0x8008
    ori $t9,$t9,0x4cb4
    jalr $t9
    nop
    lui $t9,0x8008
    ori $t9,$t9,0x5324
    jalr $t9
    nop
    lui $t0,0x8086
    addiu $t1,$zero,1
    sw $t1,-0x6494($t0)
    sw $t1,-0x6490($t0)
    lui $t0,0x83c0
    lw $a0,0x1e0($t0)
    move $a1,$zero
    addiu $a2,$zero,1
    lui $t9,0x8010
    ori $t9,$t9,0x3c4c
    jalr $t9
    nop
    lui $t0,0x83c0
    sw $v0,0x1ec($t0)
    lw $a0,0x1e0($t0)
    addiu $a1,$zero,0xb1
    move $a2,$zero
    move $a3,$zero
    lui $t9,0x8011
    ori $t9,$t9,0x43f0
    jalr $t9
    nop
    lui $t0,0x83c0
    sw $v0,0x1f0($t0)
    ori $t1,$zero,0x600e
    sw $t1,0x1e8($t0)
    lui $t0,0x83c0
    lw $ra,0x1e4($t0)
    lw $v0,24($sp)
    addiu $sp,$sp,32
    jr $ra
    nop
flash_native_return_trampoline_end:
