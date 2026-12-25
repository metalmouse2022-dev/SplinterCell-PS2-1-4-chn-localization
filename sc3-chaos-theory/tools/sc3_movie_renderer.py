"""Link the SC4 subtitle renderer against the SC3 US single-player movie ABI."""
import hashlib
import struct
from types import FunctionType

import numpy as np

from build_sc3_pilot import ROOT  # Registers the shared SC4 tools.
import scda_full_movie_renderer as shared
from scda_movie_cue_data import compile_movies, layout
from scda_movie_subtitles import assemble_operations, probe_operations, up
from scda_hybrid_renderer import REG, jump
from verify_scda_movie_hooks import HookTest
from sc3_training_movie import training_patch

MAP = 0xFFF80
CODE = 0x97F500  # Original end of .bss and start of available application RAM.
STATE = CODE + 0x480
DIRECTORY = STATE + 8
OPEN, CLOSE, DRAW = 0x784730, 0x6183D8, 0x6182CC
OPEN_RETURN, CLOSE_RETURN, UPLOAD = OPEN + 8, 0x77EBE0, 0x618FB0
BASE_ELF_SHA = 'a15842d694bd4a3fbc98860ba1cd57be9a0d5041e5da98250808845c30a8f5e9'


def linked(function, **symbols):
    """Bind game-specific addresses in a private namespace, leaving SC4 intact."""
    return FunctionType(function.__code__, dict(function.__globals__, **symbols), function.__name__)


def compile_tracks(movies, fonts):
    return linked(compile_movies, STATE=STATE, DIRECTORY=DIRECTORY, layout=subtitle_layout)(movies, fonts)


def subtitle_layout(text,font,width,height):
    # The 640px news footage bakes a ticker and interview captions into the
    # bottom 50 pixels. Keep both subtitle lines above that strip.
    return layout(text,font,width,height-33 if width==640 else height)


def renderer(x_table):
    probe = linked(probe_operations, STATE=STATE)
    emit = linked(shared.renderer, STATE=STATE, DIRECTORY=DIRECTORY,
                  probe_operations=probe, assemble_operations=lambda operations: operations)
    ops = emit(x_table)
    changes = {
        ('j', 0x787CB8): ('j', OPEN_RETURN),
        ('j', 0x782400): ('j', CLOSE_RETURN),
        ('j', 0x625400): ('j', UPLOAD),
        ('bne', 's2', 't3', 'upload'): ('bne', 's0', 't3', 'upload'),
        ('lw', 't5', 's2', 0xD0): ('lw', 't5', 's0', 0xD0),
    }
    for before, after in changes.items():
        if ops.count(before) != 1:
            raise ValueError(f'Unexpected shared renderer instruction: {before}')
        ops[ops.index(before)] = after
    return linked(assemble_operations, CODE=CODE, STATE=STATE)(ops)


def install(original, payload, x_table):
    if hashlib.sha256(original).hexdigest()!=BASE_ELF_SHA:
        raise ValueError('Unexpected SC3 single-player ELF before subtitle insertion')
    labels, code = renderer(x_table)
    bridge = STATE - 0x40
    site, site_word, bridge_code = training_patch(original, STATE, bridge)
    code = bytearray(code)
    pos = bridge - CODE
    if len(bridge_code)>len(code)-pos or any(code[pos:]):
        raise ValueError('Training guard overlaps the movie renderer')
    code[pos:pos+len(bridge_code)] = bridge_code
    end = up(STATE + len(payload), 4096)
    segment = (bytes(code) + payload).ljust(end - CODE, b'\0')
    image = bytearray(original.ljust(up(len(original), 128), b'\0'))
    second_ph = struct.unpack_from('<I', image, 28)[0] + 32
    if struct.unpack_from('<8I', image, second_ph) != (1, 7730304, 0, CODE, 0, 0, 6, 4):
        raise ValueError('Second load segment is not free')
    struct.pack_into('<8I', image, second_ph, 1, len(image), CODE, CODE, len(segment), len(segment), 7, 128)
    section = struct.unpack_from('<I', image, 32)[0] + 2*40
    if struct.unpack_from('<6I', image, section) != (0,1,3,CODE,7730304,0):
        raise ValueError('Unexpected empty allocatable ELF section')
    struct.pack_into('<6I', image, section, 0,1,7,CODE,len(image),len(segment))
    image.extend(segment)

    def replace(pc, old, new):
        if struct.unpack_from('<I', image, pc-MAP)[0] != old:
            raise ValueError(f'Unexpected instruction or heap pointer at {pc:08x}')
        struct.pack_into('<I', image, pc-MAP, new)

    for high, low, reg in ((0x1001D0,0x1001D8,4),(0x101454,0x10145C,2),
                           (0x1014F0,0x101500,6),(0x101528,0x101534,4)):
        lui = 0x3C000000 | reg<<16
        addiu = 0x24000000 | reg<<21 | reg<<16
        replace(high, lui | ((CODE+0x8000)>>16), lui | ((end+0x8000)>>16))
        replace(low, addiu | (CODE & 65535), addiu | (end & 65535))
    replace(0x7C8244, CODE, end)  # PS2SDK libkernl3000 heap base.
    replace(OPEN, 0xDFBF0030, jump(2, labels['movie_opened']))
    replace(CLOSE, jump(3,CLOSE_RETURN), jump(3,labels['close_movie']))
    replace(DRAW, jump(3,UPLOAD), jump(3,labels['draw_movie']))
    struct.pack_into('<I', image, site-MAP, site_word)  # Source checked by training_patch.
    return bytes(image), labels, bytes(code), end


def verify(movies, fonts, labels, code, payload):
    cpu = HookTest.__new__(HookTest)
    linked(HookTest.__init__, STATE=STATE)(cpu, code, payload)
    run = linked(HookTest.run, CODE=CODE, STATE=STATE)
    player, frame_ptr, addr = 0x600000, 0x600200, 0x1000000
    cpu.set(s0=player,s2=0x345678)
    stack = cpu.reg[REG['sp']]
    cpu.store(stack+0x30,0x721100,8)

    def opened(path, track=0, success=1):
        name=path.encode('ascii')+b'\0'
        cpu.memory[stack+64:stack+64+len(name)]=name
        cpu.set(v0=success)
        cpu.store(player+0xc0,track,4)
        run(cpu,labels['movie_opened'],OPEN_RETURN)
        return cpu.load(STATE,4)

    first_name = next(iter(movies))
    for args in [('back_menu',),('movieteaser_int',),(first_name+'_extended',),(first_name,1),(first_name,0,0)]:
        if opened(*args):
            raise ValueError(f'False English subtitle dispatch: {args}')
    protected = [REG[k] for k in ('a0','a1','a2','a3','t0','t1','s0','s1','s2','s3','s4','s5','s6','s7','sp','ra')]
    for index,(name,(meta,cues)) in enumerate(sorted(movies.items())):
        record = DIRECTORY+index*shared.RECORD_BYTES
        if opened('DataPSX2\\Videos/'+name.upper()+'.INT')!=player or cpu.load(STATE+4,4)!=record or opened(name)!=player:
            raise ValueError('English movie dispatch failed for '+name)
        run(cpu, STATE-0x40, 0x59BAE8)  # English training placeholder suppressed.
        _,ev,w,h,_,_ = struct.unpack_from('<6I',cpu.memory,record)
        if (w,h)!=(meta['width'],meta['height']):
            raise ValueError('Incorrect dimensions for '+name)
        for idx,cue in enumerate(cues):
            start,stop,first,last=struct.unpack_from('<4I',cpu.memory,ev+16*idx)
            _, positions=subtitle_layout(cue['zh'],fonts[w],w,h)
            expected=np.zeros((h,w),dtype=np.uint8)
            actual=np.zeros_like(expected)
            for x,y,_,pixels in positions:
                area=expected[y:y+pixels.shape[0],x:x+pixels.shape[1]]
                np.copyto(area,pixels,where=pixels!=0)
            for slot in range(first,last,8):
                x,y,g=struct.unpack_from('<HHI',cpu.memory,slot)
                words=np.frombuffer(cpu.memory,'<u4',cpu.load(g,4)//4,g+4)
                raster=((words[:,None]>>(2*np.arange(16,dtype=np.uint32)))&3).reshape(-1,32)
                yy,xx=np.nonzero(raster)
                actual[y+yy,x+xx]=raster[yy,xx]
            if not np.array_equal(actual,expected):
                raise ValueError(f'Glyph pixels differ at {name}/{idx}')
            if idx!=0:
                continue
            def draw(frame,width=w,buffer=addr):
                cpu.set(a0=0x130040,a1=17,a2=19,a3=width,t0=h,t1=buffer)
                cpu.store(frame_ptr,frame,4)
                before=[cpu.reg[k] for k in protected]
                run(cpu,labels['draw_movie'],UPLOAD)
                if before!=[cpu.reg[k] for k in protected]:
                    raise ValueError('Register corruption in '+name)
            length=w*h*4
            cpu.memory[addr:addr+length]=bytes(length)
            draw(start-1)
            draw(start,w-16)
            draw(start,buffer=addr+1)
            draw(cpu.load(ev+16*(len(cues)-1)+4,4))
            if any(cpu.memory[addr:addr+length]):
                raise ValueError('Invalid render outside selected frame in '+name)
            draw(start,buffer=addr|0x20000000)
            rgba=np.frombuffer(cpu.memory,'<u4',w*h,addr).reshape(h//16,w//16,16,16)
            untiled=rgba.transpose(0,2,1,3).reshape(h,w)
            colors=np.array([0,0x80000000,0x80ffffff],dtype=np.uint32)
            if not np.array_equal(untiled,colors[expected]):
                raise ValueError('MIPS subtitle drawing differs from reference in '+name)
        cpu.set(a0=player)
        run(cpu,labels['close_movie'],CLOSE_RETURN)
        if cpu.load(STATE,4):
            raise ValueError('Stale movie player pointer')
        run(cpu, STATE-0x40, 0x59BADC)  # Unregistered clips retain the native path.
