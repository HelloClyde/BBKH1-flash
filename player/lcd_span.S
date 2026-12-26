/* H1 LCD submission, O32 little-endian MIPS32. GPL-3.0-or-later.
 * a0 = BGRA input, a1 = last visible colors, a2 = LCD, a3 = pixel count.
 * Pointers are word aligned. Both full rows and expanded clips are multiples
 * of four pixels. No reads of device memory, no change to IRQ or MXU state.
 */
.set push
.set mips32
.set noreorder
.section .text.flash_lcd_span,"ax",@progbits
.align 2
.globl flash_lcd_span
.type flash_lcd_span,@function
flash_lcd_span:
    lw      $t8,16($sp)          /* fifth argument: first presentation */
    sll     $a3,$a3,2
    addu    $a3,$a0,$a3
    lui     $v1,0x00f8
    ori     $v1,$v1,0xfcf8
    beq     $a0,$a3,4f
    move    $v0,$zero
    bnez    $t8,3f
    nop

    /* Compare only the bits the LCD can show. Schedule masks and address
       increments in branch delay slots, including the unchanged path. */
1:
    lw      $t0,0($a0)
    lw      $t1,4($a0)
    lw      $t2,8($a0)
    lw      $t3,12($a0)
    lw      $t4,0($a1)
    lw      $t5,4($a1)
    lw      $t6,8($a1)
    lw      $t7,12($a1)
    and     $t0,$t0,$v1
    beq     $t0,$t4,2f
    and     $t1,$t1,$v1
    sw      $t0,0($a1)
    sw      $t0,0($a2)
    li      $v0,1
2:
    beq     $t1,$t5,2f
    and     $t2,$t2,$v1
    sw      $t1,4($a1)
    sw      $t1,4($a2)
    li      $v0,1
2:
    beq     $t2,$t6,2f
    and     $t3,$t3,$v1
    sw      $t2,8($a1)
    sw      $t2,8($a2)
    li      $v0,1
2:
    beq     $t3,$t7,2f
    addiu   $a0,$a0,16
    sw      $t3,12($a1)
    sw      $t3,12($a2)
    li      $v0,1
2:
    addiu   $a1,$a1,16
    bne     $a0,$a3,1b
    addiu   $a2,$a2,16
    jr      $ra
    nop

    /* Seed the shadow without reading uninitialized workspace. */
3:
    lw      $t0,0($a0)
    lw      $t1,4($a0)
    lw      $t2,8($a0)
    lw      $t3,12($a0)
    and     $t0,$t0,$v1
    and     $t1,$t1,$v1
    and     $t2,$t2,$v1
    and     $t3,$t3,$v1
    sw      $t0,0($a1)
    sw      $t1,4($a1)
    sw      $t2,8($a1)
    sw      $t3,12($a1)
    sw      $t0,0($a2)
    sw      $t1,4($a2)
    sw      $t2,8($a2)
    sw      $t3,12($a2)
    addiu   $a0,$a0,16
    addiu   $a1,$a1,16
    bne     $a0,$a3,3b
    addiu   $a2,$a2,16
    li      $v0,1
4:
    jr      $ra
    nop
.size flash_lcd_span,.-flash_lcd_span
.set pop
