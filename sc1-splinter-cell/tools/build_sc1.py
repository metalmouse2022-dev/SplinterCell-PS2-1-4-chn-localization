"""Build and verify the SC1 Simplified Chinese PS2 test disc directly from the stock CHD."""
import argparse
import hashlib
import json
import os
import subprocess
from collections import Counter
from pathlib import Path

from sc1_disc import BOOT, CHD, CHDMAN, ROOT, SIZE, Disc, catalog, sha
from sc1_font import patch_common_fonts
from sc1_font_pack import pack
from sc1_repack import repack
from sc1_startup import startup_patches
from sc1_text import decode_lin, locate_docs, patch_doc, size_directory, values

STOCK_SHA = '909e121517400368c529b11fd3097a6443147bfcb9021796288d051696fab104'
PILOT = ROOT/'translation/试玩文本.json'


class ISO(Disc):
    def __init__(self, stream):
        self.stream = stream
        self.iso_size = SIZE
        super().__init__(None,None,None)
        boot = self.files['SYSTEM.CNF']
        if self.iso_size!=SIZE or self.read(boot.offset,boot.size)!=BOOT:
            raise ValueError('SC1 version mismatch')

    def sectors(self,start,count):
        self.stream.seek(start*2048)
        return self.stream.read(count*2048)

    def read(self, pos, length):
        if not 0<=pos<=pos+length<=SIZE:
            raise ValueError('Invalid ISO range')
        self.stream.seek(pos)
        result = self.stream.read(length)
        if len(result)!=length:
            raise EOFError('Truncated ISO')
        return result


def img_catalog(disc):
    img = disc.files['SC_N.IMG']
    def read(pos,size):
        return disc.read(img.offset+pos,size)
    return img,read,catalog(read,img.size)


def plan(disc):
    data = json.loads(PILOT.read_text('utf8'))
    by_id = {}
    charmap = data['mapping']
    inverse = {v:k for k,v in charmap.items()}
    for row in data['rows']:
        if sha(row['en'].encode('latin1'))[:20]!=row['id']:
            raise ValueError('Incorrect English source ID')
        encoded = bytes(charmap[t] if t in charmap else ord(t) for t in row['tokens'])
        if ''.join(inverse.get(c,chr(c)) for c in encoded)!=row['zh']:
            raise ValueError('Chinese text did not round-trip')
        by_id[row['id']]=encoded
    writes, pictures = startup_patches(disc)
    img,read,members = img_catalog(disc)
    m = members['COMMON.LIN']
    stored = read(m.offset,m.size)
    raw,_ = decode_lin(stored)
    sizes = size_directory(raw)
    patched = patch_common_fonts(raw,charmap,pack)
    writes.append((img.offset+m.offset,repack(stored,raw,patched)))
    digest = {m.path:sha(patched)}
    stock_texts = {}
    translated = {}
    occurrences = Counter()
    for name,m in members.items():
        if name=='COMMON.LIN' or not name.endswith('.LIN'):
            continue
        original = read(m.offset,m.size)
        raw,_ = decode_lin(original)
        edited = bytearray(raw)
        for doc,off,length in locate_docs(raw,sizes):
            source = raw[off:off+length]
            if doc not in stock_texts:
                group = raw[off:off+sum(sizes[doc])]
                if set(group)&inverse.keys():
                    raise ValueError(f'Font mapping overwrites source localization bytes in {doc}')
                stock_texts[doc]=sha(group)
                scope = [sha(v).lower()[:20] for _,_,_,_,v in values(source)]
                inputs = {key:by_id[key] for key in scope if key in by_id}
                translated[doc] = (patch_doc(source,inputs),[k for k in scope if k in inputs])
            elif sha(raw[off:off+sum(sizes[doc])])!=stock_texts[doc]:
                raise ValueError(f'Inconsistent repeated localization {doc}')
            text, ids = translated[doc]
            edited[off:off+length] = text
            occurrences.update(ids)
        if edited!=raw:
            blob = repack(original,raw,bytes(edited))
            writes.append((img.offset+m.offset,blob))
            digest[name]=sha(edited)
    if occurrences.keys()!=by_id.keys():
        raise ValueError(f'Unwritten IDs {by_id.keys()-occurrences.keys()}')
    report = dict(serial='SLUS_206.52',version='1.02',source_sha256=STOCK_SHA,bytes=SIZE,
                  pictures=pictures,lin_sha256=digest,unique_values=len(occurrences),
                  occurrences=sum(occurrences.values()),per_id=occurrences,
                  chars=len(charmap),english_docs=len(translated))
    return sorted(writes),report


def patched_hash(stream,writes):
    digest=hashlib.sha256()
    end=0
    for off,blob in [*writes,(SIZE,b'')]:
        if not end<=off<=off+len(blob)<=SIZE:
            raise ValueError('Overlap or invalid output extent')
        stream.seek(end)
        while end<off:
            data=stream.read(min(8<<20,off-end))
            if not data:
                raise EOFError('Truncated source')
            digest.update(data)
            end+=len(data)
        digest.update(blob)
        end=off+len(blob)
    return digest.hexdigest()


def verify(disc, report):
    for name,digest in report.get('executables',{}).items():
        f=disc.files[name]
        if sha(disc.read(f.offset,f.size))!=digest:
            raise ValueError('Final executable mismatch: '+name)
    for pic in report['pictures']:
        if sha(disc.read(pic['offset'],pic['size']))!=pic['sha256']:
            raise ValueError('Final picture mismatch')
    _,read,members=img_catalog(disc)
    for name,h in report['lin_sha256'].items():
        m=members[name]
        if sha(decode_lin(read(m.offset,m.size))[0])!=h:
            raise ValueError(f'Final LIN failed readback: {name}')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,default=ROOT/'build/SC1_US_zhCN_v001.iso')
    parser.add_argument('--use-staged',action='store_true',help='Use the already extracted, SHA-verified .iso.partial')
    parser.add_argument('--wide-ledger',type=Path,help='Use the reviewed bilingual ledger with the wide renderer')
    args=parser.parse_args()
    output=args.output.resolve()
    output.parent.mkdir(parents=True,exist_ok=True)
    stage=output.with_suffix('.iso.partial')
    cue=output.with_suffix('.cue')
    report_path=output.with_suffix('.json')
    if output.exists() or report_path.exists():
        raise FileExistsError(output)
    if not args.use_staged:
        if stage.exists() or cue.exists():
            raise FileExistsError(stage)
        subprocess.run([CHDMAN,'extractcd','-i',CHD,'-o',cue,'-ob',stage],check=True)
    if stage.stat().st_size!=SIZE or 'TRACK 01 MODE1/2048' not in cue.read_text('ascii'):
        raise ValueError('Unexpected CHD track')
    with stage.open('r+b') as f:
        if hashlib.file_digest(f,'sha256').hexdigest()!=STOCK_SHA:
            raise ValueError('Wrong stock ISO SHA-256')
        if args.wide_ledger:
            from sc1_full import wide_plan
            writes,report=wide_plan(ISO(f),args.wide_ledger,img_catalog)
            report.update(serial='SLUS_206.52',version='1.02',source_sha256=STOCK_SHA,bytes=SIZE)
        else:
            writes,report=plan(ISO(f))
        expected=patched_hash(f,writes)
        for pos,blob in writes:
            f.seek(pos)
            f.write(blob)
        f.flush()
        os.fsync(f.fileno())
        verify(ISO(f),report)
        f.seek(0)
        final=hashlib.file_digest(f,'sha256').hexdigest()
        if final!=expected:
            raise ValueError('Final disc differs from the intended patch')
    report.update(iso_sha256=final,offline_verified=True,runtime_tested=False)
    with report_path.open('x',encoding='utf8') as out:
        json.dump(report,out,indent=2,ensure_ascii=False)
    stage.rename(output)
    cue.unlink()
    print(output,final,report['unique_values'],report['occurrences'])


if __name__=='__main__':
    main()

