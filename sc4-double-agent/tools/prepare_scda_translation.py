import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from scan_scda_english import CONTROL


def load_lines(path):
    with path.open(encoding='utf-8') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def visible(text):
    return CONTROL.sub('', text).strip()


def frozen_reason(row):
    source = visible(row['source'])
    if row['statuses'] == ['placeholder']:
        return 'placeholder'
    if not source:
        return 'spacing'
    if row['statuses'] == ['verbatim_review']:
        return 'symbols_or_number'
    if row['statuses'] == ['credits_review'] and row['source'].startswith('\\n') and not row['source'].startswith('\\n\\n'):
        if not any(fragment in source.lower() for fragment in (
                ' as ', ' and ', ' by ', ' for ', 'team', 'music', 'thanks', 'record', 'product', 'studios',
                'held ', 'distribu', 'develop', 'direct', 'manage', 'engineer', 'sound', 'voice', 'artist')):
            return 'credit_name'
    return None


def seeds(root, rows):
    result = {}
    source_ids = {row['source']: row['id'] for row in rows}
    pilot = json.loads((root / '试译_v001.json').read_text(encoding='utf-8'))
    for row in pilot['rows']:
        if row['id'] == source_ids.get(row['source']):
            result[row['id']] = (row['translation'], 'reviewed_pilot')
    iceland = json.loads((root / '冰岛首段试译_v004.json').read_text(encoding='utf-8'))
    for group in iceland['groups'].values():
        for source, translated in group.values():
            result[source_ids[source]] = (translated, 'v004_scene_pilot')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path, default=Path('translation'), nargs='?')
    args = parser.parse_args()
    output = args.root / 'full_work'
    source = args.root / 'scan_v001' / 'unique.jsonl'
    rows = load_lines(source)
    reused = seeds(args.root, rows)
    work = {letter: [] for letter in 'abc'}
    counts = Counter()
    frozen = []
    registered = set()
    batches = {}
    for number, row in enumerate(rows, 1):
        identity = row['id']
        if identity in registered or not row['occurrence_ids']:
            raise ValueError(f'Duplicate or missing source occurrence: {identity}')
        registered.add(identity)
        tag = frozen_reason(row)
        if identity in reused:
            text, status = reused[identity]
            if CONTROL.findall(text) != row['tokens']:
                raise ValueError(f'Invalid pilot controls: {identity}')
            frozen.append([number, text, status])
            counts[status] += 1
            continue
        if tag:
            frozen.append([number, None, tag])
            counts[tag] += 1
            continue
        context = row['context'][0]
        resource = context.split('/', 1)[0]
        group = resource if row['category'] in ('无线电与对白', '任务与操作提示') else resource + '/' + row['category']
        batches.setdefault(group, []).append((number, row, context))

    costs = Counter()
    for group, records in sorted(batches.items(), key=lambda item: -sum(len(row['source']) + 35 for _, row, _ in item[1])):
        if group == 'startup/启动与系统提示':
            letter = 'c'
        else:
            letter = min('abc', key=lambda code: costs[code])
        for number, row, context in records:
            work[letter].append(f"{number}\t{row['id']}\t{context}\t{json.dumps(row['source'], ensure_ascii=False)}\n")
            costs[letter] += len(row['source']) + 35
    output.mkdir(parents=True, exist_ok=False)
    for letter, content in work.items():
        (output / f'{letter}.tsv').write_text(''.join(sorted(content, key=lambda line: int(line.split('\t', 1)[0]))),
                                             encoding='utf-8', newline='\n')
    (output / 'seed.jsonl').write_text(''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in frozen),
                                      encoding='utf-8', newline='\n')
    manifest = dict(source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(), unique=len(rows),
                    reused_and_preserved=dict(counts), assigned={name: len(items) for name, items in work.items()},
                    source_workload=dict(costs))
    (output / 'assignment.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(manifest, ensure_ascii=False))


if __name__ == '__main__':
    main()
