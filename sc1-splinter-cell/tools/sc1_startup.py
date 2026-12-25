"""Localize the two independent PS2 startup bitmap paths in the US v1.02 disc."""
import os
import hashlib
import struct
import zlib
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from sc1_disc import catalog


FONT_DIR = Path(os.environ.get('SC_ASSETS_DIR', Path(__file__).resolve().parents[2] / 'external_assets'))
CARD_FONT = Path(os.environ.get('SC_FONT_NOTO', FONT_DIR / 'fonts/NotoSansSC-Medium-500.ttf'))
TINY_FONT = Path(os.environ.get('SC_FONT_FUSION10', FONT_DIR / 'fonts/Fusion-Pixel_10px_等宽_简体.ttf'))
FOLDER = 'NTSC/LE/MCARD/'
LOADING = 'NTSC/LE/LOADING/EN_LDLG.FBZ'
MESSAGES = {
    FOLDER + '1_01_ENG.FBZ': (
        'PlayStation®2 专用记忆卡（8MB）空间不足。',
        '请插入至少有 493KB 可用空间的记忆卡，',
        '或在主机的浏览器中腾出空间。',
    ),
    FOLDER + '1_02_ENG.FBZ': (
        '如需保存游戏，请插入 PlayStation®2 专用记忆卡（8MB）。',
        '记忆卡至少需要 493KB 可用空间。',
        '也可按 START 键继续游戏，进度将不会保存。',
    ),
    FOLDER + '7_02_ENG.FBZ': (
        '正在检查插槽 1 中的 PlayStation®2 专用记忆卡（8MB）。',
        '请勿拔出记忆卡、重启主机或关闭电源。',
    ),
    LOADING: ('载入中',),
}
DIGESTS = {
    FOLDER + '1_01_ENG.FBZ': 'd38c06c8dc2eb5c88fdb920b34914dd9d4b241a0f2fad88d80313da1dc5283d5',
    FOLDER + '1_02_ENG.FBZ': '67b563c878113a2f50fa16747632e44eeaf8e02d02662d9eab2c0603ea358609',
    FOLDER + '7_02_ENG.FBZ': '9b96f06bfc26ae5c127d05d28bbf18d9a5df013691616fad177ab522f82f1343',
    LOADING: '31c03773267e90c30be758ba442257cb885cfb836b4279fe4144fde670f1ed12',
}


def render_card(image, lines):
    # Text sits on a uniform RGB background with a zero high byte.
    # The two horizontal gradient borders and everything outside remain stock.
    body = (0, 188, 640, 301)
    paper = (36, 42, 25, 0)
    image.paste(paper, body)
    font = ImageFont.truetype(str(CARD_FONT), 20)
    mask = Image.new('L', image.size)
    draw = ImageDraw.Draw(mask)
    line_step = 28
    for i, line in enumerate(lines):
        center = 245 + (2*i+1-len(lines)) * line_step // 2
        left, top, right, bottom = font.getbbox(line)
        x, y = (640-right-left)//2, center-(bottom+top)//2
        if x+left < 22 or x+right > 618 or y+top < body[1] or y+bottom > body[3]:
            raise ValueError(f'Memory card text escapes its panel: {line}')
        draw.text((x, y), line, fill=255, font=font)
    # Eight coverage levels preserve the subdued antialiasing of the original.
    mask = mask.point([round(i*7/255)*255//7 for i in range(256)])
    image.paste((144, 152, 130, 0), (0, 0, *image.size), mask)


def render_loading(image):
    # Original foreground ink is entirely in the PS2 alpha plane (0 / 127).
    # The separate underscore at x=119..127 stays in place.
    font = ImageFont.truetype(str(TINY_FONT), 10)
    mask = Image.new('1', (52, 18))
    ImageDraw.Draw(mask).text((0, 0), MESSAGES[LOADING][0], font=font, fill=1)
    ink = mask.crop(mask.getbbox()).convert('L')
    if ink.height > 10:
        raise ValueError('Loading text exceeds original height')
    alpha = image.getchannel('A')
    alpha.paste(0, (29, 0, 119, 10))
    alpha.paste(127, (115-ink.width, (10-ink.height)//2), ink)
    image.putalpha(alpha)


def fit_zlib(raw, capacity):
    """Make one complete stream of the stock size, without ignored trailing data.

    Vary the length of the leading uncompressed DEFLATE block. Both the ISO
    file record and the IMG index can keep their original exact byte counts.
    """
    for level in (9, 8, 7, 6):
        baseline = zlib.compress(raw, level)
        if len(baseline) == capacity:
            return baseline
        if len(baseline) > capacity:
            continue
        guess = min(65535, capacity-len(baseline)-5)
        # Flat leading pixels compress to almost nothing. Removing them from
        # the compressed suffix moves its length by a small number of bytes.
        for delta in range(36):
            for n in ({guess} if delta == 0 else (guess+delta, guess-delta)):
                if not 0 <= n <= min(len(raw), 65535):
                    continue
                compressed = zlib.compress(raw[n:], level)
                if n + len(compressed) + 5 != capacity:
                    continue
                leading = struct.pack('<BHH', 0, n, n ^ 65535) + raw[:n]
                checksum = struct.pack('>I', zlib.adler32(raw))
                return compressed[:2] + leading + compressed[2:-4] + checksum
    raise ValueError('Could not fit a complete stream to the stock FBZ slot')


def make_bitmap(path, stock):
    if hashlib.sha256(stock).hexdigest() != DIGESTS[path]:
        raise ValueError(f'Unexpected stock bitmap: {path}')
    plain_size, compressed_size, w, h, bpp = struct.unpack_from('<IIHHI', stock)
    raw = zlib.decompress(stock[16:])
    if (compressed_size != len(stock)-16 or plain_size != len(raw)
            or len(raw) != w*h*4 or bpp != 32):
        raise ValueError(f'FBZ header mismatch: {path}')
    bitmap = Image.frombytes('RGBA', (w, h), raw)
    if path == LOADING:
        render_loading(bitmap)
    else:
        render_card(bitmap, MESSAGES[path])
    desired = bitmap.tobytes()
    encoded = fit_zlib(desired, compressed_size)
    decoder = zlib.decompressobj()
    if (decoder.decompress(encoded) != desired or not decoder.eof
            or decoder.unused_data or len(encoded) != compressed_size or desired == raw):
        raise ValueError(f'FBZ round trip failed: {path}')
    return stock[:16] + encoded


def startup_patches(disc):
    """Return absolute ISO writes for standalone and IMG copies, plus a readback ledger."""
    locations = {path: {disc.files[path].offset: ['ISO']} for path in MESSAGES}
    for container in ('SCM_N.IMG', 'SC_N.IMG', 'SCLM_N.IMG'):
        entry = disc.files[container]
        index = catalog(lambda pos, size: disc.read(entry.offset+pos, size), entry.size)
        for path in MESSAGES.keys() & index.keys():
            member = index[path]
            if member.compressed or member.raw_size != disc.files[path].size or member.size != member.raw_size:
                raise ValueError(f'Unexpected IMG storage for {path}')
            locations[path].setdefault(entry.offset+member.offset, []).append(container)
    patches, report = [], []
    for path, offsets in locations.items():
        entry = disc.files[path]
        stock = disc.read(entry.offset, entry.size)
        saved = make_bitmap(path, stock)
        for pos, owners in offsets.items():
            if pos != entry.offset and disc.read(pos, entry.size) != stock:
                raise ValueError(f'Mismatched duplicate at {pos}: {path}')
            patches.append((pos, saved))
            report.append(dict(path=path, offset=pos, owners=owners, size=len(saved),
                               source_sha256=DIGESTS[path], sha256=hashlib.sha256(saved).hexdigest(),
                               lines=MESSAGES[path]))
    return sorted(patches), report
