"""Merge verified IDs, local revisions and the series memory in source order."""
import json
import re
from collections import Counter
from sc2_disc import ROOT
from sc2_inventory import write_rows
from sc2_translate_api import PROTECTED, OUT, load
from sc2_full_launcher import SHORT


def merge():
    sources=load(OUT/'ledger.jsonl')
    selected={r['id']:r for r in load(OUT/'reuse.jsonl')}
    for group in 'abc':
        for suffix in ('_api','_zh'):
            for row in load(OUT/f'{group}{suffix}.jsonl'):
                selected[row['id']]=row
    manual=json.loads((OUT/'人工审校.json').read_text(encoding='utf8'))
    review=json.loads((OUT/'c_review.json').read_text(encoding='utf8'))
    result=[]; stats=Counter()
    for r in sources:
        key=r['id'];en=r['en']
        draft=selected.get(key)
        if draft and draft['en']!=en:raise ValueError('Source differs: '+key)
        if key in manual:zh=manual[key];origin='本地审校'
        else:
            zh=review.get(key,draft['zh']);origin=draft.get('origin','本地审校')
        zh=zh.replace('游戏热成像中','热成像下').replace('\u3000',' ').replace('\xa0',' ')
        zh=re.sub(r'^达拉丹多阿\s*0\d\d\s*[：:]','民兵：',zh)
        zh=re.sub(r'^雇佣兵([AB])：',lambda m:'雇佣兵'+{'A':'甲','B':'乙'}[m[1]]+'：',zh)
        if key=='4fb2cb14a0264ce7e819':zh='兰伯特：靠她才能查清诺曼·索斯和恐怖分子的联系。'
        if not zh.strip() or '\0' in zh:raise ValueError('Empty or damaged value: '+key)
        fmt=PROTECTED.findall
        if fmt(en)!=fmt(zh):
            # Dossier and title reflow affects line breaks only.
            if key not in ('4974612444d9ebd863b1','8d73c52defebe83df482','6e032c88dcf55cb91a70') or (
                    [x for x in fmt(en) if x not in ('\\n','\n')]!=[x for x in fmt(zh) if x not in ('\\n','\n')]):
                raise ValueError('Changed formatting contract: '+key)
        for path,_,field,_,_ in r['references']:
            if path=='SLUS_209.58' and int(field,16) in SHORT:
                zh=SHORT[int(field,16)];origin='启动字库限宽审定'
        status='译定' if zh!=en else '保留原样'
        result.append(dict(id=key,en=en,zh=zh,origin=origin,status=status,context='/'.join(r['references'][0][:3]),
                           occurrences=len(r['references'])))
        stats[status]+=1
    by_id={r['id']:r for r in result}
    for r in load(OUT/'单人系统提示.jsonl'):
        if r['id'] in by_id:
            old=by_id[r['id']]
            if (old['en'],old['zh'])!=(r['en'],r['zh']):raise ValueError('System text conflicts with memory')
            old['occurrences']+=r['occurrences']
        else:
            result.append(r);by_id[r['id']]=r;stats[r['status']]+=1
    if len(result)!=len({r['id'] for r in result}):raise ValueError('Duplicate merge record')
    write_rows(ROOT/'translation/译文库.jsonl',result)
    print(len(result),dict(stats),sum(r['occurrences'] for r in result))

if __name__=='__main__':merge()
