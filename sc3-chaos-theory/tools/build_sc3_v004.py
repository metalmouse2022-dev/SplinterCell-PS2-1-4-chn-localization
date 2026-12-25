"""Build the SC3 single-player compact-font test from v003 without intermediate ISOs."""
import argparse
import json
import os
import struct
import uuid
from pathlib import Path

from build_sc3_full import SOLO,copy_range,hash_file
from build_sc3_pilot import CHDMAN,MEMBER_SHA,STOCK_SIZE,View,disc_extent,disc_hashes,read_catalog
from sc3_inventory import CHD,OUT,ROOT,Disc,decode,number,sha
from sc3_review import rows,readj
from sc3_compact_solo import SmallFonts
from sc3_startup_spacing import space_launcher
from build_scda_font_capacity import verify_lin
from build_scda_glyph_probe import pack_lin

SOURCE='af182bce2b009cf8b691f306e9b516334e60fec1f7039ef0c1e60346c2887516'


def stock_font_template():
    scratch=ROOT/'work/v003_loading'/('sample_'+uuid.uuid4().hex+'.bin')
    scratch.parent.mkdir(exist_ok=True,parents=True)
    try:
        disc=Disc(CHD,CHDMAN,scratch);umd=disc.files['OFF_LINS.UMD']
        def read(off,n):return disc.read(umd.offset+off,n)
        cat=read_catalog(read,umd.size)
        entry=next(e for e in cat.lins if e.name==r'System\menu.lin')
        data=read(entry.offset,entry.size)
        if sha(data)!=MEMBER_SHA[entry.name]:raise ValueError('Different source menu')
        return decode(data)
    finally:scratch.unlink(missing_ok=True)


def build(base,path):
    report=path.with_suffix('.json')
    pending=path.with_suffix('.iso.incomplete')
    if any(p.exists() for p in (path,report,pending)):raise FileExistsError('Choose a new output')
    if hash_file(base)!=SOURCE:raise ValueError('Unexpected input image')
    umd,size=disc_extent(base)
    tm={r['en']:r['zh'] for r in rows(ROOT/'translation/译文库.jsonl')}
    worker=SmallFonts(stock_font_template(),tm,readj(OUT/'sources.json'))
    indices=readj(OUT/'locations.json')
    members={}
    # Each stream edit contains a short generated prefix and an optional tail
    # copied from the source. Coordinates always refer to the immutable v003.
    edits=[]
    with base.open('rb') as stream:
        stream.seek(388*2048);exe=stream.read(1013972)
        stream.seek(8402*2048);atlas=stream.read(213184)
        launch=space_launcher(exe,atlas)
        for i in range(0,len(exe),4):
            if launch[i:i+4]!=exe[i:i+4]:edits.append((388*2048+i,4,launch[i:i+4],0,0))
        view=View(stream,umd,size);cat=read_catalog(view.read,size)
        for e in cat.lins:
            if not SOLO.fullmatch(e.name.split('\\')[-1]):continue
            raw=view.read(e.offset,e.size)
            common,details=worker.rebuild(decode(raw),indices[e.name])
            payload=pack_lin(raw,common)
            verify_lin(raw,payload,common)
            if len(payload)>e.size:raise ValueError(f'Cannot retain original slot: {e.name}')
            start=umd+e.offset;cut=number(raw,8)
            edits.append((start,e.size,payload[:number(payload,8)],start+cut,len(raw)-cut))
            edits.append((umd+cat.offset+e.directory_at+4,4,struct.pack('<I',len(payload)),0,0))
            details.update(bytes=len(payload),sha256=sha(payload))
            members[e.name]=details
            print(e.name,details['compact_font_bytes'],len(payload)-e.size,flush=True)
        if len(members)!=33:raise ValueError('Unexpected single-player LIN count')
        edits.sort()
        spans=[(start,start+length) for start,length,*_ in edits]
        with pending.open('xb') as out:
            for start,length,prefix,tail,remaining in edits:
                if out.tell()>start:raise ValueError('Overlapping writes')
                copy_range(stream,out,out.tell(),start-out.tell())
                out.write(prefix)
                if remaining:copy_range(stream,out,tail,remaining)
                out.write(b'\0'*(start+length-out.tell()))
            copy_range(stream,out,out.tell(),STOCK_SIZE-out.tell())
            out.flush();os.fsync(out.fileno())
        with pending.open('rb') as result:
            hash_result,outside=disc_hashes(result,spans)
            hash_source,expected=disc_hashes(stream,spans)
            if hash_source!=SOURCE or outside!=expected:raise ValueError('Unrelated disc bytes changed')
            result.seek(388*2048)
            if result.read(len(exe))!=launch:raise ValueError('Startup instruction readback failed')
            saved=View(result,umd,size);newcat=read_catalog(saved.read,size)
            for old,new in zip(cat.entries,newcat.entries,strict=True):
                if (old.name,old.offset,old.flags)!=(new.name,new.offset,new.flags):
                    raise ValueError('UMD member location changed')
                if old.name in members:
                    if new.size!=members[old.name]['bytes'] or sha(saved.read(new.offset,new.size))!=members[old.name]['sha256']:
                        raise ValueError('Saved member differs')
                elif old.size!=new.size:raise ValueError('Unrelated member changed size')
    disc_extent(pending,members)
    receipt=dict(image=path.name,sha256=hash_result,stock_v003_sha256=hash_source,
                 bytes=STOCK_SIZE,unchanged_regions_sha256=outside,changed_lins=len(members),
                 unchanged_UMD_members=904-len(members),visible_text_count=len(tm),
                 startup_gap_pixels=2,ui_font_px=12,maximum_page=[256,256],
                 runtime_tested=False,filesystems=['ISO9660','UDF'],members=members)
    tmp=report.with_suffix('.json.incomplete')
    with tmp.open('x',encoding='utf-8') as f:json.dump(receipt,f,ensure_ascii=False,indent=2)
    pending.rename(path);tmp.rename(report)
    print('Verified',path,hash_result,flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,default=ROOT/'build/SC3_US_zhCN_v003.iso')
    parser.add_argument('--output',type=Path,default=ROOT/'build/SC3_US_zhCN_v004.iso')
    args=parser.parse_args()
    build(args.base,args.output)
