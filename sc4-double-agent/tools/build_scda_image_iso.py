import argparse
import hashlib
import io
import json
import re
import struct
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy.spatial import cKDTree

from build_scda_playtest_iso import CHUNK, ISO_LENGTH, UMD_LBA, UMD_LENGTH, View
from build_scda_full_text_iso import MENU, stock_file_extent
from inspect_scda_resources import SECTOR
from repack_scda_off_lins import ENTRY, lin_sections, read_catalog
from scan_scda_english import sha
from scda_logo_art import BOOT_LOGO, GREEN, LOADER_LOGO, RED, ROOT_LOGO, boot_logo, edit_background_logo, loader_logo, loading_strip, shrink_logo_lin


ENGLISH = 'DataPSX2\\Screens\\int\\'
WIDTH, HEIGHT = 640, 448
HEADER = b'\0\1\1\0\0\0\1\x18\0\0\0\0\x80\2\xc0\1\x08\x08'
PIXEL_AT = 18 + 256 * 3
PIXEL_END = PIXEL_AT + WIDTH * HEIGHT
TGA_SIZE = PIXEL_END + 26
PAGE = re.compile(r'(\w+_loading)\d\.tga', re.IGNORECASE)
TITLE_RECT = (332, 55, 576, 102)
LOADING_RECT = (500, 102, 574, 120)
BODY_RECT = (331, 126, 576, 257)
TIP_TITLE_RECT = (336, 284, 373, 299)
TIP_RECT = (331, 301, 577, 400)
LOGO_REGIONS = {
    'menu_loading.tga': ((24, 264, 309, 390), GREEN),
    'splintercelllogo.tga': ((24, 264, 309, 390), GREEN),
    'x02_prison_a_loading.tga': ((23, 279, 278, 389), RED),
    'x02_coop_pris_b_loading.tga': ((23, 279, 278, 389), RED),
}


def read_tga(payload):
    if len(payload) != TGA_SIZE or payload[:18] != HEADER:
        raise ValueError('Unexpected PS2 loading image format')
    palette = np.frombuffer(payload, dtype=np.uint8, count=768, offset=18).reshape(256, 3)[:, ::-1].copy()
    pixels = np.frombuffer(payload, dtype=np.uint8, count=WIDTH * HEIGHT, offset=PIXEL_AT)
    return palette, pixels.reshape(HEIGHT, WIDTH)[::-1].copy()


def text_mask(rgb, bright, bounds, shadow):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (7, 5))
    mode = cv2.MORPH_TOPHAT if bright else cv2.MORPH_BLACKHAT
    detail = cv2.morphologyEx(gray, mode, kernel)
    x0, y0, x1, y1 = bounds
    level = 13 if shadow else 17 if bright else 15
    seed = np.zeros_like(gray)
    seed[y0:y1, x0:x1] = detail[y0:y1, x0:x1] >= level
    expand = 9 if shadow else 3
    mask = cv2.dilate(seed, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (expand, expand)))
    removed = cv2.inpaint(rgb, mask, 4 if shadow else 2, cv2.INPAINT_TELEA)
    return removed, mask != 0


def wrap_text(text, font, max_width):
    pieces = re.findall(r'[A-Za-z0-9]+(?:[.+%®-][A-Za-z0-9]+)*|.', text)
    rows, line = [], ''
    trailing = '、，。！；：？！）》」』’”·／'
    for piece in pieces:
        if line and font.getlength(line + piece) > max_width and piece not in trailing:
            rows.append(line.rstrip())
            line = ''
        line += piece if line else piece.lstrip()
    if line:
        rows.append(line.rstrip())
    return rows


@lru_cache(maxsize=48)
def load_font(path, size):
    return ImageFont.truetype(str(path), size)


def lettering(text, w, h, fonts, style, position, size):
    slanted = style in ('title', 'label', 'load')
    ink = (32, 33, 32) if style in ('title', 'brief', 'paper_load') else (170, 184, 166)
    if style in ('label', 'load'):
        ink = (168, 180, 160)
    if style == 'tip_title':
        ink = (172, 176, 168)
    line_padding = 2 if size <= 15 else 3
    path = fonts[0] if style in ('brief', 'dialog', 'outlined_dialog') else fonts[1]
    while size >= 10:
        face = load_font(path, size)
        horizontal_padding = 4 if slanted else 1
        width_limit = w - horizontal_padding - 1
        wrapped = [line for paragraph in text.split('\n') for line in wrap_text(paragraph, face, width_limit)]
        bounds = [face.getbbox(line) for line in wrapped]
        total_h = size * (len(wrapped) - 1) + line_padding * (len(wrapped) - 1) + max(
            bottom - top for _, top, _, bottom in bounds)
        if total_h <= h - 2 and all(box[2] - box[0] <= width_limit for box in bounds):
            break
        size -= 1
    else:
        raise ValueError(f'Text does not fit its original label: {text!r} in {w}x{h}')

    mask = Image.new('L', (w, h))
    draw = ImageDraw.Draw(mask)
    top_y = 1 if position in ('left_top', 'right_top') else (h - total_h) // 2
    y_offsets = [y1 for _, y1, _, _ in bounds]
    common_top = min(y_offsets)
    for i, (line, box) in enumerate(zip(wrapped, bounds, strict=True)):
        left, _, right, _ = box
        line_w = right - left
        if position in ('right', 'right_top'):
            x = w - line_w - horizontal_padding - 1
        elif position == 'center':
            x = (w - line_w - horizontal_padding) // 2
        else:
            x = 2
        draw.text((x - left, top_y - common_top + i * (size + line_padding)), line, font=face, fill=255)

    if slanted:
        mask = mask.transform(mask.size, Image.Transform.AFFINE, (1, .17, -.17 * min(h, size + 5), 0, 1, 0),
                              Image.Resampling.BILINEAR)
    return np.asarray(mask), ink


def replace_rect(palette, indices, matcher, rect, text, fonts, style, position, size):
    x0, y0, x1, y1 = rect
    if not 0 <= x0 < x1 <= WIDTH or not 0 <= y0 < y1 <= HEIGHT:
        raise ValueError(f'Invalid text rectangle: {rect}')
    slot = indices[y0:y1, x0:x1]
    pad = 7
    left, top = max(x0 - pad, 0), max(y0 - pad, 0)
    rgb = palette[indices[top:y1 + pad, left:x1 + pad]]
    light = style in ('tip_title', 'dialog', 'outlined_dialog', 'load', 'label')
    local = (x0 - left, y0 - top, x1 - left, y1 - top)
    cleaned, erased = text_mask(rgb, light, local, style in ('label', 'outlined_dialog'))
    subarea = np.s_[local[1]:local[3], local[0]:local[2]]
    cleaned, erased = cleaned[subarea], erased[subarea]
    coverage, ink = lettering(text, x1 - x0, y1 - y0, fonts, style, position, size)
    alpha = coverage.astype(np.float32) / 255
    changed = erased | (coverage > 0)
    if style == 'label':
        shade = cv2.dilate(coverage, np.ones((3, 3), np.uint8)).astype(np.float32) / 510
        cleaned = cleaned * (1 - shade[:, :, None])
        changed |= shade > 0
    blend = cleaned * (1 - alpha[:, :, None]) + np.asarray(ink) * alpha[:, :, None]
    _, color = matcher.query(blend[changed])
    slot[changed] = color.astype(np.uint8)


def image_edits(name, table):
    if match := PAGE.fullmatch(name):
        heading, briefing = table['briefings'][match[1]]
        tip = table['tips'][table['tip_by_image'][name]]
        return [
            (TITLE_RECT, heading, 'title', 'left_top', 15),
            (LOADING_RECT, '载入中…', 'paper_load', 'right', 13),
            (BODY_RECT, briefing, 'brief', 'left_top', 15),
            (TIP_TITLE_RECT, '提示', 'tip_title', 'left', 12),
            (TIP_RECT, tip, 'brief', 'left_top', 14),
        ]
    group = 'controller.tga' if name == 'controller1.tga' else name
    return table['special'][group]


def localize(payload, edits, fonts, logo=None):
    palette, indices = read_tga(payload)
    initial = indices.copy()
    allowed = np.zeros(indices.shape, dtype=bool)
    matcher = cKDTree(palette)
    for rect, text, style, position, size in edits:
        x0, y0, x1, y1 = rect
        allowed[y0:y1, x0:x1] = True
        replace_rect(palette, indices, matcher, rect, text, fonts, style, position, size)
    if logo:
        rect, accent, logo_fonts = logo
        x0, y0, x1, y1 = rect
        allowed[y0:y1, x0:x1] = True
        colors, mask = edit_background_logo(palette[indices], rect, logo_fonts, accent, (207, 211, 202))
        region = indices[y0:y1, x0:x1]
        region[mask] = matcher.query(colors[mask])[1].astype(np.uint8)
    if np.any((indices != initial) & ~allowed) or np.array_equal(indices, initial):
        raise ValueError('The changed texture does not match its edit regions')
    result = payload[:PIXEL_AT] + indices[::-1].tobytes() + payload[PIXEL_END:]
    if len(result) != len(payload):
        raise ValueError('The asset exceeded its exact original slot')
    with Image.open(io.BytesIO(result)) as check:
        if not np.array_equal(np.asarray(check.convert('RGB')), palette[indices]):
            raise ValueError('Independent TGA readback differs from the edited pixels')
    return result


def copy_ranges(source, target, replacements):
    for start, final in sorted(replacements.items()) + [(ISO_LENGTH, b'')]:
        if target.tell() > start:
            raise ValueError('Overlapping ISO image edits')
        while target.tell() < start:
            offset = target.tell()
            target.write(source.read(offset, min(CHUNK, start - offset)))
        target.write(final)


def readback(source, target, replacements):
    digest = hashlib.sha256()
    beginning = 0
    for start, data in sorted(replacements.items()) + [(ISO_LENGTH, b'')]:
        for offset in range(beginning, start, CHUNK):
            length = min(CHUNK, start - offset)
            same = target.read(offset, length)
            if same != source.read(offset, length):
                raise ValueError(f'Bytes outside edited TGA slots differ at 0x{offset:X}')
            digest.update(same)
        if target.read(start, len(data)) != data:
            raise ValueError(f'On-disc TGA differs at 0x{start:X}')
        digest.update(data)
        beginning = start + len(data)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('baseline', type=Path)
    parser.add_argument('baseline_receipt', type=Path)
    parser.add_argument('translations', type=Path)
    parser.add_argument('regular', type=Path)
    parser.add_argument('bold', type=Path)
    parser.add_argument('output', type=Path, nargs='?')
    parser.add_argument('--report', type=Path)
    parser.add_argument('--preview', type=Path)
    parser.add_argument('--logo-font', type=Path, required=True)
    args = parser.parse_args()
    fonts = (args.regular, args.bold)
    logo_fonts = (args.logo_font, args.bold)
    table = json.loads(args.translations.read_text(encoding='utf-8'))
    receipt = json.loads(args.baseline_receipt.read_text(encoding='utf-8'))
    if args.baseline.name != receipt['image'] or args.baseline.stat().st_size != ISO_LENGTH:
        raise ValueError('Expected the v007 test baseline')
    replacements, changed, preview = {}, [], {}
    with args.baseline.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != receipt['sha256']:
            raise ValueError('The v007 baseline differs from its readback receipt')
        source = View(stream, 0, ISO_LENGTH)
        start = UMD_LBA * SECTOR
        umd = View(stream, start, UMD_LENGTH)
        catalog = read_catalog(umd.read, umd.size)
        targets = [item for item in catalog.entries if item.name.startswith(ENGLISH) and item.name.lower().endswith('.tga')]
        if len(targets) != 201 or len(catalog.entries) != 681:
            raise ValueError('Unexpected artwork catalog')
        menus = [(pos, member) for pos, member in enumerate(catalog.entries) if member.name == MENU]
        (index, menu), = menus
        menu_base = umd.read(menu.offset, menu.size)
        known = {item['name']: item['sha256'] for item in receipt['lin_members']}
        if sha(menu_base) != known[MENU]:
            raise ValueError('v007 menu LIN does not match the receipt')
        menu_new, menu_art, packed_before, packed_after = shrink_logo_lin(menu_base, logo_fonts)
        replacements[start + menu.offset] = menu_new
        folder = bytearray(catalog.data)
        ENTRY.pack_into(folder, menu.directory_at, menu.offset, len(menu_new), menu.flags)
        if packed_before != packed_after:
            replacements[start + catalog.offset] = bytes(folder)
        logo_files = [dict(name=MENU, absolute_offset=start + menu.offset, bytes_before=packed_before,
                           bytes_after=packed_after, source_texture_bytes=32768, sha_after=sha(menu_new))]
        logo_previews = [(MENU, menu_art)]
        for path, convert in ((ROOT_LOGO, loading_strip), (BOOT_LOGO, boot_logo), (LOADER_LOGO, loader_logo)):
            absolute, size = stock_file_extent(stream, path)
            old = source.read(absolute, size)
            new, art = convert(old, logo_fonts)
            if len(new) != len(old) or new == old:
                raise ValueError(f'Failed exact size replacement for {path}')
            replacements[absolute] = new
            logo_files.append(dict(name=path, absolute_offset=absolute, bytes_before=size, bytes_after=len(new),
                                   sha_after=sha(new)))
            logo_previews.append((path, art))
        for entry in targets:
            name = entry.name[len(ENGLISH):].lower()
            old = umd.read(entry.offset, entry.size)
            edits = image_edits(name, table)
            logo = (*LOGO_REGIONS[name], logo_fonts) if name in LOGO_REGIONS else None
            new = localize(old, edits, fonts, logo)
            offset = start + entry.offset
            peers = [item for item in catalog.entries if item != entry and item.offset < entry.offset + entry.size
                     and item.offset + item.size > entry.offset]
            if any(not peer.name.startswith(ENGLISH) or (peer.offset, peer.size) != (entry.offset, entry.size) for peer in peers):
                raise ValueError(f'Edited TGA overlaps another member: {entry.name}')
            if replacements.setdefault(offset, new) != new:
                raise ValueError(f'Aliased TGA entries have differing localized payloads: {entry.name}')
            changed.append(dict(name=entry.name, absolute_offset=offset, bytes_before=len(old), bytes_after=len(new),
                                sha_before=sha(old), sha_after=sha(new),
                                regions=[edit[0] for edit in edits] + ([logo[0]] if logo else [])))
            if args.preview and name in table.get('preview', []):
                preview[name] = Image.open(io.BytesIO(new)).convert('RGB')
        if args.preview:
            sheet = Image.new('RGB', (1280, ((len(preview) + 1) // 2) * HEIGHT))
            for position, thumb in enumerate(preview.values()):
                sheet.paste(thumb, ((position % 2) * WIDTH, (position // 2) * HEIGHT))
            sheet.save(args.preview, quality=92)
            sheet = Image.new('RGB', (1024, 660), (24, 26, 26))
            draw = ImageDraw.Draw(sheet)
            for i, (name, art) in enumerate(logo_previews):
                point = ((i % 3) * 338, 344 if i == 3 else 0)
                thumb = art.copy()
                thumb.thumbnail((330, 315), Image.Resampling.LANCZOS)
                alpha = thumb.getchannel('A') if thumb.mode == 'RGBA' else None
                sheet.paste(thumb.convert('RGB'), point, alpha)
                draw.text((point[0] + 5, point[1] + thumb.height + 5), name, fill=(223, 226, 223))
            sheet.save(args.preview.with_name('v008-logo-preview.jpg'), quality=94)
        report = dict(status='ARTWORK_SLOTS_PREFLIGHT_PASSED', baseline=args.baseline.name, baseline_sha256=receipt['sha256'],
                      images=len(changed), logo_resources=logo_files, logo_signature='metalmouse汉化',
                      physical_slots=len(replacements), image_created=False, entries=changed)
        if args.output:
            pending = args.output.with_suffix('.iso.incomplete')
            if args.output.exists() or pending.exists() or not args.report or args.report.exists():
                raise ValueError('Expected fresh ISO and readback paths')
            with pending.open('xb') as target:
                copy_ranges(source, target, replacements)
            with pending.open('rb') as target:
                digest = readback(source, View(target, 0, ISO_LENGTH), replacements)
                final_umd = View(target, start, UMD_LENGTH)
                final = read_catalog(final_umd.read, final_umd.size)
                after = final.entries[index]
                if ((after.name, after.offset, after.size, after.flags) != (MENU, menu.offset, len(menu_new), menu.flags) or
                        final.entries[:index] + final.entries[index + 1:] != catalog.entries[:index] + catalog.entries[index + 1:]):
                    raise ValueError('A UMD member changed physical position or an unrelated extent changed')
                lin_sections(final_umd.read, after)
            pending.rename(args.output)
            report.update(status='ARTWORK_ISO_VERIFIED_OFFLINE', image=args.output.name, sha256=digest,
                          image_created=True, emulator_run=False)
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: value for key, value in report.items() if key != 'entries'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
