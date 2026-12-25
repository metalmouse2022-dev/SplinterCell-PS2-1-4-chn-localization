"""Build a deduplicated single-player English ledger and three translation jobs."""
import json
import re
from collections import defaultdict
from sc2_disc import ROOT, catalog, sha, stock_disc, unpack
from sc2_inventory import write_rows, series_memory

OUT = ROOT/'translation/full'
START_FIELDS = (0x8c540,0x8c560,0x8c580,0x8c5a0,0x8c5b4,0x8c5c8,0x8c5e0,0x8c600,0x8c620,0x8c640,0x8c660)
# Summaries for technical dossiers; preserve the story objective.
SUMMARIES = {
 '4974612444d9ebd863b1':'主题：镅-239的军事风险评估\\n情报摘要：对方可能利用这种放射性材料开发武器。第三梯队需要查明其去向，阻止进一步利用。',
 '8d73c52defebe83df482':'主题：ND133装置档案\\n上传：30/03/06 04:23\\n情报摘要：ND133原为运输敏感样本而设计。装置若落入敌方手中，可能危及平民。务必找回并交给专业人员处置。',
}

def ident(text):
    return sha(text.encode('latin1'))[:20]

def build():
    OUT.mkdir(exist_ok=True,parents=True)
    rows={r['id']:r for r in map(json.loads,(ROOT/'translation/英文原文.jsonl').open(encoding='utf8'))}
    def add(en, ref):
        r=rows.setdefault(ident(en),dict(id=ident(en),en=en,references=[]))
        r['references'].append(ref)
    for row in map(json.loads,(ROOT/'translation/待判行.jsonl').open(encoding='utf8')):
        add(row['raw'],[row['path'],row['section'],'@continuation',1,row['line']])
    pilot=json.loads((ROOT/'translation/开场小样.json').read_text(encoding='utf8'))
    locked={ident(en):zh for en,zh in [*pilot['launcher'],*pilot['HUD'].values()]}
    locked.update({k:v.replace('|','') for k,v in pilot['opening'].items()})
    locked.update(SUMMARIES)
    with stock_disc() as disc:
        exe=disc.files['SLUS_209.58']; b=disc.read(exe.offset,exe.size)
        for p in START_FIELDS:
            start=int.from_bytes(b[p:p+4],'little')-0x1fff80
            en=b[start:b.index(0,start)].decode('latin1')
            add(en,['SLUS_209.58','Launcher',hex(p),1,start])
        img=disc.files['SW_N.IMG']
        def read(p,n):return disc.read(img.offset+p,n)
        files=catalog(read,img.size)
        for path in ('CORE.INT','ENGINE.INT',*(p for p in files if re.fullmatch(r'\d\S*\.INT',p))):
            m=files[path]; raw=unpack(m,read(m.offset,m.size)); section=''
            for line_no,line in enumerate(raw.decode('latin1').split('\n'),1):
                line=line.rstrip('\r')
                if line.startswith('['):section=line.strip('[]');continue
                key,sep,en=line.partition('=')
                if sep and en.strip() and not key.startswith((';','//')) and section not in ('Public','Language','ServerCommandlet') and not re.match(r"(?i)(sound|texture)'",en):
                    add(en,[path,section,key,1,line_no])
    history=series_memory()
    groups={k:[] for k in 'abc'}; accepted=[];pending=[]
    for row in rows.values():
        en=row['en']; id_=row['id']; ref=row['references'][0]
        context='/'.join(ref[:3]); out=dict(id=id_,en=en,context=context)
        if id_ in locked: target=locked[id_];origin='reviewed_plot_summary' if id_ in SUMMARIES else 'v002'
        elif not re.search('[a-zA-Z]',en) or re.fullmatch(r'\s*[\d_:./ -]+\s*',en):
            target=en;origin='verbatim'
        elif len(history.get(en,()))==1 and not re.search(r'(?:\\n|%|[ÚÙÛý])',en):
            target=next(iter(history[en]));origin='series_candidate'
        else:
            pending.append(out);continue
        accepted.append(dict(**out,zh=target,origin=origin))
    # Contiguous scene ranges allow a translator to hear adjacent replies together.
    total=sum(max(55,len(r['en'])) for r in pending);progress=0
    for r in pending:
        group='abc'[min(2,progress*3//total)]
        groups[group].append(r);progress+=max(55,len(r['en']))
    write_rows(OUT/'ledger.jsonl',rows.values());write_rows(OUT/'reuse.jsonl',accepted)
    for k,values in groups.items():write_rows(OUT/(k+'.jsonl'),values)
    print(len(rows),len(accepted),{k:len(v) for k,v in groups.items()})

if __name__=='__main__':build()
