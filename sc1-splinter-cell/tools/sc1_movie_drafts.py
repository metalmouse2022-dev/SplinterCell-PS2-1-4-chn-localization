"""Draft only movie dialogue from local timed English transcripts through the project's Gemini channel."""
import os
import argparse
import datetime
import hashlib
import json
import re
import time
import urllib.error
from pathlib import Path

from sc1_disc import ROOT
from sc1_drafts import MODELS, append, read_lines, request

WORK=ROOT/'work/movie_v005'
OUT=WORK/'movie_api.jsonl'
USE=ROOT/'translation/API调用.jsonl'
FAIL=WORK/'manual_queue.jsonl'


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--watch',action='store_true')
    args=p.parse_args()
    local_key = os.environ.get('GEMINI_API_KEY', '').strip()
    if not local_key:
        raise RuntimeError('Set GEMINI_API_KEY environment variable before running API drafting.')
    done={r['id'] for file in (OUT,FAIL) for r in read_lines(file)}
    today=datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
    used={m:0 for m in MODELS}
    for name in ('sc1-splinter-cell', 'sc2-pandora-tomorrow', 'sc3-chaos-theory', 'sc4-double-agent'):
        for file in (ROOT.parent / name / 'translation').rglob('*.jsonl'):
            if file.name not in ('API调用.jsonl','api_usage.jsonl'):
                continue
            for r in read_lines(file):
                if r.get('day')==today and r.get('model') in used:
                    used[r['model']]+=1
    cool={}
    while True:
        for file in sorted((WORK/'audio').glob('*.ready')):
            if '.' in file.stem or file.stem in {'NTSC_ALEX','NTSC_FLORENT','NTSC_SAM','NTSC_MOF'}:
                continue
            items=[]
            for line in file.read_text('utf8').splitlines():
                start,end,en=line.split('\t',2)
                if not en.strip() or re.fullmatch(r'[\[\(].*[\]\)]',en.strip()):
                    continue
                ident=hashlib.sha256((file.stem+'|'+start+'|'+en).encode()).hexdigest()[:20]
                if ident not in done:
                    items.append(dict(id=ident,en=en,start_ms=int(start),end_ms=int(end),name=file.stem,
                                      context=file.stem+' 英语原声字幕。尽量每句不超过40个汉字，简练口语。'))
            for i in range(0,len(items),36):
                batch=items[i:i+36]
                lookup={r['id']:r for r in batch}
                received=set()
                for model in MODELS:
                    if time.monotonic()<cool.get(model,0) or used[model]>=500:
                        continue
                    used[model]+=1
                    append(USE,[dict(day=today,model=model,count=len(batch),first=batch[0]['id'],kind='movie')])
                    try:
                        translations=request(batch,model,local_key)
                    except urllib.error.HTTPError as exc:
                        print(model,'HTTP',exc.code,flush=True)
                        if exc.code in (401,403):
                            raise SystemExit('Official API permission denied')
                        cool[model]=time.monotonic()+300
                    except (OSError,ValueError,KeyError,IndexError) as exc:
                        print(model,type(exc).__name__,flush=True)
                        cool[model]=time.monotonic()+300
                    else:
                        received={r['id'] for r in translations}
                        append(OUT,[dict(lookup[r['id']],zh=r['zh'],model=model) for r in translations])
                        print(file.stem,model,len(received),flush=True)
                        break
                missing=set(lookup)-received
                if missing:
                    append(FAIL,[dict(id=r['id'],name=file.stem,start_ms=r['start_ms']) for r in batch if r['id'] in missing])
                done.update(lookup)
        if not args.watch or (WORK/'asr_complete.flag').exists():
            break
        time.sleep(4)


if __name__=='__main__':
    main()

