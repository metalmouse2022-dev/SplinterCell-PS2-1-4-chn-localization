import struct
import zlib
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from scipy.spatial import cKDTree

from build_scda_font_capacity import size_index, verify_lin
from build_scda_playtest_iso import decode


LOGO_TITLE = '细胞分裂'
LOGO_SUBTITLE = '双重间谍'
SIGNATURE = 'metalmouse汉化'
GREEN = (127, 158, 61)
RED = (174, 78, 65)
ROOT_LOGO = 'LOADING_.TGA'
BOOT_LOGO = 'LOADER/MAIN.LBF'
LOADER_LOGO = 'LOADER/LOADING.LBF'


def fitted_mask(text, font_path, size, width, height, shear=0.0):
    face = ImageFont.truetype(str(font_path), size * 3)
    left, top, right, bottom = face.getbbox(text)
    mask = Image.new('L', (right - left + 24, bottom - top + 24))
    ImageDraw.Draw(mask).text((12 - left, 12 - top), text, font=face, fill=255)
    if shear:
        mask = mask.transform((mask.width + int(mask.height * shear), mask.height), Image.Transform.AFFINE,
                              (1, shear, -shear * mask.height, 0, 1, 0), Image.Resampling.BICUBIC)
    return mask.crop(mask.getbbox()).resize((width, height), Image.Resampling.LANCZOS)


@lru_cache(maxsize=20)
def render_logo(font, credit_font, accent, metal):
    art = Image.new('RGBA', (256, 128))
    title = fitted_mask(LOGO_TITLE, font, 46, 201, 45, .19)
    outlined = Image.new('L', (209, 53))
    outlined.paste(title, (4, 4))
    outline = Image.new('RGBA', outlined.size, (*accent, 0))
    outline.putalpha(outlined.filter(ImageFilter.MaxFilter(3)))
    art.alpha_composite(outline, (19, 25))
    shade = np.zeros((45, 201, 4), dtype=np.uint8)
    ramp = np.linspace(10, -20, 45, dtype=np.int16)[:, None, None]
    shade[:, :, :3] = np.clip(np.asarray(metal, dtype=np.int16) + ramp, 0, 255)
    shade[:, :, 3] = np.asarray(title)
    art.alpha_composite(Image.fromarray(shade), (23, 29))

    stamp = Image.new('RGBA', (202, 43))
    draw = ImageDraw.Draw(stamp)
    draw.rounded_rectangle((7, 8, 195, 35), radius=3, outline=(*accent, 255), width=2)
    caption = fitted_mask(LOGO_SUBTITLE, font, 22, 125, 20)
    letters = Image.new('RGBA', caption.size, (*accent, 0))
    letters.putalpha(caption)
    stamp.alpha_composite(letters, (39, 12))
    art.alpha_composite(stamp.rotate(4, Image.Resampling.BICUBIC), (32, 73))

    signature = fitted_mask(SIGNATURE, credit_font, 12, 99, 10, .13)
    lettering = Image.new('RGBA', signature.size, (173, 178, 156, 0))
    lettering.putalpha(signature)
    art.alpha_composite(lettering, (127, 113))
    return art


def artwork_overlay(fonts, accent, metal, size):
    return np.asarray(render_logo(*fonts, accent, metal).crop((15, 26, 239, 125)).resize(
        size, Image.Resampling.LANCZOS))


def edit_background_logo(rgb, rect, fonts, accent, metal):
    x0, y0, x1, y1 = rect
    original = rgb[y0:y1, x0:x1].copy()
    old = original.astype(np.int16)
    luminance = cv2.cvtColor(original, cv2.COLOR_RGB2GRAY)
    saturation = old.max(2) - old.min(2)
    bright = (luminance > 95) | ((saturation > 23) & (old.max(2) > 46))
    bright[-6:] = False
    removed = cv2.dilate(bright.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    cleaned = cv2.inpaint(original, removed, 5, cv2.INPAINT_TELEA)
    overlay = artwork_overlay(fonts, accent, metal, (x1 - x0, y1 - y0))
    cover = overlay[:, :, 3, None] / 255
    blended = (cleaned * (1 - cover) + overlay[:, :, :3] * cover).round().astype(np.uint8)
    changed = (removed > 0) | (overlay[:, :, 3] > 0)
    original[changed] = blended[changed]
    return original, changed


def edit_rgba_logo(rgb, fonts):
    original = Image.fromarray(rgb.copy())
    original.paste((0, 0, 0, 0), (5, 27, 251, 125))
    original.alpha_composite(render_logo(*fonts, GREEN, (177, 181, 172)))
    return np.asarray(original)


def boot_logo(payload, fonts):
    first = 2 * (64 + 32 * 32 * 4)
    if struct.unpack_from('<HHI', payload, first) != (256, 128, 131072):
        raise ValueError('Unexpected MAIN.LBF logo entry')
    at, end = first + 64, first + 64 + 131072
    rgba = np.frombuffer(payload[at:end], dtype=np.uint8).reshape(128, 256, 4)
    new = edit_rgba_logo(rgba, fonts)
    return payload[:at] + new.tobytes() + payload[end:], Image.fromarray(new)


def loader_logo(payload, fonts):
    if len(payload) != 64 + 512 * 512 * 2 or struct.unpack_from('<HHI', payload) != (512, 512, 524288):
        raise ValueError('Unexpected LOADING.LBF logo entry')
    raw = np.frombuffer(payload[64:], dtype='<u2').reshape(512, 512).copy()
    rgb = np.stack(((raw & 31) * 8, ((raw >> 5) & 31) * 8, ((raw >> 10) & 31) * 8), axis=-1).astype(np.uint8)
    rect = (20, 265, 245, 395)
    x0, y0, x1, y1 = rect
    rgb, mask = edit_background_logo(rgb, rect, fonts, GREEN, (182, 187, 175))
    channels = (rgb.astype(np.uint16) // 8).transpose(2, 0, 1)
    region = raw[y0:y1, x0:x1]
    ink = (region & 0x8000) | channels[0] | (channels[1] << 5) | (channels[2] << 10)
    region[mask] = ink[mask]
    shown = np.stack(((raw & 31) * 8, ((raw >> 5) & 31) * 8, ((raw >> 10) & 31) * 8), axis=-1).astype(np.uint8)
    return payload[:64] + raw.tobytes(), Image.fromarray(shown)


def loading_strip(payload, fonts):
    at = 18 + 768
    width, height = struct.unpack_from('<HH', payload, 12)
    end = at + width * height
    if payload[:12] != b'\0\1\1\0\0\0\1\x18\0\0\0\0' or (width, height) != (256, 1920) or len(payload) != end + 26:
        raise ValueError('Unexpected root loading strip')
    palette = np.frombuffer(payload[18:at], np.uint8).reshape(256, 3)[:, ::-1]
    raster = np.frombuffer(payload[at:end], np.uint8).reshape(height, width)[::-1].copy()
    rgb = np.zeros((128, 256, 4), dtype=np.uint8)
    logo = edit_rgba_logo(rgb, fonts)
    matcher = cKDTree(palette)
    stem = np.asarray(logo[24:123, :, :3] * (logo[24:123, :, 3:4].astype(float) / 255), dtype=np.uint8)
    mapped = matcher.query(stem.reshape(-1, 3))[1].reshape(99, 256).astype(np.uint8)
    for index in range(15):
        y = 128 * index
        raster[y + 24:y + 123] = mapped
    final = payload[:at] + raster[::-1].tobytes() + payload[end:]
    return final, Image.fromarray(palette[raster[:128]])


def texture_logo(plain, fonts):
    name = plain.index(b'logo_scda\0')
    marker = struct.pack('<I', 0xBF1D)
    possible = []
    limit = min(len(plain) - 4, name + 0x140000)
    pos = plain.find(marker, name, limit)
    while pos != -1:
        size, pixels = size_index(plain, pos + 4)
        footer = pixels + size
        if size == 32768 and plain[footer:footer + 8] == b'\0\1\x80\0\1\x08\x07\0':
            possible.append(pixels)
        pos = plain.find(marker, pos + 4, limit)
    if len(possible) != 1:
        raise ValueError('Could not uniquely identify the in-menu logo texture')
    pixels = possible[0]
    size = 32768
    colors, palette_at = size_index(plain, pixels + size + 8)
    if colors != 256:
        raise ValueError('Unexpected in-menu logo palette')
    palette = np.frombuffer(plain[palette_at:palette_at + colors * 4], np.uint8).reshape(256, 4)
    y, x = np.mgrid[:128, :256]
    order = ((y & ~15) * 256 + (x & ~15) * 2 + ((((y & ~3) >> 1) + (y & 1)) & 7) * 512 +
             ((x + (((y + 2) >> 2) & 1) * 4) & 7) * 4 + ((y >> 1) & 1) + ((x >> 2) & 2))
    if len(np.unique(order)) != size or order.max() != size - 1:
        raise ValueError('Logo texture swizzle is not bijective')
    swizzled = np.frombuffer(plain[pixels:pixels + size], np.uint8).copy()
    indices = swizzled[order].copy()
    mapped = edit_rgba_logo(palette[indices], fonts)
    sample = np.s_[27:125, 5:251]
    weight = np.array([1, 1, 1, 1.5])
    matcher = cKDTree(palette * weight)
    indices[sample] = matcher.query(mapped[sample] * weight)[1].astype(np.uint8)
    swizzled[order] = indices
    if not np.array_equal(swizzled[order], indices):
        raise ValueError('In-menu logo cannot be encoded back into the original swizzle')
    result = bytearray(plain)
    result[pixels:pixels + size] = swizzled.tobytes()
    return result, pixels, size, Image.fromarray(palette[indices])


def shrink_logo_lin(payload, fonts):
    plain = decode(payload)
    new, start, length, preview = texture_logo(plain, fonts)
    header = struct.unpack_from('<6I', payload)
    cursor, plain_at = 24, 0
    blocks = bytearray()
    while cursor < header[2]:
        size, = struct.unpack_from('<I', payload, cursor)
        end = cursor + 4 + size
        raw = zlib.decompress(payload[cursor + 4:end])
        chunk = new[plain_at:plain_at + len(raw)]
        if chunk == raw:
            blocks.extend(payload[cursor:end])
        else:
            candidates = []
            for strategy in (zlib.Z_DEFAULT_STRATEGY, zlib.Z_FILTERED):
                packer = zlib.compressobj(9, zlib.DEFLATED, 13, 9, strategy)
                candidates.append(packer.compress(chunk) + packer.flush())
            packed = min(candidates, key=len)
            blocks.extend(struct.pack('<I', len(packed)) + packed)
        cursor, plain_at = end, plain_at + len(raw)
    delta = len(blocks) + 24 - header[2]
    if delta > 0 or plain_at != len(plain):
        raise ValueError(f'Logo LIN would grow by {delta} bytes')
    new_header = struct.pack('<6I', *(value if index == 1 else value + delta for index, value in enumerate(header)))
    result = new_header + blocks + payload[header[2]:]
    loaded = verify_lin(payload, result, new)
    if loaded[:start] != plain[:start] or loaded[start + length:] != plain[start + length:]:
        raise ValueError('Repacking the logo changed data outside the texture pixels')
    return result, preview, len(payload), len(result)
