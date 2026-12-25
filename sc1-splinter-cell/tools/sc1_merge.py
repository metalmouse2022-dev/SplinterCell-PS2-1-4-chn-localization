"""Merge partial drafts/series memory and review corrections against the stock ID ledger."""
import argparse
import json
import re
from collections import Counter
from pathlib import Path

from sc1_disc import ROOT, sha
from sc1_text_prepare import TOKENS

OUT=ROOT/'translation'
WORK=ROOT/'work'
MASTER=OUT/'英文原文.jsonl'
NAMES={'费雪':'费舍尔','费舍爾':'费舍尔','菲舍尔':'费舍尔','兰勃特':'兰伯特','尼柯拉泽':'尼科拉泽',
       '尼古拉泽':'尼科拉泽','古尔根尼泽':'古尔格尼泽','格林柯':'格林科','多赫蒂':'多尔蒂',
       '卡利纳特克':'卡利纳泰克','格里姆斯多提尔':'格里姆斯多蒂尔','卡利纳科技':'卡利纳泰克',
       '卡林纳泰克':'卡利纳泰克','孔菲荣':'孔飞荣','尼可拉泽':'尼科拉泽','威尔克士':'威尔克斯'}
TOKENS_ALL=re.compile(r'\\n|%[dsif]|[ÙÚÛý]|\t')


def rows(p):
    with p.open(encoding='utf8') as f:
        if p.suffix=='.jsonl':
            return list(map(json.loads,f))
        return json.load(f)


def merge(output,allow_partial):
    master=rows(MASTER)
    picks={}
    for p in [OUT/'API初稿.jsonl',WORK/'bulk_local.json',*sorted(WORK.glob('manual_*.json')),
              WORK/'bulk_review.json',WORK/'final_review.json']:
        if p.exists():
            for r in rows(p):
                picks[r['id']]=r
    output_rows=[]
    missing=[]
    for row in master:
        ident,en=row['id'],row['en']
        r=picks.get(ident)
        if r is None:
            missing.append(row)
            continue
        if r['en']!=en or sha(en.encode('latin1'))[:20]!=ident:
            raise ValueError(f'Stale source {ident}')
        zh=r['zh']
        if zh!=en:
            for wrong,correct in NAMES.items():
                zh=zh.replace(wrong,correct)
            zh=zh.replace('\u3000',' ').replace('\xa0',' ').replace('\u200b','')
            # Match the tab stops of the two-column original case-file forms.
            if r'DOB:'+'\t\t' in en and r'AO:'+'\t\t' in en:
                zh=re.sub(r'(出生日期：|行动区：)\t+',r'\1\t\t',zh)
        if not zh.strip() or TOKENS_ALL.findall(zh)!=TOKENS_ALL.findall(en) or '\r' in zh or '\n' in zh:
            raise ValueError(f'Control or line mismatch at {ident} {row["references"][0][:3]}')
        output_rows.append(dict(id=ident,en=en,zh=zh,origin=r.get('origin',r.get('model')),
                                context=row['references'][0][:3]))
    if missing and not allow_partial:
        raise ValueError(f'{len(missing)} untranslated source IDs')
    tmp=output.with_suffix('.tmp')
    with tmp.open('w',encoding='utf8',newline='\n') as f:
        for r in output_rows:
            f.write(json.dumps(r,ensure_ascii=False)+'\n')
    tmp.replace(output)
    print(len(output_rows),'handled',sum(r['en']!=r['zh'] for r in output_rows),'changed',len(missing),'pending')


if __name__=='__main__':
    c=argparse.ArgumentParser()
    c.add_argument('--partial',action='store_true')
    opts=c.parse_args()
    merge(WORK/'部分校对稿.jsonl' if opts.partial else OUT/'译文库.jsonl',opts.partial)

