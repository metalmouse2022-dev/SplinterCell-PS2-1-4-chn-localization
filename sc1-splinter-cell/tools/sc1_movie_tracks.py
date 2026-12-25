"""Compile each film's bilingual cues into a bounded relative-offset, two-bit glyph block."""
import os
import json
import math
import struct
import sys
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageFont

from sc1_disc import ROOT
sys.path.insert(0, str(ROOT.parent / 'sc4-double-agent' / 'tools'))
from scda_movie_cue_data import layout

FONT = Path(os.environ.get('SC_FONT_NOTO', ROOT.parent / 'external_assets/fonts/NotoSansSC-Medium-500.ttf'))
TRACKS=ROOT/'translation/movie_v005'
WORK=ROOT/'work/movie_v005'
DIR_OFFSET=0x1C8E8800
DIR_RECORD=struct.Struct('<32sIIII')
EVENT=struct.Struct('<IIII')
POSITION=struct.Struct('<HHI')
NEWS={'NTSC_1_1_2B_A','NTSC_1_2_2_A','NTSC_2_1_1A_BB','NTSC_2_2_1A_B',
      'NTSC_3_2_1A_B','NTSC_4_1_1A_B','NTSC_4_1_2B_A','NTSC_4_2_2_A',
      'NTSC_4_3_2B_A','NTSC_OUTRO'}


@lru_cache(None)
def font_for(width):
    return ImageFont.truetype(str(FONT),24 if width>=500 else 16)


def cue_layout(name,meta,cue):
    h=meta['height']
    news=(name in NEWS and (name!='NTSC_2_1_1A_BB' or cue['start_ms']>=102000)
          and (name!='NTSC_OUTRO' or cue['start_ms']<79000))
    # The first opaque name banner starts at y=260 in a 352-line FNW frame.
    # layout places the final baseline 30 px above its height argument.
    caption_height = round(.715*h)+30 if news else h
    return layout(cue['zh'],font_for(meta['width']),meta['width'],caption_height)


def compile_track(meta,script):
    events=script['cues']
    if not events or script['name']!=meta['name']:
        raise ValueError('Empty or misidentified subtitle track')
    frames=meta['frames']
    rate=Fraction(meta['fps'])
    blob=bytearray(struct.pack('<4sIII',b'S1MV',1,len(events),16)+bytes(len(events)*16))
    glyphs={}
    placements={}
    previous=1
    report=[]
    for i,cue in enumerate(events):
        t0,t1=cue['start_ms'],cue['end_ms']
        if not (type(t0)==type(t1)==int and 0<=t0<t1<=math.ceil(frames*1000/rate)+1 and cue['en'].strip() and cue['zh'].strip()):
            raise ValueError(f"Invalid cue {i} in {meta['name']}")
        # Decoded frame 1 is visible at media time zero.
        first=1+math.ceil(t0*rate/1000)
        stop=min(frames+1,1+math.ceil(t1*rate/1000))
        if not previous<=first<stop:
            raise ValueError(f"Frame overlap in {meta['name']} at cue {i}")
        previous=stop
        lines,positions=cue_layout(meta['name'],meta,cue)
        placed=bytearray()
        for x,y,glyph,_ in positions:
            if glyph not in glyphs:
                glyphs[glyph]=len(blob)
                blob.extend(glyph)
            placed.extend(POSITION.pack(x,y,glyphs[glyph]))
        key=bytes(placed)
        if key not in placements:
            placements[key]=len(blob)
            blob.extend(key)
        begin=placements[key]
        EVENT.pack_into(blob,16+i*16,first,stop,begin,begin+len(placed))
        report.append(dict(frames=[first,stop],lines=lines))
    return bytes(blob),report


def read_overlay(blob,frame,width,height):
    """Read the stored table and rasterize active placements independently for QA."""
    magic,ver,num,start=struct.unpack_from('<4sIII',blob)
    if (magic,ver,start)!=(b'S1MV',1,16) or start+num*EVENT.size>len(blob):
        raise ValueError('Bad subtitle header')
    mask=np.zeros((height,width),np.uint8)
    for i in range(num):
        a,b,pos,end=EVENT.unpack_from(blob,start+i*EVENT.size)
        if not a<=frame<b:
            continue
        if not start+num*EVENT.size<=pos<end<=len(blob) or (end-pos)%8:
            raise ValueError('Bad placement range')
        for x,y,ptr in POSITION.iter_unpack(blob[pos:end]):
            n,=struct.unpack_from('<I',blob,ptr)
            if n%8 or n>32*8 or ptr+4+n>len(blob):
                raise ValueError('Bad glyph bounds')
            words=np.frombuffer(blob,dtype='<u4',count=n//4,offset=ptr+4)
            raster=((words[:,None]>>(2*np.arange(16,dtype=np.uint32)))&3).reshape(-1,32)
            ys,xs=np.nonzero(raster)
            if len(xs)==0 or x+int(xs.max())>=width or y+int(ys.max())>=height:
                raise ValueError('Visible glyph crosses the video boundary')
            mask[y+ys,x+xs]=raster[ys,xs]
        break
    return mask


def verify_track(meta,script,block,report):
    w,h=meta['width'],meta['height']
    last=1
    for cue,info in zip(script['cues'],report,strict=True):
        a,b=info['frames']
        if last<a and np.any(read_overlay(block,a-1,w,h)):
            raise ValueError('Subtitle appeared before its cue')
        _,positions=cue_layout(meta['name'],meta,cue)
        expected=np.zeros((h,w),np.uint8)
        for x,y,_,pixels in positions:
            area=expected[y:y+pixels.shape[0],x:x+pixels.shape[1]]
            np.copyto(area,pixels,where=pixels!=0)
        if not np.array_equal(read_overlay(block,a,w,h),expected) or not np.array_equal(read_overlay(block,b-1,w,h),expected):
            raise ValueError(f"Encoded subtitle differs from intended pixels in {meta['name']} at frame {a}")
        last=b
    if np.any(read_overlay(block,last,w,h)):
        raise ValueError('Last cue did not clear')


def read_inventory():
    return {m['name']:m for m in json.loads((WORK/'inventory.json').read_text('utf8'))}

