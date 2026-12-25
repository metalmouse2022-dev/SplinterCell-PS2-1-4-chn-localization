# SC1 US v004. The original strcpy call has a0=player+0xb8, a1=movie name.
# Preserve the original strcpy and own the transient subtitle state per player.
open_sub:
    lui t0, 4
    addu t0, t0, a0
    sw zero, 0x108(t0)        # owning allocation, at player+0x401c0
    sw zero, 0x10c(t0)        # successful picture count
    lbu t0, -108(a0)          # player+0x4c: in-memory source
    bne t0, zero, open_memory
    nop
    j STRCPY                  # file-backed playback loads at open_stream
    nop
open_memory:
    addiu sp, sp, -48
    sd ra, 32(sp)
    sd a0, 24(sp)
    jal STRCPY
    nop
    jal load_sub
    ld a0, 24(sp)
    ld v0, 24(sp)
    ld ra, 32(sp)
    jr ra
    addiu sp, sp, 48

# File-backed players have allocated their native 16 MiB/64 KiB input ring and
# output buffers here. The native PS2 CD reader has not begun streaming the PSS.
open_stream:
    addiu sp, sp, -64
    sd a0, 16(sp)
    sd a1, 24(sp)
    sd a2, 32(sp)
    sd a3, 40(sp)
    sd ra, 56(sp)
    jal load_sub
    sd t0, 48(sp)
    ld a0, 16(sp)
    ld a1, 24(sp)
    ld a2, 32(sp)
    ld a3, 40(sp)
    ld t0, 48(sp)
    ld ra, 56(sp)
    j PSS_ENTRY
    addiu sp, sp, 64

load_sub:
    addiu sp, sp, -STACK_BYTES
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
    move s1, a0
    move t0, s1
open_basename:
    lbu t1, 0(t0)
    li t2, 47
    beq t1, t2, open_separator
    li t2, 92
    bne t1, t2, open_nextchar
    nop
open_separator:
    addiu s1, t0, 1
open_nextchar:
    bne t1, zero, open_basename
    addiu t0, t0, 1
    # The 42 silent menu loops are ENG_FACT* and GD_*.
    # Avoid an optical seek whenever the player browses the equipment menu.
    lbu t1, 0(s1)
    ori t1, t1, 32
    li t2, 101
    beq t1, t2, open_return
    li t2, 103
    beq t1, t2, open_return
    nop
    la a0, disc_name
    jal OPEN
    li a1, 1
    bltz v0, open_return
    move s2, v0
    li32 s3, DIRECTORY_OFFSET
    move a0, s2
    move a1, s3
    jal SEEK
    move a2, zero
    bne v0, s3, open_close
    addiu t0, sp, 207
    li t1, -64
    and s3, t0, t1            # 64-aligned directory workspace above saved regs
    move a0, s2
    move a1, s3
    jal READ
    li a2, DIRECTORY_BYTES
    li t0, DIRECTORY_BYTES
    bne v0, t0, open_close
    lw t0, 0(s3)
    li32 t1, 0x54533153       # S1ST
    bne t0, t1, open_close
    lw t0, 4(s3)
    li t1, 1
    bne t0, t1, open_close
    lw s4, 8(s3)
    li t1, CLIP_COUNT
    bne s4, t1, open_close
    lw t0, 12(s3)
    li t1, 48
    bne t0, t1, open_close
    addiu s3, s3, 16
open_record:
    move t0, s1
    move t1, s3
open_match:
    lbu t2, 0(t0)
    lbu t3, 0(t1)
    li t4, 59                # ;1 terminator in an ISO 9660 pathname
    bne t2, t4, open_plain_char
    nop
    lbu t2, 1(t0)
    li t4, 49
    bne t2, t4, open_advance
    lbu t2, 2(t0)
    bne t2, zero, open_advance
    nop
open_plain_char:
    beq t2, zero, open_suffix
    ori t2, t2, 32
    beq t3, zero, open_advance
    nop
    ori t3, t3, 32
    bne t2, t3, open_advance
    addiu t0, t0, 1
    b open_match
    addiu t1, t1, 1
open_suffix:
    beq t3, zero, open_found
    li t4, 46
    bne t3, t4, open_advance
    lbu t2, 1(t1)
    li t4, 80
    bne t2, t4, open_advance
    lbu t2, 2(t1)
    li t4, 83
    bne t2, t4, open_advance
    lbu t2, 3(t1)
    bne t2, t4, open_advance
    lbu t2, 4(t1)
    beq t2, zero, open_found
    nop
open_advance:
    addiu s4, s4, -1
    bne s4, zero, open_record
    addiu s3, s3, 48
    b open_close
    nop
open_found:
    lw s4, 36(s3)            # bound this allocation before asking libc
    sltiu t0, s4, 32
    bne t0, zero, open_close
    li32 t1, MAX_BLOCK
    sltu t0, t1, s4
    bne t0, zero, open_close
    lw s5, 32(s3)
    move a0, s2
    move a1, s5
    jal SEEK
    move a2, zero
    bne v0, s5, open_close
    li a0, 64
    jal MEMALIGN
    move a1, s4
    beq v0, zero, open_close
    move s5, v0
    move a0, s2
    move a1, s5
    jal READ
    move a2, s4
    bne v0, s4, open_free
    lw t0, 0(s5)
    li32 t1, 0x564d3153       # S1MV
    bne t0, t1, open_free
    lw t0, 4(s5)
    li t1, 1
    bne t0, t1, open_free
    lw t0, 12(s5)
    li t1, 16
    bne t0, t1, open_free
    lw t0, 8(s5)
    addiu t1, s4, -16
    srl t1, t1, 4
    sltu t1, t1, t0
    bne t1, zero, open_free
    lw t2, 40(s3)
    lw t3, 44(s3)
    sw t2, 8(s0)
    sw t3, 12(s0)
    sw s4, 16(s0)
    b open_close
    sw s5, 0(s0)
open_free:
    jal FREE
    move a0, s5
open_close:
    jal CLOSE
    move a0, s2
open_return:
    ld ra, 128(sp)
    lq s5, 112(sp)
    lq s4, 96(sp)
    lq s3, 80(sp)
    lq s2, 64(sp)
    lq s1, 48(sp)
    lq s0, 32(sp)
    jr ra
    addiu sp, sp, STACK_BYTES

# A successful picture decode precedes this call, including fast-forward frames.
# Native decoder and subsequent GIF upload use columns of 16x16 RGBA32 tiles.
draw_sub:
    lui t0, 4
    addu t0, t0, a0
    lw t1, 0x1c0(t0)
    beq t1, zero, resume_picture
    lw t2, 0x1c4(t0)
    addiu t2, t2, 1
    sw t2, 0x1c4(t0)
    lw t3, 0(a0)
    lw t4, 0x1c8(t0)
    bne t3, t4, resume_picture
    lw t4, 4(a0)
    lw t5, 0x1cc(t0)
    bne t4, t5, resume_picture
    lw t5, 0x48(a0)
    andi t6, t5, 15
    bne t6, zero, resume_picture
    sll t5, t5, 4
    srl t5, t5, 4
    lui t7, 0x10
    sltu t7, t5, t7
    bne t7, zero, resume_picture
    mult t7, t3, t4
    sll t7, t7, 2
    lui t8, 0x200
    subu t8, t8, t7
    sltu t8, t8, t5
    bne t8, zero, resume_picture
    lui t8, 0x2000
    or t5, t5, t8             # same uncached alias as sceMpegGetPicture
    lw t6, 8(t1)
    addiu t7, t1, 16
find_cue:
    beq t6, zero, resume_picture
    nop
    lw t8, 0(t7)
    sltu t8, t2, t8
    bne t8, zero, resume_picture
    lw t8, 4(t7)
    sltu t8, t2, t8
    bne t8, zero, draw_cue
    addiu t6, t6, -1
    b find_cue
    addiu t7, t7, 16
draw_cue:
    lw t2, 8(t7)
    lw t6, 12(t7)
    lw t8, 0x1d0(t0)
    sltu t9, t8, t6
    bne t9, zero, resume_picture
    or t9, t2, t6
    andi t9, t9, 3
    bne t9, zero, resume_picture
    subu t9, t6, t2
    andi t9, t9, 7
    bne t9, zero, resume_picture
    nop
    sltu t9, t2, t6
    beq t9, zero, resume_picture
    nop
    addiu sp, sp, -144
    sq s0, 0(sp)
    sq s1, 16(sp)
    sq s2, 32(sp)
    sq s3, 48(sp)
    sq s4, 64(sp)
    sq s5, 80(sp)
    sq s6, 96(sp)
    sq s7, 112(sp)
    sq fp, 128(sp)
    addu s0, t1, t2           # placements cursor
    addu s1, t1, t6           # placements end
    move s2, t1               # block start
    addu s3, t1, t8           # block end
    move s4, t5               # frame uncached base
    move s5, t3               # width
    move s6, t4               # height
    sll s7, t4, 6             # source tile-column stride in bytes
    lui fp, 0x8000            # black
    li32 v1, 0x80ffffff       # white
placement:
    lw t0, 4(s0)
    andi t9, t0, 3
    bne t9, zero, end_blit
    subu t1, s3, s2
    addiu t1, t1, -4
    sltu t1, t1, t0
    bne t1, zero, end_blit
    addu t0, t0, s2
    lw t1, 0(t0)
    andi t9, t1, 7
    bne t9, zero, end_blit
    addiu t0, t0, 4
    subu t2, s3, t0
    sltu t2, t2, t1
    bne t2, zero, end_blit
    addu t1, t0, t1           # glyph rows end
    lhu t2, 0(s0)             # x
    lhu t3, 2(s0)             # y
    srl t4, t2, 4
    mult t4, t4, s7
    addu t4, t4, s4           # tile column containing first pixel
    andi t5, t2, 15
    sll t5, t5, 2
    addu t4, t4, t5
glyph_row:
    beq t0, t1, next_placement
    sltu t5, t3, s6
    beq t5, zero, next_placement
    srl t5, t3, 4
    sll t5, t5, 10
    andi t6, t3, 15
    sll t6, t6, 6
    addu t5, t5, t6
    addu t5, t5, t4           # byte address of first pixel in this row
    move t6, t2               # current x
    lw t7, 0(t0)
    lw t8, 4(t0)
    li t9, 16
pixel:
    sltu v0, t6, s5
    beq v0, zero, next_row
    andi v0, t7, 3
    beq v0, zero, advance_pixel
    addiu v0, v0, -1
    beq v0, zero, black_pixel
    nop
    b advance_pixel
    sw v1, 0(t5)
black_pixel:
    sw fp, 0(t5)
advance_pixel:
    addiu t6, t6, 1
    andi v0, t6, 15
    bne v0, zero, same_column
    addiu t5, t5, 4
    addu t5, t5, s7
    addiu t5, t5, -64
same_column:
    addiu t9, t9, -1
    bne t9, zero, pixel
    srl t7, t7, 2
    beq t8, zero, next_row
    move t7, t8
    move t8, zero
    b pixel
    li t9, 16
next_row:
    addiu t0, t0, 8
    b glyph_row
    addiu t3, t3, 1
next_placement:
    addiu s0, s0, 8
    bne s0, s1, placement
    nop
end_blit:
    sync
    lq fp, 128(sp)
    lq s7, 112(sp)
    lq s6, 96(sp)
    lq s5, 80(sp)
    lq s4, 64(sp)
    lq s3, 48(sp)
    lq s2, 32(sp)
    lq s1, 16(sp)
    lq s0, 0(sp)
    addiu sp, sp, 144
resume_picture:
    j RESUME
    move a1, zero

# The original destructor calls free(player->field64) at this point.
close_sub:
    lui t0, 4
    addu t0, t0, s1
    lw t1, 0x1c0(t0)
    beq t1, zero, close_native
    sw zero, 0x1c0(t0)
    addiu sp, sp, -48
    sd ra, 32(sp)
    sd a0, 24(sp)
    jal FREE
    move a0, t1
    ld ra, 32(sp)
    ld a0, 24(sp)
    addiu sp, sp, 48
close_native:
    j FREE
    nop
disc_name:
