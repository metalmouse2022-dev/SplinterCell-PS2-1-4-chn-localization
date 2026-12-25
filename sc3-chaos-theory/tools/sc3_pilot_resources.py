"""Build the menu and lighthouse resources for SLUS-21137 v1.02."""
import hashlib
import struct

from build_scda_font_capacity import glyph_masks, verify_lin
from build_scda_glyph_probe import pack_lin
from build_scda_playtest_iso import decode
from scda_full_loc import directory_entries
from sc3_magma_font import Font, NAMES, grow, verify_font
from sc3_lin_compression import fit_original_slot

MENU = r'System\menu.lin'
LIGHT = r'System\01_lighthouse_a.lin'
# Offsets in the common section, from the original English loader records.
RESOURCES = {
    'PreGameMenus': ('bc83d90f2ac7a42e9db2dd92fb8597598a537b522960e0c8292b809ca52e89e1',
                     {MENU: (0x40bd72,0x4158c4), LIGHT: (0x40a771,)}),
    'P_01_Lighthouse_A': ('3456a4c30fcb597dcf35d152b21cffe2cb1b2cd1bc8fdf6b3cc9e55f6a744be8',
                          {LIGHT: (0x415fb5,)}),
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def number(data, at):
    return struct.unpack_from('<I',data,at)[0]


def name_at(raw, pos):
    size = number(raw,pos)
    end = pos+4+size
    if not 0<size<=320 or size%2 or end>len(raw):
        raise ValueError('Invalid UTF-16 section or key')
    return raw[pos+4:end].decode('utf-16-le'), end


def read_loc(raw):
    keys=[]
    pos=4
    for _ in range(number(raw,0)):
        section,pos=name_at(raw,pos)
        count=number(raw,pos)
        pos+=4
        for _ in range(count):
            length_at=pos
            length=number(raw,pos)
            key,pos=name_at(raw,pos+4)
            keys.append((section,key,length_at,length))
    size_at=pos
    if number(raw,pos)!=sum(length for _,_,_,length in keys):
        raise ValueError('LOC length sum mismatch')
    pos+=4
    rows=[]
    for section,key,length_at,length in keys:
        end=pos+2*length
        rows.append((section,key,length_at,raw[pos:end].decode('utf-16-le')))
        pos=end
    if pos!=len(raw):
        raise ValueError('LOC size does not match the resource directory')
    return size_at,rows


def localize(raw, targets):
    size_at,rows=read_loc(raw)
    header=bytearray(raw[:size_at+4])
    pool=bytearray()
    seen=set()
    expected=[]
    for section,key,at,en in rows:
        zh=en
        if (section,key) in targets:
            row=targets[section,key]
            if en!=row['en']:
                raise ValueError(f'Unexpected original text {section}/{key}')
            zh=row['zh']
            seen.add((section,key))
        expected.append((section,key,zh))
        encoded=zh.encode('utf-16-le')
        struct.pack_into('<I',header,at,len(encoded)//2)
        pool.extend(encoded)
    if seen!=targets.keys():
        raise ValueError('Missing requested LOC key')
    struct.pack_into('<I',header,size_at,len(pool)//2)
    result=header+pool
    if [(s,k,v) for s,k,_,v in read_loc(result)[1]]!=expected:
        raise ValueError('Changed value or neighboring LOC row failed readback')
    return result


def build_member(stock, member, ledger, font_path):
    common=decode(stock)
    dirs=directory_entries(common)
    staged=bytearray(common)
    edits=[]
    chars=set()
    changes={}
    for name,(fingerprint,locations) in RESOURCES.items():
        if member not in locations:
            continue
        targets={(r['section'],r['key']):r for r in ledger if r['resource']==name}
        idx=dirs[fr'DataPSX2\System\Localization\{name}_int.loc'.encode()]
        size=number(common,idx+4)
        for start in locations[member]:
            raw=common[start:start+size]
            if sha(raw)!=fingerprint:
                raise ValueError(f'Stock LOC fingerprint mismatch: {name}')
            saved=localize(raw,targets)
            if len(saved)>len(raw):
                raise ValueError('Pilot LOC needs more virtual space than its original slot')
            edits.append((start,start+size,saved))
        struct.pack_into('<I',staged,idx+4,len(saved))
        changes[name]={'copies':len(locations[member]),'translated_rows_per_copy':len(targets)}
        chars.update(c for r in targets.values() for c in r['zh'] if ord(c)>255)
    chars=''.join(sorted(chars))
    masks=glyph_masks(font_path,chars)
    arena=number(staged,8)
    fonts={}
    for name in NAMES:
        font=Font(common,name)
        if len(font.records)!=224:
            raise ValueError('Unexpected stock MFT')
        mft,tex=grow(font,chars,masks)
        address=(arena+15)&~15
        arena=address+len(mft)
        struct.pack_into('<II',staged,font.entry,address,len(mft))
        edits.append((font.start,font.start+len(font.raw),mft))
        sheet=font.sheets[-1]
        edits.append((sheet.start,sheet.end,tex))
        fonts[name]=font
    struct.pack_into('<I',staged,8,arena)
    end=len(staged)
    for start,stop,blob in sorted(edits,reverse=True):
        if not 0<=start<stop<=end:
            raise ValueError('Overlapping resource edits')
        staged[start:stop]=blob
        end=start
    packed=fit_original_slot(stock,pack_lin(stock,staged))
    loaded=verify_lin(stock,packed,staged)
    font_report={}
    for name,original in fonts.items():
        new=Font(loaded,name)
        verify_font(original,new,chars,masks)
        font_report[name.decode()]={'glyphs':len(new.records),'pages':[s.dims for s in new.sheets]}
    # Reopen at relocated physical offsets using the rebuilt directory length.
    for name,(_,locations) in RESOURCES.items():
        for pos in locations.get(member,()):
            moved=pos+sum(len(buf)-(stop-start) for start,stop,buf in edits if stop<=pos)
            path=fr'DataPSX2\System\Localization\{name}_int.loc'.encode()
            size=number(loaded,directory_entries(loaded)[path]+4)
            lookup={(s,k):value for s,k,_,value in read_loc(loaded[moved:moved+size])[1]}
            for row in ledger:
                if row['resource']==name and lookup[row['section'],row['key']]!=row['zh']:
                    raise ValueError('Embedded LOC value mismatch')
    return packed,dict(resources=changes,extra_glyphs=len(chars),fonts=font_report,
                       original_bytes=len(stock),bytes=len(packed),sha256=sha(packed))
