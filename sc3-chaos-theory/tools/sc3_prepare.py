"""Build a deduplicated ledger and three context-preserving work lists."""
import json
import re
from pathlib import Path
from sc3_inventory import ROOT, OUT, jsonl
from sc3_text_id import source_id

TOKENS=re.compile(r'\\[nrtv]|%[-+.#0-9]*[a-zA-Z%]|\$[A-Za-z0-9_]+|<[^<>]+>|\{[^{}]+\}|[\x01-\x1f\ue000-\uf8ff]')
def readj(p):return json.loads(p.read_text('utf-8'))
def compact(s):return re.sub(r'\\[nrtv]', '', s).strip()

if __name__=='__main__':
    idx=readj(OUT/'locations.json')
    resources=readj(OUT/'sources.json')
    names={r['digest']:r['names'][0] for entries in idx.values() for r in entries}
    old={}
    with (ROOT.parent / 'sc4-double-agent/translation/译文库.jsonl').open(encoding='utf-8') as f:
        for line in f:
            r=json.loads(line)
            if r['status']=='translated':old.setdefault(r['source'].casefold(),set()).add(r['translation'])
    locked={r['en']:r['zh'] for r in readj(ROOT/'translation/灯塔小样_v001.json')}
    ledger={}
    for h,rr in resources.items():
        for s,k,v in rr:
            if not v.strip(): continue
            context=f'{names[h]}/{s}/{k}'
            if v not in ledger:
                id=source_id(v)
                ledger[v]=dict(id=id,en=v,context=context,occurrences=[])
            ledger[v]['occurrences'].append([h,s,k])
    tasks=[];seed=[]
    for v,r in ledger.items():
        folded=old.get(v.casefold(),set())
        if v in locked:
            zh=locked[v];source='v001'
        elif len(folded)==1 and TOKENS.findall(v)==TOKENS.findall(next(iter(folded))):
            zh=next(iter(folded));source='SC4'
        elif not re.search(r'[a-zA-Z]',TOKENS.sub('',v)):
            zh=v;source='symbol'
        else:
            tasks.append(r);continue
        seed.append(dict(id=r['id'],zh=zh,origin=source))
    jsonl(OUT/'ledger.jsonl',ledger.values())
    jsonl(OUT/'reuse.jsonl',seed)
    counts=[0,0,0]; groups=[[] for _ in counts]
    for i in range(0,len(tasks),35):
        chunk=tasks[i:i+35];g=counts.index(min(counts))
        for r in chunk:groups[g].append({k:r[k] for k in ('id','en','context')})
        counts[g]+=sum(len(r['en']) for r in chunk)
    for g,rows in zip('abc',groups):jsonl(OUT/(g+'.jsonl'),rows)
    print('seed',len(seed),'groups',[len(x) for x in groups],counts)
