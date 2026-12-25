import argparse
import hashlib
import io
import json
import shutil
import struct
from pathlib import Path

import pycdlib

from build_scda_font_capacity import CapacityFont, free_cells, glyph_masks, verify_font, verify_lin
from build_scda_glyph_probe import MemoryView, pack_lin
from inspect_scda_resources import SECTOR
from repack_scda_off_lins import ENTRY, align, lin_sections, read_catalog
from scan_scda_english import CONTROL, decode_common, find_lins, loc_candidates, loc_directory, match_language, parse_loc, sha


UMD_LBA = 17610
UMD_LENGTH = 737754320
ISO_LENGTH = 3147235328
TEST_ISO = 'SCDA_PS2_SCDA2500_TEST_ONLY.iso'
CHUNK = 8 * 1024 * 1024
FIRST = r'System\b04_ship.lin'
MENU = r'System\menu.lin'
ICELAND = r'System\x01_iceland_a.lin'
MENU_TEXT = {
    ('pregamemenus', 'COMMON', 'MainTitleSolo'): ('Solo', '单人'),
    ('pregamemenus', 'COMMON', 'MainMenu'): ('Main Menu', '主菜单'),
    ('pregamemenus', 'COMMON', 'Continue'): ('Continue', '继续'),
    ('pregamemenus', 'COMMON', 'Back'): ('Back', '返回'),
    ('pregamemenus', 'LOADSAVE', 'LoadGame'): ('Load Game', '读取游戏'),
    ('pregamemenus', 'LOADSAVE', 'NewGame'): ('New Game', '新游戏'),
    ('ps2pregamemenus', 'GENERAL', 'SoloMenu'): ('Solo Menu', '单人菜单'),
}
ICELAND_TEXT = {
    ('x01_iceland_a', 'GENERAL', 'MapName'): ('Iceland', '冰岛'),
    ('x01_iceland_a', 'Interaction', 'dooropener'): ('Use Door Switch', '打开门'),
    ('ingamemenus', 'OPSATMENU', 'MapObjective'): ('Objective', '任务目标'),
    ('ingamemenus', 'PAUSEMENU', 'ChoiceResumeGame'): ('Resume', '继续任务'),
}


class View:
    def __init__(self, stream, offset, size):
        self.stream = stream
        self.base = offset
        self.size = size

    def read(self, offset, length):
        if not 0 <= offset <= offset + length <= self.size:
            raise ValueError('Read outside the selected extent')
        self.stream.seek(self.base + offset)
        data = self.stream.read(length)
        if len(data) != length:
            raise ValueError('Short read in the selected extent')
        return data


def filesystem_report(path):
    disc = pycdlib.PyCdlib()
    disc.open(str(path))
    try:
        records = {}
        for name, iso_path, udf_path in (
            ('umd', '/OFF_LINS.UMD;1', '/off_lins.umd'),
            ('video', '/VIDEOS.UMD;1', '/videos.umd'),
            ('launcher', '/SLUS_213.56;1', '/SLUS_213.56'),
            ('offline', '/SC4_OFF.ELF;1', '/SC4_OFF.elf'),
            ('system', '/SYSTEM.CNF;1', '/SYSTEM.CNF'),
        ):
            record = disc.get_record(iso_path=iso_path)
            udf_record = disc.get_record(udf_path=udf_path)
            if record.get_data_length() != udf_record.get_data_length():
                raise ValueError(f'ISO 9660 and UDF sizes differ: {name}')
            if name != 'video' and name != 'umd':
                iso_file, udf_file = io.BytesIO(), io.BytesIO()
                disc.get_file_from_iso_fp(iso_file, iso_path=iso_path)
                disc.get_file_from_iso_fp(udf_file, udf_path=udf_path)
                if iso_file.getvalue() != udf_file.getvalue():
                    raise ValueError(f'ISO 9660 and UDF bytes differ: {name}')
                records[name] = sha(iso_file.getvalue())
            if name in ('umd', 'video'):
                iso_start = record.extent_location()
                with disc.open_file_from_iso(iso_path=iso_path) as iso_file, disc.open_file_from_iso(udf_path=udf_path) as udf_file:
                    for offset in (0, record.get_data_length() - 4096):
                        iso_file.seek(offset)
                        udf_file.seek(offset)
                        if iso_file.read(4096) != udf_file.read(4096):
                            raise ValueError(f'ISO 9660 and UDF resolve different bytes: {name}')
                records[name] = [iso_start, record.get_data_length()]
        if records['umd'] != [UMD_LBA, UMD_LENGTH]:
            raise ValueError('The source does not have the expected OFF_LINS.UMD extent')
        return records
    finally:
        disc.close()


def decode(lin):
    return decode_common(MemoryView(lin), 0, struct.unpack_from('<I', lin, 8)[0])


def patch_probes(common, specs, font):
    edited = bytearray(common)
    catalog = loc_directory(common)
    candidates, rejected = loc_candidates(common, catalog)
    if rejected:
        raise ValueError(f'The selected LIN has invalid LOC records: {rejected}')
    verified = {}
    edits = []
    for name, base, size, rows in match_language(candidates, catalog):
        expectation = rows.copy()
        for index, (section, key, text, offset, length) in enumerate(rows):
            identity = (name, section, key)
            if identity not in specs:
                continue
            before, after = specs[identity]
            if text != before or CONTROL.findall(before) != CONTROL.findall(after):
                raise ValueError(f'Probe original text or controls differ: {identity}')
            encoded = after.encode('utf-16-le')
            if len(encoded) > length or any(font.codes[font.lookup(ord(char))] != ord(char) for char in after):
                raise ValueError(f'Probe does not fit text or font: {identity}')
            if any(other != index and where is not None and where < offset + length + 2 and
                   where + width + 2 > offset for other, (_, _, _, where, width) in enumerate(rows)):
                raise ValueError(f'A second string aliases the probe text: {identity}')
            edited[offset:offset + length + 2] = encoded.ljust(length + 2, b'\0')
            expectation[index] = (section, key, after, offset, len(encoded))
            edits.append((offset, length + 2))
            verified[identity] = (base, size, expectation)
    if verified.keys() != specs.keys():
        raise ValueError(f'Missing probe keys: {specs.keys() - verified.keys()}')
    return edited, verified, edits


def change_lin(original, reference_old, reference_new, specs):
    common = decode(original)
    old_font = CapacityFont(common)
    if old_font.data != reference_old.data or any(
            (a.header, a.footer, a.pixels, a.palette) != (b.header, b.footer, b.pixels, b.palette)
            for a, b in zip(old_font.sheets, reference_old.sheets, strict=True)):
        raise ValueError('The target LIN does not contain the original common font')
    edited, text_index, edits = patch_probes(common, specs, reference_new)
    if any(offset + size > old_font.start for offset, size in edits):
        raise ValueError('Probe string does not precede the font resource')
    source_font = reference_new.data
    textured_font = source_font + b''.join(
        sheet.header + texture_data(sheet) + sheet.footer + sheet.palette for sheet in reference_new.sheets)
    virtual = (struct.unpack_from('<I', common, 8)[0] + 15) & ~15
    struct.pack_into('<II', edited, old_font.directory, virtual, len(source_font))
    struct.pack_into('<I', edited, 8, virtual + len(source_font))
    edited[old_font.start: old_font.sheets[-1].end] = textured_font
    return pack_lin(original, edited), (common, old_font, text_index, edits, edited)


def texture_data(sheet):
    from build_scda_font_capacity import encode_size
    return encode_size(len(sheet.pixels)) + sheet.pixels


def verify_change(old, actual, context, repertoire, masks, positions):
    common, old_font, text_index, edits, expected = context
    decoded = verify_lin(old, actual, expected)
    font, _, rendered = verify_font(common, decoded, old_font, repertoire, masks, positions)
    restored = bytearray(decoded)
    restored[font.start:font.sheets[-1].end] = common[old_font.start:old_font.sheets[-1].end]
    for offset, size in [(8, 4), (old_font.directory, 8), *edits]:
        restored[offset:offset + size] = common[offset:offset + size]
    if restored != common:
        raise ValueError('An unrelated part of the target LIN differs')
    for base, size, expected_rows in text_index.values():
        if parse_loc(decoded, base, {size}, size)[1] != expected_rows:
            raise ValueError('A probe or neighbouring LOC record did not read back')
    return len(rendered)


def plan_members(source, catalog, changes):
    physical = sorted(catalog.entries, key=lambda entry: entry.offset)
    if len(physical) != 681 or len(catalog.lins) != 39 or len({entry.offset for entry in physical}) != len(physical):
        raise ValueError('Wrong stock UMD catalog')
    for entry, next_offset in zip(physical, [entry.offset for entry in physical[1:]] + [catalog.offset], strict=True):
        if entry.offset % 16 or not 0 <= next_offset - entry.end <= 15 or any(source.read(entry.end, next_offset - entry.end)):
            raise ValueError(f'Unexpected original alignment or nonzero padding: {entry.name}')
    growth = sum(align(len(changes[entry.name])) - align(entry.size) for entry in physical if entry.name in changes)
    images = {}
    duplicates = []
    for entry in physical:
        if not entry.name.lower().endswith('.tga'):
            continue
        payload = source.read(entry.offset, entry.size)
        digest = (entry.size, sha(payload))
        previous = images.setdefault(digest, entry)
        if entry != previous and source.read(previous.offset, previous.size) == payload:
            duplicates.append((entry, previous))
    aliases = {}
    for entry, previous in reversed(duplicates):
        if growth <= 0:
            break
        aliases[entry.name] = previous.name
        growth -= align(entry.size)
    cursor = 0
    extents = {}
    for entry in physical:
        if entry.name in aliases:
            continue
        size = len(changes[entry.name]) if entry.name in changes else entry.size
        if cursor + size > catalog.offset:
            raise ValueError('Not enough same-content duplicate space to fit the probe LINs')
        extents[entry.name] = cursor, size
        cursor += align(size)
    for alias, previous in aliases.items():
        extents[alias] = extents[previous]
    directory = bytearray(catalog.data)
    for entry in catalog.entries:
        ENTRY.pack_into(directory, entry.directory_at, *extents[entry.name], entry.flags)
    return physical, aliases, extents, directory, cursor


def write_members(source, stream, physical, aliases, extents, changes, catalog, directory, cursor):
    stream.seek(source.base)
    for entry in physical:
        if entry.name in aliases:
            continue
        offset, size = extents[entry.name]
        if stream.tell() != source.base + offset:
            raise ValueError('UMD writer diverged from its extent plan')
        if entry.name in changes:
            payload = changes[entry.name]
        else:
            payload = source.read(entry.offset, entry.size)
        stream.write(payload)
        stream.write(b'\0' * (align(size) - size))
    if stream.tell() != source.base + cursor or not 0 <= catalog.offset - cursor <= CHUNK:
        raise ValueError('Unexpected amount of UMD free space')
    stream.write(b'\0' * (catalog.offset - cursor))
    stream.write(directory)
    if stream.tell() != source.base + source.size - 20:
        raise ValueError('The UMD write reached beyond its own body and catalog')


def verify_umd(source, output, original, extents, changes, contexts, masks, repertoire, positions):
    rebuilt = read_catalog(output.read, output.size)
    if (rebuilt.offset, rebuilt.marker, rebuilt.version) != (original.offset, original.marker, original.version):
        raise ValueError('UMD EOF descriptor was changed')
    headers = [offset for offset, _ in find_lins(output)]
    if headers != [entry.offset for entry in rebuilt.lins]:
        raise ValueError('Independent LIN boundaries differ from the rebuilt directory')
    content = []
    for old, new in zip(original.entries, rebuilt.entries, strict=True):
        if (new.name, new.flags, new.offset, new.size) != (old.name, old.flags, *extents[old.name]):
            raise ValueError(f'UMD directory readback differs: {old.name}')
        before = source.read(old.offset, old.size)
        saved = output.read(new.offset, new.size)
        if new.name in changes:
            if saved != changes[new.name]:
                raise ValueError(f'Patched LIN bytes differ: {new.name}')
            if new.name in contexts:
                glyphs = verify_change(before, saved, contexts[new.name], repertoire, masks, positions)
            else:
                glyphs = 0
            content.append(dict(name=new.name, offset=new.offset, length=new.size, sha256=sha(saved),
                                all_new_glyphs_verified=glyphs))
        elif saved != before:
            raise ValueError(f'Non-target UMD member content changed: {new.name}')
        if new.name.lower().endswith('.lin'):
            lin_sections(output.read, new)
    return content


def verify_disc(source, output, size, offset, length):
    full_hash = hashlib.sha256()
    unchanged_hash = hashlib.sha256()
    position = 0
    for start, end, touched in ((0, offset, False), (offset, offset + length, True), (offset + length, size, False)):
        if position != start:
            raise ValueError('Non-contiguous disc verification plan')
        output.seek(start)
        source.seek(start)
        while position < end:
            count = min(CHUNK, end - position)
            data = output.read(count)
            if len(data) != count:
                raise ValueError('Short read in output image')
            if not touched:
                if source.read(count) != data:
                    raise ValueError(f'A disc byte outside OFF_LINS.UMD changed at 0x{position:X}')
                unchanged_hash.update(data)
            full_hash.update(data)
            position += count
    return full_hash.hexdigest(), unchanged_hash.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('pristine_iso', type=Path)
    parser.add_argument('font', type=Path)
    parser.add_argument('capacity', type=Path)
    parser.add_argument('umd_probe', type=Path)
    args = parser.parse_args()
    if args.pristine_iso.name != 'pristine.work.iso' or args.pristine_iso.stat().st_size != ISO_LENGTH:
        raise ValueError('Supply a separate pristine.work.iso of the exact source size')
    output = args.pristine_iso.with_name(TEST_ISO)
    intermediate = output.with_suffix('.iso.incomplete')
    report_path = output.with_name('readback.json')
    if any(path.exists() for path in (intermediate, output, report_path)):
        raise FileExistsError('Test output or an incomplete copy is already present')
    filesystem = filesystem_report(args.pristine_iso)
    capacity_report = json.loads((args.capacity / 'readback.json').read_text(encoding='utf-8'))
    repertoire = (args.capacity / 'han_repertoire.txt').read_text(encoding='utf-8').strip()
    positions = free_cells()[:len(repertoire)]
    masks = glyph_masks(args.font, repertoire)
    with args.pristine_iso.open('rb') as source, args.umd_probe.open('rb') as mounted:
        before = View(source, UMD_LBA * SECTOR, UMD_LENGTH)
        original = read_catalog(before.read, before.size)
        probe = View(mounted, 0, args.umd_probe.stat().st_size)
        probe_first = read_catalog(probe.read, probe.size).lins[0]
        first = original.lins[0]
        first_stock = before.read(first.offset, first.size)
        first_payload = probe.read(probe_first.offset, probe_first.size)
        if (first.name, probe_first.name) != (FIRST, FIRST) or len(repertoire) != 2500 or len(set(repertoire)) != 2500:
            raise ValueError('Unexpected probe target or repertoire')
        padded_first = first_stock.ljust(align(first.size), b'\0')
        original_padding = len(padded_first) - len(first_stock)
        if (sha(padded_first) != capacity_report['original_lin_sha256'] or
                sha(first_payload + b'\0' * original_padding) != capacity_report['rebuilt_lin_sha256']):
            raise ValueError('Stock or repacked capacity LIN does not match the verified artifacts')
        first_plain = decode(first_stock)
        first_font = CapacityFont(first_plain)
        expanded_font = CapacityFont(decode(first_payload))
        changes = {FIRST: first_payload}
        contexts = {}
        for name, probes in ((MENU, MENU_TEXT), (ICELAND, ICELAND_TEXT)):
            member = next(entry for entry in original.lins if entry.name == name)
            changes[name], contexts[name] = change_lin(before.read(member.offset, member.size), first_font,
                                                       expanded_font, probes)
        physical, aliases, extents, directory, end = plan_members(before, original, changes)
        print(f'Planned {len(changes)} target LINs, {len(aliases)} byte-identical duplicate extents, unchanged disc LBA/length', flush=True)
        with intermediate.open('xb') as destination:
            source.seek(0)
            shutil.copyfileobj(source, destination, CHUNK)
            write_members(before, destination, physical, aliases, extents, changes, original, directory, end)
        print('Rechecking the saved UMD, glyphs and untouched disc bytes', flush=True)
        with intermediate.open('rb') as destination:
            view = View(destination, before.base, before.size)
            details = verify_umd(before, view, original, extents, changes, contexts, masks, repertoire, positions)
            iso_hash, unchanged_hash = verify_disc(source, destination, ISO_LENGTH, before.base, before.size)
    if intermediate.stat().st_size != ISO_LENGTH or filesystem_report(intermediate) != filesystem:
        raise ValueError('Test image filesystem or size differs from the source')
    report = dict(status='OFFLINE_TEST_IMAGE_READY', image=output.name, image_sha256=iso_hash,
                  iso_bytes=ISO_LENGTH, original_partitions=filesystem, umd_catalog_records=len(original.entries),
                  lin_count=len(original.lins), changed_lins=details, unchanged_umd_members=len(original.entries)-len(changes),
                  unchanged_outside_umd_bytes=ISO_LENGTH-UMD_LENGTH, unchanged_outside_umd_sha256=unchanged_hash,
                  aliased_byte_identical_images=aliases, menu_probes=list(MENU_TEXT.values()),
                  iceland_probes=list(ICELAND_TEXT.values()), runtime_tested=False)
    intermediate.rename(output)
    with report_path.open('x', encoding='utf-8', newline='\n') as destination:
        destination.write(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
