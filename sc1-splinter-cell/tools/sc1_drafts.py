"""Translate local English display values using the configured series Gemini channel."""
import os
import argparse
import datetime
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'translation'
MODELS = ('gemini-4-hydrogen', 'gemini-3.5-flash-lite')
ENDPOINT = 'https://generativelanguage.googleapis.com/v1beta/models/'
LOG = OUT / 'API调用.jsonl'
DRAFT = OUT / 'API初稿.jsonl'
TOKENS = re.compile(r'\\n|%[dsif]|[\xd8-\xdf\xfd]')


def read_lines(path):
    if path.exists():
        with path.open(encoding='utf8') as f:
            yield from (json.loads(line) for line in f if line.strip())


def append(path, rows):
    with path.open('a', encoding='utf8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')


def request(rows, model, key):
    glossary = (OUT/'术语表.md').read_text('utf8')
    data = []
    for r in rows:
        marks = iter(range(len(TOKENS.findall(r['en']))))
        protected = TOKENS.sub(lambda _:f'{{B{next(marks)}}}', r['en'])
        data.append([r['id'],r.get('context',''),protected])
    task = ('把下列PS2《细胞分裂》英语玩家可见文字译为自然简练的简体中文。结合动作和游戏上下文。'
            '所有 {B0}、{B1} 等编号标记按原顺序原样保留，它们是按键、换行或格式符。保留数值。'
            '对白保留说话人，尽量简短。按输入顺序返回每项 [原id, 中文] 组成的 JSON 数组。\n'
            + glossary + '\n' + json.dumps(data,ensure_ascii=False))
    payload = {'contents':[{'parts':[{'text':task}]}],
               'generationConfig':{'responseMimeType':'application/json','maxOutputTokens':16384}}
    req = urllib.request.Request(ENDPOINT+model+':generateContent',data=json.dumps(payload).encode(),
                                 headers={'Content-Type':'application/json','x-goog-api-key':key})
    with urllib.request.urlopen(req, timeout=90) as response:
        result = json.load(response)
    parts = result['candidates'][0]['content']['parts']
    answers = json.loads(''.join(p.get('text','') for p in parts if not p.get('thought')))
    if not isinstance(answers,list) or len(answers)!=len(rows):
        raise ValueError('Invalid response row count')
    saved = []
    for row, response in zip(rows,answers,strict=True):
        if not isinstance(response,list) or len(response)!=2 or response[0]!=row['id']:
            raise ValueError('Unexpected response ID')
        zh = response[1]
        tokens = TOKENS.findall(row['en'])
        if not isinstance(zh,str) or not zh.strip() or re.findall(r'\{B\d+\}',zh)!=[f'{{B{i}}}' for i in range(len(tokens))]:
            continue
        zh = re.sub(r'\{B(\d+)\}',lambda m:tokens[int(m[1])],zh)
        if TOKENS.findall(zh)==tokens:
            saved.append(dict(id=row['id'],en=row['en'],zh=zh,model=model))
    if not saved:
        raise ValueError('No valid translations')
    return saved


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('input', type=Path)
    parser.add_argument('--batch', type=int, default=32)
    parser.add_argument('--workers', type=int, choices=range(1,5), default=1)
    parser.add_argument('--recover', action='store_true', help='Hand failed batches to local translation, probe on later batches')
    args = parser.parse_args()
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if not key:
        raise RuntimeError('Set GEMINI_API_KEY environment variable before running API drafting.')
    rows = json.loads(args.input.read_text('utf8'))
    have = {r['id'] for r in read_lines(DRAFT)}
    work = {r['id']:r for r in rows if not r.get('reuse') and r['id'] not in have}
    remaining = list(work.values())
    glossary_key = datetime.timezone(datetime.timedelta(hours=8))
    today = datetime.datetime.now(glossary_key).date().isoformat()
    series_dirs = ('sc1-splinter-cell', 'sc2-pandora-tomorrow', 'sc3-chaos-theory', 'sc4-double-agent')
    logs = [p for name in series_dirs for p in (ROOT.parent / name / 'translation').rglob('*.jsonl')
            if p.name in ('API调用.jsonl','api_usage.jsonl')]
    usage = {m:sum(r.get('day')==today and r.get('model')==m for p in logs for r in read_lines(p)) for m in MODELS}
    batches = []
    batch = []
    size = 0
    for row in remaining:
        if batch and (len(batch)>=args.batch or size+len(row['en'])>10000):
            batches.append(batch)
            batch, size = [], 0
        batch.append(row)
        size += len(row['en'])
    if batch:
        batches.append(batch)
    retry_at = {}
    stopped = threading.Event()
    lock = threading.Lock()

    def translate(batch):
        if stopped.is_set():
            return
        for model in MODELS:
            with lock:
                if stopped.is_set():
                    return
                if usage[model]>=500 or time.monotonic()<retry_at.get(model,0):
                    continue
                usage[model]+=1
                append(LOG,[dict(day=today,model=model,count=len(batch),first=batch[0]['id'])])
            try:
                values = request(batch,model,key)
            except urllib.error.HTTPError as e:
                print(model,'HTTP',e.code,flush=True)
                if e.code in (401,403):
                    stopped.set()
                    raise SystemExit('API credential or project permission denied')
                if e.code==429 and e.headers.get('Retry-After','').isdigit():
                    retry_at[model]=time.monotonic()+max(300,int(e.headers['Retry-After']))
                    continue
                retry_at[model]=time.monotonic()+300
            except (urllib.error.URLError, TimeoutError, socket.timeout, ValueError, KeyError, IndexError) as e:
                print(model,type(e).__name__,flush=True)
                retry_at[model]=time.monotonic()+300
            else:
                with lock:
                    append(DRAFT,values)
                print(model,len(values),'/',len(batch),flush=True)
                break
        else:
            if not args.recover or all(usage[m]>=500 for m in MODELS):
                stopped.set()
                raise SystemExit('No configured model available for this batch')
            return False
        return True

    def with_recovery(batch):
        while not stopped.is_set():
            # Save service quota when local reviewers have supplied a missing translation.
            manual = set()
            for p in (ROOT/'work').glob('manual_*.json'):
                manual.update(r['id'] for r in json.loads(p.read_text('utf8')))
            batch = [r for r in batch if r['id'] not in manual]
            if not batch:
                return
            if not all(time.monotonic()<retry_at.get(m,0) for m in MODELS) and translate(batch):
                return
            with lock:
                append(ROOT/'work/本地接手.jsonl', [dict(id=r['id'],reason='API unavailable') for r in batch])
            if not args.recover:
                return
            wait = max(1,min(retry_at[m] for m in MODELS if usage[m]<500)-time.monotonic())
            print('Service cooldown',round(wait),'seconds',flush=True)
            stopped.wait(wait)
            return

    if batches:
        with_recovery(batches[0])
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            for _ in pool.map(with_recovery,batches[1:]):
                pass


if __name__=='__main__':
    main()

