"""Rebuild the v003 original-size font pages from the verified v002 ISO."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path

from build_sc1 import ISO, img_catalog, patched_hash
from sc1_disc import ROOT, sha
from sc1_font_pages256 import grow_pages256
from sc1_full import pack_lin
from sc1_text import decode_lin

V002='a57dae4ec94a18b791763aaef66431e70a0a889dbd99c162deaf8ef7fa264cbe'
SOURCE=ROOT/'build/SC1_US_zhCN_v002.iso'
OUTPUT=ROOT/'build/SC1_US_zhCN_v003.iso'


def build(staged=None):
    metadata=OUTPUT.with_suffix('.json')
    if OUTPUT.exists() or metadata.exists():
        raise FileExistsError(OUTPUT)
    report=json.loads(SOURCE.with_suffix('.json').read_text('utf8'))
    with SOURCE.open('rb') as source:
        if hashlib.file_digest(source,'sha256').hexdigest()!=V002 or report['iso_sha256']!=V002:
            raise ValueError('Expected the released v002 test image')
        image,read,members=img_catalog(ISO(source))
        m=members['COMMON.LIN']
        stock_info=next(r for r in report['members'] if r[0]=='COMMON.LIN')
        stock,_=decode_lin(read(stock_info[1],stock_info[2]))
        raw,fonts=grow_pages256(stock,report['charmap'],guarded=True)
        encoded=pack_lin(raw)
        if len(encoded)>m.size:
            raise ValueError('Updated font does not fit the v002 member')
        stored=encoded+read(m.offset+len(encoded),m.size-len(encoded))
        if decode_lin(stored)!=(raw,len(encoded)):
            raise ValueError('Rebuilt font stream does not match')
        offset=image.offset+m.offset
        digest=patched_hash(source,[(offset,stored)])
    if staged is None:
        staged=OUTPUT.with_suffix('.iso.partial')
        if staged.exists():
            raise FileExistsError(staged)
        shutil.copyfile(SOURCE,staged)
        with staged.open('r+b') as dst:
            dst.seek(offset)
            dst.write(stored)
    # A pre-tested staging image is promoted only if every byte matches the
    # fresh reconstruction, including both executables and all other layers.
    with staged.open('rb') as dst:
        if hashlib.file_digest(dst,'sha256').hexdigest()!=digest:
            raise ValueError('Staging image differs from the deterministic v003 image')
        _,check,final_files=img_catalog(ISO(dst))
        resource=final_files['COMMON.LIN']
        if decode_lin(check(resource.offset,resource.size))!=(raw,len(encoded)):
            raise ValueError('Final ISO font mismatch')
    report.update(parent_iso_sha256=V002,iso_sha256=digest,font=fonts,
                  changed_resource='SC_N.IMG/COMMON.LIN',font_member_sha256=sha(stored),
                  offline_verified=True,runtime_tested=False)
    report['lin_sha256']['COMMON.LIN']=sha(raw)
    staged.rename(OUTPUT)
    with metadata.open('x',encoding='utf8') as out:
        json.dump(report,out,ensure_ascii=False,indent=2)
    print(OUTPUT.name,digest)


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--tested-stage',type=Path,help='Promote an independently tested, byte-identical image')
    build(p.parse_args().tested_stage)
