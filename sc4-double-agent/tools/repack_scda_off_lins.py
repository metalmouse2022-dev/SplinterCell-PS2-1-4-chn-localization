import argparse
import hashlib
import json
import mmap
import os
import struct
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from build_scda_font_capacity import CapacityFont, free_cells, glyph_masks, verify
from build_scda_glyph_probe import MemoryView, load_occurrence
from inspect_scda_resources import SECTOR, Disc, patch_operations, patched_bytes
from scan_scda_english import LIN_MAGIC, SectorView, decode_common, find_lins, parse_loc, sha


FOOTER = struct.Struct('<4s4I')
ENTRY = struct.Struct('<III')
TARGET = r'System\b04_ship.lin'
UMD = 'OFF_LINS.UMD'
ALIGN = 16
CHUNK = 8 * 1024 * 1024


@dataclass(frozen=True)
class Entry:
    name: str
    offset: int
    size: int
    flags: int
    directory_at: int

    @property
    def end(self):
        return self.offset + self.size


@dataclass(frozen=True)
class Catalog:
    offset: int
    size: int
    version: int
    marker: int
    data: bytes
    entries: list[Entry]

    @property
    def lins(self):
        return [entry for entry in self.entries if entry.name.lower().endswith('.lin')]


class FileView:
    def __init__(self, stream):
        self.stream = stream
        self.size = os.fstat(stream.fileno()).st_size

    def read(self, offset, size):
        self.stream.seek(offset)
        return self.stream.read(size)


def compact_count(data):
    value = data[0] & 63
    if data[0] & 128:
        raise ValueError('Negative UMD record count')
    more = data[0] & 64
    position, shift = 1, 6
    while more:
        if position >= len(data) or shift > 27:
            raise ValueError('Invalid UMD record count')
        part = data[position]
        value |= (part & 127) << shift
        more = part & 128
        position += 1
        shift += 7
    return value, position


def read_catalog(read, size):
    magic, offset, declared, version, marker = FOOTER.unpack(read(size - FOOTER.size, FOOTER.size))
    if magic != LIN_MAGIC or declared != size or version != 1 or not 0 < offset < size - FOOTER.size:
        raise ValueError('UMD footer fields are invalid')
    catalog_bytes = size - offset - FOOTER.size
    if not 1 <= catalog_bytes <= 1024 * 1024:
        raise ValueError('Unexpected UMD catalog length')
    data = read(offset, catalog_bytes)
    if len(data) != catalog_bytes:
        raise ValueError('UMD catalog is truncated')
    count, cursor = compact_count(data)
    entries = []
    names = set()
    for _ in range(count):
        name_length = data[cursor]
        name_end = cursor + 1 + name_length
        if name_length < 2 or name_end + ENTRY.size > len(data) or data[name_end - 1] != 0:
            raise ValueError('Malformed UMD entry name')
        name = data[cursor + 1:name_end - 1].decode('ascii')
        position, length, flags = ENTRY.unpack_from(data, name_end)
        if name.casefold() in names or not name.isprintable() or position + length > offset:
            raise ValueError(f'Duplicate or out-of-bounds UMD entry: {name}')
        names.add(name.casefold())
        entries.append(Entry(name, position, length, flags, name_end))
        cursor = name_end + ENTRY.size
    if cursor != len(data):
        raise ValueError('UMD directory count or length does not match the footer')
    return Catalog(offset, size, version, marker, data, entries)


def lin_sections(read, entry):
    first = read(entry.offset, min(entry.size, 0x10000))
    end, annex_hint, common, middle, last, repeated, compressed = struct.unpack_from('<7I', first)
    if not (end == repeated and 24 < common < middle < last < end < entry.size and annex_hint > 0):
        raise ValueError(f'Invalid LIN section table: {entry.name}')
    if not 6 <= compressed <= 0x9000 or 28 + compressed > len(first):
        raise ValueError(f'Invalid first LIN block: {entry.name}')
    decoder = zlib.decompressobj()
    plain = decoder.decompress(first[28:28 + compressed], 0x8001)
    if not decoder.eof or decoder.unused_data or len(plain) > 0x8000 or not plain.startswith(LIN_MAGIC):
        raise ValueError(f'Invalid compressed LIN directory: {entry.name}')
    tail = read(entry.offset + end, entry.size - end)
    trailing_size, = struct.unpack_from('<I', tail)
    limit = len(tail) - trailing_size
    if not 4 < limit < len(tail):
        raise ValueError(f'Invalid LIN annex length: {entry.name}')
    cursor = 4
    while cursor < limit:
        length, = struct.unpack_from('<I', tail, cursor)
        if not 6 <= length <= 0x9000 or cursor + 4 + length > limit:
            raise ValueError(f'LIN annex block exceeds its own extent: {entry.name}')
        cursor += 4 + length
    return end, annex_hint, common, middle, last, repeated


def align(value):
    return (value + ALIGN - 1) & -ALIGN


def plan_layout(original, reference, reported, old_first, candidate):
    identities = [(entry.name, entry.flags) for entry in original.entries]
    if identities != [(entry.name, entry.flags) for entry in reference.entries] or len(identities) != 681:
        raise ValueError('Korean reference does not have the same named UMD catalog')
    if (reference.marker, reference.version) != (original.marker, original.version):
        raise ValueError('UMD footer opaque fields changed in the reference')
    lins = original.lins
    if [entry.offset for entry in lins] != reported or len(lins) != 39:
        raise ValueError('UMD LIN records disagree with the English extraction scan')
    first, second = lins[:2]
    if first.name != TARGET or first.offset != 0 or second.offset != align(first.end):
        raise ValueError('Unexpected first LIN extent or alignment')
    if any(entry.offset % ALIGN or entry.offset < second.offset for entry in original.entries if entry != first):
        raise ValueError('A non-target entry overlaps the old first slot or violates alignment')
    old_padding = old_first[first.size:]
    if len(old_first) != second.offset or len(candidate) <= len(old_first) or any(old_padding):
        raise ValueError('First-slot padding or candidate growth is not as expected')
    if old_padding and candidate[-len(old_padding):] != old_padding:
        raise ValueError('The candidate is missing the original first-slot padding')
    payload = candidate[:len(candidate) - len(old_padding)]
    new_padding = b'\0' * (align(len(payload)) - len(payload))
    shift = len(payload) + len(new_padding) - second.offset
    directory = bytearray(original.data)
    for entry in original.entries:
        new_offset = 0 if entry == first else entry.offset + shift
        new_length = len(payload) if entry == first else entry.size
        ENTRY.pack_into(directory, entry.directory_at, new_offset, new_length, entry.flags)
    footer = FOOTER.pack(LIN_MAGIC, original.offset + shift, original.size + shift, original.version, original.marker)
    return payload, new_padding, shift, directory, footer


def write_umd(source, path, catalog, payload, padding, directory, footer):
    position = catalog.lins[1].offset
    with path.open('xb') as output:
        output.write(payload)
        output.write(padding)
        while position < catalog.offset:
            block = source.read(position, min(CHUNK, catalog.offset - position))
            if not block:
                raise ValueError('Unexpected end of original UMD body')
            output.write(block)
            position += len(block)
        output.write(directory)
        output.write(footer)


def check_non_target_payload(source, copy, original, rebuilt, shift):
    before_sha = hashlib.sha256()
    after_sha = hashlib.sha256()
    position = original.lins[1].offset
    while position < original.offset:
        count = min(CHUNK, original.offset - position)
        before = source.read(position, count)
        after = copy.read(position + shift, count)
        if before != after or len(before) != count:
            raise ValueError(f'Moved UMD payload differs at original offset 0x{position:X}')
        before_sha.update(before)
        after_sha.update(after)
        position += count
    if before_sha.digest() != after_sha.digest() or rebuilt.offset - original.offset != shift:
        raise ValueError('Moved UMD payload hash or endpoint does not match')
    return before_sha.hexdigest()


def verify_lins(source, copy, original, rebuilt, shift):
    rows = []
    for old, new in zip(original.lins, rebuilt.lins, strict=True):
        old_header = lin_sections(source.read, old)
        new_header = lin_sections(copy.read, new)
        old_bytes = source.read(old.offset, old.size)
        new_bytes = copy.read(new.offset, new.size)
        target = old.name == TARGET
        if not target and (new.offset - old.offset != shift or old_header != new_header or old_bytes != new_bytes):
            raise ValueError(f'A later LIN does not exactly match the original: {old.name}')
        rows.append(dict(name=new.name, original_offset=old.offset, offset=new.offset,
                         original_size=old.size, size=new.size, original_sha256=sha(old_bytes),
                         sha256=sha(new_bytes), unchanged=not target, common_end=new_header[2]))
    return rows


def verify_catalog(source, copy, original, shift, payload):
    rebuilt = read_catalog(copy.read, copy.size)
    if (rebuilt.offset, rebuilt.size, rebuilt.version, rebuilt.marker) != (
            original.offset + shift, original.size + shift, original.version, original.marker):
        raise ValueError('Rebuilt UMD footer differs from its relocation plan')
    for old, new in zip(original.entries, rebuilt.entries, strict=True):
        target = old.name == TARGET
        if (new.name, new.flags, new.directory_at, new.offset, new.size) != (
                old.name, old.flags, old.directory_at, 0 if target else old.offset + shift,
                len(payload) if target else old.size):
            raise ValueError(f'Rebuilt directory record differs from plan: {old.name}')
    second = rebuilt.lins[1].offset
    if second != align(len(payload)) or any(copy.read(len(payload), second - len(payload))):
        raise ValueError('Rebuilt first LIN padding is not valid')
    detected = [offset for offset, _ in find_lins(copy)]
    if detected != [entry.offset for entry in rebuilt.lins]:
        raise ValueError('LIN headers found independently do not match the relocated catalog')
    body_hash = check_non_target_payload(source, copy, original, rebuilt, shift)
    rows = verify_lins(source, copy, original, rebuilt, shift)
    return rebuilt, body_hash, rows


def verify_embedded_font(source, copy, original, rebuilt, payload, row, font_path, repertoire):
    original_lin = source.read(0, original.lins[0].size)
    target = rebuilt.lins[0]
    saved_lin = copy.read(target.offset, target.size)
    if saved_lin != payload:
        raise ValueError('The embedded target LIN does not match the capacity sample')
    before = decode_common(MemoryView(original_lin), 0, struct.unpack_from('<I', original_lin, 8)[0])
    expected = decode_common(MemoryView(payload), 0, struct.unpack_from('<I', payload, 8)[0])
    resource = row['resource']
    _, loc_offset = resource['lin_offsets'][0]
    size = resource['bytes']
    _, entries = parse_loc(before, loc_offset, {size}, size)
    text_at = entries[row['index']][3]
    masks = glyph_masks(font_path, repertoire)
    font, occupancy, rendered = verify(original_lin, saved_lin, before, expected, CapacityFont(before), row,
                                       entries, text_at, repertoire, masks, free_cells()[:len(repertoire)])
    return len(font.records), occupancy, len(rendered)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('image', type=Path)
    parser.add_argument('korean_reference', type=Path)
    parser.add_argument('chdman', type=Path)
    parser.add_argument('font', type=Path)
    parser.add_argument('scan', type=Path)
    parser.add_argument('capacity', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--verify-existing', action='store_true')
    args = parser.parse_args()
    artifact = args.output / 'OFF_LINS.CAPACITY2500.TEST_ONLY.UMD'
    report_path = args.output / 'readback.json'
    if args.verify_existing:
        if not artifact.is_file() or report_path.exists():
            raise ValueError('Expected an existing UMD without a successful readback report')
    elif args.output.exists():
        raise FileExistsError(f'Choose a new output directory: {args.output}')
    initial = args.image.stat()
    scan = json.loads((args.scan / 'coverage.json').read_text(encoding='utf-8'))
    row = load_occurrence(args.scan / 'occurrences.jsonl')
    recorded = json.loads((args.capacity / 'readback.json').read_text(encoding='utf-8'))
    candidate = (args.capacity / 'OFF_LINS.first.zh.CAPACITY2500.TEST_ONLY.lin').read_bytes()
    repertoire = (args.capacity / 'han_repertoire.txt').read_text(encoding='utf-8').strip()
    if (recorded['status'] != 'OFFLINE_CAPACITY_PASS' or recorded['rebuilt_lin_sha256'] != sha(candidate) or
            len(repertoire) != 2500 or len(set(repertoire)) != 2500):
        raise ValueError('The prepared capacity sample is not the previously verified artifact')
    handle, scratch = tempfile.mkstemp(dir=Path.cwd(), prefix='scda-umd-repack-', suffix='.raw')
    os.close(handle)
    scratch = Path(scratch).relative_to(Path.cwd())
    try:
        disc = Disc(args.image, args.chdman, scratch)
        entry = disc.files[UMD]
        operations = patch_operations(args.korean_reference, disc)
        reference = read_catalog(lambda offset, size: patched_bytes(disc, operations, entry.offset + offset, size),
                                 entry.size)
        del operations
        disc.extract_raw(entry.lba, (entry.size + SECTOR - 1) // SECTOR)
        with scratch.open('rb') as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
            source = SectorView(mapped, entry.size)
            original = read_catalog(source.read, source.size)
            first = source.read(0, original.lins[1].offset)
            if sha(first) != recorded['original_lin_sha256']:
                raise ValueError('The original first LIN slot does not match the capacity test')
            payload, padding, shift, directory, footer = plan_layout(
                original, reference, [item['offset'] for item in scan['packages']], first, candidate)
            if not args.verify_existing:
                args.output.mkdir(parents=True)
                print(f'Writing UMD copy; {len(original.entries)} catalog records; relocation delta {shift:+d}', flush=True)
                write_umd(source, artifact, original, payload, padding, directory, footer)
            print('Re-reading saved UMD and checking every relocated LIN', flush=True)
            with artifact.open('rb') as output:
                view = FileView(output)
                rebuilt, body_hash, lins = verify_catalog(source, view, original, shift, payload)
                slots, occupation, readback = verify_embedded_font(
                    source, view, original, rebuilt, payload, row, args.font, repertoire)
    finally:
        scratch.unlink()
    final = args.image.stat()
    if (initial.st_size, initial.st_mtime_ns) != (final.st_size, final.st_mtime_ns):
        raise ValueError('The original CHD changed')
    report = dict(status='OFFLINE_UMD_READBACK_PASS', target=TARGET, umd_bytes_before=original.size,
                  umd_bytes_after=rebuilt.size, original_catalog_offset=original.offset,
                  catalog_offset=rebuilt.offset, catalog_records=len(rebuilt.entries),
                  non_target_records=len(rebuilt.entries) - 1, relocation_delta=shift,
                  lin_records=len(lins), unchanged_lins=len(lins) - 1,
                  unchanged_body_bytes=original.offset - original.lins[1].offset,
                  unchanged_body_sha256=body_hash, embedded_lin_sha256=sha(payload),
                  new_glyph_readback=readback, total_glyph_records=slots,
                  new_glyphs_per_sheet=occupation, text_readback='新游戏',
                  original_chd_size_and_mtime_unchanged=True, disc_image_rebuilt=False,
                  emulator_run=False, lins=lins)
    with report_path.open('x', encoding='utf-8', newline='\n') as output:
        output.write(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({key: value for key, value in report.items() if key != 'lins'}, ensure_ascii=True))


if __name__ == '__main__':
    main()
