import argparse
import json
import shutil
import struct
from pathlib import Path

from build_scda_font_capacity import CapacityFont, verify_lin
from build_scda_glyph_probe import pack_lin
from build_scda_playtest_iso import (
    CHUNK, FIRST, ICELAND, ISO_LENGTH, MENU, UMD_LBA, UMD_LENGTH, View, decode,
    filesystem_report, verify_disc,
)
from build_scda_small_font_control import NAME as V002, outside_equal
from inspect_scda_resources import SECTOR
from repack_scda_off_lins import lin_sections, read_catalog
from scan_scda_english import find_lins, sha


OLD_BINDING = b'\x08\0\0\0Title_18'
NEW_BINDING = b'\x0f\0\0\0Text Regular 18'
TARGETS = {FIRST: 196, MENU: 80, ICELAND: 196}
NAME = 'SCDA_PS2_336_TITLE_BIND_TEST_ONLY.iso'


def make_member(original, expected_count):
    plain = decode(original)
    font = CapacityFont(plain)
    boundary = font.sheets[-1].end
    body = plain[boundary:]
    if len(font.records) != 560 or body.count(OLD_BINDING) != expected_count:
        raise ValueError('The v002 font or title bindings do not match the reference')
    edited = plain[:boundary] + body.replace(OLD_BINDING, NEW_BINDING)
    return pack_lin(original, edited), edited, boundary, body.count(NEW_BINDING)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('control', type=Path)
    parser.add_argument('output_dir', type=Path)
    args = parser.parse_args()
    receipt = json.loads(args.control.with_name('readback.json').read_text(encoding='utf-8'))
    if (args.control.name != V002 or args.control.stat().st_size != ISO_LENGTH or
            receipt['status'] != 'OFFLINE_AB_IMAGE_READY' or args.output_dir.exists()):
        raise ValueError('Supply the verified v002 image and an unused output directory')
    known = {item['name']: item for item in receipt['members']}
    filesystem = filesystem_report(args.control)
    args.output_dir.mkdir(parents=True)
    final = args.output_dir / NAME
    interim = final.with_suffix('.iso.incomplete')

    with args.control.open('rb') as source:
        view = View(source, UMD_LBA * SECTOR, UMD_LENGTH)
        catalog = read_catalog(view.read, view.size)
        entries = {item.name: item for item in catalog.lins if item.name in TARGETS}
        ordered = sorted(catalog.entries, key=lambda item: item.offset)
        directory = bytearray(catalog.data)
        allowed, changes = [], {}
        for name, count in TARGETS.items():
            entry = entries[name]
            payload = view.read(entry.offset, entry.size)
            if sha(payload) != known[name]['sha256']:
                raise ValueError(f'Unexpected v002 member hash: {name}')
            new, plain, boundary, old_count = make_member(payload, count)
            slot_end = next(item.offset for item in ordered if item.offset > entry.offset)
            if entry.offset + len(new) > slot_end or any(view.read(entry.end, slot_end - entry.end)):
                raise ValueError(f'Cannot retain the existing LIN boundary: {name}')
            length_at = catalog.offset + entry.directory_at + 4
            struct.pack_into('<I', directory, entry.directory_at + 4, len(new))
            changes[name] = (payload, new, plain, boundary, old_count)
            allowed.extend(((entry.offset, max(entry.end, entry.offset + len(new))), (length_at, length_at + 4)))

        print('Binding-only changes prepared, copying the v002 image', flush=True)
        with interim.open('xb') as destination:
            source.seek(0)
            shutil.copyfileobj(source, destination, CHUNK)
            for name, (payload, saved, _, _, _) in changes.items():
                destination.seek(view.base + entries[name].offset)
                destination.write(saved.ljust(len(payload), b'\0'))
            destination.seek(view.base + catalog.offset)
            destination.write(directory)

        results = []
        with interim.open('rb') as destination:
            result = View(destination, view.base, view.size)
            rebuilt = read_catalog(result.read, result.size)
            if (rebuilt.offset, rebuilt.size, rebuilt.marker, rebuilt.version) != (
                    catalog.offset, catalog.size, catalog.marker, catalog.version):
                raise ValueError('The UMD footer changed')
            if [offset for offset, _ in find_lins(result)] != [entry.offset for entry in rebuilt.lins]:
                raise ValueError('LIN starts do not match the rebuilt catalog')
            for before, after in zip(catalog.entries, rebuilt.entries, strict=True):
                expected_size = len(changes[before.name][1]) if before.name in changes else before.size
                if (after.name, after.offset, after.flags, after.size) != (
                        before.name, before.offset, before.flags, expected_size):
                    raise ValueError(f'Unexpected directory change: {before.name}')
                if before.name not in changes:
                    continue
                original, packed, expected, boundary, old_count = changes[before.name]
                lin_sections(result.read, after)
                written = result.read(after.offset, after.size)
                if written != packed:
                    raise ValueError('LIN on disk does not match the staged content')
                loaded = verify_lin(original, written, expected)
                previous = decode(original)
                if (loaded[:boundary] != previous[:boundary] or OLD_BINDING in loaded[boundary:] or
                        loaded[boundary:].count(NEW_BINDING) != old_count + TARGETS[before.name]):
                    raise ValueError('Font, LOC or title binding readback differed')
                parsed = CapacityFont(loaded)
                if len(parsed.codes) != 560:
                    raise ValueError('Unexpected count on the unchanged font')
                results.append(dict(name=before.name, replacements=TARGETS[before.name], offset=after.offset,
                                    original_bytes=before.size, bytes=after.size, sha256=sha(written)))
            outside_equal(view, result, allowed)
            image_hash, untouched = verify_disc(source, destination, ISO_LENGTH, view.base, view.size)
            if untouched != receipt['unchanged_outside_umd_sha256']:
                raise ValueError('The unchanged disc partition does not match v002')
    if filesystem_report(interim) != filesystem:
        raise ValueError('ISO/UDF layout changed')
    final_report = dict(status='OFFLINE_BINDING_TEST_READY', image=NAME, sha256=image_hash, bytes=ISO_LENGTH,
                        v002_sha256=receipt['sha256'], glyphs=560, new_han=336, unchanged_font_and_loc=True,
                        unchanged_member_starts=True, members=results, emulator_run=False, runtime_tested=False)
    interim.rename(final)
    (args.output_dir / 'readback.json').write_text(json.dumps(final_report, ensure_ascii=False, indent=2) + '\n',
                                                  encoding='utf-8')
    print(json.dumps(final_report, ensure_ascii=True))


if __name__ == '__main__':
    main()
