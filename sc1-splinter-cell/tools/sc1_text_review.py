"""Apply source-specific editorial corrections and flag full-draft mismatches for review."""
import json
import re
from collections import Counter

from sc1_text_prepare import read_rows, T, WORK, TOKENS

FIX = {
    r'Night\nVision':r'夜视\n模式',
    r'Thermal\nVision':r'热成像\n模式',
    r'Rate Of\nFire':r'射击\n速度',
    r'Split Jump\n(Dbl. press)':r'劈叉跳\n（按两次）',
    r'Secondary\n Fire':r'辅助\n射击',
    r'Primary\nFire':r'主要\n射击',
    ' Normal Vibration':' 正常视角／开启振动',
    ' Normal No Vibration':' 正常视角／关闭振动',
    ' Invert Vibration':' 反转视角／开启振动',
    ' Invert No Vibration':' 反转视角／关闭振动',
    'YOU SHOULD SEE EVERYTHING ABOVE THE RED LINE':'请调至红线上方的内容全部可见。',
    'SURROUND':'环绕声',
    'Forward':'转发',
    'OBJECTIVE OPPORTUNITY MISSED':'已错过完成目标的时机',
    'FISHER - Hi there.':'费舍尔：你好。',
    "LAMBERT - All right, Fisher, we'll get through this as quickly as possible. We'll start simple; climb up onto the ledge over that pool.":
        '兰伯特：好，费舍尔，我们抓紧时间。先来个简单的，爬上水池上方的台沿。',
}
DIGITS = re.compile(r'\d+')
SOURCE_DATE = re.compile(r'(?<!\d)\d{1,2}/\d{1,2}/\d{2,4}(?!\d)')
TARGET_DATE = re.compile(r'(?<!\d)(?:19|20)\d{2}[/.-]\d{1,2}[/.-]\d{1,2}(?!\d)')


def review():
    master = {r['id']:r for r in read_rows(T/'英文原文.jsonl')}
    local = {r['id']:r for r in json.loads((WORK/'bulk_local.json').read_text('utf-8'))}
    choices = {r['id']:r for r in read_rows(T/'API初稿.jsonl')}
    corrections, flags = [], []
    for ident,row in choices.items():
        if ident in local:
            continue
        orig = master[ident]
        en = orig['en']
        if row['en'] != en:
            raise ValueError(f'API source text changed at {ident}')
        zh = FIX.get(en,row['zh'])
        dates = SOURCE_DATE.findall(en)
        if dates and len(dates) == len(TARGET_DATE.findall(zh)):
            # Some in-game dossiers even mix date formats within one file.
            # Keep the dates as printed on the original recording.
            raw_dates = iter(dates)
            zh = TARGET_DATE.sub(lambda _: next(raw_dates),zh)
        if zh != row['zh']:
            corrections.append(dict(id=ident,en=en,zh=zh,origin='语境校订'))
        problems = []
        if TOKENS.findall(zh) != TOKENS.findall(en):
            problems.append('格式符')
        if Counter(DIGITS.findall(en)) != Counter(DIGITS.findall(zh)):
            problems.append('数值写法')
        if not re.search('[\u3400-\u9fff]',zh):
            problems.append('无中文')
        if problems:
            base,section,key = orig['references'][0][:3]
            flags.append(dict(id=ident,context='/'.join((base,section,key)),
                              flags=problems,en=en,zh=zh))
    output = WORK/'bulk_review.json'
    temp = output.with_suffix('.tmp')
    temp.write_text(json.dumps(corrections,ensure_ascii=False,indent=1),encoding='utf-8')
    temp.replace(output)
    (WORK/'text/draft_flags.json').write_text(json.dumps(flags,ensure_ascii=False,indent=1),encoding='utf-8')
    print('API rows',len(choices),'context corrections',len(corrections),
          'potential issues',Counter(f for r in flags for f in r['flags']))


if __name__ == '__main__':
    review()
