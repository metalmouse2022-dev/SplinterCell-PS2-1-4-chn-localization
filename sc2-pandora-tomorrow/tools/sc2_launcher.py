"""Patch the launcher language table and its fixed-pitch 256x128 sheet."""
import struct

from sc2_disc import FONT, sha
from scda_startup_text import draw_han

TABLE = 0x89e20
FIELDS = (0x8c580, 0x8c5a0, 0x8c5b4, 0x8c5c8, 0x8c5e0)
BASE = 0x1fff80
MARK = 0x6c0d


def slots(pixels, table):
    result = []
    for top in range(0, 120, 15):
        if pixels[top*256+1]!=MARK or pixels[top*256:(top+1)*256].count(MARK)<240:
            raise ValueError('Lost launcher row separator')
        row = pixels[(top+1)*256:(top+2)*256]
        edges = [i for i, value in enumerate(row) if value == MARK]
        for a, b in zip(edges, edges[1:]):
            image = tuple(tuple(pixels[y*256+a+1:y*256+b]) for y in range(top+1, top+15))
            result.append((table[len(result)], image))
    if any(table[len(result):]):
        raise ValueError('Launcher lookup and glyph count differ')
    return result


def patch_launcher(exe, sheet, pairs):
    if sha(exe) != '4c8402a106a9e13dedb6eecdaebe507391ce617c8e8a5ee8ab440307362b6deb' or sha(sheet) != '3174745e3fa6b5049673e680280d2d53b4e9786c839c0983553c72561b535b0e':
        raise ValueError('Unknown launcher or font')
    pixels = list(struct.unpack_from('<32768H',sheet,64))
    table = exe[TABLE:TABLE+225]
    stock = slots(pixels, table)
    chars = sorted({c for _, zh in pairs for c in zh if ord(c)>255})
    free = [i for i in range(0xa1,256) if i not in table and i not in exe[0x949e0:0x97360]]
    mapping = dict(zip(chars,free,strict=False))
    if len(mapping)!=len(chars):
        raise ValueError('Launcher code budget exceeded')
    masks = draw_han(FONT,chars)
    # First six rows stay byte-identical. Retain all visible glyphs and the
    # outermost space records so both first-hit and last-hit lookups agree.
    count = sum(pixels[y*256:(y+1)*256].count(MARK)-1 for y in range(1,90,15))
    tail = [(c,m) for c,m in stock[count:-1] if c!=32 or any(any(row) for row in m)]
    for c in chars:
        tail.append((mapping[c], ((0,)*12,) + masks[c]))
    tail.append(stock[-1])
    out_table = bytearray(table[:count])
    y, x = 91, 0
    for line in list(range(91,105))+list(range(106,120)):
        pixels[line*256:(line+1)*256] = [0]*256
    for code, rows in tail:
        width = len(rows[0])
        if x+width+1 >= 256:
            y += 15
            x = 0
        if y > 106:
            raise ValueError('Launcher sheet overflow')
        for dy, row in enumerate(rows):
            p = (y+dy)*256+x
            pixels[p:p+width+2] = [MARK,*row,MARK]
        out_table.append(code)
        x += width+1
    out_table = out_table.ljust(225,b'\0')
    saved = slots(pixels,out_table)
    if saved != stock[:count]+tail:
        raise ValueError('Launcher layout readback failed')
    for seq in (stock, list(reversed(stock))):
        compare = saved if seq is stock else list(reversed(saved))
        lookup = dict(compare)
        if any(lookup[c] != v for c,v in dict(seq).items()):
            raise ValueError('Original launcher glyph changed')
    atlas = bytearray(sheet)
    struct.pack_into('<32768H',atlas,64,*pixels)
    launch = bytearray(exe)
    launch[TABLE:TABLE+225] = out_table
    # The original English START prompt gives enough room for five shorter
    # literals. Only English pointers change, including originally shared ones.
    arena = 0x95060
    limit = exe.index(0,arena)+1
    listing = []
    for field,(src,zh) in zip(FIELDS,pairs,strict=True):
        old = struct.unpack_from('<I',exe,field)[0]-BASE
        if exe[old:exe.index(0,old)].decode('latin1') != src:
            raise ValueError('Source language table mismatch')
        val = bytes(mapping.get(c,ord(c)) for c in zh)+b'\0'
        if arena+len(val)>limit:
            raise ValueError('Menu string arena overflow')
        launch[arena:arena+len(val)] = val
        struct.pack_into('<I',launch,field,BASE+arena)
        listing.append((field,arena,zh))
        arena += len(val)
    reverse = {code:c for c,code in mapping.items()}
    for field,_,zh in listing:
        p = struct.unpack_from('<I',launch,field)[0]-BASE
        if ''.join(reverse.get(c,chr(c)) for c in launch[p:launch.index(0,p)])!=zh:
            raise ValueError('Launcher text readback failed')
    return bytes(launch),bytes(atlas),mapping
