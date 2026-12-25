"""SC3 Magma MFT and the inline, linear 4-bit PS2 font textures."""
import struct
from dataclasses import dataclass

from PIL import Image, ImageDraw

from build_scda_font_capacity import box, encode_size, glyph_masks, original_uv, size_index
from build_scda_glyph_probe import GLYPH
from scda_full_loc import directory_entries

NAMES = (b'Prototype Regular 16', b'Bios Three Regular 20')
CELL = 14


@dataclass
class Sheet:
    start: int
    end: int
    header: bytearray
    fields: int
    dims: tuple
    pixels: bytes
    trailer: bytes

    def raster(self):
        data = bytearray(len(self.pixels) * 2)
        data[::2] = bytes(p & 15 for p in self.pixels)
        data[1::2] = bytes(p >> 4 for p in self.pixels)
        return Image.frombytes('L', self.dims, bytes(data))


def read_sheet(data, start, dims):
    width, height = dims
    signature = b''.join(bytes((tag, 0x22)) + struct.pack('<I', size)
                         for tag, size in zip((8, 9, 5, 6), dims * 2))
    fields = data.index(signature, start, start + 80) - start
    exponents = (width.bit_length() - 1, height.bit_length() - 1)
    if data[start+fields-4] != exponents[0] or data[start+fields-1] != exponents[1]:
        raise ValueError('Texture header exponents disagree')
    size_at = start + fields + 30
    length, pixels_at = size_index(data, size_at)
    tail = pixels_at + length
    trailer = bytes(data[tail:tail+76])
    if (length != width*height//2 or struct.unpack_from('<II4B', trailer) !=
            (width, height, *exponents, 0, 16) or len(trailer) != 76):
        raise ValueError('Unexpected SC3 linear indexed texture')
    return Sheet(start, tail+76, bytearray(data[start:size_at]), fields, dims,
                 bytes(data[pixels_at:tail]), trailer)


class Font:
    def __init__(self, data, name):
        path = b'DataPSX2\\Magma\\Data\\Fonts\\' + name + b'.mft'
        self.entry = directory_entries(data)[path]
        self.virtual, length = struct.unpack_from('<II', data, self.entry)
        signature = name + b'Magma Font\0'
        if data.count(signature) != 1:
            raise ValueError('Font payload binding is ambiguous')
        self.start = data.index(signature) + len(name)
        self.raw = data[self.start:self.start+length]
        n, = struct.unpack_from('<H', self.raw, 0x58)
        self.records = [self.raw[90+i*23:113+i*23] for i in range(n)]
        pos = 90+n*23
        self.rows = {}
        for h in range(256):
            flag = self.raw[pos]
            pos += 1
            if flag:
                if flag != 1:
                    raise ValueError('Invalid lookup flag')
                self.rows[h] = list(struct.unpack_from('<256H', self.raw, pos))
                pos += 512
        for i, rec in enumerate(self.records):
            code = GLYPH.unpack(rec)[0]
            if self.rows[code >> 8][code & 255] != i:
                raise ValueError('Font code lookup disagrees with record')
        self.footer = self.raw[pos:]
        pages = self.footer[8]
        if not pages or len(self.footer) != 19+4*pages or self.footer[-10:] != b'TGA32\0\0\0\0\0':
            raise ValueError('Unexpected SC3 MFT footer')
        self.sheets = []
        cursor = self.start + length
        for page in range(pages):
            dims = struct.unpack_from('<HH', self.footer, 9+4*page)
            sheet = read_sheet(data, cursor, dims)
            self.sheets.append(sheet)
            cursor = sheet.end


def place(font, count):
    page = len(font.sheets)-1
    sheet = font.sheets[page]
    old_w, old_h = sheet.dims
    alpha = list(sheet.trailer[15::4])
    used = sheet.raster().point([255 if v else 0 for v in alpha] + [0]*240)
    draw = ImageDraw.Draw(used)
    for rec in font.records:
        if int(GLYPH.unpack(rec)[6]) == page:
            _, x, y, right, bottom = box(rec, sheet.dims, page+1)
            draw.rectangle((max(0,x-1), max(0,y-1), right, bottom), fill=255)
    sizes = sorted(((w,h) for w in (64,128,256) for h in (64,128,256)
                    if w>=old_w and h>=old_h), key=lambda dims:(dims[0]*dims[1],dims))
    for dims in sizes:
        mask = Image.new('L', dims)
        mask.paste(used,(0,0))
        slots = []
        for y in range(0,dims[1]-CELL+1,CELL):
            for x in range(0,dims[0]-CELL+1,CELL):
                if not mask.crop((x,y,x+CELL,y+CELL)).getbbox():
                    slots.append((x,y))
                    if len(slots)==count:
                        return dims, slots
    raise ValueError('The pilot exceeds the last font page')


def grow(font, chars, masks):
    page = len(font.sheets)-1
    sheet = font.sheets[page]
    dims, slots = place(font,len(chars))
    records = [original_uv(r,sheet.dims,dims) if int(GLYPH.unpack(r)[6])==page else r
               for r in font.records]
    rows = {h:row.copy() for h,row in font.rows.items()}
    alpha = list(sheet.trailer[15::4])
    pens = (alpha.index(0),alpha.index(max(alpha)))
    im = Image.new('L',dims,pens[0])
    im.paste(sheet.raster(),(0,0))
    for char,(x,y) in zip(chars,slots,strict=True):
        code = ord(char)
        row = rows.setdefault(code>>8,[0]*256)
        if row[code&255]:
            raise ValueError('Unexpected existing pilot glyph')
        row[code&255]=len(records)
        uv = (page+(x+0.5)/dims[0],page+(y+0.5)/dims[1],
              page+(x+CELL-0.5)/dims[0],page+(y+CELL-0.5)/dims[1])
        records.append(GLYPH.pack(code,12,12,0,12,12,*uv))
        im.paste(Image.frombytes('L',(CELL,CELL),bytes(pens[bool(v)] for v in masks[char])),(x,y))
    mft = bytearray(font.raw[:88])+struct.pack('<H',len(records))+b''.join(records)
    for h in range(256):
        mft.append(int(h in rows))
        if h in rows:
            mft.extend(struct.pack('<256H',*rows[h]))
    footer=bytearray(font.footer)
    struct.pack_into('<HH',footer,9+page*4,*dims)
    mft.extend(footer)
    raster=im.tobytes()
    pixels=bytes(lo | hi<<4 for lo,hi in zip(raster[::2],raster[1::2]))
    header=sheet.header.copy()
    trailer=bytearray(sheet.trailer)
    f=sheet.fields
    for i,v in enumerate(dims*2):
        struct.pack_into('<I',header,f+2+6*i,v)
    header[f-4],header[f-1]=dims[0].bit_length()-1,dims[1].bit_length()-1
    struct.pack_into('<II2B',trailer,0,*dims,header[f-4],header[f-1])
    old_size=len(sheet.pixels)
    delta=len(pixels)+len(encode_size(len(pixels)))-old_size-len(encode_size(old_size))
    marker,=struct.unpack_from('<I',header,len(header)-4)
    struct.pack_into('<I',header,len(header)-4,marker+delta)
    return mft, header+encode_size(len(pixels))+pixels+trailer


def verify_font(old, new, chars, masks):
    if len(new.records)!=len(old.records)+len(chars) or len(new.sheets)!=len(old.sheets):
        raise ValueError('Font count changed unexpectedly')
    old_rasters=[s.raster() for s in old.sheets]
    new_rasters=[s.raster() for s in new.sheets]
    for i,r in enumerate(new.records):
        code,*metrics=GLYPH.unpack(r)[:6]
        page=int(GLYPH.unpack(r)[6])
        sheet=new.sheets[page]
        bounds=box(r,sheet.dims,len(new.sheets))[1:]
        glyph=new_rasters[page].crop(bounds)
        if i < len(old.records):
            prev=old.records[i]
            p=int(GLYPH.unpack(prev)[6])
            orig=old_rasters[p].crop(box(prev,old.sheets[p].dims,len(old.sheets))[1:])
            if (p!=page or r[:7]!=prev[:7] or orig.size!=glyph.size or orig.tobytes()!=glyph.tobytes()
                    or old.sheets[p].trailer[12:]!=sheet.trailer[12:]):
                raise ValueError(f'Original glyph changed: U+{code:04X}')
        else:
            alpha=sheet.trailer[15::4]
            actual=bytes(255 if alpha[v] else 0 for v in glyph.tobytes())
            if (chr(code)!=chars[i-len(old.records)] or glyph.size!=(CELL,CELL)
                    or actual!=masks[chr(code)] or metrics!=[12,12,0,12,12]):
                raise ValueError(f'Chinese glyph mismatch: U+{code:04X}')
