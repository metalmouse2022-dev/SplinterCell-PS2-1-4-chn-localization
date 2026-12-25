"""Send only deduplicated English display values and their local IDs for a Gemini draft."""
import os
import argparse
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from sc3_prepare import OUT, ROOT, TOKENS

MODELS=('gemini-4-hydrogen','gemini-3.5-flash-lite','gemini-3.1-flash-lite')
def load_rows(p):
    if not p.exists(): return []
    with p.open(encoding='utf-8') as f:return [json.loads(line) for line in f if line.strip()]
def request(model,rows,key):
    glossary=(ROOT/'translation/术语表.md').read_text(encoding='utf-8').split('术语和通用')[0]
    source=[dict(id=r['id'],en=r['en'],context=r['context'].split('/')[-2:]) for r in rows]
    prompt=('将这些PS2游戏显示值按场景译成精练自然的简体中文。不要改动原有换行、占位符、按键或控制标记。'
            '说话人译为中文名前缀加全角冒号。制作人员姓名保留原拼写，职务译中文。按输入顺序返回JSON字符串数组，每项只有译文。'
            '\n'+glossary+'\n'+json.dumps(source,ensure_ascii=False))
    body={'contents':[{'parts':[{'text':prompt}]}],'generationConfig':{'responseMimeType':'application/json','maxOutputTokens':16384}}
    req=urllib.request.Request('https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent',
        data=json.dumps(body).encode(),headers={'x-goog-api-key':key,'Content-Type':'application/json'})
    with urllib.request.urlopen(req,timeout=50) as response: res=json.load(response)
    parts=res['candidates'][0]['content']['parts']
    answers=json.loads(''.join(p.get('text','') for p in parts if not p.get('thought')))
    if not isinstance(answers,list) or len(answers)!=len(rows):raise ValueError('Wrong number of translations')
    pairs=[]
    for r,answer in zip(rows,answers,strict=True):
        if not isinstance(answer,str) or not answer.strip() or TOKENS.findall(answer)!=TOKENS.findall(r['en']):continue
        pairs.append(dict(id=r['id'],zh=answer,origin=model))
    if not pairs: raise ValueError('No valid values')
    return pairs

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--groups',default='abc')
    parser.add_argument('--limit',type=int,default=1)
    parser.add_argument('--batch',type=int,default=45)
    parser.add_argument('--model',choices=MODELS)
    args=parser.parse_args()
    key = os.environ.get('GEMINI_API_KEY', '').strip()
    if not key:
        raise RuntimeError('Set GEMINI_API_KEY environment variable before running API drafting.')
    log=OUT/'api_usage.jsonl'
    today=time.strftime('%Y-%m-%d')
    used={m:sum(x['day']==today and x['model']==m for x in load_rows(log)) for m in MODELS}
    for g in args.groups:
        output=OUT/(g+'_api.jsonl')
        done={r['id'] for p in (output,OUT/(g+'_zh.jsonl')) for r in load_rows(p)}
        missing=[r for r in reversed(load_rows(OUT/(g+'.jsonl'))) if r['id'] not in done]
        for i in range(min(args.limit,(len(missing)+args.batch-1)//args.batch)):
            batch=missing[i*args.batch:(i+1)*args.batch]
            for model in ((args.model,) if args.model else MODELS):
                if used[model]>=495:continue
                used[model]+=1
                with log.open('a',encoding='utf-8') as f:
                    f.write(json.dumps(dict(day=today,model=model,count=len(batch)))+'\n')
                try:
                    pairs=request(model,batch,key)
                except urllib.error.HTTPError as ex:print(g,model,'HTTP',ex.code,flush=True);continue
                except (OSError,KeyError,ValueError,IndexError) as ex:print(g,model,type(ex).__name__,flush=True);continue
                with output.open('a',encoding='utf-8') as f:
                    for p in pairs:f.write(json.dumps(p,ensure_ascii=False)+'\n')
                print(g,model,'returned',len(pairs),'/',len(batch),flush=True);break
            else:return
if __name__=='__main__':main()
