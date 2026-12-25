"""Localize the eleven English launcher entries inside the original ELF and LBF extents."""
import struct

from sc2_disc import FONT, sha
from sc2_launcher import BASE, MARK, TABLE, slots
from sc2_prepare_full import START_FIELDS
from scda_startup_text import draw_han

# Keep the five normal menu labels from the reviewed pilot. The six longer
# system messages share vocabulary so all four other languages still fit.
SHORT = {
    0x8c540: '未接PS2网卡(Ethernet)。\n仅可教学，无法联网。\n\n按Ú继续，按Û返回菜单。',
    0x8c560: 'ESRB提示\n联网游戏体验或有变化。',
    0x8c600: '1号口未接手柄。\n请接回1号口。',
    0x8c620: '1号槽未插PS2记忆卡(8MB)。\n游戏档案需%dKB空间。\n联网设置或另需94KB。\n\n请插入空间足够的卡，\n或按Ú继续，不保存。',
    0x8c640: '1号槽PS2记忆卡(8MB)空间不足。\n游戏档案需%dKB空间。\n联网设置或另需94KB。\n\n请换卡或用主机浏览器清理空间，\n空间不足，无法保存。',
    0x8c660: '1号槽PS2记忆卡(8MB)空间不足，\n无法新建游戏。档案需%dKB空间。\n联网设置或另需94KB。\n\n请换卡或用主机浏览器清理空间，\n或按Ú用已有档案继续。',
}


def entry(exe, field):
    address = struct.unpack_from('<I',exe,field)[0]-BASE
    if not 0x949e0 <= address < 0x97360:
        raise ValueError('Unexpected launcher language pointer')
    return address, exe[address:exe.index(0,address)].decode('latin1')


def arrange(records):
    bands = [[] for _ in range(8)]
    used = [0]*8
    for idx,(code,bitmap) in sorted(enumerate(records),key=lambda pair:-len(pair[1][1][0])):
        width = len(bitmap[0])+1
        choices = [i for i in range(8) if used[i]+width<=255]
        if not choices:
            return None
        i=max(choices,key=lambda j:used[j])
        used[i]+=width
        bands[i].append((idx,code,bitmap))
    # The two stock D9 records contain distinct button artwork. Preserve their
    # order for both possible table lookup directions.
    copies=sorted((idx,i) for i,band in enumerate(bands) for idx,code,_ in band if code==0xd9)
    if len(copies)==2 and copies[0][1]>copies[1][1]:
        a,b=copies[0][1],copies[1][1]
        bands[a],bands[b]=bands[b],bands[a]
    return [sorted(band) for band in bands]


def full_launcher(exe:bytes,sheet:bytes,rows:dict):
    if sha(exe)!='4c8402a106a9e13dedb6eecdaebe507391ce617c8e8a5ee8ab440307362b6deb' or sha(sheet)!='3174745e3fa6b5049673e680280d2d53b4e9786c839c0983553c72561b535b0e':
        raise ValueError('Expected stock SLUS_209.58 v1.02 and its launcher sheet')
    table=exe[TABLE:TABLE+225]
    stock=slots(list(struct.unpack_from('<32768H',sheet,64)),table)
    english={f:entry(exe,f) for f in START_FIELDS}
    other={f+4*i:entry(exe,f+4*i) for f in START_FIELDS for i in range(1,5)}
    if any(en not in rows for _,en in english.values()):
        raise ValueError('Launcher translations are incomplete')
    chosen={f:SHORT.get(f,rows[en]) for f,(_,en) in english.items()}
    pilot={c for f,v in chosen.items() if f not in SHORT for c in v if ord(c)>255}
    han={c for v in chosen.values() for c in v if ord(c)>255}
    # Preserve all characters actually addressed by the stock foreign-language
    # strings, dynamic numeric formatting, alphabet and four controller symbols.
    protected=set(b'0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz')
    protected.update(map(ord,'ÙÚÛý'))
    for _,v in other.values():
        protected.update(v.encode('latin1'))
    for v in chosen.values():
        protected.update(ord(c) for c in v if ord(c)<=255)
    free=[i for i in range(0xa1,256) if i not in protected and i not in exe[0x949e0:0x97360]]
    first=[i for i in free if i not in table]
    codes=first+[i for i in free if i not in first]+[i for i in range(128,161) if i not in protected and i not in exe[0x949e0:0x97360]]
    if len(codes)<len(han):
        raise ValueError('Launcher character budget exceeded')
    mapping=dict(zip(sorted(pilot)+sorted(han-pilot),codes))
    originals=[]
    for code,mask in stock:
        if code not in protected:
            continue
        if code==32 and any(c==32 for c,_ in originals):
            continue
        originals.append((code,mask))
    masks=draw_han(FONT,sorted(han))
    for margin in (1,0):
        new=[]
        for c in sorted(han):
            mask=((0,)*12,)+masks[c]
            xs=[x for row in mask for x,v in enumerate(row) if v]
            if not xs:
                raise ValueError('Empty Chinese font glyph')
            if c not in pilot:
                lo=min(xs);hi=min(12,max(xs)+1+margin)
                mask=tuple(tuple(line[lo:hi]) for line in mask)
            new.append((mapping[c],mask))
        records=originals+new
        bands=arrange(records)
        if bands is not None:
            break
    if bands is None:
        raise ValueError('Localized launcher exceeds original texture')
    # Fill remaining space with unused original glyphs where available.
    present={c for c,_ in records}
    for code,mask in stock:
        if code in present or code in mapping.values() or len(records)>=224:
            continue
        candidate=arrange(records+[(code,mask)])
        if candidate is not None:
            records.append((code,mask))
            present.add(code)
            bands=candidate
    output=[0]*32768
    lookup=bytearray()
    for i,band in enumerate(bands):
        y=i*15
        output[y*256:(y+1)*256]=[MARK]*256
        x=0
        for _,code,bitmap in band:
            width=len(bitmap[0])
            lookup.append(code)
            for j,line in enumerate(bitmap):
                at=(y+j+1)*256+x
                output[at:at+width+2]=[MARK,*line,MARK]
            x+=width+1
    output[120*256:121*256]=[MARK]*256
    if len(lookup)>224:
        raise ValueError('Launcher lookup exceeds the stock table')
    lookup=lookup.ljust(225,b'\0')
    saved_sheet=bytearray(sheet)
    struct.pack_into('<32768H',saved_sheet,64,*output)
    saved_exe=bytearray(exe)
    saved_exe[TABLE:TABLE+225]=lookup
    # All English-owned literals have more than enough room individually. The
    # online and credits strings are shared with German; place those two in
    # the unused tail of the shortened English network notice.
    foreign_at={at for at,_ in other.values()}
    arena=None
    listing=[]
    reverse={k:c for c,k in mapping.items()}
    read_slots=slots(list(struct.unpack_from('<32768H',saved_sheet,64)),lookup)
    for before,after in ((stock,read_slots),(stock[::-1],read_slots[::-1])):
        left,right=dict(before),dict(after)
        for c in protected:
            if left.get(c)!=right.get(c):
                raise ValueError(f'Original launcher lookup changed for {c:02x}')
    if any(dict(read_slots).get(c)!=bitmap for c,bitmap in new):
        raise ValueError('Chinese launcher glyph verification failed')
    for f,(at,en) in english.items():
        zh=chosen[f]
        if en.count('%d')!=zh.count('%d') or [c for c in en if c in 'ÚÛÙý']!=[c for c in zh if c in 'ÚÛÙý']:
            raise ValueError('Missing capacity placeholder or controller symbol')
        blob=bytes(mapping.get(c,ord(c)) for c in zh)+b'\0'
        if at in foreign_at:
            where=arena
            if where is None or where+len(blob)>network_end:
                raise ValueError('Shared-literal reserve exceeded')
            arena+=len(blob)
            struct.pack_into('<I',saved_exe,f,BASE+where)
        else:
            where=at
            if len(blob)>len(en)+1:
                raise ValueError('Launcher text does not fit stock literal')
        saved_exe[where:where+len(blob)]=blob
        if f==START_FIELDS[0]:
            arena=where+len(blob)
            network_end=at+len(en)+1
        _,encoded=entry(saved_exe,f)
        if ''.join(reverse.get(ord(c),c) for c in encoded)!=zh:
            raise ValueError('English launcher text readback failed')
        listing.append(dict(field=hex(f),en=en,zh=zh))
    if {f:entry(saved_exe,f) for f in other}!=other:
        raise ValueError('Foreign-language pointer or literal changed')
    return bytes(saved_exe),bytes(saved_sheet),dict(strings=len(listing),han=len(han),table_slots=len(records),
                 preserved_foreign_fields=len(other),atlas=[256,128],entries=listing)
