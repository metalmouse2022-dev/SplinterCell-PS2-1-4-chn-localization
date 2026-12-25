import argparse
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

from prepare_scda_translation import load_lines
from scan_scda_english import CONTROL, write_jsonl


def validate_controls(text, tokens):
    return (isinstance(text, str) and bool(text.strip()) and '\0' not in text and
            all(ord(char) <= 0xFFFF and not 0xD800 <= ord(char) <= 0xDFFF for char in text) and
            CONTROL.findall(text) == tokens)


def audit(root):
    work = root / 'full_work'
    source = root / 'scan_v001' / 'unique.jsonl'
    assignment = json.loads((work / 'assignment.json').read_text(encoding='utf-8'))
    if hashlib.sha256(source.read_bytes()).hexdigest() != assignment['source_sha256']:
        raise ValueError('Source ledger changed after the translation assignment')
    rows = load_lines(source)
    expected_numbers = set(range(1, len(rows) + 1))
    results = {}
    issues = defaultdict(list)

    def put(number, text, origin, expected):
        if type(number) is not int or number not in expected or number in results:
            issues[origin].append([number, 'unexpected_or_duplicate_id'])
        elif text is not None and not validate_controls(text, rows[number - 1]['tokens']):
            issues[origin].append([number, 'invalid_target_or_controls'])
        else:
            results[number] = (text, origin)

    for number, text, tag in load_lines(work / 'seed.jsonl'):
        put(number, text, tag, expected_numbers)
    progress = {}
    for letter in 'abc':
        expected = set()
        for line in (work / f'{letter}.tsv').read_text(encoding='utf-8').split('\n'):
            if not line:
                continue
            number, identity, context, text = line.split('\t', 3)
            number = int(number)
            if rows[number - 1]['id'] != identity or rows[number - 1]['source'] != json.loads(text) or number in expected:
                raise ValueError(f'Assignment {letter} disagrees with source: {number}')
            expected.add(number)
        draft = work / f'{letter}.jsonl'
        if draft.exists():
            for line_index, line in enumerate(draft.read_text(encoding='utf-8').split('\n'), 1):
                if not line.strip():
                    continue
                try:
                    number, text = json.loads(line)
                except (ValueError, TypeError):
                    issues[letter].append([line_index, 'invalid_json_line'])
                    continue
                put(number, text, letter, expected)
        missing = sorted(expected - results.keys())
        progress[letter] = dict(complete=len(expected) - len(missing), assigned=len(expected), missing=missing)
    reviewed = work / 'review.jsonl'
    if reviewed.exists():
        patched = set()
        for number, text, reason in load_lines(reviewed):
            if (type(number) is not int or number not in expected_numbers or number in patched or not reason or
                    (text is not None and not validate_controls(text, rows[number - 1]['tokens']))):
                issues['review'].append([number, 'invalid_review'])
                continue
            patched.add(number)
            results[number] = (text, 'parent_review')
    return rows, results, progress, dict(issues)


def compile_tm(root, rows, results, output):
    occurrences = {row['occurrence_id']: row for row in load_lines(root / 'scan_v001' / 'occurrences.jsonl')}
    table = []
    chars, startup, statuses = Counter(), Counter(), Counter()
    linked = set()
    for number, row in enumerate(rows, 1):
        source = row['source']
        text, origin = results[number]
        if text is not None and 'williams' in source.casefold() and '威廉斯' in text:
            text = text.replace('威廉斯', '威廉姆斯')
            origin = 'parent_review'
        ids = row['occurrence_ids']
        modes = set()
        if not ids or linked.intersection(ids):
            raise ValueError(f'Broken occurrence map for {row["id"]}')
        for identity in ids:
            occurrence = occurrences[identity]
            if occurrence['source'] != source or occurrence['encoding'] not in ('windows-1252', 'utf-16-le'):
                raise ValueError(f'Source mismatch for {identity}')
            modes.add(occurrence['encoding'])
        linked.update(ids)
        status = 'retained' if text is None or text == source else 'translated'
        statuses[status] += 1
        if status == 'translated':
            visible = CONTROL.sub('', text)
            if 'utf-16-le' in modes:
                chars.update(visible)
            if 'windows-1252' in modes:
                startup.update(visible)
        table.append(dict(number=number, id=row['id'], source=source, translation=text, status=status, origin=origin,
                          occurrence_ids=ids, context=row['context'], tokens=row['tokens']))
    if linked != {identity for identity, row in occurrences.items() if row['source'].strip()}:
        raise ValueError('Nonempty physical positions are missing from the TM')
    write_jsonl(output / '译文库.jsonl', table)
    report = dict(unique=len(table), counts=dict(statuses), original_positions=len(linked),
                  body_new_codepoints=len([char for char in chars if ord(char) > 255]),
                  body_required_new_chars=''.join(sorted(char for char in chars if ord(char) > 255)),
                  startup_visible_chars=''.join(sorted(startup)), startup_visible_count=len(startup),
                  image_created=False)
    (output / '译文库覆盖与字频.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path, default=Path('translation'), nargs='?')
    parser.add_argument('--details', action='store_true')
    parser.add_argument('--merge', action='store_true')
    args = parser.parse_args()
    rows, results, progress, issues = audit(args.root)
    summary = progress if args.details else {
        letter: {key: value for key, value in data.items() if key != 'missing'} for letter, data in progress.items()}
    print(json.dumps(dict(assignments=summary, accepted=len(results), unique=len(rows), issues=issues),
                     ensure_ascii=False))
    if args.merge:
        if issues or len(rows) != len(results):
            raise ValueError('Fix the incomplete or invalid translation batches before merge')
        report = compile_tm(args.root, rows, results, args.root)
        print(json.dumps({key: value for key, value in report.items() if not isinstance(value, str)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
