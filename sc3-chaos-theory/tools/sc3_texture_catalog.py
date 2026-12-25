"""Align SC3's cooked font textures with their Unreal package export directory."""
import struct
from dataclasses import replace

from sc3_magma_font import Font, NAMES
from scda_full_loc import directory_entries
from scda_mgm_font_pages import compact, Export, MAGIC, SYSTEM_TEXTURES

FIRST_NAME=b'Prototype_Regular_16_0\0'


def tables(data):
    name_at=data.index(FIRST_NAME)
    base=data.rindex(MAGIC,0,name_at)
    n,nofs,count,eofs,icount,iofs=struct.unpack_from('<6I',data,base+16)
    if not (0<n<1024 and 0<count<1024 and 0<icount<256 and base+nofs<name_at):
        raise ValueError('Bad system_mgm table counts')
    pos=base+nofs
    names=[]
    for _ in range(n):
        length,first=compact(data,pos)
        if not 0<length<256 or data[first+length]!=0:raise ValueError('Bad texture package name')
        names.append(bytes(data[first:first+length]))
        pos=first+length+5
    imports=pos
    for _ in range(icount):
        _,pos=compact(data,pos)
        _,pos=compact(data,pos)
        _,pos=compact(data,pos+4)
    start=pos
    if start-imports!=eofs-iofs:raise ValueError('Unexpected import extent')
    exports=[]
    for _ in range(count):
        at=pos
        _,pos=compact(data,pos)
        _,pos=compact(data,pos)
        pos+=4
        prefix=bytes(data[at:pos]);name,pos=compact(data,pos)
        flags=bytes(data[pos:pos+4])
        size,pos=compact(data,pos+4)
        offset,pos=compact(data,pos) if size else (0,pos)
        if not 0<=name<n or size<0 or (size and not nofs<=offset<=iofs-size):
            raise ValueError('Invalid texture export bounds')
        exports.append(Export(prefix,name,flags,size,offset))
    directory=directory_entries(data)[SYSTEM_TEXTURES]
    logical=struct.unpack_from('<I',data,directory+4)[0]
    if logical!=eofs+pos-start:raise ValueError('UTX length disagrees with export table')
    if b''.join(e.encode() for e in exports)!=data[start:pos]:raise ValueError('Unexpected compact export encoding')
    return base,start,pos,iofs,eofs,directory,names,exports


def page_parts(data):
    out={}
    for name in NAMES:
        for i,s in enumerate(Font(data,name).sheets):
            out[name.replace(b' ',b'_')+b'_'+str(i).encode()]=s
    return out


def skip(sheet):
    return struct.unpack_from('<I',sheet.header,len(sheet.header)-4)[0]


def fix_package(stock, revised, *, permit_stock_pages=False):
    base,first,end,iofs,eofs,directory,names,exports=tables(revised)
    original=tables(stock)
    if names!=original[-2] or exports!=original[-1]:
        raise ValueError('Expected pristine export list before correction')
    old_pages=page_parts(stock);new_pages=page_parts(revised)
    if old_pages.keys()!=new_pages.keys():raise ValueError('Font page names differ')
    out=bytearray(revised)
    old_arena=struct.unpack_from('<I',out,8)[0]
    cursor=iofs
    changed=[]
    evidence={}
    for item in exports:
        name=names[item.name]
        if name in new_pages:
            old,new=old_pages[name],new_pages[name]
            if skip(old)!=item.start+item.size-10:
                raise ValueError(f'Unexpected stock texture end: {name!r}')
            growth=(new.end-new.start)-(old.end-old.start)
            if permit_stock_pages and growth==0:
                if (new.header!=old.header or new.pixels!=old.pixels or new.trailer!=old.trailer):
                    raise ValueError(f'Stock-size page was not restored: {name!r}')
                changed.append(item)
                continue
            if growth<=0:raise ValueError('Unexpected unexpanded font page')
            size=item.size+growth
            rebuilt=replace(item,start=cursor,size=size)
            target=cursor+size-10
            struct.pack_into('<I',out,new.start+len(new.header)-4,target)
            evidence[name.decode()]=dict(stock_export_bytes=item.size,export_bytes=size,pixel_bytes=len(new.pixels),
                                         previous_skip=skip(new),new_skip=target,start=cursor)
            cursor+=size
            changed.append(rebuilt)
        else:
            changed.append(item)
    if not new_pages.keys()<={names[e.name] for e in exports}:
        raise ValueError('Unregistered font page')
    # Place the new font payloads past the stock export bodies. All unrelated
    # bodies retain their original virtual offsets, so their own seek fields stay valid.
    new_eofs=cursor+(eofs-iofs)
    encoded=b''.join(e.encode() for e in changed)
    logical=new_eofs+len(encoded)
    virt=(old_arena+15)&~15
    struct.pack_into('<II',out,directory,virt,logical)
    struct.pack_into('<I',out,8,virt+logical)
    struct.pack_into('<I',out,base+28,new_eofs)
    struct.pack_into('<I',out,base+36,cursor)
    out[first:end]=encoded
    new_meta=tables(out)
    if new_meta[-1]!=changed or new_meta[-2]!=names:raise ValueError('UTX readback mismatch')
    actual=page_parts(out)
    for before,after in zip(exports,new_meta[-1],strict=True):
        name=names[after.name]
        if name not in actual:
            if before!=after:raise ValueError('Unrelated export changed')
            continue
        sheet=actual[name]
        if skip(sheet)!=after.start+after.size-10 or sheet.pixels!=new_pages[name].pixels:
            raise ValueError('UE mip end or on-disk texture data mismatch')
    return out,evidence
