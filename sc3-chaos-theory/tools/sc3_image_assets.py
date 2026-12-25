"""Native SC3 indexed loading cards, launcher logo and RGB555 splash artwork."""
import os
from pathlib import Path
import re
import struct
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy.spatial import cKDTree

from build_sc3_pilot import LIB
from build_scda_image_iso import read_tga, PIXEL_AT, PIXEL_END
from scda_logo_art import fitted_mask

FONTS = LIB / 'fonts'
REG = Path(os.environ.get('SC_FONT_HARMONY_MEDIUM', FONTS / 'HarmonyOS_Sans_SC_Medium.ttf'))
BOLD = Path(os.environ.get('SC_FONT_HARMONY_BOLD', FONTS / 'HarmonyOS_Sans_SC_Bold.ttf'))
HEAVY = Path(os.environ.get('SC_FONT_HARMONY_BLACK', FONTS / 'HarmonyOS_Sans_SC_Black.ttf'))
CREDIT = Path(os.environ.get('SC_FONT_OPPOSANS_BOLD', FONTS / 'OPPOSans-Bold.ttf'))
# Actual source plates. The final item is a text-free reference row on that plate.
PLATES={
    'head':((50,73,627,99),72),
    'place':((326,104,629,160),162),
    'brief':((326,176,629,319),320),
    'loading':((326,335,449,349),None),
    'tip':((50,354,629,399),399),
}


@lru_cache(maxsize=50)
def face(path, size):
    return ImageFont.truetype(str(path),size)


def mask_text(text, size, path, width, height, center=False):
    scale=3
    font=face(path,size*scale)
    lines=[]
    for para in text.split('\n'):
        line=''
        for token in re.findall(r'[「《（“]?(?:[A-Za-z0-9]+(?:[.%+-][A-Za-z0-9]+)*|.)[，。；：！？、」》）”]*',para):
            if line and font.getlength(line+token)>(width-2)*scale:
                lines.append(line.rstrip())
                line=''
            line+=token if line else token.lstrip()
        if line:lines.append(line.rstrip())
    if not lines:raise ValueError('Empty graphic label')
    # Align each line to the same baseline, including mixed Chinese/Latin strings.
    baseline=font.getbbox('国',anchor='ls')
    ascent=-baseline[1]
    step=(size+3)*scale
    tops=[font.getbbox(line,anchor='ls')[1] for line in lines]
    bottom=max(i*step+font.getbbox(line,anchor='ls')[3] for i,line in enumerate(lines))
    top=min(min(tops),-ascent)
    actual_h=bottom-top
    if actual_h>height*scale or any(font.getlength(s)>(width-1)*scale for s in lines):
        raise ValueError(f'Label exceeds its original plate: {text}')
    mask=Image.new('L',(width*scale,height*scale))
    y=-top+(max(0,height*scale-actual_h)//2 if center else 1*scale)
    draw=ImageDraw.Draw(mask)
    for i,line in enumerate(lines):
        draw.text((scale,y+i*step),line,font=font,fill=255,anchor='ls')
    out=np.asarray(mask.resize((width,height),Image.Resampling.LANCZOS))
    if not out.any():raise ValueError('Empty rendered label')
    return out


def nearest(palette):
    return cKDTree(palette.astype(np.float64))


def plate(pal,idx,matcher,kind,text,drawn,levels):
    (x,y,X,Y),ref=PLATES[kind]
    src=idx[y:Y,x:X].copy()
    rgb=pal[src]
    # The LOADING band varies vertically; its right edge gives the color for each scanline.
    if ref is None:
        blank=np.broadcast_to(idx[y:Y,451:452],src.shape)
    else:
        blank=np.broadcast_to(idx[ref:ref+1,x:X],src.shape)
    bg=pal[blank].astype(np.int16)
    ink_seed=rgb[:,:,1].astype(np.int16)>bg[:,:,1]+12
    erase=cv2.dilate(ink_seed.astype(np.uint8),np.ones((3,3),np.uint8))!=0
    if not erase.any():raise ValueError(f'Expected source label at {kind}')
    if kind=='head':style=(18,BOLD,(165,193,151),True)
    elif kind=='place':style=(16,BOLD,(183,204,168),False)
    elif kind=='loading':style=(13,BOLD,(179,202,164),True)
    else:style=(16,REG,(145,168,133),False)
    sz,font,ink,center=style
    coverage=mask_text(text,sz,font,X-x,Y-y,center)
    if levels:
        coverage=np.rint(np.rint(coverage.astype(float)*levels/255)*255/levels).astype('uint8')
    alpha=coverage.astype(float)/255
    cleaned=rgb.copy();cleaned[erase]=bg[erase]
    change=coverage>0
    dest=src.copy()
    dest[erase]=blank[erase]
    values=cleaned[change]*(1-alpha[change,None])+np.array(ink)*alpha[change,None]
    if len(values):dest[change]=matcher.query(values)[1].astype(np.uint8)
    idx[y:Y,x:X]=dest
    drawn[y:Y,x:X]|=(change|erase)


@lru_cache(maxsize=1)
def logo():
    # The subtitle in Chaos Theory is an unframed green wordmark, below the silver title.
    width,height=248,88
    art=Image.new('RGBA',(width,height))
    main=fitted_mask('细胞分裂',HEAVY,49,206,46,.19)
    mask=Image.new('L',art.size);mask.paste(main,(11,2))
    shadow=Image.new('L',art.size);shadow.paste(main,(13,4))
    lower=Image.new('RGBA',art.size,(11,21,15,0));lower.putalpha(shadow.filter(ImageFilter.MaxFilter(3)));art.alpha_composite(lower)
    edge=Image.new('RGBA',art.size,(104,130,105,0));edge.putalpha(mask.filter(ImageFilter.MaxFilter(3)));art.alpha_composite(edge)
    ramp=np.zeros((height,width,4),dtype=np.uint8)
    colors=[(246,249,244),(224,231,223),(205,216,205),(172,189,173)]
    for channel in range(3):
        ramp[:,:,channel]=np.interp(np.arange(height),[2,18,31,48],[t[channel] for t in colors]).astype('uint8')[:,None]
    ramp[:,:,3]=np.asarray(mask);art.alpha_composite(Image.fromarray(ramp))
    def label(value,font,pt,w,h,x,y,ink,shear):
        m=fitted_mask(value,font,pt,w,h,shear)
        fg=Image.new('RGBA',m.size,(*ink,0));fg.putalpha(m)
        outline=Image.new('RGBA',m.size,(19,31,19,0));outline.putalpha(m)
        art.alpha_composite(outline,(x+1,y+1));art.alpha_composite(fg,(x,y))
    label('混沌理论',BOLD,24,110,21,16,56,(174,199,137),.10)
    label('metalmouse汉化',CREDIT,15,98,13,136,64,(174,194,160),.13)
    return art


LOGO_COLORS=np.array([
    (5,9,7),(13,21,16),(23,33,24),(39,51,39),(61,78,58),(86,107,78),
    (104,130,105),(135,157,114),(174,199,137),(174,194,160),(170,188,173),
    (188,202,190),(207,217,207),(226,232,226),(245,248,244)],dtype='uint8')


def on_background(rgb,rect):
    x,y,X,Y=rect
    part=rgb[y:Y,x:X].copy()
    light=part.max(axis=2)>74
    # The old trademark and lower green edge are dimmer than the metal lettering.
    light[int(part.shape[0]*.62):,int(part.shape[1]*.88):]|=part[int(part.shape[0]*.62):,int(part.shape[1]*.88):].max(2)>39
    # Protect the author mark above the main word and the character artwork outside the logo.
    old=cv2.dilate(light.astype('uint8'),cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(5,5)))
    cleaned=cv2.inpaint(part,old,4,cv2.INPAINT_TELEA)
    overlay=np.asarray(logo().resize((X-x,Y-y),Image.Resampling.LANCZOS))
    alpha=overlay[:,:,3].astype(float)/255
    affected=(old!=0)|(alpha>0)
    blend=np.rint(cleaned*(1-alpha[:,:,None])+overlay[:,:,:3]*alpha[:,:,None]).clip(0,255).astype('uint8')
    return blend,affected


def title_card(pal,idx,matcher,drawn):
    rect=(44,237,296,324);x,y,X,Y=rect
    blend,mask=on_background(pal[idx],rect)
    # Limit lettering to the metal/green ramp; use the full stock palette to
    # restore the backdrop so the logo does not leave a rectangular plate.
    subset=np.unique(matcher.query(LOGO_COLORS)[1])
    region=idx[y:Y,x:X]
    region[mask]=subset[cKDTree(pal[subset]).query(blend[mask])[1]].astype('uint8')
    alpha=np.asarray(logo().resize((X-x,Y-y),Image.Resampling.LANCZOS))[:,:,3]
    clean=mask&(alpha<20)
    region[clean]=matcher.query(blend[clean])[1].astype('uint8')
    drawn[y:Y,x:X]|=mask
    x,y,X,Y=520,416,628,434
    rgb=pal[idx[y:Y,x:X]].copy()
    seed=(rgb.max(2)>65).astype('uint8')
    erase=cv2.dilate(seed,np.ones((3,3),np.uint8))!=0
    cleaned=cv2.inpaint(rgb,erase.astype('uint8'),3,cv2.INPAINT_TELEA)
    text=mask_text('载入中',15,BOLD,56,Y-y,True)
    coverage=np.zeros((Y-y,X-x),dtype='uint8');coverage[:,-text.shape[1]:]=text
    alpha=coverage.astype(float)/255
    blend=cleaned*(1-alpha[:,:,None])+np.array((155,178,139))*alpha[:,:,None]
    change=erase|(coverage>0)
    idx[y:Y,x:X][change]=matcher.query(blend[change])[1].astype('uint8')
    drawn[y:Y,x:X]|=change


def update_tga(payload,name,table,levels=0):
    pal,idx=read_tga(payload)
    original=idx.copy();drawn=np.zeros(idx.shape,dtype=bool)
    tree=nearest(pal)
    if name=='menu_loading.tga':
        title_card(pal,idx,tree,drawn)
    else:
        match=re.fullmatch(r'(.+)_loading([0-4])\.tga',name)
        part=match[1];mission=re.match(r'^\d+_[a-z]+',part)[0]
        location,brief,_=table['missions'][mission]
        tip=table['tip_by_part'][part][int(match[2])]
        labels={'head':table['headings'][part],'place':location,'brief':brief,'loading':'载入中','tip':table['tips'][str(tip)]}
        for k,t in labels.items():plate(pal,idx,tree,k,t,drawn,levels)
    out=payload[:PIXEL_AT]+idx[::-1].tobytes()+payload[PIXEL_END:]
    newpal,checks=read_tga(out)
    if (len(out)!=len(payload) or not np.array_equal(newpal,pal) or not np.array_equal(checks,idx)
        or not np.array_equal(checks[~drawn],original[~drawn]) or not np.any(checks!=original)):
        raise ValueError('TGA readback mismatch')
    return out,Image.fromarray(pal[idx])


def launcher(payload):
    start=8320
    if struct.unpack_from('<HHII',payload,start)!=(256,128,131072,1):raise ValueError('Wrong MAIN logo')
    pos=start+64
    rgba=np.frombuffer(payload,dtype='uint8',count=131072,offset=pos).reshape(128,256,4).copy()
    # Sony's native blend alpha 0x80 is fully opaque.
    peak=int(rgba[:,:,3].max())
    if peak!=127:raise ValueError('Unexpected PS2 logo alpha')
    keep=rgba[:27].copy()
    rgba[27:]=0
    part=np.asarray(logo().resize((248,92),Image.Resampling.LANCZOS)).copy()
    part[:,:,:3]=LOGO_COLORS[cKDTree(LOGO_COLORS).query(part[:,:,:3])[1]]
    part[:,:,3]=np.rint(np.rint(part[:,:,3].astype(float)*8/255)*peak/8).astype('uint8')
    part[part[:,:,3]==0]=0
    rgba[28:120,4:252]=part
    out=payload[:pos]+rgba.tobytes()+payload[pos+131072:]
    if (out[:pos]!=payload[:pos] or out[pos+131072:]!=payload[pos+131072:] or not np.array_equal(rgba[:27],keep)):
        raise ValueError('Launcher logo bounds changed')
    preview=rgba.copy();preview[:,:,3]=np.minimum(255,preview[:,:,3].astype(int)*2).astype('uint8')
    return out,Image.fromarray(preview)


def loader_background(payload):
    if len(payload)!=524352 or struct.unpack_from('<HHI',payload)!=(512,512,524288):raise ValueError('Wrong LOADING background')
    raw=np.frombuffer(payload,offset=64,dtype='<u2').reshape(512,512).copy()
    def rgb():return np.stack([((raw>>n)&31)*8 for n in (0,5,10)],axis=2).astype('uint8')
    rect=(35,270,236,368);x,y,X,Y=rect
    blend,changed=on_background(rgb(),rect)
    quant=((blend.astype('uint16')+8)//16*2).clip(0,31)
    encoded=quant[:,:,0]|(quant[:,:,1]<<5)|(quant[:,:,2]<<10)
    area=raw[y:Y,x:X]
    area[changed]=(area[changed]&0x8000)|encoded[changed]
    out=payload[:64]+raw.tobytes()
    original=np.frombuffer(payload,offset=64,dtype='<u2').reshape(512,512)
    mask=np.zeros(raw.shape,dtype=bool);mask[y:Y,x:X]=changed
    if not np.array_equal(original[~mask],raw[~mask]):raise ValueError('Loading background changed outside the logo')
    return out,Image.fromarray(rgb())
