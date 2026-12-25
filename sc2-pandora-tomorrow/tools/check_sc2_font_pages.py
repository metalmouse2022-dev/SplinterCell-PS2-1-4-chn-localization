"""Replay the page loader, draw lookup, and the native texture getters offline."""
import struct
import zlib

from sc2_font_pages import (
    BANKS, COORDS, DRAW_SITE, FONTS, GLYPHS, PAGE_BYTES, PIXELS, STORAGE, VIEW_TAIL,
)
from check_sc2_wide import STACK, startup_checks


def verify(elf, old_elf, common, old_common, boot, late=False, src_offset=16):
    cpu = startup_checks(elf, boot)
    allocation=PIXELS if late else STORAGE
    owner_width=512 if late else 256
    texture, mip, interface = 0x910004, 0x911004, 0x912008
    orig, data, rect, gp = 0x920000, 0xa00000, 0x915000, 0x4e92f0
    keys = set()
    for bank, name in enumerate(BANKS):
        start = FONTS[name][3] - PAGE_BYTES
        header = common[start:start+PAGE_BYTES]
        old = zlib.decompress(old_common[start+16:start+16+struct.unpack_from('<I',old_common,start+4)[0]])
        for mode in ('bad-size','no-memory','short','zerror','ok'):
            cpu.mem[orig:orig+PAGE_BYTES] = header
            if mode=='bad-size':
                cpu.put(orig+12,allocation+1)
            cpu.put(mip+16,orig)
            for field in (20,24):
                cpu.put(mip+field,PAGE_BYTES)
            for field in (4,8):
                cpu.put(mip+field,256)
            cpu.put(mip+12,0x0808,2)
            cpu.put(texture+0xb0,mip)
            for field in (0x58,0x5c,0x60,0x64):
                cpu.put(texture+field,256)
            cpu.put(texture+0xc0,interface)
            cpu.put(texture,0x4b45a0)
            cpu.put(interface,0x4b44e0)
            cpu.put(interface+8,((0xac0+bank)<<8)+0xe0,8)
            cpu.put(interface+0x10,texture)
            cpu.put(texture+0x6c,0x930000+bank*0x1000)
            cpu.put(gp-0x694c,0)
            freed=[]
            def allocate():
                desc = cpu.r[4]
                ptr, num, cap = (cpu.get(desc+k) for k in (0,4,8))
                if cap:
                    assert (ptr,num,cap)==(0,allocation,allocation)
                    cpu.put(desc,0 if mode=='no-memory' else data)
                else:
                    assert num==0
                    freed.append(ptr)
                    cpu.put(desc,0)
            def inflate():
                dst, length, src, n = cpu.r[4:8]
                assert (dst,src,n)==(data,orig+src_offset,cpu.get(orig+4))
                assert cpu.get(length,8)==allocation
                if mode=='zerror':
                    cpu.r[2]=0xfffffffd
                    return
                pixels=zlib.decompress(cpu.mem[src:src+n])
                assert len(pixels)==allocation
                cpu.mem[dst:dst+len(pixels)]=pixels
                cpu.put(length,len(pixels)-(mode=='short'),8)
                cpu.r[2]=0
            cpu.calls={0x15da30:allocate,0x3e7910:inflate}
            cpu.regs(s1=mip,s7=texture,sp=STACK,gp=gp,ra=0x120000)
            cpu.run(0x26e10c,{0x26e148})
            assert (cpu.r[29],cpu.r[31])==(STACK,0x120000)
            if mode!='ok':
                assert cpu.get(mip+16)==orig and cpu.get(mip+20)==cpu.get(mip+24)==PAGE_BYTES
                assert freed==([data] if mode in ('short','zerror') else [])
        assert freed==[orig] and cpu.get(mip+16)==data and cpu.get(mip+24)==allocation
        assert (cpu.get(mip+4),cpu.get(mip+8),cpu.get(mip+20))==(owner_width,owner_width,allocation if late else PAGE_BYTES)
        assert all(cpu.mem[data+y*256:data+(y+1)*256]==old[y*512:y*512+256] for y in range(256))
        cpu.calls={}
        def leaf(obj, slot, expected_pc):
            method=cpu.get(cpu.get(obj)+slot)
            assert method==expected_pc
            cpu.regs(a0=obj,ra=0x120000)
            cpu.run(method,{0x120000})
            return cpu.r[2]
        if late:
            # Original Latin glyphs and button prompts also use the safe first page.
            cpu.put(rect,10);cpu.put(rect+4,20)
            cpu.regs(s0=rect,a1=texture,sp=STACK)
            cpu.run(DRAW_SITE,{DRAW_SITE+8},max_steps=1024)
            view=cpu.r[5]
            assert view!=texture and cpu.r[4:7]==[10,view,20]
            assert cpu.get(cpu.get(view+0xb0)+16)==data
            assert leaf(leaf(view,0x80,0x190dd0),8,0x26ca50)==((0xac0+bank)<<8)+0xf0
            assert [cpu.get(view+p) for p in (0x58,0x5c,0x60,0x64)]==[256]*4
        for i in range(GLYPHS//2):
            index=bank*(GLYPHS//2)+i
            sx,sy=struct.unpack_from('<HH',old_elf,COORDS+index*4)
            sy &= 0x7fff
            gx,gy=struct.unpack_from('<HH',elf,COORDS+index*4)
            cpu.put(rect,gx)
            cpu.put(rect+4,gy&0x7fff)
            cpu.regs(s0=rect,a1=texture,t0=123,t1=456,t2=789,t3=421,sp=STACK,ra=0x120000)
            cpu.run(DRAW_SITE,{DRAW_SITE+8},max_steps=1024)
            x,view,y=cpu.r[4:7]
            assert cpu.r[8:12]==[123,456,789,421] and cpu.r[29:]==[STACK,0,0x120000]
            assert x+12<=256 and y+12<=256 and view!=texture
            render=leaf(view,0x80,0x190dd0)
            assert leaf(render,0x18,0x26eb90)==render and leaf(render,0x44,0x26c8c0)==view
            assert leaf(render,0x20,0x26c9f0)==leaf(render,0x24,0x26c9e0)==256
            key=leaf(render,8,0x26ca50)
            assert key==((0xac0+bank)<<8)+0xf0+gx//256
            keys.add(key)
            page=cpu.get(view+0xb0)
            assert cpu.get(view+0x9c)==view and cpu.get(view+0x6c)==cpu.get(texture+0x6c)
            assert cpu.get(page+20)==cpu.get(page+24)==PAGE_BYTES
            src=cpu.get(page+16)
            assert src==data+(gx//256)*PAGE_BYTES
            for dy in range(12):
                assert cpu.mem[src+(y+dy)*256+x:src+(y+dy)*256+x+12]==old[(sy+dy)*512+sx:(sy+dy)*512+sx+12]
        for x,cap in ((38,PAGE_BYTES),(296,PAGE_BYTES),(1025,allocation)):
            cpu.put(rect,x);cpu.put(rect+4,19);cpu.put(mip+24,cap)
            cpu.regs(s0=rect,a1=texture,sp=STACK)
            cpu.run(DRAW_SITE,{DRAW_SITE+8})
            assert cpu.r[4:7]==[x,texture,19]
        if late:
            cpu.put(mip+24,PIXELS);cpu.put(data+PIXELS-VIEW_TAIL,0)
            cpu.put(rect,38)
            cpu.regs(s0=rect,a1=texture,sp=STACK)
            cpu.run(DRAW_SITE,{DRAW_SITE+8})
            assert cpu.r[4:7]==[38,texture,19]
    assert len(keys)==6
