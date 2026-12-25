"""Extend the four one-page Engine fonts in the sequential PS2 common LIN."""
import shutil
import os
import struct
import subprocess
import zlib
from pathlib import Path

from sc2_disc import FONT, sha
from scda_startup_text import draw_han

# Physical offsets in the cooked read stream, distinct from Engine.upx export offsets.
# font export, texture export, glyph table, end of top mip, stock height, glyph height
FONTS = {
    'ETextFont': (555,3828,0x3ba7c,0x531f0,128,15),
    'ETitleFont': (2750,3829,0x3ca8b,0x63238,256,19),
    'ETitleBoldFont': (2751,3830,0x3da9a,0x73280,256,19),
    'EHUDFont': (2752,3831,0x3eaa9,0x7b2c8,128,13),
}


def integer(data, pos):
    v = data[pos]
    sign = v & 128
    n = v & 63
    pos += 1
    if v & 64:
        for shift in (6,13,20,27):
            v = data[pos]
            pos += 1
            n |= (v & 127) << shift
            if not v & 128:
                break
    return -n if sign else n, pos


def compact(n):
    if n < 0:
        raise ValueError('Expected positive serialization offset')
    out = bytearray([(n&63) | (64 if n>>6 else 0)])
    n >>= 6
    while n:
        out.append((n&127) | (128 if n>>7 else 0))
        n >>= 7
    return bytes(out)


def engine(data):
    base = 0x1d
    if data[base:base+4] != b'\xc1\x83\x2a\x9e':
        raise ValueError('Wrong Engine.upx header')
    num,p,nexport,_,nimport,_ = struct.unpack_from('<6I',data,base+12)
    p += base
    names = []
    for _ in range(num):
        length,p = integer(data,p)
        names.append(data[p:p+length-1].decode('latin1'))
        p += length+4
    for _ in range(nimport):
        _,p = integer(data,p)
        _,p = integer(data,p)
        _,p = integer(data,p+4)
    out = {}
    for idx in range(1,nexport+1):
        _,p = integer(data,p)
        _,p = integer(data,p)
        owner = struct.unpack_from('<i',data,p)[0]
        name,p = integer(data,p+4)
        start = p+4
        size,p = integer(data,start)
        offset = 0
        if size:
            offset,p = integer(data,p)
        out[idx] = names[name],owner,size,offset,start,p
    return out


def lin_decode(data):
    p = 0
    raw = bytearray()
    while p<len(data):
        size,packed = struct.unpack_from('<II',data,p)
        end = p+8+packed
        if end>len(data) or not 0<size<=16384:
            raise ValueError('Invalid common LIN block')
        dec = zlib.decompressobj()
        part = dec.decompress(data[p+8:end], size+1)
        if not dec.eof or dec.unused_data or len(part)!=size:
            raise ValueError('Invalid common LIN payload')
        raw.extend(part)
        p = end
    return bytes(raw)


def tight_deflate(chunk):
    seven = Path(os.environ.get('SEVEN_ZIP_EXE') or shutil.which('7z') or '7z')
    gzip = subprocess.run([seven,'a','-tgzip','-mx=9','-mfb=258','-mpass=8',
                           '-si','-so','font-block.gz'],input=chunk,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,check=True).stdout
    if gzip[:4]!=b'\x1f\x8b\x08\x00':
        raise ValueError('Unexpected gzip wrapper')
    return b'\x78\xda'+gzip[10:-8]+struct.pack('>I',zlib.adler32(chunk))


def lin_pack(raw, budget):
    result = bytearray()
    blocks = []
    for p in range(0,len(raw),16384):
        chunk = raw[p:p+16384]
        blocks.append(zlib.compress(chunk,9))
    excess = sum(map(len,blocks))+8*len(blocks)-budget
    if excess>0:
        for i in sorted(range(len(blocks)),key=lambda k:-len(blocks[k])):
            chunk = raw[i*16384:(i+1)*16384]
            candidate = tight_deflate(chunk)
            if len(candidate)<len(blocks[i]):
                excess -= len(blocks[i])-len(candidate)
                blocks[i] = candidate
            if excess<=0:
                break
    for i,z in enumerate(blocks):
        chunk = raw[i*16384:(i+1)*16384]
        result.extend(struct.pack('<II',len(chunk),len(z))+z)
    return bytes(result)


def grow_fonts(stock, mapping, budget):
    if sha(stock) != 'd0c4ca595f93fa2c1ee513cf0b4e6c16b45f12cb61760e23e9a08e27f4127ebc':
        raise ValueError('Unknown common LIN read stream')
    masks = draw_han(FONT,sorted(set(''.join(mapping))))
    exports = engine(stock)
    edits = []
    verification = []
    next_virtual = 0x200000
    if any(off+size>=next_virtual for _,_,size,off,_,_ in exports.values()):
        raise ValueError('New texture arena collides with an existing export')
    for name,(font_id,tex_id,table,end,height,line_h) in FONTS.items():
        _,owner,size,old_virtual,szpos,after = exports[tex_id]
        if owner!=font_id or exports[font_id][0]!=name or stock[table-4:table]!=compact(tex_id)+compact(256):
            raise ValueError('UFont page binding mismatch')
        start = end+13-size
        pixels_at = end-256*height
        header = bytearray(stock[start:pixels_at])
        dims = struct.pack('<II2B',256,height,8,height.bit_length()-1)
        if (stock[end:end+10]!=dims or header[-3:]!=compact(256*height)
                or struct.unpack_from('<I',header,len(header)-7)[0]!=old_virtual+size-13):
            raise ValueError('Texture export / lazy array mismatch')
        # Sample the solid ink index from this font's original A.
        x,y,w,h = struct.unpack_from('<4I',stock,table+65*16)
        ink = {v for j in range(h) for v in stock[pixels_at+(y+j)*256+x:pixels_at+(y+j)*256+x+w] if v}
        if len(ink)!=1:
            raise ValueError('Unexpected original ink palette')
        color, = ink
        canvas = bytearray(stock[pixels_at:end])
        x,y = 1,height+1
        checks = {}
        for token,code in sorted(mapping.items(),key=lambda item:(-len(item[0]),item[1])):
            width = 12*len(token)
            if x+width+1>=256:
                x,y = 1,y+line_h+1
            wanted = (x,y,width,line_h)
            edits.append((table+code*16,table+code*16+16,struct.pack('<4I',*wanted)))
            checks[code] = (wanted,token)
            needed = (y+line_h+1)*256
            if len(canvas)<needed:
                canvas.extend(bytes(needed-len(canvas)))
            for k,char in enumerate(token):
                for j,row in enumerate(masks[char]):
                    at = (y+(line_h-13)//2+j)*256+x+k*12
                    canvas[at:at+12] = bytes(color if v else 0 for v in row)
            x += width+1
        new_h = 1<<(y+line_h).bit_length()
        if new_h>512:
            raise ValueError('Pilot requires more than a 512-pixel texture')
        canvas.extend(bytes(256*new_h-len(canvas)))
        tag = b'\x0c\x01\x08\x0b\x01'+bytes([height.bit_length()-1])
        at = header.index(tag)
        header[at+5] = new_h.bit_length()-1
        for prop in (9,7):  # VSize and VClamp
            loc = header.index(bytes([prop,0x22])+struct.pack('<I',height),at+6)
            struct.pack_into('<I',header,loc+2,new_h)
        new_size = size+(new_h-height)*256
        struct.pack_into('<I',header,len(header)-7,next_virtual+new_size-13)
        header[-3:] = compact(256*new_h)
        tail = struct.pack('<II2B',256,new_h,8,new_h.bit_length()-1)+stock[end+10:end+13]
        edits.extend([(szpos,after,compact(new_size)+compact(next_virtual)),
                      (start,end+13,bytes(header+canvas+tail))])
        verification.append((font_id,tex_id,table,start,len(header),new_size,next_virtual,height,new_h,color,checks))
        next_virtual = (next_virtual+new_size+15)&~15
    raw = bytearray(stock)
    edits.sort()
    for (left,right,_),(following,_,_) in zip(edits,edits[1:]):
        if right>following:
            raise ValueError('Overlapping common LIN writes')
    for a,b,payload in reversed(edits):
        raw[a:b] = payload
    packed = lin_pack(raw,budget)
    saved = lin_decode(packed)
    if saved!=raw:
        raise ValueError('Common LIN compression readback failed')
    def moved(pos):
        return pos+sum(len(blob)-(b-a) for a,b,blob in edits if b<=pos)
    reopened = engine(saved)
    for fid,tid,table,start,head,size,virtual,old_h,h,ink,checks in verification:
        if reopened[tid][1:4]!=(fid,size,virtual):
            raise ValueError('Relocated export metadata mismatch')
        p = moved(start)+head
        if struct.unpack_from('<II2B',saved,p+256*h)!=(256,h,8,h.bit_length()-1):
            raise ValueError('Embedded mip dimensions mismatch')
        if saved[p:p+old_h*256]!=stock[start+head:start+head+old_h*256]:
            raise ValueError('Original texture pixels changed')
        for code,(want,token) in checks.items():
            rect = struct.unpack_from('<4I',saved,moved(table)+code*16)
            if rect!=want:
                raise ValueError('Font code and texture rectangle differ')
            x,y,w,lh = rect
            for j in range(13):
                at = p+(y+(lh-13)//2+j)*256+x
                row = bytes(ink if v else 0 for c in token for v in masks[c][j])
                if saved[at:at+w]!=row:
                    raise ValueError('Chinese font pixels failed readback')
    return packed,{reopened[v[0]][0]:[256,v[8]] for v in verification}
