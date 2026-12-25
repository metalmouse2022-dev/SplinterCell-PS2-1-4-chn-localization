"""Build the North American game's seven Engine.u bitmap fonts in their original slots."""
import os
import hashlib
import struct
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parents[1]
FONT = Path(os.environ.get('SC_FONT_FUSION12', ROOT.parent / 'external_assets/fonts/Fusion-Pixel_12px_等宽_简体.ttf'))
COMMON_SHA = '5ee0e568a5d544e191de3556dc67b099afd833882170adf50b1c3420810f1188'
# UFont glyph array, end of UTexture's top mip, index of white in its UPalette.
FONTS = {
    'ETextFont': (0x6b5f9, 0x841e9, 254),
    'ETitleFont': (0x6c608, 0x9422e, 254),
    'ETitleBoldFont': (0x6d617, 0xa4273, 254),
    'EHUDFont': (0x6e626, 0xac2b8, 254),
    'EPALTextFont': (0x6f635, 0xb42fd, 1),
    'EMissionFont': (0x70644, 0xc4342, 254),
    'SmallFont': (0x71653, 0xcc387, 1),
}


def masks_for(mapping):
    chars = set(''.join(mapping))
    font = ImageFont.truetype(str(FONT), 12)
    missing = Image.new('1', (12, 16))
    ImageDraw.Draw(missing).text((0, 0), chr(0x10ffff), fill=1, font=font)
    masks = {}
    for char in chars:
        image = Image.new('1', (12, 16))
        ImageDraw.Draw(image).text((0, 0), char, fill=1, font=font)
        bounds = image.getbbox()
        if bounds is None or image.tobytes() == missing.tobytes():
            raise ValueError('Empty or missing Fusion Pixel glyph ' + char)
        masks[char] = image
    return masks


def token_glyph(token, height, ink, masks):
    cell = Image.new('1', (12 * len(token), 16))
    for pos, char in enumerate(token):
        cell.paste(masks[char], (pos * 12, 0))
    top, bottom = cell.getbbox()[1::2]
    if bottom - top > height:
        raise ValueError(f'{token!r} exceeds the {height}px line height')
    # All characters in a run use the same baseline, including punctuation.
    y = min(max((height - 12) // 2 - 1, -top), height - bottom)
    result = Image.new('1', (cell.width, height))
    result.paste(cell, (0, y))
    right, bottom = result.getbbox()[2:]
    # The original glyph entry doubles as the advance. Keep one pixel after
    # its last stroke even if the raster reaches the last column in the cell.
    result = result.crop((0, 0, min(cell.width, right+1), bottom))
    data = bytes(ink if v else 0 for v in result.getdata())
    return tuple(data[p:p + result.width] for p in range(0, len(data), result.width))


def glyph_rows(pixels, rect):
    x, y, width, height = rect
    return tuple(bytes(pixels[(y+k)*256+x:(y+k)*256+x+width]) for k in range(height))


def fit_glyphs(glyphs, height):
    # Sort by height first, then put each glyph in the fullest shelf it can fit.
    # Equal bitmaps can share UVs. Keep a one-texel clear gutter for filtering.
    rects = {}
    pixels = bytearray(256 * height)
    shelves = []
    bottom = 1
    for rows in sorted(set(glyphs), key=lambda r: (-len(r), -len(r[0]) if r else 0, r)):
        if not rows or not rows[0]:
            rects[rows] = (0, 0, 0, 0)
            continue
        width, h = len(rows[0]), len(rows)
        choices = [s for s in shelves if s[1] >= h and s[2] + width + 1 <= 256]
        if choices:
            shelf = max(choices, key=lambda s: (s[2], -s[1]))
        else:
            if bottom+h+1 > height or width+2 > 256:
                return fit_with_shared_whitespace(glyphs, height)
            shelf = [bottom, h, 1]
            shelves.append(shelf)
            bottom += h+1
        y, _, x = shelf
        shelf[2] += width+1
        for row, data in enumerate(rows):
            p = (y+row)*256+x
            pixels[p:p+width] = data
        rects[rows] = (x, y, width, h)
    return pixels, [rects[rows] for rows in glyphs]


def fit_with_shared_whitespace(glyphs, height):
    # A second layout for a crowded page. Two glyphs may share blank texels,
    # including their one-pixel filtering borders. Neither may paint over a
    # texel in the other's rectangle. Row bitmasks bound the search.
    rects = {(): (0, 0, 0, 0)}
    pixels = bytearray(256*height)
    used = [0]*height
    ink = [0]*height
    for rows in sorted(set(glyphs), key=lambda r: (-len(r), -len(r[0]) if r else 0, r)):
        if not rows or not rows[0]:
            rects[rows] = (0, 0, 0, 0)
            continue
        width, h = len(rows[0]), len(rows)
        bands = [(dy, sum(1 << i for i, v in enumerate(row) if v))
                 for dy, row in enumerate(rows) if any(row)]
        found = False
        for y in range(1, height-h):
            occupied = 0
            for line in ink[y-1:y+h+1]:
                occupied |= line
            x = 1
            while x+width < 256:
                span = ((1 << (width+2))-1) << (x-1)
                blocked = occupied & span
                if blocked:
                    x = blocked.bit_length()+1
                    continue
                if all(not (bits << x & used[y+dy]) for dy, bits in bands):
                    found = True
                    break
                x += 1
            if found:
                break
        if not found:
            raise ValueError(f'Glyphs exceed the original 256x{height} page')
        rects[rows] = (x,y,width,h)
        for dy in range(-1,h+1):
            used[y+dy] |= span
        for dy,bits in bands:
            ink[y+dy] |= bits << x
            p = (y+dy)*256+x
            pixels[p:p+width] = rows[dy]
    return pixels, [rects[rows] for rows in glyphs]


def patch_common_fonts(stock, mapping, fallback_packer=None):
    """Return an equal-size decoded COMMON.LIN. mapping is {Chinese token: int byte}."""
    if hashlib.sha256(stock).hexdigest() != COMMON_SHA:
        raise ValueError('Expected the original SLUS_206.52 decompressed COMMON.LIN')
    if (len(set(mapping.values())) != len(mapping) or
            any(not token or not 0x80 <= code <= 255 for token, code in mapping.items())):
        raise ValueError('Expected unique high-byte slots and nonempty tokens')
    masks = masks_for(mapping)
    result = bytearray(stock)
    for name, (table, end, ink) in FONTS.items():
        width, height = struct.unpack_from('<II', stock, end)
        if width != 256 or height not in (128, 256):
            raise ValueError(f'{name} texture mismatch')
        start = end-width*height
        rects = list(struct.iter_unpack('<4I', stock[table:table+4096]))
        saved = [glyph_rows(stock[start:end], r) for r in rects]
        for token, code in mapping.items():
            saved[code] = token_glyph(token, rects[65][3], ink, masks)
        try:
            pixels, out = fit_glyphs(saved, height)
        except ValueError as e:
            if fallback_packer is None:
                raise ValueError(f'{name}: {e}') from e
            pixels, out = fallback_packer(saved, height)
        result[start:end] = pixels
        for code, rect in enumerate(out):
            struct.pack_into('<4I', result, table+16*code, *rect)
        actual_pixels = memoryview(result)[start:end]
        for code, expected in enumerate(saved):
            rect = struct.unpack_from('<4I', result, table+16*code)
            if glyph_rows(actual_pixels, rect) != expected:
                raise ValueError(f'{name} slot {code:02x} bitmap readback mismatch')
    return bytes(result)
