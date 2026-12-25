import struct
import zlib
from dataclasses import dataclass

from PIL import Image

from build_scda_font_capacity import CapacityFont, crop, size_index
from build_scda_glyph_probe import GLYPH
from build_scda_playtest_iso import decode
from build_scda_trimmed_font_probe import (
    DIMS, NATIVE, STOCK_COUNT, TEXELS, Glyph, glyph_record, native_glyphs, place_glyphs, stock_pixels,
)


LEGACY_LEVELS = (28, 57, 85, 113, 142, 170, 198, 227)
PIXEL_ALPHA = (0, 255) * 4 + LEGACY_LEVELS
NOTO_ALPHA = (0, 0, 85, 85, 170, 170, 255, 255) + LEGACY_LEVELS
EDGE_LOSS = 0.035


def palette(levels):
    return b''.join(bytes((255, 255, 255, alpha)) for alpha in levels)


def trim_axis(pixels, axis, limit):
    width, height = pixels.size
    if pixels.size[axis] <= limit:
        return pixels
    candidates = (
        pixels.crop((0, 0, limit, height)), pixels.crop((width - limit, 0, width, height)),
    ) if axis == 0 else (
        pixels.crop((0, 0, width, limit)), pixels.crop((0, height - limit, width, height)),
    )
    best = max(candidates, key=lambda image: sum(image.tobytes()))
    return best if sum(best.tobytes()) >= sum(pixels.tobytes()) * (1 - EDGE_LOSS) else pixels


def paired_glyphs(fusion_path, noto, codes):
    pixel = native_glyphs(fusion_path, sorted(codes))
    for first in pixel:
        second = noto[first.code]
        noto_mask = Image.frombytes('L', (second.width, second.height), second.pixels)
        noto_mask = trim_axis(noto_mask, 0, max(first.width, NATIVE - 1))
        noto_mask = trim_axis(noto_mask, 1, max(first.height, NATIVE - 1))
        width = max(first.width, noto_mask.width)
        height = max(first.height, noto_mask.height)
        left = min(first.left, NATIVE - width)
        top = min(first.top, NATIVE - height)
        x = max(0, min(second.left - left, width - noto_mask.width))
        y = max(0, min(second.top - top, height - noto_mask.height))
        first_mask = Image.new('L', (width, height))
        first_mask.paste(Image.frombytes('L', (first.width, first.height), first.pixels),
                         (first.left - left, first.top - top))
        second_mask = Image.new('L', (width, height))
        second_mask.paste(noto_mask, (x, y))
        p = first_mask.tobytes()
        n = second_mask.tobytes()
        quantized = bytes((alpha + 42) // 85 for alpha in n)
        if not any(p) or not any(quantized):
            raise ValueError(f'Empty output mask for U+{first.code:04X}')
        indices = bytes(bool(a) | (b << 1) for a, b in zip(p, quantized, strict=True))
        yield Glyph(first.code, left, top, width, height, indices), p, quantized


def legacy_lut(sheet):
    return bytes(min((0, 7, *range(8, 16)), key=lambda index: abs(PIXEL_ALPHA[index] - alpha))
                 for alpha in sheet.alpha) + b'\0' * 240


def replace_body_font(plain, old, pairs):
    if (old.codes[:STOCK_COUNT] != list(range(32, 256)) or old.page_count != 3 or
            any(sheet.dims != DIMS or sheet.mode != 0 for sheet in old.sheets)):
        raise ValueError('Unexpected localizable MFT layout')
    glyphs = [pairs[code][0] for code in old.codes[STOCK_COUNT:]]
    protected = stock_pixels(old)
    placements = place_glyphs(glyphs, protected)
    original = [sheet.indices().translate(legacy_lut(sheet)) for sheet in old.sheets]
    pixels = [bytearray(TEXELS * TEXELS) for _ in old.sheets]
    for page, rows in enumerate(protected):
        for y, bits in enumerate(rows):
            while bits:
                bit = bits & -bits
                offset = y * TEXELS + bit.bit_length() - 1
                pixels[page][offset] = original[page][offset]
                bits ^= bit
    edits = {}
    first = old.start + 0x5A + STOCK_COUNT * GLYPH.size
    records = bytearray()
    for index, glyph in enumerate(glyphs, STOCK_COUNT):
        if GLYPH.unpack(old.records[index])[5] != NATIVE:
            raise ValueError(f'Unexpected advance for U+{glyph.code:04X}')
        page, x, y = placements[glyph.code]
        records.extend(glyph_record(glyph, (page, x, y), NATIVE))
        for row in range(glyph.height):
            offset = (y + row) * TEXELS + x
            start = row * glyph.width
            pixels[page][offset:offset + glyph.width] = glyph.pixels[start:start + glyph.width]
    edits[first] = records
    for sheet, indices in zip(old.sheets, pixels, strict=True):
        length, at = size_index(plain, sheet.start + 0x44)
        data = bytes(lo | hi << 4 for lo, hi in zip(indices[::2], indices[1::2], strict=True))
        if len(data) != length:
            raise ValueError('Packed texture length changed')
        edits[at] = data
        edits[sheet.end - 64] = palette(PIXEL_ALPHA)
    return edits, placements, protected, original


@dataclass(frozen=True)
class LinDelta:
    header: bytes
    blocks: tuple
    source_size: int
    size: int

    def __len__(self):
        return self.size

    def materialize(self, source):
        if len(source) != self.source_size:
            raise ValueError('LIN base size changed')
        result = bytearray(self.header)
        begin = 24
        for start, end, data in self.blocks:
            result.extend(source[begin:start])
            result.extend(data)
            begin = end
        result.extend(source[begin:])
        if len(result) != self.size:
            raise ValueError('Unexpected rebuilt LIN size')
        return bytes(result)


def make_delta(payload, plain, edits):
    targets = tuple(sorted(edits.items()))
    header = struct.unpack_from('<6I', payload)
    cursor, raw, delta = 24, 0, 0
    blocks = []
    while cursor < header[2]:
        size, = struct.unpack_from('<I', payload, cursor)
        end = cursor + 4 + size
        span = min(0x8000, len(plain) - raw)
        nearby = [(at, data) for at, data in targets if at < raw + span and at + len(data) > raw]
        if nearby:
            unchanged = plain[raw:raw + span]
            if zlib.decompress(payload[cursor + 4:end]) != unchanged:
                raise ValueError('LIN chunk size differs from its block stride')
            changed = bytearray(unchanged)
            for at, data in nearby:
                start, finish = max(at, raw), min(at + len(data), raw + span)
                changed[start - raw:finish - raw] = data[start - at:finish - at]
            if changed != unchanged:
                options = []
                for level, strategy in ((9, zlib.Z_DEFAULT_STRATEGY), (9, zlib.Z_FILTERED)):
                    pack = zlib.compressobj(level, zlib.DEFLATED, 13, 9, strategy)
                    options.append(pack.compress(changed) + pack.flush())
                compressed = min(options, key=len)
                result = struct.pack('<I', len(compressed)) + compressed
                blocks.append((cursor, end, result))
                delta += len(result) - (end - cursor)
        raw += span
        cursor = end
    if (cursor, raw) != (header[2], len(plain)) or not blocks:
        raise ValueError('Invalid or empty LIN replacement')
    new_header = struct.pack('<6I', *(value if index == 1 else value + delta for index, value in enumerate(header)))
    return LinDelta(new_header, tuple(blocks), len(payload), len(payload) + delta)


def verify_delta(payload, plain, old, rebuilt, edits, placements, protected, original, pairs):
    if payload[struct.unpack_from('<I', payload, 8)[0]:] != rebuilt[struct.unpack_from('<I', rebuilt, 8)[0]:]:
        raise ValueError('A later LIN section changed')
    loaded = decode(rebuilt)
    for at, data in edits.items():
        if loaded[at:at + len(data)] != data:
            raise ValueError('A rebuilt glyph or palette differs after decompression')
    final = CapacityFont(loaded)
    if (final.codes, final.high_pages, final.footer, final.records[:STOCK_COUNT]) != (
            old.codes, old.high_pages, old.footer, old.records[:STOCK_COUNT]):
        raise ValueError('Glyph lookup, original metrics or page descriptors changed')
    raster = [sheet.indices() for sheet in final.sheets]
    for page, sheet in enumerate(final.sheets):
        if ((sheet.header, sheet.footer, sheet.palette) !=
                (old.sheets[page].header, old.sheets[page].footer, palette(PIXEL_ALPHA))):
            raise ValueError('Texture metadata or the primary palette differs')
        for y, bits in enumerate(protected[page]):
            while bits:
                bit = bits & -bits
                offset = y * TEXELS + bit.bit_length() - 1
                if raster[page][offset] != original[page][offset]:
                    raise ValueError('Stock glyph footprint changed')
                bits ^= bit
    for code, (page, x, y) in placements.items():
        glyph, pixel, noto = pairs[code]
        rect = (x, y, x + glyph.width, y + glyph.height)
        rec = GLYPH.unpack(final.records[final.lookup(code)])
        expected = (code, glyph.width - 1, glyph.height - 1, glyph.left, NATIVE - glyph.top, NATIVE)
        samples = crop(raster[page], TEXELS, rect)
        if (rec[:6] != expected or tuple(round((uv - page) * TEXELS) for uv in rec[6:]) != rect or
                bytes(PIXEL_ALPHA[i] for i in samples) != pixel or
                bytes(NOTO_ALPHA[i] // 85 for i in samples) != noto):
            raise ValueError(f'Glyph coordinates or one face differs for U+{code:04X}')
    for at, data in edits.items():
        loaded[at:at + len(data)] = plain[at:at + len(data)]
    if loaded != plain:
        raise ValueError('A change was made outside the font')
