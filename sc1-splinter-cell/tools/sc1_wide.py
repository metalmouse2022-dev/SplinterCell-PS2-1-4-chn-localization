"""Decode compact pairs at the seven glyph lookups of the SLUS_206.52 US executable."""
import hashlib
import struct


BASE = 0x0FFF80  # VA minus file offset of the first PT_LOAD
STOCK_SHA = '2d35bd9ece771cb9ddbfe774a1ed3f4c4087c251582355a5769a5a76deaa4950'
# Two math routines have byte-identical bodies. Everything after their last
# call is straight-line R5900 / VU math followed by the original epilogue.
# Keep both entry points and stack frames and jump to the identical suffix.
TAIL = 0x3BC674
TWIN = 0x28C7B4
TAIL_END = 0x3BC7EC
ZERO, V0, V1, A0, A1, A2 = 0, 2, 3, 4, 5, 6
T4, T5, T6, T7, T8 = 12, 13, 14, 15, 24
S0, S1, S2, S3, S4, S6, S7, SP, FP, RA = 16, 17, 18, 19, 20, 22, 23, 29, 30, 31


def encode_slot(slot):
    if not 256 <= slot < 4288:
        raise ValueError(f'Wide slot outside the pair range: {slot}')
    lead, tail = divmod(slot-256, 63)
    # A0 is a legacy nonbreaking space in the French text, including
    # immediately after accented letters. Always leave those pairs alone.
    return bytes((0xC0 + lead, 0x80 + tail + (tail >= 32)))


def imm(op, src, dst, value):
    return op << 26 | src << 21 | dst << 16 | (value & 65535)


def reg(fn, dst, a, b):
    return a << 21 | b << 16 | dst << 11 | fn


def jump(va, link=False):
    return (3 if link else 2) << 26 | va >> 2


def decoder(count):
    # Common leaf. Input T4 is a pointer into a NUL-terminated original byte
    # string. T5 returns zero for a legacy byte, otherwise the wide slot.
    # T4..T8 are caller-saved and are unused in all seven source routines.
    return [
        imm(0x24,T4,T5,0), imm(0x0b,T5,T6,0xc0),  # lbu; sltiu
        imm(5,T6,ZERO,19), 0,                     # not a lead -> fallback
        imm(0x24,T4,T6,1), imm(0x0c,T6,T7,0xc0),
        imm(0x0e,T7,T7,0x80), imm(5,T7,ZERO,14), # not a continuation
        imm(0x0c,T5,T5,63), (T5<<16)|(T7<<11)|(6<<6),
        reg(0x23,T5,T7,T5),                     # 63 * (lead - 0xc0)
        imm(0x0c,T6,T6,63), imm(0x0e,T6,T7,32),
        imm(4,T7,ZERO,8), (T6<<16)|(T7<<11)|(5<<6)|2,  # A0 -> fallback
        reg(0x23,T6,T6,T7), reg(0x21,T5,T5,T6),
        imm(0x0b,T5,T6,count), imm(4,T6,ZERO,3), 0,
        reg(8,ZERO,RA,ZERO), imm(9,T5,T5,256),
        reg(8,ZERO,RA,ZERO), reg(0x21,T5,ZERO,ZERO),
    ]


def wide_elf(stock, count):
    """Return a same-length main ELF. 'count' is the contiguous installed slot count."""
    if not 1 <= count <= 4032 or hashlib.sha256(stock).hexdigest() != STOCK_SHA:
        raise ValueError('Unexpected ELF or wide glyph count')
    if stock[TAIL-BASE:TAIL_END-BASE] != stock[TWIN-BASE:TWIN-BASE+TAIL_END-TAIL]:
        raise ValueError('Native duplicate suffix mismatch')
    changed = bytearray(stock)
    leaf = TAIL + 8
    arena = [jump(TWIN), 0, *decoder(count)]

    def redirect(site, code):
        first, delay = struct.unpack_from('<II', stock, site-BASE)
        if first >> 26 != 0x23 or (first & 65535) != 0x2c:
            raise ValueError(f'No UFont page divisor at {site:x}')
        struct.pack_into('<II', changed, site-BASE, jump(TAIL+len(arena)*4), delay)
        arena.extend([*code, jump(site+8), first])

    # Font measurement, word wrapping, and the two ECanvas line-count/line-
    # extraction routines track byte offsets for their substring operations.
    # Consume both bytes before saving a wrap boundary, but add one advance.
    for site, base, cursor, glyph in (
        (0x2437B0, S6, S4, A1), (0x2458B8, S3, S0, A1),
        (0x354D18, S3, S1, A1), (0x357BE0, S4, S2, A0),
        (0x358268, S4, S2, A0),
    ):
        redirect(site, [
            jump(leaf, True), reg(0x21,T4,base,cursor),
            reg(0x2b,T6,ZERO,T5), reg(0x0b,glyph,T5,T6),
            reg(0x21,cursor,cursor,T6),
        ])

    # Both renderers perform a peek when drawing '&' accelerators. Decode the
    # following glyph for the peek, then let the next iteration draw its
    # underline and consume the actual pair exactly once.
    for site, string_offset, cursor_offset, flag, glyph in (
        (0x245FE0, 0xe4, 0xb0, imm(0x23,SP,T8,0xc0), A2),
        (0x3554E0, 0xe8, 0xd0, reg(0x21,T8,FP,ZERO), V0),
    ):
        redirect(site, [
            imm(0x23,SP,T4,string_offset), imm(0x23,SP,T7,cursor_offset),
            reg(0x21,T4,T4,T7), flag, jump(leaf, True), reg(0x21,T4,T4,T8),
            reg(0x2b,T6,ZERO,T5), imm(0x0e,T8,T7,1), reg(0x24,T7,T7,T6),
            imm(0x23,SP,T4,cursor_offset), reg(0x21,T4,T4,T7),
            imm(0x2b,SP,T4,cursor_offset), reg(0x0b,T6,ZERO,S7),
            reg(0x0b,glyph,T5,T6),
        ])

    if len(arena)*4 > TAIL_END-TAIL:
        raise ValueError('Wide decoder exceeds the shared native suffix')
    struct.pack_into(f'<{len(arena)}I', changed, TAIL-BASE, *arena)
    return bytes(changed)
