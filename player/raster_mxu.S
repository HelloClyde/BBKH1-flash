/* MXU1 mask multiplication. The Flash and AGG renderers use different
 * rounding. Destination and ordinary mask arguments are word aligned.
 * n is a multiple of four in [4, 128].
 * The leaf restores every XR it uses, MXU control and interrupt state.
 */
.set push
.set mips32
.set noreorder
.macro flash_xr op,xr,gpr
 .word (0x70000000 | \op | (\xr << 6) | (\gpr << 16))
.endm
.macro flash_mxu op,a,b,c,d,extra=0
 .word (0x70000000 | \op | (\a << 6) | (\b << 10) | (\c << 14) | (\d << 18) | \extra)
.endm
.macro flash_mask_kernel name,bias,round255,unaligned=0
.section .text.\name,"ax",@progbits
.align 2
.global \name
.type \name,@function
\name:
 addiu $sp,$sp,-40
 mfc0 $t8,$12
 nop
 li $t0,-2
 and $t0,$t0,$t8
 mtc0 $t0,$12
 nop
 nop
 nop
 flash_xr 0x2e,16,25
 ori $t0,$t9,1
 flash_xr 0x2f,16,8
 nop
 nop
 nop
 .irp xr,1,2,3,4,5,6,7,8
 flash_xr 0x2e,\xr,8
 sw $t0,((\xr-1)*4)($sp)
 .endr
 li $t0,(\bias | (\bias << 16))
 flash_xr 0x2f,5,8
1:
 .word (0x70000010 | (4<<21) | (1<<6)) /* S32LDD XR1,a0,0 */
 .if \unaligned
 lwl $t0,3($a1)
 lwr $t0,0($a1)
 flash_xr 0x2f,2,8 /* S32I2M XR2,t0 */
 .else
 .word (0x70000010 | (5<<21) | (2<<6)) /* S32LDD XR2,a1,0 */
 .endif
 flash_mxu 0x38,3,1,2,4 /* Q8MUL, four uint8 products */
 flash_mxu 0x0e,3,3,5,7 /* Q16ADD, higher two lanes */
 flash_mxu 0x0e,4,4,5,7 /* lower two lanes */
 .if \round255
 flash_mxu 0x35,6,3,4,8,(8<<22)
 flash_mxu 0x0e,3,3,6,7
 flash_mxu 0x0e,4,4,8,7
 .endif
 flash_mxu 0x35,3,3,4,4,(8<<22)
 flash_mxu 0x3d,0,3,4,1,(1<<24)
 .word (0x70000011 | (4<<21) | (1<<6)) /* S32STD XR1,a0,0 */
 addiu $a0,$a0,4
 addiu $a2,$a2,-4
 bnez $a2,1b
 addiu $a1,$a1,4
 .irp xr,1,2,3,4,5,6,7,8
 lw $t0,((\xr-1)*4)($sp)
 flash_xr 0x2f,\xr,8
 .endr
 flash_xr 0x2f,16,25
 mtc0 $t8,$12
 nop
 nop
 nop
 jr $ra
 addiu $sp,$sp,40
.size \name,.-\name
.endm

/* (coverage * mask + 127) / 255 */
flash_mask_kernel flash_mask_row_mxu,128,1
/* AGG alpha_mask_u8::combine_hspan uses (coverage * mask + 255) >> 8. */
flash_mask_kernel flash_agg_mask_row_mxu,255,0
flash_mask_kernel flash_agg_mask_row_unaligned_mxu,255,0,1

/* a0: aligned BGRA pixels, a1: count in [1,128], a2: premultiplied BGR,
 * a3: four copies of (255 - alpha). Save XR1-4 plus IRQ and MXU state.
 */
.section .text.flash_bgra_span_mxu,"ax",@progbits
.align 2
.global flash_bgra_span_mxu
.type flash_bgra_span_mxu,@function
flash_bgra_span_mxu:
 addiu $sp,$sp,-16
 mfc0 $t8,$12
 nop
 li $t0,-2
 and $t0,$t0,$t8
 mtc0 $t0,$12
 nop
 nop
 nop
 flash_xr 0x2e,16,25
 ori $t0,$t9,1
 flash_xr 0x2f,16,8
 nop
 nop
 nop
 .irp n,1,2,3,4
 flash_xr 0x2e,\n,8
 sw $t0,((\n-1)*4)($sp)
 .endr
 lui $t1,0xff00
 flash_xr 0x2f,2,7
1:
 lw $t0,0($a0)
 xor $t0,$t0,$t1
 flash_xr 0x2f,1,8
 flash_mxu 0x38,3,1,2,4,0         /* Q8MUL */
 flash_mxu 0x35,3,3,4,4,(8<<22)   /* Q16SLR */
 flash_mxu 0x3d,0,3,4,1,(1<<24)   /* S32SFL */
 flash_xr 0x2e,1,8
 addu $t0,$t0,$a2
 xor $t0,$t0,$t1
 sw $t0,0($a0)
 addiu $a1,$a1,-1
 bnez $a1,1b
 addiu $a0,$a0,4
 .irp n,1,2,3,4
 lw $t0,((\n-1)*4)($sp)
 flash_xr 0x2f,\n,8
 .endr
 flash_xr 0x2f,16,25
 mtc0 $t8,$12
 nop
 nop
 nop
 jr $ra
 addiu $sp,$sp,16
.size flash_bgra_span_mxu,.-flash_bgra_span_mxu

/* a0: aligned BGRA, a1: count in [16,64], a2: opaque BGR,
 * a3: one coverage byte per pixel. The wrapper excludes opaque groups. */
.section .text.flash_bgra_coverage_mxu,"ax",@progbits
.align 2
.global flash_bgra_coverage_mxu
.type flash_bgra_coverage_mxu,@function
flash_bgra_coverage_mxu:
 addiu $sp,$sp,-32
 mfc0 $t8,$12
 nop
 li $t0,-2
 and $t0,$t0,$t8
 mtc0 $t0,$12
 nop
 nop
 nop
 flash_xr 0x2e,16,25
 ori $t0,$t9,1
 flash_xr 0x2f,16,8
 nop
 nop
 nop
 .irp xr,1,2,3,4,5,6,7,8
 flash_xr 0x2e,\xr,8
 sw $t0,((\xr-1)*4)($sp)
 .endr
 li $t2,0x01010101
 lui $t1,0xff00
 or $t3,$a2,$t1
 flash_xr 0x2f,2,6
1:
 lbu $t4,0($a3)
 beq $t4,255,4f
 addiu $a3,$a3,1
 mul $t4,$t4,$t2
 lw $t0,0($a0)
 nor $t5,$t4,$zero
 addu $t4,$t4,$t2
 xor $t0,$t0,$t1
 flash_xr 0x2f,1,8
 flash_xr 0x2f,3,13
 flash_xr 0x2f,4,12
 flash_mxu 0x38,5,1,3,6
 flash_mxu 0x38,7,2,4,8
 /* Reuse XR4 after the two coverage products. */
 flash_mxu 0x0e,5,5,7,4
 flash_mxu 0x0e,6,6,8,4
 flash_mxu 0x35,5,5,6,6,(8<<22)
 flash_mxu 0x3d,0,5,6,1,(1<<24)
 flash_xr 0x2e,1,8
 b 5f
 xor $t0,$t0,$t1
4:
 move $t0,$t3
5:
 sw $t0,0($a0)
 addiu $a1,$a1,-1
 bnez $a1,1b
 addiu $a0,$a0,4
 .irp xr,1,2,3,4,5,6,7,8
 lw $t0,((\xr-1)*4)($sp)
 flash_xr 0x2f,\xr,8
 .endr
 flash_xr 0x2f,16,25
 mtc0 $t8,$12
 nop
 nop
 nop
 jr $ra
 addiu $sp,$sp,32
.size flash_bgra_coverage_mxu,.-flash_bgra_coverage_mxu

.purgem flash_mask_kernel
.purgem flash_xr
.purgem flash_mxu
.set pop
