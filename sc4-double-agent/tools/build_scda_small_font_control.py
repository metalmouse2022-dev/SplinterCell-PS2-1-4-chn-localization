import argparse
import json
import shutil
import struct
from pathlib import Path

from build_scda_font_capacity import CapacityFont, free_cells, glyph_masks, make_font, make_textures, verify_font, verify_lin
from build_scda_glyph_probe import pack_lin
from build_scda_playtest_iso import (
    CHUNK, FIRST, ICELAND, ICELAND_TEXT, ISO_LENGTH, MENU, MENU_TEXT, TEST_ISO,
    UMD_LBA, UMD_LENGTH, View, decode, filesystem_report, verify_disc,
)
from inspect_scda_resources import SECTOR
from repack_scda_off_lins import ENTRY, lin_sections, read_catalog
from scan_scda_english import find_lins, loc_candidates, loc_directory, match_language, sha


DIMS = (256, 256)
NAME = 'SCDA_PS2_336_FONT_AB_TEST_ONLY.iso'
TARGETS = (FIRST, MENU, ICELAND)


def select_repertoire(pilot, original):
    data = json.loads(pilot.read_text(encoding='utf-8'))
    characters = set(data['by_font']['body']['han_chars'])
    for probes in (MENU_TEXT, ICELAND_TEXT):
        characters.update(''.join(target for _, target in probes.values()))
    if not characters <= set(original) or len(characters) != 336:
        raise ValueError('Expected a 336-character subset of the v001 repertoire')
    return ''.join(char for char in original if char in characters)


def restore_nonfont(common, changed, old_font, new_font):
    restored = bytearray(changed)
    restored[new_font.start:new_font.sheets[-1].end] = common[old_font.start:old_font.sheets[-1].end]
    restored[8:12] = common[8:12]
    restored[old_font.directory:old_font.directory + 8] = common[old_font.directory:old_font.directory + 8]
    if restored != common:
        raise ValueError('A non-font byte changed in the decompressed LIN')


def rebuild_member(stock, v001, characters, masks, slots):
    stock_common = decode(stock)
    stock_font = CapacityFont(stock_common)
    v001_common = decode(v001)
    old_font = CapacityFont(v001_common)
    if (len(old_font.records), len(stock_font.records)) != (2724, 224):
        raise ValueError('Unexpected v001 or stock glyph count')
    if old_font.start != stock_font.start or old_font.directory != stock_font.directory:
        raise ValueError('v001 font is not laid out at the expected resource position')
    if any(old_font.codes[old_font.lookup(ord(char))] != ord(char) for char in characters):
        raise ValueError('Subset includes a glyph that was absent from v001')
    mft = make_font(stock_font, characters, slots, DIMS)
    textures = make_textures(stock_font, masks, slots, DIMS)
    expected = bytearray(v001_common)
    struct.pack_into('<II', expected, old_font.directory, old_font.virtual, len(mft))
    struct.pack_into('<I', expected, 8, old_font.virtual + len(mft))
    expected[old_font.start:old_font.sheets[-1].end] = mft + textures
    return pack_lin(v001, expected), (stock_common, stock_font, v001_common, old_font, expected)


def verify_member(v001, rebuilt, context, characters, masks, slots, expected_probes):
    stock_common, stock_font, v001_common, old_font, expected = context
    common = verify_lin(v001, rebuilt, expected)
    font, occupation, glyphs = verify_font(stock_common, common, stock_font, characters, masks, slots, DIMS)
    restore_nonfont(v001_common, common, old_font, font)
    directory = loc_directory(common)
    candidates, rejected = loc_candidates(common, directory)
    if rejected:
        raise ValueError(f'LOC parser rejected records: {rejected}')
    english = match_language(candidates, directory)
    found = {(name, section, key): value for name, _, _, rows in english for section, key, value, _, _ in rows
             if (name, section, key) in expected_probes}
    if found != {key: translated for key, (_, translated) in expected_probes.items()}:
        raise ValueError('One or more v001 probes did not read back')
    return len(glyphs), occupation, list(found.values())


def outside_equal(before, after, allowed):
    cursor = 0
    for begin, end in sorted(allowed) + [(before.size, before.size)]:
        if not 0 <= cursor <= begin <= end <= before.size:
            raise ValueError('Unexpected overlapping UMD write spans')
        for offset in range(cursor, begin, CHUNK):
            length = min(CHUNK, begin - offset)
            if before.read(offset, length) != after.read(offset, length):
                raise ValueError(f'Unexpected UMD change at 0x{offset:X}')
        cursor = end


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('v001', type=Path)
    parser.add_argument('repertoire', type=Path)
    parser.add_argument('pilot', type=Path)
    parser.add_argument('font', type=Path)
    parser.add_argument('output_dir', type=Path)
    args = parser.parse_args()
    pristine = args.v001.with_name('pristine.work.iso')
    receipt = json.loads(args.v001.with_name('readback.json').read_text(encoding='utf-8'))
    if args.v001.name != TEST_ISO or receipt['status'] != 'OFFLINE_TEST_IMAGE_READY':
        raise ValueError('Use the original v001 test image and its receipt')
    if [path.stat().st_size for path in (args.v001, pristine)] != [ISO_LENGTH] * 2:
        raise ValueError('Unexpected ISO extent')
    if args.output_dir.exists():
        raise FileExistsError('Choose a new test directory')
    original_repertoire = args.repertoire.read_text(encoding='utf-8').strip()
    characters = select_repertoire(args.pilot, original_repertoire)
    masks = glyph_masks(args.font, characters)
    slots = free_cells(DIMS)[:len(characters)]
    filesystem = filesystem_report(args.v001)
    args.output_dir.mkdir(parents=True)
    final = args.output_dir / NAME
    interim = final.with_suffix('.iso.incomplete')
    report = args.output_dir / 'readback.json'
    with args.v001.open('rb') as source, pristine.open('rb') as stock:
        ref = View(source, UMD_LBA * SECTOR, UMD_LENGTH)
        original = View(stock, ref.base, ref.size)
        catalog = read_catalog(ref.read, ref.size)
        original_catalog = read_catalog(original.read, original.size)
        known = {item['name']: item for item in receipt['changed_lins']}
        if set(known) != set(TARGETS):
            raise ValueError('Unexpected v001 targets')
        targets = {entry.name: entry for entry in catalog.lins if entry.name in TARGETS}
        stocks = {entry.name: entry for entry in original_catalog.lins if entry.name in TARGETS}
        changes, contexts, source_members = {}, {}, {}
        directory = bytearray(catalog.data)
        for name in TARGETS:
            target, old = targets[name], stocks[name]
            v001_data = ref.read(target.offset, target.size)
            if sha(v001_data) != known[name]['sha256']:
                raise ValueError(f'Unexpected v001 member hash: {name}')
            changes[name], contexts[name] = rebuild_member(original.read(old.offset, old.size), v001_data,
                                                            characters, masks, slots)
            source_members[name] = v001_data
            if len(changes[name]) > target.size:
                raise ValueError(f'Cannot preserve this v001 member offset: {name}')
            ENTRY.pack_into(directory, target.directory_at, target.offset, len(changes[name]), target.flags)
        print('Three smaller font resources prepared; copying the original test image', flush=True)
        with interim.open('xb') as result:
            source.seek(0)
            shutil.copyfileobj(source, result, CHUNK)
            for name, payload in changes.items():
                target = targets[name]
                result.seek(ref.base + target.offset)
                result.write(payload.ljust(target.size, b'\0'))
            result.seek(ref.base + catalog.offset)
            result.write(directory)
        details = []
        with interim.open('rb') as result:
            view = View(result, ref.base, ref.size)
            actual = read_catalog(view.read, view.size)
            if (actual.offset, actual.size, actual.marker, actual.version) != (
                    catalog.offset, catalog.size, catalog.marker, catalog.version):
                raise ValueError('UMD footer changed')
            for before, after in zip(catalog.entries, actual.entries, strict=True):
                expected_size = len(changes[before.name]) if before.name in changes else before.size
                if (after.name, after.offset, after.size, after.flags) != (
                        before.name, before.offset, expected_size, before.flags):
                    raise ValueError('UMD member moved or an unrelated directory field changed')
            if [offset for offset, _ in find_lins(view)] != [entry.offset for entry in actual.lins]:
                raise ValueError('LIN headers differ from their catalog entries')
            for name, expected in changes.items():
                entry = next(item for item in actual.lins if item.name == name)
                lin_sections(view.read, entry)
                packed = view.read(entry.offset, entry.size)
                if packed != expected:
                    raise ValueError('Repacked LIN differs on disk')
                probes = (MENU_TEXT if name == MENU else ICELAND_TEXT if name == ICELAND else
                          {('pregamemenus', 'LOADSAVE', 'NewGame'): ('New Game', '新游戏')})
                count, sheets, readback = verify_member(source_members[name], packed, contexts[name],
                                                        characters, masks, slots, probes)
                details.append(dict(name=name, offset=entry.offset, old_length=targets[name].size, length=entry.size,
                                    glyph_count_verified=count, sheets=sheets, probes=readback, sha256=sha(packed)))
            allowed = [(entry.offset, entry.end) for entry in targets.values()]
            allowed += [(catalog.offset + entry.directory_at + 4, catalog.offset + entry.directory_at + 8)
                        for entry in targets.values()]
            outside_equal(ref, view, allowed)
            image_hash, unchanged_hash = verify_disc(source, result, ISO_LENGTH, ref.base, ref.size)
            if unchanged_hash != receipt['unchanged_outside_umd_sha256']:
                raise ValueError('Non-UMD bytes no longer match the original')
    if filesystem_report(interim) != filesystem:
        raise ValueError('ISO or UDF layout changed')
    interim.rename(final)
    details = dict(status='OFFLINE_AB_IMAGE_READY', image=final.name, sha256=image_hash, new_glyphs=len(characters),
                   original_glyphs=224, texture_size=list(DIMS), layout_unchanged=True,
                   unchanged_outside_umd_sha256=unchanged_hash, members=details, runtime_tested=False)
    report.write_text(json.dumps(details, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(details, ensure_ascii=True))


if __name__ == '__main__':
    main()
