"""Link the SC1 PSS subtitle blitter to the SC2A US movie player."""
import re
import struct

from sc2_disc import ROOT, sha
import sc2_boot as boot
from sc2_wide import CARRIER, CODE, MAP
from scda_hybrid_renderer import REG, encode, jump

BASE_ELF = '74f8a80aa8c38f6fe5b52ca9372e7408ffa1f630a0e57fcca6197e693f43eee4'
OLD_BYTES = 0x3080
PLAYER_CODE = CODE + OLD_BYTES
TRACK_RECORD = struct.Struct('<32s6I')
NATIVE = dict(STRCPY=0x12c470, PSS_ENTRY=0x3a8680, NATIVE_STOP=0x10cef8,
              RESUME=0x3b4100, OPEN=0x117628, SEEK=0x117a30, READ=0x117c70,
              CLOSE=0x1178b8, ALLOCATOR=0x4e4490, ALLOC=0x1010d0,
              FREE=0x101310, INFLATE=0x3e7910)
ARCHIVES = ('SWLM_N.IMG','SW_N.IMG','LOADER_N.IMG')
DRAW_SOURCE = ROOT.parent / 'sc1-splinter-cell/tools/sc1_movie_player.S'
LAUNCHER_BASE = 0x1fff80
LAUNCHER_HEAP = 0x2ecb80
LAUNCHER_ELF = 'e7cc732aba7f96d5bbf37c1b940c46d7a0f01f40b0582251f5f972b55f315571'


def assemble(src, start, constants, data_label):
    blit=DRAW_SOURCE.read_text(encoding='utf8').split('draw_sub:',1)[1].split('# The original destructor',1)[0]
    src+='\ndraw_sub:'+blit
    labels={}
    ops=[]
    for raw in src.splitlines():
        line=raw.split('#',1)[0].strip()
        if not line:
            continue
        if line.endswith(':'):
            labels[line[:-1]]=start+4*len(ops)
            continue
        op,*args=re.split(r'[\s,()]+',line.rstrip(')'))
        if op in ('la','li32'):
            ops.extend([('upper',*args),('lower',*args)])
        else:
            ops.append((op,*args))
    labels[data_label]=start+4*len(ops)
    const=dict(constants,**labels)

    def value(s):
        return const[s] if s in const else int(s,0)

    def word(pc, op, args):
        if op in ('upper','lower'):
            dst,n=args[0],value(args[1])
            if op=='upper':
                return encode('lui',(dst,n>>16),pc,labels)
            return encode('ori',(dst,dst,n&0xffff),pc,labels)
        if op in ('lw','sw','lbu','lhu','lq','sq','sd','ld'):
            args=[args[0],args[2],value(args[1])]
        elif op in ('addiu','sll','srl','andi','ori','lui','sltiu'):
            args=[*args[:-1],value(args[-1])]
        elif op=='move':
            op,args='addu',[*args,'zero']
        elif op=='li':
            op,args='addiu',[args[0],'zero',value(args[1])]
        elif op=='b':
            op,args='beq',['zero','zero',args[0]]
        elif op=='bltz':
            return 1<<26 | REG[args[0]]<<21 | ((labels[args[1]]-pc-4)//4&65535)
        elif op=='mult':
            rd,rs,rt=map(REG.__getitem__,args)
            return rs<<21 | rt<<16 | rd<<11 | 0x18
        elif op in ('jal','j'):
            args=[value(args[0])]
        return encode(op,args,pc,labels)

    code=b''.join(struct.pack('<I',word(start+4*i,op,args)) for i,(op,*args) in enumerate(ops))
    return labels,code


def program(tracks):
    if not 1<=len(tracks)<=16:
        raise ValueError('Invalid subtitle track count')
    src=(ROOT/'tools/sc2_movie_loader.S').read_text(encoding='utf8')
    labels,body=assemble(src,PLAYER_CODE,dict(NATIVE,TRACK_COUNT=len(tracks)),'directory')
    code=bytearray(body)
    tail=bytearray()
    paths={}
    for owner in ARCHIVES:
        paths[owner]=labels['directory']+len(tracks)*TRACK_RECORD.size+len(tail)
        tail.extend(f'cdrom0:\\{owner};1\0'.encode('ascii'))
    for name,info in tracks.items():
        filename=(name+'.PSS').encode('ascii')
        if len(filename)>=32 or info['stored']%64 or info['offset']%64:
            raise ValueError(f'Invalid PSS track record: {name}')
        code.extend(TRACK_RECORD.pack(filename,info['offset'],info['stored'],info['raw'],
                                      info['width'],info['height'],paths[info['archive']]))
    return labels,bytes(code+tail)


def install(elf, tracks):
    if sha(elf)!=BASE_ELF:
        raise ValueError('Expected the hardware-accepted v007 ELF')
    labels,movie=program(tracks)
    size=(OLD_BYTES+len(movie)+127)&~127
    carrier=CARRIER-MAP
    if size>40960 or any(elf[carrier+OLD_BYTES:carrier+size]):
        raise ValueError('The player would exceed the existing zero carrier')
    result=bytearray(elf)
    result[carrier+OLD_BYTES:carrier+size]=movie.ljust(size-OLD_BYTES,b'\0')
    # Feed the combined program through the v004–v007 primary-segment loader.
    result[carrier+boot.INSTALL_AT:carrier+0x1000]=bytes(0x1000-boot.INSTALL_AT)
    clear=boot.assemble([*boot.immediate('t4',CARRIER),*boot.immediate('t5',CARRIER+size),'clear',
                       ('sw','zero','t4',0),('addiu','t4','t4',4),('bne','t4','t5','clear'),('nop',),
                       ('j',boot.ENTRY),('nop',)],CODE)
    result[carrier:carrier+len(clear)]=clear
    struct.pack_into('<I',result,24,CODE)
    struct.pack_into('<8I',result,84,1,carrier,CODE,CODE,size,size,7,128)

    def patch(addr, old, new):
        if struct.unpack_from('<I',elf,addr-MAP)[0]!=old:
            raise ValueError(f'Unexpected original word at {addr:#x}')
        struct.pack_into('<I',result,addr-MAP,new)

    patch(boot.CALL_SITE,jump(3,CARRIER+boot.INSTALL_AT),jump(3,boot.GAME_INIT))
    patch(0x3b528c,0x344501c0,0x344501e0)
    for site,native,hook in ((0x3b559c,'STRCPY','open_sub'),(0x3b441c,'PSS_ENTRY','open_stream'),
                             (0x3b51bc,'RESUME','draw_sub'),(0x3b53b0,'NATIVE_STOP','close_sub')):
        patch(site,jump(3,NATIVE[native]),jump(3,labels[hook]))
    old,new=CODE+OLD_BYTES,CODE+size
    for high,low in ((0x1001d0,0x1001d8),(0x19aff4,0x19b000)):
        patch(high,0x3c040000|((old+0x8000)>>16),0x3c040000|((new+0x8000)>>16))
        patch(low,0x24840000|(old&65535),0x24840000|(new&65535))
    for addr in (0x451cb4,0x4e16c4):
        patch(addr,old,new)
    installed,info=boot.install(result)
    return installed,labels,movie,info


def install_intro(elf, track):
    if sha(elf)!=LAUNCHER_ELF:
        raise ValueError('Expected the hardware-accepted v007 launcher')
    src=(ROOT/'tools/sc2_movie_intro.S').read_text(encoding='utf8')
    labels,code=assemble(src,LAUNCHER_HEAP,dict(STRCPY=0x217f20,RESUME=0x284950,
                                              TRACK_SIZE=len(track)),'intro_track')
    start=(len(elf)+15)&~15
    data=code+track+b'intro\0'
    segment=data.ljust((len(data)+15)&~15,b'\0')
    end=(LAUNCHER_HEAP+len(segment)+127)&~127
    if start+len(segment)>len(elf)+4096:
        raise ValueError(f'Intro program exceeds the two-sector budget: {len(segment)} bytes')
    result=bytearray(elf.ljust(start,b'\0')+segment)
    if struct.unpack_from('<8I',elf,84)!=(1,628608,LAUNCHER_HEAP,LAUNCHER_HEAP,0,0,6,16):
        raise ValueError('Unknown launcher second load header')
    struct.pack_into('<8I',result,84,1,start,LAUNCHER_HEAP,LAUNCHER_HEAP,len(segment),len(segment),7,16)
    sh=struct.unpack_from('<I',elf,32)[0]+5*40
    struct.pack_into('<4I',result,sh+8,7,LAUNCHER_HEAP,start,len(segment))

    def patch(addr,old,new):
        if struct.unpack_from('<I',elf,addr-LAUNCHER_BASE)[0]!=old:
            raise ValueError(f'Unexpected launcher word at {addr:#x}')
        struct.pack_into('<I',result,addr-LAUNCHER_BASE,new)

    patch(0x283f44,0x344401c0,0x344401e0)
    patch(0x283c0c,jump(3,0x217f20),jump(3,labels['open_sub']))
    patch(0x28417c,jump(3,0x284950),jump(3,labels['draw_sub']))
    patch(0x2001d0,0x3c04002f,0x3c040000|((end+0x8000)>>16))
    patch(0x2001d8,0x2484cb80,0x24840000|(end&65535))
    patch(0x286174,LAUNCHER_HEAP,end)
    return bytes(result),labels,segment,dict(segment_bytes=len(segment),heap=end)
