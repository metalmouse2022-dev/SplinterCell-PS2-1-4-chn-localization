"""Pack the pilot into stock-sized UFont objects and the original four mipmaps."""
import struct
import sys

from sc2_disc import FONT, ROOT, sha
from sc2_gamefont import FONTS, compact, engine, integer, lin_decode, tight_deflate
from scda_startup_text import draw_han

sys.path.insert(0, str(ROOT.parent / 'sc1-splinter-cell' / 'tools'))
from sc1_font import fit_glyphs, glyph_rows

PAGE = 22
# Pages with the four multicolour pad symbols always use their native palette.
# The three shared groups use white and transparent pixels in the large sheets.
SHARED = {7:'ETitleFont', 8:'ETitleBoldFont', 10:'ETitleFont'}
PALETTES = {'ETextFont':(0xaeb77,32),'ETitleFont':(0xaef7a,40),
            'ETitleBoldFont':(0xaf37d,51),'EHUDFont':(0xaf780,22)}


def sample(data, table, code, pixels):
    return glyph_rows(pixels,struct.unpack_from('<4I',data,table+16*code))


def patch_fixed(stock, mapping):
    if sha(stock)!='d0c4ca595f93fa2c1ee513cf0b4e6c16b45f12cb61760e23e9a08e27f4127ebc':
        raise ValueError('Wrong common LIN read stream')
    exports = engine(stock)
    masks = draw_han(FONT,sorted(set(''.join(mapping))))
    reverse = {code:token for token,code in mapping.items()}
    sheets = {name:{} for name in FONTS}
    requests = {}
    for name,(font,texture,table,end,h,line) in FONTS.items():
        if exports[texture][1]!=font or stock[table-6:table]!=b'\0\1'+compact(texture)+compact(256):
            raise ValueError('Unknown stock UFont binding')
        pal,ink = PALETTES[name]
        if (stock[pal:pal+3]!=b'\0\x40\x04' or stock[pal+3:pal+7]!=b'\xff\0\0\0' or
                stock[pal+3+4*ink:pal+7+4*ink]!=b'\xff'*4):
            raise ValueError('Stock palette indices differ')
        pixels = memoryview(stock)[end-256*h:end]
        for code in range(256):
            target = SHARED.get(code//PAGE,name)
            target_ink = PALETTES[target][1]
            key = ('han',code) if code in reverse else ('old',name,code)
            rows = sample(stock,table,code,pixels)
            if code in reverse:
                glyph = tuple(bytes(target_ink if v else 0 for c in reverse[code] for v in masks[c][y])
                              for y in range(13))
                # Overlapping windows into one bitmap reproduce each face's v001 baseline.
                extent = 19 if code//PAGE in SHARED else line
                margin = (extent-13)//2
                blank = (bytes(len(glyph[0])),)
                rows = blank*margin + glyph + blank*margin
            elif target!=name:
                if set(b''.join(rows))-{0,ink}:
                    raise ValueError(f'Cannot transfer coloured {name} glyph {code:02X}')
                lut = bytes.maketrans(bytes([ink]),bytes([target_ink]))
                rows = tuple(row.translate(lut) for row in rows)
            sheets[target][key] = rows
            requests[name,code] = (target,key)
    result = bytearray(stock)
    rects = {}
    for name,glyphs in sheets.items():
        _,_,_,end,height,_ = FONTS[name]
        pixels,positions = fit_glyphs(list(glyphs.values()),height)
        result[end-len(pixels):end] = pixels
        rects[name] = dict(zip(glyphs,positions,strict=True))
    for name,(_,_,table,_,_,line) in FONTS.items():
        record = bytearray(b'\0'+compact(12))
        for page in range(12):
            first = page*PAGE
            count = min(256-first,PAGE) if page else PAGE-2
            if page==0 and any(stock[table+16*count:table+16*PAGE]):
                raise ValueError('Control slots 20 and 21 must be empty')
            dest = SHARED.get(page,name)
            record.extend(compact(FONTS[dest][1])+compact(count))
            for code in range(first,first+count):
                target,key = requests[name,code]
                x,y,w,h = rects[target][key]
                if code in reverse:
                    y += (h-line)//2
                    h = line
                record.extend(struct.pack('<4I',x,y,w,h))
        record.extend(struct.pack('<I',PAGE)+stock[table+4100:table+4105])
        if len(record)!=exports[FONTS[name][0]][2] or len(record)!=4111:
            raise ValueError('UFont serialized extent changed')
        result[table-6:table+4105] = record
    verify_fixed(stock,result,mapping,masks)
    return bytes(result)


def verify_fixed(stock,saved,mapping,masks):
    reverse = {code:text for text,code in mapping.items()}
    permitted = []
    by_texture = {v[1]:n for n,v in FONTS.items()}
    for name,(_,_,table,end,height,lh) in FONTS.items():
        permitted.extend([(table-6,table+4105),(end-height*256,end)])
        old_px = memoryview(stock)[end-height*256:end]
        count,pos = integer(saved,table-5)
        pages = []
        for _ in range(count):
            texture,pos = integer(saved,pos)
            length,pos = integer(saved,pos)
            pages.append((by_texture[texture],pos,length))
            pos += length*16
        step, = struct.unpack_from('<I',saved,pos)
        if step!=PAGE or pos!=table+4096 or saved[pos+4:pos+9]!=stock[pos+4:pos+9]:
            raise ValueError('Invalid font trailer')
        for code in range(256):
            # SC2A.ELF divides the unsigned byte by CharactersPerPage and bounds
            # checks the remainder before taking the 16-byte character record.
            page,slot = divmod(code,step)
            dest,first,num = pages[page]
            _,_,_,last,dest_h,_ = FONTS[dest]
            pixels = memoryview(saved)[last-256*dest_h:last]
            got = ()
            if slot<num:
                x,y,w,h = struct.unpack_from('<4I',saved,first+16*slot)
                if x+w>256 or y+h>dest_h:
                    raise ValueError('Glyph outside the stored mip')
                got = glyph_rows(pixels,(x,y,w,h))
            if code in reverse:
                text = reverse[code]
                ink = PALETTES[dest][1]
                expected = tuple(bytes(ink if v else 0 for c in text for v in masks[c][dy]) for dy in range(13))
                margin = (bytes(12*len(text)),)*((lh-13)//2)
                expected = margin+expected+margin
            else:
                expected = sample(stock,table,code,old_px)
                if dest!=name:
                    source_pal = PALETTES[name][0]+3
                    dest_pal = PALETTES[dest][0]+3
                    original = [stock[source_pal+4*k:source_pal+4*k+4] for k in range(256)]
                    updated = [saved[dest_pal+4*k:dest_pal+4*k+4] for k in range(256)]
                    if (list(map(len,got))!=list(map(len,expected)) or
                        any(original[a]!=updated[b] for a,b in zip(b''.join(expected),b''.join(got),strict=True))):
                        raise ValueError(f'Original coloured pixels changed for {name}: {code}')
                    continue
            if got!=expected:
                raise ValueError(f'Glyph readback mismatch {name}: {code}')
    p = 0
    for a,b in sorted(permitted):
        if a<p or saved[p:a]!=stock[p:a]:
            raise ValueError('Overlapping edits or unrelated resource change')
        p = b
    if len(stock)!=len(saved) or saved[p:]!=stock[p:]:
        raise ValueError('Changed common LIN layout')


def pack_fixed(original, raw):
    """Keep original block boundaries, reusing compressed blocks within the slot budget."""
    import zlib
    pos = cursor = 0
    records = []
    reusable = []
    while pos<len(original):
        length,compressed = struct.unpack_from('<II',original,pos)
        payload = original[pos+8:pos+8+compressed]
        wanted = raw[cursor:cursor+length]
        if zlib.decompress(payload)!=wanted:
            payload = min(zlib.compress(wanted,9),tight_deflate(wanted),key=len)
        else:
            reusable.append((len(payload),len(records),cursor,length))
        records.append(struct.pack('<II',length,len(payload))+payload)
        pos += 8+compressed
        cursor += length
    excess = sum(map(len,records))-len(original)
    for _,i,start,length in sorted(reusable,reverse=True):
        if excess<=0:
            break
        smaller = tight_deflate(raw[start:start+length])
        if len(smaller)+8<len(records[i]):
            excess -= len(records[i])-8-len(smaller)
            records[i] = struct.pack('<II',length,len(smaller))+smaller
    result = b''.join(records)
    if len(result)>len(original) or cursor!=len(raw) or lin_decode(result)!=raw:
        raise ValueError('Fixed LIN block readback failed')
    return result
