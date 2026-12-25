"""Install reviewed English-film subtitles on v004 without changing any PSS stream."""
import hashlib
import json
import struct
import zlib
from contextlib import nullcontext

import pycdlib

from build_sc1 import ISO, img_catalog
from sc1_disc import ROOT, sha
from sc1_movie_tracks import DIR_OFFSET,DIR_RECORD,TRACKS,WORK,read_inventory,compile_track,verify_track
from sc1_text import decode_lin

SOURCE=ROOT/'build/SC1_US_zhCN_v004.iso'
OUTPUT=ROOT/'build/SC1_US_zhCN_v005.iso'
PARENT='22c8b7f0758a7d775e38401f94c66f1efa94d4a672a9e9cb0960ec5ba08adc8e'


def compiled():
    inventory=read_inventory()
    tracks={p.stem:json.loads(p.read_text('utf8')) for p in TRACKS.glob('*.json')}
    expected={n for n,m in inventory.items() if m['audio'] is not None}
    if set(tracks)!=expected:
        raise ValueError(f'Movie decisions missing {expected-set(tracks)}, unexpected {set(tracks)-expected}')
    active={}
    report={}
    for name,script in sorted(tracks.items()):
        if script['name']!=name:
            raise ValueError('Mismatched script filename: '+name)
        if not script['cues']:
            if not script.get('reason'):
                raise ValueError('Unreviewed empty track: '+name)
            report[name]=dict(cues=0,reason=script['reason'])
            continue
        if name[0].lower() in ('e','g'):
            raise ValueError('A spoken track shares the silent equipment/facts prefix: '+name)
        meta=inventory[name]
        block,lines=compile_track(meta,script)
        verify_track(meta,script,block,lines)
        active[name]=block
        cards=sum(cue.get('kind',script.get('kind','dialogue'))=='intertitle' for cue in script['cues'])
        report[name]=dict(cues=len(lines),dialogue=len(lines)-cards,intertitles=cards,frames=meta['frames'],fps=meta['fps'],dimensions=[meta['width'],meta['height']],
                          first=lines[0],last=lines[-1],block_bytes=len(block),script_sha256=sha((TRACKS/(name+'.json')).read_bytes()))
    return inventory,active,report


def storage(disc,blocks,inventory):
    img,read,files=img_catalog(disc)
    ordered=sorted(files.values(),key=lambda m:m.offset)
    header_len=16+len(blocks)*DIR_RECORD.size
    # v002 moved COMMON.LIN out of this gap; no IMG member claims it.
    gap_end=min(m.offset for m in ordered if m.offset>DIR_OFFSET)
    if any(m.offset<=DIR_OFFSET<m.offset+m.size for m in ordered) or DIR_OFFSET+header_len>gap_end:
        raise ValueError('The subtitle directory is not in the unallocated IMG gap')
    regions=[['free',DIR_OFFSET+header_len,gap_end]]
    for m in ordered:
        if m.path.endswith('.LIN') and m.path!='COMMON.LIN':
            # Verify the complete useful stream first; the loader stops at the
            # short end block. These old suffixes already contain unrelated bytes.
            _,end=decode_lin(read(m.offset,m.size))
            if m.size-end>=2048:
                regions.append([m.path,m.offset+end,m.offset+m.size])
    regions[1:]=sorted(regions[1:],key=lambda v:v[1]-v[2])
    writes=[]
    directory={}
    spans={}
    for name in sorted(blocks,key=lambda key:-len(blocks[key])):
        data=blocks[name]
        for region in regions:
            owner,start,end=region
            at=(start+2047)&~2047
            if at+len(data)<=end:
                break
        else:
            raise ValueError('No verified font-independent storage for '+name)
        region[1]=at+len(data)
        meta=inventory[name]
        directory[name]=DIR_RECORD.pack((name+'.PSS').encode('ascii'),at,len(data),meta['width'],meta['height'])
        writes.append((img.offset+at,data))
        spans[name]=dict(offset=at,size=len(data),region=owner,sha256=sha(data))
    index=struct.pack('<4sIII',b'S1ST',1,len(blocks),DIR_RECORD.size)+b''.join(directory[n] for n in sorted(directory))
    writes.append((img.offset+DIR_OFFSET,index))
    return writes,spans


def elf_metadata(disc,elf):
    fs=pycdlib.PyCdlib()
    fs.open(str(SOURCE))
    try:
        record=fs.get_record(iso_path='/SLUS_206.52;1')
        udf=fs.get_record(udf_path='/SLUS_206.52')
        entry=disc.files['SLUS_206.52']
        old=entry.size
        new=len(elf)
        padded=(old+2047)//2048*2048
        if not old<=new<=padded or any(disc.read(entry.offset+old,new-old)):
            raise ValueError('New SLUS exceeds its final allocated sector')
        if new==old:
            return []
        address=record.parent.extent_location()*2048
        data=disc.read(address,record.parent.get_data_length())
        p=0
        while p<len(data):
            n=data[p]
            if n==0:
                p=(p//2048+1)*2048
                continue
            if data[p+33:p+33+data[p+32]]==b'SLUS_206.52;1':
                break
            p+=n
        else:
            raise ValueError('No matching root directory record')
        both=lambda size:struct.pack('<I',size)+struct.pack('>I',size)
        if data[p+2:p+18]!=both(entry.offset//2048)+both(old):
            raise ValueError('Unexpected SLUS record')
        before=udf.record()
        uoff=udf.orig_extent_loc*2048
        if len(udf.alloc_descs)!=1 or udf.info_len!=old or udf.alloc_descs[0].extent_length!=old or disc.read(uoff,len(before))!=before:
            raise ValueError('Unexpected UDF SLUS extent')
        udf.info_len=new
        udf.alloc_descs[0].extent_length=new
        after=udf.record()
        if len(before)!=len(after):
            raise ValueError('UDF descriptor size changed')
        return [(address+p+10,both(new)),(uoff,after)]
    finally:
        fs.close()


def emit(source,target,writes,size):
    parent=hashlib.sha256()
    final=hashlib.sha256()
    pos=0
    source.seek(0)
    for at,replacement in [*sorted(writes), (size,b'')]:
        if not pos<=at<=at+len(replacement)<=size:
            raise ValueError('Overlapping disc edits or invalid bounds')
        while pos<at:
            chunk=source.read(min(at-pos,8<<20))
            if not chunk:
                raise EOFError('Short source disc')
            parent.update(chunk)
            final.update(chunk)
            if target is not None:
                target.write(chunk)
            pos+=len(chunk)
        stock=source.read(len(replacement))
        if len(stock)!=len(replacement):
            raise EOFError('Short source edit')
        parent.update(stock)
        final.update(replacement)
        if target is not None:
            target.write(replacement)
        pos+=len(replacement)
    if parent.hexdigest()!=PARENT:
        raise ValueError('Full source disc fingerprint mismatch')
    return final.hexdigest()


def build():
    from sc1_movie_player import install
    from verify_sc1_movie_player import verify_block
    stage=OUTPUT.with_suffix('.iso.partial')
    receipt=OUTPUT.with_suffix('.json')
    if OUTPUT.exists() or receipt.exists():
        raise FileExistsError('The v005 destination already exists')
    inventory,blocks,report=compiled()
    with SOURCE.open('rb') as f:
        disc=ISO(f)
        writes,spans=storage(disc,blocks,inventory)
        e=disc.files['SLUS_206.52']
        s=disc.files['ECHELON.SOZ']
        elf,soz,player=install(disc.read(e.offset,e.size),disc.read(s.offset,s.size),
                               DIR_OFFSET,max(map(len,blocks.values())),len(blocks))
        if len(soz)!=s.size:
            raise ValueError('SOZ length differs from its original extent')
        writes.extend([(e.offset,elf),(s.offset,soz),*elf_metadata(disc,elf)])
        # A completed write may still need verification after an interrupted check.
        # Recompute the intended full hash before accepting an existing staged file.
        with (nullcontext(None) if stage.exists() else stage.open('xb')) as out:
            expected=emit(f,out,writes,SOURCE.stat().st_size)
    with stage.open('rb') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=expected:
            raise ValueError('Final ISO differs from its intended contents')
        disc=ISO(f)
        for at,data in writes:
            if disc.read(at,len(data))!=data:
                raise ValueError('Disc edit did not round trip')
        img,read,files=img_catalog(disc)
        magic,version,count,record_len=struct.unpack('<4sIII',read(DIR_OFFSET,16))
        if (magic,version,count,record_len)!=(b'S1ST',1,len(blocks),DIR_RECORD.size):
            raise ValueError('Final track directory differs')
        directory=read(DIR_OFFSET,16+count*record_len)
        for i in range(count):
            label,off,length,w,h=DIR_RECORD.unpack(read(DIR_OFFSET+16+i*record_len,record_len))
            name=label.split(b'\0')[0].decode('ascii').removesuffix('.PSS')
            block=read(off,length)
            if block!=blocks[name] or (w,h)!=(inventory[name]['width'],inventory[name]['height']):
                raise ValueError('Final subtitle storage differs: '+name)
            verify_block(name+'.PSS',w,h,block,directory=directory,chunk_offset=off,limit=player['max_block_size'])
        for name in {b['region'] for b in spans.values()}-{'free'}:
            m=files[name]
            raw,_=decode_lin(read(m.offset,m.size))
            parent=json.loads(SOURCE.with_suffix('.json').read_text('utf8'))['lin_sha256'][name]
            if sha(raw)!=parent:
                raise ValueError('Another game resource changed: '+name)
        for meta in inventory.values():
            if sha(disc.read(meta['offset'],meta['size']))!=meta['pss_sha256']:
                raise ValueError('Original movie data changed: '+meta['name'])
    layer=pycdlib.PyCdlib()
    layer.open(str(stage))
    try:
        for filename,udf_name,data in (('SLUS_206.52','SLUS_206.52',elf),('ECHELON.SOZ','echelon.soz',soz)):
            for attr,path in (('iso_path','/'+filename+';1'),('udf_path','/'+udf_name)):
                with layer.open_file_from_iso(**{attr:path}) as f:
                    if f.read()!=data:
                        raise ValueError(attr+' does not read the patched '+filename)
        first=struct.unpack_from('<8I',elf,52)
        second=struct.unpack_from('<8I',elf,84)
        flat=zlib.decompress(soz[4:])
        new_code=second[2]-first[2]
        if (struct.unpack_from('<I',soz)[0]!=len(flat) or len(flat)!=new_code+second[4]
            or flat[:first[4]]!=elf[first[1]:first[1]+first[4]] or any(flat[first[4]:new_code])
            or flat[new_code:]!=elf[second[1]:second[1]+second[4]]):
            raise ValueError('Cold-boot and level-reload program images differ')
    finally:
        layer.close()
    result=dict(parent_iso_sha256=PARENT,iso_sha256=expected,iso_bytes=stage.stat().st_size,
                pss_verified=len(inventory),audio_tracks=sum(bool(m['audio']) for m in inventory.values()),
                subtitled=len(blocks),cue_total=sum(i['cues'] for i in report.values()),player=player,
                directory_img_offset=DIR_OFFSET,native_tracks_verified=count,tracks=report,storage=spans,offline_verified=True,runtime_tested=False)
    stage.rename(OUTPUT)
    receipt.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n','utf8')
    print(OUTPUT.name,expected,result['subtitled'],result['cue_total'])


if __name__=='__main__':
    build()

