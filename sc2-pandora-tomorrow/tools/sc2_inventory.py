"""Index original English INTs, keeping non-display references out of the draft pool."""
import json
import re
from collections import Counter, defaultdict

from sc2_disc import ROOT, catalog, sha, stock_disc, unpack

OUT = ROOT / 'translation'


def write_rows(path, rows):
    with path.open('w', encoding='utf-8', newline='\n') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')


def series_memory():
    candidates = defaultdict(set)
    for name in ('sc3-chaos-theory', 'sc4-double-agent'):
        file = ROOT.parent / name / 'translation/译文库.jsonl'
        for line in file.read_text(encoding='utf-8').split('\n'):
            if not line.strip():
                continue
            row = json.loads(line)
            source = row.get('en', row.get('source'))
            target = row.get('zh', row.get('translation'))
            if source and target and source != target:
                candidates[source].add(target)
    return candidates


def scan():
    ledger = {}
    members = []
    exceptions = []
    with stock_disc() as disc:
        img = disc.files['SW_N.IMG']
        def read(offset, length):
            return disc.read(img.offset + offset, length)
        files = catalog(read, img.size)
        for path, entry in files.items():
            if not path.endswith('.INT'):
                continue
            raw = unpack(entry, read(entry.offset, entry.size))
            section = ''
            count = 0
            fields = Counter()
            visible_pool = path.startswith('LOCALIZATION/ENGLISH/')
            for line_no, line in enumerate(raw.decode('latin1').split('\n'), 1):
                line = line.removesuffix('\r')
                stripped = line.strip()
                if not stripped or stripped.startswith((';', '//')):
                    continue
                if stripped.startswith('[') and stripped.endswith(']'):
                    section = stripped[1:-1]
                    continue
                key, sep, value = line.partition('=')
                if not sep:
                    exceptions.append(dict(path=path, line=line_no, section=section, raw=line))
                    continue
                key = key.strip()
                fields[(section, key)] += 1
                count += 1
                if visible_pool and value.strip():
                    ident = sha(value.encode('latin1'))[:20]
                    row = ledger.setdefault(ident, dict(id=ident, en=value, references=[]))
                    if row['en'] != value:
                        raise ValueError('Deduplication collision')
                    row['references'].append([path, section, key, fields[(section, key)], line_no])
            members.append(dict(path=path, offset=entry.offset, stored=entry.size, raw=len(raw),
                                sha256=sha(raw), fields=count, localization_directory=visible_pool))
    OUT.mkdir(exist_ok=True)
    write_rows(OUT/'英文原文.jsonl', ledger.values())
    write_rows(OUT/'INT目录.jsonl', members)
    write_rows(OUT/'待判行.jsonl', exceptions)
    tm = series_memory()
    reuse = [dict(id=row['id'], en=row['en'], candidates=sorted(tm[row['en']]))
             for row in ledger.values() if row['en'] in tm]
    write_rows(OUT/'系列同文候选.jsonl', reuse)
    print('INTs', len(members), 'localization', sum(m['localization_directory'] for m in members),
          'values', sum(len(r['references']) for r in ledger.values()), 'distinct', len(ledger),
          'reuse', len(reuse), 'unparsed lines', len(exceptions))


if __name__ == '__main__':
    scan()
