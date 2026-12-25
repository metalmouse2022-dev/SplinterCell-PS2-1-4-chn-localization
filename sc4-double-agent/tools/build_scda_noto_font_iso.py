import argparse
import hashlib
import json
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from build_scda_font_capacity import CapacityFont, crop, size_index, verify_lin
from build_scda_full_text_iso import LIN_LIMIT, catalog_plan, stock_file_extent, verify_image, write_sequential
from build_scda_glyph_probe import GLYPH, pack_lin
from build_scda_playtest_iso import ICELAND, ISO_LENGTH, MENU, SECTOR, UMD_LBA, UMD_LENGTH, View, decode
from build_scda_trimmed_font_probe import (
    DIMS, NATIVE, STOCK_COUNT, TEXELS, Glyph, glyph_record, place_glyphs, stock_pixels,
)
from repack_scda_off_lins import read_catalog
from scan_scda_english import sha
from scda_startup_text import INK, TABLE, TABLE_SIZE, decode_atlas, encode_atlas


EDGE_THRESHOLD = 104
STARTUP_FONT = 'LOADER/INITIAL.LBF'
STARTUP_ELF = 'SLUS_213.56'
SUBTITLE = (
    '兰伯特：不用。箱里未必有我们要的',
    '东西。留给回收小组，你们继续往里',
    '走。',
)


def rasterize(font, codes):
    glyphs = {}
    missing_mask = bytes(font.getmask('\u0378', mode='L'))
    for code in sorted(codes):
        char = chr(code)
        if bytes(font.getmask(char, mode='L')) == missing_mask:
            raise ValueError(f'Noto Sans SC is missing U+{code:04X}')
        cell = Image.new('L', (18, 19))
        ImageDraw.Draw(cell).text((3, 13), char, font=font, anchor='ls', fill=255)
        core = cell.point(lambda value: value if value >= EDGE_THRESHOLD else 0)
        left, top, right, bottom = core.getbbox() or cell.getbbox()
        width = max(2, right - left)
        height = max(2, bottom - top)
        if max(width, height) > NATIVE:
            raise ValueError(f'Native U+{code:04X} exceeds the 12px cell')
        pixels = cell.crop((left, top, left + width, top + height)).tobytes()
        # Fit the ink into the existing square through bearing adjustments.
        x = max(0, min(left - 3, NATIVE - width))
        y = max(0, min(top - 2, NATIVE - height))
        glyphs[code] = Glyph(code, x, y, width, height, pixels)
    return glyphs


def alpha_indices(palette):
    maximum = max(palette)
    return bytes(min(range(len(palette)), key=lambda index: abs(palette[index] * 255 - value * maximum))
                 for value in range(256))


def replace_body_font(payload, expected_hash, glyphs):
    if len(payload) > LIN_LIMIT or sha(payload) != expected_hash:
        raise ValueError('The v008 LIN differs from its recorded checksum')
    plain = decode(payload)
    old = CapacityFont(plain)
    if (old.codes[:STOCK_COUNT] != list(range(32, 256)) or old.page_count != 3 or
            any(sheet.dims != DIMS or sheet.mode != 0 for sheet in old.sheets)):
        raise ValueError('Unexpected v008 font layout')
    new_glyphs = [glyphs[code] for code in old.codes[STOCK_COUNT:]]
    protected = stock_pixels(old)
    original = [sheet.indices() for sheet in old.sheets]
    raster = [bytearray([sheet.alpha.index(0)]) * (TEXELS * TEXELS) for sheet in old.sheets]
    pens = [alpha_indices(sheet.alpha) for sheet in old.sheets]
    placements = place_glyphs(new_glyphs, protected)
    for page, rows in enumerate(protected):
        for y, bits in enumerate(rows):
            while bits:
                low = bits & -bits
                offset = y * TEXELS + low.bit_length() - 1
                raster[page][offset] = original[page][offset]
                bits ^= low

    changed = bytearray(plain)
    for index, glyph in enumerate(new_glyphs, STOCK_COUNT):
        if GLYPH.unpack(old.records[index])[5] != NATIVE:
            raise ValueError(f'Unexpected advance for U+{glyph.code:04X}')
        page, x, y = placements[glyph.code]
        record_at = old.start + 0x5A + index * GLYPH.size
        changed[record_at:record_at + GLYPH.size] = glyph_record(glyph, (page, x, y), NATIVE)
        indices = glyph.pixels.translate(pens[page])
        for row in range(glyph.height):
            offset = (y + row) * TEXELS + x
            start = row * glyph.width
            raster[page][offset:offset + glyph.width] = indices[start:start + glyph.width]

    texture_spans = [size_index(plain, sheet.start + 0x44) for sheet in old.sheets]
    for (length, at), indices in zip(texture_spans, raster, strict=True):
        changed[at:at + length] = bytes(lo | hi << 4 for lo, hi in zip(indices[::2], indices[1::2], strict=True))
    packed = pack_lin(payload, changed)
    loaded = verify_lin(payload, packed, changed)
    final = CapacityFont(loaded)
    if (final.codes != old.codes or final.high_pages != old.high_pages or final.footer != old.footer or
            final.records[:STOCK_COUNT] != old.records[:STOCK_COUNT]):
        raise ValueError('Font lookup, original glyph records or page layout changed')
    for previous, sheet in zip(old.sheets, final.sheets, strict=True):
        if (previous.header, previous.footer, previous.palette) != (sheet.header, sheet.footer, sheet.palette):
            raise ValueError('Texture descriptor or palette changed')
    final_indices = [sheet.indices() for sheet in final.sheets]
    for glyph in new_glyphs:
        record = GLYPH.unpack(final.records[final.lookup(glyph.code)])
        page, x, y = placements[glyph.code]
        rect = (x, y, x + glyph.width, y + glyph.height)
        wanted = (glyph.code, glyph.width - 1, glyph.height - 1, glyph.left, NATIVE - glyph.top, NATIVE)
        if (record[:6] != wanted or tuple(round((uv - page) * TEXELS) for uv in record[6:]) != rect or
                crop(final_indices[page], TEXELS, rect) != glyph.pixels.translate(pens[page])):
            raise ValueError(f'UV, metrics or texture indices differ for U+{glyph.code:04X}')

    first_new = old.start + 0x5A + STOCK_COUNT * GLYPH.size
    after_new = first_new + len(new_glyphs) * GLYPH.size
    loaded[first_new:after_new] = plain[first_new:after_new]
    for length, at in texture_spans:
        loaded[at:at + length] = plain[at:at + length]
    if loaded != plain:
        raise ValueError('A change was made outside the new glyph records and atlas pixels')
    return packed, old, final


def read_jsonl(path):
    with path.open(encoding='utf-8') as stream:
        for line in stream:
            yield json.loads(line)


def startup_map(executable, ledger):
    translations = {row['source']: row['translation'] for row in read_jsonl(ledger / '译文库.jsonl')}
    sources = ledger / 'scan_v001' / 'occurrences.jsonl'
    slots = {}
    for row in read_jsonl(sources):
        if row['encoding'] != 'windows-1252':
            continue
        start, size = row['offset'], row['original_bytes']
        target = translations[row['source']] or row['source']
        encoded = executable[start:start + size].split(b'\0')[0]
        for char, slot in zip(target, encoded, strict=True):
            code = ord(char)
            if code <= 255:
                if code != slot:
                    raise ValueError('Startup text does not match the installed launcher')
            elif slots.setdefault(slot, code) != code:
                raise ValueError('The launcher assigns a startup slot to multiple characters')
    if len(slots) != 114 or len(set(slots.values())) != 114 or min(slots) < 128:
        raise ValueError('Unexpected v008 starter-font codebook')
    return slots


def replace_startup(payload, executable, slots, glyphs):
    table = executable[TABLE:TABLE + TABLE_SIZE]
    original, rows = decode_atlas(payload, table)
    if not slots.keys() <= original.keys():
        raise ValueError('The original startup sheet is missing a Chinese slot')
    current = original.copy()
    for slot, code in slots.items():
        glyph = glyphs[code]
        old = original[slot]
        if (len(old), len(old[0])) != (13, 12):
            raise ValueError('Unexpected startup glyph dimensions')
        bitmap = [[0] * 12 for _ in range(13)]
        threshold = min(EDGE_THRESHOLD, max(glyph.pixels))
        for row in range(glyph.height):
            start = row * glyph.width
            for col, alpha in enumerate(glyph.pixels[start:start + glyph.width]):
                bitmap[glyph.top + row][glyph.left + col] = INK if alpha >= threshold else 0
        current[slot] = tuple(map(tuple, bitmap))
    updated, new_table, new_rows, _ = encode_atlas(payload, [(slot, current[slot]) for slot in table if slot])
    if (new_table, new_rows) != (table, rows) or len(updated) != len(payload):
        raise ValueError('Startup glyph replacement changed the layout or lookup table')
    return bytes(updated)


def subtitle_mask(font):
    mask = Image.new('L', (204, 47))
    pens = [sheet.alpha for sheet in font.sheets]
    raster = [sheet.indices() for sheet in font.sheets]
    for row, line in enumerate(SUBTITLE):
        for col, char in enumerate(line):
            code, width, height, x, bearing, advance, s0, t0, s1, t1 = GLYPH.unpack(font.records[font.lookup(ord(char))])
            if code != ord(char) or advance != NATIVE:
                raise ValueError(f'Cannot read back the subtitle glyph U+{ord(char):04X}')
            page = int(s0)
            rect = tuple(round((uv - page) * TEXELS) for uv in (s0, t0, s1, t1))
            alpha = bytes(pens[page][index] for index in crop(raster[page], TEXELS, rect))
            glyph = Image.frombytes('L', (width + 1, height + 1), alpha)
            mask.paste(glyph, (4 + col * advance + x, 3 + row * 14 + NATIVE - bearing))
    return mask


def preview(old, final, font_path):
    baseline, noto = subtitle_mask(old), subtitle_mask(final)
    rows = (
        ('A  v008 字模 · 原色近似', baseline, (165, 180, 155), False),
        ('B  v008 字模 · 提亮与 1px 暗边示意', baseline, (226, 239, 215), True),
        ('C  Noto Sans SC Medium 12px · 原色近似', noto, (165, 180, 155), False),
    )
    output = Image.new('RGB', (644, 522), (34, 37, 37))
    draw = ImageDraw.Draw(output)
    label = ImageFont.truetype(str(font_path), 16)
    for index, (title, mask, foreground, outline) in enumerate(rows):
        offset = index * 174
        draw.text((16, 6 + offset), title, font=label, fill=(232, 232, 225))
        frame = Image.new('RGB', mask.size, (64, 73, 70))
        if outline:
            frame.paste((22, 29, 27), (0, 0, *mask.size), mask.filter(ImageFilter.MaxFilter(3)))
        frame.paste(foreground, (0, 0, *mask.size), mask)
        output.paste(frame.resize((612, 141), Image.Resampling.NEAREST), (16, 28 + offset))
    return output


def main():
    parser = argparse.ArgumentParser()
    for name in ('base', 'art_receipt', 'font_receipt', 'font', 'ledger', 'output', 'report', 'preview'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    art = json.loads(args.art_receipt.read_text(encoding='utf-8'))
    native = json.loads(args.font_receipt.read_text(encoding='utf-8'))
    pending = args.output.with_suffix('.iso.incomplete')
    if any(path.exists() for path in (args.output, pending, args.report, args.preview)):
        raise ValueError('Use fresh output paths')
    if (art['image'] != args.base.name or art['baseline_sha256'] != native['sha256'] or
            art['status'] != 'ARTWORK_ISO_VERIFIED_OFFLINE' or args.base.stat().st_size != ISO_LENGTH):
        raise ValueError('Expected the verified v008 image and its v007 font receipt')
    expected = {row['name']: row['sha256'] for row in native['lin_members']}
    expected[MENU] = next(row['sha_after'] for row in art['logo_resources'] if row['name'] == MENU)
    font = ImageFont.truetype(str(args.font), NATIVE)
    if font.getname() != ('Noto Sans SC', 'Medium'):
        raise ValueError(f'Unexpected font face {font.getname()}')
    changes, member_stats = {}, []
    with args.base.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != art['sha256']:
            raise ValueError('The source ISO differs from the v008 receipt')
        source = View(stream, 0, ISO_LENGTH)
        umd = View(stream, UMD_LBA * SECTOR, UMD_LENGTH)
        catalog = read_catalog(umd.read, umd.size)
        members = {entry.name: entry for entry in catalog.lins if entry.name in expected}
        if members.keys() != {MENU, ICELAND} or (len(catalog.entries), len(catalog.lins)) != (681, 39):
            raise ValueError('The v008 catalog is missing a test target')
        exe_offset, exe_size = stock_file_extent(stream, STARTUP_ELF)
        executable = source.read(exe_offset, exe_size)
        slots = startup_map(executable, args.ledger)
        glyph_cache = {}
        for name, member in members.items():
            payload = umd.read(member.offset, member.size)
            codes = set(CapacityFont(decode(payload)).codes[STOCK_COUNT:])
            glyph_cache.update(rasterize(font, codes - glyph_cache.keys()))
            packed, old, final = replace_body_font(payload, expected[name], glyph_cache)
            changes[name] = packed
            member_stats.append(dict(name=name, glyphs=len(codes), bytes_before=len(payload),
                                     bytes_after=len(packed), sha256=sha(packed)))
            if name == ICELAND:
                preview_image = preview(old, final, args.font)
        glyph_cache.update(rasterize(font, slots.values() - glyph_cache.keys()))
        font_offset, font_size = stock_file_extent(stream, STARTUP_FONT)
        startup_sheet = replace_startup(source.read(font_offset, font_size), executable, slots, glyph_cache)
        startup = {font_offset: startup_sheet}
        plan = catalog_plan(umd, catalog, changes)
        with pending.open('xb') as output:
            write_sequential(source, output, catalog, plan, changes, startup)
        with pending.open('rb') as output:
            digest = verify_image(source, View(output, 0, ISO_LENGTH), catalog, plan, changes, startup)
        pending.rename(args.output)
    preview_image.save(args.preview)
    report = dict(status='NOTO12_ISO_VERIFIED_OFFLINE', image=args.output.name, sha256=digest,
                  baseline=args.base.name, baseline_sha256=art['sha256'], font=args.font.name,
                  font_sha256=sha(args.font.read_bytes()), native_px=NATIVE, body_advance_px=NATIVE,
                  atlas_pages=3, startup_atlas=STARTUP_FONT, startup_glyphs=len(slots),
                  lin_members=member_stats, umd_members=len(catalog.entries), umd_lins=len(catalog.lins),
                  relocated_members=sum(entry.offset != plan[1][entry.name][0] for entry in catalog.entries),
                  subtitle_contrast_in_iso=False, emulator_run=False)
    with args.report.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write('\n')
    print(json.dumps(report, ensure_ascii=True))


if __name__ == '__main__':
    main()
