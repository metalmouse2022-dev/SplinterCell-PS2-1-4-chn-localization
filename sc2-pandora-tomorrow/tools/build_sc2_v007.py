"""Keep all COMMON.LIN compressed blocks within the game's 16 KiB limit."""
import argparse
import hashlib
import json
import struct
import zlib
from pathlib import Path

from sc2_disc import ROOT, SIZE, sha
from sc2_boot import assemble
from sc2_font_pages import BANKS, CARRIER, CODE, FONTS, MAP, PAGE_BYTES, PIXELS
from sc2_gamefont import lin_decode
from build_sc2_full import overlay
from build_sc2_boot_fix import STEP, exe_from_disc
from build_sc2_font_fix import BOOT, COMMON_SHA, common_from_disc, recover_v004_common
from check_sc2_font_pages import verify


SOURCE_SHA='30cb4cf9f696125dacfeff5f4377ed761183c58ff5dce09544ab250e3e6bf236'
SOURCE_ELF='9817f235397fc85c5550cef2dbbe750d44d2a0d4e4c05389eed76c13f9817401'
COMMON_AT=0x2400


def fix(elf, common, original):
    raw=bytearray(lin_decode(common))
    for bank in BANKS:
        end=FONTS[bank][3]
        start=end-PAGE_BYTES
        magic,size,height,length=struct.unpack_from('<4sIII',raw,start)
        if (magic,height,length)!=(b'S2CN',512,PIXELS) or COMMON_AT+size>PAGE_BYTES:
            raise ValueError('Unexpected font header')
        compressed=raw[start+16:start+16+size]
        raw[start:start+4]=b'S2C7'
        raw[start+16:end]=bytes(PAGE_BYTES-16)
        new=start+COMMON_AT
        raw[new:new+size]=compressed
        if zlib.decompress(raw[new:new+size])!=zlib.decompress(compressed):
            raise ValueError('Relocated font stream differs')
    fixed=bytearray(elf)
    for offset,old,new in (
        (0x3bc,('lui','t5',0x4e43),('lui','t5',0x3743)),
        (0x448,('addiu','a2','t4',16),('addiu','a2','t4',COMMON_AT)),
    ):
        addr=CODE+offset
        p=CARRIER-MAP+offset
        if elf[p:p+4]!=assemble([old],addr):
            raise ValueError('Unexpected font loader instruction')
        fixed[p:p+4]=assemble([new],addr)
    p=q=0
    blocks=[]
    peak=0
    while p<len(original):
        size,n=struct.unpack_from('<II',original,p)
        old=original[p+8:p+8+n]
        desired=raw[q:q+size]
        updated=old if zlib.decompress(old)==desired else zlib.compress(desired,9)
        if len(updated)>0x4000:
            raise ValueError(f'Compressed input block exceeds 16 KiB at {q:#x}')
        peak=max(peak,len(updated))
        blocks.append(struct.pack('<II',size,len(updated))+updated)
        p+=8+n
        q+=size
    data=b''.join(blocks)
    if len(data)>len(original) or lin_decode(data)!=raw:
        raise ValueError('COMMON.LIN did not fit or failed round-trip')
    return bytes(fixed),data,raw,peak


def build(output):
    source=ROOT/'build/SC2_US_zhCN_v006.iso'
    work=ROOT/'backup/work/v006_exception'
    original=(work/'v004-common.lin').read_bytes()
    old_elf=(ROOT/'backup/work/v005_freeze/SC2A.v004.elf').read_bytes()
    if sha(original)!=COMMON_SHA or source.stat().st_size!=SIZE:
        raise ValueError('Invalid reference image data')
    at,elf=exe_from_disc(source)
    if sha(elf)!=SOURCE_ELF:
        raise ValueError('Unexpected source ELF')
    img,member,common=common_from_disc(source)
    fixed,packed,raw,peak=fix(elf,common,original)
    verify(fixed,old_elf,raw,recover_v004_common(lin_decode(common)),BOOT,late=True,src_offset=COMMON_AT)
    edits=[(at,fixed),(img+member.record+24,struct.pack('<II',len(packed),len(packed))),
           (img+member.offset,packed)]
    report=output.with_suffix('.json')
    if output.exists() or report.exists():
        raise FileExistsError(output)
    output.parent.mkdir(parents=True,exist_ok=True)
    pending=output.with_suffix('.iso.partial')
    source_hash,expected=hashlib.sha256(),hashlib.sha256()
    with source.open('rb') as src,pending.open('xb') as dst:
        for offset in range(0,SIZE,STEP):
            data=bytearray(src.read(min(STEP,SIZE-offset)))
            source_hash.update(data)
            overlay(data,offset,edits)
            expected.update(data)
            dst.write(data)
    if source_hash.hexdigest()!=SOURCE_SHA:
        raise ValueError('Unexpected full source ISO hash')
    with pending.open('rb') as fp:
        digest=hashlib.file_digest(fp,'sha256').hexdigest()
    if digest!=expected.hexdigest() or exe_from_disc(pending,True)!=(at,fixed):
        raise ValueError('Final image or ELF failed readback')
    for udf in (False,True):
        start,m,check=common_from_disc(pending,udf)
        if (start,m.offset,m.size,check)!=(img,member.offset,len(packed),packed):
            raise ValueError('Final COMMON.LIN failed readback')
    result=dict(version='v007',iso_sha256=digest,source_iso_sha256=SOURCE_SHA,
                elf_sha256=sha(fixed),common_sha256=sha(packed),common_bytes=len(packed),
                largest_compressed_block=peak,compressed_block_limit=0x4000,
                checked_filesystems=['ISO9660','UDF'],runtime_tested=False)
    report.write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
    pending.rename(output)
    print(output,digest,peak,flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'build/SC2_US_zhCN_v007.iso')
    build(parser.parse_args().output)
