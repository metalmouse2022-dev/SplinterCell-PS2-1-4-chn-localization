"""Localize the title plates and the two native HUD logo textures."""
import os
import hashlib
import struct
import zlib
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy.spatial import cKDTree

from sc1_disc import catalog

LIB = Path(os.environ.get('SC_ASSETS_DIR', Path(__file__).resolve().parents[2] / 'external_assets'))
MAIN_FONT = Path(os.environ.get('SC_FONT_HARMONY_BLACK', LIB / 'fonts/HarmonyOS_Sans_SC_Black.ttf'))
CREDIT_FONT = Path(os.environ.get('SC_FONT_HARMONY_BOLD', LIB / 'fonts/HarmonyOS_Sans_SC_Bold.ttf'))
SMALL_FONT = Path(os.environ.get('SC_FONT_FUSION8', LIB / 'fonts/Fusion-Pixel_8px_等宽_简体.ttf'))
PLATES = {
    'NTSC/LE/SC.FBZ': '38e037ca4e7040a366cd98514a92ecd4c1490c841eff39d5c16151b9330dbc9d',
    'NTSC/LE/BLUR/0_0/EN_0_B.FBZ': 'cb8e3eb34bb3df02ef733df407a710bd55ce1caaefc5f36af89bf813feefd658',
    'NTSC/LE_CLEAR/0_0/EN_0_C.FBZ': '886c79bc11a60dd00714a372d3136b96c80108f5d4ceb96456f8710ad5d3f4e1',
}
ATLAS = '61379ca9fde0bc869abefc14f19683a7e3876ab245ab352ef458d9b8155a5545'
TINY = '8e8e24524b8b3e3621377e27ec71fea7ac4e63ada41d5a8279869e2204a12bd4'
PALETTES = {
    ATLAS: ('00000000000000ff000000e50000000200000066',
            '5472841689476921d03d83a3b5db47ed989479bd12a56cd4c9344201de5a4371'),
    TINY: ('00000000000000ff223c15ff253e15ff254512ff',
           '458a0e80b65ec6fca500b36afceee4b30f82a4c31d92552cc945232601c0db07'),
}


def digest(value):
    return hashlib.sha256(value).hexdigest()


def text_mask(text, font_path, width, height, shear):
    """Antialias at final size after fitting the original wordmark's slant."""
    scale = 4
    face = ImageFont.truetype(str(font_path), height*scale)
    x,y,r,b = face.getbbox(text)
    mask = Image.new('L', (r-x+4, b-y+4))
    ImageDraw.Draw(mask).text((2-x,2-y), text, font=face, fill=255)
    mask = mask.crop(mask.getbbox())
    shift = round(height*scale*shear)
    mask = mask.resize((width*scale-shift,height*scale), Image.Resampling.LANCZOS)
    mask = mask.transform((width*scale,height*scale), Image.Transform.AFFINE,
                          (1,shear,-shift,0,1,0), Image.Resampling.BICUBIC)
    return mask.resize((width,height),Image.Resampling.LANCZOS)


def metal(text,width,height):
    mask = text_mask(text,MAIN_FONT,width,height,.18)
    art = Image.new('RGBA',(width+5,height+5))
    outline = mask.filter(ImageFilter.MaxFilter(3))
    for dx,dy,color in ((4,4,(4,13,7)),(2,3,(7,32,12)),(1,2,(32,103,36)),
                        (1,1,(88,143,72)),(0,0,(40,64,45))):
        ink = Image.new('RGBA',mask.size,(*color,0));ink.putalpha(outline)
        art.alpha_composite(ink,(dx,dy))
    stops = ((0,(243,251,237)),(.15,(255,255,249)),(.47,(232,242,231)),
             (.50,(202,214,199)),(.52,(98,121,104)),(.59,(181,200,182)),
             (.85,(222,233,212)),(1,(145,188,132)))
    gradient = np.zeros((height,width,4),np.uint8)
    for ch in range(3):
        gradient[:,:,ch]=np.interp(np.linspace(0,1,height),[s[0] for s in stops],
                                   [s[1][ch] for s in stops])[:,None]
    gradient[:,:,3]=np.asarray(mask)
    art.alpha_composite(Image.fromarray(gradient))
    return art


def signature(width,height):
    mask = text_mask('metalmouse汉化',CREDIT_FONT,width,height,.09)
    art = Image.new('RGBA',(width+3,height+3))
    for x,y,ink,alpha in ((1,2,(8,22,10),mask.filter(ImageFilter.MaxFilter(3))),
                          (0,0,(210,230,193),mask)):
        layer=Image.new('RGBA',mask.size,(*ink,0));layer.putalpha(alpha)
        art.alpha_composite(layer,(x,y))
    return art


def texture_fill(src, mask, author_box):
    """Extend local material and grain across the original English letter shapes."""
    radius, step = 7, 4
    diameter = 2*radius+1
    original = mask.astype(bool)
    clean=(~original).astype('uint8')
    x0,y0,x1,y1=author_box
    clean[y0:y1,x0:x1]=0
    donor = cv2.erode(clean,np.ones((diameter,diameter),np.uint8))
    image=src.copy()
    pending=original.copy()
    ys,xs=np.where(pending)
    bounds=(xs.min()-1,ys.min()-1,xs.max()+2,ys.max()+2)
    ax,ay,bx,by=bounds
    while pending.any():
        local=pending[ay:by,ax:bx].astype(np.uint8)
        count=cv2.boxFilter(local.astype(np.float32),-1,(diameter,diameter),
                            normalize=False,borderType=cv2.BORDER_CONSTANT)
        cy,cx=np.unravel_index(np.argmin(np.where(local,count,1e6)),local.shape)
        y,x=cy+ay,cx+ax
        patch=image[y-radius:y+radius+1,x-radius:x+radius+1]
        known=(~pending[y-radius:y+radius+1,x-radius:x+radius+1]).astype('uint8')
        reach=80
        left,top=max(radius,x-reach),max(radius,y-reach)
        right,bottom=min(src.shape[1]-radius,x+reach+1),min(src.shape[0]-radius,y+reach+1)
        source=src[top-radius:bottom+radius,left-radius:right+radius]
        cost=cv2.matchTemplate(source,patch,cv2.TM_SQDIFF,mask=known)
        yy,xx=np.ogrid[top:bottom,left:right]
        cost=cost/max(1,int(known.sum())*3)+.013*((xx-x)**2+(yy-y)**2)
        candidates=donor[top:bottom,left:right]
        cost[candidates==0]=np.inf
        dy,dx=np.unravel_index(np.argmin(cost),cost.shape)
        if not np.isfinite(cost[dy,dx]):raise ValueError('No clean title background patch')
        sy,sx=top+dy,left+dx
        dest=np.s_[y-step:y+step+1,x-step:x+step+1]
        piece=src[sy-step:sy+step+1,sx-step:sx+step+1]
        image[dest][pending[dest]]=piece[pending[dest]]
        pending[dest]=False
    return image


def plate_art(path, original):
    # Masks follow the two uneven original English lines. Keep the author
    # lettering above them, especially Fisher's adjacent light sling.
    is_sc = path=='NTSC/LE/SC.FBZ'
    if is_sc:
        strips=((116,176,459,219),(262,212,532,266))
        main=(120,178,309,55)
        credit=(345,238,165,19)
    else:
        strips=((255,281,529,319),(370,309,586,355))
        main=(260,283,254,43)
        credit=(436,332,137,16)
    src=np.array(original)
    mask=np.zeros(src.shape[:2],np.uint8)
    for x,y,r,b in strips:
        crop=src[y:b,x:r].astype(np.int16)
        bright = (crop.min(axis=2)>105) & (crop.max(axis=2)-crop.min(axis=2)<85)
        green=(crop[:,:,1]>58)&(crop[:,:,1]>crop[:,:,0]*1.2)&(crop[:,:,1]>crop[:,:,2]*1.1)
        mask[y:b,x:r] |= (bright|green).astype(np.uint8)
    # Include the old logo's black down-right shadow. Its ink should not
    # become a source of colour when restoring the metal seal or the floor.
    dilated=cv2.dilate(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(15,13)))
    mask |= np.roll(dilated,(3,2),axis=(0,1))
    mask[:175 if is_sc else 281]=0
    author_box=(119,129,370,179) if is_sc else (260,244,456,285)
    cleaned = texture_fill(src,mask,author_box)
    image = Image.fromarray(cleaned).convert('RGBA')
    x,y,w,h=main;image.alpha_composite(metal('细胞分裂',w,h),(x,y))
    x,y,w,h=credit;image.alpha_composite(signature(w,h),(x,y))
    return image.convert('RGB')


def exact_stream(raw, capacity):
    """One valid DEFLATE stream, exactly as long as the original file payload."""
    # Adjust the length of a literal stored prefix. The bytes it represents
    # are the unmodified beginning of the picture.
    baseline = zlib.compress(raw,9)
    if len(baseline)>capacity:
        raise ValueError(f'Title exceeds the original compressed budget by {len(baseline)-capacity}')
    if len(baseline)==capacity:
        return baseline
    low,high=0,min(65535,len(raw))
    for _ in range(15):
        mid=(low+high)//2
        trial=zlib.compress(raw[mid:],9)
        length=5+mid+len(trial)
        if length<=capacity:low=mid+1
        else:high=mid
        if high<=low:break
    # A few valid empty DEFLATE blocks absorb sub-byte compressor jumps.
    for n in [0,*range(max(0,low-110),min(65535,low+25)+1)]:
        tail=zlib.compress(raw[n:],9)
        gap=capacity-len(tail)-5-n
        if gap<0 or gap%5 or (n==0 and gap>100):
            continue
        prefix=struct.pack('<BHH',0,n,65535-n)+raw[:n]
        stream=tail[:2]+prefix+b'\x00\x00\x00\xff\xff'*(gap//5)+tail[2:-4]+struct.pack('>I',zlib.adler32(raw))
        check=zlib.decompressobj()
        if len(stream)!=capacity or check.decompress(stream)!=raw or not check.eof or check.unused_data:
            raise ValueError('Invalid repacked title FBZ')
        return stream
    raise ValueError('No equal-size title FBZ encoding')


def make_plate(path, payload):
    if digest(payload)!=PLATES[path]:
        raise ValueError('Unexpected title bitmap '+path)
    raw_length,compressed,width,height,bits=struct.unpack_from('<IIHHI',payload)
    raw=zlib.decompress(payload[16:])
    if (width,height,bits)!=(640,448,24) or len(raw)!=raw_length or len(payload)!=16+compressed:
        raise ValueError('Unexpected FBZ header')
    image=plate_art(path,Image.frombytes('RGB',(width,height),raw))
    return payload[:16]+exact_stream(image.tobytes(),compressed)


def title_patches(disc):
    locations={p:[] for p in PLATES}
    for path in PLATES:
        if path in disc.files: locations[path].append((disc.files[path].offset,disc.files[path].size,'ISO'))
    for owner in ('SC_N.IMG','SCM_N.IMG'):
        entry=disc.files[owner]
        exports=catalog(lambda p,n:disc.read(entry.offset+p,n),entry.size)
        for path in locations.keys() & exports.keys():
            member=exports[path]
            if member.compressed or member.size!=member.raw_size:
                raise ValueError('Unexpected packed FBZ')
            locations[path].append((entry.offset+member.offset,member.size,owner))
    patches,report=[],[]
    for path,copies in locations.items():
        modified=None
        for pos,size,owner in copies:
            raw=disc.read(pos,size)
            if digest(raw)!=PLATES[path]:
                raise ValueError('Title copy mismatch')
            if modified is None: modified=make_plate(path,raw)
            patches.append((pos,modified))
            report.append(dict(path=path,offset=pos,size=size,owner=owner,sha256=digest(modified)))
    return sorted(patches),report


def indexed_art(ident,src,pal):
    p=np.frombuffer(pal,np.uint8).reshape(256,4)
    if ident==TINY:
        idx=np.frombuffer(src,np.uint8).reshape(8,64).copy()
        # This 64x8 footer originally only contains the name, with no author
        # or credit. Keep its original dotted bottom edge, ink, and spacing.
        ink=Image.new('1',(56,16));font=ImageFont.truetype(str(SMALL_FONT),8)
        ImageDraw.Draw(ink).text((0,0),'细胞分裂',font=font,fill=1)
        ink=ink.crop(ink.getbbox());x=(64-ink.width)//2
        if ink.height>7:raise ValueError('Tiny title too tall')
        old=idx[:7].copy();idx[:7]=1
        colors=np.unique(old[old!=1])
        color=max(colors,key=lambda k:sum(int(v) for v in p[k,:3]))
        idx[:ink.height,x:x+ink.width][np.asarray(ink).astype(bool)]=color
        return idx.tobytes()
    idx=np.frombuffer(src,np.uint8).reshape(256,256).copy()
    # Original UV cell is x=34..163/y=175..216. Keep its author line.
    box=(34,188,164,217)
    overlay=Image.new('RGBA',(130,29))
    overlay.alpha_composite(metal('细胞分裂',80,17),(1,0))
    overlay.alpha_composite(signature(59,8),(68,19))
    dest=np.asarray(overlay).astype(float)
    # Associate colours by premultiplied RGBA for transparency at the edges.
    def premul(c):
        return np.concatenate((c[...,:3]*c[...,3:]/255,c[...,3:]),axis=-1)
    _,codes=cKDTree(premul(p.astype(float))).query(premul(dest).reshape(-1,4))
    replacement=codes.reshape(29,130).astype('uint8');replacement[dest[:,:,3]==0]=0
    x,y,r,b=box;idx[y:b,x:r]=replacement
    return idx.tobytes()


@lru_cache(maxsize=2)
def cached_texture(ident,src,pal):
    return indexed_art(ident,src,pal)


def patch_title_lin(raw):
    """Replace both complete old title cells wherever the original LIN carries them."""
    changed=bytearray(raw);report=[]
    for name,ident,lazy,size in (('ETGAME4',ATLAS,0x12e140+65611-10,65536),('HUD.logo',TINY,0x15e222+583-10,512)):
        length=b'\x40\x80\x08' if ident==ATLAS else b'\x40\x08'
        needle=struct.pack('<I',lazy)+length
        at=raw.find(needle)
        if at<0: continue
        at+=len(needle);src=raw[at:at+size]
        if digest(src)!=ident or raw.find(needle,at)>=0:raise ValueError('Unexpected or ambiguous '+name)
        pattern,expected=PALETTES[ident]
        offset=raw.find(bytes.fromhex(pattern))
        if offset<0 or digest(raw[offset:offset+1024])!=expected:raise ValueError('Unexpected palette '+name)
        saved=cached_texture(ident,src,raw[offset:offset+1024])
        if len(saved)!=size:raise ValueError('Texture changed size')
        changed[at:at+size]=saved;report.append(dict(name=name,offset=at,size=size,sha256=digest(saved)))
    return bytes(changed),report
