"""Compose the single-player localization in one ISO and verify both disc directories."""
import argparse
import hashlib
import json
import os
import struct
from pathlib import Path

import pycdlib
from sc2_disc import ROOT,SIZE,stock_disc,catalog,unpack,sha
from sc2_full_int import full_int_plan,verify_full_int
from sc2_full_launcher import full_launcher
from sc2_gamefont import lin_decode,lin_pack
from sc2_mission_art import mission_plan
from sc2_prompt_art import prompt_plan
from sc2_system_text import system_plan
from sc2_title_art import title_plan
from sc2_wide import Wide,make_encoding,font_banks,build_elf

V002=ROOT/'build/SC2_US_zhCN_v002.iso'
V002_SHA='818a5dc1af13d5f9010f6c09ab4ba412facbdc689ec362e6b054dfbc37b4833f'
STOCK_SHA='9e4bfa494f0cd652c5c06af09685671e651495832df468b47a7ce885102a1de0'
FONT_OFST=0x688fc0
CHUNK=8<<20


def overlay(buf,offset,changes):
    for start,data in changes:
        a,b=max(start,offset),min(start+len(data),offset+len(buf))
        if a<b:buf[a-offset:b-offset]=data[a-start:b-start]


class Original:
    """Use v002 for fast random access; overlay the few original CHD extents it changed."""
    def __init__(self,file,cd):
        self.fp=file
        self.files=cd.files
        self.restores=[]
        def restore(p,n):self.restores.append((p,cd.read(p,n)))
        exe=self.files['SLUS_209.58']
        restore(exe.offset,exe.size)
        for owner in ('LOADER_N.IMG','SW_N.IMG'):
            img=self.files[owner]
            files=catalog(lambda p,n:cd.read(img.offset+p,n),img.size)
            if owner=='LOADER_N.IMG':
                self.sheet=img.offset+files['LOADFX/LOADER.LBF'].offset+FONT_OFST
                restore(self.sheet,0x10040)
            else:
                for path in ('COMMON.LIN','LOCALIZATION/ENGLISH/HUD.INT',
                             'LOCALIZATION/ENGLISH/P_0_0_1_HANDCUFF.INT','LOCALIZATION/ENGLISH/P_1_1_1_A_EMBASSY.INT'):
                    m=files[path];restore(img.offset+m.offset,m.size);restore(img.offset+m.record+24,8)

    def base(self,p,n):
        self.fp.seek(p);b=self.fp.read(n)
        if len(b)!=n:raise EOFError('Unexpected end of source ISO')
        return b

    def read(self,p,n):
        b=bytearray(self.base(p,n));overlay(b,p,self.restores);return bytes(b)


def language_bytes(read,files):
    used=set();groups=[]
    docs=sorted((m for m in files.values() if m.path.endswith(('.INT','.DEU','.ESP','.FRA','.ITA'))),key=lambda m:m.offset)
    if len(docs)!=455:raise ValueError('Locale member coverage changed')
    for m in docs:
        if not groups or m.offset-groups[-1][-1].offset-groups[-1][-1].size>65536:groups.append([])
        groups[-1].append(m)
    for group in groups:
        a=group[0].offset;last=group[-1];buf=read(a,last.offset+last.size-a)
        for m in group:used.update(unpack(m,buf[m.offset-a:m.offset-a+m.size]))
    return used


def prepare(disc):
    with (ROOT/'translation/译文库.jsonl').open(encoding='utf8') as f:rows=list(map(json.loads,f))
    targets={r['id']:r['zh'] for r in rows};values={r['en']:r['zh'] for r in rows}
    img=disc.files['SW_N.IMG']
    def read(p,n):return disc.read(img.offset+p,n)
    files=catalog(read,img.size)
    alphabet=make_encoding(values.values())
    wide=Wide(alphabet,language_bytes(read,files))
    for v in values.values():wide.encode(v)
    m=files['COMMON.LIN']
    def prior(p,n):return disc.base(img.offset+p,n)
    old=catalog(prior,img.size)[m.path]
    blob=prior(old.offset,old.size)
    if sha(blob)!='c1e4e67144d56270158760d09c565545e442489a7aa980b629520cfcf258a14c':
        raise ValueError('v002 common font mismatch')
    raw,coordinates,banks=font_banks(lin_decode(blob),wide)
    cache=ROOT/'backup/work/full/wide_common.lin'
    packed=cache.read_bytes() if cache.is_file() else b''
    if not packed or len(packed)>m.size or lin_decode(packed)!=raw:
        packed=lin_pack(raw,m.size)
    if len(packed)>m.size or lin_decode(packed)!=raw:raise ValueError('Full font cannot fit original common slot')
    exe=disc.files['SC2A.ELF'];sc2a=disc.read(exe.offset,exe.size)
    binary,cpu=build_elf(sc2a,wide,coordinates)
    binary=bytearray(binary)
    edits,system=system_plan(sc2a,wide.encode)
    for p,val in edits:
        if binary[p:p+len(val)]!=sc2a[p:p+len(val)]:raise ValueError('Script and code writes overlap')
        binary[p:p+len(val)]=val
    launch=disc.files['SLUS_209.58']
    launcher,sheet,launch_report=full_launcher(disc.read(launch.offset,launch.size),disc.read(disc.sheet,0x10040),values)
    writes=[(img.offset+m.offset,packed),(img.offset+m.record+24,struct.pack('<II',len(packed),len(packed))),
            (exe.offset,bytes(binary)),(launch.offset,launcher),(disc.sheet,sheet)]
    int_w,int_info=full_int_plan(disc,targets,wide.encode)
    writes.extend(int_w)
    title_w,titles=title_plan(disc);writes.extend(title_w)
    ctl_w,controls=prompt_plan(disc);writes.extend(ctl_w)
    mission_w,missions=mission_plan(disc);writes.extend(mission_w)
    writes.sort()
    end=0
    for p,b in writes:
        if not end<=p<=p+len(b)<=SIZE:raise ValueError(f'Invalid or overlapping write at {p:#x}')
        end=p+len(b)
    result=dict(unique=len(rows),translated=sum(r['en']!=r['zh'] for r in rows),refs=sum(r['occurrences'] for r in rows),
                fonts=banks,wide_glyphs=len(alphabet),wide_hooks=cpu,launcher=launch_report,system=system,
                sc2a_sha256=sha(binary),launcher_sha256=sha(launcher),sheet_sha256=sha(sheet),
                common_sha256=sha(packed),common_bytes=len(packed),common_decoded_sha256=sha(raw),common_decoded_bytes=len(raw),
                original_common_bytes=m.size,english_int=int_info,titles=titles,controls=controls,mission_cards=missions,
                source_chd_data_sha1='25d4bb738bcabbb153134297f0bb9a09f91ad7c5',
                translation_memory_sha256=sha((ROOT/'translation/译文库.jsonl').read_bytes()))
    return writes,result


def verify_views(path,info,disc):
    iso=pycdlib.PyCdlib();iso.open(str(path))
    try:
        for mode in ('iso','udf'):
            args=lambda name:({'iso_path':'/'+name+';1'} if mode=='iso' else {'udf_path':'/'+('SW_N.img' if name=='SW_N.IMG' else name)})
            for exe,k in [('SLUS_209.58','launcher_sha256'),('SC2A.ELF','sc2a_sha256')]:
                with iso.open_file_from_iso(**args(exe)) as fp:
                    if sha(fp.read())!=info[k]:raise ValueError('Wrong executable in '+mode)
            for owner in ('LOADER_N.IMG','SW_N.IMG'):
                extent=disc.files[owner]
                original=catalog(lambda p,n:disc.read(extent.offset+p,n),extent.size)
                with iso.open_file_from_iso(**args(owner)) as fp:
                    def read(p,n):fp.seek(p);return fp.read(n)
                    fs=catalog(read,extent.size)
                    if owner=='SW_N.IMG':
                        verify_full_int(read,extent.size,info['english_int'])
                        m=fs['COMMON.LIN'];data=read(m.offset,m.size)
                        if sha(data)!=info['common_sha256'] or sha(lin_decode(data))!=info['common_decoded_sha256']:
                            raise ValueError('Wrong packed/decoded font')
                    else:
                        m=fs['LOADFX/LOADER.LBF']
                        if sha(read(m.offset+FONT_OFST,0x10040))!=info['sheet_sha256']:raise ValueError('Wrong startup font')
                    for kind in ('titles','controls','mission_cards'):
                        for item in info[kind]:
                            if item.get('owner',item.get('archive','SW_N.IMG'))!=owner:continue
                            m=fs[item['path']];old=original[m.path]
                            if m.offset!=old.offset or m.size>old.size:raise ValueError('Picture moved or grew: '+m.path)
                            if m.path.endswith('.LBF'):
                                n=64+struct.unpack_from('<I',read(m.offset,8),4)[0]
                            else:n=m.size
                            data=read(m.offset,n)
                            if kind=='controls':data=unpack(m,data)
                            if sha(data)!=item['sha256']:raise ValueError(f'{mode} {owner}/{m.path} failed picture readback')
    finally:iso.close()


def build(output,refresh=None):
    output.parent.mkdir(exist_ok=True,parents=True)
    pending=output.with_suffix('.iso.partial');report=output.with_suffix('.json')
    if pending.exists():raise FileExistsError(pending)
    if refresh:
        if json.loads(report.read_text(encoding='utf8'))['iso_sha256']!=refresh:
            raise ValueError('Unpublished candidate receipt differs')
    elif output.exists() or report.exists():raise FileExistsError(output)
    changes=[]
    with V002.open('rb') as baseline,stock_disc() as cd:
        disc=Original(baseline,cd)
        writes,result=prepare(disc)
        before,source,final=(hashlib.sha256() for _ in range(3))
        current=hashlib.sha256()
        with (output.open('rb') if refresh else pending.open('xb')) as dest:
            for p in range(0,SIZE,CHUNK):
                b=bytearray(disc.base(p,min(CHUNK,SIZE-p)));before.update(b)
                overlay(b,p,disc.restores);source.update(b)
                overlay(b,p,writes);final.update(b)
                if not refresh:dest.write(b);continue
                old=dest.read(len(b));current.update(old)
                if old==b:continue
                for off in range(0,len(b),16384):
                    data=b[off:off+16384];prior=old[off:off+len(data)]
                    if data!=prior:changes.append((p+off,prior,data))
            if not refresh:dest.flush();os.fsync(dest.fileno())
        if before.hexdigest()!=V002_SHA or source.hexdigest()!=STOCK_SHA:raise ValueError('Source ISO identity mismatch')
        if refresh:
            if current.hexdigest()!=refresh or output.stat().st_size!=SIZE:raise ValueError('Candidate ISO differs')
            output.rename(pending)
        try:
            if refresh:
                with pending.open('r+b') as f:
                    for at,_,data in changes:f.seek(at);f.write(data)
                    f.flush();os.fsync(f.fileno())
            verify_views(pending,result,disc)
            with pending.open('rb') as f:got=hashlib.file_digest(f,'sha256').hexdigest()
            if got!=final.hexdigest():raise ValueError('Final image SHA mismatch')
        except BaseException:
            if refresh:
                with pending.open('r+b') as f:
                    for at,prior,_ in changes:f.seek(at);f.write(prior)
                    f.flush();os.fsync(f.fileno())
                pending.rename(output)
            raise
    result.update(iso_sha256=got,iso_bytes=SIZE,stock_iso_sha256=STOCK_SHA,source_v002_sha256=V002_SHA,
                  modified_regions=len(writes),unchanged_bytes_outside_regions=SIZE-sum(len(b) for _,b in writes),
                  checked_filesystems=['ISO9660','UDF'],runtime_tested=False)
    report.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
    pending.rename(output)
    print(output.name,got,flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,default=ROOT/'build/SC2_US_zhCN_v004.iso')
    cli.add_argument('--refresh-from-sha',help='Refresh only changed blocks of an unpublished candidate with this SHA-256')
    args=cli.parse_args()
    build(args.output,args.refresh_from_sha)
