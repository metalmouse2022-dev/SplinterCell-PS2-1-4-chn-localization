"""Build the single-player artwork disc from the hardware-accepted v004."""
import argparse
import hashlib
import io
import json
import os
import re
import struct
import zlib
from pathlib import Path

import numpy as np
import pycdlib
from PIL import Image
from build_sc3_full import SOLO, copy_range
from build_sc3_pilot import ROOT, STOCK_SIZE, View, read_catalog, disc_extent, disc_hashes, build_input
from sc3_image_assets import update_tga, launcher, loader_background

BASE_SHA='b0cae47212c0d88d14d1edefa91d24c52ddc465c34172404ed5bf4b860ceb6a8'
FILES={
    'MAIN.LBF':('/LOADER/MAIN.LBF;1','/Loader/main.lbf',launcher),
    'LOADING.LBF':('/LOADER/LOADING.LBF;1','/Loader/loading.lbf',loader_background),
}


def digest(blob):
    return hashlib.sha256(blob).hexdigest()


def budget(old,new):
    a,b=(len(zlib.compress(data,9)) for data in (old,new))
    if len(new)!=len(old) or b>a or old==new:
        raise ValueError(f'Native or lossless size check failed: {len(old)}/{len(new)}, {a}/{b}')
    return {'native_before':len(old),'native_after':len(new),'zlib9_before':a,'zlib9_after':b,
            'original_sha256':digest(old),'sha256':digest(new)}


def native_files(path):
    disc=pycdlib.PyCdlib();disc.open(str(path))
    try:
        positions={}
        for name,(iso_path,udf_path,_) in FILES.items():
            rec=disc.get_record(iso_path=iso_path)
            with disc.open_file_from_iso(iso_path=iso_path) as a,disc.open_file_from_iso(udf_path=udf_path) as b:
                payload=a.read()
                if b.read()!=payload:raise ValueError(f'UDF and ISO differ for {name}')
            positions[name]=(rec.extent_location()*2048,payload)
        return positions
    finally:
        disc.close()


def build(base,output,preview_dir):
    data=json.loads((ROOT/'translation/单人图片译文_v005.json').read_text(encoding='utf-8'))
    pending=output.with_suffix('.iso.incomplete')
    report=output.with_suffix('.json')
    if any(p.exists() for p in (output,pending,report)):
        raise FileExistsError('Choose a new output image name')
    source_files=native_files(base)
    umd,umd_size=disc_extent(base)
    previews={}
    edits={}
    info={}
    file_report={}
    with base.open('rb') as source:
        view=View(source,umd,umd_size)
        catalog=read_catalog(view.read,umd_size)
        selected=set()
        for e in catalog.entries:
            path=e.name.lower()
            if not path.startswith('datapsx2\\screens\\int\\'):continue
            name=path.rsplit('\\',1)[-1]
            match=re.fullmatch(r'(.+)_loading[0-4]\.tga',name)
            if name!='menu_loading.tga' and (not match or not SOLO.fullmatch(match[1]+'.lin')):continue
            selected.add(e.name)
            original=view.read(e.offset,e.size)
            final,preview=update_tga(original,name,data,levels=8)
            sizes=budget(original,final)
            # Independent TGA decoder verifies the palette, bottom-up raster and dimensions.
            decoded=Image.open(io.BytesIO(final)).convert('RGB')
            if not np.array_equal(np.asarray(decoded),np.asarray(preview)):
                raise ValueError(f'Independent TGA decoder disagrees: {name}')
            pos=umd+e.offset
            if pos in edits and edits[pos]!=final:raise ValueError(f'Conflicting edits of an aliased image: {name}')
            edits[pos]=final
            info[e.name]={'offset_in_umd':e.offset,**sizes}
            if name in ('menu_loading.tga','01_lighthouse_a_loading0.tga','06_hokkaido_b_loading2.tga'):
                previews[name.replace('.tga','.png')]=decoded
        if len(info)!=161 or len(data['headings'])!=32:raise ValueError('Unexpected solo artwork coverage')
        for e in catalog.entries:
            if e.name not in selected and umd+e.offset in edits:
                raise ValueError(f'Unselected member aliases a changed slot: {e.name}')
        for name,(_,_,render) in FILES.items():
            start,old=source_files[name]
            new,preview=render(old)
            file_report[name]={'iso_offset':start,**budget(old,new)}
            if name=='MAIN.LBF':
                at=8320+64
                file_report[name]['embedded_logo']=budget(old[at:at+131072],new[at:at+131072])
                # The 140-frame animation, button icons, and first 27 logo rows were preserved.
                if old[:at+27*256*4]!=new[:at+27*256*4] or old[at+131072:]!=new[at+131072:]:
                    raise ValueError('Unexpected MAIN.LBF change')
                edits[start+at]=new[at:at+131072]
            else:
                edits[start]=new
            previews[name.replace('.LBF','.png')]=preview
        edits_by_pos=sorted(edits.items())
        spans=[(p,p+len(b)) for p,b in edits_by_pos]
        original_hash,untouched=disc_hashes(source,spans)
        if original_hash!=BASE_SHA:raise ValueError('Source is not the accepted v004 image')
        with pending.open('xb') as out:
            for start,blob in edits_by_pos:
                if out.tell()>start:raise ValueError('Overlapping ISO artwork spans')
                copy_range(source,out,out.tell(),start-out.tell())
                out.write(blob)
            copy_range(source,out,out.tell(),STOCK_SIZE-out.tell())
            out.flush();os.fsync(out.fileno())
    with pending.open('rb') as result:
        imghash,same=disc_hashes(result,spans)
        if same!=untouched:raise ValueError('Bytes outside the registered artwork slots differ')
        for start,blob in edits_by_pos:
            result.seek(start)
            if result.read(len(blob))!=blob:raise ValueError('On-disc resource differs from staged resource')
        final_view=View(result,umd,umd_size)
        final_catalog=read_catalog(final_view.read,umd_size)
        if final_catalog!=catalog:raise ValueError('UMD directory layout changed')
    disc_extent(pending)
    # Read the individual updated graphics using each filesystem path, including aliases.
    disc=pycdlib.PyCdlib();disc.open(str(pending))
    try:
        for key,path in [('iso_path','/OFF_LINS.UMD;1'),('udf_path','/off_lins.umd')]:
            with disc.open_file_from_iso(**{key:path}) as f:
                for e in catalog.entries:
                    if e.name not in info:continue
                    f.seek(e.offset)
                    if digest(f.read(e.size))!=info[e.name]['sha256']:
                        raise ValueError(f'{key} image readback failed for {e.name}')
    finally:disc.close()
    for name,(pos,payload) in native_files(pending).items():
        if digest(payload)!=file_report[name]['sha256'] or pos!=source_files[name][0]:
            raise ValueError('Title LBF verification failed')
    preview_dir.mkdir(parents=True,exist_ok=True)
    for name,im in previews.items():im.save(preview_dir/name)
    rec={'status':'offline_verified','runtime_tested':False,'image':output.name,'sha256':imghash,'bytes':STOCK_SIZE,
         'baseline_sha256':BASE_SHA,'english_image_entries':len(info),'mission_images':len(info)-1,
         'unique_tga_slots':len(edits)-len(FILES),'mission_briefings':len(data['missions']),
         'mission_titles':len(data['headings']),'unique_tips':len(data['tips']),'logo_signature':data['credit'],
         'unchanged_range_sha256':untouched,'umd_members_checked':len(catalog.entries),
         'image_codec':'stock uncompressed palette TGA / native LBF; independent DEFLATE-9 size check',
         'filesystems':['ISO9660','UDF'],'titles':file_report,'images':info}
    tmp=report.with_suffix('.json.incomplete')
    with tmp.open('x',encoding='utf-8') as f:json.dump(rec,f,ensure_ascii=False,indent=2)
    pending.rename(output);tmp.rename(report)
    print('Verified',output,imghash,'TGA slots',rec['unique_tga_slots'])

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base',type=Path,default=build_input('SC3_US_zhCN_v004.iso'))
    parser.add_argument('--output',type=Path,default=ROOT/'build/SC3_US_zhCN_v005.iso')
    parser.add_argument('--previews',type=Path,default=ROOT/'work/v005图片预览')
    args=parser.parse_args()
    build(args.base,args.output,args.previews)
