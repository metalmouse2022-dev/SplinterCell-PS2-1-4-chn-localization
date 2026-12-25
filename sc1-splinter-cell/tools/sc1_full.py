"""Build wide-character English resources and repack the consecutive LIN area in SC_N.IMG."""
import json
import re
import struct
import zlib
from collections import Counter

from sc1_disc import ROOT, sha
from sc1_art_title import patch_title_lin, title_patches
from sc1_control_art import controls_patches
from sc1_brief_art import brief_patches
from sc1_font_wide import grow_common
from sc1_repack import padded_stream
from sc1_startup import startup_patches
from sc1_text import decode_lin, locate_docs, patch_doc, size_directory, values
from sc1_text_prepare import TOKENS
from sc1_wide import encode_slot, wide_elf


def pack_lin(raw):
    parts = []
    for p in range(0,len(raw),16384):
        block = raw[p:p+16384]
        payload = zlib.compress(block,9)
        parts.extend((struct.pack('<II',len(block),len(payload)),payload))
    return b''.join(parts)


def executable_writes(disc,count):
    target=disc.files['SLUS_206.52']
    stock=disc.read(target.offset,target.size)
    patched=wide_elf(stock,count)
    member=disc.files['ECHELON.SOZ']
    soz=disc.read(member.offset,member.size)
    length,=struct.unpack_from('<I',soz)
    original=zlib.decompress(soz[4:])
    if length!=len(original) or original!=stock[128:128+length]:
        raise ValueError('Second boot path differs from the original load segment')
    segment=patched[128:128+length]
    for level in (6,7,8,9):
        body=zlib.compress(segment,level)
        slack=len(soz)-4-len(body)
        if slack==0 or slack>=24:
            packed=soz[:4]+padded_stream(body,slack)
            break
    else:
        raise ValueError('Cannot fit the modified load segment in ECHELON.SOZ')
    dec=zlib.decompressobj()
    if len(packed)!=len(soz) or dec.decompress(packed[4:])!=segment or not dec.eof or dec.unused_data:
        raise ValueError('Compressed load-segment verification failed')
    return [(target.offset,patched),(member.offset,packed)],{'SLUS_206.52':sha(patched),'ECHELON.SOZ':sha(packed)}


def translate_rows(ledger):
    with ledger.open(encoding='utf8') as fp:
        rows = list(map(json.loads,fp))
    selected={}
    for row in rows:
        en,zh,ident=row['en'],row['zh'],row['id']
        if sha(en.encode('latin1'))[:20]!=ident or TOKENS.findall(en)!=TOKENS.findall(zh):
            raise ValueError(f'Source or controls differ at {ident}')
        if en!=zh:
            if not zh.strip() or ident in selected or any(c in zh for c in '\0\r\n'):
                raise ValueError(f'Invalid localized value at {ident}')
            selected[ident]=zh
    glyphs=sorted({c for zh in selected.values() for c in zh if ord(c)>255})
    mapping={c:256+i for i,c in enumerate(glyphs)}
    result={}
    for ident,zh in selected.items():
        raw=b''.join(encode_slot(mapping[c]) if c in mapping else bytes([ord(c)]) for c in zh)
        actual=[]
        p=0
        while p<len(raw):
            if p+1<len(raw) and raw[p]>=0xc0 and 0x80<=raw[p+1]<0xc0 and raw[p+1]!=0xa0:
                i=(raw[p]-0xc0)*63+raw[p+1]-0x80-int(raw[p+1]>0xa0)
                if i<len(glyphs):
                    actual.append(glyphs[i])
                    p+=2
                    continue
            actual.append(chr(raw[p]))
            p+=1
        if ''.join(actual)!=zh:
            raise ValueError(f'Original high byte interferes with Chinese encoding at {ident}')
        result[ident]=raw
    return mapping,result


def wide_plan(disc,ledger,img_catalog):
    mapping,encoded=translate_rows(ledger)
    writes,pictures=startup_patches(disc)
    image_groups={'startup':len(pictures)}
    for key,patcher in [('controls',controls_patches),('briefings',brief_patches),('title',title_patches)]:
        patches,details=patcher(disc)
        writes.extend(patches)
        pictures.extend(details)
        image_groups[key]=len(patches)
    code,executables=executable_writes(disc,len(mapping))
    writes.extend(code)
    img,read,files=img_catalog(disc)
    members=sorted(files.values(),key=lambda m:m.offset)
    common=files['COMMON.LIN']
    original,_=decode_lin(read(common.offset,common.size))
    sizes=size_directory(original)
    newcommon,font_info=grow_common(original,mapping)
    first=members.index(common)
    last=max(i for i,m in enumerate(members) if m.path.endswith('.LIN'))
    area=members[first:last+1]
    if {m.path for m in area if not m.path.endswith('.LIN')}!={'PSX2SHIP.UMD'}:
        raise ValueError('Unexpected member in LIN arena')
    if any(m.compressed or m.size!=m.raw_size for m in area):
        raise ValueError('Unexpected IMG compression layer')
    # This level has 845,898 bytes after the final short block in the stock
    # disc. Keep all 43 levels at their original addresses and move only the
    # expanded common font into the unused end of this extent.
    host=files['3_2_1A.LIN']
    orig_common=read(common.offset,common.size)
    _,common_end=decode_lin(orig_common)
    common_blob=pack_lin(newcommon)+orig_common[common_end:]
    common_at=(host.offset+host.size-len(common_blob)) & ~15
    host_size=common_at-host.offset
    if decode_lin(common_blob)[0]!=newcommon or host_size<=0:
        raise ValueError('Invalid common font relocation')
    seen, text_cache={},{}
    counts=Counter()
    digests={}
    lengths=[]
    texture_reports={}
    index_edits=[]
    entries=[]
    for m in area:
        if m.path=='PSX2SHIP.UMD':
            continue
        data=read(m.offset,m.size)
        dest=m.offset
        if m.path.endswith('.LIN'):
            raw,used=decode_lin(data)
            if m.path=='COMMON.LIN':
                desired=newcommon
                new=common_blob
                dest=common_at
            else:
                desired=bytearray(raw)
                for name,at,length in locate_docs(raw,sizes):
                    src=raw[at:at+length]
                    if name not in seen:
                        seen[name]=sha(src)
                        ids=[sha(v)[:20] for _,_,_,_,v in values(src)]
                        active=[x for x in ids if x in encoded]
                        replacements={x:encoded[x] for x in active}
                        try:
                            txt=patch_doc(src,replacements)
                        except ValueError as err:
                            raise ValueError(f'Cannot repack {name}: {err}') from err
                        text_cache[name]=(txt,active)
                    elif sha(src)!=seen[name]:
                        raise ValueError(f'Repeated source differs at {m.path}/{name}')
                    txt,active=text_cache[name]
                    desired[at:at+length]=txt
                    counts.update(active)
                before=bytes(desired)
                desired,logos=patch_title_lin(before)
                if {r['name'] for r in logos}!={'ETGAME4','HUD.logo'}:
                    raise ValueError(f'Missing title texture in {m.path}')
                for item in logos:
                    offset,length=item['offset'],item['size']
                    old_size=len(zlib.compress(before[offset:offset+length],9))
                    new_size=len(zlib.compress(desired[offset:offset+length],9))
                    if new_size>old_size:
                        raise ValueError('Title texture exceeds original compression budget')
                    item.update(stock_deflate=old_size,new_deflate=new_size)
                texture_reports[m.path]=logos
                cooked=pack_lin(desired)
                available=host_size if m==host else m.size
                if (m==host and available<used) or len(cooked)>available:
                    raise ValueError(f'{m.path} cannot remain in place: {len(cooked)} / {available}')
                new=cooked+data[len(cooked):available]
            restored, boundary=decode_lin(new)
            if restored!=desired:
                raise ValueError('Invalid repacked LIN: '+m.path)
            digests[m.path]=sha(desired)
        lengths.append((m.path,m.offset,m.size,dest,len(new)))
        entries.append((img.offset+dest,new))
        if dest!=m.offset or len(new)!=m.size:
            index_edits.append((img.offset+m.record+24,struct.pack('<III',len(new),len(new),dest)))
    if set(counts)!=set(encoded):
        raise ValueError(f'Missing translated IDs: {set(encoded)-set(counts)}')
    writes.extend(index_edits)
    writes.extend(entries)
    return sorted(writes),dict(pictures=pictures,lin_sha256=digests,executables=executables,font=font_info,
               unique_values=len(counts),occurrences=sum(counts.values()),english_docs=len(seen),
               members=lengths,font_host=host.path,ledger_sha256=sha(ledger.read_bytes()),
               image_groups=image_groups,embedded_art=texture_reports,
               charmap=mapping)

