import argparse
import json
import os
import struct
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from build_scda_glyph_probe import (
    CELL, DIMENSIONS, GLYPH, PIXEL_SIZE, PROBE_TEXT, FontResource, MemoryView,
    load_occurrence, pack_lin, patch_text, preview, unpack_indices,
)
from inspect_scda_resources import Disc, patch_operations, patched_bytes
from scan_scda_english import decode_common, parse_loc, sha


COUNT = 2500
LARGE = (512, 512)
TEXTURE_SIZE_FIELDS = (0x28, 0x2E, 0x34, 0x3A)


@dataclass(frozen=True)
class Texture:
    start: int
    end: int
    header: bytes
    footer: bytes
    pixels: bytes
    palette: bytes
    dims: tuple[int, int]
    mode: int
    marker: int

    @property
    def alpha(self):
        return self.palette[3::4]

    def indices(self):
        if self.mode == 2 and self.dims == DIMENSIONS:
            return unpack_indices(self)
        if self.mode != 0:
            raise ValueError(f'Unrecognized texture mode: {self.mode}, size: {self.dims}')
        output = bytearray(len(self.pixels) * 2)
        output[0::2] = bytes(value & 15 for value in self.pixels)
        output[1::2] = bytes(value >> 4 for value in self.pixels)
        return output


def size_index(data, start):
    value = data[start] & 63
    extra = data[start] & 64
    cursor = start + 1
    shift = 6
    while extra:
        if shift > 27:
            raise ValueError('Oversized texture length index')
        value |= (data[cursor] & 127) << shift
        extra = data[cursor] & 128
        cursor += 1
        shift += 7
    return value, cursor


def encode_size(value):
    base = value & 63
    value >>= 6
    result = bytearray([base | (64 if value else 0)])
    while value:
        digit = value & 127
        value >>= 7
        result.append(digit | (128 if value else 0))
    return bytes(result)


class CapacityFont(FontResource):
    def read_sheets(self, common):
        pairs = struct.unpack_from(f'<{2 * self.page_count}H', self.footer, 9)
        cursor = self.end
        result = []
        for index in range(self.page_count):
            dims = pairs[index * 2:index * 2 + 2]
            width, height = dims
            header = bytes(common[cursor:cursor + 0x44])
            if tuple(struct.unpack_from('<I', header, offset)[0] for offset in TEXTURE_SIZE_FIELDS) != dims * 2:
                raise ValueError('MFT and texture dimensions do not agree')
            count, first_pixel = size_index(common, cursor + 0x44)
            last_pixel = first_pixel + count
            end = last_pixel + 73
            footer = bytes(common[last_pixel:last_pixel + 9])
            dimension_codes = (width.bit_length() - 1, height.bit_length() - 1)
            if (end > len(common) or count * 2 != width * height or
                    struct.unpack_from('<2H', footer) != dims or
                    tuple(footer[5:7]) != dimension_codes or
                    (header[0x22], header[0x25]) != dimension_codes or footer[8] != 16):
                raise ValueError('Texture size, exponents or palette count are inconsistent')
            result.append(Texture(cursor, end, header, footer, common[first_pixel:last_pixel],
                                  bytes(common[last_pixel + 9:end]), dims, footer[4],
                                  struct.unpack_from('<I', header, 0x40)[0]))
            cursor = end
        return result


def box(record, dims, page_count=3):
    _, _, _, _, _, _, s0, t0, s1, t1 = GLYPH.unpack(record)
    page = int(s0)
    if not 0 <= page < page_count or any(int(value) != page for value in (t0, s1, t1)):
        raise ValueError('Invalid glyph page')
    width, height = dims
    left = int((s0 - page) * width)
    top = int((t0 - page) * height)
    right = int((s1 - page) * width) + 1
    bottom = int((t1 - page) * height) + 1
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise ValueError('Invalid glyph rectangle')
    return page, left, top, right, bottom


def original_uv(record, source, target):
    values = GLYPH.unpack(record)
    page = int(values[6])
    width, height = source
    large_width, large_height = target
    scale = (width / large_width, height / large_height) * 2
    coords = [page + (coord - page) * factor for coord, factor in zip(values[6:], scale, strict=True)]
    return GLYPH.pack(*values[:6], *coords)


def select_characters(pilot):
    measured = json.loads(pilot.read_text(encoding='utf-8'))
    required = set(measured['by_font']['body']['han_chars']) | set(PROBE_TEXT)
    selected = set(required)
    for first in range(0xB0, 0xD8):
        for second in range(0xA1, 0xFF):
            if len(selected) == COUNT:
                return ''.join(sorted(selected)), required
            try:
                character = bytes((first, second)).decode('gb2312')
            except UnicodeDecodeError:
                continue
            if '\u4e00' <= character <= '\u9fff':
                selected.add(character)
    raise ValueError('Could not assemble the required number of Han characters')


def glyph_masks(font_path, characters, pixel_size=PIXEL_SIZE, cell=CELL):
    font = ImageFont.truetype(str(font_path), pixel_size)

    def raster(character):
        bounds = font.getbbox(character)
        if bounds[0] < 0 or bounds[1] < 0 or bounds[2] > pixel_size or bounds[3] > pixel_size:
            raise ValueError(f'Glyph {ord(character):04X} does not fit the {pixel_size}-pixel font cell')
        canvas = Image.new('L', (cell, cell))
        margin = (cell - pixel_size) // 2
        ImageDraw.Draw(canvas).text((margin, margin), character, fill=255, font=font)
        return canvas.point(lambda value: 255 if value >= 128 else 0).tobytes()

    fallback = raster('\u0378')
    output = {character: raster(character) for character in characters}
    missing = [f'U+{ord(character):04X}' for character, bitmap in output.items() if bitmap == fallback or not any(bitmap)]
    if missing:
        raise ValueError(f'Missing or empty font bitmaps: {", ".join(missing)}')
    return output


def free_cells(dims=LARGE, cell=CELL):
    capacity = []
    for top in range(0, dims[1] - cell + 1, cell):
        for left in range(0, dims[0] - cell + 1, cell):
            if left >= DIMENSIONS[0] or top >= DIMENSIONS[1]:
                capacity.extend((page, left, top) for page in range(3))
    return capacity


def make_font(font, targets, placements, dims=LARGE, metric_size=PIXEL_SIZE, cell=CELL):
    pages = {high: row.copy() for high, row in font.high_pages.items()}
    records = [original_uv(record, DIMENSIONS, dims) for record in font.records]
    for character, (page, left, top) in zip(targets, placements, strict=True):
        code = ord(character)
        lookup = pages.setdefault(code >> 8, [0] * 256)
        lookup[code & 255] = len(records)
        uv = (page + (left + 0.5) / dims[0], page + (top + 0.5) / dims[1],
              page + (left + cell - 0.5) / dims[0], page + (top + cell - 0.5) / dims[1])
        records.append(GLYPH.pack(code, metric_size, metric_size, 0, metric_size, metric_size, *uv))
    footer = bytearray(font.footer)
    struct.pack_into('<6H', footer, 9, *(dims * 3))
    body = bytearray(font.data[:0x58]) + struct.pack('<H', len(records)) + b''.join(records)
    for high in range(256):
        body.append(int(high in pages))
        if high in pages:
            body.extend(struct.pack('<256H', *pages[high]))
    return body + footer


def make_textures(font, masks, placements, dims=LARGE, cell=CELL):
    width, height = dims
    expanded = [bytearray([sheet.alpha.index(0)]) * (width * height) for sheet in font.sheets]
    original_width, original_height = DIMENSIONS
    for sheet, raster in zip(font.sheets, expanded, strict=True):
        old = sheet.indices()
        for row in range(original_height):
            raster[row * width:row * width + original_width] = old[row * original_width:(row + 1) * original_width]
    for (page, left, top), mask in zip(placements, masks.values(), strict=True):
        alpha = font.sheets[page].alpha
        pens = (alpha.index(0), alpha.index(max(alpha)))
        for row in range(cell):
            start = (top + row) * width + left
            expanded[page][start:start + cell] = bytes(pens[bool(value)] for value in mask[row * cell:(row + 1) * cell])
    result = bytearray()
    delta = 0
    for sheet, raster in zip(font.sheets, expanded, strict=True):
        packed = bytes(low | (high << 4) for low, high in zip(raster[0::2], raster[1::2], strict=True))
        delta += len(packed) + len(encode_size(len(packed))) - len(sheet.pixels) - len(encode_size(len(sheet.pixels)))
        header = bytearray(sheet.header)
        for offset, value in zip(TEXTURE_SIZE_FIELDS, dims * 2, strict=True):
            struct.pack_into('<I', header, offset, value)
        header[0x22], header[0x25] = width.bit_length() - 1, height.bit_length() - 1
        struct.pack_into('<I', header, 0x40, sheet.marker + delta)
        footer = bytearray(sheet.footer)
        struct.pack_into('<HHBBB', footer, 0, width, height, 0, header[0x22], header[0x25])
        result.extend(header + encode_size(len(packed)) + packed + footer + sheet.palette)
    return result


def crop(raster, width, rectangle):
    left, top, right, bottom = rectangle
    return b''.join(raster[row * width + left:row * width + right] for row in range(top, bottom))


def compare_reference(font, korean):
    cumulative = 0
    for original, replacement in zip(font.sheets, korean.sheets, strict=True):
        cumulative += (len(replacement.pixels) + len(encode_size(len(replacement.pixels))) -
                       len(original.pixels) - len(encode_size(len(original.pixels))))
        if (original.dims != DIMENSIONS or original.mode != 2 or replacement.dims != (256, 256) or
                replacement.mode != 0 or original.palette != replacement.palette or
                replacement.marker - original.marker != cumulative):
            raise ValueError('Korean reference does not confirm the texture metadata delta rule')
    for char in 'WATe':
        before = font.records[font.lookup(ord(char))]
        after = korean.records[korean.lookup(ord(char))]
        old_page, *old_rect = box(before, DIMENSIONS)
        new_page, *new_rect = box(after, (256, 256))
        old = crop(font.sheets[old_page].indices(), DIMENSIONS[0], old_rect)
        new = crop(korean.sheets[new_page].indices(), 256, new_rect)
        old_alpha, new_alpha = font.sheets[old_page].alpha, korean.sheets[new_page].alpha
        if len(old) != len(new) or any(abs(old_alpha[i] - new_alpha[j]) > 78 for i, j in zip(old, new, strict=True)):
            raise ValueError(f'Original and Korean atlas sample disagree on visible glyph {char}')


def verify_lin(original, artifact, output):
    old_header = struct.unpack_from('<6I', original)
    new_header = struct.unpack_from('<6I', artifact)
    delta = len(artifact) - len(original)
    if new_header != tuple(value if index == 1 else value + delta for index, value in enumerate(old_header)):
        raise ValueError('LIN section offsets do not match the rebuilt file')
    if original[old_header[2]:] != artifact[new_header[2]:]:
        raise ValueError('A later section of the LIN changed')
    loaded = decode_common(MemoryView(artifact), 0, new_header[2])
    if loaded != output:
        raise ValueError('LIN zlib blocks did not read back exactly')
    return loaded


def verify_font(common, loaded, old_font, characters, masks, placements, dims=LARGE, cell=CELL):
    width, _ = dims
    font = CapacityFont(loaded)
    if font.codes != old_font.codes + list(map(ord, characters)):
        raise ValueError('The old or new glyph index order changed')
    if font.virtual < struct.unpack_from('<I', common, 8)[0] or font.virtual + font.length != struct.unpack_from('<I', loaded, 8)[0]:
        raise ValueError('MFT extent is invalid')
    for before, after in zip(old_font.records, font.records[:len(old_font.records)], strict=True):
        if before[:7] != after[:7] or box(before, DIMENSIONS) != box(after, dims):
            raise ValueError('An existing glyph lost its metrics or texel coordinates')
    indices = []
    page_occupancy = [0] * 3
    protected = [set() for _ in range(3)]
    cumulative = 0
    for page, (old, new) in enumerate(zip(old_font.sheets, font.sheets, strict=True)):
        cumulative += len(new.pixels) + len(encode_size(len(new.pixels))) - len(old.pixels) - len(encode_size(len(old.pixels)))
        if new.dims != dims or new.mode != 0 or old.palette != new.palette or new.marker != old.marker + cumulative:
            raise ValueError('Resized texture metadata differs from the expected contract')
        raster = new.indices()
        indices.append(raster)
        if crop(raster, width, (0, 0, *DIMENSIONS)) != old.indices():
            raise ValueError('Original atlas pixels did not survive enlargement')
        protected[page].update(y * width + x for y in range(DIMENSIONS[1]) for x in range(DIMENSIONS[0]))
    readback = {}
    for character, (page, left, top) in zip(characters, placements, strict=True):
        slot = font.lookup(ord(character))
        glyph = font.records[slot]
        page_read, *area = box(glyph, dims)
        if (page_read, *area) != (page, left, top, left + cell, top + cell):
            raise ValueError(f'MFT slot points to a wrong glyph cell: U+{ord(character):04X}')
        covered = {y * width + x for y in range(top, top + cell) for x in range(left, left + cell)}
        if covered & protected[page]:
            raise ValueError(f'New glyph overlaps another glyph or the original atlas: U+{ord(character):04X}')
        protected[page].update(covered)
        alpha = font.sheets[page].alpha
        pixel_bytes = bytes(alpha[value] for value in crop(indices[page], width, area))
        if pixel_bytes != bytes(max(alpha) if flag else 0 for flag in masks[character]):
            raise ValueError(f'Glyph mask differed on disk: U+{ord(character):04X}')
        readback[character] = pixel_bytes
        page_occupancy[page] += 1
    for page, image in enumerate(indices):
        alpha = font.sheets[page].alpha
        if any(alpha[index] for offset, index in enumerate(image) if offset not in protected[page]):
            raise ValueError('An unassigned pixel became visible')
    return font, page_occupancy, readback


def verify(original, artifact, common, output, old_font, row, old_entries, text_offset, characters, masks, placements):
    loaded = verify_lin(original, artifact, output)
    font, page_occupancy, readback = verify_font(common, loaded, old_font, characters, masks, placements)
    resource = row['resource']
    _, offset = resource['lin_offsets'][0]
    size = resource['bytes']
    _, entries = parse_loc(loaded, offset, {size}, size)
    expected = old_entries.copy()
    section, key, _, position, _ = expected[row['index']]
    expected[row['index']] = (section, key, PROBE_TEXT, position, len(PROBE_TEXT.encode('utf-16-le')))
    if entries != expected:
        raise ValueError('Probe LOC or another menu string did not read back')
    restored = bytearray(loaded)
    restored[font.start:font.sheets[-1].end] = common[old_font.start:old_font.sheets[-1].end]
    for start, size in ((8, 4), (old_font.directory, 8), (text_offset, row['original_bytes'] + 2)):
        restored[start:start + size] = common[start:start + size]
    if restored != common:
        raise ValueError('Some non-font/non-probe data changed')
    return font, page_occupancy, readback


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('image', type=Path)
    parser.add_argument('korean_reference', type=Path)
    parser.add_argument('chdman', type=Path)
    parser.add_argument('font', type=Path)
    parser.add_argument('scan', type=Path)
    parser.add_argument('pilot', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f'Choose a new output directory: {args.output}')
    source_stat = args.image.stat()
    coverage = json.loads((args.scan / 'coverage.json').read_text(encoding='utf-8'))
    row = load_occurrence(args.scan / 'occurrences.jsonl')
    handle, scratch = tempfile.mkstemp(dir=Path.cwd(), suffix='.raw', prefix='scda-cjk-capacity-')
    os.close(handle)
    scratch = Path(scratch).relative_to(Path.cwd())
    try:
        disc = Disc(args.image, args.chdman, scratch)
        base = disc.files['OFF_LINS.UMD'].offset
        original = disc.read(base, coverage['packages'][1]['offset'])
        common = decode_common(MemoryView(original), 0, struct.unpack_from('<I', original, 8)[0])
        old_font = CapacityFont(common)
        operations = patch_operations(args.korean_reference, disc)
        korean_header = patched_bytes(disc, operations, base, 24)
        korean_stop, = struct.unpack_from('<I', korean_header, 8)
        korean_packed = patched_bytes(disc, operations, base, korean_stop)
        korean_font = CapacityFont(decode_common(MemoryView(korean_packed), 0, korean_stop))
        compare_reference(old_font, korean_font)
    finally:
        scratch.unlink()
    characters, required = select_characters(args.pilot)
    masks = glyph_masks(args.font, characters)
    capacity = free_cells()
    if len(capacity) < len(characters) or old_font.codes != list(range(0x20, 0x100)):
        raise ValueError('Unexpected source glyph inventory or insufficient atlas capacity')
    placements = capacity[:len(characters)]
    edited = bytearray(common)
    text_at, entries = patch_text(edited, row)
    if text_at >= old_font.start:
        raise ValueError('Expected the probe LOC to precede the font')
    mft = make_font(old_font, characters, placements)
    textures = make_textures(old_font, masks, placements)
    virtual = (struct.unpack_from('<I', common, 8)[0] + 15) & ~15
    struct.pack_into('<II', edited, old_font.directory, virtual, len(mft))
    struct.pack_into('<I', edited, 8, virtual + len(mft))
    edited[old_font.start:old_font.sheets[-1].end] = mft + textures
    args.output.mkdir(parents=True)
    artifact = args.output / 'OFF_LINS.first.zh.CAPACITY2500.TEST_ONLY.lin'
    artifact.write_bytes(pack_lin(original, edited))
    saved = artifact.read_bytes()
    font, occupied, rendered = verify(original, saved, common, edited, old_font, row, entries, text_at,
                                      characters, masks, placements)
    current = args.image.stat()
    if (current.st_size, current.st_mtime_ns) != (source_stat.st_size, source_stat.st_mtime_ns):
        raise ValueError('Source CHD changed while testing')
    (args.output / 'han_repertoire.txt').write_text(characters + '\n', encoding='utf-8', newline='\n')
    preview(args.output / 'glyphs_readback.png', [rendered[char] for char in PROBE_TEXT])
    rows = Counter(code >> 8 for code in font.codes)
    report = dict(status='OFFLINE_CAPACITY_PASS', han_added=len(characters),
                  unique_han_bitmaps=len(set(rendered.values())), original_glyphs_preserved=len(old_font.records),
                  total_records=len(font.records), pilot_han_covered=len(required), index_pages=len(rows),
                  sheet_dimensions=[list(sheet.dims) for sheet in font.sheets], added_cells_per_sheet=occupied,
                  total_available_cells=len(capacity), raw_4bit_atlas_bytes=sum(len(sheet.pixels) for sheet in font.sheets),
                  original_mft_bytes=old_font.length, rebuilt_mft_bytes=font.length,
                  original_lin_bytes=len(original), rebuilt_lin_bytes=len(saved),
                  original_lin_sha256=sha(original), rebuilt_lin_sha256=sha(saved),
                  glyphs_readback_verified=len(rendered), text_readback=PROBE_TEXT,
                  full_original_atlas_pixels_and_glyph_metrics_preserved=True,
                  non_target_lin_content_unchanged=True, original_chd_size_and_mtime_unchanged=True,
                  external_umd_rebuilt=False, emulator_run=False)
    (args.output / 'readback.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
