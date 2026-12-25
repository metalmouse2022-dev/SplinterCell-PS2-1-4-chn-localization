import hashlib
import math
import struct

from PIL import Image, ImageDraw, ImageFilter

from scda_hybrid_renderer import END as HYBRID_END, START as HYBRID_START, encode, jump


ELF_SHA = '611c04fad943d800535eb4add1d6e1b8e32f2bc49b95b3f8d9590120f2b13cf4'
MOVIE = 'iceland_intro.int'
WIDTH, HEIGHT, FRAMES, FPS = 640, 336, 1648, 29.97
BOTTOM = 310
CODE = HYBRID_END
STATE = CODE + 0x480
NAME = STATE + 4
EVENTS = STATE + 0x20
MAX_CUES = 12
MASK18 = (1 << 18) - 1
STOCK_BSS_END = 0x985380
POOL_PREFIX = 0x800
POOL_ALIGNMENT = 0x1000


def up(value, step):
    return (value + step - 1) // step * step


def paint_mask(lines, font):
    if not 1 <= len(lines) <= 2 or any(not line.strip() for line in lines):
        raise ValueError('Expected one or two subtitle lines')
    mask = Image.new('L', (WIDTH, HEIGHT))
    draw = ImageDraw.Draw(mask)
    advance = 30
    for row, line in enumerate(lines):
        left, top, right, bottom = draw.textbbox((0, 0), line, font=font, anchor='ls')
        if right - left > 544 or bottom - top > advance:
            raise ValueError(f'Subtitle overflows the safe area: {line}')
        y = BOTTOM - 4 - (len(lines) - row - 1) * advance
        draw.text(((WIDTH - (right - left)) // 2 - left, y), line, fill=255, font=font, anchor='ls')
    fill = mask.point(lambda a: 255 if a >= 104 else 0)
    stroke = fill.filter(ImageFilter.MaxFilter(3))
    merged = bytes(2 if white else bool(black) for white, black in zip(fill.tobytes(), stroke.tobytes(), strict=True))
    result = Image.frombytes('L', (WIDTH, HEIGHT), merged)
    box = result.getbbox()
    if box is None or not (24 <= box[0] < box[2] <= WIDTH - 24 and 24 <= box[1] < box[3] <= HEIGHT - 16):
        raise ValueError('Empty or out-of-bounds subtitle')
    return result


def tiled_index(x, y):
    # The original upload transfers one 16x16 RGBA32 macroblock at a time, left to
    # right, then advances to the next block row. Each source block is 0x400 bytes.
    return ((y // 16) * (WIDTH // 16) + x // 16) * 256 + (y % 16) * 16 + x % 16


def make_spans(mask):
    left, top, right, bottom = mask.getbbox()
    data = mask.tobytes()
    spans = []
    for y in range(top, bottom):
        x = left
        while x < right:
            color = data[y * WIDTH + x]
            if not color:
                x += 1
                continue
            end = x + 1
            limit = min(right, up(end, 16))
            while end < limit and data[y * WIDTH + end] == color:
                end += 1
            spans.append(tiled_index(x, y) | (end - x - 1) << 18 | color << 22)
            x = end
    return spans


def verify_spans(mask, spans):
    tiled = bytearray(WIDTH * HEIGHT)
    for word in spans:
        offset, run, color = word & MASK18, (word >> 18 & 15) + 1, word >> 22
        if offset + run > len(tiled) or offset % 16 + run > 16 or color not in (1, 2) or any(tiled[offset:offset + run]):
            raise ValueError('Invalid subtitle span in decoded movie tiles')
        tiled[offset:offset + run] = bytes([color]) * run
    # Reassemble each 16x16 DMA upload independently of the span address function.
    linear = Image.new('L', (WIDTH, HEIGHT))
    for block, start in enumerate(range(0, len(tiled), 256)):
        y, x = divmod(block, WIDTH // 16)
        linear.paste(Image.frombytes('L', (16, 16), bytes(tiled[start:start + 256])), (x * 16, y * 16))
    if linear.tobytes() != mask.tobytes():
        raise ValueError('Packed subtitle pixels do not match the source masks')


def frame_for(ms):
    # The player initializes its frame index to one and times it as (frame - 1) / fps.
    return math.ceil(ms * FPS / 1000) + 1


def event_data(cues, font):
    if not 1 <= len(cues) <= MAX_CUES:
        raise ValueError('Use a small number of cues for the first movie test')
    header = bytearray(struct.pack('<I', 0) + b'iceland_intro\0')
    header.extend(b'\0' * (EVENTS - STATE - len(header)))
    pointer = EVENTS + 16 * (len(cues) + 1)
    runs = bytearray()
    last, records = 1, []
    for cue in cues:
        start, end = frame_for(cue['start_ms']), frame_for(cue['end_ms'])
        if not 1 <= last <= start < end <= FRAMES + 1:
            raise ValueError('Subtitle cues overlap or fall outside the movie')
        result = paint_mask(cue['zh'].split('\n'), font)
        packed = make_spans(result)
        verify_spans(result, packed)
        header.extend(struct.pack('<4I', start, end, len(packed), pointer))
        data = struct.pack(f'<{len(packed)}I', *packed)
        runs.extend(data)
        pointer += len(data)
        last = end
        records.append(dict(cue, first_frame=start, end_frame_exclusive=end, spans=len(packed), bbox=result.getbbox()))
    header.extend(bytes(16))
    return bytes(header + runs), records


def probe_operations():
    def address(register, value):
        return [('lui', register, value >> 16), ('ori', register, register, value & 0xFFFF)]

    ops = [
        # Enter from the loader's epilogue. Its frame and return address stay in
        # the original function, and both successful and failed opens end here.
        'movie_opened',
        *address('t2', STATE),
        ('sw', 'zero', 't2', 0),
        ('beq', 'v0', 'zero', 'open_return'),
        ('lw', 't4', 's1', 0xC0),
        ('bne', 't4', 'zero', 'open_return'),
        ('addiu', 't3', 'sp', 0x40),
        ('addu', 't4', 't3', 'zero'),
        ('addiu', 't5', 'zero', 255),
        ('addiu', 't6', 'zero', 47),
        ('addiu', 't7', 'zero', 92),
        'path_scan',
        ('lbu', 't8', 't4', 0),
        ('beq', 't8', 'zero', 'name_compare'),
        ('addiu', 't4', 't4', 1),
        ('beq', 't8', 't6', 'basename'),
        ('nop',),
        ('bne', 't8', 't7', 'path_next'),
        ('nop',),
        'basename',
        ('addu', 't3', 't4', 'zero'),
        'path_next',
        ('addiu', 't5', 't5', -1),
        ('bne', 't5', 'zero', 'path_scan'),
        ('nop',),
        ('j', 'open_return'),
        ('nop',),
        'name_compare',
        *address('t4', NAME),
        ('addiu', 't5', 'zero', 13),
        'name_byte',
        ('lbu', 't6', 't3', 0),
        ('lbu', 't7', 't4', 0),
        ('ori', 't6', 't6', 32),
        ('ori', 't7', 't7', 32),
        ('bne', 't6', 't7', 'open_return'),
        ('addiu', 't3', 't3', 1),
        ('addiu', 't5', 't5', -1),
        ('bne', 't5', 'zero', 'name_byte'),
        ('addiu', 't4', 't4', 1),
        ('lbu', 't6', 't3', 0),
        ('beq', 't6', 'zero', 'open_matched'),
        ('addiu', 't7', 'zero', 46),
        ('bne', 't6', 't7', 'open_return'),
        ('nop',),
        'open_matched',
        ('sw', 's1', 't2', 0),
        'open_return',
        ('j', 0x787CB8),
        ('ld', 'ra', 'sp', 0x30),

        'close_movie',
        *address('t2', STATE),
        ('lw', 't3', 't2', 0),
        ('bne', 't3', 'a0', 'close_passthrough'),
        ('nop',),
        ('sw', 'zero', 't2', 0),
        'close_passthrough',
        ('j', 0x782400),
        ('nop',),

        'draw_movie',
        *address('t2', STATE),
        ('lw', 't3', 't2', 0),
        ('bne', 's2', 't3', 'upload'),
        ('addiu', 't4', 'zero', WIDTH),
        ('beq', 't3', 'zero', 'upload'),
        ('nop',),
        ('bne', 'a3', 't4', 'upload'),
        ('addiu', 't4', 'zero', HEIGHT),
        ('bne', 't0', 't4', 'upload'),
        ('andi', 't4', 't1', 15),
        ('bne', 't4', 'zero', 'upload'),
        ('srl', 't4', 't1', 25),
        ('beq', 't4', 'zero', 'frame_address'),
        ('addiu', 't5', 'zero', 16),
        ('beq', 't4', 't5', 'frame_address'),
        ('addiu', 't5', 'zero', 24),
        ('bne', 't4', 't5', 'upload'),
        ('nop',),
        'frame_address',
        ('sll', 't2', 't1', 7),
        ('srl', 't2', 't2', 7),
        ('lui', 't4', 0x10),
        ('sltu', 't4', 't2', 't4'),
        ('bne', 't4', 'zero', 'upload'),
        ('nop',),
        *address('t4', 0x02000000 - WIDTH * HEIGHT * 4),
        ('sltu', 't4', 't4', 't2'),
        ('bne', 't4', 'zero', 'upload'),
        ('lw', 't5', 's2', 0xD0),
        ('beq', 't5', 'zero', 'upload'),
        ('lui', 't4', 0x2000),
        ('or', 't2', 't2', 't4'),
        ('lw', 't5', 't5', 0),
        *address('t3', EVENTS),
        'select_cue',
        ('lw', 't6', 't3', 0),
        ('beq', 't6', 'zero', 'upload'),
        ('sltu', 't7', 't5', 't6'),
        ('bne', 't7', 'zero', 'upload'),
        ('lw', 't6', 't3', 4),
        ('sltu', 't7', 't5', 't6'),
        ('bne', 't7', 'zero', 'blit_cue'),
        ('addiu', 't3', 't3', 16),
        ('j', 'select_cue'),
        ('nop',),
        'blit_cue',
        ('lw', 't5', 't3', -8),
        ('lw', 't6', 't3', -4),
        ('lui', 't9', 0x8000),
        *address('v1', 0x80FFFFFF),
        'span',
        ('lw', 't3', 't6', 0),
        ('sll', 't4', 't3', 14),
        ('srl', 't4', 't4', 12),
        ('addu', 't4', 't4', 't2'),
        ('srl', 't7', 't3', 18),
        ('andi', 't7', 't7', 15),
        ('srl', 't3', 't3', 22),
        ('andi', 't3', 't3', 1),
        ('beq', 't3', 'zero', 'draw_span'),
        ('addu', 'v0', 'v1', 'zero'),
        ('addu', 'v0', 't9', 'zero'),
        'draw_span',
        ('sw', 'v0', 't4', 0),
        ('addiu', 't4', 't4', 4),
        ('bne', 't7', 'zero', 'draw_span'),
        ('addiu', 't7', 't7', -1),
        ('addiu', 't5', 't5', -1),
        ('bne', 't5', 'zero', 'span'),
        ('addiu', 't6', 't6', 4),
        ('sync',),
        'upload',
        ('j', 0x625400),
        ('nop',),
    ]
    return ops


def assemble_operations(ops):
    labels, code = {}, []
    pc = CODE
    for entry in ops:
        if isinstance(entry, str):
            labels[entry] = pc
        else:
            code.append((pc, entry))
            pc += 4
    if pc > STATE:
        raise ValueError('Movie hook code overlaps its state and cue data')
    words = [encode(op, args, pc, labels) for pc, (op, *args) in code]
    return labels, struct.pack(f'<{len(words)}I', *words).ljust(STATE - CODE, b'\0')


def assemble():
    return assemble_operations(probe_operations())


def make_elf(original, cues, font):
    if hashlib.sha256(original).hexdigest() != ELF_SHA:
        raise ValueError('Expected the accepted v010 executable')
    edits = bytearray(original)
    ph_at, = struct.unpack_from('<I', edits, 0x1C)
    ph_size, ph_count = struct.unpack_from('<2H', edits, 0x2A)
    if (ph_size, ph_count) != (32, 2):
        raise ValueError('Unexpected MIPS ELF program header layout')
    old_ph = struct.unpack_from('<8I', edits, ph_at + ph_size)
    kind, file_offset, vaddr, phys, file_size, memory_size, flags, align = old_ph
    if ((kind, vaddr, phys, file_size, memory_size, flags, align) !=
            (1, HYBRID_START, HYBRID_START, CODE - HYBRID_START, CODE - HYBRID_START, 7, 128) or
            file_offset + file_size != len(original)):
        raise ValueError('The new movie code would overlap the first font patch')
    labels, program = assemble()
    payload, verified = event_data(cues, font)
    new_end = up(CODE + len(program) + len(payload), POOL_ALIGNMENT)
    extra = (program + payload).ljust(new_end - CODE, b'\0')
    if new_end > CODE + 32 * 1024:
        raise ValueError('This single-movie probe must fit in 32 KiB')
    edits.extend(extra)
    struct.pack_into('<II', edits, ph_at + ph_size + 0x10, file_size + len(extra), memory_size + len(extra))

    def replace(address, preimage, words):
        pos = address - 0xFFF80
        if edits[pos:pos + len(preimage)] != preimage:
            raise ValueError(f'Unexpected movie instruction at {address:08X}')
        edits[pos:pos + len(preimage)] = struct.pack(f'<{len(words)}I', *words)

    def relocate_boundary(lui_at, addiu_at, register, old):
        for address, op, immediate in (
                (lui_at, 0x3C000000 | register << 16, lambda value: (value + 0x8000) >> 16),
                (addiu_at, 0x24000000 | register << 21 | register << 16, lambda value: value & 0xFFFF)):
            replace(address, struct.pack('<I', op | immediate(old)), (op | immediate(new_end),))

    relocate_boundary(0x1001D0, 0x1001D8, 4, CODE)
    replace(0x7D6114, struct.pack('<I', CODE), (new_end,))
    # Ubisoft's separate arena starts at align_up(_end + 0x800, 0x1000).
    # Its base and range calculations still embedded the original linker end.
    relocate_boundary(0x10196C, 0x101974, 2, STOCK_BSS_END)
    relocate_boundary(0x101A14, 0x101A24, 6, STOCK_BSS_END)
    relocate_boundary(0x101A4C, 0x101A58, 4, STOCK_BSS_END)
    replace(0x787CB0, bytes.fromhex('3000bfdf'), (jump(2, labels['movie_opened']),))
    replace(0x624668, bytes.fromhex('00091e0c'), (jump(3, labels['close_movie']),))
    replace(0x6244B4, bytes.fromhex('0095180c'), (jump(3, labels['draw_movie']),))
    return bytes(edits), labels, verified, len(extra)
