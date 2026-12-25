"""Build a font repair, changing only SC2A and the COMMON.LIN font data."""
import argparse
import hashlib
import json
import os
import struct
from contextlib import nullcontext
from pathlib import Path

import pycdlib

from sc2_disc import ROOT, SIZE, catalog, sha
from sc2_fixed_font import pack_fixed
from sc2_gamefont import lin_decode
from sc2_font_pages import BANKS, FONTS, GLYPHS, PAGE_BYTES, PIXELS, V004_ELF, late_pages, patch_elf, retile
from build_sc2_boot_fix import STEP, exe_from_disc
from build_sc2_full import overlay
from check_sc2_font_pages import verify

BASE_SHA='9ec1a2653b3a255092d777d8714196bc7e6cfeef35d46e89618962fe8d8f58cf'
COMMON_SHA='80af98d454a1a06822484daebe41192aa379d6f2409f04d40bfb971209f3f75b'
V005_SHA='2b9100d6d298791aefc53199e307bd4d98bc096c363df43640b42af80d80701e'
V005_ELF='ee9ac60049cc614f91761720462f29ab3cc5aae04492954d4cb7207c250b84f4'
V005_COMMON='a2f76c9bda3d00a65f8a515f622c3c5d66f7044b592c129e020171f21d643d4b'
BOOT=dict(copy_bytes=12416,source=0x447a80,destination=0x1f3cf80)


def common_from_disc(path, udf=False):
    disc=pycdlib.PyCdlib()
    disc.open(str(path))
    try:
        args={'udf_path':'/SW_N.img'} if udf else {'iso_path':'/SW_N.IMG;1'}
        record=disc.get_record(**args)
        with disc.open_file_from_iso(**args) as fp:
            size=fp.seek(0,2)
            def read(p,n):
                fp.seek(p)
                return fp.read(n)
            item=catalog(read,size)['COMMON.LIN']
            return record.inode.extent_location()*2048,item,read(item.offset,item.size)
    finally:
        disc.close()


def recover_v004_common(raw):
    """Recover every original glyph from the preserved v004 EE snapshot."""
    import sys
    import zlib

    helper_dir = os.environ.get('PCSX2_STATE_HELPER_DIR', '').strip()
    if not helper_dir:
        raise RuntimeError('Set PCSX2_STATE_HELPER_DIR to the directory containing oz_read_state.py.')
    sys.path.insert(0, helper_dir)
    from oz_read_state import component

    ee=component(ROOT/'backup/work/v004_flicker/slot1.p2s','eeMemory.bin')
    raw=bytearray(raw)
    for name,start in zip(BANKS,(0x71ac40,0x75ac50),strict=True):
        end=FONTS[name][3]
        packed=zlib.compress(ee[start:start+PIXELS],9)
        raw[end-PAGE_BYTES:end]=(struct.pack('<4sIII',b'S2CN',len(packed),512,PIXELS)+packed).ljust(PAGE_BYTES,b'\0')
    if sha(raw)!='a4303fd72dac6d51dafb863b76771c5c8ccae5cf0c64ab06890954b46495c1ae':
        raise ValueError('Recovered v004 font data differs from the v004 image')
    return raw


def build(source, output, v006=False):
    pending=output.with_suffix('.iso.partial')
    receipt=output.with_suffix('.json')
    if any(p.exists() for p in (output,receipt)):
        raise FileExistsError('Choose a new filename')
    offset,old_elf=exe_from_disc(source)
    img,member,packed=common_from_disc(source)
    base_sha,elf_sha,common_sha=(V005_SHA,V005_ELF,V005_COMMON) if v006 else (BASE_SHA,V004_ELF,COMMON_SHA)
    if source.stat().st_size!=SIZE or sha(old_elf)!=elf_sha or sha(packed)!=common_sha:
        raise ValueError('Expected the specified verified source disc')
    old=lin_decode(packed)
    if v006:
        reference=(ROOT/'backup/work/v005_freeze/SC2A.v004.elf').read_bytes()
        elf,raw=late_pages(old_elf,reference,old)
        verify(elf,reference,raw,recover_v004_common(old),BOOT,late=True)
    else:
        raw,coords,_=retile(old,old_elf)
        elf=patch_elf(old_elf,coords)
        verify(elf,old_elf,raw,old,BOOT)
    # A complete candidate from an interrupted verification can be checked
    # in place. Its full digest must still match the recomposed source.
    existing=pending.is_file()
    new=common_from_disc(pending)[2] if existing else pack_fixed(packed,raw)
    if len(new)>len(packed) or lin_decode(new)!=raw:
        raise ValueError('Font package exceeds its allocation or failed readback')
    edits=[(offset,elf),(img+member.record+24,struct.pack('<II',len(new),len(new))),
           (img+member.offset,new)]
    before,after=hashlib.sha256(),hashlib.sha256()
    output.parent.mkdir(parents=True,exist_ok=True)
    with source.open('rb') as src,(nullcontext() if existing else pending.open('xb')) as dst:
        for start in range(0,SIZE,STEP):
            n=min(SIZE-start,STEP)
            buf=bytearray(src.read(n))
            if len(buf)!=n:
                raise EOFError('Incomplete input')
            before.update(buf)
            overlay(buf,start,edits)
            after.update(buf)
            if dst is not None:
                dst.write(buf)
        if dst is not None:
            dst.flush()
            os.fsync(dst.fileno())
    if before.hexdigest()!=base_sha:
        raise ValueError('Unexpected source image hash')
    with pending.open('rb') as fp:
        digest=hashlib.file_digest(fp,'sha256').hexdigest()
    if digest!=after.hexdigest() or exe_from_disc(pending,True)!=(offset,elf):
        raise ValueError('Reopened executable or final image differs')
    for udf in (False,True):
        start,item,actual=common_from_disc(pending,udf)
        if ((start,item.offset,item.size,item.raw_size)!=(img,member.offset,len(new),len(new))
                or actual!=new or lin_decode(actual)!=raw):
            raise ValueError('Reopened COMMON.LIN differs')
    info=dict(version='v006' if v006 else 'v005',iso_bytes=SIZE,iso_sha256=digest,source_iso_sha256=base_sha,
              elf_sha256=sha(elf),common_sha256=sha(new),common_raw_sha256=sha(raw),
              common_bytes=len(new),source_common_bytes=len(packed),native_texture=[256,256],
              bytes_per_upload=PAGE_BYTES,wide_glyphs_checked=GLYPHS,legacy_pages_checked=2,
              distinct_chinese_pages=6,checked_filesystems=['ISO9660','UDF'],
              v004_loader_restored=v006,runtime_tested=False)
    receipt.write_text(json.dumps(info,indent=2)+'\n',encoding='utf8')
    pending.rename(output)
    print(output,digest,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--v006',action='store_true',help='Use the recovered v004 loader and create font views during drawing')
    args=parser.parse_args()
    version=6 if args.v006 else 5
    source=args.source or ROOT/f'build/SC2_US_zhCN_v{version-1:03d}.iso'
    output=args.output or ROOT/f'build/SC2_US_zhCN_v{version:03d}.iso'
    build(source,output,args.v006)
