"""Install the Chinese renderer from the primary load segment after the stock CRT sets up the stack."""
import struct

from scda_hybrid_renderer import encode, jump

MAIN = 0x100000
MAP = 0xfff80
ENTRY = 0x100008
CALL_SITE = 0x1001e8
GAME_INIT = 0x11c618
FLUSH_CACHE = 0x112520
INSTALL_AT = 0x800  # Padding before the codebook at +0x1000.
EMPTY_PH = (1,4068864,0x1f3cf80,0x1f3cf80,0,0,6,16)
SAVED = ('a0','v0','v1','t4','t5','t6','t7','ra')


def assemble(ops, address):
    labels = {}
    code = []
    for op in ops:
        if isinstance(op,str):
            labels[op] = address+4*len(code)
        else:
            code.append(op)
    return b''.join(struct.pack('<I',encode(op,args,address+4*i,labels))
                    for i,(op,*args) in enumerate(code))


def immediate(reg, value):
    return [('lui',reg,value>>16),('ori',reg,reg,value&0xffff)]


def install(elf):
    """Convert the v003 two-header layout into a primary-segment-only startup."""
    first = struct.unpack_from('<8I',elf,52)
    second = struct.unpack_from('<8I',elf,84)
    kind, file_at, runtime, phys, size, memsize, flags, alignment = second
    if (first!=(1,128,MAIN,MAIN,4068736,31707008,7,128) or
            (kind,file_at,runtime,phys,memsize,flags,alignment)!=(1,0x447a80-MAP,EMPTY_PH[2],runtime,size,7,128)
            or struct.unpack_from('<I',elf,24)[0]!=runtime or not 0x1000<size<=40960 or size%128):
        raise ValueError('Unexpected single-player executable layout')
    carrier = file_at+MAP
    if (struct.unpack_from('<II',elf,CALL_SITE-MAP)!=(jump(3,GAME_INIT),0) or
            struct.unpack_from('<4I',elf,FLUSH_CACHE-MAP)!=(0x24030064,0xc,0x03e00008,0)):
        raise ValueError('Unknown game initialization or cache flush routine')
    clear = assemble([*immediate('t4',carrier),*immediate('t5',carrier+size),'clear',
                      ('sw','zero','t4',0),('addiu','t4','t4',4),('bne','t4','t5','clear'),('nop',),
                      ('j',ENTRY),('nop',)],runtime)
    if elf[file_at:file_at+len(clear)]!=clear:
        raise ValueError('Unknown renderer entry and clear loop')
    frame = 8*len(SAVED)
    low_ops = [('addiu','sp','sp',-frame),*(('sd',r,'sp',8*i) for i,r in enumerate(SAVED)),
               *immediate('t4',carrier),*immediate('t5',runtime),*immediate('t6',carrier+size),
               'copy',('lw','t7','t4',0),('addiu','t4','t4',4),('sw','t7','t5',0),
               ('bne','t4','t6','copy'),('addiu','t5','t5',4),('sync',),
               ('jal',FLUSH_CACHE),('addiu','a0','zero',0),
               ('jal',FLUSH_CACHE),('addiu','a0','zero',2),('j',runtime),('nop',)]
    low = assemble(low_ops,carrier+INSTALL_AT)
    high_at = INSTALL_AT+len(low)
    high = assemble([*(('ld',r,'sp',8*i) for i,r in enumerate(SAVED)),
                     ('j',GAME_INIT),('addiu','sp','sp',frame)],runtime+high_at)
    end = high_at+len(high)
    if end>0x1000 or any(elf[file_at+INSTALL_AT:file_at+end]):
        raise ValueError('Installer would overwrite a text hook or the codebook')
    result = bytearray(elf)
    struct.pack_into('<I',result,24,ENTRY)
    struct.pack_into('<8I',result,84,*EMPTY_PH)
    struct.pack_into('<I',result,CALL_SITE-MAP,jump(3,carrier+INSTALL_AT))
    struct.pack_into('<I',result,file_at+len(clear)-8,jump(2,runtime+high_at))
    result[file_at+INSTALL_AT:file_at+end] = low+high
    return bytes(result),dict(elf_entry=ENTRY,call_site=CALL_SITE,installer=carrier+INSTALL_AT,
                              source=carrier,destination=runtime,copy_bytes=size,high_resume=runtime+high_at,
                              original_call=GAME_INIT,cache_modes=[0,2])
