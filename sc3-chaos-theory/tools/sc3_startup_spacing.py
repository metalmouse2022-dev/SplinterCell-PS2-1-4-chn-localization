"""Space SC3's startup glyphs without changing their source texture rectangles."""
import struct
from sc3_startup_fixed import game_rectangles, TABLE

BASE=0x1fff80
# Store width+2 as the text advance; both layout passes already use this table.
# Draw an actual width-sized quad and keep its two UV endpoints on ink texel centers.
PATCH={
    0x2202f4:(0x2563ffff,0x25630002), # marker x - start + 2
    0x21d808:(0,0x254afffe),         # shadow screen width = advance - 2
    0x21d82c:(0,0x254affff),         # shadow UV span = screen width - 1
    0x21d858:(0x326200ff,0x00131080), # s3 was already masked at 0x21d7d8
    0x21d860:(0x00021080,0x02421821),
    0x21d864:(0x02421821,0x24730810), # save pointer used for advancing the pen
    0x21d874:(0x24730810,0x254afffe), # normal screen width
    0x21d894:(0,0x254affff),         # normal UV span, after mtc1
}

def space_launcher(exe,lbf):
    out=bytearray(exe)
    for addr,(before,after) in PATCH.items():
        pos=addr-BASE
        if struct.unpack_from('<I',exe,pos)[0]!=before:raise ValueError(f'Wrong instruction at {addr:X}')
        struct.pack_into('<I',out,pos,after)
    table=exe[TABLE:TABLE+225]
    rectangles=game_rectangles(lbf,table)
    if len(rectangles)!=213:raise ValueError('Input is not the v003 fixed-pitch atlas')
    return bytes(out)
