"""Create one verified subtitled disc from the accepted SC3 US v005 image."""
import argparse
import hashlib
import json
import math
import os
import struct
from pathlib import Path

import pycdlib
from PIL import ImageFont

from build_sc3_full import copy_range
from build_sc3_pilot import ROOT, STOCK_SIZE, View, disc_hashes
from sc3_movie_audio import FONTS, ISO, entries, inspect
from sc3_movie_renderer import CODE, STATE, compile_tracks, install, verify, subtitle_layout
from sc3_movie_frame import MovieFrames
from scda_movie_subtitles import up

BASE_SHA = '29a8102eb04b1f2adfae045e1371367b5f8a56d9b71f4e5175b9e8a48e6e61c8'
RESOURCE = '/SC3_OFF.ELF'
SCRIPTS = ROOT/'translation/movie_v006'
SILENT_STORY = '09_seoultwo_outro'


def sources(stream):
    movies, pictures, silent = {}, {}, []
    for name, view, entry, owner in entries(stream):
        if owner!='SC3_OFF' or name.startswith('movieteaser_'):
            continue
        meta,_ = inspect(view,entry)
        if name==SILENT_STORY:
            if meta['frames']!=796 or meta['tracks']!=1:
                raise ValueError('Unexpected Seoul evacuation clip')
            silent.append(name)
            continue
        if not meta['tracks']:
            continue
        cues=json.loads((SCRIPTS/(name+'.json')).read_text('utf-8'))
        if not cues or any(not c['en_reference'].strip() or not c['zh'].strip() for c in cues):
            raise ValueError('Missing movie speech in '+name)
        last=0
        for cue in cues:
            a,b=cue['start_ms'],cue['end_ms']
            if not (type(a)==type(b)==int and last<=a<b<=math.ceil(meta['frames']/meta['fps']*1000)):
                raise ValueError(f'Invalid subtitle time: {name} at {a}')
            last=b
        movies[name]=meta,cues
        if name in ('01_lighthouse_intro','01stealthbasic'):
            pictures[name]=MovieFrames(view,entry)
    if (sum(m['width']==608 for m,c in movies.values()),len(movies),silent)!=(9,22,[SILENT_STORY]):
        raise ValueError('Unexpected single-player movie coverage')
    if set(movies)!={p.stem for p in SCRIPTS.glob('*.json')}:
        raise ValueError('Unexpected translation files in the movie directory')
    return movies,pictures


def disc_edits(fs,source,patched):
    iso=fs.get_record(iso_path=RESOURCE+';1')
    udf=fs.get_record(udf_path=RESOURCE)
    address,size=iso.extent_location()*2048,iso.get_data_length()
    if (address,size)!=(884*2048,7730644) or udf.get_data_length()!=size:
        raise ValueError('Unexpected single-player executable extent')
    if not size<=len(patched)<=5000*2048-address or any(source.read(address+size,len(patched)-size)):
        raise ValueError('Subtitle data exceeds the zero-filled space before sector 5000')
    root=iso.parent
    root_address=root.extent_location()*2048
    listing=source.read(root_address,root.get_data_length())
    index=0
    while index<len(listing):
        n=listing[index]
        if not n:
            index=up(index+1,2048)
            continue
        record=listing[index:index+n]
        if record[33:33+record[32]]==b'SC3_OFF.ELF;1':
            break
        index+=n
    else:
        raise ValueError('Missing ISO9660 entry')
    both=lambda size:struct.pack('<I',size)+struct.pack('>I',size)
    if record[2:10]!=both(address//2048) or record[10:18]!=both(size):
        raise ValueError('ISO9660 extent/length mismatch')
    before=udf.record()
    udf_address=udf.orig_extent_loc*2048
    if len(udf.alloc_descs)!=1 or udf.alloc_descs[0].extent_length!=size or source.read(udf_address,len(before))!=before:
        raise ValueError('Unexpected UDF record')
    udf.info_len=len(patched)
    udf.alloc_descs[0].extent_length=len(patched)
    udf.log_block_recorded+=(up(len(patched),2048)-up(size,2048))//2048
    after=udf.record()
    if len(before)!=len(after):
        raise ValueError('UDF descriptor length changed')
    return {address:patched,root_address+index+10:both(len(patched)),udf_address:after}


def check_file(path,elf):
    fs=pycdlib.PyCdlib()
    fs.open(str(path))
    try:
        for flag,target in [('iso_path',RESOURCE+';1'),('udf_path',RESOURCE)]:
            with fs.open_file_from_iso(**{flag:target}) as f:
                if f.read()!=elf:
                    raise ValueError(f'{flag} reads an incorrect single-player executable')
        if fs.get_record(iso_path=RESOURCE+';1').extent_location()!=884:
            raise ValueError('Single-player executable start moved')
    finally:
        fs.close()


def build(output):
    pending=output.with_suffix('.iso.incomplete')
    receipt=output.with_suffix('.json')
    if any(p.exists() for p in (output,pending,receipt)):
        raise FileExistsError('Choose a new output path')
    font_path=FONTS/'NotoSansSC-Medium-500.ttf'
    fonts={w:ImageFont.truetype(str(font_path),size) for w,size in ((640,24),(608,19))}
    if fonts[640].getname()!=('Noto Sans SC','Medium'):
        raise ValueError('Unexpected movie typeface')
    with ISO.open('rb') as source:
        if ISO.stat().st_size!=STOCK_SIZE:
            raise ValueError('Incorrect v005 size')
        movies,frames=sources(source)
        payload,xtable,tracks,glyphs=compile_tracks(movies,fonts)
        fs=pycdlib.PyCdlib()
        fs.open(str(ISO))
        try:
            with fs.open_file_from_iso(iso_path=RESOURCE+';1') as f:
                original=f.read()
            elf,labels,code,end=install(original,payload,xtable)
            verify(movies,fonts,labels,code,payload)
            edits=sorted(disc_edits(fs,View(source,0,STOCK_SIZE),elf).items())
        finally:
            fs.close()
        # Take one preview per resolution from a real frame inside a spoken cue.
        previews=ROOT/'work/movie_v006'
        previews.mkdir(parents=True,exist_ok=True)
        for name,frame_source in frames.items():
            meta,cues=movies[name]
            at=86000 if meta['width']==640 else 21000
            cue=min(cues,key=lambda c:abs((c['start_ms']+c['end_ms'])//2-at))
            frame=int((cue['start_ms']+cue['end_ms'])/2000*meta['fps'])
            picture=frame_source.picture(frame)
            _,positions=subtitle_layout(cue['zh'],fonts[meta['width']],*picture.size)
            bitmap=picture.load()
            for x,y,_,mask in positions:
                for row,col in zip(*mask.nonzero()):
                    value=255 if mask[row,col]==2 else 0
                    bitmap[x+int(col),y+int(row)]=(value,value,value)
            picture.save(previews/(name+'_zh.png'))
        spans=[(pos,pos+len(data)) for pos,data in edits]
        baseline,unchanged=disc_hashes(source,spans)
        if baseline!=BASE_SHA:
            raise ValueError('Image differs from the hardware-tested v005')
        with pending.open('xb') as out:
            for pos,data in edits:
                copy_range(source,out,out.tell(),pos-out.tell())
                out.write(data)
            copy_range(source,out,out.tell(),STOCK_SIZE-out.tell())
            out.flush()
            os.fsync(out.fileno())
    with pending.open('rb') as out:
        if pending.stat().st_size!=STOCK_SIZE:
            raise ValueError('DVD image length changed')
        digest,same=disc_hashes(out,spans)
        if same!=unchanged:
            raise ValueError('Unexpected changes outside the program and its two file-length records')
        for pos,data in edits:
            out.seek(pos)
            if out.read(len(data))!=data:
                raise ValueError('Disc readback differs from the planned bytes')
    check_file(pending,elf)
    result=dict(status='offline_verified',runtime_tested=False,image=output.name,sha256=digest,
        bytes=STOCK_SIZE,baseline=ISO.name,baseline_sha256=BASE_SHA,
        single_player_stories_reviewed=14,story_tracks=13,training_tracks=9,
        non_dialogue_story=SILENT_STORY,trailers_excluded=True,movies=len(tracks),
        cues=sum(len(t['cues']) for t in tracks.values()),unique_glyph_bitmaps=glyphs,
        payload_bytes=len(payload),heap_before=hex(CODE),heap_after=hex(end),resident_bytes=end-CODE,
        unchanged_range_sha256=unchanged,elf_sha256=hashlib.sha256(elf).hexdigest(),
        elf_lba=884,elf_original_bytes=len(original),elf_bytes=len(elf),
        filesystems=['ISO9660','UDF'],original_movie_and_audio_bytes_identical=True,
        instruction_test_movies=len(tracks),all_cues_pixel_checked=True,
        font=font_path.name,tracks=tracks)
    tmp=receipt.with_suffix('.json.incomplete')
    with tmp.open('x',encoding='utf-8') as f:
        json.dump(result,f,ensure_ascii=False,indent=2)
        f.write('\n')
    pending.rename(output)
    tmp.rename(receipt)
    print(output.name,digest,result['movies'],result['cues'],flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'build/SC3_US_zhCN_v006.iso')
    build(parser.parse_args().output)
