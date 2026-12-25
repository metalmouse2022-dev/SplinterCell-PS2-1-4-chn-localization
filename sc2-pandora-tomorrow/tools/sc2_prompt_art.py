"""Translate the English controller and status bitmaps in the single-player IMG."""
import os
from pathlib import Path
import struct
import zlib
from dataclasses import replace

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from sc2_disc import LIB, catalog, sha, unpack
from sc2_gamefont import tight_deflate

FONT = Path(os.environ.get('SC_FONT_NOTO', LIB / 'fonts/NotoSansSC-Medium-500.ttf'))
RAW_SHA = {
    'PRESSX.TGX':'d6f2713f4632ee152d7da15980ced3ecda5f8398beb4bebc264aa4136caba152',
    'UNPLUG.TGX':'7a4015b0464402ca25d539adc190a4652f34235fde2f6d0edd2a2dd581f48f3f',
    'PAD.X16':'e43f106be698ec786f36fad865ee1f15a042b5d97fece0c4c028c1d4cdfba0e9',
    'PRESS_TO_BEGIN.X16':'a136358f7c98cd0c004b1fe4d1f36d96f524d798a70587ab2eaccb2cd2ef52c3',
    'DOING_SLE.X16':'01f862cd12607c26fc05979a5018b32bb2a9356b3c71b73c990079ff4d7b48cd',
    'MEM_REPORT.X16':'48a9ee7f9f93ad2886567ccbacce196bfe2090d48e5c8874ac1ba72f9580c989',
    'SLE_DONE.X16':'9732b019bb0530c56d17be547a316e2963db81513706fbc88d7d97ff640f95f1',
}
PAD = ['DUALSHOCK®2 模拟手柄已断开。','请将手柄重新接入 1 号端口，','然后按 START 键继续。']
UNPLUG = ['1 号端口的手柄已断开。','请将手柄重新接入 1 号端口，','然后按 START 键继续。']
STATUS = {'DOING_SLE.X16':'SLE 处理中，请稍候…','MEM_REPORT.X16':'正在生成内存报告…','SLE_DONE.X16':'SLE 已完成'}


def label(text,size):
    font=ImageFont.truetype(str(FONT),size)
    x,y,r,b=font.getbbox(text)
    image=Image.new('L',(r-x,b-y))
    ImageDraw.Draw(image).text((-x,-y),text,font=font,fill=255)
    return image


def pair_layout(size,left,right,icon_width,gap,center):
    first,last=label(left,size),label(right,size)
    x=center-(first.width+last.width+icon_width+2*gap)//2
    ix=x+first.width+gap
    return first,x,ix,last,ix+icon_width+gap


def tgx(raw,name):
    width,height,packed,flag=struct.unpack_from('<4I',raw)
    pixels=zlib.decompress(raw[16:])
    if flag!=0xcccccccc or len(raw)!=16+packed or len(pixels)!=width*height*4:
        raise ValueError('Unexpected TGX header')
    src=Image.frombytes('RGBA',(width,height),pixels)
    out=src.copy()
    if name=='PRESSX.TGX':
        if (width,height)!=(512,32):
            raise ValueError('Unexpected button strip dimensions')
        out.paste((0,0,0,128),(66,0,447,32))
        icon=src.crop((187,2,211,29))
        a,x,ix,b,bx=pair_layout(16,'按','键继续',icon.width,5,256)
        out.paste(icon,(ix,2))
        for text,left in [(a,x),(b,bx)]:
            text=text.point(lambda v:85*((v*3+127)//255))
            out.paste((130,180,151,128),(left,16-text.height//2),text)
        if out.crop((ix,2,ix+icon.width,2+icon.height)).tobytes()!=icon.tobytes():
            raise ValueError('Stock cross icon changed')
    else:
        if (width,height)!=(512,256):
            raise ValueError('Unexpected disconnected-pad panel dimensions')
        out.paste((63,87,73,128),(10,34,502,222))
        for value,cy in zip(UNPLUG,(76,145,187),strict=True):
            mask=label(value,23).point(lambda v:51*((v*5+127)//255))
            left,top=(width-mask.width)//2,cy-mask.height//2
            if left<12 or top<34 or top+mask.height+2>222:
                raise ValueError('Disconnected-pad label exceeds the stock panel')
            out.paste((51,70,58,128),(left+2,top+2),mask)
            out.paste((130,180,151,128),(left,top),mask)
    body=zlib.compress(out.tobytes(),9)
    if len(body)>packed:
        body=tight_deflate(out.tobytes())
    if len(body)>packed or zlib.decompress(body)!=out.tobytes() or out.getchannel('A').tobytes()!=src.getchannel('A').tobytes():
        raise ValueError(f'TGX budget, alpha or pixels failed for {name}')
    return raw[:8]+struct.pack('<I',len(body))+raw[12:16]+body


def paint5551(canvas,mask,x,y,fg,bg,levels):
    """Draw in the PS2 RGB5551 pixel array. Both endpoint alpha bits come from stock."""
    if x<0 or y<0 or x+mask.width>canvas.shape[1] or y+mask.height>canvas.shape[0]:
        raise ValueError('X16 glyph out of bounds')
    a=np.asarray(mask,dtype=np.int32)*(levels-1)
    weight=(a+127)//255
    den=levels-1
    value=np.zeros(weight.shape,dtype=np.int32)
    for shift in (0,5,10):
        fore=(fg>>shift)&31
        back=(bg>>shift)&31
        value|=((back*(den-weight)+fore*weight+den//2)//den)<<shift
    value|=np.where(weight>0,fg&0x8000,bg&0x8000)
    canvas[y:y+mask.height,x:x+mask.width]=value


def x16(raw,name,levels):
    w,h,n=struct.unpack_from('<HHI',raw)
    if len(raw)!=64+n or n!=w*h*2:
        raise ValueError('Unexpected X16 pixel size')
    original=np.frombuffer(raw,dtype='<u2',offset=64).reshape(h,w)
    pixels=original.copy()
    if name=='PAD.X16':
        if (w,h)!=(320,128) or np.any(original[111,10:310]!=0x42f4):
            raise ValueError('Unexpected X16 controller panel')
        pixels[9:119,10:310]=0x42f4
        for value,cy in zip(PAD,(33,65,95),strict=True):
            mask=label(value,17)
            paint5551(pixels,mask,(w-mask.width)//2,cy-mask.height//2,0x1084,0x42f4,levels)
    elif name=='PRESS_TO_BEGIN.X16':
        icon=original[16:44,136:158].copy()
        pixels[:]=0
        a,x,ix,b,bx=pair_layout(14,'按','键开始',icon.shape[1],4,159)
        pixels[16:44,ix:ix+icon.shape[1]]=icon
        for text,left in [(a,x),(b,bx)]:
            paint5551(pixels,text,left,30-text.height//2,0xcab4,0,2)
        if not np.array_equal(icon,pixels[16:44,ix:ix+icon.shape[1]]):
            raise ValueError('X16 cross symbol changed')
    else:
        pixels[:]=0
        mask=label(STATUS[name],17)
        paint5551(pixels,mask,(w-mask.width)//2,32-mask.height//2,0x7fff,0,levels)
    return raw[:64]+pixels.tobytes()


def img_pack(raw):
    result=bytearray()
    for start in range(0,len(raw),16384):
        chunk=raw[start:start+16384]
        packed=min(chunk,zlib.compress(chunk,9),key=len)
        result.extend(struct.pack('<II',len(packed),len(chunk))+packed)
        result.extend(bytes(-len(result)%4))
    return bytes(result)


def prompt_plan(disc):
    img=disc.files['SW_N.IMG']
    def read(p,n):
        return disc.read(img.offset+p,n)
    members=catalog(read,img.size)
    paths=[f'LOADFX/{mode}/INT/{name}' for mode in ('NTSC','PAL') for name in ('PRESSX.TGX','UNPLUG.TGX')]
    paths.extend('LOADFX/'+name for name in RAW_SHA if name.endswith('.X16'))
    writes=[]
    report=[]
    for path in paths:
        mem=members[path]
        raw=unpack(mem,read(mem.offset,mem.size))
        name=path.rsplit('/',1)[1]
        if sha(raw)!=RAW_SHA[name]:
            raise ValueError('Unknown stock prompt '+path)
        if name.endswith('.TGX'):
            new=tgx(raw,name)
            if mem.compressed:
                raise ValueError('Unexpected outer TGX compression')
            blob=new
        else:
            if not mem.compressed:
                raise ValueError('Expected IMG-compressed X16 image')
            for levels in (8,4,2):
                new=x16(raw,name,levels)
                blob=img_pack(new)
                if len(blob)<=mem.size:
                    break
        if len(blob)>mem.size or raw==new or unpack(replace(mem,size=len(blob),raw_size=len(new)),blob)!=new:
            raise ValueError('Prompt image exceeds original slot or failed readback: '+path)
        writes.extend([(img.offset+mem.offset,blob),(img.offset+mem.record+24,struct.pack('<II',len(blob),len(new)))])
        report.append(dict(archive='SW_N.IMG',path=path,offset=img.offset+mem.offset,stock_size=mem.size,
                           stored=len(blob),raw_size=len(new),sha256=sha(new)))
    return sorted(writes),report
