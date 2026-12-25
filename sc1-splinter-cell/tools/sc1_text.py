"""Read the five-language INT groups in the SLUS-20652 cooked LIN streams."""
import hashlib
import json
import re
import struct
import zlib
from collections import defaultdict

from sc1_disc import ROOT, catalog, stock_disc

LANGUAGES = ('int', 'deu', 'esp', 'fra', 'ita')
DIR_ENTRY = re.compile(rb'System\\Localization\\([A-Za-z0-9_.-]+)\x00')
HEADER = re.compile(rb'\[([^]\r\n]+)\][ \t]*$')


def decode_lin(stored):
    """Decode up to the short final block. IMG extents often retain stale tail bytes."""
    parts = []
    p = 0
    while p+8 <= len(stored):
        plain, size = struct.unpack_from('<II', stored, p)
        end = p+8+size
        if not 0 < plain <= 16384 or end > len(stored):
            raise ValueError(f'Malformed block at {p:#x}')
        dec = zlib.decompressobj()
        block = dec.decompress(stored[p+8:end], plain+1)
        if not dec.eof or len(block) != plain or dec.unused_data:
            raise ValueError(f'Incomplete compressed block at {p:#x}')
        parts.append(block)
        p = end
        if plain < 16384 or p == len(stored):
            return b''.join(parts), p
    raise ValueError('Missing end of LIN')


def size_directory(common):
    sizes = defaultdict(dict)
    for match in DIR_ENTRY.finditer(common):
        name = match.group(1).decode('ascii')
        base, _, ext = name.rpartition('.')
        if ext not in LANGUAGES:
            continue
        if common[match.start()-1] != len(match.group(0)):
            raise ValueError(f'Directory string size mismatch for {name}')
        size, flags = struct.unpack_from('<II', common, match.end()+4)
        if not size or flags or sizes[base].get(ext,size) != size:
            raise ValueError(f'Invalid directory entry for {name}')
        sizes[base][ext] = size
    return {name: tuple(s[ext] for ext in LANGUAGES) for name, s in sizes.items()
            if s.keys() == set(LANGUAGES)}


def heading(data, pos):
    first = data[pos:pos+300].lstrip(b'\r\n \t')
    head = re.match(rb'\[([^]\r\n]+)\][ \t]*(?:\r?\n|$)', first)
    return head.group(1).lower() if head else None


def locate_docs(raw, sizes):
    """The cooked stream reads English first, then German, Spanish, French and Italian."""
    def matches(p, name):
        first = heading(raw, p)
        if not first:
            return False
        for n in sizes[name]:
            head = heading(raw,p)
            if head != first and not (name.startswith('P_') and head and head.startswith(b'p_')):
                return False
            if p+n > len(raw):
                return False
            p += n
        return True

    p = raw.index(b'[HUD]\r\nCTRLSecFire=')
    docs = []
    if not matches(p, 'HUD'):
        raise ValueError('HUD language group mismatch')
    docs.append(('HUD', p, sizes['HUD'][0]))
    p = raw.index(b'[Test]\r\nTextTest1=', p+sum(sizes['HUD']))
    for name in ('MemoryStick', 'HINT', 'ComputerInterface'):
        if not matches(p, name):
            raise ValueError(f'{name} localization group mismatch')
        docs.append((name,p,sizes[name][0]))
        p += sum(sizes[name])
    while p < len(raw)-1:
        names = [name for name in sizes if name.startswith('P_') and matches(p, name)]
        if len(names) != 1:
            raise ValueError(f'Unresolved level group at {p}, {names}, {raw[p:p+95]!r}')
        name, = names
        docs.append((name,p,sizes[name][0]))
        p += sum(sizes[name])
    if p != len(raw)-1:
        raise ValueError(f'Unparsed tail at {p}/{len(raw)}')
    return docs


def values(doc):
    section = ''
    offset = 0
    for line_no, line in enumerate(doc.split(b'\n'), 1):
        body = line.removesuffix(b'\r')
        match = HEADER.fullmatch(body.strip())
        if match:
            section = match.group(1).decode('latin1')
        elif body.strip() and not body.lstrip().startswith((b';', b'//')):
            key, sep, value = body.partition(b'=')
            if sep and key.strip() and value.strip():
                yield section, key.strip().decode('latin1'), line_no, offset+len(key)+1, value
        offset += len(line)+1


def patch_doc(doc, edits):
    """Replace values by English id, preserving the INT byte extent and other fields.

    Supply only ids for this document. Values are bytes in the chosen game encoding.
    """
    if not edits:
        return doc
    parts = []
    cursor = 0
    seen = set()
    expected = []
    for section,key,line,p,v in values(doc):
        ident = hashlib.sha256(v).hexdigest()[:20]
        new = edits.get(ident, v)
        if ident in edits:
            if not isinstance(new, bytes) or not new.strip() or any(c in new for c in (0,10,13)):
                raise ValueError(f'Invalid value bytes for {section}/{key}')
            parts.extend((doc[cursor:p],new))
            cursor = p+len(v)
            seen.add(ident)
        expected.append((section,key,line,new))
    if seen != edits.keys():
        raise ValueError(f'Missing English ids in source INT: {sorted(edits.keys()-seen)}')
    parts.append(doc[cursor:])
    result = b''.join(parts)
    spare = len(doc)-len(result)
    if spare < 0:
        raise ValueError(f'INT needs {-spare} extra bytes')
    if spare:
        # Put padding on blank lines, never in the last displayed value.
        if not result.endswith(b'\n'):
            if spare < 2:
                raise ValueError('Cannot add a blank padding line')
            result += b'\r\n'
            spare -= 2
        # Keep padding lines short for the game's line reader.
        rows, tail = divmod(spare, 64)
        result += (b' '*62+b'\r\n')*rows + b' '*tail
    actual = [(s,k,line,v) for s,k,line,_,v in values(result)]
    if len(result) != len(doc) or actual != expected:
        raise ValueError('INT readback mismatch')
    return result


def write_rows(path, rows):
    with path.open('w', encoding='utf-8', newline='\n') as out:
        for r in rows:
            out.write(json.dumps(r, ensure_ascii=False)+'\n')


def scan():
    work = ROOT/'work/text'
    out = ROOT/'translation'
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(exist_ok=True)
    docs, spots = {}, {}
    with stock_disc() as disc:
        img = disc.files['SC_N.IMG']
        def read(p,n):
            return disc.read(img.offset+p,n)
        members = catalog(read, img.size)
        c = members['COMMON.LIN']
        common, _ = decode_lin(read(c.offset,c.size))
        sizes = size_directory(common)
        for name, m in members.items():
            if name == 'COMMON.LIN' or not name.endswith('.LIN'):
                continue
            raw, _ = decode_lin(read(m.offset,m.size))
            spans = locate_docs(raw, sizes)
            spots[name] = {}
            for base, p, n in spans:
                data = raw[p:p+n]
                if docs.setdefault(base,data) != data or base in spots[name]:
                    raise ValueError(f'Duplicate mismatched document {name}/{base}')
                spots[name][base] = p
            print(name, [s[0] for s in spans], flush=True)
    ledger = {}
    for base, data in docs.items():
        for section,key,line,p,v in values(data):
            ident = hashlib.sha256(v).hexdigest()[:20]
            en = v.decode('latin1')
            entry = ledger.setdefault(ident, dict(id=ident, en=en, references=[]))
            if entry['en'] != en:
                raise ValueError('English id collision')
            entry['references'].append([base,section,key,line,p])
    write_rows(out/'英文原文.jsonl', ledger.values())
    memory = defaultdict(set)
    for name in ('sc3-chaos-theory', 'sc4-double-agent'):
        with (ROOT.parent / name / 'translation/译文库.jsonl').open(encoding='utf-8') as f:
            for r in map(json.loads, f):
                en = r.get('en', r.get('source'))
                zh = r.get('zh', r.get('translation'))
                if en and zh and en != zh:
                    memory[en].add(zh)
    write_rows(out/'系列同文候选.jsonl',
               (dict(id=r['id'],en=r['en'],candidates=sorted(memory[r['en']]))
                for r in ledger.values() if r['en'] in memory))
    index = dict(documents={k:dict(size=len(v),sha256=hashlib.sha256(v).hexdigest())
                            for k,v in docs.items()}, locations=spots,
                 absent_from_level_streams=sorted(sizes.keys()-docs.keys()))
    (work/'locations.json').write_text(json.dumps(index,indent=2), encoding='utf-8')
    print(len(ledger), 'unique', sum(len(r['references']) for r in ledger.values()), 'fields')


if __name__ == '__main__':
    scan()
