"""Split the two v004 glyph sheets into native 256x256 PS2 texture uploads."""
import struct
import zlib

from sc2_disc import sha
from sc2_boot import assemble
from sc2_fixed_font import FONTS
from sc2_wide import BANKS, CARRIER, CODE, MAP

PAGE_BYTES = 256 * 256
VIEW_BYTES = 0x140
PIXELS = 4 * PAGE_BYTES
STORAGE = PIXELS + 0x400
GLYPHS = 1866
COORDS = CARRIER - MAP + 0x1000 + 768
DRAW_SITE = 0x22835c
VIEW_CODE = CODE + 0x540
V004_ELF = 'd3a92936d86c5e4446faf94a2ae3e1de6b7760fbcfbc345b7082f0b1f25eaa84'
VIEW_TAIL = 0x800
VIEW_MARKER = int.from_bytes(b'S2V6', 'little')


def retile(common, elf):
    result = bytearray(common)
    coords = bytearray()
    sheets = []
    for bank, name in enumerate(BANKS):
        end = FONTS[name][3]
        start = end - PAGE_BYTES
        magic, packed, height, size = struct.unpack_from('<4sIII', common, start)
        if (magic, height, size) != (b'S2CN', 512, PIXELS):
            raise ValueError('Wrong v004 sheet header')
        old = zlib.decompress(common[start+16:start+16+packed])
        if len(old) != size:
            raise ValueError('Incomplete v004 sheet')
        pages = bytearray(STORAGE)
        for y in range(256):
            pages[y*256:(y+1)*256] = old[y*512:y*512+256]
        for i in range(GLYPHS//2):
            index = bank*(GLYPHS//2) + i
            sx, sy = struct.unpack_from('<HH', elf, COORDS + index*4)
            if sy >> 15 != bank:
                raise ValueError('Unknown bank at glyph %d' % index)
            sy &= 0x7fff
            tile, cell = divmod(i, 19*19)
            tile += 1
            x, y = 1 + cell%19*13, 1 + cell//19*13
            coords.extend(struct.pack('<HH', x + tile*256, y + bank*32768))
            for row in range(12):
                src = (sy+row)*512 + sx
                dst = tile*PAGE_BYTES + (y+row)*256 + x
                pages[dst:dst+12] = old[src:src+12]
        compressed = zlib.compress(pages, 9)
        header = struct.pack('<4sIII', b'S2PG', len(compressed), 4, STORAGE)
        if len(header) + len(compressed) > PAGE_BYTES:
            raise ValueError('New sheet exceeds its original file allocation')
        result[start:end] = (header + compressed).ljust(PAGE_BYTES, b'\0')
        sheets.append(bytes(pages))
    return bytes(result), bytes(coords), sheets


def view_program(late=False):
    # At this point s0 points to a resolved glyph, and a1 is the native UTexture.
    # The native texture owns the entire inflated buffer. Its first 64 KiB is
    # the unchanged legacy page. Three immutable views address its CJK pages.
    # Only these two textures have the special FArray capacity.
    ops = [('lw','a0','s0',0), ('lw','a2','s0',4), ('srl','t4','a0',8)]
    if not late:
        ops += [('beq','t4','zero','resume'), ('nop',)]
    ops += [('sltiu','t5','t4',4), ('beq','t5','zero','resume'), ('nop',),
           ('lw','t5','a1',0xb0), ('beq','t5','zero','resume'), ('nop',),
           ('lw','t6','t5',0x18), ('lui','t7',4)]
    if late:
        ops += [('bne','t6','t7','resume'), ('nop',), ('lw','t6','t5',0x10),
                ('addu','t7','t6','t7'), ('lw','t8','t7',-VIEW_TAIL),
                ('lui','t9',VIEW_MARKER>>16), ('ori','t9','t9',VIEW_MARKER&0xffff),
                ('bne','t8','t9','resume'), ('nop',),
                ('addiu','t7','t7',16-VIEW_TAIL), ('addu','t8','t4','zero')]
    else:
        ops += [('ori','t8','t7',STORAGE-PIXELS), ('bne','t6','t8','resume'), ('nop',),
                ('lw','t6','t5',0x10), ('addu','t7','t6','t7'), ('addiu','t8','t4',-1)]
    ops += [('andi','a0','a0',255),
           ('sll','t9','t8',8), ('sll','t8','t8',6),
           ('addu','t7','t7','t9'), ('addu','t7','t7','t8'),
           ('lw','t8','t7',0), ('bne','t8','zero','ready'), ('nop',),
           ('addiu','sp','sp',-32), ('sd','t1','sp',0),
           ('sd','t2','sp',8), ('sd','t3','sp',16)]
    # Use word copies: native UObject allocations are only four-byte aligned.
    def copy(label, src, dest_offset, length):
        return [('addu','t8',src,'zero'), ('addiu','t9','t7',dest_offset),
                ('addiu','t3','t8',length), label, ('lw','t2','t8',0), ('addiu','t8','t8',4),
                ('sw','t2','t9',0), ('bne','t8','t3',label), ('addiu','t9','t9',4)]
    ops += copy('copy_texture','a1',0,0xd0)
    ops += [('lw','t1','a1',0xc0)]
    ops += copy('copy_interface','t1',0xe0,0x18)
    ops += copy('copy_mip','t5',0x100,0x2c)
    ops += [('addiu','t8','t7',0xe0), ('sw','t8','t7',0xc0),
            ('addiu','t8','t7',0x100), ('sw','t8','t7',0xb0),
            ('sw','t7','t7',0x9c), ('sw','t7','t7',0xf0),
            # The stock resource key has tag E0. E1/E2 denote other engine
            # resources. Give the three views their own F1/F2/F3 tags.
            ('lw','t8','t7',0xe8), ('addiu','t8','t8',16),
            ('addu','t8','t8','t4'), ('sw','t8','t7',0xe8),
            ('sll','t4','t4',16), ('addu','t6','t6','t4'), ('sw','t6','t7',0x110),
            ('lui','t8',1), ('sw','t8','t7',0x118)]
    if late:
        ops += [('sw','t8','t7',0x114), ('addiu','t8','zero',256)]
        ops += [('sw','t8','t7',field) for field in (0x58,0x5c,0x60,0x64,0x104,0x108)]
        for field in (0x54,0x10c):
            ops += [('lw','t8','t7',field), ('srl','t8','t8',16), ('sll','t8','t8',16),
                    ('ori','t8','t8',0x0808), ('sw','t8','t7',field)]
    ops += [('ld','t1','sp',0), ('ld','t2','sp',8),
            ('ld','t3','sp',16), ('addiu','sp','sp',32),
            'ready', ('addu','a1','t7','zero'), 'resume', ('j',DRAW_SITE+8), ('nop',)]
    return assemble(ops, VIEW_CODE)


def patch_elf(elf, coords):
    if sha(elf) != V004_ELF or len(coords) != GLYPHS*4:
        raise ValueError('Expected v004 single-player executable and complete codebook')
    result = bytearray(elf)
    result[COORDS:COORDS+len(coords)] = coords
    carrier = CARRIER-MAP
    # Decode a verified S2PG payload. Keep the serialized 256x256 texture and
    # mip descriptors. Only the owner array's capacity includes all four tiles.
    def put(offset, ops):
        data = assemble(ops, CODE + offset)
        result[carrier+offset:carrier+offset+len(data)] = data
    put(0x3bc, [('lui','t5',0x4750), ('ori','t5','t5',0x3253)])
    put(0x3e0, [('lw','t6','t4',8), ('addiu','t5','zero',4),
                ('beq','t6','t5','valid'), ('nop',), ('j',CODE+0x4e0), ('nop',),
                'valid', ('lui','t5',4), ('ori','t5','t5',STORAGE-PIXELS)])
    put(0x470, [('lw','t5','sp',0), ('lw','t6','sp',4), ('lui','t7',1),
                ('sw','t5','s1',0x10), ('sw','t7','s1',0x14), ('sw','t6','s1',0x18),
                ('j',CODE+0x4c4), ('sw','t4','sp',0)])
    code = view_program()
    at = carrier + VIEW_CODE - CODE
    if VIEW_CODE-CODE+len(code)>0x800 or any(elf[at:at+len(code)]):
        raise ValueError('Page view code overlaps startup')
    result[at:at+len(code)] = code
    result[DRAW_SITE-MAP:DRAW_SITE-MAP+8] = assemble([('j',VIEW_CODE),('nop',)],DRAW_SITE)
    return bytes(result)


def late_pages(elf, old_elf, common):
    """Keep the v004 loader and heap layout, and create texture views on draw."""
    if sha(old_elf)!=V004_ELF:
        raise ValueError('Wrong recovered v004 executable')
    raw=bytearray(common)
    for name in BANKS:
        end=FONTS[name][3]
        start=end-PAGE_BYTES
        magic, size, pages, length=struct.unpack_from('<4sIII',raw,start)
        if (magic,pages,length)!=(b'S2PG',4,STORAGE):
            raise ValueError('Expected the v005 font data')
        pixels=bytearray(zlib.decompress(raw[start+16:start+16+size]))
        if len(pixels)!=STORAGE or any(pixels[PIXELS-VIEW_TAIL:]):
            raise ValueError('No transparent space for the font views')
        del pixels[PIXELS:]
        struct.pack_into('<I',pixels,PIXELS-VIEW_TAIL,VIEW_MARKER)
        packed=zlib.compress(pixels,9)
        if len(packed)+16>PAGE_BYTES:
            raise ValueError('Packed font exceeds the existing texture allocation')
        raw[start:end]=(struct.pack('<4sIII',b'S2CN',len(packed),512,PIXELS)+packed).ljust(PAGE_BYTES,b'\0')
    result=bytearray(old_elf)
    result[COORDS:COORDS+4*GLYPHS]=elf[COORDS:COORDS+4*GLYPHS]
    view=view_program(late=True)
    start=CARRIER-MAP+VIEW_CODE-CODE
    if VIEW_CODE-CODE+len(view)>0x800 or any(result[start:start+len(view)]):
        raise ValueError('Draw hook overlaps existing code')
    result[start:start+len(view)]=view
    result[DRAW_SITE-MAP:DRAW_SITE-MAP+8]=assemble([('j',VIEW_CODE),('nop',)],DRAW_SITE)
    return bytes(result),bytes(raw)
