"""One compact three-page text font for SC3's single-player UI."""
import struct
from functools import lru_cache
from PIL import Image
from sc3_inventory import inventory
from sc3_full_font import serialize_sheet
from sc3_magma_font import Font,NAMES
from sc3_texture_catalog import tables,fix_package
from sc3_pilot_resources import read_loc
from build_scda_trimmed_font_probe import place_glyphs,native_glyphs
from build_scda_font_capacity import original_uv, box
from build_scda_glyph_probe import GLYPH
from build_sc3_pilot import FONT

DIMS=(256,256)
CANON,SECONDARY=NAMES

def binding(name):
    return struct.pack('<I',len(name))+name

def glyph_pixels(font,rasters,rec):
    code,w,h,dx,dy,advance,*uv=GLYPH.unpack(rec)
    page=int(uv[0])
    sw,sh=font.sheets[page].dims
    rect=tuple(round((p-page)*d) for p,d in zip(uv,(sw,sh,sw,sh)))
    if rect[2]-rect[0]!=w+1 or rect[3]-rect[1]!=h+1:
        raise ValueError('Unexpected Chinese UV geometry')
    alpha=font.sheets[page].trailer[15::4]
    return bytes(255 if alpha[n] else 0 for n in rasters[page].crop(rect).tobytes())


class SmallFonts:
    def __init__(self,stock,tm,source_rows):
        self.stock=stock
        self.base=Font(stock,CANON)
        self.bios=Font(stock,SECONDARY)
        self.protected=[[0]*256 for _ in self.base.sheets]
        for p,s in enumerate(self.base.sheets):
            raster=s.raster().tobytes();w,h=s.dims
            alpha=s.trailer[15::4]
            for y in range(h):
                self.protected[p][y]=sum(1<<x for x in range(w) if alpha[raster[y*w+x]])
        for rec in self.base.records:
            page=int(GLYPH.unpack(rec)[6])
            _,left,top,right,bottom=box(rec,self.base.sheets[page].dims,3)
            left=max(0,left-1)
            bits=((1<<(right+1-left))-1)<<left
            for y in range(max(0,top-1),bottom+1):
                self.protected[page][y]|=bits
        self.package=tables(stock)
        self.tm=tm
        self.sources=source_rows
        chars=sorted({ord(ch) for text in tm.values() for ch in text if ord(ch)>255})
        # Keep punctuation and its line-breaking behavior. Use adjacent CJK
        # codes for Han so the engine still classifies them as ideographs.
        han=[c for c in chars if 0x3400<=c<=0x9fff]
        self.mapping={c:c for c in chars}
        self.mapping.update({c:0x4e00+i for i,c in enumerate(han)})
        if len(set(self.mapping.values()))!=len(chars):
            raise ValueError('Compact code range collision')
        self.inverse={v:k for k,v in self.mapping.items()}
        self.drawn={g.code:g for g in native_glyphs(FONT,chars)}

    @lru_cache(maxsize=4)
    def font_bytes(self,codes):
        original=self.base
        glyphs=[self.drawn[c] for c in codes]
        loc=place_glyphs(glyphs,self.protected)
        rasters=[]
        for sheet in original.sheets:
            img=Image.new('L',DIMS,sheet.trailer[15::4].index(0))
            img.paste(sheet.raster(),(0,0))
            rasters.append(img)
        records=[]
        for r in original.records:
            page=int(GLYPH.unpack(r)[6])
            records.append(original_uv(r,original.sheets[page].dims,DIMS))
        rows={h:r.copy() for h,r in original.rows.items()}
        for g in glyphs:
            p,x,y=loc[g.code]
            code=self.mapping[g.code]
            row=rows.setdefault(code>>8,[0]*256)
            row[code&255]=len(records)
            records.append(GLYPH.pack(code,g.width-1,g.height-1,g.left,12-g.top,12,
                p+x/256,p+y/256,p+(x+g.width)/256,p+(y+g.height)/256))
            alpha=original.sheets[p].trailer[15::4]
            ink=(alpha.index(0),alpha.index(max(alpha)))
            pix=bytes(ink[bool(v)] for v in g.pixels)
            rasters[p].paste(Image.frombytes('L',(g.width,g.height),pix),(x,y))
        raw=bytearray(original.raw[:88])+struct.pack('<H',len(records))+b''.join(records)
        for h in range(256):
            raw.append(int(h in rows))
            if h in rows:raw.extend(struct.pack('<256H',*rows[h]))
        footer=bytearray(original.footer)
        struct.pack_into('<6H',footer,9,*(DIMS*3))
        textures=bytearray()
        shift=0
        for s,im in zip(original.sheets,rasters,strict=True):
            data,shift=serialize_sheet(s,im,shift);textures.extend(data)
        return raw+footer,textures

    def rebuild(self,plain,locations):
        dst=bytearray(plain)
        sizes,found=inventory(plain)
        if len(found)!=len(locations)*5:raise ValueError('Unbalanced five-language records')
        codes=set()
        english=[]
        for (at,size,_,rows),l in zip(found[:len(locations)],locations,strict=True):
            rr=self.sources[l['digest']]
            if [(s,k,val) for s,k,_,val in rows]!=[(s,k,self.tm.get(v,v)) for s,k,v in rr]:
                raise ValueError('Localized values disagree with the accepted ledger')
            original=plain[at:at+size]
            pool_at,_=read_loc(original)
            pos=at+pool_at+4
            for _,_,_,val in rows:
                codes.update(ord(ch) for ch in val if ord(ch)>255)
                encoded=val.translate(self.mapping).encode('utf-16-le')
                if len(encoded)!=len(val.encode('utf-16-le')):raise ValueError('UTF-16 size changed')
                dst[pos:pos+len(encoded)]=encoded
                pos+=len(encoded)
            if pos!=at+size:raise ValueError('LOC pool overrun')
            english.append((at,size,rr))
        last_loc=max(at+size for at,size,_ in english)
        present={n:Font(plain,n) for n in NAMES}
        primary=present[CANON];secondary=present[SECONDARY]
        if last_loc>primary.start:raise ValueError('Unexpected LOC after font data')
        actual=tuple(GLYPH.unpack(r)[0] for r in primary.records[224:])
        if actual!=tuple(sorted(codes)):raise ValueError('Mismatch between v003 LOC and font coverage')
        mft,tex=self.font_bytes(actual)
        if len(mft)>=65536:raise ValueError('Compact font size too large')
        # Reuse the first expanded font's address, and restore the other stock entry.
        struct.pack_into('<II',dst,primary.entry,primary.virtual,len(mft))
        struct.pack_into('<II',dst,secondary.entry,self.bios.virtual,len(self.bios.raw))
        struct.pack_into('<I',dst,8,primary.virtual+len(mft))
        z=tables(plain);old=self.package
        if old[-2]!=z[-2] or len(old[-1])!=len(z[-1]):raise ValueError('Different UTX package')
        if plain[z[1]-(z[4]-z[3]):z[1]]!=self.stock[old[1]-(old[4]-old[3]):old[1]]:
            raise ValueError('UTX imports differ')
        for a,b in zip(old[-1],z[-1],strict=True):
            name=old[-2][a.name]
            if (a.prefix,a.name,a.flags)!=(b.prefix,b.name,b.flags):
                raise ValueError('Unexpected change to the texture registration')
            if not name.startswith((b'Bios_Three_Regular_',b'Prototype_Regular_')) and a!=b:
                raise ValueError('Unrelated texture export differs')
        if last_loc>z[0]:raise ValueError('UTX unexpectedly precedes localized values')
        struct.pack_into('<II',dst,z[5],*struct.unpack_from('<II',self.stock,old[5]))
        old_binding=binding(SECONDARY);new_binding=binding(CANON)
        tail=plain[secondary.sheets[-1].end:]
        if not tail.count(old_binding):raise ValueError('No verified Magma secondary bindings')
        alternate=self.stock[self.bios.start:self.bios.sheets[-1].end]
        for begin,end,data in sorted([
            (z[0],z[2],self.stock[old[0]:old[2]]),
            (primary.start,primary.sheets[-1].end,mft+tex),
            (secondary.start,secondary.sheets[-1].end,alternate),
            (secondary.sheets[-1].end,len(plain),tail.replace(old_binding,new_binding))],reverse=True):
            dst[begin:end]=data
        fixed,exports=fix_package(self.stock,dst,permit_stock_pages=True)
        new=Font(fixed,CANON);bios=Font(fixed,SECONDARY)
        if fixed[bios.start:bios.sheets[-1].end]!=alternate or any(s.dims!=DIMS for s in new.sheets):
            raise ValueError('Unexpected font pages')
        if fixed[bios.sheets[-1].end:]!=tail.replace(old_binding,new_binding):
            raise ValueError('Unrelated UI record changed')
        if len(new.records)!=224+len(actual):raise ValueError('Font count mismatch')
        after=[s.raster() for s in new.sheets]
        before=[s.raster() for s in primary.sheets]
        for i,sheet in enumerate(self.base.sheets):
            old_img=sheet.raster()
            for y in range(sheet.dims[1]):
                for x in range(sheet.dims[0]):
                    if self.protected[i][y]&(1<<x) and old_img.getpixel((x,y))!=after[i].getpixel((x,y)):
                        raise ValueError('Protected stock font raster changed')
        for i,r in enumerate(self.base.records):
            p=int(GLYPH.unpack(r)[6])
            if new.records[i]!=original_uv(r,self.base.sheets[p].dims,DIMS):
                raise ValueError('Stock metrics changed')
        for i,c in enumerate(actual,224):
            r=new.records[i];old_rec=primary.records[i]
            if GLYPH.unpack(r)[0]!=self.mapping[c] or r[2:7]!=old_rec[2:7]:
                raise ValueError('Compact lookup or metrics differ')
            if glyph_pixels(new,after,r)!=glyph_pixels(primary,before,old_rec):
                raise ValueError(f'Visible glyph changed: U+{c:04X}')
        for at,size,rr in english:
            actual_rows=read_loc(fixed[at:at+size])[1]
            if [(s,k,t.translate(self.inverse)) for s,k,_,t in actual_rows]!=[(s,k,self.tm.get(t,t)) for s,k,t in rr]:
                raise ValueError('Visible text changed in final resource')
        for at,size,_,_ in found[len(english):]:
            if fixed[at:at+size]!=plain[at:at+size]:raise ValueError('Non-English text changed')
        return fixed,dict(codes=len(codes),compact_font_bytes=len(new.raw),stock_secondary_bytes=len(bios.raw),
                          page_bytes=[len(s.pixels) for s in new.sheets],rebound_labels=tail.count(old_binding),
                          texture_exports=exports)
