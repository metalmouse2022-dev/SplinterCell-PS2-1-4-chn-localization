"""Repaint the original English TGX briefing plates, including independent alpha text."""
import os
import json
import struct
import zlib
from pathlib import Path
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from sc2_disc import LIB,ROOT,catalog,sha
from sc2_gamefont import tight_deflate

FACE = Path(os.environ.get('SC_FONT_HARMONY_BOLD', LIB / 'fonts/HarmonyOS_Sans_SC_Bold.ttf'))


def decode(s):
    w,h,size=struct.unpack_from('<III',s)
    if size!=len(s)-16:raise ValueError('Unexpected TGX compressed byte count')
    raw=zlib.decompress(s[16:])
    if len(raw)!=w*h*4:raise ValueError('Unexpected TGX decoded byte count')
    return np.frombuffer(raw,np.uint8).reshape(h,w,4)


def text_mask(text,w,h,size,lines=False):
    # Fit in game coordinates first, then scale the raster once to the particular video mode.
    scale=3
    for n in range(size,11,-1):
        font=ImageFont.truetype(str(FACE),n*scale)
        result=[]
        for para in text.split('\n'):
            row=''
            for c in para:
                if lines and row and font.getlength(row+c)>(w-14)*scale:
                    if c in '，。；：、！？）》' and len(row)>1:
                        result.append(row[:-1]);row=row[-1]
                    else:result.append(row);row=''
                row+=c
            result.append(row)
        step=(n+4)*scale
        if max(font.getlength(x) for x in result)<=w*scale and (len(result)-1)*step+n*scale<=h*scale:break
    else:raise ValueError('Text does not fit original picture region: '+text)
    mask=Image.new('L',(w*scale,h*scale));d=ImageDraw.Draw(mask)
    y=(h*scale-((len(result)-1)*step+n*scale))//2
    for line in result:
        d.text((w*scale//2,y),line,font=font,anchor='mt',fill=255)
        y+=step
    return mask


def plate(stock,others,stem,settings,stage,levels=256):
    src=decode(stock);h,w,_=src.shape; out=src.copy()
    prefix=stem.removesuffix('_OUTRO').removesuffix('_INTRO')
    ending=stem.endswith('OUTRO')
    code=('O'+prefix) if ending else prefix
    group='111' if prefix=='11' else next(k for k in settings['groups'] if prefix.startswith(k))
    place,date,objective=settings['groups'][group]
    def band(a,b):
        return round(a*h/448),round(b*h/448)
    foreign=[decode(s) for s in others]
    if any(x.shape!=src.shape for x in foreign):raise ValueError('Mismatched localized plate dimensions')
    regions=[]
    def label(lo,hi,title,ink,point,dark=False,paragraph=False):
        top,bottom=band(lo,hi)
        raw=src[top:bottom,:,:3]
        backgrounds=[a[top:bottom,:,:3] for a in foreign]
        background=(np.maximum.reduce if dark else np.minimum.reduce)([raw,*backgrounds])
        # A digit or a name may coincide in all translations. Reconstruct its
        # remaining strokes from neighbouring texels, retaining the underlying scene.
        gray=cv2.cvtColor(background,cv2.COLOR_RGB2GRAY)
        s=max(3,round(5*w/640))|1
        morph=cv2.morphologyEx(gray,cv2.MORPH_BLACKHAT if dark else cv2.MORPH_TOPHAT,
                               np.ones((max(3,round(5*h/448)),s),np.uint8))
        threshold=8 if dark else 14
        if paragraph:
            # Only clean lines that contain English type in the source picture.
            diff=raw[:,:,1].astype(int)-background[:,:,1]
            active=(np.count_nonzero(diff>8,axis=1)>4).astype(np.uint8)
            active=cv2.dilate(active[:,None],np.ones((5,1),np.uint8))
        else:active=np.ones((len(gray),1),np.uint8)
        area=cv2.dilate(np.uint8((morph>threshold)*active),np.ones((3,3),np.uint8))
        clean=cv2.inpaint(background.copy(),area,3,cv2.INPAINT_TELEA)
        if paragraph:clean=np.where(active[:,:,None],clean,raw)
        mask=text_mask(title,610,hi-lo,point,paragraph).resize((round(610*w/640),bottom-top),Image.Resampling.LANCZOS)
        alpha=np.zeros((bottom-top,w),np.float32);left=(w-mask.width)//2
        alpha[:,left:left+mask.width]=np.rint(np.asarray(mask)/255*(levels-1))/(levels-1)
        out[top:bottom,:,:3]=np.rint(clean*(1-alpha[:,:,None])+np.array(ink)*alpha[:,:,None]).astype(np.uint8)
        regions.append((top,bottom))
    label(60,77,place,(94,112,101),15)
    label(79,96,'2006年'+date+'　'+settings['times'][code],(94,112,101),14)
    label(103,128,'任务完成' if ending else objective,(2,7,4) if ending else (97,116,104),16,dark=ending)
    if ending and prefix in settings['debriefings']:
        bottom={'21':230,'51':246,'42':249,'31':230,'43':230}.get(prefix,213)
        label(135,bottom,settings['debriefings'][prefix],(105,122,112),16,paragraph=True)
    briefing=settings['briefings'].get(prefix) if not ending else None
    if briefing:
        ys=np.where(src[:,:,3].any(axis=1))[0]
        if not len(ys) or ys[0]<h*.45 or ys[-1]>h*.95:raise ValueError('Unexpected source alpha text')
        oldmax=int(src[:,:,3].max())
        top=max(0,int(ys[0])-2);bottom=min(h,int(ys[-1])+3)
        mask=text_mask(briefing,560,round((bottom-top)*448/h),16,True)
        mask=mask.resize((round(560*w/640),bottom-top),Image.Resampling.LANCZOS)
        out[:,:,3]=0
        left=(w-mask.width)//2
        out[top:bottom,left:left+mask.width,3]=np.uint8(np.rint(np.asarray(mask)*float(oldmax)/255))
    elif not np.array_equal(out[:,:,3],src[:,:,3]):raise ValueError('Alpha outside briefing changed')
    intact=np.ones(h,bool)
    for a,b in regions:intact[a:b]=False
    if not np.array_equal(out[intact,:,:3],src[intact,:,:3]):raise ValueError('Changed scene outside the text rows')
    raw=out.tobytes()
    body=zlib.compress(raw,9)
    if len(body)+16>len(stock):body=tight_deflate(raw)
    if len(body)+16>len(stock):
        next_level={256:16,16:8,8:4,4:2}.get(levels)
        if next_level:return plate(stock,others,stem,settings,stage,next_level)
        raise ValueError(f'{stem} exceeds its picture slot by {len(body)+16-len(stock)}')
    cooked=stock[:8]+struct.pack('<I',len(body))+stock[12:16]+body
    if not np.array_equal(decode(cooked),out):raise ValueError('TGX pixel readback mismatch')
    if stage and prefix in ('111A','112') and w==640:
        preview=Image.fromarray(out[:,:,:3])
        if briefing:
            # Visualize the separately composited alpha briefing for offline checking.
            mask=Image.fromarray(np.uint8(out[:,:,3].astype(float)*255/max(1,int(out[:,:,3].max()))))
            preview.paste((108,126,116),(0,0,w,h),mask)
        preview.save(stage/(stem+'_zh.png'))
    return cooked,bool(briefing)


def mission_plan(disc):
    settings=json.loads((ROOT/'translation/任务图片.json').read_text(encoding='utf8'))
    img=disc.files['SW_N.IMG']
    def read(p,n):return disc.read(img.offset+p,n)
    files=catalog(read,img.size)
    def member(path):
        m=files[path]
        if m.compressed:raise ValueError('Unexpected outer TGX compression')
        return read(m.offset,m.size)
    previews=ROOT/'backup/work/art';previews.mkdir(exist_ok=True,parents=True)
    writes=[]; report=[]
    for path,m in files.items():
        if not (path.startswith(('LOADFX/NTSC/INT/','LOADFX/PAL/INT/')) and
                path.endswith(('_INTRO.TGX','_OUTRO.TGX')) and not path.endswith('/00_INTRO.TGX')):continue
        src=member(path)
        refs=[member(path.replace('/INT/','/'+lng+'/')) for lng in ('FRA','DEU','ITA','ESP')]
        result,brief=plate(src,refs,Path(path).stem,settings,previews)
        writes.extend([(img.offset+m.offset,result),(img.offset+m.record+24,struct.pack('<II',len(result),len(result)))])
        report.append(dict(owner='SW_N.IMG',path=path,source_bytes=m.size,stored_bytes=len(result),offset=m.offset,
                           sha256=sha(result),alpha_briefing=brief))
    if len(report)!=82:raise ValueError('Expected 41 mission plates in each of two video modes')
    return writes,report
