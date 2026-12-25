"""SC3's launcher scans all atlas rows at the pitch measured from its first row."""
import struct

from sc3_startup import TABLE, WIDTH, HEIGHT, MARK, START, decode_atlas

HEIGHT_INK = 13


def game_rectangles(lbf, table):
    """Mirror SLUS_211.37 0x220210..0x22034c, including the one-row lookahead."""
    width,height=struct.unpack_from('<HH',lbf)
    if (width,height)!=(WIDTH,HEIGHT):raise ValueError('Unexpected launcher texture')
    pixels=struct.unpack_from(f'<{(len(lbf)-START)//2}H',lbf,START)
    marker=pixels[0]
    h=0
    while h<height and pixels[(h+1)*width+1]!=marker:h+=1
    if h>=height:raise ValueError('Missing first row separator')
    y=1
    cursor=0
    rectangles={}
    while pixels[(y+h)*width+1]==marker:
        if y+h>=height:raise ValueError('Row scanner escaped the texture')
        start=1
        for x in range(1,width):
            if pixels[y*width+x]!=marker:continue
            if cursor<len(table) and table[cursor]:
                code=table[cursor]
                if code not in rectangles:rectangles[code]=(start,y,x-start,h)
                cursor+=1
            start=x+1
        y+=h+1
    return rectangles


def fixed_startup(exe,lbf):
    old_table=exe[TABLE:TABLE+225]
    glyphs,_=decode_atlas(lbf,old_table)
    bands=[]
    normalized={}
    for code,rows in sorted(glyphs.items(),key=lambda p:(-len(p[1][0]),p[0])):
        width=len(rows[0])
        used=[i for i,row in enumerate(rows) if any(row)]
        bottom=max(used,default=0)+1
        shift=max(0,bottom-HEIGHT_INK)
        if any(any(row) for row in rows[:shift]):raise ValueError('Baseline shift would cut glyph ink')
        ink=tuple(rows[shift:bottom])
        normalized[code]=ink+((0,)*width,)*(HEIGHT_INK-len(ink))
        fits=[b for b in bands if b[0]+width+1<WIDTH]
        if fits:band=max(fits,key=lambda b:b[0])
        else:
            band=[0,[]]
            bands.append(band)
        band[0]+=width+1
        band[1].append(code)
    pitch=HEIGHT_INK+1
    if len(bands)*pitch>=HEIGHT:raise ValueError('Fixed-pitch atlas overflow')
    image=[0]*(WIDTH*HEIGHT)
    order=bytearray()
    for n,(_,codes) in enumerate(bands):
        y=n*pitch
        image[y*WIDTH:(y+1)*WIDTH]=[MARK]*WIDTH
        x=0
        for code in codes:
            rows=normalized[code]
            width=len(rows[0]);order.append(code)
            for i,row in enumerate(rows,1):
                p=(y+i)*WIDTH+x
                image[p:p+width+2]=[MARK,*row,MARK]
            x+=width+1
    end=len(bands)*pitch*WIDTH
    image[end:end+WIDTH]=[MARK]*WIDTH
    table=order.ljust(225,b'\0')
    updated=bytearray(lbf)
    struct.pack_into('<32768H',updated,START,*image)
    found=game_rectangles(updated,table)
    if found.keys()!=normalized.keys():raise ValueError('Runtime character table mismatch')
    for code,(x,y,w,h) in found.items():
        got=tuple(tuple(image[(y+k)*WIDTH+x:(y+k)*WIDTH+x+w]) for k in range(h))
        if got!=normalized[code]:raise ValueError(f'Runtime glyph mismatch: {code}')
    launch=bytearray(exe);launch[TABLE:TABLE+225]=table
    return bytes(launch),bytes(updated),dict(rows=len(bands),pitch=pitch,
        v002_runtime_codes=len(game_rectangles(lbf,old_table)),verified_codes=len(found))
