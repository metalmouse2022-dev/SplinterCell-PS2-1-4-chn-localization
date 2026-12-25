import hashlib
import struct

from scda_hybrid_font import NOTO_ALPHA, PIXEL_ALPHA, palette


STOCK_ELF_SHA = '9e8b703bb51fd8d1753670cd4068e9d0fa7c43b3e38b4ba4f014dc653c1693a5'
START = 0x985380
STATE = START + 0x400
PIXEL_CLUT = STATE + 0x40
NOTO_CLUT = PIXEL_CLUT + 0x40
END = NOTO_CLUT + 0x40

REG = {name: index for index, name in enumerate((
    'zero', 'at', 'v0', 'v1', 'a0', 'a1', 'a2', 'a3',
    't0', 't1', 't2', 't3', 't4', 't5', 't6', 't7',
    's0', 's1', 's2', 's3', 's4', 's5', 's6', 's7',
    't8', 't9', 'k0', 'k1', 'gp', 'sp', 'fp', 'ra',
))}


def jump(op, address):
    return op << 26 | (address >> 2 & 0x03FFFFFF)


def encode(op, args, pc, labels):
    imm_ops = dict(addiu=9, sltiu=11, andi=12, ori=13, xori=14, lq=30, sq=31, lw=35,
                   lbu=36, lhu=37, sw=43, lwc1=49, ld=55, sd=63)
    if op in imm_ops:
        rt, rs, data = args
        target = rt if op == 'lwc1' else REG[rt]
        return imm_ops[op] << 26 | REG[rs] << 21 | target << 16 | (data & 0xFFFF)
    if op == 'lui':
        rt, data = args
        return 15 << 26 | REG[rt] << 16 | data
    if op in ('beq', 'bne'):
        rs, rt, label = args
        disp = (labels[label] - (pc + 4)) // 4
        if not -32768 <= disp <= 32767:
            raise ValueError('MIPS branch is out of range')
        return (4 if op == 'beq' else 5) << 26 | REG[rs] << 21 | REG[rt] << 16 | (disp & 0xFFFF)
    if op in ('j', 'jal'):
        address = labels[args[0]] if isinstance(args[0], str) else args[0]
        if ((pc + 4) ^ address) >> 28:
            raise ValueError('MIPS jump crosses a 256MB boundary')
        return jump(2 if op == 'j' else 3, address)
    if op in ('addu', 'subu', 'and', 'or', 'sltu'):
        rd, rs, rt = (REG[value] for value in args)
        function = {'addu': 33, 'subu': 35, 'and': 36, 'or': 37, 'sltu': 43}[op]
        return rs << 21 | rt << 16 | rd << 11 | function
    if op in ('sll', 'srl', 'dsrl', 'dsrl32'):
        rd, rt, shift = args
        function = dict(sll=0, srl=2, dsrl=58, dsrl32=62)[op]
        return REG[rt] << 16 | REG[rd] << 11 | shift << 6 | function
    if op in ('jr', 'jalr'):
        rs = REG[args[0]]
        return rs << 21 | (REG['ra'] << 11 | 9 if op == 'jalr' else 8)
    if op == 'mfc1':
        rt, fs = args
        return 0x44000000 | REG[rt] << 16 | fs << 11
    if op == 'mul.s':
        fd, fs, ft = args
        return 0x46000002 | ft << 16 | fs << 11 | fd << 6
    if op == 'nop':
        return 0
    if op == 'sync':
        return 0xF
    raise ValueError(f'Unsupported MIPS operator {op}')


def patch_code():
    high = STATE >> 16
    font = STATE & 0xFFFF
    mode, batch = font + 4, font + 8
    ops = [
        # 0x2EC5B8. Save the active MFT and the ratio actually applied to Magma's glyph quads.
        'select_font',
        ('lui', 't3', high),
        ('lhu', 't4', 's5', 0x50),
        ('sltiu', 't4', 't4', 225),
        ('bne', 't4', 'zero', 'select_exit'),
        ('sw', 'zero', 't3', font),
        ('lbu', 't4', 's5', 0x470),
        ('addiu', 't5', 'zero', 3),
        ('bne', 't4', 't5', 'select_exit'),
        ('nop',),
        ('lw', 't4', 's5', 0x468),
        ('lhu', 't4', 't4', 0),
        ('addiu', 't5', 'zero', 256),
        ('bne', 't4', 't5', 'select_exit'),
        ('lwc1', 8, 's4', 0),
        ('mul.s', 7, 22, 8),
        ('mul.s', 9, 21, 8),
        ('lui', 't4', 0x3F80),
        ('mfc1', 't5', 7),
        ('mfc1', 't6', 9),
        ('addiu', 't5', 't5', 32),
        ('addiu', 't6', 't6', 32),
        ('subu', 't5', 't5', 't4'),
        ('subu', 't6', 't6', 't4'),
        ('sltiu', 't5', 't5', 65),
        ('sltiu', 't6', 't6', 65),
        ('and', 't5', 't5', 't6'),
        ('xori', 't5', 't5', 1),
        ('addiu', 't5', 't5', 1),
        ('sw', 't5', 't3', mode),
        ('sw', 's5', 't3', font),
        'select_exit',
        ('jr', 'ra'),
        ('lbu', 'v1', 'sp', 0x1A7E),

        # 0x2ECAA8. The original F29 restore remains in the detour's delay slot.
        'clear_font',
        ('lui', 't3', high),
        ('sw', 'zero', 't3', font),
        ('j', 0x2ECAB0),
        ('ld', 'ra', 'sp', 0x110),

        # 0x26F2B0. Mark only submissions from the active font's three page canvases.
        'submit_canvas',
        ('lui', 't3', high),
        ('lw', 't4', 't3', font),
        ('beq', 't4', 'zero', 'ordinary_canvas'),
        ('nop',),
        ('addiu', 'sp', 'sp', -0x20),
        ('sd', 'ra', 'sp', 0x10),
        ('lw', 't5', 't3', batch),
        ('sw', 't5', 'sp', 0),
        ('sw', 'zero', 't3', batch),
        ('lw', 't4', 't4', 0x47C),
        ('lw', 't5', 't4', 0),
        ('beq', 's1', 't5', 'mark_batch'),
        ('lw', 't5', 't4', 4),
        ('beq', 's1', 't5', 'mark_batch'),
        ('lw', 't5', 't4', 8),
        ('bne', 's1', 't5', 'submit'),
        ('nop',),
        'mark_batch',
        ('lw', 't5', 't3', mode),
        ('sw', 't5', 't3', batch),
        'submit',
        ('jalr', 't9'),
        ('nop',),
        ('lui', 't3', high),
        ('lw', 't5', 'sp', 0),
        ('ld', 'ra', 'sp', 0x10),
        ('sw', 't5', 't3', batch),
        ('jr', 'ra'),
        ('addiu', 'sp', 'sp', 0x20),
        'ordinary_canvas',
        ('jr', 't9'),
        ('nop',),

        # 0x6405D0. The game has resolved the cached texture and its CLUT, but has yet
        # to write TEX0. Use the original 8x2 palette transfer, then let TEX0 reload it.
        'upload_clut',
        ('lui', 't3', high),
        ('lw', 't4', 't3', batch),
        ('beq', 't4', 'zero', 'upload_exit'),
        ('ld', 't5', 's3', 0x50),
        ('dsrl', 't6', 't5', 20),
        ('andi', 't6', 't6', 0x3F),
        ('addiu', 't7', 'zero', 0x14),
        ('bne', 't6', 't7', 'upload_exit'),
        ('dsrl32', 't6', 't5', 19),
        ('andi', 't6', 't6', 0x1F),
        ('bne', 't6', 'zero', 'upload_exit'),
        ('lw', 't6', 's3', 0x10),
        ('beq', 't6', 'zero', 'upload_exit'),
        ('nop',),
        ('addiu', 'sp', 'sp', -0x30),
        ('sd', 'ra', 'sp', 0x10),
        ('sd', 'a2', 'sp', 0x20),
        ('lhu', 'a0', 't6', 0x24),
        ('lhu', 'a1', 't6', 0x38),
        ('lhu', 'a2', 't6', 0x34),
        ('lhu', 't1', 't6', 0x32),
        ('addiu', 'a3', 'zero', 8),
        ('addiu', 't0', 'zero', 2),
        ('addiu', 't2', 't3', PIXEL_CLUT & 0xFFFF),
        ('addiu', 't4', 't4', -1),
        ('beq', 't4', 'zero', 'send'),
        ('nop',),
        ('addiu', 't2', 't3', NOTO_CLUT & 0xFFFF),
        'send',
        ('jal', 0x649460),
        ('nop',),
        ('ld', 'ra', 'sp', 0x10),
        ('ld', 'a2', 'sp', 0x20),
        ('addiu', 'sp', 'sp', 0x30),
        'upload_exit',
        ('lui', 'v0', 0x95),
        ('jr', 'ra'),
        ('lw', 'a0', 'a2', 0),
    ]
    addresses, code = {}, []
    pc = START
    for entry in ops:
        if isinstance(entry, str):
            addresses[entry] = pc
        else:
            code.append((pc, entry))
            pc += 4
    binary = b''.join(struct.pack('<I', encode(op, args, pc, addresses)) for pc, (op, *args) in code)
    if len(binary) > STATE - START:
        raise ValueError('MIPS code overlaps the renderer data')
    binary = binary.ljust(PIXEL_CLUT - START, b'\0') + palette(PIXEL_ALPHA) + palette(NOTO_ALPHA)
    return addresses, binary


def patch_elf(original):
    if hashlib.sha256(original).hexdigest() != STOCK_ELF_SHA:
        raise ValueError('Expected the untouched US SC4_OFF.ELF')
    modified = bytearray(original)
    phoff, = struct.unpack_from('<I', modified, 0x1C)
    phsize, phnum = struct.unpack_from('<2H', modified, 0x2A)
    first = struct.unpack_from('<8I', modified, phoff)
    second = struct.unpack_from('<8I', modified, phoff + phsize)
    if phnum != 2 or phsize != 32 or first != (1, 128, 0x100000, 0x100000, 7876224, 8934272, 7, 128) or (
            second != (1, 7876352, START, START, 0, 0, 6, 16)):
        raise ValueError('Unexpected executable segment layout')
    labels, payload = patch_code()
    offset = (len(modified) + 127) & ~127
    if END - START != len(payload) or END >= 0x988000 or offset + len(payload) >= (len(original) + 2047) & ~2047:
        raise ValueError('Renderer segment exceeds the reserved heap or disc extent')
    modified.extend(b'\0' * (offset - len(modified)))
    modified.extend(payload)
    struct.pack_into('<8I', modified, phoff + phsize, 1, offset, START, START, len(payload), len(payload), 7, 128)

    def replace(address, before, after):
        at = first[1] + address - first[2]
        if modified[at:at + len(before)] != before:
            raise ValueError(f'Unexpected renderer hook preimage at {address:08X}')
        modified[at:at + len(before)] = after

    # Both SetupHeap and the C library brk cursor are linked to the original end.
    replace(0x1001D8, bytes.fromhex('80538424'), struct.pack('<I', 0x24840000 | (END & 0xFFFF)))
    replace(0x7D6114, struct.pack('<I', START), struct.pack('<I', END))
    replace(0x2EC5B8, bytes.fromhex('7e1aa393'), struct.pack('<I', jump(3, labels['select_font'])))
    replace(0x2ECAA8, bytes.fromhex('1001bfdf'), struct.pack('<I', jump(2, labels['clear_font'])))
    replace(0x26F2B0, bytes.fromhex('09f82003'), struct.pack('<I', jump(3, labels['submit_canvas'])))
    replace(0x6405D0, bytes.fromhex('9500023c0000c48c'), struct.pack('<2I', jump(3, labels['upload_clut']), 0))
    return bytes(modified), labels
