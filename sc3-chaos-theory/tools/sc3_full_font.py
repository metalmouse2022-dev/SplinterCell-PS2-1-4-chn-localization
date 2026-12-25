"""Pack native 12 px glyphs into the existing SC3 Magma font page sets."""
import struct
from functools import lru_cache

from PIL import Image
from build_sc3_pilot import FONT
from build_scda_trimmed_font_probe import native_glyphs
from build_scda_font_capacity import original_uv, encode_size
from build_scda_glyph_probe import GLYPH


@lru_cache(maxsize=8192)
def glyph(code):
    return native_glyphs(FONT,[code])[0]


def arrange(font, codes):
    glyphs=sorted((glyph(c) for c in codes),key=lambda g:(-g.height,-g.width,g.code))
    n=len(font.sheets)
    if n==3:
        presets=[[(256,256)]*3,
                 [(256,256),(256,256),(256,512)],
                 [(256,256),(256,512),(256,512)],[(256,512)]*3,
                 [(512,512)]*3]
    elif n==1:
        presets=[[(256,256)],[(256,512)],[(512,512)],[(512,1024)]]
    else:raise ValueError('Unexpected SC3 font page count')
    for dims in presets:
        free=[]
        for page,((w,h),s) in enumerate(zip(dims,font.sheets,strict=True)):
            ow,oh=s.dims
            if w>ow:free.append([page,ow+1,1,w-ow-2,oh-2])
            if h>oh:free.append([page,1,oh+1,w-2,h-oh-2])
        bands=[]
        packed={}
        for g in glyphs:
            width,height=g.width+1,g.height+1
            matches=[b for b in bands if b[3]>=width and b[4]>=height]
            if matches:
                b=min(matches,key=lambda b:(b[4]-height,b[3]-width))
            else:
                rects=[r for r in free if r[3]>=width and r[4]>=height]
                if not rects:break
                r=min(rects,key=lambda r:(r[3],r[4]))
                b=[r[0],r[1],r[2],r[3],height]
                bands.append(b)
                r[2]+=height
                r[4]-=height
            packed[g.code]=(b[0],b[1],b[2])
            b[1]+=width
            b[3]-=width
        if len(packed)==len(glyphs):return dims,packed
    raise ValueError(f'Cannot pack {len(codes)} native glyphs')


def serialize_sheet(sheet, raster, cumulative):
    w,h=raster.size
    raw=raster.tobytes()
    pixels=bytes(x|(y<<4) for x,y in zip(raw[::2],raw[1::2]))
    hbuf=sheet.header.copy();trailer=bytearray(sheet.trailer)
    f=sheet.fields
    for i,v in enumerate((w,h,w,h)):
        struct.pack_into('<I',hbuf,f+2+6*i,v)
    exps=(w.bit_length()-1,h.bit_length()-1)
    hbuf[f-4],hbuf[f-1]=exps
    struct.pack_into('<II2B',trailer,0,w,h,*exps)
    delta=len(pixels)+len(encode_size(len(pixels)))-len(sheet.pixels)-len(encode_size(len(sheet.pixels)))
    cumulative+=delta
    marker=struct.unpack_from('<I',hbuf,len(hbuf)-4)[0]
    struct.pack_into('<I',hbuf,len(hbuf)-4,marker+cumulative)
    return hbuf+encode_size(len(pixels))+pixels+trailer,cumulative


def expanded(font, codes):
    dims,locations=arrange(font,codes)
    images=[]
    pens=[]
    for sheet,size in zip(font.sheets,dims,strict=True):
        alpha=sheet.trailer[15::4]
        pens.append((alpha.index(0),alpha.index(max(alpha))))
        image=Image.new('L',size,pens[-1][0]);image.paste(sheet.raster(),(0,0))
        images.append(image)
    records=[]
    for r in font.records:
        page=int(GLYPH.unpack(r)[6])
        records.append(original_uv(r,font.sheets[page].dims,dims[page]))
    rows={k:v.copy() for k,v in font.rows.items()}
    for code in codes:
        g=glyph(code)
        page,x,y=locations[code]
        w,h=dims[page]
        row=rows.setdefault(code>>8,[0]*256)
        if row[code&255]:raise ValueError('Duplicate glyph code')
        row[code&255]=len(records)
        uv=(page+x/w,page+y/h,page+(x+g.width)/w,page+(y+g.height)/h)
        records.append(GLYPH.pack(code,g.width-1,g.height-1,g.left,12-g.top,12,*uv))
        ink=bytes(pens[page][bool(p)] for p in g.pixels)
        images[page].paste(Image.frombytes('L',(g.width,g.height),ink),(x,y))
    raw=bytearray(font.raw[:88])+struct.pack('<H',len(records))+b''.join(records)
    for h in range(256):
        raw.append(int(h in rows))
        if h in rows:raw.extend(struct.pack('<256H',*rows[h]))
    tail=bytearray(font.footer)
    for n,size in enumerate(dims):struct.pack_into('<HH',tail,9+4*n,*size)
    textures=bytearray()
    delta=0
    for sheet,im in zip(font.sheets,images,strict=True):
        part,delta=serialize_sheet(sheet,im,delta)
        textures.extend(part)
    return raw+tail,textures


def verify(old,new,codes):
    if len(new.records)!=len(old.records)+len(codes) or len(old.sheets)!=len(new.sheets):
        raise ValueError('Font counts differ on readback')
    images=[s.raster() for s in new.sheets]
    for s,t,im in zip(old.sheets,new.sheets,images,strict=True):
        if im.crop((0,0,*s.dims)).tobytes()!=s.raster().tobytes() or s.trailer[12:]!=t.trailer[12:]:
            raise ValueError('Stock font pixels or palette differ')
    for i,rec in enumerate(old.records):
        p=int(GLYPH.unpack(rec)[6])
        if new.records[i]!=original_uv(rec,old.sheets[p].dims,new.sheets[p].dims):
            raise ValueError('Stock font metric or UV changed')
    for i,code in enumerate(codes,len(old.records)):
        record=GLYPH.unpack(new.records[i])
        page=int(record[6]);w,h=new.sheets[page].dims
        x,y,r,b=(round((coord-page)*d) for coord,d in zip(record[6:],(w,h,w,h)))
        g=glyph(code)
        if record[:6]!=(code,g.width-1,g.height-1,g.left,12-g.top,12) or (r-x,b-y)!=(g.width,g.height):
            raise ValueError(f'Incorrect glyph metrics: {code}')
        img=images[page].crop((x,y,r,b))
        alpha=new.sheets[page].trailer[15::4]
        if bytes(255 if alpha[v] else 0 for v in img.tobytes())!=g.pixels:
            raise ValueError(f'Incorrect glyph pixels: {code}')
