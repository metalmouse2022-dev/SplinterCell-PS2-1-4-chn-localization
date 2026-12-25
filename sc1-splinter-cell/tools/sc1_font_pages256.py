"""Pack the seven original PS2 game fonts and all Chinese glyphs on native-size textures."""
import hashlib
import struct

import numpy as np

from sc1_font import FONTS, glyph_rows, masks_for, token_glyph
from sc1_font_wide import (
    Atlas, COMMON_SHA, ENGINE_DIRECTORY, FONT_IDS, ORIGINAL_DIR, ORIGINAL_ENGINE_SIZE,
    ORIGINAL_UMD, TEXTURE, align, compact, export_table, integer, texture_object,
)


def fit(rows, x_gap, y_gap, gutters):
    unique=sorted(set(rows),key=lambda glyph:(-len(glyph),-len(glyph[0]) if glyph else 0,glyph))
    heights=np.zeros(256,dtype=np.int16)
    placements={}
    for glyph in unique:
        if not glyph or not glyph[0]:
            placements[glyph]=(0,0,0,0)
            continue
        width,height=len(glyph[0]),len(glyph)
        dx=x_gap if not gutters or any(r[-1] for r in glyph) else 0
        dy=y_gap if not gutters or any(glyph[-1]) else 0
        region=width+dx
        windows=np.lib.stride_tricks.sliding_window_view(heights,region)
        tops=windows.max(axis=1)
        y=int(tops.min())
        if y+height>256:
            return None
        candidates=np.flatnonzero(tops==y)
        x=int(candidates[windows[candidates].sum(axis=1).argmax()])
        placements[glyph]=(x,y,width,height)
        heights[x:x+region]=y+height+dy
    pixels=bytearray(256*256)
    for glyph,(x,y,w,h) in placements.items():
        for i,row in enumerate(glyph):
            if w:
                offset=(y+i)*256+x
                pixels[offset:offset+w]=row
    rects=[placements[g] for g in rows]
    # Preserve original filtering gutters where the native-size sheet has room.
    view=np.frombuffer(pixels,dtype=np.uint8).reshape(256,256)
    score=0
    for x,y,w,h in placements.values():
        if w and h:
            crop=view[max(0,y-1):min(256,y+h+1),max(0,x-1):min(256,x+w+1)]
            score+=int(np.count_nonzero(crop))-int(np.count_nonzero(view[y:y+h,x:x+w]))
    return score,pixels,rects


def guarded_layout(western,chinese):
    # GS draws can touch the texel immediately after the right or bottom UV.
    # Encode both guard edges into each Chinese stamp, including the corner.
    # The old Western width/ink/baseline stays fixed. Try the original height
    # first, then progressively trim only fully transparent bottom rows.
    marked=[tuple([*(r+b'\0' for r in glyph),bytes(len(glyph[0])+1)])
            for glyph in chinese]
    for crop in (0,1,2,4,32):
        cropped=[]
        for glyph in western:
            last=max((i+1 for i,row in enumerate(glyph) if any(row)),default=min(1,len(glyph)))
            cropped.append(glyph[:max(last,len(glyph)-crop)])
        group=cropped+marked
        layout=fit(group,0,0,False)
        if layout is None and crop==32:
            # On the largest Western font allow identical blank texels to
            # overlap. Use a bottom-left placement among all exact matches.
            layout=fit_exact(group)
        if layout is None:
            continue
        score,pixels,rects=layout
        for i,glyph in enumerate(chinese,len(western)):
            x,y,w,h=rects[i]
            rects[i]=(x,y,w-1,h-1)
        return pixels,rects,cropped+chinese
    raise ValueError('Cannot guard Chinese glyphs on the native page')


def fit_exact(rows):
    import cv2
    palette=np.array(sorted({v for glyph in rows for line in glyph for v in line}|{0}),np.uint8)
    rank=np.zeros(256,np.uint8)
    rank[palette]=np.arange(len(palette))
    patches={glyph:rank[np.array([list(line) for line in glyph],np.uint8)].astype(np.float32)
             for glyph in set(rows) if glyph and glyph[0]}
    positions={}
    canvas=np.zeros((256,256),np.float32)
    known=np.zeros_like(canvas)
    for glyph in sorted(patches,key=lambda g:(-patches[g].size,-len(g),g)):
        patch=patches[glyph]
        h,w=patch.shape
        ones=np.ones_like(patch)
        error=(cv2.matchTemplate(canvas**2,ones,cv2.TM_CCORR)
               + cv2.matchTemplate(known,patch**2,cv2.TM_CCORR)
               - 2*cv2.matchTemplate(canvas,patch,cv2.TM_CCORR))
        fits=np.argwhere(error<0.25)
        if not len(fits):
            return None
        scores=fits[:,0]+0.006*fits[:,1]
        y,x=map(int,fits[scores.argmin()])
        dest=canvas[y:y+h,x:x+w]
        occupied=known[y:y+h,x:x+w]
        if np.any((dest!=patch)&(occupied!=0)):
            raise ValueError('Glyph ink overlap')
        dest[:]=patch
        occupied[:]=1
        positions[glyph]=(x,y,w,h)
    return 0,palette[canvas.astype(np.uint8)].tobytes(),[positions.get(g,(0,0,0,0)) for g in rows]


def native_atlases(stock,mapping,guarded,render):
    chars=sorted(mapping,key=mapping.get)
    groups=[chars[p:p+256] for p in range(0,len(chars),256)]
    if len(groups)!=8 or len(groups[-1])>68:
        raise ValueError('Layout requires seven complete CJK pages and up to 68 last-page glyphs')
    # The sparse punctuation in page zero saves enough space for the original
    # full-height Title font. Original first-reference texture order is 1..7.
    group_order=((1,),(0,),(2,),(3,7),(4,),(5,),(6,))
    sheets=[]
    old_rects={}
    pages={}
    ink_by_page={}
    for i,((name,(table,end,ink)),bank) in enumerate(zip(FONTS.items(),group_order,strict=True)):
        w,h=struct.unpack_from('<II',stock,end)
        original=stock[end-w*h:end]
        rects=list(struct.iter_unpack('<4I',stock[table:table+4096]))
        western=[glyph_rows(original,rect) for rect in rects]
        chinese=[render(c,ink) for page in bank for c in groups[page]]
        rows=western+chinese
        if guarded:
            pixels,rects,rows=guarded_layout(western,chinese)
        else:
            best=None
            for gx,gy,edges in ((1,1,False),(1,1,True),(1,0,False),(0,1,False),
                                (1,0,True),(0,1,True),(0,0,False)):
                result=fit(rows,gx,gy,edges)
                if result is not None and (best is None or result[0]<best[0]):
                    best=result
                    if best[0]==0:
                        break
            if best is None:
                raise ValueError(f'Original {name} and Chinese page do not fit')
            score,pixels,rects=best
        if any(glyph_rows(pixels,r)!=g for r,g in zip(rects,rows,strict=True)):
            raise ValueError('Native atlas pixel mismatch: '+name)
        tex=TEXTURE+i
        old_rects[name]=rects[:256]
        begin=256
        for page in bank:
            length=len(groups[page])
            pages[page]=(tex,rects[begin:begin+length])
            ink_by_page[page]=ink
            begin+=length
        sheets.append(Atlas(name,tex,256,256,pixels,rects))
    return sheets,old_rects,pages,ink_by_page


def grow_pages256(stock,mapping,*,guarded=False,render=None):
    if hashlib.sha256(stock).hexdigest()!=COMMON_SHA or sorted(mapping.values())!=list(range(256,len(mapping)+256)):
        raise ValueError('Unexpected COMMON or CJK slots')
    if render is None:
        masks=masks_for(mapping)
        def render(char,ink):
            return token_glyph(char,12,ink,masks)
    sheets,old_rects,pages,ink_by_page=native_atlases(stock,mapping,guarded,render)
    exports=export_table(stock)
    appended=b''.join(compact(tex)+compact(len(rects))+b''.join(struct.pack('<4I',*r) for r in rects)
                      for index,(tex,rects) in sorted(pages.items()))
    arena=align(ORIGINAL_ENGINE_SIZE+128)
    edits=[]
    objects={}
    for (name,(table,end,ink)),font_id in zip(FONTS.items(),FONT_IDS,strict=True):
        start=table-6
        n,_,sz,_,p,q=exports[font_id]
        if n!=name or sz!=4111 or stock[start:start+2]!=b'\0\1':
            raise ValueError('Unexpected stock font object')
        first=stock[start+2:table]+b''.join(struct.pack('<4I',*r) for r in old_rects[name])
        payload=b'\0'+compact(1+len(pages))+first+appended+stock[table+4096:start+sz]
        edits.extend(((start,start+sz,payload),(p,q,compact(len(payload))+compact(arena))))
        objects[font_id]=(start,arena,len(payload))
        arena=align(arena+len(payload))
    for atlas in sheets:
        p,q=exports[atlas.tex][-2:]
        a,b,payload=texture_object(stock,exports[atlas.tex],arena,atlas)
        edits.extend(((a,b,payload),(p,q,compact(len(payload))+compact(arena))))
        objects[atlas.tex]=(a,arena,len(payload))
        engine_length=arena+len(payload)
        arena=align(engine_length)
    vdir=align(ORIGINAL_DIR+engine_length)
    total=vdir+ORIGINAL_UMD-ORIGINAL_DIR
    edits.extend(((0,4,struct.pack('<I',total)),(15,23,struct.pack('<II',vdir,total)),
                  (ENGINE_DIRECTORY,ENGINE_DIRECTORY+8,struct.pack('<II',ORIGINAL_DIR,engine_length))))
    edits.sort()
    buf=[]
    p=0
    for a,b,payload in edits:
        if a<p:
            raise ValueError('Overlapping native atlas edits')
        buf.extend((stock[p:a],payload))
        p=b
    raw=b''.join(buf)+stock[p:]
    def moved(p):
        return p+sum(len(v)-(b-a) for a,b,v in edits if b<=p)
    current=export_table(raw)
    by_tex={}
    trims={}
    for atlas in sheets:
        a,virtual,sz=objects[atlas.tex]
        end=moved(a)+sz-10
        begin=end-65536
        if (current[atlas.tex][2:4]!=(sz,virtual) or raw[end:end+10]!=struct.pack('<II2B',256,256,8,8)
                or struct.unpack_from('<I',raw,begin-len(compact(65536))-4)[0]!=virtual+sz-10):
            raise ValueError('Texture metadata mismatch')
        by_tex[atlas.tex]=memoryview(raw)[begin:end]
    expected=list(sorted(mapping,key=mapping.get))
    for (name,(table,oldend,ink)),font_id in zip(FONTS.items(),FONT_IDS,strict=True):
        a,virtual,sz=objects[font_id]
        begin=moved(a)
        cnt,p=integer(raw,begin+1)
        if current[font_id][2:4]!=(sz,virtual) or cnt!=len(pages)+1:
            raise ValueError('Wrong native UFont export')
        total_cjk=0
        for index in range(cnt):
            tex,p=integer(raw,p)
            count,p=integer(raw,p)
            rects=list(struct.iter_unpack('<4I',raw[p:p+16*count]))
            p+=16*count
            if index==0:
                w,h=struct.unpack_from('<II',stock,oldend)
                western=stock[oldend-w*h:oldend]
                stock_rects=struct.iter_unpack('<4I',stock[table:table+4096])
                if count!=256:
                    raise ValueError('Western page length changed')
                reduced=[]
                for r,r0 in zip(rects,stock_rects,strict=True):
                    source=glyph_rows(western,r0)
                    stored=glyph_rows(by_tex[tex],r)
                    if (r[2]!=r0[2] or r[3]>r0[3] or stored!=source[:len(stored)]
                            or any(any(row) for row in source[len(stored):])):
                        raise ValueError('Western ink, width or controller icon changed')
                    if r0[3]>r[3]:
                        reduced.append(r0[3]-r[3])
                trims[name]={'slots':len(reduced),'max_blank_rows':max(reduced,default=0)}
            else:
                if (tex,rects)!=pages[index-1]:
                    raise ValueError('Chinese page binding differs')
                # All fonts share each Chinese UV table. Read first font's
                # glyphs through the actual texture refs once.
                if font_id==FONT_IDS[0]:
                    color=ink_by_page[index-1]
                    for i,r in enumerate(rects):
                        ch=expected[total_cjk+i]
                        if glyph_rows(by_tex[tex],r)!=render(ch,color):
                            raise ValueError('Chinese glyph pixels changed: '+ch)
                        if guarded:
                            x,y,w,h=r
                            check=by_tex[tex]
                            if (x+w>=256 or y+h>=256 or
                                    any(check[(y+h)*256+x:(y+h)*256+x+w+1]) or
                                    any(check[(y+i)*256+x+w] for i in range(h))):
                                raise ValueError('Chinese texture gutter contains ink: '+ch)
                total_cjk+=count
        if total_cjk!=len(mapping) or raw[p:begin+sz]!=stock[table+4096:table+4096+9]:
            raise ValueError('UFont tail or Chinese count mismatch')
    return raw,dict(glyphs=len(mapping),fonts=7,pages_per_font=1+len(pages),texture=[256,256],
                    textures={atlas.name:[256,256] for atlas in sheets},source_bytes=len(stock),
                    raw_bytes=len(raw),virtual_dir=vdir,virtual_umd_size=total,
                    virtual_engine_size=engine_length,legacy_bitmaps_verified=7*256,
                    guarded=guarded,trimmed_blank_rows=trims,
                    cjk_page_textures=[pages[i][0] for i in range(len(pages))])
