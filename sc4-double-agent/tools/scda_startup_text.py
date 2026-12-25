import struct

from PIL import Image, ImageDraw, ImageFont

from scan_scda_english import CONTROL, sha


TABLE = 0xEC660
TABLE_SIZE = 225
START = 0x40
WIDTH = 256
HEIGHT = 128
MARK = 0x6C0D
INK = 0x7FFF
ROW_STEP = 14


def decode_atlas(data, table):
    width, height = struct.unpack_from('<HH', data)
    if (width, height) != (WIDTH, HEIGHT):
        raise ValueError('Unexpected startup font dimensions')
    pixels = struct.unpack_from(f'<{WIDTH * HEIGHT}H', data, START)
    edges = [row for row in range(HEIGHT) if pixels[row * WIDTH + 1] == MARK and
             sum(value == MARK for value in pixels[row * WIDTH:(row + 1) * WIDTH]) > 240]
    atlas = {}
    index = 0
    for top, bottom in zip(edges, edges[1:]):
        row = (top + 1) * WIDTH
        columns = [col for col in range(WIDTH) if pixels[row + col] == MARK]
        for left, right in zip(columns, columns[1:]):
            code = table[index]
            index += 1
            if code and code not in atlas:
                atlas[code] = tuple(tuple(pixels[y * WIDTH + left + 1:y * WIDTH + right])
                                    for y in range(top + 1, bottom))
    if any(table[index:]) or 32 not in atlas:
        raise ValueError('Startup layout does not match its code table')
    return atlas, len(edges) - 1


def draw_han(font_path, characters):
    font = ImageFont.truetype(str(font_path), 12)
    masks = {}
    for char in characters:
        canvas = Image.new('L', (12, 13))
        ImageDraw.Draw(canvas).text((0, 0), char, fill=255, font=font)
        pixels = tuple(INK if value >= 128 else 0 for value in canvas.getdata())
        rows = tuple(pixels[row * 12:row * 12 + 12] for row in range(13))
        if not any(any(row) for row in rows):
            raise ValueError(f'Missing startup glyph: U+{ord(char):04X}')
        masks[char] = rows
    return masks


def encode_atlas(source, glyphs):
    pixels = [0] * (WIDTH * HEIGHT)
    table = bytearray()
    top = left = widest = 0
    for code, rows in glyphs:
        cell_width = len(rows[0])
        if left + cell_width + 1 >= WIDTH:
            top += ROW_STEP
            left = 0
        if top + ROW_STEP >= HEIGHT or len(table) >= TABLE_SIZE:
            raise ValueError('Startup message repertoire exceeds the single-sheet font budget')
        pixels[top * WIDTH:(top + 1) * WIDTH] = [MARK] * WIDTH
        for row in range(ROW_STEP - 1):
            start = (top + row + 1) * WIDTH + left
            pixels[start] = MARK
            ink = rows[row] if row < len(rows) else (0,) * cell_width
            pixels[start + 1:start + 1 + cell_width] = ink
            pixels[start + 1 + cell_width] = MARK
        left += cell_width + 1
        widest = max(widest, left + 1)
        table.append(code)
    bottom = (top + ROW_STEP) * WIDTH
    pixels[bottom:bottom + WIDTH] = [MARK] * WIDTH
    table = bytes(table).ljust(TABLE_SIZE, b'\0')
    atlas = bytearray(source)
    struct.pack_into(f'<{len(pixels)}H', atlas, START, *pixels)
    check, count = decode_atlas(atlas, table)
    expected = {code: rows + ((0,) * len(rows[0]),) * (ROW_STEP - 1 - len(rows)) for code, rows in glyphs}
    if check != expected:
        raise ValueError('Startup atlas failed pixel and index verification')
    return atlas, table, count, widest


def patch_startup(executable, lbf, occurrences, translations, font_path):
    original, _ = decode_atlas(lbf, executable[TABLE:TABLE + TABLE_SIZE])
    outputs = {}
    latin = set(' 0123456789©®ABCDEFGHIJKLMNOPQRSTUVWXYZ')
    han = set()
    for row in occurrences:
        source = row['source']
        target = translations[source] or source
        if CONTROL.findall(source) != CONTROL.findall(target):
            raise ValueError('Startup text controls changed')
        outputs[row['offset']] = target
        for char in target:
            if char in '\r\n\t':
                continue
            if ord(char) <= 255:
                latin.add(char)
            else:
                han.add(char)
    if any(ord(char) not in original for char in latin):
        raise ValueError('Startup strings need an unsupported original character')
    available = [value for value in range(128, 256) if chr(value) not in latin]
    if len(han) > len(available):
        raise ValueError(f'Startup byte encoding allows {len(available)} extra glyph codes, need {len(han)}')
    glyphs = [(ord(char), original[ord(char)][:ROW_STEP - 1]) for char in sorted(latin)]
    codebook = dict(zip(sorted(han), available))
    glyphs.extend((codebook[char], rows) for char, rows in draw_han(font_path, sorted(han)).items())
    atlas, table, sheet_rows, widest = encode_atlas(lbf, glyphs)
    rebuilt = bytearray(executable)
    rebuilt[TABLE:TABLE + TABLE_SIZE] = table
    reverse = {value: key for key, value in codebook.items()}
    for row in occurrences:
        start, size, source = row['offset'], row['original_bytes'], row['source']
        if executable[start:start + size + 1] != source.encode('windows-1252') + b'\0' or sha(executable[start:start + size]) != row['original_sha256']:
            raise ValueError(f'Startup source differs at 0x{start:X}')
        target = outputs[start]
        encoded = bytes(codebook[char] if char in codebook else ord(char) for char in target)
        if len(encoded) > size or ''.join(reverse.get(value, chr(value)) for value in encoded) != target:
            raise ValueError(f'Startup slot or encoding collision at 0x{start:X}')
        rebuilt[start:start + size] = encoded.ljust(size, b'\0')
    return bytes(rebuilt), bytes(atlas), dict(strings=len(occurrences), original_glyphs=len(latin),
                                             extra_glyphs=len(han), rows=sheet_rows, max_sheet_row_width=widest)
