"""Localize the single-player native title plates while retaining their original slots."""
import json
import struct
import sys
import zlib
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from sc2_disc import ROOT, catalog, sha, stock_disc, unpack
from sc2_gamefont import tight_deflate

sys.path.insert(0, str(ROOT.parent / 'sc1-splinter-cell' / 'tools'))
from sc1_art_title import MAIN_FONT, metal, signature, text_mask

AV = ROOT/'backup/work/art'
PILOT = ROOT/'translation/full/图片清单.json'
HEADER = 'bd6a9f099dd41ca87630019a9ecbe0894feb1652fbc3d69905c9392efb25e06c'
TOP = 'de91eb5fade20e968287268dc281611a229dd926e7f1a3aa13bad5f7da6cf391'
BOTTOM = '32ef6f4e52b6aab5b390bcb973b79ed9a70e52376e794cd9680c4575b9341844'
NTSC = '1e6c2c05af3fe520b75367f2017f851bea54c396ef8cdbed6d2361a62bebf71d'
PAL = 'e33bfae15933e1a8e4518ac64e889cf61c3c5a060f89637a37dfb69784148dbd'
JUNGLE = 'fc821df76a1839b521d0bac3f5a48fa4e01cb9d31e5b111d646e3a3a06df007c'
SEAL = '1441f6775f4d390f4bc7e94be7cedc514ee28d79af9557dcb5819fbf8fd82833'
TARGETS = {
    'LOADER_N.IMG': {'LOADFX/START.LBF': TOP, 'LOADFX/LOADER.LBF': HEADER},
    'SW_N.IMG': {'LOADFX/START.LBF': BOTTOM, 'LOADFX/LOADER.LBF': HEADER,
                 'LOADFX/NTSC/INT/00_INTRO.TGX': NTSC, 'LOADFX/PAL/INT/00_INTRO.TGX': PAL,
                 'LOADFX/BG.X16': JUNGLE, 'LOADFX/COPYRIGHT.X16': SEAL},
}
# For each plate the first tuple bounds the old and new typography, under Tom Clancy's line.
# The following boxes give the title, subtitle and author credit in native texture coordinates.
LAYOUT = {
    TOP:    ((35,68,310,171), (40,69,227,58), (40,138,149,27), (199,148,100,16)),
    BOTTOM: ((35,371,310,475), (40,371,227,58), (40,440,149,27), (199,450,100,16)),
    NTSC:   ((44,322,398,418), (51,322,263,56), (51,387,173,27), (245,397,126,16)),
    PAL:    ((35,368,319,478), (42,369,226,62), (42,441,149,28), (197,452,107,16)),
    HEADER: ((81,82,358,163), (87,82,189,45), (86,135,141,22), (240,142,98,14)),
    JUNGLE: ((73,289,596,436), (86,290,354,83), (87,388,235,38), (355,403,169,22)),
    SEAL:   ((113,188,537,299), (124,189,296,71), None, (337,270,152,19)),
}


def rgb555(raw):
    w,h,size = struct.unpack_from('<HHI',raw)
    if len(raw)!=64+size or size!=2*w*h:
        raise ValueError('Wrong native LBF plane')
    words = np.frombuffer(raw, '<u2', offset=64).reshape(h,w)
    return np.stack([((words>>s)&31)*255//31 for s in (0,5,10)],axis=-1).astype(np.uint8)


def put555(raw, before, after):
    words = np.frombuffer(raw,'<u2',offset=64).copy().reshape(before.shape[:2])
    changed = np.any(before!=after,axis=2)
    levels = (after.astype(np.uint16)*31+127)//255
    encoded = levels[:,:,0]|levels[:,:,1]<<5|levels[:,:,2]<<10
    words[changed] = (words[changed]&0x8000)|encoded[changed]
    return raw[:64]+words.tobytes()


def get_tgx(raw):
    w,h,n,pad = struct.unpack_from('<4I',raw)
    if pad!=0xcccccccc or len(raw)!=16+n:
        raise ValueError('Bad TGX length or signature')
    dec = zlib.decompressobj()
    rgba = dec.decompress(raw[16:],4*w*h+1)
    if not dec.eof or dec.unused_data or len(rgba)!=4*w*h:
        raise ValueError('Bad TGX raster')
    return np.frombuffer(rgba,np.uint8).reshape(h,w,4).copy()


def gold(width,height):
    mask = text_mask('明日潘多拉',MAIN_FONT,width,height,.13)
    art = Image.new('RGBA',(width+4,height+4))
    edge = mask.filter(ImageFilter.MaxFilter(3))
    for pos,color in [((2,3),(18,13,5)),((1,1),(87,65,18))]:
        layer=Image.new('RGBA',mask.size,(*color,0))
        layer.putalpha(edge)
        art.alpha_composite(layer,pos)
    stops = [(0,(255,237,157)),(.22,(255,220,113)),(.48,(246,189,57)),
             (.50,(178,120,25)),(.73,(225,166,44)),(1,(193,135,30))]
    tint = np.empty((height,width,4),np.uint8)
    for i in range(3):
        tint[:,:,i] = np.interp(np.linspace(0,1,height),[p for p,c in stops],[c[i] for p,c in stops])[:,None]
    tint[:,:,3] = mask
    art.alpha_composite(Image.fromarray(tint))
    return art, np.array(mask)


def clean_donor(top, bottom):
    # Complementary splash screens share the same photograph. The top-title
    # version has copyright type at the foot. Reconstruct only its thin letters.
    donor=top.copy()
    region=donor[389:467,34:416]
    smooth=cv2.morphologyEx(region[:,:,1],cv2.MORPH_OPEN,np.ones((3,3),np.uint8))
    thin=(region[:,:,1].astype(np.int16)-smooth>24).astype(np.uint8)
    thin=cv2.dilate(thin,np.ones((3,3),np.uint8))
    region[:]=cv2.inpaint(region,thin,2,cv2.INPAINT_TELEA)
    donor[:185]=bottom[:185]
    return donor


def from_donor(src, donor, kind):
    if kind in (TOP,BOTTOM):
        return donor.copy()
    # Align the PS2's two crops of Fisher's photograph on scene features only.
    sift=cv2.SIFT_create(nfeatures=2400,contrastThreshold=.015)
    masks=[]
    for a in (donor,src):
        m=np.full(a.shape[:2],255,np.uint8)
        m[int(a.shape[0]*.65):,:int(a.shape[1]*.66)]=0
        masks.append(m)
    da, ds=sift.detectAndCompute(cv2.cvtColor(donor,cv2.COLOR_RGB2GRAY),masks[0])
    ta, ts=sift.detectAndCompute(cv2.cvtColor(src,cv2.COLOR_RGB2GRAY),masks[1])
    matches=[p for p,q in cv2.BFMatcher().knnMatch(ds,ts,k=2) if p.distance<.68*q.distance]
    aa=np.float32([da[m.queryIdx].pt for m in matches])
    bb=np.float32([ta[m.trainIdx].pt for m in matches])
    # The PAL and NTSC images use unequal horizontal and vertical scaling.
    mat, used=cv2.estimateAffine2D(aa,bb,method=cv2.RANSAC,ransacReprojThreshold=1.6)
    if mat is None or used.sum()<20:
        raise ValueError('Fisher background registration failed')
    aligned=cv2.warpAffine(donor,mat,(src.shape[1],src.shape[0]),flags=cv2.INTER_CUBIC)
    return aligned


def restore_photo(src, donor, kind, roi):
    x,y,X,Y=roi
    guide = donor.astype(np.float32)
    if kind in (NTSC,PAL):
        # Match tonal response locally. Fit on original frame edges where there is no title.
        region=np.zeros(src.shape[:2],bool)
        region[max(0,y-85):min(Y+50,src.shape[0]),max(0,x-35):X+20]=True
        region[max(0,y-38):Y+2,x-2:X+2]=False
        for i in range(3):
            old=donor[:,:,i][region].astype(float);real=src[:,:,i][region].astype(float)
            v=(old>12)&(old<235)
            for _ in range(3):
                a,b=np.polyfit(old[v],real[v],1)
                v &= np.abs(a*old+b-real)<14
            guide[:,:,i]=a*guide[:,:,i]+b
    # Replace the former letters only. Extrapolate the local brightness
    # difference between the registered captures across each old stroke.
    box=src[y:Y,x:X].astype(np.int16)
    r,g,b=box[:,:,0],box[:,:,1],box[:,:,2]
    if kind in (NTSC,PAL):
        old=((r>188)&(g>200)&(b>182)) | ((g>85)&(g>r*1.18)&(g>b*1.17))
    else:
        delta=box.astype(float)-guide[y:Y,x:X]
        old=(delta.max(axis=2)>23) & (g>30)
    old |= (r>75)&(g>45)&(r>b*1.65)&(g>b*1.42)
    mask=np.zeros(src.shape[:2],np.uint8)
    mask[y:Y,x:X]=old
    dil=cv2.dilate(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,(11,11)))
    mask[y:Y,x:X]=dil[y:Y,x:X]
    delta=src.astype(np.float32)-guide
    for i in range(3):
        delta[:,:,i]=cv2.inpaint(delta[:,:,i].copy(),mask,6,cv2.INPAINT_NS)
    repaired=np.uint8(np.clip(guide+delta,0,255))
    roi_mask=mask[y:Y,x:X,None].astype(bool)
    return np.where(roi_mask,repaired[y:Y,x:X],src[y:Y,x:X])


def restore_background(src, roi, kind):
    x,y,X,Y=roi
    crop=src[y:Y,x:X].astype(np.int16)
    r,g,b=crop[:,:,0],crop[:,:,1],crop[:,:,2]
    if kind==JUNGLE:
        bright=(r>136)&(g>136)&(b>96)
        keep=(r>132)&(g>119)&(b<g*.90)
    elif kind==SEAL:
        bright=(g>110)&(r>72)&(b>64)
        keep=(g>66)&(g>r*1.20)&(g>b*1.10)
    else:
        bright=(g>85)&(r>60)&(b>50)
        keep=(r>85)&(g>66)&(b<g*.72)
    mask=np.zeros(src.shape[:2],np.uint8)
    mask[y:Y,x:X]=np.uint8(bright|keep)
    extent=(9,9) if kind==HEADER else (17,15)
    grow=cv2.dilate(mask,cv2.getStructuringElement(cv2.MORPH_ELLIPSE,extent))
    # Keep the line of Tom Clancy branding above the localized text, including descenders.
    mask.fill(0)
    mask[y:Y,x:X]=grow[y:Y,x:X]
    if kind==HEADER:
        # Horizontal scanlines on this plate continue through the title position.
        dest=src.copy()
        for j in range(y,Y):
            good=np.flatnonzero(mask[j]==0)
            bad=np.flatnonzero(mask[j])
            for c in range(3):
                dest[j,bad,c]=np.interp(bad,good,src[j,good,c])
        return dest[y:Y,x:X]
    if kind==SEAL:
        # The black down-and-right shadow on this old Ubisoft seal is almost
        # as dark as the background and is invisible to a bright-ink mask.
        mask[190:239,120:459]=1
        mask[230:286,259:530]=1
    filled=cv2.inpaint(src,mask,8,cv2.INPAINT_TELEA)
    # Extend the fine photographic grain of the surrounding seal / jungle
    # onto the reconstruction. Select only fully unlettered donor patches.
    blocked=mask.copy()
    blocked[max(0,y-40):y,x:X]=1
    good=cv2.erode(1-blocked,np.ones((17,17),np.uint8),borderType=cv2.BORDER_CONSTANT,borderValue=0)
    grid=np.zeros_like(mask)
    grid[8:-8:3,8:-8:3]=1
    yy,xx=np.nonzero(good&grid)
    low=cv2.GaussianBlur(src,(0,0),3).astype(np.float32)
    base=cv2.GaussianBlur(filled,(0,0),2).astype(np.float32)
    noise=src.astype(np.float32)-low
    palette=low[yy,xx]
    final=filled.copy()
    for row in range(y,Y,7):
        for col in range(x,X,7):
            cut=mask[row:row+7,col:col+7].astype(bool)
            if not cut.any():
                continue
            cy,cx=row+3,col+3
            distance=(yy-cy)**2+(xx-cx)**2
            tone=np.sum((palette-base[cy,cx])**2,axis=1)
            # Vary near-equal matches so a lone edge near a removed gold line
            # cannot become a repeated highlight in the reconstructed photo.
            cost=tone+.08*distance
            candidates=np.argpartition(cost,16)[:16]
            j=candidates[(row*31+col*17)%len(candidates)]
            grain=np.clip(noise[yy[j]-3:yy[j]+4,xx[j]-3:xx[j]+4],-8,8)
            dest=final[row:row+7,col:col+7]
            dest[cut]=np.clip(base[row:row+7,col:col+7]+grain,0,255).astype(np.uint8)[cut]
    filled=final
    return filled[y:Y,x:X]


def localize(src, kind, donor):
    roi,main,sub,credit=LAYOUT[kind]
    x,y,X,Y=roi
    out=src.copy()
    if kind in (TOP,BOTTOM,NTSC,PAL):
        ref=from_donor(src,donor,kind)
        out[y:Y,x:X]=restore_photo(src,ref,kind,roi)
    else:
        out[y:Y,x:X]=restore_background(src,roi,kind)
    art=Image.fromarray(out).convert('RGBA')
    tx,ty,w,h=main
    art.alpha_composite(metal('细胞分裂',w,h),(tx,ty))
    alpha=None
    if sub:
        tx,ty,w,h=sub
        label,alpha=gold(w,h)
        art.alpha_composite(label,(tx,ty))
    tx,ty,w,h=credit
    art.alpha_composite(signature(w,h),(tx,ty))
    result=np.array(art.convert('RGB'))
    other=np.any(src!=result,axis=2)
    other[y:Y,x:X]=False
    if np.any(other):
        raise ValueError('Artwork escaped original branding region')
    return result,alpha


def pack_img(m, raw):
    chunks=[]
    for p in range(0,len(raw),0x4000):
        data=raw[p:p+0x4000]
        packed=zlib.compress(data,9)
        if len(packed)>=len(data):
            packed=data
        chunks.append([data,packed])
    def assemble():
        result=bytearray()
        for a,b in chunks:
            result.extend(struct.pack('<II',len(b),len(a))+b)
            result.extend(bytes((-len(result))%4))
        return bytes(result)
    result=assemble()
    if len(result)>m.size:
        for pair in chunks:
            pair[1]=min(pair[1],tight_deflate(pair[0]),key=len)
        result=assemble()
    if len(result)>m.size or unpack(replace(m,size=len(result)),result)!=raw:
        raise ValueError('Edited X16 exceeds original slot or fails readback')
    return result


def title_plan(disc):
    samples=[]
    pixels={}
    for owner,items in TARGETS.items():
        im=disc.files[owner]
        def read(p,k):
            return disc.read(im.offset+p,k)
        fs=catalog(read,im.size)
        for path,kind in items.items():
            m=fs[path]
            if path.endswith('.LBF'):
                if m.compressed:
                    raise ValueError('Unexpected compressed LBF')
                extent=64+struct.unpack_from('<I',read(m.offset,8),4)[0]
                raw=read(m.offset,extent)
            else:
                raw=unpack(m,read(m.offset,m.size))
            if sha(raw)!=kind:
                raise ValueError('Stock digest mismatch for '+owner+'/'+path)
            src=get_tgx(raw)[:,:,:3] if kind in (NTSC,PAL) else rgb555(raw)
            pixels[kind]=src
            samples.append((owner,im.offset,m,kind,raw))
    donor=clean_donor(pixels[TOP],pixels[BOTTOM])
    writes=[]
    report=[]
    AV.mkdir(exist_ok=True,parents=True)
    for owner,base,m,kind,raw in samples:
        src=pixels[kind]
        result,alpha=localize(src,kind,donor)
        roi,main,sub,credit=LAYOUT[kind]
        x,y,X,Y=roi
        if kind in (NTSC,PAL):
            rgba=get_tgx(raw)
            if np.any(rgba[:y,:,3]) or np.any(rgba[Y:,:,3]) or np.any(rgba[:,0:x,3]) or np.any(rgba[:,X:,3]):
                raise ValueError('Unexpected alpha outside the stock subtitle')
            rgba[:,:,:3]=result
            rgba[y:Y,x:X,3]=0
            sx,sy,w,h=sub
            rgba[sy:sy+h,sx:sx+w,3]=np.rint(alpha.astype(float)*(65/255)).astype(np.uint8)
            compressed=zlib.compress(rgba.tobytes(),9)
            if len(compressed)+16>m.size:
                compressed=tight_deflate(rgba.tobytes())
            encoded=raw[:8]+struct.pack('<I',len(compressed))+raw[12:16]+compressed
            if m.compressed or len(encoded)>m.size or not np.array_equal(get_tgx(encoded),rgba):
                raise ValueError('Invalid TGX size or pixels')
            writes.extend([(base+m.offset,encoded),(base+m.record+24,struct.pack('<II',len(encoded),len(encoded)))])
            stored=len(encoded)
            preview=get_tgx(encoded)[:,:,:3]
        else:
            native=put555(raw,src,result)
            preview=rgb555(native)
            if m.compressed:
                encoded=pack_img(m,native)
                writes.extend([(base+m.offset,encoded),(base+m.record+24,struct.pack('<I',len(encoded)))])
                stored=len(encoded)
            else:
                pitch=src.shape[1]*2
                begin,finish=64+y*pitch,64+Y*pitch
                if native[:begin]!=raw[:begin] or native[finish:]!=raw[finish:]:
                    raise ValueError('LBF writes extend beyond target rows')
                writes.append((base+m.offset+begin,native[begin:finish]))
                encoded=native
                stored=m.size
        other=np.any(preview!=src,axis=2)
        other[y:Y,x:X]=False
        if other.any():
            raise ValueError('Native pixels outside title changed')
        name=owner.split('_')[0]+'_'+m.path.replace('/','_')+'_zh.png'
        Image.fromarray(preview).save(AV/name)
        report.append(dict(owner=owner,path=m.path,source_bytes=m.size,stored_bytes=stored,
                           sha256=sha(encoded),area=list(roi),title='细胞分裂',
                           subtitle='明日潘多拉' if sub else '',credit='metalmouse汉化',
                           size_ceiling=stored<=m.size,preview='backup/work/art/'+name))
    return sorted(writes),report


if __name__=='__main__':
    with stock_disc() as d:
        writes,report=title_plan(d)
    PILOT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('title members',len(report),'write ranges',len(writes))
    for item in report:
        print(item['owner'],item['path'],item['stored_bytes'],'/',item['source_bytes'])
