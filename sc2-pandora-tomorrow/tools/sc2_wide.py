"""Extend SC2A's seven byte cursors while retaining v002's serialized font objects."""
import struct
import zlib

from sc2_disc import FONT, sha
from sc2_fixed_font import FONTS, PALETTES
from sc2_gamefont import tight_deflate
from sc2_boot import install as install_startup
from scda_hybrid_renderer import encode as insn, jump, REG
from scda_startup_text import draw_han

MAP=0xfff80
CODE=0x1f3cf80
CARRIER=0x447a80
LOOKUP=CODE+0x1000
MAGIC=b'S2CN'
BANKS=('ETitleFont','ETitleBoldFont')

# The original comparisons examine the next *byte* after a glyph fits. Their
# taken paths record the accepted byte cursor without consuming a delimiter.
WORD_BREAKS = (
    (0x2271d4,'s2','s1','a0',0x2271f0),
    (0x227b08,'s4','s2','a0',0x227b20),
    (0x333d5c,'s4','s2','v1',0x333d78),
    (0x33438c,'s4','s2','v1',0x3343a8),
)


def make_encoding(strings):
    # The English pilot reclaimed the Latin middle-dot slot. Chinese names
    # must use its own wide glyph instead of retrieving the old pilot phrase.
    chars=sorted({c for s in strings for c in s if ord(c)>255})
    if any('·' in s for s in strings):
        chars.append('·')
    # The lead bytes are absent from every one of the 455 stock locale files
    # (checked at build time). Keep all original PS2 icon bytes out of pairs.
    return chars


class Wide:
    def __init__(self,chars,stock_bytes):
        self.chars=chars
        self.tails=[i for i in range(0x80,0x100) if i not in (0xa0,0xd9,0xda,0xdb,0xfd,0xff)]
        self.leads=[i for i in range(0x80,0xff) if i not in stock_bytes and i not in (0xa0,0xd9,0xda,0xdb,0xfd)]
        if len(chars)>len(self.tails)*len(self.leads):
            raise ValueError('Insufficient free dispatch codes')
        self.by_char={c:bytes((self.leads[i//len(self.tails)],self.tails[i%len(self.tails)])) for i,c in enumerate(chars)}
        self.by_pair={v:k for k,v in self.by_char.items()}

    def encode(self,text):
        out=b''.join(self.by_char[c] if c in self.by_char else bytes([ord(c)]) for c in text)
        p=0; result=[]
        while p<len(out):
            if out[p:p+2] in self.by_pair:
                result.append(self.by_pair[out[p:p+2]]);p+=2
            else:
                result.append(chr(out[p]));p+=1
        if ''.join(result)!=text:
            raise ValueError('Ambiguous legacy byte before wide character')
        return out


def font_banks(common,wide):
    """Keep every asset and descriptor at its v002 stream position."""
    masks=draw_han(FONT,wide.chars)
    counts=((len(wide.chars)+1)//2,len(wide.chars)//2)
    coordinates=[]; metadata=[]
    edited=bytearray(common)
    for bank,(name,count) in enumerate(zip(BANKS,counts)):
        _,_,_,end,old_height,_=FONTS[name]
        pos=end-256*old_height
        source=common[pos:end]
        height=512 if count<=361+39*19 else 1024
        out=bytearray(512*height)
        for y in range(old_height):
            out[y*512:y*512+256]=source[y*256:y*256+256]
        color=PALETTES[name][1]
        begin=sum(counts[:bank])
        for i,c in enumerate(wide.chars[begin:begin+count]):
            if i<361:
                x=261+i%19*13;y=1+i//19*13
            else:
                x=1+(i-361)%39*13;y=261+(i-361)//39*13
            if x+12>512 or y+12>height or any(masks[c][12]):
                raise ValueError(f'CJK cell exceeds font dimensions: {c}')
            coordinates.append(struct.pack('<HH',x,y|(bank<<15)))
            for j,row in enumerate(masks[c][:12]):
                out[(y+j)*512+x:(y+j)*512+x+12]=bytes(color if v else 0 for v in row)
        packed=zlib.compress(out,9)
        if len(packed)+16>len(source):
            packed=tight_deflate(out)
        if len(packed)+16>len(source):
            raise ValueError(f'{name} compressed font payload too large: {len(packed)}')
        payload=struct.pack('<4sIII',MAGIC,len(packed),height,len(out))+packed
        edited[pos:end]=payload.ljust(len(source),b'\0')
        checked=zlib.decompress(edited[pos+16:pos+16+len(packed)])
        if checked!=out or any(checked[y*512:y*512+256]!=source[y*256:y*256+256] for y in range(old_height)):
            raise ValueError('Reopened font changed existing glyphs')
        metadata.append(dict(name=name,characters=count,width=512,height=height,stream_bytes=len(source),
                             compressed_bytes=len(packed),pixels_sha256=sha(out)))
    return bytes(edited),b''.join(coordinates),metadata


def mv(dst,src):
    return ('addu',dst,src,'zero')


def address(dst,value):
    return [('lui',dst,value>>16),('ori',dst,dst,value&65535)]


def build_elf(stock,wide,coordinates):
    """Use the empty second program header. Restore its original zero carrier at entry."""
    if sha(stock)!='d189ed970d9f318907d43a072d56c5b7781f90c4865702bd84df7542937dc292':
        raise ValueError('Wrong SC2A executable')
    image=bytearray(stock)
    leads=b''.join(struct.pack('<H',wide.leads.index(i)*len(wide.tails) if i in wide.leads else 65535) for i in range(256))
    tails=bytes(wide.tails.index(i) if i in wide.tails else 255 for i in range(256))
    data=leads+tails+coordinates
    length=(0x1000+len(data)+127)&~127
    heap=(CODE+length+127)&~127
    if length>40960 or any(stock[CARRIER-MAP:CARRIER-MAP+length]):
        raise ValueError('Zero carrier is too short')
    ops=['entry',*address('t4',CARRIER),*address('t5',CARRIER+length),'clear',
         ('sw','zero','t4',0),('addiu','t4','t4',4),('bne','t4','t5','clear'),('nop',),
         ('j',0x100008),('nop',)]
    # A wide character uses one of two reserved slots, served by the existing
    # v002 22-character pages 7 and 8. Materialize its 12px source rectangle
    # immediately before the game's regular measurement / draw lookup.
    ops+=['decode',('lbu','t5','t4',0),*address('t8',LOOKUP),('sll','t5','t5',1),
          ('addu','t5','t5','t8'),('lhu','t5','t5',0),('ori','t6','zero',65535),
          ('beq','t5','t6','legacy'),('nop',),('lbu','t6','t4',1),('addu','t6','t8','t6'),
          ('lbu','t6','t6',512),('ori','t7','zero',255),('beq','t6','t7','legacy'),('nop',),
          ('addu','t5','t5','t6'),('sltiu','t6','t5',len(wide.chars)),('beq','t6','zero','legacy'),('nop',),
          ('lw','t6','t9',0x2c),('addiu','t7','zero',22),('bne','t6','t7','legacy'),('nop',),
          ('sll','t5','t5',2),('addu','t8','t8','t5'),('lhu','t6','t8',768),('lhu','t7','t8',770),
          ('srl','t8','t7',15),('andi','t7','t7',0x7fff),
          ('lw','t4','t9',0x34),('addiu','t5','t8',7),('sltu','t4','t5','t4'),
          ('beq','t4','zero','legacy'),('nop',),('lw','t4','t9',0x30),
          ('beq','t4','zero','legacy'),('nop',),('sll','t5','t5',4),('addu','t4','t4','t5'),
          ('lw','t5','t4',8),('sltiu','t5','t5',9),('bne','t5','zero','legacy'),('nop',),
          ('lw','t4','t4',4),('beq','t4','zero','legacy'),('nop',),
          ('sw','t6','t4',8*16),('sw','t7','t4',8*16+4),('addiu','t5','zero',12),
          ('sw','t5','t4',8*16+8),('sw','t5','t4',8*16+12),
          ('addiu','t5','zero',162),('beq','t8','zero','decoded'),('nop',),
          ('addiu','t5','t5',22),'decoded',('jr','ra'),('nop',),
          'legacy',('jr','ra'),mv('t5','zero')]
    patches=[]
    # At these six boundaries v1 is the engine's remapped unsigned byte.
    for site,font,base,cursor in (
        (0x224da8,'s1','fp','s2'),(0x226a98,'s5','fp','s3'),(0x2270d0,'s3','s2','s1'),
        (0x227a40,'s1','s4','s2'),(0x333c80,'s1','s4','s2'),(0x3342c0,'s1','s4','s2')):
        name=f'site_{site:x}';patches.append((site,name))
        ops += [name,('addu','t4',base,cursor),('jal','decode'),mv('t9',font),
                ('beq','t5','zero',name+'_end'),('nop',),mv('v1','t5'),('addiu',cursor,cursor,1)]
        if site==0x226a98:
            ops += [('lw','t4','sp',0xb0),('addiu','t4','t4',1),('sw','t4','sp',0xb0)]
        ops += [name+'_end',('lw','v0',font,0x2c),('j',site+4),('nop',)]
    # The draw loop optionally peeks past '&' before drawing an accelerator.
    site=0x2282c8;patches.append((site,'draw'))
    ops+=['draw',('lw','t4','sp',0xdc),('lw','t6','sp',0xc0),('addu','t4','t4','t6'),
          ('lw','t6','sp',0xb0),('addu','t4','t4','t6'),('jal','decode'),mv('t9','s4'),
          ('beq','t5','zero','draw_exit'),('nop',),('beq','s6','zero','glyph'),('nop',),
          ('beq','zero','zero','draw_advance'),('nop',),'glyph',mv('a0','t5'),'draw_advance',
          ('lw','t6','sp',0xb0),('bne','t6','zero','draw_exit'),('nop',),
          ('lw','t4','sp',0xc0),('addiu','t4','t4',1),('sw','t4','sp',0xc0),
          'draw_exit',('lw','a3','s4',0x2c),('j',site+8),('lw','v0','s4',0x34)]
    # CJK has no inter-word spaces. A legal break can fall on either side of
    # a valid double-byte glyph, while leaving ASCII words and icons intact.
    # At these original BEQs the delay slot sets one of the parser flags.
    for site,base,cursor,char,taken in WORD_BREAKS:
        label=f'word_{site:x}'
        ops += [label,('addiu','t4','zero',32),('beq',char,'t4',label+'_take'),('nop',),
                ('addu','t4',base,cursor),('jal','boundary'),mv('t9',cursor),
                ('bne','t5','zero',label+'_take'),('nop',),('j',site+8),('nop',),
                label+'_take',('j',taken),('nop',)]
    ops += ['boundary',*address('t8',LOOKUP),'boundary_test',('lbu','t5','t4',0),
            ('sll','t5','t5',1),('addu','t5','t8','t5'),('lhu','t5','t5',0),
            ('ori','t7','zero',65535),('beq','t5','t7','boundary_previous'),('nop',),
            ('lbu','t6','t4',1),('addu','t6','t8','t6'),('lbu','t6','t6',512),
            ('ori','t7','zero',255),('beq','t6','t7','boundary_previous'),('nop',),
            ('addu','t5','t5','t6'),('sltiu','t5','t5',len(wide.chars)),
            ('bne','t5','zero','boundary_done'),('nop',),'boundary_previous',
            ('sltiu','t5','t9',2),('bne','t5','zero','boundary_no'),('nop',),
            mv('t9','zero'),('j','boundary_test'),('addiu','t4','t4',-2),
            'boundary_no',mv('t5','zero'),'boundary_done',('jr','ra'),('nop',)]
    # Run after FMipmap's payload and dimensions have been read, but before
    # PS2 texture conversion. The original FArray allocator owns both buffers.
    ops+=['expand',('lw','t4','s1',0x14),('lui','t5',1),('bne','t4','t5','mip_exit'),('nop',),
          ('lw','t4','s1',0x10),('beq','t4','zero','mip_exit'),('nop',),
          ('lw','t6','t4',0),*address('t5',int.from_bytes(MAGIC,'little')),
          ('bne','t6','t5','mip_exit'),('nop',),('lw','t6','t4',4),('ori','t5','zero',65520),
          ('sltu','t7','t5','t6'),('bne','t7','zero','mip_exit'),('nop',),
          ('lw','t6','t4',8),('addiu','t5','zero',512),('beq','t6','t5','valid_height'),('nop',),
          ('addiu','t5','zero',1024),('bne','t6','t5','mip_exit'),('nop',),'valid_height',
          ('sll','t5','t6',9),('lw','t6','t4',12),('bne','t5','t6','mip_exit'),('nop',),
          ('addiu','sp','sp',-0x30),('sd','ra','sp',0x20),
          ('lw','t6','t4',12),('sw','zero','sp',0),('sw','t6','sp',4),('sw','t6','sp',8),
          ('sd','t6','sp',0x10),mv('a0','sp'),('jal',0x15da30),('addiu','a1','zero',1),
          ('lw','a0','sp',0),('beq','a0','zero','restore'),('nop',),('lw','t4','s1',0x10),
          ('lw','a3','t4',4),('addiu','a2','t4',16),('jal',0x3e7910),('addiu','a1','sp',0x10),
          ('bne','v0','zero','free_temp'),('nop',),('lw','t5','sp',0x10),('lw','t6','sp',4),
          ('bne','t5','t6','free_temp'),('nop',),
          ('lw','t4','s1',0x10),('lw','t7','t4',8),('addiu','t5','zero',512),
          ('sw','t5','s1',4),('sw','t7','s1',8),('sw','t5','s7',0x58),('sw','t7','s7',0x5c),
          ('sw','t5','s7',0x60),('sw','t7','s7',0x64),('addiu','t6','zero',9),
          ('srl','t7','t7',10),('addu','t7','t6','t7'),
          ('sb','t6','s1',12),('sb','t7','s1',13),('sb','t6','s7',0x54),('sb','t7','s7',0x55),
          ('lw','t5','sp',0),('lw','t6','sp',4),('sw','t5','s1',0x10),('sw','t6','s1',0x14),
          ('sw','t6','s1',0x18),('sw','t4','sp',0),'free_temp',('sw','zero','sp',4),
          ('sw','zero','sp',8),mv('a0','sp'),('jal',0x15da30),('addiu','a1','zero',1),
          'restore',('ld','ra','sp',0x20),('addiu','sp','sp',0x30),'mip_exit',
          ('lw','v1','gp',-0x694c),('beq','v1','zero','no_convert'),('nop',),
          ('j',0x26e118),('nop',),'no_convert',('j',0x26e148),('nop',)]
    labels={};entries=[]
    for op in ops:
        if isinstance(op,str):labels[op]=CODE+4*len(entries)
        else:entries.append(op)
    def instruction(i,op):
        if op[0]=='sb':
            _,rt,rs,imm=op
            return 40<<26|REG[rs]<<21|REG[rt]<<16|imm
        return insn(op[0],op[1:],CODE+4*i,labels)
    words=[instruction(i,op) for i,op in enumerate(entries)]
    binary=struct.pack(f'<{len(words)}I',*words)
    if len(binary)>0x1000:raise ValueError('Program overlaps codebook')
    segment=(binary.ljust(0x1000,b'\0')+data).ljust(length,b'\0')
    carrier=CARRIER-MAP
    image[carrier:carrier+length]=segment
    if struct.unpack_from('<8I',stock,84)!=(1,4068864,CODE,CODE,0,0,6,16):
        raise ValueError('Unexpected second ELF load descriptor')
    struct.pack_into('<8I',image,84,1,carrier,CODE,CODE,length,length,7,128)
    struct.pack_into('<I',image,24,CODE)
    def put(addr,old,new):
        if struct.unpack_from('<I',stock,addr-MAP)[0]!=old:raise ValueError(f'Wrong instruction at {addr:x}')
        struct.pack_into('<I',image,addr-MAP,new)
    for site,name in patches:
        old=struct.unpack_from('<I',stock,site-MAP)[0]
        if old>>26!=35 or old&65535!=0x2c:raise ValueError('Missing UFont load')
        put(site,old,jump(2,labels[name]))
        # The original DIV needs the value loaded by our stub. Move it out of
        # the delay slot, executing it once in the stub before resuming.
        delay=struct.unpack_from('<I',stock,site+4-MAP)[0]
        if name!='draw':
            if delay&63!=26:raise ValueError('Expected signed page division')
            # Return directly to original division. Replace delay with NOP and
            # re-emit DIV in the return-jump delay slot.
            put(site+4,delay,0)
            at=carrier+labels[name+'_end']-CODE
            struct.pack_into('<II',image,at+4,jump(2,site+8),delay)
        else:put(site+4,delay,0)
    for site,_,_,char,taken in WORD_BREAKS:
        old=struct.unpack_from('<I',stock,site-MAP)[0]
        imm=struct.unpack('<h',struct.pack('<H',old&0xffff))[0]
        if old>>26!=4 or old>>21&31!=REG[char] or site+4+4*imm!=taken:
            raise ValueError(f'Unknown wrapping comparison at {site:x}')
        put(site,old,jump(2,labels[f'word_{site:x}']))
    # The hook's exit reproduces the original optional conversion branch.
    put(0x26e10c,0x8f8396b4,jump(2,labels['expand']))
    put(0x26e110,4<<26|REG['v1']<<21|13,0)
    # BSS clear ends at the original address. Only the heap moves above our segment.
    for high,low in ((0x1001d0,0x1001d8),(0x19aff4,0x19b000)):
        put(high,0x3c040000|((CODE+0x8000)>>16),0x3c040000|((heap+0x8000)>>16))
        put(low,0x24840000|(CODE&65535),0x24840000|(heap&65535))
    for addr in (0x451cb4,0x4e16c4):put(addr,CODE,heap)
    installed,boot=install_startup(image)
    return installed,dict(labels=labels,carrier=carrier,length=length,heap=heap,boot=boot,
                          sites=len(patches),wrap_sites=len(WORD_BREAKS))
