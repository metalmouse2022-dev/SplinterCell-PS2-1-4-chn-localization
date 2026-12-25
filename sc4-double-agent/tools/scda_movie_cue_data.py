"""Build per-film timing tables and reusable two-bit Chinese subtitle glyphs."""
import math
import struct
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from scda_full_movie_renderer import DIRECTORY, RECORD_BYTES, STATE


def line_layout(text, font, limit):
    def fits(line):
        return font.getlength(line) <= limit

    lines = text.strip().splitlines()
    if 1 <= len(lines) <= 2 and all(line and fits(line) for line in lines):
        return lines
    text = ''.join(lines).strip()
    closing = '，。？！：；、）》”’…,.!?:;'
    choices = []
    for n in range(1, len(text)):
        left, right = text[:n].rstrip(), text[n:].lstrip()
        if not left or not right or right[0] in closing or not (fits(left) and fits(right)):
            continue
        inside_word = text[n - 1:n + 1].isascii() and text[n - 1:n + 1].isalnum()
        score = abs(font.getlength(left) - font.getlength(right)) + 200 * inside_word
        if left[-1] in closing:
            score -= limit / 2
        choices.append((score, left, right))
    if not choices:
        raise ValueError(f'Two-line subtitle overflow: {text}')
    return min(choices)[1:]


@lru_cache(None)
def glyph(font, char):
    x0, y0, x1, y1 = font.getbbox(char, anchor='ls')
    if char.isspace():
        return None
    if bytes(font.getmask(char)) == bytes(font.getmask(chr(0x10ffff))):
        raise ValueError(f'Font has no glyph for {char}')
    image = Image.new('L', (x1 - x0 + 2, y1 - y0 + 2))
    ImageDraw.Draw(image).text((1 - x0, 1 - y0), char, font=font, fill=255, anchor='ls')
    ink = image.point(lambda v: 255 if v >= 104 else 0)
    outline = ink.filter(ImageFilter.MaxFilter(3))
    box = outline.getbbox()
    if box is None:
        raise ValueError(f'Empty glyph: {char}')
    pixels = ((np.asarray(outline.crop(box)) > 0).astype(np.uint8)
              + (np.asarray(ink.crop(box)) > 0).astype(np.uint8))
    height, width = pixels.shape
    if width > 32:
        raise ValueError(f'Glyph too wide: {char}')
    padded = np.zeros((height, 32), dtype=np.uint32)
    padded[:, :width] = pixels
    words = (padded.reshape(height, 2, 16) << (2 * np.arange(16, dtype=np.uint32))).sum(axis=2, dtype=np.uint32)
    data = words.astype('<u4').tobytes()
    return x0 - 1 + box[0], y0 - 1 + box[1], pixels, struct.pack('<I', len(data)) + data


def layout(text, font, width, height):
    lines = line_layout(text, font, 544 if width == 640 else width - 36)
    result = []
    for row, line in enumerate(lines):
        left, _, right, _ = font.getbbox(line, anchor='ls')
        origin = (width - (right - left)) // 2 - left
        baseline = height - (30 if width == 640 else 18) - (len(lines) - row - 1) * (30 if width == 640 else 20)
        for i, char in enumerate(line):
            g = glyph(font, char)
            if g is None:
                continue
            dx, dy, pixels, data = g
            x = origin + int(font.getlength(line[:i]) + 0.5) + dx
            y = baseline + dy
            h, w = pixels.shape
            if not (8 <= x and x + w <= width - 8 and 8 <= y and y + h <= height - 8):
                raise ValueError(f'Subtitle outside {width}x{height}: {line}')
            result.append((x, y, data, pixels))
    if not result:
        raise ValueError('Cue contains no printable characters')
    return list(lines), result


def compile_movies(movies, fonts):
    blob = bytearray(8 + RECORD_BYTES * (len(movies) + 1))

    def append(data):
        blob.extend(bytes(-len(blob) % 4))
        ptr = STATE + len(blob)
        blob.extend(data)
        return ptr

    def table(numbers):
        return append(struct.pack(f'<{len(numbers)}I', *numbers))

    dimensions = sorted({(m['width'], m['height']) for m, _ in movies.values()})
    x_table = table([(x // 16) * 1024 + (x % 16) * 4 for x in range(max(w for w, _ in dimensions))])
    y_tables = {(w, h): table([(y // 16) * (w // 16) * 1024 + (y % 16) * 64 for y in range(h)])
                for w, h in dimensions}
    glyphs, placements, report = {}, {}, {}
    for index, (name, (meta, cues)) in enumerate(sorted(movies.items())):
        w, h, frames, fps = (meta[k] for k in ('width', 'height', 'frames', 'fps'))
        font = fonts[w]
        events, reviewed, last = [], [], 1
        for cue in cues:
            a, b = (math.ceil(cue[k] * fps / 1000) + 1 for k in ('start_ms', 'end_ms'))
            if not last <= a < b <= frames + 1:
                raise ValueError(f'{name}: invalid frame range {a}..{b} (previous end {last}, length {frames})')
            last = b
            lines, positioned = layout(cue['zh'], font, w, h)
            placed = bytearray()
            for x, y, data, _ in positioned:
                if data not in glyphs:
                    glyphs[data] = append(data)
                placed.extend(struct.pack('<HHI', x, y, glyphs[data]))
            key = bytes(placed)
            if key not in placements:
                placements[key] = append(key)
            start = placements[key]
            events.extend((a, b, start, start + len(key)))
            reviewed.append(dict(frames=[a, b], lines=lines))
        name_ptr = append(name.encode('ascii') + b'\0')
        event_ptr = table(events + [0] * 4)
        struct.pack_into('<6I', blob, DIRECTORY - STATE + RECORD_BYTES * index, name_ptr, event_ptr,
                         w, h, 0x2000000 - w * h * 4, y_tables[w, h])
        report[name] = dict(width=w, height=h, frames=frames, font_px=font.size, cues=reviewed)
    return bytes(blob), x_table, report, len(glyphs)
