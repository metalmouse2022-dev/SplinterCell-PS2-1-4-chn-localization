"""Exercise the assembled text hooks against small EE memory fixtures, without PCSX2."""
import json
import struct
import zlib

import pycdlib

from sc2_disc import ROOT,FONT,catalog,stock_disc,unpack
from sc2_fixed_font import FONTS,PALETTES
from sc2_gamefont import lin_decode
from sc2_wide import CODE,MAP,CARRIER,BANKS,WORD_BREAKS,REG,Wide,build_elf,font_banks,make_encoding
from scda_startup_text import draw_han
from sc2_boot import ENTRY, CALL_SITE, GAME_INIT, FLUSH_CACHE, SAVED


class HookFixture:
    """Only instructions used in the inserted basic blocks and their transfer slots."""
    def __init__(self,elf,primary_only=False):
        self.mem=bytearray(32<<20)
        self.r=[0]*32
        self.calls={}
        self.lo=0
        self.fp_condition=False
        for header in ((52,) if primary_only else (52,84)):
            kind,off,va,_,size,_,_,_=struct.unpack_from('<8I',elf,header)
            assert kind==1 and va+size<=len(self.mem)
            self.mem[va:va+size]=elf[off:off+size]

    def get(self,p,n=4):
        if p<0 or p+n>len(self.mem) or p%n:
            raise AssertionError(f'Invalid {n}-byte fixture read at {p:#x}')
        return int.from_bytes(self.mem[p:p+n],'little')

    def put(self,p,v,n=4):
        if p<0 or p+n>len(self.mem) or p%n:
            raise AssertionError(f'Invalid {n}-byte fixture write at {p:#x}')
        self.mem[p:p+n]=(v&((1<<(8*n))-1)).to_bytes(n,'little')

    def regs(self,**values):
        self.r[:]=[0]*32
        for name,v in values.items():
            self.r[REG[name]]=v

    def op(self,p):
        w=self.get(p);r=self.r;op=w>>26
        rs=(w>>21)&31;rt=(w>>16)&31;rd=(w>>11)&31;sa=(w>>6)&31;f=w&63
        a,b=r[rs],r[rt];u=w&65535;s=(u^32768)-32768
        if not op:
            if f==0:v=b<<sa
            elif f==2:v=b>>sa
            elif f==8:return a
            elif f==15:return None  # SYNC; cache ordering is checked separately.
            elif f==26:
                assert b>0
                self.lo=a//b
                return None
            elif f==16:v=self.lo
            elif f in (33,45):v=a+b
            elif f==35:v=a-b
            elif f==43:v=int(a<b)
            elif f==37:v=a|b
            else:raise AssertionError(f'Unsupported R instruction {w:08x} at {p:x}')
            if rd:r[rd]=v&0xffffffff
        elif op in (2,3):
            if op==3:r[31]=p+8
            return ((p+4)&0xf0000000)|((w&0x3ffffff)<<2)
        elif op in (4,5):
            take=(a==b) if op==4 else (a!=b)
            return p+4+s*4 if take else p+8
        elif op==17 and rs==8 and rt in (0,1):
            take=self.fp_condition if rt else not self.fp_condition
            return p+4+s*4 if take else p+8
        elif op in (9,11,12,13,15,25,32,35,36,37,55):
            if op in (9,25):v=a+s
            elif op==11:v=int(a<(s&0xffffffff))
            elif op==12:v=a&u
            elif op==13:v=a|u
            elif op==15:v=u<<16
            else:
                v=self.get(a+s,{32:1,35:4,36:1,37:2,55:8}[op])
                if op==32:v=(v^128)-128
            if rt:r[rt]=v&0xffffffff
        elif op in (40,43,63):
            self.put(a+s,b,{40:1,43:4,63:8}[op])
        else:raise AssertionError(f'Unsupported instruction {w:08x} at {p:x}')
        return None

    def run(self,p,stops,max_steps=500):
        for _ in range(max_steps):
            if p in stops:return p
            if p in self.calls:
                self.calls[p]()
                p=self.r[31]
                continue
            jump=self.op(p)
            if jump is not None:
                assert self.op(p+4) is None, f'Branch in delay slot at {p+4:x}'
                p=jump
            else:p+=4
        raise AssertionError('Hook failed to return')


SITES=((0x224da8,'s1','fp','s2'),(0x226a98,'s5','fp','s3'),(0x2270d0,'s3','s2','s1'),
       (0x227a40,'s1','s4','s2'),(0x333c80,'s1','s4','s2'),(0x3342c0,'s1','s4','s2'))
SOURCE,STACK,FONT_OBJ,PAGES,RECTS=0x9c0000,0x9d0000,0x990000,0x990100,0x991000


def decode_checks(cpu,wide,coords):
    r=cpu.r
    cpu.put(FONT_OBJ+0x2c,22);cpu.put(FONT_OBJ+0x30,PAGES);cpu.put(FONT_OBJ+0x34,12)
    for i in range(12):
        cpu.put(PAGES+i*16+4,RECTS+i*0x200);cpu.put(PAGES+i*16+8,22)
    for i,c in enumerate(wide.chars):
        pair=wide.by_char[c]
        x,y=struct.unpack_from('<HH',coords,i*4)
        bank=y>>15;y&=0x7fff
        site,font,src,index=SITES[i%len(SITES)]
        cpu.mem[SOURCE:SOURCE+5]=b'A'+pair+b'B\0'
        cpu.regs(**{font:FONT_OBJ,src:SOURCE,index:1,'v1':pair[0],'a0':FONT_OBJ+0x30,'sp':STACK})
        cpu.put(STACK+0xb0,SOURCE+1)
        cpu.run(site,{site+8})
        assert r[REG[index]]==2 and r[REG['v1']]==162+22*bank and cpu.lo==7+bank
        assert cpu.get(STACK+0xb0)==SOURCE+1+(site==0x226a98)
        assert tuple(cpu.get(RECTS+(7+bank)*0x200+8*16+k*4) for k in range(4))==(x,y,12,12)
    pair=wide.by_char[wide.chars[0]]
    # Check legacy fallback at every entry, including a truncated/invalid pair
    # and an unready native page array. Preserve the engine's prior remap result.
    for site,font,src,index in SITES:
        for data,pages,step in ((b'A\0',12,22),(b'\xda\0',12,22),(pair[:1]+b'\0',12,22),
                                (pair[:1]+b'\xfd',12,22),(pair,7,22),(pair,12,64)):
            cpu.put(FONT_OBJ+0x34,pages);cpu.put(FONT_OBJ+0x2c,step)
            cpu.mem[SOURCE:SOURCE+len(data)]=data
            cpu.regs(**{font:FONT_OBJ,src:SOURCE,index:0,'v1':0x41,'a0':FONT_OBJ+0x30,'sp':STACK})
            cpu.put(STACK+0xb0,SOURCE)
            cpu.run(site,{site+8})
            assert r[REG[index]]==0 and r[REG['v1']]==0x41 and cpu.lo==0x41//step
    cpu.put(FONT_OBJ+0x34,12);cpu.put(FONT_OBJ+0x2c,22)
    # Native draw examines '&X' as two passes. The first pass draws X and
    # records its width. Its second pass draws '_' and consumes the whole X.
    for char in (wide.chars[0],wide.chars[-1]):
        bank=struct.unpack_from('<H',coords,4*wide.chars.index(char)+2)[0]>>15
        slot=162+22*bank;pair=wide.by_char[char]
        for data,at,peek,under,a0,want,after in (
                (pair+b'X',0,0,0,pair[0],slot,1),
                (b'&'+pair,0,1,0,pair[0],slot,0),
                (b'&'+pair,1,0,1,95,95,2),
                (b'&&A',0,0,0,38,38,0),(b'\xda\0',0,0,0,0xda,0xda,0)):
            cpu.mem[SOURCE:SOURCE+len(data)+1]=data+b'\0'
            cpu.regs(s4=FONT_OBJ,sp=STACK,s6=under,a0=a0)
            cpu.put(STACK+0xdc,SOURCE);cpu.put(STACK+0xc0,at);cpu.put(STACK+0xb0,peek)
            cpu.run(0x2282c8,{0x2282d0})
            assert r[4]==want and cpu.get(STACK+0xc0)==after and r[2]==12 and r[7]==22
    text='AB'+wide.chars[0]+wide.chars[-1]+'CD ÚE'
    data=wide.encode(text)
    cpu.mem[SOURCE:SOURCE+len(data)+1]=data+b'\0'
    for site,base,index,ch,taken in WORD_BREAKS:
        for i in range(len(text)+1):
            length=len(wide.encode(text[:i]));byte=cpu.mem[SOURCE+length]
            cpu.regs(**{base:SOURCE,index:length,ch:byte,'sp':STACK})
            # Set the pre-existing ASCII comparison/flag inputs.
            r[REG['v1' if ch=='a0' else 'v0']]=32
            r[REG['t0'] if site==0x227b08 else REG['a2']]=1
            point=(byte==32 or (i>0 and text[i-1] in wide.by_char) or (i<len(text) and text[i] in wide.by_char))
            assert cpu.run(site,{taken,site+8})==(taken if point else site+8)
            assert r[REG[index]]==length


def wrap_checks(cpu,wide):
    """Run each native accepted/overflow branch through its saved substring length.

    The FPU width comparison is supplied as a fixture input. The byte steps,
    delimiter tests, saved lengths and delay slots run from the real game ELF.
    """
    paths=((0x2270d0,'s3','s2','s1',0x2271b8,0x227258,0x227278,'s5'),
           (0x227a40,'s1','s4','s2',0x227ae0,0x227b98,0x227bc8,0xc0),
           (0x333c80,'s1','s4','s2',0x333d38,0x333dd8,0x333df8,0xc0),
           (0x3342c0,'s1','s4','s2',0x334368,0x334408,0x334428,0xb0))
    for site,font,src,cur,compare,accepted,overflow,saved in paths:
        for text in ('ABCD EF',' A'+wide.chars[0]+'BCD',wide.chars[0]+wide.chars[-1]+'Z'):
            data=wide.encode(text)
            cpu.mem[SOURCE:SOURCE+len(data)+1]=data+b'\0'
            for fit_chars in range(len(text)+1):
                byte=best=0
                had_break=False
                cpu.mem[STACK:STACK+0x110]=bytes(0x110)
                cpu.regs(**{font:FONT_OBJ,src:SOURCE,'sp':STACK})
                for index,c in enumerate(text):
                    cpu.r[REG['v1']]=data[byte]
                    cpu.run(site,{site+8})
                    cpu.fp_condition=index<fit_chars
                    result=cpu.run(compare,{accepted,overflow})
                    if index==fit_chars:
                        assert result==overflow
                        break
                    assert result==accepted
                    byte+=len(wide.encode(c))
                    assert cpu.r[REG[cur]]==byte
                    nxt=text[index+1:index+2]
                    boundary=(c in wide.by_char or nxt in wide.by_char or nxt in ('',' '))
                    if boundary or not had_break:
                        best=byte
                    had_break |= boundary
                observed=cpu.r[REG[saved]] if isinstance(saved,str) else cpu.get(STACK+saved)
                assert observed==best,(hex(site),text,fit_chars,observed,best)


def expansion_checks(cpu,common,wide,coords,images):
    mip,texture,gp,orig,out=0x990000,0x997000,0x9b0000,0xa00000,0xb00000
    masks=draw_han(FONT,wide.chars)
    for bank,(name,meta) in enumerate(zip(BANKS,images)):
        end=FONTS[name][3];stock=common[end-65536:end]
        packed=meta['packed'];height=meta['height'];size=height*512
        def one(mode,convert):
            freed=[]
            def memory():
                desc,element=cpu.r[4],cpu.r[5]
                assert element==1 and desc==STACK-0x30
                old,num,cap=(cpu.get(desc+k) for k in (0,4,8))
                if cap:
                    assert old==0 and cap==size and num==size
                    cpu.put(desc,0 if mode=='no-memory' else out)
                else:
                    assert num==0
                    freed.append(old);cpu.put(desc,0)
            def inflate():
                dest,length,src,slen=cpu.r[4:8]
                assert dest==out and length==STACK-0x30+16 and cpu.get(length,8)==size
                assert src==orig+16 and slen==cpu.get(orig+4)
                if mode=='zerror':
                    cpu.r[2]=0xfffffffd;return
                raw=zlib.decompress(bytes(cpu.mem[src:src+slen]))
                cpu.mem[out:out+size]=raw;cpu.put(length,len(raw)-(mode=='short'),8);cpu.r[2]=0
            cpu.calls={0x15da30:memory,0x3e7910:inflate}
            cpu.mem[orig:orig+65536]=packed
            if mode=='stock':cpu.mem[orig:orig+65536]=stock
            if mode=='bad-length':cpu.put(orig+12,65536)
            for p,v in ((mip+4,256),(mip+8,256),(mip+16,orig),(mip+20,65536),(mip+24,65536),
                        (texture+0x58,256),(texture+0x5c,256),(gp-0x694c,convert)):
                cpu.put(p,v)
            cpu.regs(s1=mip,s7=texture,gp=gp,sp=STACK,ra=0x123456)
            dest=cpu.run(0x26e10c,{0x26e148,0x26e118})
            assert dest==(0x26e118 if convert else 0x26e148) and cpu.r[29]==STACK and cpu.r[31]==0x123456
            if mode!='good':
                assert cpu.get(mip+16)==orig and cpu.get(mip+4)==256
                assert freed==([out] if mode in ('zerror','short') else [])
                return
            assert freed==[orig] and (cpu.get(mip+16),cpu.get(mip+20),cpu.get(mip+24))==(out,size,size)
            assert (cpu.get(mip+4),cpu.get(mip+8),cpu.get(mip+12,1),cpu.get(mip+13,1))==(512,height,9,height.bit_length()-1)
            assert [cpu.get(texture+p) for p in (0x58,0x5c,0x60,0x64)]==[512,height,512,height]
            assert all(cpu.mem[out+y*512:out+y*512+256]==stock[y*256:(y+1)*256] for y in range(256))
            for i,char in enumerate(wide.chars):
                x,y=struct.unpack_from('<HH',coords,i*4)
                if y>>15!=bank:continue
                y&=0x7fff
                for dy,row in enumerate(masks[char][:12]):
                    q=out+(y+dy)*512+x
                    assert cpu.mem[q:q+12]==bytes(PALETTES[name][1] if v else 0 for v in row)
        for mode in ('stock','bad-length','no-memory','zerror','short','good'):one(mode,mode=='good')


def startup_checks(elf,boot):
    # The paused v003 VM had only the primary segment's copy at startup.
    # Exercise this same condition, with no help from another ELF header.
    assert struct.unpack_from('<I',elf,24)[0]==ENTRY
    assert struct.unpack_from('<II',elf,84+16)==(0,0)
    cpu=HookFixture(elf,primary_only=True)
    n=boot['copy_bytes'];source=boot['source'];dest=boot['destination']
    expected=bytes(cpu.mem[source:source+n])
    assert any(expected) and not any(cpu.mem[dest:dest+n])
    assert cpu.get(0x100178)>>26==4 and cpu.get(0x1001e0)==0x2403003d
    for edge in (dest-4,dest+n,source-4,source+n):
        cpu.put(edge,0x01234567)
    cpu.regs(sp=STACK,s0=0x12345678,gp=0x4e92f0,
             **{k:0x123400+i for i,k in enumerate(SAVED)})
    before=cpu.r.copy()
    flushed=[]
    def flush():
        flushed.append(cpu.r[REG['a0']])
        assert cpu.mem[dest:dest+n]==expected and cpu.mem[source:source+n]==expected
        cpu.r[REG['v0']]=0x87654321
        cpu.r[REG['v1']]=100
    cpu.calls[FLUSH_CACHE]=flush
    cpu.run(CALL_SITE,{GAME_INIT},max_steps=n*2+128)
    before[REG['ra']]=CALL_SITE+8
    assert cpu.r==before and flushed==[0,2]
    assert cpu.mem[dest:dest+n]==expected and not any(cpu.mem[source:source+n])
    assert all(cpu.get(p)==0x01234567 for p in (dest-4,dest+n,source-4,source+n))
    return cpu


def main():
    stock=(ROOT/'backup/work/SC2A.original.elf').read_bytes()
    with (ROOT/'translation/译文库.jsonl').open(encoding='utf-8') as f:rows=[json.loads(l) for l in f]
    vals=[r['zh'] for r in rows]
    with stock_disc() as d:
        img=d.files['SW_N.IMG']
        def read(p,n):return d.read(img.offset+p,n)
        members=sorted((m for m in catalog(read,img.size).values() if m.path.endswith(('.INT','.DEU','.FRA','.ESP','.ITA'))),key=lambda m:m.offset)
        groups=[]
        for m in members:
            if not groups or m.offset-groups[-1][-1].offset-groups[-1][-1].size>65536:groups.append([])
            groups[-1].append(m)
        used=set()
        for group in groups:
            a=group[0].offset;last=group[-1];data=read(a,last.offset+last.size-a)
            for m in group:used.update(unpack(m,data[m.offset-a:m.offset-a+m.size]))
    wide=Wide(make_encoding(vals),used)
    for s in vals:wide.encode(s)
    # An installation may retain only the full v003 disc. Its two packed
    # texture banks contain the original v002 atlas in their upper-left 256x256.
    baseline=ROOT/'build/SC2_US_zhCN_v002.iso'
    from_full=not baseline.is_file()
    if from_full:baseline=ROOT/'build/SC2_US_zhCN_v003.iso'
    iso=pycdlib.PyCdlib();iso.open(str(baseline))
    try:
        with iso.open_file_from_iso(iso_path='/SW_N.IMG;1') as fp:
            def read(p,n):fp.seek(p);return fp.read(n)
            m=catalog(read,struct.unpack('<I',read(0,4))[0])['COMMON.LIN'];common=lin_decode(read(m.offset,m.size))
    finally:iso.close()
    if from_full:
        restored=bytearray(common)
        for name in BANKS:
            end=FONTS[name][3];start=end-65536
            marker,packed,h,length=struct.unpack_from('<4sIII',common,start)
            assert marker==b'S2CN' and h in (512,1024) and length==512*h and 16+packed<=65536
            pixels=zlib.decompress(common[start+16:start+16+packed])
            assert len(pixels)==length
            restored[start:end]=b''.join(pixels[y*512:y*512+256] for y in range(256))
        common=bytes(restored)
    edited,coords,imgs=font_banks(common,wide)
    for name,meta in zip(BANKS,imgs):
        end=FONTS[name][3];meta['packed']=edited[end-65536:end]
    binary,summary=build_elf(stock,wide,coords)
    cpu=startup_checks(binary,summary['boot'])
    assert summary['heap']>=CODE+summary['length']
    decode_checks(cpu,wide,coords)
    wrap_checks(cpu,wide)
    expansion_checks(cpu,common,wide,coords,imgs)
    # Find every signed DIV using UFont's serialized CharactersPerPage member
    # in the owning ELF. MIPS address fields, not x86 disassembly heuristics.
    found=set()
    for p in range(128,len(stock)-16,4):
        w,=struct.unpack_from('<I',stock,p)
        if w>>26==35 and w&65535==0x2c:
            for d in struct.unpack_from('<4I',stock,p+4):
                if d&0xfc00ffff==26 and (w>>16&31)==(d>>16&31):
                    found.add(p+MAP)
    assert found=={s[0] for s in SITES}|{0x2282c8}
    print(f'{len(rows)} translations, {len(wide.chars)} glyphs, 7 text hooks, 4 word boundaries, 2 atlas banks passed')


if __name__=='__main__':
    main()
