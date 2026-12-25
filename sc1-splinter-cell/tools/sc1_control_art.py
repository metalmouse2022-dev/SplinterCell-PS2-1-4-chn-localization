"""Localize the English begin/load/disconnected-pad bitmaps in SC_N.IMG."""
import hashlib
import struct
import zlib

from PIL import Image, ImageDraw, ImageFont

from sc1_disc import ROOT, catalog
from sc1_repack import padded_stream
from sc1_startup import CARD_FONT, LOADING, fit_zlib, make_bitmap
from sc1_font import FONT


PATH = 'NTSC/LE_CLEAR/'
SOURCES = {
    'EN_BEGIN.FBZ': '075e33ac6e2d23d30beaefc6a006fcc241f6b408f4bb15c4ce8588fa8945d2a8',
    'EN_LOADING.FBZ': '31c03773267e90c30be758ba442257cb885cfb836b4279fe4144fde670f1ed12',
    'EN_PAD.FBZ': 'eb48bb3cbf38c9a62b1cd78ca8d39f288e919ca72b813e52f5a2d0ad9d3bccb0',
}
LINES = {
    'EN_BEGIN.FBZ': ['按', '键开始'],
    'EN_LOADING.FBZ': ['载入中'],
    'EN_PAD.FBZ': ['DUALSHOCK®2 模拟控制器已断开。', '请将控制器重新接入 1 号端口，', '然后按 START 键继续。'],
}


def begin_label(image):
    icon = image.crop((132,17,162,43)).tobytes()
    for box in ((61,24,132,36),(163,24,256,36)):
        image.paste((0,0,0,0),box)
    font = ImageFont.truetype(str(FONT),12)
    for text, x in zip(LINES['EN_BEGIN.FBZ'], (119,163), strict=True):
        mask=Image.new('1',(64,20))
        ImageDraw.Draw(mask).text((0,0),text,fill=1,font=font)
        mask=mask.crop(mask.getbbox())
        image.paste((161,173,151,127),(x,30-mask.height//2),mask)
    if image.crop((132,17,162,43)).tobytes()!=icon:
        raise ValueError('The original cross button artwork was touched')


def pad_label(image):
    # Row 111 is below the stock text and above the lower rounded border.
    # Reuse its exact paper colors across each column of the original panel.
    paper=image.crop((12,111,308,112))
    image.paste(paper.resize((296,99),Image.Resampling.NEAREST),(12,14))
    font=ImageFont.truetype(str(CARD_FONT),17)
    draw=ImageDraw.Draw(image)
    for text, center in zip(LINES['EN_PAD.FBZ'],(36,64,92),strict=True):
        left,top,right,bottom=draw.textbbox((0,0),text,font=font)
        if right-left>292:
            raise ValueError('Pad prompt exceeds its stock text panel')
        draw.text(((320-left-right)//2,center-(top+bottom)//2),text,font=font,
                  fill=(38,42,33,255))


def bitmap(file, source):
    if hashlib.sha256(source).hexdigest()!=SOURCES[file]:
        raise ValueError('Unexpected original button/pad artwork: '+file)
    if file=='EN_LOADING.FBZ':
        return make_bitmap(LOADING,source)
    size,stored,w,h,depth=struct.unpack_from('<IIHHI',source)
    original=zlib.decompress(source[16:])
    if depth!=32 or size!=w*h*4 or len(original)!=size or len(source)!=stored+16:
        raise ValueError('Invalid FBZ container: '+file)
    image=Image.frombytes('RGBA',(w,h),original)
    (begin_label if file=='EN_BEGIN.FBZ' else pad_label)(image)
    raw=image.tobytes()
    body=zlib.compress(raw,9)
    slack=stored-len(body)
    if slack>=24 or slack==0:
        body=padded_stream(body,slack)
    else:
        body=fit_zlib(raw,stored)
    decoder=zlib.decompressobj()
    if (len(body)!=stored or decoder.decompress(body)!=raw or not decoder.eof
            or decoder.unused_data or raw==original):
        raise ValueError('FBZ re-open mismatch: '+file)
    return source[:16]+body


def controls_patches(disc):
    entry=disc.files['SC_N.IMG']
    read=lambda off,n: disc.read(entry.offset+off,n)
    files=catalog(read,entry.size)
    writes=[]
    report=[]
    for file in SOURCES:
        path=PATH+file
        mem=files[path]
        if mem.compressed or mem.size!=mem.raw_size:
            raise ValueError('Unexpected IMG-level compression: '+path)
        out=bitmap(file,read(mem.offset,mem.size))
        writes.append((entry.offset+mem.offset,out))
        report.append(dict(path=path,offset=entry.offset+mem.offset,size=len(out),
                           source_sha256=SOURCES[file],sha256=hashlib.sha256(out).hexdigest(),
                           lines=LINES[file]))
    return sorted(writes),report


if __name__=='__main__':
    from sc1_disc import stock_disc
    with stock_disc() as disc:
        writes,report=controls_patches(disc)
        sheet=Image.new('RGB',(365,265),(40,44,39))
        for (offset,out),y in zip(writes,(12,68,125),strict=True):
            _,_,width,height,_=struct.unpack_from('<IIHHI',out)
            image=Image.frombytes('RGBA',(width,height),zlib.decompress(out[16:]))
            alpha=image.getchannel('A').point(lambda v:min(255,v*2))
            box=alpha.getbbox()
            if width==320:
                sheet.paste(image.convert('RGB'),((365-width)//2,y))
            else:
                display=Image.new('RGB',image.size,'black')
                display.paste(image.convert('RGB'),mask=alpha)
                item=display.crop(box)
                sheet.paste(item,((365-item.width)//2,y))
        dest=ROOT/'work/art/中文操作画面.png'
        dest.parent.mkdir(exist_ok=True,parents=True)
        sheet.save(dest)
    print([(row['path'],row['size']) for row in report])
