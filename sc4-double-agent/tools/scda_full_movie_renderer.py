"""Movie directory and shared-glyph renderer for the verified v013 player."""
import hashlib
import struct

from scda_hybrid_renderer import START, jump
from scda_movie_subtitles import CODE, STATE, assemble, assemble_operations, probe_operations, up


DIRECTORY = STATE + 8
RECORD_BYTES = 24
V013_ELF = 'e11956612f2f6f68c6dc624f48c9ba9a2da281c9197572da29448e1d1878a42c'


def address(reg, value):
    return [('lui', reg, value >> 16), ('ori', reg, reg, value & 65535)]


def renderer(x_table):
    probe = probe_operations()
    # The original epilogue, close hook, address alias checks and event selection
    # are kept in their v013 form. Film records add dimensions and a row table.
    take = lambda first, last: probe[probe.index(first):probe.index(last)]
    frame = take('frame_address', 'select_cue')
    boundary = frame.index(('lui', 't4', (0x2000000 - 640 * 336 * 4) >> 16))
    frame[boundary:boundary + 2] = [('lw', 't4', 't8', 16)]
    frame[-2:] = [('lw', 't3', 't8', 4)]
    saved = ('s0', 's1', 's3', 's4', 's5', 's6', 's7')
    ops = [
        *take('movie_opened', 'name_compare'),
        'name_compare', *address('t4', DIRECTORY),
        'next_film', ('lw', 't5', 't4', 0),
        ('beq', 't5', 'zero', 'open_return'), ('addu', 't9', 't3', 'zero'),
        'name_byte', ('lbu', 't6', 't9', 0), ('lbu', 't7', 't5', 0),
        ('beq', 't7', 'zero', 'name_end'), ('addiu', 't5', 't5', 1),
        ('ori', 't6', 't6', 32), ('ori', 't7', 't7', 32),
        ('beq', 't6', 't7', 'name_byte'), ('addiu', 't9', 't9', 1),
        'advance_film', ('j', 'next_film'), ('addiu', 't4', 't4', RECORD_BYTES),
        'name_end', ('beq', 't6', 'zero', 'matched'), ('addiu', 't7', 'zero', 46),
        ('bne', 't6', 't7', 'advance_film'), ('nop',),
        'matched', ('sw', 't4', 't2', 4), ('sw', 's1', 't2', 0),
        *take('open_return', 'draw_movie'),
        'draw_movie', *address('t2', STATE), ('lw', 't3', 't2', 0),
        ('bne', 's2', 't3', 'upload'), ('lw', 't8', 't2', 4),
        ('beq', 't3', 'zero', 'upload'), ('nop',),
        ('lw', 't4', 't8', 8), ('bne', 'a3', 't4', 'upload'), ('lw', 't4', 't8', 12),
        ('bne', 't0', 't4', 'upload'), ('andi', 't4', 't1', 15),
        *probe[probe.index(('andi', 't4', 't1', 15)) + 1:probe.index('frame_address')],
        *frame, *take('select_cue', 'blit_cue'),
        # Event fields +8/+12 are begin/end pointers to (x, y, glyph address).
        'blit_cue', ('addiu', 'sp', 'sp', -16 * len(saved)),
        *(('sq', reg, 'sp', i * 16) for i, reg in enumerate(saved)),
        ('lw', 's0', 't3', -8), ('lw', 's1', 't3', -4),
        ('lw', 's7', 't8', 20), ('lui', 't9', 0x8000), *address('t8', 0x80FFFFFF),
        'glyph', ('lhu', 't3', 's0', 0), ('lhu', 't4', 's0', 2),
        ('sll', 't3', 't3', 2), *address('s5', x_table), ('addu', 's5', 's5', 't3'),
        ('sll', 't4', 't4', 2), ('addu', 's3', 's7', 't4'),
        ('lw', 's4', 's0', 4), ('lw', 's6', 's4', 0),
        ('addiu', 's4', 's4', 4), ('addu', 's6', 's4', 's6'),
        'row', ('lw', 't3', 's3', 0), ('addu', 't3', 't3', 't2'),
        ('addu', 'v1', 's5', 'zero'), ('addiu', 'v0', 'zero', 2),
        'half_row', ('lw', 't5', 's4', 0), ('addu', 't4', 'v1', 'zero'),
        ('beq', 't5', 'zero', 'half_done'), ('addiu', 's4', 's4', 4),
        'pixel', ('andi', 't6', 't5', 3), ('beq', 't6', 'zero', 'pixel_done'), ('srl', 't5', 't5', 2),
        ('lw', 't7', 't4', 0), ('addu', 't7', 't7', 't3'),
        ('andi', 't6', 't6', 1), ('beq', 't6', 'zero', 'white'), ('nop',),
        ('j', 'pixel_done'), ('sw', 't9', 't7', 0),
        'white', ('sw', 't8', 't7', 0),
        'pixel_done', ('bne', 't5', 'zero', 'pixel'), ('addiu', 't4', 't4', 4),
        'half_done', ('addiu', 'v0', 'v0', -1), ('bne', 'v0', 'zero', 'half_row'),
        ('addiu', 'v1', 'v1', 64), ('bne', 's4', 's6', 'row'), ('addiu', 's3', 's3', 4),
        ('addiu', 's0', 's0', 8), ('bne', 's0', 's1', 'glyph'), ('nop',), ('sync',),
        *(('lq', reg, 'sp', i * 16) for i, reg in enumerate(saved)),
        ('addiu', 'sp', 'sp', 16 * len(saved)),
        *probe[probe.index('upload'):],
    ]
    return assemble_operations(ops)


def install(original, payload, x_table):
    if hashlib.sha256(original).hexdigest() != V013_ELF:
        raise ValueError('Expected the hardware-tested v013 ELF')
    labels, code = renderer(x_table)
    old_labels, _ = assemble()
    ph = struct.unpack_from('<I', original, 28)[0] + 32
    _, file_at, base, _, size, mem, _, _ = struct.unpack_from('<8I', original, ph)
    old_end = base + size
    if (base, old_end, mem, file_at + size) != (START, 0x98A000, size, len(original)):
        raise ValueError('Unexpected v013 segment layout')
    new_end = up(STATE + len(payload), 4096)
    result = bytearray(original[:file_at + CODE - base])
    result += (code + payload).ljust(new_end - CODE, b'\0')
    struct.pack_into('<2I', result, ph + 16, new_end - base, new_end - base)

    def replace(pc, old, new):
        offset = pc - 0xFFF80
        if struct.unpack_from('<I', result, offset)[0] != old:
            raise ValueError(f'Unexpected v013 instruction at {pc:08x}')
        struct.pack_into('<I', result, offset, new)

    for high, low, reg in ((0x1001D0, 0x1001D8, 4), (0x10196C, 0x101974, 2),
                           (0x101A14, 0x101A24, 6), (0x101A4C, 0x101A58, 4)):
        lui, addiu = 0x3C000000 | reg << 16, 0x24000000 | reg << 21 | reg << 16
        replace(high, lui | ((old_end + 0x8000) >> 16), lui | ((new_end + 0x8000) >> 16))
        replace(low, addiu | (old_end & 65535), addiu | (new_end & 65535))
    replace(0x7D6114, old_end, new_end)
    for pc, op, name in ((0x787CB0, 2, 'movie_opened'), (0x624668, 3, 'close_movie'),
                         (0x6244B4, 3, 'draw_movie')):
        replace(pc, jump(op, old_labels[name]), jump(op, labels[name]))
    return bytes(result), labels, new_end
