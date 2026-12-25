import argparse
import hashlib
import json
import mmap
import os
import re
import struct
import tempfile
import zlib
from collections import Counter, defaultdict
from pathlib import Path

from inspect_scda_resources import CHD_UNIT, SECTOR, Disc, patch_operations


LIN_MAGIC = b'\xa3\xc5\xe3\x9f'
LOC_MAGIC = b'\x34\x12\xcd\xab\x02\0\0\0'
LANGUAGES = ('int', 'deu', 'esp', 'fra', 'ita')
BLOCK_HEADER = re.compile(rb'\x58[\x09\x47\x85\xc3]')
LOC_PATH = re.compile(rb'DataPSX2\\System\\Localization\\([A-Za-z0-9_\-]+)_(int|deu|esp|fra|ita)\.loc\0')
CONTROL = re.compile(r'%[-+.#0-9]*[a-zA-Z%]|\$[A-Za-z0-9_]+|<[A-Za-z/][^<>]*>|\{[^{}]+\}|\\[nrt]|[\u0001-\u001f\ue000-\uf8ff]')


class SectorView:
    def __init__(self, data, size):
        self.data = data
        self.size = size

    def read(self, offset, length):
        start, skip = divmod(offset, SECTOR)
        start *= CHD_UNIT
        stop = start + ((skip + length + SECTOR - 1) // SECTOR) * CHD_UNIT
        return b''.join(self.data[pos:pos + SECTOR] for pos in range(start, stop, CHD_UNIT))[skip:skip + length]


def find_lins(view):
    chunk = 16 * 1024 * 1024
    for off in range(0, view.size, chunk):
        base = max(0, off - 32)
        data = view.read(base, min(view.size - base, off - base + chunk + 32))
        for match in BLOCK_HEADER.finditer(data):
            cursor = match.start() - 28
            offset = cursor + base
            if cursor < 0 or not off <= offset < off + chunk:
                continue
            end, first, common_end, second, third, repeat, size = struct.unpack_from('<7I', data, cursor)
            if not (end == repeat and 24 < first < common_end < second < third < end <= view.size - offset):
                continue
            if not 6 <= size <= 0x9000:
                continue
            prefix = view.read(offset + 28, size)
            if zlib.decompressobj().decompress(prefix, 4) == LIN_MAGIC:
                yield offset, common_end


def decode_common(view, offset, end):
    packed = view.read(offset, end)
    cursor = 24
    plain = bytearray()
    while cursor < end:
        size, = struct.unpack_from('<I', packed, cursor)
        if not 6 <= size <= 0x9000 or cursor + 4 + size > end:
            raise ValueError(f'LIN common block extent: 0x{offset:X}+0x{cursor:X}')
        decoder = zlib.decompressobj()
        block = decoder.decompress(packed[cursor + 4:cursor + 4 + size], 32769)
        if not decoder.eof or decoder.unused_data or not 0 < len(block) <= 32768:
            raise ValueError(f'LIN common block content: 0x{offset:X}+0x{cursor:X}')
        plain.extend(block)
        cursor += 4 + size
    return plain


def narrow(data, offset, limit):
    end = data.index(0, offset, limit)
    return data[offset:end].decode('ascii')


def wide(data, offset, limit):
    for pos in range(offset, limit - 1, 2):
        if data[pos] == data[pos + 1] == 0:
            return data[offset:pos].decode('utf-16-le'), pos
    raise ValueError('Missing UTF-16 terminator')


def parse_loc(data, offset, allowed_sizes, max_size):
    blob_size, = struct.unpack_from('<I', data, offset + 8)
    blob = offset + 12
    limit = blob + blob_size
    if blob_size % 4 or limit + 4 > len(data) or blob_size > max_size:
        raise ValueError('Invalid LOC string blob extent')
    section_count, = struct.unpack_from('<I', data, limit)
    if not 0 < section_count <= 2000:
        raise ValueError('Invalid LOC section count')
    cursor = limit + 4
    indexes = []
    for _ in range(section_count):
        section, count = struct.unpack_from('<II', data, cursor)
        cursor += 8
        if not 0 <= section < blob_size or count > 4000 or cursor + 8 * count - offset > max_size:
            raise ValueError('Invalid LOC section metadata')
        section_name = narrow(data, blob + section, limit)
        if not section_name or not section_name.isprintable():
            raise ValueError('Invalid LOC section name')
        for _ in range(count):
            key, value = struct.unpack_from('<II', data, cursor)
            cursor += 8
            no_value = value == 0xFFFFFFFF
            if not section <= key < blob_size or key % 4 or (not no_value and (not key < value < blob_size or value % 4)):
                raise ValueError('Invalid LOC key or value offset')
            key_name = narrow(data, blob + key, limit if no_value else blob + value)
            if not key_name or not key_name.isprintable():
                raise ValueError('Invalid LOC key')
            if no_value:
                indexes.append((section_name, key_name, '', None, 0))
                continue
            text, end = wide(data, blob + value, limit)
            indexes.append((section_name, key_name, text, blob + value, end - (blob + value)))
    size = cursor - offset
    if size not in allowed_sizes:
        raise ValueError('LOC size does not match any directory entry')
    return size, indexes


def loc_directory(data):
    cursor = 22
    catalog = defaultdict(set)
    while 0 < data[cursor] < 128:
        length = data[cursor]
        name = data[cursor + 1:cursor + length + 1]
        if not name.endswith(b'\0') or b'\0' in name[:-1]:
            break
        _, size, _ = struct.unpack_from('<III', data, cursor + length + 1)
        cursor += length + 13
        match = LOC_PATH.fullmatch(name)
        if match:
            base, lang = (part.decode('ascii') for part in match.groups())
            catalog[size].add((base, lang))
    return catalog


def category(source, section, key):
    joined = f'{source} {section} {key}'.lower()
    if source == 'startup' or source.startswith('ps2trc'):
        return '启动与系统提示'
    if source == 'credits' or 'credit' in key.lower():
        return '制作人员'
    if source == 'equipments' or re.search(r'namelong|nameshort|howtouseme|loadout', joined):
        return '装备与说明'
    if 'speech_' in joined or 'interrogation' in joined or 'conversation' in joined:
        return '无线电与对白'
    if key.lower() == 'mapname' or section.lower() == 'zones':
        return '地点与地图'
    if re.search(r'objectives?|pop.?up|tutorial|training|goalsinitial|interaction', joined):
        return '任务与操作提示'
    if re.search(r'rtnvideos|terroristprofiles|email|briefing|profile|note_\d', joined):
        return '档案与任务简报'
    if re.search(r'menu|hud|option|system|messagebox', joined):
        return '菜单与界面'
    return '待分类'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def loc_candidates(data, catalog):
    candidates = []
    invalid = Counter()
    max_size = max(catalog)
    for match in re.finditer(LOC_MAGIC, data):
        offset = match.start()
        try:
            size, entries = parse_loc(data, offset, catalog, max_size)
        except (ValueError, struct.error) as error:
            invalid[str(error)] += 1
            continue
        candidates.append((offset, size, entries))
    return candidates, invalid


def match_language(candidates, catalog):
    if len(candidates) % len(LANGUAGES):
        raise ValueError(f'{len(candidates)} LOC records are not balanced across languages')
    stride = len(candidates) // len(LANGUAGES)
    answers = []
    for ordinal in range(stride):
        options = []
        for number, lang in enumerate(LANGUAGES):
            offset, size, entries = candidates[ordinal + number * stride]
            options.append({base for base, code in catalog[size] if code == lang})
        common = set.intersection(*options)
        if len(common) != 1:
            raise ValueError(f'LOC {ordinal} has ambiguous language pairing: {sorted(common)}')
        offset, size, entries = candidates[ordinal]
        answers.append((common.pop(), offset, size, entries))
    return answers


def write_jsonl(path, rows):
    with path.open('w', encoding='utf-8', newline='\n') as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False) + '\n')


def resource_row(resource, index, entry, encoding):
    section, key, text, offset, size = entry
    visible = CONTROL.sub('', text).strip()
    if offset is None:
        status = 'no_value'
    elif not visible:
        status = 'control_only' if text else 'empty'
    elif visible.casefold() in ('(null)', '<null>', 'null'):
        status = 'placeholder'
    elif not re.search(r'[A-Za-z]', visible):
        status = 'verbatim_review'
    elif resource['source'] == 'credits':
        status = 'credits_review'
    else:
        status = 'candidate'
    return dict(resource=resource, index=index, section=section, key=key, offset=offset,
                original_bytes=size, original_sha256=sha(text.encode(encoding)), encoding=encoding,
                category=category(resource['source'], section, key), source=text, status=status,
                tokens=CONTROL.findall(text))


def startup_rows(disc, operations):
    program = disc.files['SLUS_213.56']
    data = disc.read(program.offset, program.size)
    resource = dict(container='SLUS_213.56', source='startup', lin_offsets=[])
    results = []
    for operation in operations:
        cursor = operation.offset - program.offset
        if not 0xF6000 <= cursor < program.size or operation.kind != 3:
            continue
        start = data.rfind(b'\0', max(0, cursor - 16), cursor) + 1
        if not start:
            raise ValueError(f'Could not anchor startup text at 0x{cursor:X}')
        end = data.index(b'\0', cursor, cursor + operation.size + 32)
        text = data[start:end].decode('windows-1252')
        results.append(resource_row(resource, len(results), ('STARTUP', f'0x{start:X}', text, start, end - start), 'windows-1252'))
    return results


def write_results(output, rows, coverage):
    groups = defaultdict(list)
    empty = 0
    for row in rows:
        identity = f'{row["resource"]["source"]}\0{row["resource"].get("sha256", "")}\0{row["index"]}'
        row['occurrence_id'] = 'o-' + sha(identity.encode())[:20]
        if not row['source'].strip():
            empty += 1
            continue
        row['text_id'] = 't-' + sha(row['source'].encode())[:20]
        groups[row['text_id']].append(row)
    unique = []
    classified = defaultdict(list)
    for tid, occurrences in groups.items():
        present = Counter(row['category'] for row in occurrences)
        primary = present.most_common(1)[0][0]
        first = occurrences[0]
        row = dict(id=tid, source=first['source'], category=primary, categories=list(present),
                   tokens=first['tokens'], occurrence_ids=[item['occurrence_id'] for item in occurrences],
                   context=[f'{item["resource"]["source"]}/{item["section"]}/{item["key"]}' for item in occurrences[:4]],
                   statuses=sorted({item['status'] for item in occurrences}), translation='')
        unique.append(row)
        classified[primary].append(row)
    output.mkdir(parents=True, exist_ok=True)
    write_jsonl(output / 'occurrences.jsonl', rows)
    write_jsonl(output / 'unique.jsonl', unique)
    for kind, items in sorted(classified.items()):
        lines = []
        for row in items:
            lines.extend((f'# {row["id"]} | {row["context"][0]} | {len(row["occurrence_ids"])} 处',
                          '> ' + json.dumps(row['source'], ensure_ascii=False), '<', ''))
        (output / f'{kind}.txt').write_text('\n'.join(lines), encoding='utf-8', newline='\n')
    coverage.update(logical_rows=len(rows), blank_rows=empty, nonblank_rows=len(rows) - empty,
                    unique_rows=len(unique), duplicates=len(rows) - empty - len(unique),
                    logical_statuses=dict(Counter(row['status'] for row in rows)),
                    unique_statuses=dict(Counter('/'.join(row['statuses']) for row in unique)),
                    invalid_loc_candidates=sum(sum(item['invalid_magic'].values()) for item in coverage['packages']),
                    categories={kind: len(items) for kind, items in sorted(classified.items())})
    (output / 'coverage.json').write_text(json.dumps(coverage, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in coverage.items() if key != 'packages'}, ensure_ascii=True))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('image', type=Path)
    parser.add_argument('archive', type=Path)
    parser.add_argument('chdman', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    handle, scratch = tempfile.mkstemp(dir=Path.cwd(), prefix='scda-loc-', suffix='.raw')
    os.close(handle)
    scratch = Path(scratch).relative_to(Path.cwd())
    try:
        disc = Disc(args.image, args.chdman, scratch)
        operations = patch_operations(args.archive, disc)
        rows = startup_rows(disc, operations)
        print(f'Startup records: {len(rows)}', flush=True)
        entry = disc.files['OFF_LINS.UMD']
        disc.extract_raw(entry.lba, (entry.size + SECTOR - 1) // SECTOR)
        resources = {}
        coverage = dict(packages=[], localization_instances=0, physical_nonblank_rows=0,
                        excluded=['VIDEOS.UMD', 'graphics', 'ON_LINS.UMD'])
        with scratch.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            view = SectorView(mapped, entry.size)
            for lin_offset, end in find_lins(view):
                if len(coverage['packages']) % 10 == 0:
                    print(f"LIN index {len(coverage['packages']) + 1}: 0x{lin_offset:X}", flush=True)
                data = decode_common(view, lin_offset, end)
                catalog = loc_directory(data)
                candidates, invalid = loc_candidates(data, catalog)
                try:
                    english = match_language(candidates, catalog)
                except ValueError as error:
                    coverage['packages'].append(dict(offset=lin_offset, loc_candidates=len(candidates), invalid_magic=invalid, issue=str(error)))
                    continue
                coverage['packages'].append(dict(offset=lin_offset, loc_candidates=len(candidates), invalid_magic=invalid, english=len(english)))
                for base, offset, size, values in english:
                    digest = sha(data[offset:offset + size])
                    key = (base, digest)
                    coverage['localization_instances'] += 1
                    coverage['physical_nonblank_rows'] += sum(bool(text.strip()) for _, _, text, _, _ in values)
                    if key in resources:
                        resources[key]['lin_offsets'].append([lin_offset, offset])
                        continue
                    resource = dict(container='OFF_LINS.UMD', source=base, sha256=digest, bytes=size,
                                    lin_offsets=[[lin_offset, offset]])
                    resources[key] = resource
                    for index, (section, prop, text, position, length) in enumerate(values):
                        relative = None if position is None else position - offset
                        rows.append(resource_row(resource, index, (section, prop, text, relative, length), 'utf-16-le'))
        coverage.update(lin_packages=len(coverage['packages']), parsed_packages=sum('english' in item for item in coverage['packages']),
                        unique_localization_resources=len(resources), startup_rows=sum(row['resource']['source'] == 'startup' for row in rows))
        write_results(args.output, rows, coverage)
    finally:
        scratch.unlink()


if __name__ == '__main__':
    main()
