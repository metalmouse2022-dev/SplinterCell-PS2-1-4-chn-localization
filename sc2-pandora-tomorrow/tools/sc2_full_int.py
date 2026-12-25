"""Rebuild the English display fields in SW_N.IMG, preserving unrelated resources."""
from collections import Counter, defaultdict
from dataclasses import dataclass
import json
import struct
import zlib

from sc2_disc import ROOT, Member, catalog, sha, unpack
from sc2_gamefont import tight_deflate

LEDGER = ROOT / 'translation/full/ledger.jsonl'


@dataclass
class Replacement:
    member: Member
    data: bytes
    packed: bytes
    compressed: bool
    references: int
    changed: int


def _pack(raw):
    out = bytearray()
    for pos in range(0,len(raw),0x4000):
        chunk = raw[pos:pos+0x4000]
        payload = min(chunk,zlib.compress(chunk,9),tight_deflate(chunk),key=len)
        out.extend(struct.pack('<II',len(payload),len(chunk)))
        out.extend(payload)
        out.extend(bytes((-len(out))%4))
    return bytes(out)


def _apply(raw, refs, translations, encode, path):
    lines = raw.split(b'\n')
    section = ''
    ordinal = Counter()
    seen = set()
    changes = 0
    for line_no,line in enumerate(lines,1):
        body = line.removesuffix(b'\r')
        key,eq,value = body.partition(b'=')
        stripped = body.strip()
        if stripped.startswith(b'[') and stripped.endswith(b']'):
            section = stripped[1:-1].decode('latin1')
        key = key.strip().decode('latin1')
        if eq:
            ordinal[section,key] += 1
        if line_no not in refs:
            continue
        wanted_section,wanted_key,occ,ident,source = refs[line_no]
        if wanted_key=='@continuation':
            if eq or occ!=1:
                raise ValueError(f'Invalid loose-line reference {path}:{line_no}')
            start = 0
            value = body
        else:
            if not eq or key!=wanted_key or ordinal[section,key]!=occ:
                raise ValueError(f'Key or occurrence mismatch {path}:{line_no}')
            start = body.index(b'=')+1
        if section!=wanted_section or value.decode('latin1')!=source:
            raise ValueError(f'Original text changed {path}:{line_no}')
        target = translations[ident]
        if not isinstance(target,str) or not target.strip() and source.strip():
            raise ValueError(f'Empty translation {ident} in {path}')
        coded = value if target==source else encode(target)
        if not isinstance(coded,bytes) or any(token in coded for token in (b'\r',b'\n',b'\0')):
            raise ValueError(f'Encoded value contains an INI delimiter {path}:{line_no}')
        lines[line_no-1] = line[:start]+coded+line[len(body):]
        seen.add(line_no)
        changes += coded != value
    if set(refs)!=seen:
        raise ValueError(f'Out-of-range line in {path}')
    return b'\n'.join(lines),changes


def _aligned(size):
    return (size+15)&~15


def _merge(spans):
    result = []
    for a,b in sorted(spans):
        if a>=b:
            continue
        if result and a<result[-1][1]:
            raise ValueError('Original member extents overlap')
        if result and a==result[-1][1]:
            result[-1] = result[-1][0],b
        else:
            result.append((a,b))
    return result


def _layout(replacements, limits, preserve):
    locations = {}
    free = []
    floating = []
    for obj in replacements:
        m = obj.member
        end = limits[m.path]
        if preserve and m.offset+len(obj.packed)<=end:
            locations[m.path] = m.offset
            free.append((_aligned(m.offset+len(obj.packed)),end))
        else:
            floating.append(obj)
            free.append((m.offset,end))
    free = _merge(free)
    for obj in sorted(floating,key=lambda item:-len(item.packed)):
        size = len(obj.packed)
        best = min(((b-a,i) for i,(a,b) in enumerate(free) if size<=b-a),default=None)
        if best is None:
            return None
        index = best[1]
        a,b = free[index]
        locations[obj.member.path] = a
        free[index] = min(_aligned(a+size),b),b
    return locations


def verify_full_int(read, img_size, report):
    """Verify the actual member returned by the IMG index and both compression lengths."""
    index = catalog(read,img_size)
    for path,expected in report['members'].items():
        m = index[path]
        if (m.offset,m.size,m.raw_size,m.compressed)!=(expected['offset'],expected['stored'],
                                                        expected['raw'],expected['compressed']):
            raise ValueError(f'English member index mismatch: {path}')
        raw = unpack(m,read(m.offset,m.size))
        if sha(raw)!=expected['sha256']:
            raise ValueError(f'English member readback mismatch: {path}')


def full_int_plan(disc, translations, encode):
    refs = defaultdict(dict)
    applied = set()
    with LEDGER.open(encoding='utf-8') as f:
        for row in map(json.loads,f):
            ident = row['id']
            if sha(row['en'].encode('latin1'))[:20]!=ident:
                raise ValueError(f'Stale source ID {ident}')
            for path,section,key,occ,line in row['references']:
                if path=='SLUS_209.58':
                    continue
                if (not path.endswith('.INT') or '/' in path and not path.startswith('LOCALIZATION/ENGLISH/')
                        or line in refs[path]):
                    raise ValueError(f'Invalid or repeated source {path}:{line}')
                refs[path][line] = section,key,occ,ident,row['en']
                applied.add(ident)
    img = disc.files['SW_N.IMG']
    def read(p,n):
        return disc.read(img.offset+p,n)
    files = catalog(read,img.size)
    sorted_members = sorted(files.values(),key=lambda m:m.offset)
    limits = {}
    for i,m in enumerate(sorted_members):
        end = m.offset+m.size
        following = sorted_members[i+1].offset if i+1<len(sorted_members) else img.size
        if following<end:
            raise ValueError(f'Overlapping original IMG extent {m.path}')
        if m.path in refs:
            limit = min(following,_aligned(end))
            if limit>end and any(read(end,limit-end)):
                limit = end
            limits[m.path] = limit
    jobs = []
    for path,wanted in refs.items():
        m = files[path]
        old_packed = read(m.offset,m.size)
        old = unpack(m,old_packed)
        raw,changed = _apply(old,wanted,translations,encode,path)
        packed = old_packed if raw==old else _pack(raw) if m.compressed else raw
        jobs.append(Replacement(m,raw,packed,m.compressed,len(wanted),changed))
    locations = _layout(jobs,limits,True) or _layout(jobs,limits,False)
    if locations is None:
        # The file loader also supports the stock compressed-member representation
        # for plain English files. Only enable it if it actually buys usable space.
        for obj in jobs:
            if not obj.compressed:
                packed = _pack(obj.data)
                if _aligned(len(packed))<_aligned(len(obj.packed)):
                    obj.packed = packed
                    obj.compressed = True
        locations = _layout(jobs,limits,True) or _layout(jobs,limits,False)
    if locations is None:
        required = sum(_aligned(len(obj.packed)) for obj in jobs)
        capacity = sum(limits[obj.member.path]-obj.member.offset for obj in jobs)
        raise ValueError(f'English member extents cannot fit {required} aligned bytes in {capacity} bytes')
    meta = {}
    present = {}
    index_size = struct.unpack('<I',read(4,4))[0]
    index_view = bytearray(read(0,index_size))
    writes = []
    for obj in jobs:
        m = obj.member
        p = locations[m.path]
        # IMG index +16 is compression flag; +20 is the untouched file/dir bit.
        desc = struct.pack('<IIIII',int(obj.compressed),1,len(obj.packed),len(obj.data),p)
        at = m.record+16
        if index_view[at:at+len(desc)]!=desc:
            writes.append((img.offset+at,desc))
            index_view[at:at+len(desc)] = desc
        if obj.changed or p!=m.offset or obj.compressed!=m.compressed:
            writes.append((img.offset+p,obj.packed))
        present[p] = obj.packed
        meta[m.path]=dict(offset=p,original_offset=m.offset,stored=len(obj.packed),
                          raw=len(obj.data),compressed=obj.compressed,sha256=sha(obj.data),
                          references=obj.references,changed=obj.changed)
    report = dict(references=sum(o.references for o in jobs),unique_values=len(applied),
                  changed_references=sum(o.changed for o in jobs),members=meta,
                  relocated=sum(locations[o.member.path]!=o.member.offset for o in jobs))
    def planned_read(p,n):
        if p+n<=index_size:
            return index_view[p:p+n]
        if p not in present or len(present[p])!=n:
            raise ValueError('Unmapped planned IMG payload')
        return present[p]
    verify_full_int(planned_read,img.size,report)
    allocated = sorted((locations[o.member.path],len(o.packed)) for o in jobs)
    if any(a+n>b for (a,n),(b,_) in zip(allocated,allocated[1:])):
        raise ValueError('English allocations overlap')
    return sorted(writes),report
