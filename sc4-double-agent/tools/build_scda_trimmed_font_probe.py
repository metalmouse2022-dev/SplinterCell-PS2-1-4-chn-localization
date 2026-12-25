import argparse
import hashlib
import json
import struct
from dataclasses import dataclass
from itertools import product
from pathlib import Path

from PIL import Image

from build_scda_font_capacity import CapacityFont, box, crop, glyph_masks, size_index, verify_lin
from build_scda_full_text_iso import LIN_LIMIT, catalog_plan, verify_image, write_sequential
from build_scda_glyph_probe import DIMENSIONS, GLYPH, pack_lin
from build_scda_playtest_iso import ICELAND, ISO_LENGTH, MENU, UMD_LBA, UMD_LENGTH, View, decode
from build_scda_small_font_control import DIMS
from inspect_scda_resources import SECTOR
from repack_scda_off_lins import read_catalog
from scan_scda_english import sha


NATIVE = 12
STOCK_COUNT = 224
STOCK_GUARD = 1
TEXELS, _ = DIMS
EDGE = TEXELS - 1
ROW_HEIGHT = NATIVE - 1
PROBES = {MENU: '新游戏', ICELAND: '潜入工厂'}


@dataclass(frozen=True)
class Glyph:
    code: int
    left: int
    top: int
    width: int
    height: int
    pixels: bytes


def native_glyphs(font_path, codes):
    glyphs = []
    masks = glyph_masks(font_path, ''.join(map(chr, codes)), NATIVE, NATIVE)
    for char, mask in masks.items():
        image = Image.frombytes('L', (NATIVE, NATIVE), mask)
        left, top, right, bottom = image.getbbox()
        if right - left == 1:
            left = min(left, NATIVE - 2)
            right = left + 2
        if bottom - top == 1:
            top = min(top, NATIVE - 2)
            bottom = top + 2
        pixels = image.crop((left, top, right, bottom)).tobytes()
        glyphs.append(Glyph(ord(char), left, top, right - left, bottom - top, pixels))
    return glyphs


def stock_pixels(font):
    protected = [[0] * TEXELS for _ in font.sheets]
    for record in font.records[:STOCK_COUNT]:
        page, left, top, right, bottom = box(record, DIMS)
        start, end = max(0, left - STOCK_GUARD), min(TEXELS, right + STOCK_GUARD)
        bits = ((1 << (end - start)) - 1) << start
        for y in range(max(0, top - STOCK_GUARD), min(TEXELS, bottom + STOCK_GUARD)):
            protected[page][y] |= bits
    return protected


def row_bands(page, y_offset, blocked):
    bands = []
    for y in range(y_offset, EDGE - ROW_HEIGHT + 1, ROW_HEIGHT):
        covering = 0
        for row in blocked[y:y + ROW_HEIGHT]:
            covering |= row
        x = 0
        while x < EDGE:
            suffix = covering >> x
            if suffix & 1:
                x += 1
                continue
            width = min(EDGE - x, (suffix & -suffix).bit_length() - 1) if suffix else EDGE - x
            bands.append((width, page, x, y))
            x += width
    return bands


def first_gap(occupied, glyph):
    for page, rows in enumerate(occupied):
        for y in range(EDGE - glyph.height + 1):
            covering = 0
            for row in rows[y:y + glyph.height]:
                covering |= row
            x = 0
            while x <= EDGE - glyph.width:
                intersection = covering & (((1 << glyph.width) - 1) << x)
                if not intersection:
                    return page, x, y
                x = intersection.bit_length()
    return None


def put(occupied, glyph, cell):
    page, x, y = cell
    bits = ((1 << glyph.width) - 1) << x
    for row in range(y, y + glyph.height):
        if occupied[page][row] & bits:
            raise ValueError(f'Overlapping glyph U+{glyph.code:04X}')
        occupied[page][row] |= bits


def place_glyphs(glyphs, protected):
    options = []
    for page, blocked in enumerate(protected):
        candidates = (row_bands(page, offset, blocked) for offset in range(ROW_HEIGHT))
        options.append(sorted(candidates, key=lambda bands: sum(width // ROW_HEIGHT for width, *_ in bands),
                              reverse=True)[:5])
    ordered = sorted(glyphs, key=lambda glyph: (-glyph.height, -glyph.width, glyph.code))
    for selected in product(*options):
        bands = [band for page_bands in selected for band in page_bands]
        occupied = [rows.copy() for rows in protected]
        placements, deferred = {}, []
        for glyph in ordered:
            band = min(((width, index) for index, (width, *_) in enumerate(bands) if width >= glyph.width),
                       default=None) if glyph.height == ROW_HEIGHT else None
            if band is None:
                deferred.append(glyph)
                continue
            index = band[1]
            width, page, x, y = bands[index]
            bands[index] = (width - glyph.width, page, x + glyph.width, y)
            placements[glyph.code] = (page, x, y)
            put(occupied, glyph, (page, x, y))
        for glyph in deferred:
            cell = first_gap(occupied, glyph)
            if cell is None:
                break
            placements[glyph.code] = cell
            put(occupied, glyph, cell)
        if len(placements) == len(glyphs):
            return placements
    raise ValueError(f'The three existing pages cannot fit {len(glyphs)} trimmed glyphs')


def glyph_record(glyph, cell, advance):
    page, x, y = cell
    return GLYPH.pack(glyph.code, glyph.width - 1, glyph.height - 1, glyph.left, NATIVE - glyph.top, advance,
                      page + x / TEXELS, page + y / TEXELS,
                      page + (x + glyph.width) / TEXELS, page + (y + glyph.height) / TEXELS)


def make_member(payload, expected, font_path):
    if len(payload) > LIN_LIMIT or sha(payload) != expected['sha256']:
        raise ValueError(f'v005 LIN does not match its receipt: {expected["name"]}')
    plain = decode(payload)
    old = CapacityFont(plain)
    if (old.codes[:STOCK_COUNT] != list(range(32, 256)) or old.page_count != 3 or
            len(old.codes) - STOCK_COUNT != expected['font_glyphs'] or
            any(sheet.dims != DIMS or sheet.mode != 0 for sheet in old.sheets)):
        raise ValueError('Unexpected v005 font layout')
    glyphs = native_glyphs(font_path, old.codes[STOCK_COUNT:])
    protected = stock_pixels(old)
    layout = place_glyphs(glyphs, protected)
    original = [sheet.indices() for sheet in old.sheets]
    rasters = [bytearray([sheet.alpha.index(0)]) * (TEXELS * TEXELS) for sheet in old.sheets]
    for page, raster in enumerate(rasters):
        for y, bits in enumerate(protected[page]):
            if y < DIMENSIONS[1]:
                bits |= (1 << DIMENSIONS[0]) - 1
            while bits:
                low = bits & -bits
                pos = y * TEXELS + low.bit_length() - 1
                raster[pos] = original[page][pos]
                bits ^= low

    changed = bytearray(plain)
    for position, glyph in enumerate(glyphs, STOCK_COUNT):
        page, x, y = layout[glyph.code]
        record = glyph_record(glyph, (page, x, y), old.records[position][6])
        at = old.start + 0x5A + position * GLYPH.size
        changed[at:at + GLYPH.size] = record
        canvas = rasters[page]
        alpha = old.sheets[page].alpha
        pens = (alpha.index(0), alpha.index(max(alpha)))
        for row in range(glyph.height):
            dest = (y + row) * TEXELS + x
            begin = row * glyph.width
            canvas[dest:dest + glyph.width] = bytes(pens[bool(value)] for value in glyph.pixels[begin:begin + glyph.width])

    for sheet, raster in zip(old.sheets, rasters, strict=True):
        length, at = size_index(plain, sheet.start + 0x44)
        changed[at:at + length] = bytes(low | (high << 4) for low, high in zip(raster[::2], raster[1::2], strict=True))
    packed = pack_lin(payload, changed)
    loaded = verify_lin(payload, packed, changed)
    final = CapacityFont(loaded)
    if (final.codes != old.codes or final.high_pages != old.high_pages or final.footer != old.footer or
            final.records[:STOCK_COUNT] != old.records[:STOCK_COUNT]):
        raise ValueError('Existing font slots or texture descriptor changed')
    pixels = [sheet.indices() for sheet in final.sheets]
    for page, sheet in enumerate(final.sheets):
        if ((sheet.start, sheet.end, sheet.header, sheet.footer, sheet.palette) !=
                (old.sheets[page].start, old.sheets[page].end, old.sheets[page].header,
                 old.sheets[page].footer, old.sheets[page].palette) or pixels[page] != rasters[page]):
            raise ValueError('Texture metadata or index pixels changed during the round trip')
        for y, bits in enumerate(protected[page]):
            while bits:
                low = bits & -bits
                pos = y * TEXELS + low.bit_length() - 1
                if pixels[page][pos] != original[page][pos]:
                    raise ValueError('An original glyph or its sampling margin changed')
                bits ^= low

    for glyph in glyphs:
        index = final.lookup(glyph.code)
        page, x, y = layout[glyph.code]
        readback = GLYPH.unpack(final.records[index])
        if (readback[:6] != (glyph.code, glyph.width - 1, glyph.height - 1, glyph.left, NATIVE - glyph.top, 12) or
                tuple(round((uv - page) * TEXELS) for uv in readback[6:]) != (x, y, x + glyph.width, y + glyph.height)):
            raise ValueError(f'UV, baseline or advance differs for U+{glyph.code:04X}')
        alpha = final.sheets[page].alpha
        visible = crop(pixels[page], TEXELS, (x, y, x + glyph.width, y + glyph.height))
        if bytes(255 if alpha[value] else 0 for value in visible) != glyph.pixels:
            raise ValueError(f'Cropped mask differs for U+{glyph.code:04X}')

    restored = bytearray(loaded)
    restored[old.start:old.end] = plain[old.start:old.end]
    for sheet in old.sheets:
        count, at = size_index(plain, sheet.start + 0x44)
        restored[at:at + count] = plain[at:at + count]
    if restored != plain:
        raise ValueError('A change was made outside the font records or atlas pixels')
    probe = PROBES[expected['name']]
    if probe.encode('utf-16-le') not in plain:
        raise ValueError(f'The known translated probe is missing: {probe}')
    return packed, dict(name=expected['name'], glyphs=len(glyphs), original_glyphs=STOCK_COUNT,
                        test_phrase=probe, glyphs_by_page=[sum(p == page for p, *_ in layout.values())
                                                          for page in range(3)],
                        reused_old_block_slots=sum(x < DIMENSIONS[0] and y < DIMENSIONS[1] for _, x, y in layout.values()),
                        sha256=sha(packed))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('baseline', type=Path)
    parser.add_argument('baseline_receipt', type=Path)
    parser.add_argument('font', type=Path)
    parser.add_argument('iso', type=Path)
    parser.add_argument('report', type=Path)
    args = parser.parse_args()
    pending = args.iso.with_suffix('.iso.incomplete')
    if any(path.exists() for path in (args.iso, pending, args.report)):
        raise ValueError('Use fresh test output paths')
    receipt = json.loads(args.baseline_receipt.read_text(encoding='utf-8'))
    if (receipt['status'] != 'ONE_ISO_VERIFIED_OFFLINE' or receipt['image'] != args.baseline.name or
            args.baseline.stat().st_size != ISO_LENGTH):
        raise ValueError('Expected the verified v005 baseline')
    rows = {row['name']: row for row in receipt['lins']}
    changes, members = {}, []
    with args.baseline.open('rb') as source_file:
        if hashlib.file_digest(source_file, 'sha256').hexdigest() != receipt['sha256']:
            raise ValueError('The v005 baseline differs from its recorded checksum')
        source = View(source_file, 0, ISO_LENGTH)
        umd = View(source_file, UMD_LBA * SECTOR, UMD_LENGTH)
        catalog = read_catalog(umd.read, umd.size)
        for entry in catalog.lins:
            if entry.name in PROBES:
                changes[entry.name], member = make_member(umd.read(entry.offset, entry.size), rows[entry.name], args.font)
                members.append(member)
        if len(catalog.entries) != 681 or changes.keys() != PROBES.keys():
            raise ValueError('The two verified test packages were not found')
        plan = catalog_plan(umd, catalog, changes)
        with pending.open('xb') as target:
            write_sequential(source, target, catalog, plan, changes, {})
        with pending.open('rb') as target:
            digest = verify_image(source, View(target, 0, ISO_LENGTH), catalog, plan, changes, {})
        pending.rename(args.iso)
    report = dict(status='TRIMMED_NATIVE_FONT_PROBE_OFFLINE_VERIFIED', image=args.iso.name, sha256=digest,
                  baseline=args.baseline.name, baseline_sha256=receipt['sha256'], font=args.font.name,
                  native_raster_px=NATIVE, advance_px=12, stock_sampling_guard_px=STOCK_GUARD,
                  sheet_dimensions=DIMS, sheet_count=3, lin_members=members, umd_members=len(catalog.entries),
                  additional_image_aliases={key: val for key, val in plan[2].items()
                                            if key not in receipt['byte_identical_image_aliases']}, emulator_run=False)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
