"""Draw the PS2 briefing and debriefing cards at their original positions and lengths."""
import os
import json
import re
import struct
import zlib
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from sc1_disc import ROOT, catalog, sha
from sc1_repack import padded_stream

FONT = Path(os.environ.get('SC_FONT_HARMONY_BOLD', ROOT.parent / 'external_assets/fonts/HarmonyOS_Sans_SC_Bold.ttf'))
SOURCES = ROOT/'translation/图片简报.json'


def text(value):
    return value['zh'].strip() if value else ''


def panel(image, top, bottom):
    # Suppress the old raster lettering within the existing scanline window.
    # Restore the scene's low spatial frequencies under an olive readout.
    region=np.asarray(image.crop((0,top,640,bottom)))
    opened=cv2.morphologyEx(region,cv2.MORPH_OPEN,np.ones((13,7),np.uint8))
    background=cv2.GaussianBlur(opened,(0,0),3.0).astype(float)
    shade=background*0.57 + np.array([11,15,8])
    shade[2::5]+=np.array([4,5,3])
    image.paste(Image.fromarray(np.uint8(np.clip(shade,0,255))),(0,top))


def wrap(line,font,width):
    # Keep model numbers, English names and dates together.
    tokens=re.findall(r'[A-Za-z0-9]+(?:[./:-][A-Za-z0-9]+)*|.',line)
    parts=[]
    current=''
    for token in tokens:
        if current and font.getlength(current+token)>width:
            if token in '。，、！？：；）”」』' and len(current)>1:
                parts.append(current[:-1].rstrip())
                current=current[-1:]
            else:
                parts.append(current.rstrip())
                current=''
        current+=token
    if current.strip():
        parts.append(current.rstrip())
    return parts


def label(image,at,value,size,color):
    font=ImageFont.truetype(str(FONT),size)
    d=ImageDraw.Draw(image)
    d.text(at,value,font=font,fill=color,anchor='lt',stroke_width=0)
    box=d.textbbox(at,value,font=font,anchor='lt')
    if box[0]<0 or box[2]>636 or box[3]>446:
        raise ValueError('Card label exceeds texture bounds: '+value)


def pressed_cross(image):
    # The stock icon is a colored disc; the surrounding English is monochrome.
    array=np.asarray(image).astype(int)
    roi=array[397:425,225:627]
    yy,xx=np.where((roi[:,:,2]>roi[:,:,0]+9)&(roi[:,:,2]>roi[:,:,1]+3))
    if len(xx)<8:
        raise ValueError('Cannot locate original cross button')
    x=int(np.median(xx))+225
    y=int(np.median(yy))+397
    rect=(x-12,y-12,x+13,y+13)
    icon=image.crop(rect)
    source=np.array(image)
    mask=np.zeros(source.shape[:2],np.uint8)
    x0,x1=max(0,x-90),min(640,x+159)
    y0,y1=y-9,y+9
    sub=source[y0:y1,x0:x1,1].copy()
    opened=cv2.morphologyEx(sub,cv2.MORPH_OPEN,np.ones((5,5),np.uint8))
    mask[y0:y1,x0:x1]=np.where(cv2.subtract(sub,opened)>9,255,0)
    mask=cv2.dilate(mask,np.ones((3,3),np.uint8))
    restored=cv2.inpaint(source,mask,3,cv2.INPAINT_TELEA)
    image.paste(Image.fromarray(restored))
    image.paste(icon,(rect[0],rect[1]))
    label(image,(x-28,y-8),'按',16,(178,190,160))
    label(image,(x+17,y-8),'继续',16,(178,190,160))


def render(path,stock,row):
    raw_file=path.endswith('.RAW')
    if raw_file:
        original=stock
    else:
        length,packed,w,h,bpp=struct.unpack_from('<IIHHI',stock)
        if (w,h,bpp)!=(640,448,24) or packed!=len(stock)-16:
            raise ValueError('Unexpected FBZ: '+path)
        original=zlib.decompress(stock[16:])
        if len(original)!=length:
            raise ValueError('Wrong image payload')
    image=Image.frombytes('RGB',(640,448),original)
    panel(image,49,99)
    label(image,(52,54),text(row['location']),18,(177,187,161))
    label(image,(52,77),text(row['time']),16,(159,173,146))
    objective,body=text(row['objective']),text(row['briefing'])
    if objective or body:
        top=234
        if '/0_0/' in path: top=218
        if '/2_1/' in path: top=230
        if '/3_2/' in path: top=247
        panel(image,top,390)
        width=544
        for size in (18,17,16,15):
            font=ImageFont.truetype(str(FONT),size)
            lines=wrap(body,font,width)
            heads=wrap(objective,font,width)
            gap=7 if heads and lines else 0
            step=size+4
            total=(len(lines)+len(heads))*step+gap
            if total<=388-top-5:
                break
        else:
            raise ValueError('Chinese briefing exceeds panel: '+path)
        y=top+max(4,(390-top-total)//2)
        for line in heads:
            label(image,(52,y),line,size,(197,208,175)); y+=step
        y+=gap
        for line in lines:
            label(image,(52,y),line,size,(176,187,157)); y+=step
    if raw_file:
        pressed_cross(image)
    widths={'AZERBAIJAN':161,'BAKU':52,'KOLA PENINSULA':183,'GEORGIA':93,'MYANMAR':111}
    for place in row.get('map_labels',[]):
        if path not in place['paths']:
            continue
        x,y=place['xy']
        w=widths[place['en']]
        h=25 if place['en'] in ('AZERBAIJAN','BAKU') else 14
        mask=np.zeros((448,640),np.uint8)
        mask[y-2:y+h,x-2:x+w]=255
        cleaned=cv2.inpaint(np.asarray(image),mask,5,cv2.INPAINT_TELEA)
        image.paste(Image.fromarray(cleaned))
        color=(33,40,21) if place['en']=='AZERBAIJAN' else (191,201,169)
        label(image,(x,y),place['zh'],16,color)
    if path=='NTSC/LE_CLEAR/2_2/EN_2B_C.FBZ':
        # The sharp hallway screenshot has a readable Archives Dept. door sign.
        scene=np.asarray(image)
        mask=np.zeros((448,640),np.uint8)
        mask[140:170,364:448]=np.uint8(scene[140:170,364:448,1]<153)*255
        mask=cv2.dilate(mask,np.ones((3,3),np.uint8))
        wall=cv2.inpaint(scene,mask,3,cv2.INPAINT_TELEA)
        ink=Image.new('L',(80,32))
        ImageDraw.Draw(ink).text((2,2),'档案部',fill=239,
                font=ImageFont.truetype(str(FONT),23),anchor='lt')
        corners=np.float32([[0,0],[80,0],[80,32],[0,32]])
        plane=np.float32([[365,140],[446,147],[446,170],[365,164]])
        transfer=cv2.getPerspectiveTransform(corners,plane)
        placed=cv2.warpPerspective(np.array(ink),transfer,(640,448))
        image=Image.fromarray(wall)
        image.paste((81,87,67),(0,0,640,448),Image.fromarray(placed))
    return image


def fit_fbz(stock,image):
    raw=image.tobytes()
    budget=len(stock)-16
    for index in range(4):
        packed=zlib.compress(raw,9)
        slack=budget-len(packed)
        if slack==0 or slack>=24:
            break
        # Retain the scene pixels outside the retouched text windows.
        array=np.asarray(image).copy()
        for y,Y in ((49,99),(218,390)):
            array[y:Y] &= np.uint8(255 ^ ((1<<(index+1))-1))
        raw=array.tobytes()
    else:
        raise ValueError('Compressed card does not fit the original FBZ')
    if slack>2500:
        # Use real source bytes in stored DEFLATE blocks to absorb most of the
        # slack, then at most a short sequence of empty blocks for exact sizing.
        prefix_parts=[]
        offset=0
        while slack>2500:
            length=min(60000,slack-80)
            piece=raw[offset:offset+length]
            if not piece:
                break
            prefix_parts.append(struct.pack('<BHH',0,len(piece),len(piece)^65535)+piece)
            offset+=len(piece)
            suffix=zlib.compress(raw[offset:],9)
            candidate=suffix[:2]+b''.join(prefix_parts)+suffix[2:-4]+struct.pack('>I',zlib.adler32(raw))
            if len(candidate)>budget-24:
                break
            packed=candidate
            new_slack=budget-len(packed)
            if new_slack>=slack:
                break
            slack=new_slack
    packed=padded_stream(packed,budget-len(packed))
    check=zlib.decompressobj()
    if check.decompress(packed)!=raw or not check.eof or check.unused_data:
        raise ValueError('Invalid briefing zlib payload')
    return stock[:16]+packed


def brief_patches(disc):
    rows=json.loads(SOURCES.read_text('utf8'))
    img=disc.files['SC_N.IMG']
    def read(p,s):
        return disc.read(img.offset+p,s)
    files=catalog(read,img.size)
    writes,report=[],[]
    for row in rows:
        if row['kind']=='title_reference':
            continue
        for path in row['paths']:
            m=files[path]
            stock=read(m.offset,m.size)
            picture=render(path,stock,row)
            blob=picture.tobytes() if path.endswith('.RAW') else fit_fbz(stock,picture)
            if m.compressed or m.size!=len(blob) or blob==stock:
                raise ValueError('Briefing target extent mismatch: '+path)
            offsets={img.offset+m.offset}
            if path in disc.files:
                outer=disc.files[path]
                if disc.read(outer.offset,outer.size)!=stock:
                    raise ValueError('Separate ISO picture differs: '+path)
                offsets.add(outer.offset)
            for off in sorted(offsets):
                writes.append((off,blob))
                report.append(dict(path=path,offset=off,size=len(blob),sha256=sha(blob)))
    return sorted(writes),report

