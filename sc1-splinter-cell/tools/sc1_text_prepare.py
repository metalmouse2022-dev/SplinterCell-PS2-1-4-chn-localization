"""Prepare English work items after matching reviewed series entries and fixed game codes."""
import json
import re
from collections import Counter, defaultdict

from sc1_disc import ROOT

T = ROOT/'translation'
WORK = ROOT/'work'
TOKENS = re.compile(r'\\n|%[dsif]|[ÙÚÛý]')
# These meanings differ from a similarly spelled item elsewhere in the series.
CONTEXT_REVIEW = {
    'Camera':'视角', 'NOISE':'制造噪声', 'GAS':'释放气体', 'Body':'搬运身体',
    'Bridge':'天桥', 'Platform':'平台', 'cells':'行动小组', 'OPTIONS':'选项',
    'To:':'收件人：', ' recovered from satchel':' 已从挎包中取回',
    'Wall Mines':'壁雷',
}
UNCHANGED = {'SC-20K','AK 47','EA91','M16A2','UMP','XIII','(null)','Z:\\>',
             'USER/Administrator','**********'}


def read_rows(file):
    with file.open(encoding='utf-8') as stream:
        return list(map(json.loads,stream))


def prep():
    memory = defaultdict(set)
    for name in ('sc3-chaos-theory', 'sc4-double-agent'):
        for r in read_rows(ROOT.parent / name / 'translation/译文库.jsonl'):
            en = r.get('en',r.get('source'))
            zh = r.get('zh',r.get('translation'))
            if en and zh and en != zh and re.search('[\u3400-\u9fff]',zh):
                memory[en.strip().casefold()].add(zh.strip())
    # The second game's manually condensed playtest captions are for its own font budget.
    # The plain stock menus shared by both versions also have context and are reusable.
    pilot = ROOT.parent / 'sc2-pandora-tomorrow/translation/开场小样.json'
    if pilot.exists():
        for en,zh in json.loads(pilot.read_text('utf-8')).get('HUD',{}).values():
            memory[en.strip().casefold()].add(zh.strip())
    sources, decisions = [], []
    for row in read_rows(T/'英文原文.jsonl'):
        en = row['en']
        base,section,key = row['references'][0][:3]
        zh = None
        category = None
        if en in UNCHANGED or re.fullmatch(r'[\d./_: *-]+',en) or re.fullmatch(
                r'\d{1,2}/\d{1,2}/\d{4}(?: \d\d:\d\d(?: [AP]M)?)?\s*',en.strip()):
            zh, category = en, '保留型号、日期、编号或符号'
        elif all(r[2] == en and r[2].endswith('HowToUseMe') for r in row['references']):
            zh, category = en, '原盘占位键'
        elif all((r[0],r[1]) == ('MemoryStick','Test') or r[2] == 'TestHint'
                 for r in row['references']):
            zh, category = en, '开发测试字段'
        elif row['id'] == 'f8ea2cf55c5aab135541':
            zh = en.replace('backup plan, we can safe','备用计划，我们可以安全').replace(
                     ' out of Burma in less than ', '离开缅甸，只需不到').replace(
                     ' helicopter. Grinko will remain behind with enough ',
                     '直升机。格林科会留下，手头有足够的')
            category = '受损邮件可辨片段校订'
        elif en in CONTEXT_REVIEW:
            zh, category = CONTEXT_REVIEW[en], '按一代上下文校订系列同文'
        else:
            candidates = memory[en.strip().casefold()]
            if len(candidates) == 1:
                target, = candidates
                if TOKENS.findall(target) == TOKENS.findall(en):
                    left = en[:len(en)-len(en.lstrip())]
                    right = en[len(en.rstrip()):]
                    zh, category = left+target+right, '系列同文复用'
        context = '/'.join((base,section,key))
        if zh is None:
            if row['id'] == '12031c72702b962ac759':
                context += '；Dougherty 后的控制字节是损坏的英文所有格撇号'
            sources.append(dict(id=row['id'],en=en,context=context))
        else:
            if TOKENS.findall(zh) != TOKENS.findall(en):
                raise ValueError(f'Lost a game control in {context}')
            decisions.append(dict(id=row['id'],en=en,zh=zh,origin=category,context=context))
    for filename, data in [('bulk_sources.json',sources),('bulk_local.json',decisions)]:
        (WORK/filename).write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf-8')
    print('API candidates',len(sources),'local decisions',len(decisions),
          Counter(r['origin'] for r in decisions))


if __name__ == '__main__':
    prep()
