"""Build one cooked PS2 US pilot ISO directly from the stock CHD."""
import shutil
import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pycdlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / 'sc4-double-agent' / 'tools'))
from build_scda_playtest_iso import View
from repack_scda_off_lins import read_catalog
from sc3_pilot_resources import MENU, LIGHT, build_member, sha

STOCK_SHA = '5172b4678acff8696b3730dba290530c4634bf0143e9f012a187b3cbad15a234'
STOCK_SIZE = 4429250560
MEMBER_SHA = {MENU:'32b347a739056ef51b749c5a569a423f28c4e9abe9ce8002f8143610519374bd',
              LIGHT:'d2b11cb6b23b1835fc6b5f1adaf9cc6c395867197953378b8fc7e56fcfddb228'}
LIB = Path(os.environ.get('SC_ASSETS_DIR', ROOT.parent / 'external_assets'))
CHDMAN = Path(os.environ.get('CHDMAN_EXE', shutil.which('chdman') or str(LIB / 'tools/chdman.exe')))
FONT = Path(os.environ.get('SC_FONT_FUSION12', LIB / 'fonts/Fusion-Pixel_12px_等宽_简体.ttf'))
CHUNK = 8*1024*1024


def build_input(name):
    current = ROOT/'build'/name
    archived = ROOT/'backup'/'build'/name
    return archived if not current.is_file() and archived.is_file() else current


def disc_hashes(stream, spans):
    image = hashlib.sha256()
    untouched = hashlib.sha256()
    pos = 0
    for start,stop in [*spans,(STOCK_SIZE,STOCK_SIZE)]:
        if not pos<=start<=stop<=STOCK_SIZE:
            raise ValueError('Invalid or overlapping write extent')
        stream.seek(pos)
        for end,shared in ((start,True),(stop,False)):
            while pos<end:
                part = stream.read(min(CHUNK,end-pos))
                if not part:
                    raise EOFError('Truncated input ISO')
                image.update(part)
                if shared:
                    untouched.update(part)
                pos+=len(part)
    return image.hexdigest(),untouched.hexdigest()


def disc_extent(path, expected=None):
    iso=pycdlib.PyCdlib()
    iso.open(str(path))
    try:
        opts=({'iso_path':'/OFF_LINS.UMD;1'},{'udf_path':'/off_lins.umd'})
        record=iso.get_record(**opts[0])
        base=record.extent_location()*2048
        size=record.get_data_length()
        if base!=17161*2048 or size!=1545605637:
            raise ValueError('Different source disc layout')
        for option in opts:
            if iso.get_record(**option).get_data_length()!=size:
                raise ValueError('Unexpected UMD extent length')
            with iso.open_file_from_iso(**option) as member:
                def read(offset,length):
                    member.seek(offset)
                    return member.read(length)
                catalog=read_catalog(read,size)
                if len(catalog.entries)!=904 or len(catalog.lins)!=52:
                    raise ValueError('Unexpected UMD directory')
                if expected:
                    for entry in catalog.lins:
                        if entry.name in expected and sha(read(entry.offset,entry.size))!=expected[entry.name]['sha256']:
                            raise ValueError(f'Filesystem returned wrong LIN: {entry.name}')
        return base,size
    finally:
        iso.close()


def build(chd, output, resume):
    pending=output.with_suffix('.iso.incomplete')
    cue=output.with_suffix('.source.cue')
    report=output.with_suffix('.json')
    if output.exists() or report.exists() or cue.exists() or (pending.exists() and not resume):
        raise FileExistsError('Please use an unused output name')
    output.parent.mkdir(parents=True,exist_ok=True)
    if not resume:
        try:
            subprocess.run([CHDMAN,'extractcd','-i',chd,'-o',cue,'-ob',pending],check=True)
            if 'TRACK 01 MODE1/2048' not in cue.read_text(encoding='ascii',errors='replace'):
                raise ValueError('CHD did not produce a cooked MODE1/2048 track')
        finally:
            cue.unlink(missing_ok=True)
    if pending.stat().st_size!=STOCK_SIZE:
        raise ValueError('Wrong cooked image length')
    base,size=disc_extent(pending)
    ledger=json.loads((ROOT/'translation/灯塔小样_v001.json').read_text(encoding='utf-8'))
    info={}
    writes=[]
    with pending.open('r+b') as f:
        view=View(f,base,size)
        cat=read_catalog(view.read,size)
        for entry in cat.lins:
            if entry.name not in MEMBER_SHA:
                continue
            stock=view.read(entry.offset,entry.size)
            if sha(stock)!=MEMBER_SHA[entry.name]:
                raise ValueError(f'Different stock member: {entry.name}')
            payload,details=build_member(stock,entry.name,ledger,FONT)
            if len(payload)>entry.size:
                raise ValueError(f'Pilot no longer fits stock slot: {entry.name}')
            info[entry.name]=details
            writes.append((base+entry.offset,payload.ljust(entry.size,b'\0')))
            writes.append((base+cat.offset+entry.directory_at+4,struct.pack('<I',len(payload))))
        if set(info)!=set(MEMBER_SHA):
            raise ValueError('Missing pilot member')
        writes.sort()
        spans=[(p,p+len(data)) for p,data in writes]
        original,unchanged=disc_hashes(f,spans)
        if original!=STOCK_SHA:
            raise ValueError('The cooked source does not match the stock disc SHA-256')
        for pos,data in writes:
            f.seek(pos)
            f.write(data)
        f.flush()
        os.fsync(f.fileno())
        for pos,data in writes:
            f.seek(pos)
            if f.read(len(data))!=data:
                raise ValueError('Physical readback failed')
        image_hash,after=disc_hashes(f,spans)
        if after!=unchanged:
            raise ValueError('Bytes outside the four pilot write ranges differ from stock')
        saved=read_catalog(view.read,size)
        for old,new in zip(cat.entries,saved.entries,strict=True):
            expected_size=info.get(old.name,{}).get('bytes',old.size)
            if (old.name,old.offset,old.flags,expected_size)!=(new.name,new.offset,new.flags,new.size):
                raise ValueError('Unexpected catalog change')
    disc_extent(pending,info)
    receipt=dict(status='offline_verified',game='SLUS_211.37 NTSC 1.02',image=output.name,
                 iso_bytes=STOCK_SIZE,stock_iso_sha256=original,iso_sha256=image_hash,
                 unchanged_sha256=unchanged,verified_unmodified_bytes=STOCK_SIZE-sum(b-a for a,b in spans),
                 write_ranges=spans,UMD_members=904,unchanged_members=902,modified_members=info,
                 checked_filesystems=['ISO9660','UDF'],runtime_tested=False)
    report_tmp=report.with_suffix('.json.incomplete')
    with report_tmp.open('x',encoding='utf-8') as fp:
        json.dump(receipt,fp,ensure_ascii=False,indent=2)
        fp.write('\n')
    pending.rename(output)
    report_tmp.rename(report)
    print(output, image_hash)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,default=ROOT/'build/SC3_US_zhCN_v001.iso')
    cli.add_argument('--chd',type=Path,default=ROOT/'1673175307.chd')
    cli.add_argument('--use-extracted',action='store_true',help='Use a verified, pristine .iso.incomplete from extractcd')
    args=cli.parse_args()
    build(args.chd,args.output,args.use_extracted)
