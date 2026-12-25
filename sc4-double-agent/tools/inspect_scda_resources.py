import argparse
import hashlib
import os
import re
import struct
import subprocess
import tempfile
import zipfile
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path


SECTOR = 2048
CHD_UNIT = 2448
PATCH_SHA256 = '0d1e4808cdf16c587cda79b2178a6cf2107fe29979136dc58dca4a23bed96131'
FONT_PATH = b'DataPSX2\\Magma\\Data\\Fonts\\Text Regular 18.mft\0'
MFT_MAGIC = b'Magma Font\0'


@dataclass(frozen=True)
class DiscFile:
    lba: int
    size: int

    @property
    def offset(self):
        return self.lba * SECTOR


@dataclass(frozen=True)
class Operation:
    kind: int
    offset: int
    size: int
    source: int | None = None
    data: memoryview | None = None


class Disc:
    def __init__(self, image, chdman, scratch):
        self.image = image
        self.chdman = chdman
        self.scratch = scratch
        descriptors = self.sectors(0, 32)
        pvd = descriptors[16 * SECTOR:17 * SECTOR]
        if pvd[:7] != b'\x01CD001\x01':
            raise ValueError('Expected ISO 9660 primary volume descriptor at sector 16')
        self.iso_size = struct.unpack_from('<I', pvd, 80)[0] * SECTOR
        self.files = {}
        self.read_directory('', *self.extent(pvd, 156))

    def sectors(self, start, count):
        self.extract_raw(start, count)
        raw = self.scratch.read_bytes()
        return b''.join(raw[pos:pos + SECTOR] for pos in range(0, len(raw), CHD_UNIT))

    def extract_raw(self, start, count):
        output = self.scratch
        result = subprocess.run(
            [self.chdman, 'extractraw', '-i', self.image, '-o', output, '-f',
             '-isb', str(start * CHD_UNIT), '-ib', str(count * CHD_UNIT)],
            capture_output=True, check=False,
        )
        if result.returncode:
            raise ValueError(result.stderr.decode(errors='replace'))
        if output.stat().st_size != count * CHD_UNIT:
            raise ValueError('Unexpected raw CHD sample length')

    def read(self, offset, size):
        if not 0 <= offset <= offset + size <= self.iso_size:
            raise ValueError('ISO read is out of bounds')
        start, skip = divmod(offset, SECTOR)
        return self.sectors(start, (skip + size + SECTOR - 1) // SECTOR)[skip:skip + size]

    @staticmethod
    def extent(data, cursor):
        return struct.unpack_from('<I4xI', data, cursor + 2)

    def read_directory(self, prefix, lba, size):
        directory = self.read(lba * SECTOR, size)
        cursor = 0
        while cursor < size:
            length = directory[cursor]
            if not length:
                cursor = (cursor // SECTOR + 1) * SECTOR
                continue
            record = directory[cursor:cursor + length]
            cursor += length
            if len(record) < 34 or record[32] > len(record) - 33:
                raise ValueError('Invalid ISO 9660 directory entry')
            name = record[33:33 + record[32]]
            if name in (b'\0', b'\x01'):
                continue
            path = prefix + name.decode('ascii').split(';')[0]
            location, size_bytes = self.extent(record, 0)
            if record[25] & 2:
                self.read_directory(path + '/', location, size_bytes)
            else:
                self.files[path] = DiscFile(location, size_bytes)


def patch_operations(archive, disc):
    with zipfile.ZipFile(archive) as package:
        parts = sorted(name for name in package.namelist()
                       if re.fullmatch(r'scda_ps2_kor\.bin\.\d{3}', Path(name).name))
        if [Path(name).suffix for name in parts] != [f'.{index:03}' for index in range(1, 7)]:
            raise ValueError('Expected six release v1.0 patch parts')
        payload = memoryview(b''.join(package.read(name) for name in parts))
    if hashlib.sha256(payload).hexdigest() != PATCH_SHA256:
        raise ValueError('Patch does not match the release SHA-256')
    magic, iso_size, check_offset, check_bytes, count = struct.unpack_from('<8sQQ20sI', payload)
    if magic != b'SCDAKOR1' or iso_size != disc.iso_size or disc.read(check_offset, 20) != check_bytes:
        raise ValueError('Patch does not match the ISO size and signature')
    cursor = 48
    operations = []
    for _ in range(count):
        kind = payload[cursor]
        cursor += 1
        if kind == 1:
            source, size, offset = struct.unpack_from('<QIQ', payload, cursor)
            cursor += 20
            if source + size > iso_size:
                raise ValueError('Copy source is out of bounds')
            operation = Operation(kind, offset, size, source=source)
        elif kind in (2, 3):
            if kind == 2:
                size, offset = struct.unpack_from('<IQ', payload, cursor)
                cursor += 12
            else:
                name_length, = struct.unpack_from('<H', payload, cursor)
                cursor += 2
                name = bytes(payload[cursor:cursor + name_length]).decode('ascii').upper()
                cursor += name_length
                expected, relative, size = struct.unpack_from('<III', payload, cursor)
                cursor += 12
                entry = disc.files[name]
                if entry.size != expected or relative + size > entry.size:
                    raise ValueError(f'Patch file extent mismatch: {name}')
                offset = entry.offset + relative
            operation = Operation(kind, offset, size, data=payload[cursor:cursor + size])
            cursor += size
        else:
            raise ValueError(f'Unknown patch operation {kind}')
        if operation.offset + operation.size > iso_size:
            raise ValueError('Patch operation extends beyond source ISO size')
        operations.append(operation)
    if cursor != len(payload):
        raise ValueError('Patch operation stream length mismatch')
    print(f'Patch SHA-256 verified; ISO bytes at 0x{check_offset:X} match; {count} operations')
    return operations


def patched_bytes(disc, operations, offset, size):
    result = bytearray(disc.read(offset, size))
    for operation in operations:
        start = max(offset, operation.offset)
        stop = min(offset + size, operation.offset + operation.size)
        if start >= stop:
            continue
        relative = start - operation.offset
        if operation.source is not None:
            data = disc.read(operation.source + relative, stop - start)
        else:
            data = operation.data[relative:relative + stop - start]
        result[start - offset:stop - offset] = data
    return bytes(result)


def summarize(disc, operations):
    grouped = defaultdict(Counter)
    for operation in operations:
        covered = 0
        for name, entry in disc.files.items():
            overlap = min(entry.offset + entry.size, operation.offset + operation.size) - max(entry.offset, operation.offset)
            if overlap > 0:
                grouped[name][operation.kind] += overlap
                covered += overlap
        if covered < operation.size:
            grouped['(ISO metadata / gaps)'][operation.kind] += operation.size - covered
    print(f'ISO bytes={disc.iso_size}; files={len(disc.files)}; kinds={dict(Counter(op.kind for op in operations))}')
    for name, counts in sorted(grouped.items(), key=lambda item: -sum(item[1].values())):
        if name in disc.files:
            entry = disc.files[name]
            extent = f' LBA={entry.lba} bytes={entry.size}'
        else:
            extent = ''
        print(f'{name}{extent}; patched bytes by operation={dict(counts)}')


def lin_blocks(data, offset, count):
    output = bytearray()
    for _ in range(count):
        size, = struct.unpack_from('<I', data, offset)
        if not 6 <= size <= 0x9000 or offset + 4 + size > len(data):
            raise ValueError('Invalid LIN compressed block extent')
        decoder = zlib.decompressobj()
        block = decoder.decompress(data[offset + 4:offset + 4 + size], 32769)
        if not decoder.eof or decoder.unused_data or not 0 < len(block) <= 32768:
            raise ValueError('Invalid LIN compressed block content')
        output.extend(block)
        offset += 4 + size
    return output


def font_index_size(directory):
    name = directory.index(FONT_PATH)
    return struct.unpack_from('<I', directory, name + len(FONT_PATH) + 4)[0]


def mft_codepoints(data, offset):
    count, = struct.unpack_from('<H', data, offset + 0x58)
    table = offset + 0x5A
    end = table + 23 * count
    if end + 4 > len(data) or data[end:end + 4] != b'\x01\0\0\0':
        raise ValueError('Unexpected end of the sampled MFT glyph table')
    codes = [struct.unpack_from('<H', data, table + 23 * index)[0] for index in range(count)]
    if len(set(codes)) != count:
        raise ValueError('Duplicate MFT code points')
    return codes


def inspect_fonts(disc, operations):
    entry = disc.files['OFF_LINS.UMD']
    original_header = lin_blocks(disc.read(entry.offset, 0x5000), 24, 2)
    locations = Counter()
    first_size = None
    for operation in operations:
        if operation.data is None or not entry.offset <= operation.offset < entry.offset + entry.size:
            continue
        if operation.size < 0x2200 or operation.data[28] != 0x58:
            continue
        try:
            directory = lin_blocks(operation.data, 24, 2)
        except (ValueError, zlib.error):
            continue
        if directory[:4] == b'\xa3\xc5\xe3\x9f':
            indexed_size = font_index_size(directory)
            locations[indexed_size] += 1
            if operation.offset == entry.offset:
                first_size = indexed_size
    if first_size is None:
        raise ValueError('The first patched LIN directory was not found')
    print(f'First Text Regular 18.mft index: US {font_index_size(original_header)} / KR {first_size} bytes')
    print(f'Patched LIN directories (MFT indexed bytes: copies): {dict(locations)}')

    def patched(offset, size):
        return patched_bytes(disc, operations, offset, size)

    probes = (('US', disc.read, 0x5454AF, 0x548DA8), ('KR', patched, 0x544063, 0x547A46))
    for label, read, title_block, text_block in probes:
        title = lin_blocks(read(entry.offset + title_block, 0x9000), 0, 1)
        body = lin_blocks(read(entry.offset + text_block, 0xC000), 0, 2)
        for name, data in (('Title_18', title), ('lcd_14', body), ('Text Regular 18', body)):
            offset = data.index(name.encode('ascii') + MFT_MAGIC) + len(name)
            codes = mft_codepoints(data, offset)
            hangul = sum(0xAC00 <= code <= 0xD7A3 for code in codes)
            print(f'{label} {name}: {len(codes)} glyph records, {hangul} Hangul; '
                  f'U+{min(codes):04X}..U+{max(codes):04X}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('image', type=Path)
    parser.add_argument('archive', type=Path)
    parser.add_argument('chdman', type=Path)
    args = parser.parse_args()
    descriptor, scratch = tempfile.mkstemp(prefix='scda-probe-', suffix='.raw', dir=Path.cwd())
    os.close(descriptor)
    scratch = Path(scratch).relative_to(Path.cwd())
    try:
        disc = Disc(args.image, args.chdman, scratch)
        print(disc.read(disc.files['SYSTEM.CNF'].offset, disc.files['SYSTEM.CNF'].size).decode('ascii').strip())
        operations = patch_operations(args.archive, disc)
        summarize(disc, operations)
        inspect_fonts(disc, operations)
    finally:
        scratch.unlink()


if __name__ == '__main__':
    main()
