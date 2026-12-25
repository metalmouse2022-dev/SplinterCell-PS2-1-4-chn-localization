"""Build the US offline full-text test disc from the accepted v001, in a single output pass."""
import argparse
import hashlib
import json
import os
import struct
import re
from contextlib import nullcontext
from pathlib import Path

from sc3_inventory import ROOT, OUT, PILOT, V001, StockMembers, View, disc_extent, read_catalog
from sc3_full_lin import Localizer
from sc3_startup import pack_startup, TEXT
from sc3_review import rows, readj
from build_sc3_pilot import STOCK_SIZE, CHUNK
from repack_scda_off_lins import align
from sc3_pilot_resources import sha, number


def hash_file(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def copy_range(src,dst,start,length):
    src.seek(start)
    while length:
        block=src.read(min(length,CHUNK))
        if not block:raise EOFError('Short source copy')
        dst.write(block)
        length-=len(block)


def plan(st,report):
    cat=st.original
    ordered=sorted(cat.entries,key=lambda x:x.offset)
    known={}
    duplicates=[]
    for e in ordered:
        if e.name.lower().endswith('.tga'):
            data=st.view.read(e.offset,e.size)
            h=sha(data)
            previous=known.setdefault(h,e)
            if previous!=e and st.view.read(previous.offset,previous.size)==data:
                duplicates.append((e,previous))
    aliases={}
    sizes={e.name:report[e.name]['bytes'] if e.name in report else e.size for e in ordered}
    needed=sum(align(sizes[e.name]) for e in ordered)-cat.offset
    for old,first in reversed(duplicates):
        if needed<=0:break
        aliases[old.name]=first.name
        needed-=align(old.size)
    if needed>0:raise ValueError(f'Exceeds duplicate-file capacity by {needed} bytes')
    positions={}
    directory=bytearray(cat.data)
    cursor=0
    for e in ordered:
        if e.name not in aliases:
            positions[e.name]=cursor
            cursor+=align(sizes[e.name])
    for a,target in aliases.items():positions[a]=positions[target]
    for e in ordered:
        struct.pack_into('<II',directory,e.directory_at,positions[e.name],sizes[e.name])
    return ordered,aliases,sizes,positions,directory


V002 = 'd7c1bfb2ec783cbd0204624b270898840e2575cca058dfd671655b56041a431a'
SOLO = re.compile(r'(?:menu|\d\d_(?:lighthouse|cargoship|bank|penthouse|displace|hokkaido|battery|seoulone|seoultwo|bathhouse|kokubososho)(?:_[a-z0-9]+)?)\.lin',re.I)


def build(output, repair_source=None):
    receipt=output.with_suffix('.json')
    pending=output.with_suffix('.iso.incomplete')
    if any(p.exists() for p in (output,receipt,pending)):raise FileExistsError('Choose a fresh output name')
    source_hash=hash_file(PILOT)
    if source_hash!=V001:raise ValueError('v001 does not match its accepted fingerprint')
    base,total=disc_extent(PILOT)
    sources=readj(OUT/'sources.json');index=readj(OUT/'locations.json')
    tm={r['en']:r['zh'] for r in rows(ROOT/'translation/译文库.jsonl')}
    values={(h,i):tm[v] for h,rr in sources.items() for i,(_,_,v) in enumerate(rr) if v.strip()}
    converter=Localizer(sources,values)
    member_report={}
    prefixes={}
    unchanged={}
    if repair_source and hash_file(repair_source)!=V002:
        raise ValueError('The loading repair requires the original v002 test disc')
    with PILOT.open('rb') as src, (repair_source.open('rb') if repair_source else nullcontext()) as failed:
        st=StockMembers(src)
        if failed:
            from sc3_texture_catalog import fix_package
            from sc3_startup_fixed import fixed_startup
            from build_scda_playtest_iso import decode
            from build_scda_glyph_probe import pack_lin
            from build_scda_font_capacity import verify_lin
            previous=readj(repair_source.with_suffix('.json'))
            old_view=View(failed,base,total)
            old_entries={entry.name:entry for entry in read_catalog(old_view.read,total).lins}
        for i,e in enumerate(st.original.lins,1):
            stock=st.load(e)
            if failed:
                old=old_entries[e.name]
                payload=old_view.read(old.offset,old.size)
                detail=dict(previous['members'][e.name])
                if sha(payload)!=detail['sha256']:raise ValueError('Wrong v002 member')
                if SOLO.fullmatch(e.name.split('\\')[-1]):
                    plain,checks=fix_package(decode(stock),decode(payload))
                    patched=pack_lin(payload,plain)
                    verify_lin(payload,patched,plain)
                    payload=patched
                    detail.update(bytes=len(payload),sha256=sha(payload),texture_exports=checks)
                if stock[number(stock,8):]!=payload[number(payload,8):]:
                    raise ValueError('Unexpected change outside the common section')
            else:
                payload,detail=converter.rebuild(stock,index[e.name])
            common_end=number(payload,8)
            prefixes[e.name]=(payload[:common_end],number(stock,8))
            member_report[e.name]=detail
            print(f'{i:02}/{len(st.original.lins)} {e.name} chars={detail["added_codes"]} delta={len(payload)-len(stock)}',flush=True)
        ordered,aliases,sizes,positions,directory=plan(st,member_report)
        src.seek(388*2048);exe=src.read(1013972)
        src.seek(8402*2048);lbf=src.read(213184)
        exe,lbf,startup,boot_report=pack_startup(exe,lbf,TEXT)
        if failed:
            for pos,expected in ((388*2048,exe),(8402*2048,lbf)):
                failed.seek(pos)
                if failed.read(len(expected))!=expected:raise ValueError('Wrong v002 startup resources')
            exe,lbf,check=fixed_startup(exe,lbf)
            boot_report.update(check)
        patches=[(388*2048,exe),(8402*2048,lbf)]
        cat=st.original
        with pending.open('xb') as dest:
            for start,blob in patches:
                copy_range(src,dest,dest.tell(),start-dest.tell())
                dest.write(blob)
            copy_range(src,dest,dest.tell(),base-dest.tell())
            for e in ordered:
                if e.name in aliases:continue
                target=base+positions[e.name]
                if dest.tell()>target:raise ValueError('Nonmonotonic UMD plan')
                dest.write(b'\0'*(target-dest.tell()))
                if e.name in prefixes:
                    prefix,tail=prefixes[e.name]
                    dest.write(prefix)
                    dest.write(st.load(e)[tail:])
                else:
                    data=st.view.read(e.offset,e.size)
                    unchanged[e.name]=sha(data)
                    dest.write(data)
                if dest.tell()!=target+sizes[e.name]:raise ValueError('UMD write length mismatch')
            dest.write(b'\0'*(base+cat.offset-dest.tell()))
            dest.write(directory)
            copy_range(src,dest,dest.tell(),STOCK_SIZE-dest.tell())
            dest.flush();os.fsync(dest.fileno())
        for alias,source in aliases.items():unchanged[alias]=unchanged[source]
        with pending.open('rb') as result:
            saved=View(result,base,total)
            rebuilt=read_catalog(saved.read,total)
            if rebuilt.data!=directory or rebuilt.offset!=cat.offset:raise ValueError('Saved directory mismatch')
            for e in rebuilt.entries:
                want=member_report[e.name]['sha256'] if e.name in member_report else unchanged[e.name]
                if sha(saved.read(e.offset,e.size))!=want:raise ValueError(f'On-disc payload mismatch: {e.name}')
            cursor=0
            for start,blob in patches+[(base,None),(STOCK_SIZE,b'')]:
                src.seek(cursor);result.seek(cursor)
                left=start-cursor
                while left:
                    n=min(left,CHUNK)
                    if src.read(n)!=result.read(n):raise ValueError('Unexpected change outside patched resources')
                    left-=n
                if blob is None:cursor=start+total
                else:
                    if result.read(len(blob))!=blob:raise ValueError('Startup readback mismatch')
                    cursor=start+len(blob)
            if result.tell()!=STOCK_SIZE:raise ValueError('Wrong final ISO length')
    disc_extent(pending,member_report)
    report=dict(status='offline_verified',runtime_tested=False,image=output.name,
        sha256=hash_file(pending),bytes=STOCK_SIZE,base_image_sha256=source_hash,
        english_copies=sum(len(x) for x in index.values()),loc_rows=sum(map(len,sources.values())),
        unique_values=len(tm),startup_strings=len(startup),startup=boot_report,
        UMD_members=len(ordered),changed_lins=len(member_report),stock_non_lins=len(unchanged),
        exact_image_aliases=aliases,filesystems=['ISO9660','UDF'],members=member_report)
    if repair_source:
        report.update(repair_base_sha256=V002,corrected_solo_lins=sum('texture_exports' in v for v in member_report.values()))
    tmp=receipt.with_suffix('.json.incomplete')
    with tmp.open('x',encoding='utf-8') as f:json.dump(report,f,ensure_ascii=False,indent=2)
    pending.rename(output);tmp.rename(receipt)
    print('Verified',output,report['sha256'],flush=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'build/SC3_US_zhCN_v002.iso')
    parser.add_argument('--repair-v002',type=Path,help='Correct single-player font package exports and launcher atlas pitch')
    args=parser.parse_args()
    build(args.output,args.repair_v002)
