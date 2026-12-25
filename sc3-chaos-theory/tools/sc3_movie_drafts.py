"""Request draft translations of new English speech from the existing Gemini workflow."""
import os
import json
import re
import time
import urllib.error

from build_sc3_pilot import LIB, ROOT
from sc3_api_drafts import MODELS, load_rows, request


def main():
    work = ROOT / 'work/movie_v006'
    output = work / 'api_drafts.jsonl'
    usage = ROOT / 'translation/full/api_usage.jsonl'
    known = {r['id'] for r in load_rows(output)}
    todo = []
    for source in sorted(work.glob('*.ready')):
        if source.stem in ('teaser', 'logos', 'movieteaser_int'):
            continue
        for row in source.read_text('utf-8').splitlines():
            a, b, en = row.split('\t', 2)
            key = f'{source.stem}/{a}'
            if key not in known and re.search('[a-zA-Z]', en) and not en.startswith(('[','(')):
                todo.append(dict(id=key,en=en,context='Single player movie/'+source.stem))
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if not key:
        raise RuntimeError('Set GEMINI_API_KEY environment variable before running API drafting.')
    today = time.strftime('%Y-%m-%d')
    for i in range(0, len(todo), 45):
        batch = todo[i:i+45]
        for model in MODELS:
            if sum(r['day']==today and r['model']==model for r in load_rows(usage))>=500:
                continue
            with usage.open('a',encoding='utf-8') as f:
                print(json.dumps(dict(day=today,model=model,count=len(batch))),file=f)
            try:
                drafts = request(model,batch,key)
            except urllib.error.HTTPError as err:
                print(model, 'HTTP', err.code, flush=True)
                continue
            except (OSError, ValueError, KeyError, IndexError) as err:
                print(model, type(err).__name__, flush=True)
                continue
            with output.open('a',encoding='utf-8') as f:
                for r in drafts:
                    print(json.dumps(r,ensure_ascii=False),file=f)
            print(model, len(drafts), 'drafts', flush=True)
            break
        else:
            return


if __name__ == '__main__':
    main()
