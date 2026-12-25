import argparse
import hashlib
import json
import math
import os
import struct
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from inspect_scda_resources import Disc, FONT_PATH, MFT_MAGIC
from scan_scda_english import LIN_MAGIC, decode_common, parse_loc, sha


GLYPH = struct.Struct('<H5B4f')
DIMENSIONS = (128, 64)
PROBE_TEXT = '新游戏'
MFT_NAME = b'Text Regular 18' + MFT_MAGIC
PIXEL_SIZE = 12
CELL = PIXEL_SIZE + 2


class MemoryView:
    def __init__(self, data):
        self.data = data

    def read(self, offset, size):
        return self.data[offset:offset + size]


@dataclass(frozen=True)
class Sheet:
    offset: int
    pixels: bytes
    palette: bytes

    @property
    def alpha(self):
        return self.palette[3::4]


class FontResource:
    def __init__(self, common):
        name = common.index(FONT_PATH)
        self.directory = name + len(FONT_PATH)
        self.virtual, self.length = struct.unpack_from('<II', common, self.directory)
        self.start = common.index(MFT_NAME) + len(MFT_NAME) - len(MFT_MAGIC)
        self.end = self.start + self.length
        self.data = common[self.start:self.end]
        count, = struct.unpack_from('<H', self.data, 0x58)
        self.records = [self.data[0x5A + GLYPH.size * index:0x5A + GLYPH.size * (index + 1)]
                        for index in range(count)]
        self.codes = [GLYPH.unpack(record)[0] for record in self.records]
        cursor = 0x5A + GLYPH.size * count
        self.high_pages = {}
        for high in range(256):
            flag = self.data[cursor]
            cursor += 1
            if flag == 1:
                self.high_pages[high] = list(struct.unpack_from('<256H', self.data, cursor))
                cursor += 512
            elif flag != 0:
                raise ValueError('Invalid MFT high-byte page flag')
        self.footer = self.data[cursor:]
        if len(self.footer) < 23 or self.footer[-10:] != b'TGA32\0\0\0\0\0':
            raise ValueError('Unexpected MFT texture descriptor')
        self.page_count = self.footer[8]
        if not self.page_count or len(self.footer) != 19 + 4 * self.page_count:
            raise ValueError('MFT texture descriptor length does not match its page count')
        if len(set(self.codes)) != count or any(self.lookup(code) != index for index, code in enumerate(self.codes)):
            raise ValueError('MFT lookup disagrees with its glyph records')
        self.sheets = self.read_sheets(common)

    def lookup(self, code):
        row = self.high_pages.get(code >> 8)
        return 0 if row is None else row[code & 255]

    def read_sheets(self, common):
        width, height = DIMENSIONS
        cursor = self.end
        result = []
        for _ in range(self.page_count):
            dimensions = [struct.unpack_from('<I', common, cursor + position)[0]
                          for position in (0x28, 0x2E, 0x34, 0x3A)]
            if dimensions != [width, height] * 2 or common[cursor + 0x44:cursor + 0x46] != b'\x40\x40':
                raise ValueError('Expected the original 128x64 4-bit atlas')
            offset = cursor + 0x46
            end = offset + width * height // 2
            if struct.unpack_from('<HH', common, end) != DIMENSIONS:
                raise ValueError('Atlas footer dimensions are inconsistent')
            palette = common[end + 9:end + 73]
            result.append(Sheet(offset, common[offset:end], palette))
            cursor = end + 73
        return result

    def compile_additions(self, placements):
        rows = {high: values.copy() for high, values in self.high_pages.items()}
        new_records = []
        width, height = DIMENSIONS
        for character, (page, left, top) in zip(PROBE_TEXT, placements, strict=True):
            code = ord(character)
            if code in self.codes:
                raise ValueError('Probe would replace an existing MFT glyph')
            row = rows.setdefault(code >> 8, [0] * 256)
            row[code & 255] = len(self.records) + len(new_records)
            uv = (page + (left + 0.5) / width, page + (top + 0.5) / height,
                  page + (left + CELL - 0.5) / width, page + (top + CELL - 0.5) / height)
            new_records.append(GLYPH.pack(code, PIXEL_SIZE, PIXEL_SIZE, 0, PIXEL_SIZE, PIXEL_SIZE, *uv))
        result = bytearray(self.data[:0x58])
        result.extend(struct.pack('<H', len(self.records) + len(new_records)))
        result.extend(b''.join(self.records + new_records))
        for high in range(256):
            result.append(int(high in rows))
            if high in rows:
                result.extend(struct.pack('<256H', *rows[high]))
        result.extend(self.footer)
        return result


def nibble_at(x, y):
    width, _ = DIMENSIONS
    block = (y // 16) * (16 * width) + (x // 16) * 32
    row = (2 * (y // 4) + y % 2) % 8
    column_x = x + (4 if (y + 2) % 8 >= 4 else 0)
    return block + row * (2 * width) + (column_x % 8) * 4 + (y // 2) % 2 + 2 * ((x // 8) % 2)


def unpack_indices(sheet):
    width, height = DIMENSIONS
    values = []
    for y in range(height):
        for x in range(width):
            nibble = nibble_at(x, y)
            values.append((sheet.pixels[nibble // 2] >> (4 * (nibble & 1))) & 15)
    return bytes(values)


def pack_indices(values):
    width, height = DIMENSIONS
    packed = bytearray(width * height // 2)
    for position, value in enumerate(values):
        y, x = divmod(position, width)
        nibble = nibble_at(x, y)
        packed[nibble // 2] |= value << (4 * (nibble & 1))
    return packed


def glyph_box(record):
    _, _, _, _, _, _, s0, t0, s1, t1 = GLYPH.unpack(record)
    width, height = DIMENSIONS
    page = int(s0)
    if not 0 <= page < 3 or any(int(value) != page for value in (t0, s1, t1)):
        raise ValueError('Glyph crosses an atlas boundary')
    left, top, right, bottom = (math.floor((value - page) * length)
                                for value, length in zip((s0, t0, s1, t1), (width, height, width, height)))
    if left > right or top > bottom:
        raise ValueError('Inverted glyph bounds')
    return page, left, top, right + 1, bottom + 1


def positions(left, top, right, bottom):
    width, _ = DIMENSIONS
    return {y * width + x for y in range(top, bottom) for x in range(left, right)}


def place_glyphs(font):
    width, height = DIMENSIONS
    occupied = [{position for position, value in enumerate(unpack_indices(sheet)) if sheet.alpha[value]}
                for sheet in font.sheets]
    for record in font.records:
        page, left, top, right, bottom = glyph_box(record)
        occupied[page].update(positions(left, top, right, bottom))
    result = []
    for page, taken in enumerate(occupied):
        for top in range(height - CELL + 1):
            for left in range(width - CELL + 1):
                rectangle = positions(left, top, left + CELL, top + CELL)
                if not rectangle & taken:
                    result.append((page, left, top))
                    taken.update(rectangle)
                    if len(result) == len(PROBE_TEXT):
                        return result
    raise ValueError('Not enough separate transparent atlas cells for the probe')


def render_masks(font_path):
    glyph_font = ImageFont.truetype(str(font_path), PIXEL_SIZE)
    masks = []
    for character in PROBE_TEXT:
        bounds = glyph_font.getbbox(character)
        if min(bounds) < 0 or bounds[2] > PIXEL_SIZE or bounds[3] > PIXEL_SIZE:
            raise ValueError('The probe font exceeds its 12-pixel cell')
        mask = Image.new('L', (CELL, CELL))
        ImageDraw.Draw(mask).text((1, 1), character, fill=255, font=glyph_font)
        mask = mask.point(lambda value: 255 if value >= 128 else 0)
        if not mask.getbbox():
            raise ValueError('The probe font returned an empty glyph')
        masks.append(mask.tobytes())
    if len(set(masks)) != len(masks):
        raise ValueError('The probe fonts contain identical glyph fallbacks')
    return masks


def patch_atlas(common, font, placements, masks):
    width, _ = DIMENSIONS
    rows = [bytearray(unpack_indices(sheet)) for sheet in font.sheets]
    for character_page, mask in zip(placements, masks, strict=True):
        page, left, top = character_page
        alpha = font.sheets[page].alpha
        pens = (alpha.index(0), alpha.index(max(alpha)))
        for index, opacity in enumerate(mask):
            y, x = divmod(index, CELL)
            rows[page][(top + y) * width + left + x] = pens[bool(opacity)]
    for sheet, values in zip(font.sheets, rows, strict=True):
        common[sheet.offset:sheet.offset + len(sheet.pixels)] = pack_indices(values)


def load_occurrence(ledger):
    with ledger.open(encoding='utf-8') as stream:
        entries = (json.loads(line) for line in stream)
        return next(row for row in entries if row['resource']['source'] == 'pregamemenus'
                    and row['section'] == 'LOADSAVE' and row['key'] == 'NewGame'
                    and row['source'] == 'New Game' and row['resource']['lin_offsets'][0][0] == 0)


def patch_text(common, row):
    resource = row['resource']
    _, offset = resource['lin_offsets'][0]
    size = resource['bytes']
    if sha(common[offset:offset + size]) != resource['sha256']:
        raise ValueError('The probe LOC does not match the source ledger')
    _, entries = parse_loc(common, offset, {size}, size)
    index = row['index']
    section, key, text, target, old_size = entries[index]
    if (section, key, text, target - offset, old_size) != (
            row['section'], row['key'], row['source'], row['offset'], row['original_bytes']):
        raise ValueError('The probe LOC value does not match the source ledger')
    if sha(common[target:target + old_size]) != row['original_sha256']:
        raise ValueError('The probe LOC bytes do not match the source ledger')
    if any(other_target is not None and other_target < target + old_size + 2 and
           other_target + byte_count + 2 > target
           for other, (_, _, _, other_target, byte_count) in enumerate(entries) if other != index):
        raise ValueError('The probe LOC has an aliased value')
    encoded = PROBE_TEXT.encode('utf-16-le') + b'\0\0'
    if len(encoded) > old_size + 2:
        raise ValueError('The probe does not fit its original text slot')
    common[target:target + old_size + 2] = encoded.ljust(old_size + 2, b'\0')
    return target, entries


def pack_lin(original, common):
    header = struct.unpack_from('<6I', original)
    packed = bytearray()
    for offset in range(0, len(common), 0x8000):
        encoder = zlib.compressobj(level=9, wbits=13)
        block = encoder.compress(common[offset:offset + 0x8000]) + encoder.flush()
        packed.extend(struct.pack('<I', len(block)))
        packed.extend(block)
    delta = len(packed) + 24 - header[2]
    new_header = struct.pack('<6I', *(value if index == 1 else value + delta for index, value in enumerate(header)))
    return new_header + packed + original[header[2]:]


def verify_exclusive_edits(common, expanded, before, result, text_at, text_bytes):
    restored = bytearray(expanded)
    restored[result.start:result.end] = before.data
    spans = [(8, 4), (before.directory, 8), (text_at, text_bytes + 2)]
    spans.extend((sheet.offset, len(sheet.pixels)) for sheet in before.sheets)
    for offset, length in spans:
        restored[offset:offset + length] = common[offset:offset + length]
    if restored != common:
        raise ValueError('An unrelated byte changed in the uncompressed LIN')


def verify_readback(original, packed, common, expected, row, old_entries, masks):
    old_header = struct.unpack_from('<6I', original)
    new_header = struct.unpack_from('<6I', packed)
    delta = len(packed) - len(original)
    if new_header != tuple(value if index == 1 else value + delta for index, value in enumerate(old_header)):
        raise ValueError('Rebuilt LIN section offsets do not agree with its size change')
    if original[old_header[2]:] != packed[new_header[2]:]:
        raise ValueError('Unmodified LIN sections or annex changed')
    expanded = decode_common(MemoryView(packed), 0, new_header[2])
    if expanded != expected:
        raise ValueError('Rebuilt LIN did not decompress to the edited content')
    resource = row['resource']
    _, loc = resource['lin_offsets'][0]
    size = resource['bytes']
    _, entries = parse_loc(expanded, loc, {size}, size)
    expected_entries = old_entries.copy()
    section, key, _, position, _ = expected_entries[row['index']]
    expected_entries[row['index']] = (section, key, PROBE_TEXT, position, len(PROBE_TEXT.encode('utf-16-le')))
    if entries != expected_entries:
        raise ValueError('Probe text or a neighbouring LOC record did not read back')
    before, result = FontResource(common), FontResource(expanded)
    if result.records[:len(before.records)] != before.records or result.footer != before.footer:
        raise ValueError('An original glyph record or atlas descriptor changed')
    if [sheet.palette for sheet in before.sheets] != [sheet.palette for sheet in result.sheets]:
        raise ValueError('An original font palette changed')
    if result.virtual < struct.unpack_from('<I', common, 8)[0] or result.virtual + result.length != struct.unpack_from('<I', expanded, 8)[0]:
        raise ValueError('The expanded font does not fit its relocated virtual extent')
    verify_exclusive_edits(common, expanded, before, result, position, row['original_bytes'])
    changed = [set() for _ in result.sheets]
    readback = []
    details = []
    width, _ = DIMENSIONS
    layers = [unpack_indices(sheet) for sheet in result.sheets]
    for character, mask in zip(PROBE_TEXT, masks, strict=True):
        code = ord(character)
        slot = result.lookup(code)
        if slot < len(before.records) or result.codes[slot] != code:
            raise ValueError('A Chinese glyph points to the wrong MFT record')
        page, left, top, right, bottom = glyph_box(result.records[slot])
        cells = positions(left, top, right, bottom)
        if changed[page] & cells:
            raise ValueError('Chinese glyph rectangles overlap')
        changed[page].update(cells)
        alpha = result.sheets[page].alpha
        pixels = bytes(alpha[layers[page][y * width + x]] for y in range(top, bottom) for x in range(left, right))
        if pixels != bytes(max(alpha) if opacity else 0 for opacity in mask):
            raise ValueError('Chinese glyph pixels did not read back exactly')
        readback.append(pixels)
        details.append(dict(character=character, code=f'U+{code:04X}', slot=slot, sheet=page,
                            box=[left, top, right, bottom], bitmap_sha256=sha(pixels)))
    for page, (original_sheet, new_indices) in enumerate(zip(before.sheets, layers, strict=True)):
        old_indices = unpack_indices(original_sheet)
        if any(old_indices[pos] != index for pos, index in enumerate(new_indices) if pos not in changed[page]):
            raise ValueError('A non-probe font pixel changed')
    return result, details, readback


def preview(path, readback):
    canvas = Image.new('L', (3 * CELL + 2 * 3, CELL), color=0)
    for index, pixels in enumerate(readback):
        canvas.paste(Image.frombytes('L', (CELL, CELL), pixels), (index * (CELL + 3), 0))
    canvas.resize((canvas.width * 8, canvas.height * 8), Image.Resampling.NEAREST).save(path)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('image', type=Path)
    parser.add_argument('chdman', type=Path)
    parser.add_argument('font', type=Path)
    parser.add_argument('scan', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    if args.output.exists():
        raise FileExistsError(f'Choose a new output directory: {args.output}')
    row = load_occurrence(args.scan / 'occurrences.jsonl')
    coverage = json.loads((args.scan / 'coverage.json').read_text(encoding='utf-8'))
    end = coverage['packages'][1]['offset']
    source_stat = args.image.stat()
    handle, scratch = tempfile.mkstemp(dir=Path.cwd(), prefix='scda-glyph-', suffix='.raw')
    os.close(handle)
    scratch = Path(scratch).relative_to(Path.cwd())
    try:
        disc = Disc(args.image, args.chdman, scratch)
        base = disc.files['OFF_LINS.UMD'].offset
        original = disc.read(base, end)
        next_header = disc.read(base + end, 0x8000)
        next_size, = struct.unpack_from('<I', next_header, 24)
        if zlib.decompressobj().decompress(next_header[28:28 + next_size], 4) != LIN_MAGIC:
            raise ValueError('The first LIN does not end at the next indexed LIN')
    finally:
        scratch.unlink()
    header = struct.unpack_from('<6I', original)
    common = decode_common(MemoryView(original), 0, header[2])
    font = FontResource(common)
    if len(font.records) != 224 or font.high_pages.keys() != {0}:
        raise ValueError('The sample is not based on the original 224-glyph MFT')
    if len({nibble_at(x, y) for y in range(DIMENSIONS[1]) for x in range(DIMENSIONS[0])}) != math.prod(DIMENSIONS):
        raise ValueError('Atlas pixel order is not bijective')
    if any(pack_indices(unpack_indices(sheet)) != sheet.pixels for sheet in font.sheets):
        raise ValueError('Original atlas failed the byte-exact codec round trip')
    control = pack_lin(original, common)
    if decode_common(MemoryView(control), 0, struct.unpack_from('<I', control, 8)[0]) != common:
        raise ValueError('Unmodified LIN failed the container round trip')
    placements = place_glyphs(font)
    masks = render_masks(args.font)
    edited = bytearray(common)
    text_at, entries = patch_text(edited, row)
    if text_at >= font.start:
        raise ValueError('Expected the probe LOC to precede the MFT')
    patch_atlas(edited, font, placements, masks)
    mft = font.compile_additions(placements)
    virtual = (struct.unpack_from('<I', common, 8)[0] + 15) & ~15
    struct.pack_into('<II', edited, font.directory, virtual, len(mft))
    struct.pack_into('<I', edited, 8, virtual + len(mft))
    edited[font.start:font.end] = mft
    packed = pack_lin(original, edited)
    args.output.mkdir(parents=True)
    artifact = args.output / 'OFF_LINS.first.zh.TEST_ONLY.lin'
    artifact.write_bytes(packed)
    result, glyphs, pixels = verify_readback(original, artifact.read_bytes(), common, edited, row, entries, masks)
    final_stat = args.image.stat()
    if (source_stat.st_size, source_stat.st_mtime_ns) != (final_stat.st_size, final_stat.st_mtime_ns):
        raise ValueError('The input CHD changed during the probe')
    preview(args.output / 'glyphs_readback.png', pixels)
    report = dict(status='OFFLINE_READBACK_ONLY', input_chd=args.image.name, input_bytes=source_stat.st_size,
                  original_first_lin_sha256=hashlib.sha256(original).hexdigest(), rebuilt_first_lin_sha256=sha(packed),
                  original_lin_bytes=len(original), rebuilt_lin_bytes=len(packed),
                  original_mft_bytes=font.length, rebuilt_mft_bytes=result.length,
                  old_glyphs=len(font.records), new_glyphs=len(result.records), sheet_size=list(DIMENSIONS),
                  old_text=row['source'], text=PROBE_TEXT, loc_source=row['resource']['source'],
                  loc_key=row['key'], glyphs=glyphs, font_sha256=sha(args.font.read_bytes()),
                  source_chd_size_and_mtime_unchanged=True, nonprobe_atlas_pixels_unchanged=True,
                  original_index_records_unchanged=True, loc_neighbours_unchanged=True,
                  unrelated_lin_bytes_unchanged=True,
                  later_lin_sections_and_annex_unchanged=True, disc_image_rebuilt=False, emulator_run=False)
    (args.output / 'readback.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
