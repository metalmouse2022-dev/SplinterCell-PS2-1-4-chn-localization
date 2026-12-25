import argparse
import hashlib
import json
import struct
import os
import tempfile
from pathlib import Path

from build_scda_font_capacity import CapacityFont, free_cells, glyph_masks, make_font, make_textures, verify_font, verify_lin
from build_scda_glyph_probe import pack_lin
from build_scda_playtest_iso import CHUNK, FIRST, ICELAND, ISO_LENGTH, MENU, UMD_LBA, UMD_LENGTH, View, decode, filesystem_report
from build_scda_small_font_control import DIMS
from build_scda_title_binding_control import NEW_BINDING, OLD_BINDING
from inspect_scda_resources import Disc, SECTOR
from prepare_scda_translation import load_lines
from repack_scda_off_lins import ENTRY, align, lin_sections, read_catalog
from scan_scda_english import CONTROL, loc_candidates, loc_directory, match_language, sha
from scda_full_loc import directory_entries, rebuild_english
from scda_startup_text import patch_startup


ONLINE_SCOPE = 'Standalone online binaries/maps are not part of the accepted Korean-reference scope'
MFT_PATH = b'DataPSX2\\Magma\\Data\\Fonts\\Text Regular 18.mft'
LIN_LIMIT = 32 * 1024 * 1024
COMPACT_CELL = 10
COMPACT_BITMAP_SIZE = 10
BODY_METRIC = 12


def needed(entries, translations):
    result = set()
    for _, _, _, rows in entries:
        for _, _, source, location, _ in rows:
            if location is not None and source.strip():
                text = translations[source] or source
                result.update(char for char in CONTROL.sub('', text) if ord(char) > 255)
    return result


def check_languages(before, after, translations):
    old_catalog, new_catalog = loc_directory(before), loc_directory(after)
    old_entries, old_errors = loc_candidates(before, old_catalog)
    new_entries, new_errors = loc_candidates(after, new_catalog)
    if old_errors or new_errors or len(old_entries) != len(new_entries) or len(old_entries) % 5:
        raise ValueError('Cannot pair original and rebuilt localization blocks')
    count = len(old_entries) // 5
    texts = 0
    for index, ((old_at, old_size, old_rows), (new_at, new_size, new_rows)) in enumerate(zip(old_entries, new_entries, strict=True)):
        if index >= count:
            if before[old_at:old_at + old_size] != after[new_at:new_at + new_size]:
                raise ValueError('A non-English localization block changed')
            continue
        expected = [(section, key, (translations[text] or text) if text.strip() else text, offset is None)
                    for section, key, text, offset, _ in old_rows]
        actual = [(section, key, text, offset is None) for section, key, text, offset, _ in new_rows]
        if expected != actual:
            raise ValueError('A translated block changed keys, values or missing records')
        texts += sum(first[2] != second[2] for first, second in zip(expected, old_rows, strict=True))
    return texts


def preflight_member(stock, translations, ledger, font_path):
    if len(stock) > LIN_LIMIT:
        raise ValueError('Compressed LIN exceeds bounded analysis budget')
    common = decode(stock)
    index = loc_directory(common)
    candidates, rejected = loc_candidates(common, index)
    if rejected:
        raise ValueError('Rejected a source LOC block')
    english = match_language(candidates, index)
    characters = ''.join(sorted(needed(english, translations)))
    dims = DIMS
    positions = free_cells(dims, COMPACT_CELL)
    if len(characters) > len(positions):
        raise ValueError(f'{len(characters)} needed glyphs exceed the {len(positions)} {dims} atlas cells')
    positions = positions[:len(characters)]
    masks = glyph_masks(font_path, characters, COMPACT_BITMAP_SIZE, COMPACT_CELL)
    rebased, handled, moved = rebuild_english(common, translations, ledger)
    original_font = CapacityFont(common)
    current_font = CapacityFont(rebased)
    if current_font.data != original_font.data or len(current_font.records) != 224:
        raise ValueError('Unexpected original Magma font')
    font = make_font(original_font, characters, positions, dims, BODY_METRIC, COMPACT_CELL)
    textures = make_textures(original_font, masks, positions, dims, COMPACT_CELL)
    directory = directory_entries(rebased)
    if directory[MFT_PATH] != current_font.directory:
        raise ValueError('MFT directory moved unexpectedly')
    virtual = (struct.unpack_from('<I', rebased, 8)[0] + 15) & ~15
    struct.pack_into('<II', rebased, current_font.directory, virtual, len(font))
    struct.pack_into('<I', rebased, 8, virtual + len(font))
    tail = rebased[current_font.sheets[-1].end:]
    bindings = tail.count(OLD_BINDING)
    rebased[current_font.start:] = font + textures + tail.replace(OLD_BINDING, NEW_BINDING)
    packed = pack_lin(stock, rebased)
    expanded = verify_lin(stock, packed, rebased)
    actual_font, _, _ = verify_font(common, expanded, original_font, characters, masks, positions, dims, COMPACT_CELL)
    if expanded[actual_font.sheets[-1].end:] != tail.replace(OLD_BINDING, NEW_BINDING):
        raise ValueError('Title bindings or unrelated trailing bytes changed')
    count = check_languages(common, expanded, translations)
    return packed, handled, dict(english_resources=len(english), replaced_values=count, font_glyphs=len(characters),
                                  title_bindings=bindings, relocated_loc_members=moved, original_bytes=len(stock),
                                  rebuilt_bytes=len(packed), sheet_dimensions=dims, sha256=sha(packed))


def stock_file_extent(stream, name):
    disc = View(stream, 0, ISO_LENGTH)
    descriptor = disc.read(16 * SECTOR, SECTOR)
    lba, size = struct.unpack_from('<I4xI', descriptor, 158)
    for part in name.split('/'):
        listing = disc.read(lba * SECTOR, size)
        cursor = 0
        while cursor < len(listing):
            length = listing[cursor]
            if not length:
                cursor = align_sector(cursor + 1)
                continue
            record = listing[cursor:cursor + length]
            if record[33:33 + record[32]].split(b';')[0].decode('ascii') == part:
                lba, size = struct.unpack_from('<I4xI', record, 2)
                break
            cursor += length
        else:
            raise ValueError(f'File not found on ISO: {name}')
    return lba * SECTOR, size


def align_sector(value):
    return (value + SECTOR - 1) // SECTOR * SECTOR


def catalog_plan(source, catalog, changes):
    physical = sorted(catalog.entries, key=lambda entry: entry.offset)
    digests = {}
    duplicates = []
    for entry in physical:
        if not entry.name.lower().endswith('.tga'):
            continue
        payload = source.read(entry.offset, entry.size)
        identity = entry.size, sha(payload)
        first = digests.setdefault(identity, entry)
        if first != entry and source.read(first.offset, first.size) == payload:
            duplicates.append((entry, first))
    aliases = {entry.name: first.name for entry, first in duplicates if entry.offset == first.offset}
    enlarged = sum(align(len(changes[entry.name]) if entry.name in changes else entry.size)
                   for entry in physical if entry.name not in aliases) - catalog.offset
    for entry, first in reversed(duplicates):
        if enlarged <= 0:
            break
        if entry.name in aliases:
            continue
        aliases[entry.name] = first.name
        enlarged -= align(entry.size)
    extents = {}
    cursor = 0
    for entry in physical:
        if entry.name in aliases:
            continue
        size = len(changes[entry.name]) if entry.name in changes else entry.size
        extents[entry.name] = (cursor, size)
        cursor += align(size)
    if cursor > catalog.offset:
        raise ValueError(f'Localized UMD needs an additional {cursor - catalog.offset} bytes inside its fixed disc extent')
    for alias, canonical in aliases.items():
        extents[alias] = extents[canonical]
    folder = bytearray(catalog.data)
    for entry in catalog.entries:
        ENTRY.pack_into(folder, entry.directory_at, *extents[entry.name], entry.flags)
    return physical, extents, aliases, folder, cursor


def write_sequential(source, output, catalog, plan, changes, startup, copy_iso=True):
    physical, extents, aliases, directory, tail = plan
    patches = sorted(startup.items())

    def copy_until(end):
        while output.tell() < end:
            offset = output.tell()
            output.write(source.read(offset, min(CHUNK, end - offset)))

    if copy_iso:
        for offset, binary in patches:
            copy_until(offset)
            output.write(binary)
        copy_until(UMD_LBA * SECTOR)
    else:
        if patches:
            raise ValueError('UMD-only rewrite cannot apply startup patches')
        output.seek(UMD_LBA * SECTOR)
    umd_base = output.tell()
    if umd_base != UMD_LBA * SECTOR:
        raise ValueError('A startup asset reaches the UMD start')
    for member in physical:
        if member.name in aliases:
            continue
        offset, length = extents[member.name]
        if output.tell() != umd_base + offset:
            raise ValueError(f'Unexpected output offset: {member.name}')
        payload = changes[member.name] if member.name in changes else source.read(umd_base + member.offset, member.size)
        output.write(payload)
        output.write(b'\0' * (align(length) - length))
    if output.tell() != umd_base + tail:
        raise ValueError('Incorrect packed payload total')
    while output.tell() < umd_base + catalog.offset:
        output.write(b'\0' * min(CHUNK, umd_base + catalog.offset - output.tell()))
    output.write(directory)
    copy_until(ISO_LENGTH if copy_iso else umd_base + UMD_LENGTH)


def verify_image(source, saved, catalog, plan, changes, startup):
    _, extents, aliases, _, _ = plan
    umd_base = UMD_LBA * SECTOR
    view = View(saved.stream, umd_base, UMD_LENGTH)
    output_catalog = read_catalog(view.read, view.size)
    if (output_catalog.offset, output_catalog.size, output_catalog.version, output_catalog.marker) != (
            catalog.offset, catalog.size, catalog.version, catalog.marker):
        raise ValueError('Rebuilt UMD footer differs')
    for old, new in zip(catalog.entries, output_catalog.entries, strict=True):
        if (new.name, new.offset, new.size, new.flags) != (old.name, *extents[old.name], old.flags):
            raise ValueError(f'UMD directory entry differs: {old.name}')
        expected = changes[old.name] if old.name in changes else source.read(umd_base + old.offset, old.size)
        if view.read(new.offset, new.size) != expected:
            raise ValueError(f'UMD member differs: {old.name}')
        if old.name in changes:
            lin_sections(view.read, new)
    for offset, data in startup.items():
        if saved.read(offset, len(data)) != data:
            raise ValueError('Startup file differs in the finished ISO')
    exceptions = [(offset, offset + len(data)) for offset, data in startup.items()]
    exceptions.append((umd_base, umd_base + UMD_LENGTH))
    beginning = 0
    for start, end in sorted(exceptions) + [(ISO_LENGTH, ISO_LENGTH)]:
        if not beginning <= start <= end:
            raise ValueError('Overlapping ISO extent')
        for offset in range(beginning, start, CHUNK):
            length = min(CHUNK, start - offset)
            if source.read(offset, length) != saved.read(offset, length):
                raise ValueError(f'Unrelated ISO bytes differ at 0x{offset:X}')
        beginning = end
    digest = hashlib.sha256()
    for offset in range(0, ISO_LENGTH, CHUNK):
        digest.update(saved.read(offset, min(CHUNK, ISO_LENGTH - offset)))
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('tested_iso', type=Path)
    parser.add_argument('original_chd', type=Path)
    parser.add_argument('chdman', type=Path)
    parser.add_argument('translation', type=Path)
    parser.add_argument('font', type=Path)
    parser.add_argument('report', type=Path)
    parser.add_argument('--startup-font', type=Path, required=True)
    parser.add_argument('--build', type=Path)
    args = parser.parse_args()
    receipt = json.loads(args.tested_iso.with_name('readback.json').read_text(encoding='utf-8'))
    if (args.tested_iso.name != receipt['image'] or receipt['status'] != 'OFFLINE_ICE_A_PROBE_READY' or
            args.tested_iso.stat().st_size != ISO_LENGTH or args.report.exists() or (args.build and args.build.exists())):
        raise ValueError('Use the validated v004 disc and fresh output paths')
    handle, name = tempfile.mkstemp(dir='.', suffix='.raw')
    os.close(handle)
    scratch = Path(Path(name).name)
    try:
        disc = Disc(args.original_chd, args.chdman, scratch)
        extent = disc.files['OFF_LINS.UMD']
        if (extent.lba, extent.size) != (UMD_LBA, UMD_LENGTH):
            raise ValueError('Unexpected disc resource extent')

        def original_read(offset, size):
            return disc.read(extent.offset + offset, size)

        original_catalog = read_catalog(original_read, extent.size)
        originals = {entry.name: original_read(entry.offset, entry.size) for entry in original_catalog.lins
                     if entry.name in (FIRST, MENU, ICELAND)}
    finally:
        scratch.unlink()
    table = load_lines(args.translation / '译文库.jsonl')
    original = load_lines(args.translation / 'scan_v001' / 'unique.jsonl')
    if [(row['id'], row['source']) for row in table] != [(row['id'], row['source']) for row in original]:
        raise ValueError('TM is not aligned with the original source ledger')
    translations = {row['source']: row['translation'] for row in table}
    occ = load_lines(args.translation / 'scan_v001' / 'occurrences.jsonl')
    verified_sources = {(rec['resource']['source'], rec['resource']['sha256']) for rec in occ
                        if rec['encoding'] == 'utf-16-le'}
    starts = [rec for rec in occ if rec['encoding'] == 'windows-1252']
    covered = {row['source'] for row in starts}
    members, changes = [], {}
    with args.tested_iso.open('rb') as stream:
        source = View(stream, 0, ISO_LENGTH)
        region = View(stream, UMD_LBA * SECTOR, UMD_LENGTH)
        catalog = read_catalog(region.read, region.size)
        if (len(catalog.entries), len(catalog.lins)) != (681, 39):
            raise ValueError('Expected the stock UMD catalog')
        errors = {}
        for entry in catalog.lins:
            payload = originals[entry.name] if entry.name in originals else region.read(entry.offset, entry.size)
            try:
                packed, found, details = preflight_member(payload, translations, verified_sources, args.font)
            except ValueError as error:
                errors[entry.name] = str(error)
                continue
            if args.build:
                changes[entry.name] = packed
            covered.update(found)
            details['name'] = entry.name
            members.append(details)
        exe_offset, exe_size = stock_file_extent(stream, 'SLUS_213.56')
        font_offset, font_size = stock_file_extent(stream, 'LOADER/INITIAL.LBF')
        exe, boot, startup_stats = patch_startup(source.read(exe_offset, exe_size), source.read(font_offset, font_size),
                                                starts, translations, args.startup_font)
        report = dict(status='PREFLIGHT_FAILED' if errors else 'PREFLIGHT_PASSED', failures=errors, lins=members,
                      startup=startup_stats, coverage=len(covered), requested=len(translations), image_created=False,
                      scope_exclusions=[ONLINE_SCOPE, 'images, videos and original voices'])
        if args.build and not errors and covered == translations.keys():
            filesystem = filesystem_report(args.tested_iso)
            plan = catalog_plan(region, catalog, changes)
            startup = {exe_offset: exe, font_offset: boot}
            pending = args.build.with_suffix('.iso.incomplete')
            with pending.open('xb') as output:
                write_sequential(source, output, catalog, plan, changes, startup)
            with pending.open('rb') as output:
                report['sha256'] = verify_image(source, View(output, 0, ISO_LENGTH), catalog, plan, changes, startup)
            new_filesystem = filesystem_report(pending)
            if {k: v for k, v in filesystem.items() if k != 'launcher'} != {
                    k: v for k, v in new_filesystem.items() if k != 'launcher'}:
                raise ValueError('Non-launcher ISO/UDF records changed')
            pending.rename(args.build)
            report.update(status='ONE_ISO_VERIFIED_OFFLINE', image_created=True, image=args.build.name,
                          byte_identical_image_aliases=plan[2], emulator_run=False)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'lins'}, ensure_ascii=False))
    if errors or covered != translations.keys():
        raise ValueError('Preflight is incomplete; no disc image was constructed')


if __name__ == '__main__':
    main()
