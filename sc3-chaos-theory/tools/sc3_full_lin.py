"""Rebuild and validate a full English LIN using SC3's native LOC and font formats."""
import struct

from sc3_inventory import directory_entries, decode, number, sha
from sc3_pilot_resources import read_loc
from sc3_full_font import expanded, verify
from sc3_magma_font import Font, NAMES
from build_scda_glyph_probe import pack_lin
from build_scda_font_capacity import verify_lin
from sc3_text_id import source_reference


def translated_loc(raw, english, replacements):
    pool_count,rows=read_loc(raw)
    if [(s,k,source_reference(t)) for s,k,_,t in rows] != [tuple(row) for row in english]:
        raise ValueError('Extracted LOC no longer matches its ledger')
    header=bytearray(raw[:pool_count+4])
    pool=bytearray()
    expected=[]
    for (section,key,idx,source),target in zip(rows,replacements,strict=True):
        encoded=target.encode('utf-16-le')
        struct.pack_into('<I',header,idx,len(encoded)//2)
        pool.extend(encoded)
        expected.append((section,key,target))
    struct.pack_into('<I',header,pool_count,len(pool)//2)
    packed=header+pool
    if [(s,k,t) for s,k,_,t in read_loc(packed)[1]]!=expected:
        raise ValueError('Rebuilt LOC cannot reproduce the expected text')
    return bytes(packed)


class Localizer:
    def __init__(self, sources, translations):
        self.sources=sources
        self.translations=translations
        self.blobs={}
        self.code_lists={}

    def translate(self,digest,raw):
        if digest not in self.blobs:
            rr=self.sources[digest]
            targets=[self.translations.get((digest,i),v) for i,(_,_,v) in enumerate(rr)]
            self.code_lists[digest]=set(ord(c) for t in targets for c in t if ord(c)>255)
            self.blobs[digest]=translated_loc(raw,rr,targets)
        return self.blobs[digest]

    def rebuild(self,stock,locations):
        common=decode(stock)
        directory=directory_entries(common)
        revised=bytearray(common)
        edits=[]
        tracked=set()
        codes=set()
        arena=number(common,8)
        for loc in locations:
            start,size,h=loc['at'],loc['size'],loc['digest']
            raw=common[start:start+size]
            if sha(raw)!=h:raise ValueError('Wrong stock LOC')
            block=self.translate(h,raw)
            codes.update(self.code_lists[h])
            edits.append((start,start+size,block,'LOC',h))
            for name in loc['names']:
                path=fr'DataPSX2\System\Localization\{name}_int.loc'.encode()
                if path in tracked:continue
                tracked.add(path)
                off=directory[path]
                if number(common,off+4)!=size:raise ValueError('Wrong LOC directory binding')
                if len(block)>size:
                    address=(arena+15)&~15
                    struct.pack_into('<I',revised,off,address)
                    arena=address+len(block)
                struct.pack_into('<I',revised,off+4,len(block))
        codes=sorted(codes)
        fonts={}
        for name in NAMES:
            old=Font(common,name)
            mft,tex=expanded(old,codes)
            address=(arena+15)&~15
            struct.pack_into('<II',revised,old.entry,address,len(mft))
            arena=address+len(mft)
            edits.extend([(old.start,old.start+len(old.raw),mft,'MFT',name),
                          (old.sheets[0].start,old.sheets[-1].end,tex,'texture',name)])
            fonts[name]=old
        struct.pack_into('<I',revised,8,arena)
        end=0
        pieces=[]
        for start,stop,blob,kind,identity in sorted(edits,key=lambda e:e[0]):
            if start<end or stop>len(common):raise ValueError('Overlapping or invalid edit')
            pieces.extend((revised[end:start],blob))
            end=stop
        pieces.append(revised[end:])
        new=b''.join(pieces)
        packed=pack_lin(stock,new)
        readback=verify_lin(stock,packed,new)
        # Independently reopen each English block from its physical location
        # after applying all length deltas. Everything in between is stock.
        shift=0
        for start,stop,blob,kind,identity in sorted(edits,key=lambda e:e[0]):
            if kind=='LOC' and readback[start+shift:start+shift+len(blob)]!=self.blobs[identity]:
                raise ValueError('Embedded translated LOC changed after compression')
            shift+=len(blob)-(stop-start)
        extents={}
        for name,old in fonts.items():
            saved=Font(readback,name)
            verify(old,saved,codes)
            extents[name.decode()]=[s.dims for s in saved.sheets]
        return packed,dict(original_bytes=len(stock),bytes=len(packed),sha256=sha(packed),
                           english_copies=len(locations),added_codes=len(codes),font_pages=extents)
