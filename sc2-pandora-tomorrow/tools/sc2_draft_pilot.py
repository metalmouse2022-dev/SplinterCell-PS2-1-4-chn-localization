"""Request only the three opening radio lines from the configured Google channel."""
import os
import argparse
import datetime
import json
import re
import urllib.error
import urllib.request

from sc2_disc import LIB, ROOT

MODELS = ('gemini-4-hydrogen', 'gemini-3.5-flash-lite', 'gemini-3.1-flash-lite')
IDS = ('c5319bbe1e77b3fc4957', '290eeb7d6cf4ec067fef', '9a277d198379e52066da')
ARRIVAL = ('4e112e29bb0d372991f5', 'd9f1da8586e57509cd39', 'bea265a1956b723be687')
OUT = ROOT / 'translation'


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--probe', action='store_true', help='retry the preferred model only')
    cli.add_argument('--arrival', action='store_true', help='handcuff tutorial and two arrival cues')
    args = cli.parse_args()
    ids = ARRIVAL if args.arrival else IDS
    dest = OUT / ('开场提示_API初稿.json' if args.arrival else '大使馆_API初稿.json')
    if dest.exists():
        return
    with (OUT/'英文原文.jsonl').open(encoding='utf-8') as f:
        wanted = {r['id']: r['en'] for r in map(json.loads, f) if r['id'] in ids}
    prompt = ('请把游戏开场的手柄操作或无线电对白译为简练自然的简体中文。保留说话人，使用兰伯特、布伦顿、费舍尔。'
              '按原顺序返回三个译文组成的JSON字符串数组。\n' +
              json.dumps([wanted[k] for k in ids], ensure_ascii=False))
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if not key:
        raise RuntimeError('Set GEMINI_API_KEY environment variable before running API drafting.')
    if not re.fullmatch(r'[A-Za-z0-9_-]+', key):
        raise ValueError('Expected one credential on first configuration line')
    body = json.dumps({'contents':[{'parts':[{'text':prompt}]}],
                       'generationConfig':{'responseMimeType':'application/json'}}).encode()
    log = OUT/'API调用.jsonl'
    today = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
    for model in (MODELS[:1] if args.probe else MODELS):
        used = 0
        if log.exists():
            with log.open(encoding='utf-8') as f:
                used = sum(r['day'] == today and r['model'] == model for r in map(json.loads, f))
        if used >= 500:
            continue
        with log.open('a', encoding='utf-8') as f:
            f.write(json.dumps(dict(day=today, model=model, rows=len(IDS))) + '\n')
        req = urllib.request.Request('https://generativelanguage.googleapis.com/v1beta/models/'
                                     + model + ':generateContent', data=body,
                                     headers={'Content-Type':'application/json', 'x-goog-api-key':key})
        try:
            with urllib.request.urlopen(req, timeout=24) as response:
                parts = json.load(response)['candidates'][0]['content']['parts']
            result = json.loads(''.join(part.get('text','') for part in parts if not part.get('thought')))
            if not isinstance(result,list) or len(result) != len(IDS) or not all(
                    isinstance(s,str) and re.search('[\u4e00-\u9fff]', s) for s in result):
                raise ValueError('Invalid reply')
        except urllib.error.HTTPError as exc:
            print(model, 'HTTP', exc.code, flush=True)
            if exc.code in (401, 403):
                break
        except (OSError, KeyError, ValueError, IndexError) as exc:
            print(model, type(exc).__name__, flush=True)
        else:
            with dest.open('x', encoding='utf-8') as f:
                json.dump(dict(model=model, values=dict(zip(ids,result))), f, ensure_ascii=False, indent=2)
            print(model, 'returned', len(result))
            return
    raise SystemExit(1)


if __name__=='__main__':
    main()
