# SC2A US English PSS player. Extend the native player by five words.
open_sub:
    lui t0, 4
    addu t0, t0, a0
    sw zero, 0x108(t0)
    sw zero, 0x10c(t0)
    j STRCPY
    nop

# The PSS input buffer is allocated but its file is not yet open.
open_stream:
    addiu sp, sp, -64
    sd a0, 16(sp)
    sd a1, 24(sp)
    sd a2, 32(sp)
    sd a3, 40(sp)
    sd t0, 48(sp)
    sd ra, 56(sp)
    jal load_sub
    nop
    ld a0, 16(sp)
    ld a1, 24(sp)
    ld a2, 32(sp)
    ld a3, 40(sp)
    ld t0, 48(sp)
    ld ra, 56(sp)
    j PSS_ENTRY
    addiu sp, sp, 64

load_sub:
    addiu sp, sp, -144
    sq s0, 32(sp)
    sq s1, 48(sp)
    sq s2, 64(sp)
    sq s3, 80(sp)
    sq s4, 96(sp)
    sq s5, 112(sp)
    sd ra, 128(sp)
    lui s0, 4
    addu s0, s0, a0
    addiu s0, s0, 0x108
    lbu t0, -16(s0)          # player+0x401b0, selected PSS audio track
    bne t0, zero, load_return
    lw t0, 0(s0)
    bne t0, zero, load_return
    move s1, a0
    move t0, a0
basename:
    lbu t1, 0(t0)
    li t2, 47
    beq t1, t2, separator
    li t2, 92
    bne t1, t2, name_next
    nop
separator:
    addiu s1, t0, 1
name_next:
    bne t1, zero, basename
    addiu t0, t0, 1

    la s3, directory
    li s4, TRACK_COUNT
record:
    move t0, s1
    move t1, s3
match:
    lbu t2, 0(t0)
    lbu t3, 0(t1)
    li t4, 59
    bne t2, t4, match_plain
    nop
    lbu t2, 1(t0)
    li t4, 49
    bne t2, t4, next_record
    lbu t2, 2(t0)
    bne t2, zero, next_record
    nop
match_plain:
    bne t2, zero, match_character
    nop
    bne t3, zero, next_record
    nop
    b load_block
    nop
match_character:
    ori t2, t2, 32
    ori t3, t3, 32
    bne t2, t3, next_record
    addiu t0, t0, 1
    b match
    addiu t1, t1, 1
next_record:
    addiu s4, s4, -1
    bne s4, zero, record
    addiu s3, s3, 56
    b load_return
    nop

load_block:
    lw a0, 52(s3)
    li a1, 1
    jal OPEN
    move a2, zero
    bltz v0, load_return
    move s2, v0
    lw s4, 32(s3)
    move a0, s2
    move a1, s4
    jal SEEK
    move a2, zero
    bne v0, s4, close_file
    nop
    la a0, ALLOCATOR
    lw a2, 36(s3)
    lw t0, 40(s3)
    addu a2, a2, t0          # The raw block begins on a 64-byte boundary.
    jal ALLOC
    li a1, 64
    beq v0, zero, close_file
    move s5, v0
    move a0, s2
    move a1, s5
    jal READ
    lw a2, 36(s3)
    lw t0, 36(s3)
    bne v0, t0, free_block
    addu s4, s5, t0
    move a0, s4
    lw t0, 40(s3)
    sd t0, 16(sp)
    addiu a1, sp, 16
    move a2, s5
    jal INFLATE
    lw a3, 36(s3)
    bne v0, zero, free_block
    lw t1, 16(sp)
    lw t0, 40(s3)
    bne t1, t0, free_block
    lw t2, 0(s4)
    li32 t3, 0x564d3153     # S1MV, the shared PSS draw format
    bne t2, t3, free_block
    nop
    lw t1, 44(s3)
    lw t2, 48(s3)
    sw t1, 8(s0)
    sw t2, 12(s0)
    sw t0, 16(s0)
    sw s5, 20(s0)
    b close_file
    sw s4, 0(s0)
free_block:
    la a0, ALLOCATOR
    jal FREE
    move a1, s5
close_file:
    jal CLOSE
    move a0, s2
load_return:
    ld ra, 128(sp)
    lq s5, 112(sp)
    lq s4, 96(sp)
    lq s3, 80(sp)
    lq s2, 64(sp)
    lq s1, 48(sp)
    lq s0, 32(sp)
    jr ra
    addiu sp, sp, 144

# First destructor call after the native stream shutdown code.
close_sub:
    lui t0, 4
    addu t0, t0, a0
    lw t1, 0x1c0(t0)
    beq t1, zero, close_native
    sw zero, 0x1c0(t0)
    lw a1, 0x1d4(t0)
    addiu sp, sp, -32
    sd a0, 16(sp)
    sd ra, 24(sp)
    la a0, ALLOCATOR
    jal FREE
    nop
    ld ra, 24(sp)
    ld a0, 16(sp)
    addiu sp, sp, 32
close_native:
    j NATIVE_STOP
    nop
