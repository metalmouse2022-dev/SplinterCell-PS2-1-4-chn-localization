"""Merge the three reviewed groups and lock the accepted pilot terminology."""
import json
import re
from collections import Counter
from sc3_prepare import OUT, ROOT, TOKENS, jsonl, readj
from sc3_text_id import source_id


def rows(path):
    with path.open(encoding='utf-8') as stream:return list(map(json.loads,stream))


def movie_memory(existing):
    known = {r['en'] for r in existing}
    additions = []
    for path in sorted((ROOT/'translation/movie_v006').glob('*.json')):
        for cue in readj(path):
            en = cue['en_reference']
            if en in known:
                continue
            additions.append(dict(id=source_id(en), en=en, zh=cue['zh'],
                                  context=f"VIDEOS.UMD/{path.stem}/{cue['start_ms']}",
                                  origin='v006_movie', reviewed=True))
            known.add(en)
    return additions


def merge():
    source=rows(OUT/'ledger.jsonl')
    results={}
    for path in (OUT/'reuse.jsonl',*(OUT/f'{g}_zh.jsonl' for g in 'abc')):
        batch=rows(path)
        if path.name!='reuse.jsonl':
            group=rows(OUT/f'{path.name[0]}.jsonl')
            if {r['id'] for r in group}!={r['id'] for r in batch}:raise ValueError(f'Incomplete group {path.name}')
        for r in batch:
            if r['id'] in results or not r['zh'].strip():raise ValueError('Duplicate or empty translation')
            results[r['id']]=(r['zh'],r.get('origin','group_'+path.name[0]))
    if {r['id'] for r in source}!=results.keys():raise ValueError('Missing source IDs')
    pilot={r['en']:r['zh'] for r in readj(ROOT/'translation/灯塔小样_v001.json')}
    polish={
        '9b0450cfe45d':'磁力门锁已解除，通往屋顶的通道已开启。',
        '5e7da2f32a53':'爬上搭档的肩膀，越过墙头看看前面的情况。',
        'a628384211fc':'记录显示，开始有些波动，后来就稳定了。',
        '2183262bf294':'都在预期范围内。最后一段呢？',
        '3d6a84cd30de':'最后一段也恢复正常了。',
        '3e8b744470cf':'和预计的一样。',
        '5501a55e2c5c':'照这份报告看，危险还会持续一阵。',
        'f61f76442ab8':'兰伯特：天哪，这几乎是铁证了。看来他们已经选定了某种制剂。去主实验室取回研究资料，我们得弄清楚是怎么回事。',
    }
    final=[]
    changes=0
    for r in source:
        en=r['en'];zh,origin=results[r['id']]
        original=zh
        if en not in pilot:
            for pattern,term in ((r'红鲱鱼帮|红鲱帮|红鲱鱼|红鲱','赤鲱帮'),(r'郑邦柱','钟彭柱'),
                                 (r'影子网络','影网'),(r'国防总省','国防省'),
                                 (r'情报自卫队','信息自卫队'),(r'谢特兰','设得兰')):
                zh=re.sub(pattern,term,zh)
            if re.search(r'\b(?:Mason|Masson)\b',en,re.I):
                zh=zh.replace('马森','梅森').replace('马松','梅森')
            if re.search(r'\bDisplace\b',en,re.I) and not re.search(r'https?://|@',en,re.I):
                zh=re.sub(r'\bDisplace\b','迪斯普莱斯',zh,flags=re.I)
            zh=polish.get(r['id'],zh)
        elif zh!=pilot[en]:
            raise ValueError('Tested pilot phrase changed')
        # The source has ASCII EM in the middle of "what\x19s"; it is a
        # misencoded apostrophe in this one sentence, not an engine opcode.
        contract=en.replace("what\x19s","what's") if r['id']=='5e7da2f32a53' else en
        if TOKENS.findall(zh)!=TOKENS.findall(contract) or '\0' in zh:
            raise ValueError(f'Control mismatch: {r["id"]}')
        changes+=int(zh!=original)
        final.append(dict(id=r['id'],en=en,zh=zh,context=r['context'],origin=origin,reviewed=True))
    jsonl(ROOT/'translation/译文库.jsonl',final+movie_memory(final))
    print('entries',len(final),'unchanged',sum(r['en']==r['zh'] for r in final),'edited',changes)
    return final

if __name__=='__main__':merge()
