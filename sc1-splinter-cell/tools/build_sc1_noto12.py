"""Replace the in-game Chinese font in the verified v003 disc with Noto Sans SC."""
import os
import hashlib
import json
import shutil
import struct
from pathlib import Path

from PIL import Image, ImageFont

from build_sc1 import ISO, img_catalog, patched_hash
from sc1_disc import ROOT, sha
from sc1_font import FONTS
from sc1_font_pages256 import grow_pages256
from sc1_font_wide import FONT_IDS, export_table
from sc1_text import decode_lin
from sc2_gamefont import lin_pack, integer

FONT = Path(os.environ.get('SC_FONT_NOTO', ROOT.parent / 'external_assets/fonts/NotoSansSC-Medium-500.ttf'))
SOURCE = ROOT / 'build/SC1_US_zhCN_v003.iso'
OUTPUT = ROOT / 'build/SC1_US_zhCN_v004.iso'
SOURCE_SHA = '00b27b50297b837acb4c271c8578a75f405e32e210e73fb18d6b7d7eed549e05'
PALETTES = 0xfe660
PAL_SIZE = 1027
EDGE_INDICES = (2, 3)


def rasterize(mapping):
    font = ImageFont.truetype(str(FONT), 12)
    missing = bytes(font.getmask(chr(0x10ffff), mode='L'))
    quantize = [(value + 42) // 85 for value in range(256)]
    masks = {}
    for char in mapping:
        mask, (dx, dy) = font.getmask2(char, mode='L', anchor='ls')
        bitmap = bytes(mask)
        if bitmap == missing:
            raise ValueError(f'Noto has no glyph for {char!r}')
        coverage = Image.frombytes('L', mask.size, bitmap).point(quantize)
        bounds = coverage.getbbox()
        if bounds is None:
            raise ValueError(f'Empty Noto bitmap for {char!r}')
        visible = coverage.crop(bounds)
        x = max(0, dx + bounds[0])
        y = max(0, 10 + dy + bounds[1])
        right = x + visible.width
        width = max(right, min(round(font.getlength(char)), right + 1))
        cell = Image.new('L', (width, y + visible.height))
        cell.paste(visible, (x, y))
        masks[char] = cell

    def render(char, ink):
        cell = masks[char]
        lut = bytes([0, *EDGE_INDICES, ink] + [0] * 252)
        data = cell.tobytes().translate(lut)
        return tuple(data[i:i + cell.width] for i in range(0, len(data), cell.width))
    return render


def set_font_palettes(stock, raw):
    # The seven private UPalettes are serialized together in the linear stream.
    # Reconcile their references and owners before using the original palette block.
    original = stock[PALETTES:PALETTES + len(FONTS) * PAL_SIZE]
    if raw.count(original) != 1:
        raise ValueError('Expected one original seven-palette block')
    data = bytearray(raw)
    start = raw.index(original)
    exports = export_table(stock)
    for i, (_, mip_end, ink) in enumerate(FONTS.values()):
        w, h = struct.unpack_from('<II', stock, mip_end)
        texture = exports[3475 + i]
        texture_start = mip_end + 10 - texture[2]
        ref, _ = integer(stock, texture_start + 2)
        if (stock[texture_start:texture_start + 2] != b'\x0a\x15' or ref != 3591 + i
                or exports[ref][1:3] != (FONT_IDS[i], PAL_SIZE)):
            raise ValueError('Unexpected font palette binding')
        source_pixels = stock[mip_end - w*h:mip_end]
        if any(code in source_pixels for code in EDGE_INDICES):
            raise ValueError('Coverage index is already used by original artwork')
        p = start + i * PAL_SIZE
        if data[p:p + 3] != b'\0\x40\x04' or data[p+3+4*ink:p+7+4*ink] != bytes([255])*4:
            raise ValueError('Original palette length or opaque ink differs')
        for index, value in zip(EDGE_INDICES, (85, 170), strict=True):
            at = p + 3 + index*4
            data[at:at+4] = bytes([value])*4
    return bytes(data)


def main():
    report_path = OUTPUT.with_suffix('.json')
    stage = OUTPUT.with_suffix('.iso.partial')
    if any(p.exists() for p in (stage, OUTPUT, report_path)):
        raise FileExistsError('Output or incomplete v004 already exists')
    report = json.loads(SOURCE.with_suffix('.json').read_text('utf8'))
    with SOURCE.open('rb') as f:
        if hashlib.file_digest(f, 'sha256').hexdigest() != SOURCE_SHA or report['iso_sha256'] != SOURCE_SHA:
            raise ValueError('Unexpected v003 parent')
        image, read, files = img_catalog(ISO(f))
        member = files['COMMON.LIN']
        _, off, size, *_ = next(r for r in report['members'] if r[0] == 'COMMON.LIN')
        stock, _ = decode_lin(read(off, size))
        mapping = report['charmap']
        raw, info = grow_pages256(stock, mapping, guarded=True, render=rasterize(mapping))
        raw = set_font_palettes(stock, raw)
        encoded = lin_pack(raw, member.size)
        if len(encoded) > member.size:
            raise ValueError(f'New COMMON.LIN exceeds the original slot by {len(encoded)-member.size} bytes')
        payload = encoded + read(member.offset + len(encoded), member.size - len(encoded))
        if decode_lin(payload) != (raw, len(encoded)):
            raise ValueError('Compressed font stream failed readback')
        offset = image.offset + member.offset
        expected = patched_hash(f, [(offset, payload)])
    print('Noto', len(mapping), 'glyphs;', len(encoded), '/', member.size, 'bytes', flush=True)
    shutil.copyfile(SOURCE, stage)
    with stage.open('r+b') as f:
        f.seek(offset)
        f.write(payload)
        f.flush()
        f.seek(0)
        if hashlib.file_digest(f, 'sha256').hexdigest() != expected:
            raise ValueError('Whole-disc digest differs from the intended in-place edit')
        _, read, files = img_catalog(ISO(f))
        found = files['COMMON.LIN']
        if found != member or decode_lin(read(found.offset, found.size)) != (raw, len(encoded)):
            raise ValueError('Font differs in the final disc')
    info.update(face='Noto Sans SC Medium', size_px=12, coverage_levels=4,
                font_file_sha256=sha(FONT.read_bytes()), compressed_bytes=len(encoded), slot_bytes=member.size)
    report.pop('runtime_validation', None)
    report.update(parent_iso_sha256=SOURCE_SHA, iso_sha256=expected, font=info,
                  font_member_sha256=sha(payload), offline_verified=True, runtime_tested=False)
    report['lin_sha256']['COMMON.LIN'] = sha(raw)
    stage.rename(OUTPUT)
    with report_path.open('x', encoding='utf8') as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write('\n')
    print(OUTPUT.name, expected)


if __name__ == '__main__':
    main()
