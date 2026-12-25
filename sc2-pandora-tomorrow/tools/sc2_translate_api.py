"""Draft one deduplicated English group through this project's Google channel."""
import os
import argparse
import collections
import datetime
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request

from sc2_disc import LIB, ROOT
from sc2_draft_pilot import MODELS


OUT = ROOT / 'translation' / 'full'
PROTECTED = re.compile(r'\\n|\r\n|[\r\n\tÚÛÙý]|%\d*\.?\d*[sdiufx]')
MARKER = re.compile(r'@@[0-9]+@@')
LOCAL = {'4974612444d9ebd863b1','8d73c52defebe83df482'}
BIO = re.compile(r'\b(?:pox|smallpox|variola|aerosol|pathogen|bioweapon|biological|vaccine|anthrax|virus|viral|contagion|dispersal|contamination)\b',re.I)


def load(path):
    if not path.exists():
        return []
    with path.open(encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def requires_local(row):
    return row['id'] in LOCAL or BIO.search(row['en']) is not None


def reserve(model,group,count):
    day=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
    prior=sum(r['day']==day and r['model']==model for r in load(ROOT/'translation/API调用.jsonl'))
    with sqlite3.connect(OUT/'api_usage.sqlite', timeout=30) as db:
        db.execute('CREATE TABLE IF NOT EXISTS calls(day TEXT, model TEXT, part TEXT, rows INTEGER)')
        db.execute('BEGIN IMMEDIATE')
        used=db.execute('SELECT count(*) FROM calls WHERE day=? AND model=?',(day,model)).fetchone()[0]
        if used+prior >= 500:
            return False
        db.execute('INSERT INTO calls VALUES (?,?,?,?)',(day,model,group,count))
        return True


def protect(source):
    # Preserve formatting, including runs of terminal newlines omitted by models.
    outer=re.fullmatch(r'((?:\\n|\s)*?)(.*?)([ \t\r\n]*(?:\\n[ \t\r\n]*)*)',source,re.S)
    prefix,body,suffix=outer.groups()
    while body.startswith((' ','\t','\n','\r','\\n')):
        n=2 if body.startswith('\\n') else 1
        prefix+=body[:n]
        body=body[n:]
    tokens=[]
    def sub(m):
        tokens.append(m.group())
        return f'@@{len(tokens)-1}@@'
    body=PROTECTED.sub(sub,body)
    for a,b in (('\x19',"'"),('\x92',"'"),('\x18',"'"),('\x85','…')):
        body=body.replace(a,b)
    return body,prefix,suffix,tokens


def restore(value,fmt):
    body,prefix,suffix,tokens=fmt
    value=value.strip()
    markers=[f'@@{i}@@' for i in range(len(tokens))]
    if MARKER.findall(value)!=markers or not value or any(c in value for c in '\r\n\t'):
        raise ValueError('Unpreserved visible text or protected token')
    return prefix+MARKER.sub(lambda m:tokens[int(m.group()[2:-2])],value)+suffix


def run(args):
    rows=load(OUT/f'{args.group}.jsonl')
    if not rows:
        raise SystemExit('Empty or missing group input')
    dest=OUT/f'{args.group}_api.jsonl'
    def finished():
        return {r['id']:r['en'] for filename in (dest,OUT/f'{args.group}_zh.jsonl',
                OUT/f'{args.group}_hold.jsonl') for r in load(filename)}
    done=finished()
    missing=[r for r in rows if done.get(r['id'])!=r['en'] and not requires_local(r)]
    print('pending',len(missing),'local review',sum(requires_local(r) for r in rows),flush=True)
    if not missing:
        return
    glossary=(ROOT/'translation/术语表.md').read_text(encoding='utf-8')
    prompt=('把《细胞分裂2 明日潘多拉》PS2单人游戏的英文显示文字翻译成简体中文，译文简洁自然，人物说话自然；'
            '角色前缀译为中文加全角冒号。保留剧情、否定、数量、任务条件、按钮和型号，明确意思即可。'
            '游戏机制用手柄/角色语言表达；若有涉及现实武器制造、生物散播、侵入或规避安保的细节，'
            '仅表达游戏叙事意图与任务目标。普通人名按常用中文音译，制作人员真名保留原拼写，翻译职务。'
            '按原顺序原样保留形如@@0@@的标记，不添换行。若内容纯为编号、代号或网站则原样。'
            'JSON只返回数组，每行对象含输入的整数 i 和字符串 zh。不要返回英文、备注、解释、Markdown 或多余字段。\n'
            + glossary+'\n')
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if not key:
        raise RuntimeError('Set GEMINI_API_KEY environment variable before running API drafting.')
    offset=0
    batch_no=0
    while offset<len(missing) and (not args.limit or batch_no<args.limit):
        batch=[]
        chars=0
        done=finished()
        while offset<len(missing) and len(batch)<args.batch:
            row=missing[offset]
            if done.get(row['id'])==row['en']:
                offset+=1
                continue
            if batch and chars+len(row['en'])>args.chars:
                break
            batch.append(row)
            chars+=len(row['en'])
            offset+=1
        if not batch:
            continue
        batch_no+=1
        formatted=[protect(r['en']) for r in batch]
        package=[{'i':i,'en':fmt[0]} for i,fmt in enumerate(formatted)]
        body=json.dumps({'contents':[{'parts':[{'text':prompt+json.dumps(package,ensure_ascii=False)}]}],
                         'generationConfig':{'responseMimeType':'application/json','maxOutputTokens':20000}}).encode()
        attempted=False
        for model in MODELS:
            if not reserve(model,args.group,len(batch)):
                print(model,'daily limit',flush=True)
                continue
            attempted=True
            req=urllib.request.Request('https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent',
                                      data=body,headers={'Content-Type':'application/json','x-goog-api-key':key})
            try:
                with urllib.request.urlopen(req,timeout=100) as response:
                    response_data=json.load(response)
            except urllib.error.HTTPError as exc:
                print(model,'HTTP',exc.code,flush=True)
                if exc.code in (400,401,403):
                    raise SystemExit(2)
                continue
            except OSError as exc:
                print(model,type(exc).__name__,flush=True)
                continue
            candidates=response_data.get('candidates') or []
            parts=(candidates[0].get('content',{}).get('parts',[]) if candidates else [])
            if not parts:
                if response_data.get('promptFeedback',{}).get('blockReason') or (candidates and candidates[0].get('finishReason')=='SAFETY'):
                    with (OUT/f'{args.group}_hold.jsonl').open('a',encoding='utf-8') as hold:
                        for row in batch:
                            hold.write(json.dumps(dict(id=row['id'],en=row['en']),ensure_ascii=False)+'\n')
                    print('provider content hold; batch for local review',flush=True)
                    break
                print(model,'empty response',flush=True)
                continue
            try:
                answers=json.loads(''.join(p.get('text','') for p in parts if not p.get('thought')))
                if not isinstance(answers,list):
                    raise ValueError('Not an array')
            except (ValueError,TypeError):
                print(model,'invalid JSON; batch for local review',flush=True)
                break
            good=[r for r in answers if isinstance(r,dict) and type(r.get('i')) is int and
                  0<=r['i']<len(batch) and isinstance(r.get('zh'),str)]
            freq=collections.Counter(r['i'] for r in good)
            saved=0
            with dest.open('a',encoding='utf-8',newline='\n') as out:
                for answer in good:
                    i=answer['i']
                    if freq[i]!=1:
                        continue
                    try:
                        target=restore(answer['zh'],formatted[i])
                    except ValueError:
                        continue
                    out.write(json.dumps(dict(id=batch[i]['id'],en=batch[i]['en'],zh=target,origin=model),ensure_ascii=False)+'\n')
                    saved+=1
            print(args.group,batch_no,model,f'{saved}/{len(batch)}',flush=True)
            break
        else:
            if attempted and args.retry:
                print('Three services unavailable; retry after 300 seconds',flush=True)
                return False
            raise SystemExit('All configured models unavailable; retain completed drafts')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('group',choices=['a','b','c'])
    cli.add_argument('--batch',type=int,default=52)
    cli.add_argument('--chars',type=int,default=7000)
    cli.add_argument('--limit',type=int,default=0)
    cli.add_argument('--retry',action='store_true',help='Retry transient service failures every five minutes')
    opts=cli.parse_args()
    if min(opts.batch,opts.chars)<1 or opts.limit<0:
        cli.error('Invalid batch limit')
    while run(opts) is False:
        time.sleep(300)
