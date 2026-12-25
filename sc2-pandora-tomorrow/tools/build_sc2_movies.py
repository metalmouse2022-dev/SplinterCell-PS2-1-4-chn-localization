"""Add bilingual cue tables to v007 without re-encoding any PSS picture or audio."""
import argparse
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path
from types import FunctionType

import pycdlib

from sc2_disc import ROOT, SIZE, catalog, sha
from sc2_movie_audio import ISO, WORK
from sc2_movie_player import ARCHIVES, install, install_intro
from build_sc2_boot_fix import STEP, exe_from_disc
from build_sc2_full import overlay
from check_sc2_wide import startup_checks

sys.path.insert(0, str(ROOT.parent / 'sc1-splinter-cell/tools'))
from sc1_movie_tracks import compile_track, cue_layout, font_for, layout, verify_track

SOURCE_SHA='ff9663c1d62ecdf0bdfe49d83a669cd23a805918e3d9e2c079f37d169d0e593f'
TRACKS=ROOT/'translation/movie_v008'


def sc2_layout(name,meta,cue):
    if name.endswith('_WNM'):
        # The news crawler ends above the lower letterbox. Push the second
        # baseline down enough for a two-line caption to clear the crawler.
        return layout(cue['zh'],font_for(640),640,meta['height']+16)
    return cue_layout(name,meta,cue)


def compile_cues():
    movies=json.loads((WORK/'inventory.json').read_text(encoding='utf8'))
    decisions={m['name']:m for m in movies if (m['name'].startswith('NTSC_') or m['name']=='INTRO')}
    sources={p.stem:p for p in TRACKS.glob('*.json')}
    if sources.keys()!=decisions.keys():
        raise ValueError(f'Missing decisions: {decisions.keys()-sources.keys()}, unknown tracks: {sources.keys()-decisions.keys()}')
    from sc1_movie_tracks import read_overlay
    compile_sc2=FunctionType(compile_track.__code__,dict(compile_track.__globals__,cue_layout=sc2_layout))
    verify_sc2=FunctionType(verify_track.__code__,dict(verify_track.__globals__,cue_layout=sc2_layout))
    blocks,summary={},{}
    for name,p in sorted(sources.items()):
        script=json.loads(p.read_text(encoding='utf8'))
        if script['name']!=name:
            raise ValueError(f'Incorrect cue identity {p}')
        if not script['cues']:
            summary[name]=dict(cues=0,reason=script['reason'])
            continue
        meta=decisions[name]
        block,rows=compile_sc2(meta,script)
        verify_sc2(meta,script,block,rows)
        if name.endswith('_WNM'):
            for row in rows:
                if read_overlay(block,row['frames'][0],640,448)[:379].any():
                    raise ValueError('Subtitle overlaps the news crawler: '+name)
        blocks[name]=block
        summary[name]=dict(cues=len(rows),first=rows[0],last=rows[-1],source_sha256=sha(p.read_bytes()))
    return movies,blocks,summary


def place_blocks(disc,fp,blocks):
    spans=[]
    for name in ARCHIVES:
        rec=disc.get_record(iso_path=f'/{name};1')
        root=rec.extent_location()*2048
        length=rec.get_data_length()
        def read(p,n):
            fp.seek(root+p)
            return fp.read(n)
        last=max(m.offset+m.size for m in catalog(read,length).values())
        if length-last!=65536 or any(read(last,length-last)):
            raise ValueError('Expected the unclaimed zero tail of '+name)
        spans.append([name,root,(last+63)&~63,length])
    reference={}
    writes=[]
    compressed={name:zlib.compress(data,9) for name,data in blocks.items()}
    for name in sorted(blocks,key=lambda n:-len(compressed[n])):
        stream=compressed[name]
        pack=stream.ljust((len(stream)+63)&~63,b'\0')
        for span in spans:
            owner,base,at,end=span
            if at+len(pack)<=end:
                break
        else:
            raise ValueError('The subtitle blocks do not fit verified disc padding')
        span[2]+=len(pack)
        writes.append((base+at,pack))
        reference[name]=dict(archive=owner,offset=at,stored=len(pack),raw=len(blocks[name]),
                             width=640,height=448,iso_offset=base+at,sha256=sha(blocks[name]))
    return reference,writes


def read_launcher_and_metadata(disc,fp,new_size):
    name='SLUS_209.58;1'
    record=disc.get_record(iso_path='/'+name)
    start=record.extent_location()*2048
    old_size=record.get_data_length()
    fp.seek(start)
    old=fp.read(old_size)
    if not old_size<new_size<=old_size+4096 or any(fp.read(new_size-old_size)):
        raise ValueError('Intro extension overlaps occupied disc bytes')
    sector=record.parent.extent_location()*2048
    fp.seek(sector)
    raw=fp.read(record.parent.get_data_length())
    p=0
    while p<len(raw):
        n=raw[p]
        if not n:
            p=(p//2048+1)*2048
            continue
        if raw[p+33:p+33+raw[p+32]]==name.encode('ascii'):
            break
        p+=n
    else:
        raise ValueError('No launcher in the ISO9660 directory')
    both=lambda n:struct.pack('<I',n)+struct.pack('>I',n)
    if raw[p+2:p+18]!=both(start//2048)+both(old_size):
        raise ValueError('Incorrect ISO9660 extent or size')
    udf=disc.get_record(udf_path='/SLUS_209.58')
    at=udf.orig_extent_loc*2048
    before=udf.record()
    fp.seek(at)
    if len(udf.alloc_descs)!=1 or udf.info_len!=old_size or fp.read(len(before))!=before:
        raise ValueError('Incorrect UDF launcher file entry')
    udf.set_data_length(new_size)
    udf.log_block_recorded=(new_size+2047)//2048
    return start,old,[(sector+p+10,both(new_size)),(at,udf.record())]


def build(output):
    if output.exists() or output.with_suffix('.json').exists():
        raise FileExistsError(output)
    movies,blocks,summary=compile_cues()
    intro=blocks.pop('INTRO')
    elf_at,old_elf=exe_from_disc(ISO,True)
    disc=pycdlib.PyCdlib()
    disc.open(str(ISO))
    try:
        with disc.open_file_from_iso(iso_path='/SLUS_209.58;1') as fp:
            launcher,launch_labels,launch_code,launch_info=install_intro(fp.read(),intro)
        with ISO.open('rb') as fp:
            directory,writes=place_blocks(disc,fp,blocks)
            launch_at,_,meta=read_launcher_and_metadata(disc,fp,len(launcher))
    finally:
        disc.close()
    elf,labels,code,boot=install(old_elf,directory)
    startup_checks(elf,boot)
    from check_sc2_movies import verify
    verify(directory,blocks,labels,code,intro,launch_labels,launch_code)
    writes.extend([(elf_at,elf),(launch_at,launcher),*meta])
    output.parent.mkdir(parents=True,exist_ok=True)
    pending=output.with_suffix('.iso.partial')
    src_hash,out_hash=hashlib.sha256(),hashlib.sha256()
    with ISO.open('rb') as fp,pending.open('xb') as dst:
        for at in range(0,SIZE,STEP):
            data=bytearray(fp.read(min(STEP,SIZE-at)))
            src_hash.update(data)
            overlay(data,at,writes)
            out_hash.update(data)
            dst.write(data)
    if src_hash.hexdigest()!=SOURCE_SHA:
        raise ValueError('Incorrect full-disc source fingerprint')
    with pending.open('rb') as fp:
        if hashlib.file_digest(fp,'sha256').hexdigest()!=out_hash.hexdigest():
            raise ValueError('Final image fingerprint differs')
        for m in movies:
            fp.seek(m['offset'])
            if sha(fp.read(m['size']))!=m['sha256']:
                raise ValueError('Original PSS changed: '+m['path'])
        for name,d in directory.items():
            fp.seek(d['iso_offset'])
            if zlib.decompress(fp.read(d['stored']))!=blocks[name]:
                raise ValueError('Cue block failed final readback')
    if exe_from_disc(pending,True)!=(elf_at,elf):
        raise ValueError('SC2A.ELF failed both directory checks')
    disc=pycdlib.PyCdlib()
    disc.open(str(pending))
    try:
        for path in (dict(iso_path='/SLUS_209.58;1'),dict(udf_path='/SLUS_209.58')):
            with disc.open_file_from_iso(**path) as fp:
                if fp.read()!=launcher:
                    raise ValueError('Launcher failed directory readback')
    finally:
        disc.close()
    info=dict(version='v008',source_sha256=SOURCE_SHA,iso_sha256=out_hash.hexdigest(),iso_bytes=SIZE,
              launcher=launch_info,boot=boot,tracks=summary,storage=directory,
              original_pss_verified=len(movies),runtime_tested=False)
    output.with_suffix('.json').write_text(json.dumps(info,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    pending.rename(output)
    print(output.name,info['iso_sha256'],flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'build/SC2_US_zhCN_v008.iso')
    build(parser.parse_args().output)
