# The launcher has one spoken clip. Its only subtitle is directly in the ELF.
open_sub:
    lui t0, 4
    addu t0, t0, a0
    sw zero, 0x108(t0)
    sw zero, 0x10c(t0)
    move t1, a1
    move t2, a1
intro_basename:
    lbu t3, 0(t1)
    li t4, 47
    beq t3, t4, intro_separator
    li t4, 92
    bne t3, t4, intro_next
    nop
intro_separator:
    addiu t2, t1, 1
intro_next:
    bne t3, zero, intro_basename
    addiu t1, t1, 1
    la t3, intro_track
    addiu t3, t3, TRACK_SIZE
intro_match:
    lbu t4, 0(t2)
    lbu t5, 0(t3)
    beq t5, zero, intro_suffix
    ori t4, t4, 32
    bne t4, t5, intro_return
    addiu t2, t2, 1
    b intro_match
    addiu t3, t3, 1
intro_suffix:
    li t5, 32                # end of bare INTRO
    beq t4, t5, intro_enable
    li t5, 46
    bne t4, t5, intro_return
    lbu t4, 1(t2)
    ori t4, t4, 32
    li t5, 112
    bne t4, t5, intro_return
    lbu t4, 2(t2)
    ori t4, t4, 32
    li t5, 115
    bne t4, t5, intro_return
    lbu t4, 3(t2)
    ori t4, t4, 32
    bne t4, t5, intro_return
    lbu t4, 4(t2)
    beq t4, zero, intro_enable
    li t5, 59
    bne t4, t5, intro_return
    lbu t4, 5(t2)
    li t5, 49
    bne t4, t5, intro_return
    lbu t4, 6(t2)
    bne t4, zero, intro_return
    nop
intro_enable:
    la t1, intro_track
    sw t1, 0x108(t0)
    li t1, 640
    sw t1, 0x110(t0)
    li t1, 448
    sw t1, 0x114(t0)
    li t1, TRACK_SIZE
    sw t1, 0x118(t0)
intro_return:
    j STRCPY
    nop
