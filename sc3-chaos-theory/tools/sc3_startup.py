"""Translate the US startup launcher strings and the marker-delimited INITIAL.LBF atlas."""
import re
import struct
from sc3_inventory import ROOT, PILOT, jsonl
from build_sc3_pilot import FONT
from scda_startup_text import decode_atlas, draw_han, MARK, WIDTH, HEIGHT, START

TABLE=0xdc050
END=0xe9c79
ACCESS="正在读取插槽1的PS2记忆卡(8MB)。\n请勿拔卡或拔手柄，\n请勿重启或关机。"
ONLINE="保存联网设置可能另需94KB。"
CARD="请插入至少有%dKB可用空间的\nPS2记忆卡(8MB)"
NO_CARD="插槽1未插入PS2记忆卡(8MB)。\n\n"+ONLINE+"\n\n要保存游戏，"+CARD+"。"
FULL="插槽1的PS2记忆卡(8MB)\n可用空间不足。\n\n"+ONLINE+"\n\n"+CARD+"，\n或用主机浏览器清理空间。"
PROFILE="插槽1的PS2记忆卡(8MB)\n空间不足，无法新建档案。\n\n"+ONLINE+"\n\n"+CARD+"，\n或用主机浏览器清理空间，\n也可使用已有档案继续。"
PAD="端口1的DUALSHOCK®2手柄已断开。\n请重新接入端口1，按START继续。"
NET="未检测到PS2网络适配器\n%s。\n\n无法联网，仅可进入教学。"
TEXT={
 0xe5bd0:'载入中...',0xe5c0d:'游戏模式',
 0xe5c49:'© 2005 Ubisoft Entertainment. 版权所有。\nSam Fisher、Splinter Cell、Splinter Cell Chaos Theory、\nSoldier Icon、Ubisoft、ubi.com及Ubisoft标志\n为Ubisoft Entertainment在美国等地的商标。',
 0xe6156:ACCESS,0xe6397:ACCESS,0xe6782:'在线多人游戏',0xe67d2:'单人 / 合作',
 0xe682a:'重试',0xe685d:'取消',0xe6885:'继续',
 0xe68ba:NET%'(以太网/调制解调器)',0xe6ab6:NET%'(以太网)',
 0xe6def:'ESRB提示\n联网时游戏体验可能有变化。',0xe6eb3:'联网时游戏体验可能有变化。\n',
 0xe6fcf:'演示',0xe6fd4:'按START开始。',0xe709d:'选择',0xe70d1:'返回',
 0xe70f6:PAD,0xe7352:PAD,0xe7676:NO_CARD,0xe7a80:NO_CARD,
 0xe815c:FULL,0xe85f1:FULL,0xe8dc6:PROFILE,0xe932b:PROFILE,
}

def pack_startup(exe,lbf,targets):
    old_atlas,_=decode_atlas(lbf,exe[TABLE:TABLE+225])
    needed=set()
    edits=[]
    for m in re.finditer(b'[^\0]+\0',exe[0xe5bd0:END]):
        pos=0xe5bd0+m.start()
        source=m.group()[:-1]
        if pos not in targets:
            needed.update(source)
        else:
            target=targets[pos]
            if re.findall(rb'%[a-z]',source)!=[x.encode() for x in re.findall(r'%[a-z]',target)]:
                raise ValueError('Startup placeholder changed')
            edits.append((pos,source,target))
            needed.update(ord(c) for c in target if ord(c)<=255)
    if len(edits)!=len(targets):raise ValueError('Unexpected startup string extent')
    needed.update(b'0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz')
    needed={b for b in needed if b in old_atlas}
    chars=sorted({c for v in targets.values() for c in v if ord(c)>255})
    # Reclaim only codes absent from all five startup languages and all new strings.
    # Keep printf, backslash, and every letter/digit for dynamic messages.
    available=[b for b in (*range(128,256),*range(33,127)) if b not in needed and b not in b'%\\\\']
    if len(chars)>len(available):raise ValueError(f'Startup needs {len(chars)} Chinese codes; {len(available)} high bytes free')
    mapping=dict(zip(chars,available))
    glyphs=[(code,old_atlas[code]) for code in sorted(needed)]
    for c,rows in draw_han(FONT,chars).items():
        last=max(x for row in rows for x,v in enumerate(row) if v)
        glyphs.append((mapping[c],tuple(tuple(row[:min(12,last+2)]) for row in rows[:12])))
    # Remove only transparent side bearings and rows below the ink. Keep the
    # original top edge so that punctuation and descenders stay on their baseline.
    cropped=[]
    for code,rows in glyphs:
        ink=[(x,y) for y,row in enumerate(rows) for x,v in enumerate(row) if v]
        if ink:
            left=min(x for x,y in ink)
            right=max(x for x,y in ink)+1
            bottom=max(y for x,y in ink)+1
            rows=tuple(tuple(row[left:right]) for row in rows[:bottom])
        else:
            rows=((0,)*min(6,len(rows[0])),)
        cropped.append((code,rows))
    glyphs=cropped
    # Keep original Latin descenders. Rows with only new glyphs can be shorter.
    bands=[]
    for code,rows in sorted(glyphs,key=lambda item:(-len(item[1]),-len(item[1][0]),item[0])):
        w=len(rows[0])+1
        fits=[b for b in bands if len(rows)<=b[0] and b[1]+w<WIDTH]
        if fits:band=max(fits,key=lambda b:b[1])
        else:
            band=[len(rows),0,[]];bands.append(band)
        band[2].append((code,rows))
        band[1]+=w
    if sum(b[0]+1 for b in bands)>=HEIGHT or len(glyphs)>225:
        raise ValueError(f'Startup atlas capacity exceeded: {[(b[0],b[1]) for b in bands]}')
    image=[0]*(WIDTH*HEIGHT);lookup=bytearray();y=0;expected={}
    for h,used,items in bands:
        image[y*WIDTH:(y+1)*WIDTH]=[MARK]*WIDTH
        x=0
        for code,rows in items:
            w=len(rows[0]);lookup.append(code)
            normalized=tuple(rows)+((0,)*w,)*(h-len(rows));expected[code]=normalized
            for dy,row in enumerate(normalized):
                start=(y+1+dy)*WIDTH+x
                image[start:start+w+2]=[MARK,*row,MARK]
            x+=w+1
        y+=h+1
    image[y*WIDTH:(y+1)*WIDTH]=[MARK]*WIDTH
    table=lookup.ljust(225,b'\0')
    atlas=bytearray(lbf);struct.pack_into('<32768H',atlas,START,*image)
    if decode_atlas(atlas,table)[0]!=expected:raise ValueError('Startup glyph pixel mismatch')
    target=bytearray(exe);target[TABLE:TABLE+225]=table
    reverse={v:k for k,v in mapping.items()}
    listing=[]
    # Two stock literals are shared by English and other languages. Keep the
    # original bytes for the other entries in the launcher's 8-pointer table.
    spare=0xe6156+len(targets[0xe6156])+1
    spare_end=exe.index(0,0xe6156)
    split={0xe6782:0xdc4c0,0xe6fcf:0xdc5a0}
    for pos,src,zh in edits:
        b=bytes(mapping.get(c,ord(c)) for c in zh)
        if len(b)>len(src):raise ValueError('Startup string exceeds its slot')
        physical=pos
        if pos in split:
            physical=spare
            spare+=len(b)+1
            if spare>spare_end or any(target[physical:spare]):
                raise ValueError('Startup literal arena is not empty')
            target[physical:spare]=b+b'\0'
            for field in (split[pos],split[pos]+12):
                if struct.unpack_from('<I',exe,field)[0]!=0x1fff80+pos:
                    raise ValueError('Unexpected language selector pointer')
                struct.pack_into('<I',target,field,0x1fff80+physical)
        else:
            target[pos:pos+len(src)]=b.ljust(len(src),b'\0')
        back=target[physical:target.index(0,physical)]
        if ''.join(reverse.get(v,chr(v)) for v in back)!=zh:raise ValueError('Startup encoding mismatch')
        listing.append(dict(offset=pos,en=src.decode('cp1252'),zh=zh))
    return bytes(target),bytes(atlas),listing,dict(new_glyphs=len(chars),original_glyphs=len(needed),rows=len(bands))

if __name__=='__main__':
    with PILOT.open('rb') as f:
        f.seek(388*2048);exe=f.read(1013972)
        f.seek(8402*2048);lbf=f.read(213184)
    exe,atlas,listing,report=pack_startup(exe,lbf,TEXT)
    jsonl(ROOT/'translation/启动文本.jsonl',listing)
    print(report)
