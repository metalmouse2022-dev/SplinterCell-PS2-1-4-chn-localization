"""Append shared Chinese pages to the North American COMMON.LIN Engine fonts."""
import hashlib
import struct
from dataclasses import dataclass

import sc1_disc  # Resolves the shared SC2 Unreal compact-integer/package reader.
from sc1_font import COMMON_SHA, FONTS, masks_for, token_glyph
from sc2_gamefont import compact, integer, engine


BASE = 0x39e62
ENGINE_DIRECTORY = 0x169
ORIGINAL_ENGINE_SIZE = 0x133089
ORIGINAL_DIR = 0x26a1a610
ORIGINAL_UMD = 0x26a53738
TEXTURE = 3475
FONT_IDS = (1378, 2425, 2426, 2427, 2428, 2429, 283)


def export_table(raw):
    # The shared reader takes a cooked Engine header at offset 29.
    records = engine(bytes(29) + raw[BASE:])
    return {i: (n, owner, size, off, a+BASE-29, b+BASE-29)
            for i, (n, owner, size, off, a, b) in records.items()}


def align(value):
    return (value+15) & ~15


@dataclass
class Atlas:
    name: str
    tex: int
    width: int
    height: int
    pixels: bytearray
    rects: list


def make_atlas(stock,name,tex,width,height,entries,masks):
    _,end,ink=FONTS[name]
    old_h=struct.unpack_from('<I',stock,end+4)[0]
    source=stock[end-256*old_h:end]
    cells=[(x,y) for y in range(1,height-12,13) for x in range(1,width-12,13)
           if x>256 or y>old_h]
    if len(cells)<len(entries):
        return None
    pixels = bytearray(width * height)
    for y in range(old_h):
        pixels[y*width:y*width+256] = source[y*256:(y+1)*256]
    records = []
    for (char, code), (x,y) in zip(entries, cells):
        rows = token_glyph(char, 12, ink, masks)
        for dy, row in enumerate(rows):
            p = (y+dy)*width+x
            pixels[p:p+len(row)] = row
        records.append((x,y,len(rows[0]),len(rows)))
    return Atlas(name,tex,width,height,pixels,records)


def atlases_for(stock,mapping,narrow_pages):
    entries=sorted(mapping.items(),key=lambda z:z[1])
    masks=masks_for(mapping)
    if not narrow_pages:
        for width,height in ((256,256),(512,256),(512,512),(1024,512),(1024,1024)):
            atlas=make_atlas(stock,'ETextFont',TEXTURE,width,height,entries,masks)
            if atlas:
                return [atlas]
        raise ValueError('Chinese glyphs exceed the PS2 texture dimensions')
    result=[]
    for i,(name,(_,end,_)) in enumerate(FONTS.items()):
        old_h=struct.unpack_from('<I',stock,end+4)[0]
        # Multiple logical pages may share one texture. Keep each new texture
        # within 128 KiB and end the bank on a complete 256-code page.
        capacity=512 if old_h==128 else 256
        group,entries=entries[:capacity],entries[capacity:]
        for height in (256,512):
            atlas=make_atlas(stock,name,TEXTURE+i,256,height,group,masks)
            if atlas:
                result.append(atlas)
                break
        else:
            raise ValueError('Insufficient narrow font texture capacity')
        if not entries:
            return result
    raise ValueError('Narrow textures support at most 2816 CJK glyphs')


def texture_object(stock, original, virtual, atlas):
    _,end,_ = FONTS[atlas.name]
    width,height,pixels=atlas.width,atlas.height,atlas.pixels
    _,old_h,_,old_bits=struct.unpack_from('<II2B',stock,end)
    _,_,size,off,_,_ = original
    start = end+10-size
    head = bytearray(stock[start:end-256*old_h])
    if (head[-3:] != compact(256*old_h) or struct.unpack_from('<I',head,len(head)-7)[0] != off+size-10
            or stock[end:end+10] != struct.pack('<II2B',256,old_h,8,old_h.bit_length()-1)):
        raise ValueError('Original font texture mip differs')
    pos = head.index(b'\x0b\x01\x08\x08\x01'+bytes([old_bits]))
    ubits, vbits = width.bit_length()-1, height.bit_length()-1
    head[pos+2], head[pos+5] = ubits, vbits
    for key, old, new in ((13,256,width),(9,old_h,height),(12,256,width),(7,old_h,height)):
        tag = bytes([key, 0x22])+struct.pack('<I',old)
        loc = head.index(tag, pos+6)
        struct.pack_into('<I',head,loc+2,new)
    head[-3:] = compact(len(pixels))
    ptr = len(head)-len(compact(len(pixels)))-4
    struct.pack_into('<I',head,ptr,virtual+len(head)+len(pixels))
    obj = bytes(head) + pixels + struct.pack('<II2B',width,height,ubits,vbits)
    return start, end+10, obj


def grow_common(stock, mapping, *, narrow_pages=False):
    """Return (new COMMON raw bytes, audit). mapping uses contiguous internal codes from 256."""
    if hashlib.sha256(stock).hexdigest()!=COMMON_SHA:
        raise ValueError('Unexpected COMMON.LIN')
    if (not mapping or len(mapping)>4096 or
            any(len(c)!=1 for c in mapping) or
            sorted(mapping.values())!=list(range(256,256+len(mapping)))):
        raise ValueError('Expected 1..4096 individual glyphs assigned consecutive codes from 256')
    exports = export_table(stock)
    atlases=atlases_for(stock,mapping,narrow_pages)
    pages = []
    expected=[]
    for atlas in atlases:
        for p in range(0,len(atlas.rects),256):
            page=atlas.rects[p:p+256]
            pages.append(compact(atlas.tex)+compact(len(page))+b''.join(struct.pack('<4I',*r) for r in page))
            expected.extend((atlas.tex,r) for r in page)
    edits = []
    # Make room for the small growth in the variable-width export table before
    # assigning the eight changed exports to otherwise unused virtual offsets.
    arena = align(ORIGINAL_ENGINE_SIZE+64)
    obj_pos = {}
    for (name,(table,_,_)),font_id in zip(FONTS.items(),FONT_IDS,strict=True):
        start = table-6
        n,_,oldsize,_,pos,last = exports[font_id]
        if n!=name or oldsize!=4111 or stock[start:start+2]!=b'\0\1':
            raise ValueError('Original UFont header differs: '+name)
        if stock[table+4096:table+4105]!=struct.pack('<II',256,0)+b'\0':
            raise ValueError('Unexpected original UFont page trailer')
        obj = (b'\0'+compact(1+len(pages))+stock[start+2:table+4096]+
               b''.join(pages)+stock[table+4096:start+oldsize])
        edits.extend(((start,start+oldsize,obj),(pos,last,compact(len(obj))+compact(arena))))
        obj_pos[font_id] = (start,arena,len(obj))
        arena = align(arena+len(obj))
    for atlas in atlases:
        start,stop,obj=texture_object(stock,exports[atlas.tex],arena,atlas)
        pos,last=exports[atlas.tex][-2:]
        edits.extend(((start,stop,obj),(pos,last,compact(len(obj))+compact(arena))))
        obj_pos[atlas.tex]=(start,arena,len(obj))
        new_engine_size=arena+len(obj)
        arena=align(new_engine_size)
    # All other members retain their virtual base. The expanded Engine.u
    # occupies a new extent immediately before the relocated archive directory.
    if (struct.unpack_from('<III',stock,ENGINE_DIRECTORY)!=(6851872,ORIGINAL_ENGINE_SIZE,0)
            or struct.unpack_from('<II',stock,15)!=(ORIGINAL_DIR,ORIGINAL_UMD)
            or struct.unpack_from('<I',stock)[0]!=ORIGINAL_UMD):
        raise ValueError('Unexpected virtual UMD directory layout')
    newdir = align(ORIGINAL_DIR+new_engine_size)
    newsize = newdir+ORIGINAL_UMD-ORIGINAL_DIR
    edits.extend(((0,4,struct.pack('<I',newsize)),(15,23,struct.pack('<II',newdir,newsize)),
                  (ENGINE_DIRECTORY,ENGINE_DIRECTORY+8,struct.pack('<II',ORIGINAL_DIR,new_engine_size))))
    changes = sorted(edits)
    if any(b>c for (_,b,_),(c,_,_) in zip(changes,changes[1:])):
        raise ValueError('Overlapping font edits')
    result = bytearray(stock)
    for a,b,payload in reversed(changes):
        result[a:b] = payload
    def moved(p):
        return p+sum(len(blob)-(b-a) for a,b,blob in changes if b<=p)
    reopened = export_table(result)
    # Validate lookup through the stored UFont page references and native
    # CharactersPerPage, not through emission-time offsets within the atlas.
    loaded={}
    for atlas in atlases:
        width,height,pixels=atlas.width,atlas.height,atlas.pixels
        tx,logical,sz=obj_pos[atlas.tex]
        at=moved(tx)+sz-10-len(pixels)
        end=at+len(pixels)
        rawpixels=memoryview(result)[at:end]
        if (reopened[atlas.tex][2:4]!=(sz,logical) or
                result[end:end+10]!=struct.pack('<II2B',width,height,width.bit_length()-1,height.bit_length()-1)
                or struct.unpack_from('<I',result,at-len(compact(len(pixels)))-4)[0]!=logical+sz-10):
            raise ValueError('Texture export, mip end or dimensions differ on readback')
        _,oldend,ink=FONTS[atlas.name]
        old_h=struct.unpack_from('<I',stock,oldend+4)[0]
        oldpixels=stock[oldend-256*old_h:oldend]
        if any(rawpixels[y*width:y*width+256]!=oldpixels[y*256:(y+1)*256] for y in range(old_h)):
            raise ValueError('Original font texture pixels changed: '+atlas.name)
        loaded[atlas.tex]=(width,rawpixels,ink)
    masks = masks_for(mapping)
    for (font_name,(table,_,_)),font_id in zip(FONTS.items(),FONT_IDS,strict=True):
        off,virt,size = obj_pos[font_id]
        begin = moved(off)
        if reopened[font_id][2:4]!=(size,virt):
            raise ValueError('UFont relocated export differs: '+font_name)
        num,p = integer(result,begin+1)
        if num!=len(pages)+1 or result[p:p+4100]!=stock[table-4:table+4096]:
            raise ValueError('Original UFont page changed: '+font_name)
        p += 4100
        got=[]
        for _ in range(num-1):
            tex,p = integer(result,p)
            count,p = integer(result,p)
            if tex not in loaded or not 0<count<=256:
                raise ValueError('Invalid shared CJK page')
            got.extend((tex,r) for r in struct.iter_unpack('<4I',result[p:p+16*count]))
            p += 16*count
        if got!=expected or result[p:begin+size]!=struct.pack('<II',256,0)+b'\0':
            raise ValueError('CJK lookup table differs: '+font_name)
    for ch,code in mapping.items():
        tex,(x,y,w,h)=got[code-256]
        width,rawpixels,ink=loaded[tex]
        actual=tuple(bytes(rawpixels[(y+i)*width+x:(y+i)*width+x+w]) for i in range(h))
        if actual!=token_glyph(ch,12,ink,masks):
            raise ValueError('Wrong shared CJK glyph: '+ch)
    ranges=sorted((off,off+sz) for _,_,sz,off,_,_ in reopened.values() if sz)
    if any(b>c for (_,b),(c,_) in zip(ranges,ranges[1:])) or ranges[-1][1]>new_engine_size:
        raise ValueError('Overlapping or out-of-bounds virtual Engine exports')
    dirend=moved(exports[max(exports)][-1])
    delta = dirend-moved(BASE) - (exports[max(exports)][-1]-BASE)
    if ORIGINAL_ENGINE_SIZE+delta>min(x[1] for x in obj_pos.values()):
        raise ValueError('Virtual export directory crosses the first new object')
    return bytes(result), dict(glyphs=len(mapping),fonts=len(FONTS),pages_per_font=1+len(pages),
                               texture=[atlases[0].width,atlases[0].height],raw_bytes=len(result),source_bytes=len(stock),
                               textures={a.name:[a.width,a.height] for a in atlases},
                               virtual_engine_size=new_engine_size,virtual_dir=newdir,virtual_umd_size=newsize)
