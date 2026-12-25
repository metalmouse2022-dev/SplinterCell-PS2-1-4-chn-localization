"""Build the v004 single-player startup correction directly from the verified v003 ISO."""
import hashlib
import json
import os
from pathlib import Path

import pycdlib
from sc2_disc import ROOT,SIZE,sha
from sc2_boot import install
from check_sc2_wide import startup_checks

SOURCE_SHA='e3cff009db79c1b8fbb4ecfa66cdc11f4dd655e12567ee26f4a503e08da40b9a'
SOURCE_ELF='e12c02464e60dfd14cc119baf4bea231a18a79f165aba77c7660dc61c4ef1548'
STEP=8<<20


def exe_from_disc(path, verify_both=False):
    iso=pycdlib.PyCdlib()
    iso.open(str(path))
    try:
        args={'iso_path':'/SC2A.ELF;1'}
        offset=iso.get_record(**args).extent_location()*2048
        with iso.open_file_from_iso(**args) as fp:
            elf=fp.read()
        if verify_both:
            with iso.open_file_from_iso(udf_path='/SC2A.ELF') as fp:
                if fp.read()!=elf:raise ValueError('Disc views disagree on the single-player executable')
        return offset,elf
    finally:
        iso.close()


def build(source,output):
    report=output.with_suffix('.json')
    pending=output.with_suffix('.iso.partial')
    if any(p.exists() for p in (output,pending,report)):
        raise FileExistsError('Choose an unused output name')
    offset,old=exe_from_disc(source)
    if source.stat().st_size!=SIZE or sha(old)!=SOURCE_ELF:
        raise ValueError('Unexpected base ISO or single-player executable')
    fixed,boot=install(old)
    startup_checks(fixed,boot)
    if len(fixed)!=len(old):raise ValueError('Original SC2A.ELF allocation exceeded')
    old_hash=hashlib.sha256()
    expected=hashlib.sha256()
    output.parent.mkdir(parents=True,exist_ok=True)
    with source.open('rb') as src,pending.open('xb') as dst:
        for start in range(0,SIZE,STEP):
            data=bytearray(src.read(min(STEP,SIZE-start)))
            if len(data)!=min(STEP,SIZE-start):raise EOFError('Short source ISO')
            old_hash.update(data)
            a=max(start,offset);b=min(start+len(data),offset+len(old))
            if a<b:data[a-start:b-start]=fixed[a-offset:b-offset]
            expected.update(data);dst.write(data)
        dst.flush();os.fsync(dst.fileno())
    if old_hash.hexdigest()!=SOURCE_SHA:
        raise ValueError('Full base ISO fingerprint differs from v003')
    with pending.open('rb') as fin:
        image_hash=hashlib.file_digest(fin,'sha256').hexdigest()
    if image_hash!=expected.hexdigest():
        raise ValueError('Final ISO differs from the computed repair')
    final_offset,actual=exe_from_disc(pending,verify_both=True)
    if final_offset!=offset or actual!=fixed:
        raise ValueError('Final executable or directory extent differs')
    startup_checks(actual,boot)
    differences=sum(a!=b for a,b in zip(old,actual,strict=True))
    info=dict(version='v004',source_iso_sha256=SOURCE_SHA,iso_sha256=image_hash,iso_bytes=SIZE,
              source_elf_sha256=SOURCE_ELF,sc2a_sha256=sha(actual),changed_disc_bytes=differences,
              identical_disc_bytes=SIZE-differences,only_modified_file='SC2A.ELF',elf_bytes=len(fixed),
              elf_iso_offset=offset,boot=boot,checked_filesystems=['ISO9660','UDF'],
              primary_segment_startup_checked=True,runtime_tested=False)
    report.write_text(json.dumps(info,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    pending.rename(output)
    print(output.name,image_hash,'changed bytes',differences,flush=True)


if __name__=='__main__':
    import argparse
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source',type=Path,default=ROOT/'build/SC2_US_zhCN_v003.iso')
    cli.add_argument('--output',type=Path,default=ROOT/'build/SC2_US_zhCN_v004.iso')
    args=cli.parse_args()
    build(args.source,args.output)
