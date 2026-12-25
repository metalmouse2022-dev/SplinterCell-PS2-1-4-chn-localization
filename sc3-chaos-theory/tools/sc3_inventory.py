"""Index SC3 LOC files inside the offline levels. Use stock English for v001's two edited LINs."""
import json
import re
import sys
import struct
import uuid
from collections import Counter, defaultdict
from pathlib import Path

from build_sc3_pilot import ROOT, CHDMAN, MEMBER_SHA, View, read_catalog, disc_extent
from build_scda_playtest_iso import decode
from sc3_pilot_resources import read_loc, sha, name_at, number
from inspect_scda_resources import Disc
from scda_full_loc import directory_entries
from scan_scda_english import LANGUAGES
from sc3_text_id import source_reference

OUT = ROOT/'translation/full'
PILOT = ROOT/'build/SC3_US_zhCN_v001.iso'
CHD = ROOT/'1673175307.chd'
V001 = 'f5bfb7983c8d27dac674bad41c45a6a9f0bfe161925cd844e6ec07c8bf35f51c'
START = re.compile(rb'[\x01-\xff]\x00\x00\x00[\x02-\x80]\x00\x00\x00[A-Za-z0-9_]\x00[A-Za-z0-9_]\x00')
LANG = re.compile(rb'\\Localization\\([^\\]+)_(int|deu|esp|fra|ita)\.loc$',re.I)


class StockMembers:
    def __init__(self, stream):
        self.view = View(stream, 17161*2048, 1545605637)
        self.catalog = read_catalog(self.view.read,self.view.size)
        scratch = ROOT/'build'/('.stock_'+uuid.uuid4().hex+'.bin')
        try:
            disc = Disc(CHD,CHDMAN,scratch)
            umd=disc.files['OFF_LINS.UMD']
            def read(offset,size):
                return disc.read(umd.offset+offset,size)
            original=read_catalog(read,umd.size)
            self.original=original
            self.stock={e.name:read(e.offset,e.size) for e in original.lins if e.name in MEMBER_SHA}
            if {k:sha(v) for k,v in self.stock.items()}!=MEMBER_SHA:
                raise ValueError('Stock source fingerprint mismatch')
        finally:
            scratch.unlink(missing_ok=True)

    def load(self,e):
        if e.name in self.stock:
            return self.stock[e.name]
        return self.view.read(e.offset,e.size)


def loc_span(buf,start,allowed,maximum):
    pos=start+4
    total=0
    limit=min(len(buf),start+maximum)
    for _ in range(number(buf,start)):
        size=number(buf,pos)
        if not 2<=size<=320 or size%2: return
        pos+=4+size
        keys=number(buf,pos)
        if keys>4000: return
        pos+=4
        for _ in range(keys):
            length,size=struct.unpack_from('<II',buf,pos)
            if size%2 or not 2<=size<=400 or length>100000: return
            pos+=8+size
            if pos+4>limit:return
            total+=length
    if number(buf,pos)!=total:return
    extent=pos+4+total*2-start
    if extent in allowed and start+extent<=limit:return extent


def inventory(common):
    sizes=defaultdict(set)
    for path,pos in directory_entries(common).items():
        m=LANG.search(path)
        if m:sizes[number(common,pos+4)].add(tuple(v.decode() for v in m.groups()))
    end=0
    hits=[]
    for m in START.finditer(common):
        at=m.start()
        if at<end:continue
        try: size=loc_span(common,at,sizes,max(sizes))
        except (IndexError,struct.error):continue
        if not size:continue
        raw=common[at:at+size]
        try: _,rows=read_loc(raw)
        except (UnicodeError,ValueError):continue
        end=at+size
        hits.append((at,size,sha(raw),rows))
    return sizes,hits


def jsonl(file,rows):
    with file.open('w',encoding='utf-8',newline='\n') as f:
        for row in rows:f.write(json.dumps(row,ensure_ascii=False)+'\n')


if __name__=='__main__':
    OUT.mkdir(parents=True,exist_ok=True)
    index={}
    texts={}
    with PILOT.open('rb') as f:
        stock=StockMembers(f)
        for e in stock.catalog.lins:
            c=decode(stock.load(e))
            sizes,hits=inventory(c)
            if len(hits)%5:
                print('UNBALANCED',e.name,len(hits))
            stride=len(hits)//5
            members=[]
            for i in range(stride):
                options=[{n for n,lang in sizes[hits[j*stride+i][1]] if lang==language} for j,language in enumerate(LANGUAGES)]
                names=sorted(set.intersection(*options))
                at,size,digest,rows=hits[i]
                if not names:print('UNMATCHED',e.name,i,[hits[j*stride+i][1] for j in range(5)])
                members.append(dict(at=at,size=size,digest=digest,names=names))
                texts[digest]=[(s,k,source_reference(v)) for s,k,_,v in rows]
            index[e.name]=members
            print(e.name,len(hits),len(members),flush=True)
    (OUT/'locations.json').write_text(json.dumps(index,ensure_ascii=False),encoding='utf-8')
    (OUT/'sources.json').write_text(json.dumps(texts,ensure_ascii=False),encoding='utf-8')
