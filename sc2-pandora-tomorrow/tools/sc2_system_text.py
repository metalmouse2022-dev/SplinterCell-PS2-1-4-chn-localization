"""Patch the English SC2A disc, controller, and memory-card dialog tables."""
import json
import re
import struct
from collections import defaultdict
from pathlib import Path

from sc2_disc import ROOT, sha

MAP = 0xfff80
OUT = ROOT/'translation/full/单人系统提示.jsonl'
# The byte indices and backslash directives are part of the original UI protocol.
ZH = {
    0x37db6c:'端口 %s 的手柄已断开。',
    0x37dba6:'请将手柄重新接入端口 %s，',
    0x37dbe0:'然后按 START 继续。',
    0x37de8f:'游戏光盘已从托盘中取出。',
    0x37debd:'请重新放入游戏光盘以继续。',
    0x390691:'确定', 0x390694:'是', 0x390698:'否', 0x39069b:'重试',
    0x3906a1:'不保存并继续', 0x3906b9:'取消', 0x3906c0:'返回名称选择', 0x3906da:'覆盖损坏的档案',
    0x3908c2:r'插槽1中的PS2记忆卡（8MB）空间不足。\l \l《明日潘多拉》的档案需要 %dKB 空间。\l \l请插入空间充足的记忆卡，或在主机浏览器中清理空间，否则无法保存。\l \l\jc要继续吗？',
    0x390a3c:r'插槽1中的PS2记忆卡（8MB）空间不足。\l \l《明日潘多拉》的档案需要 %dKB 空间。\l \l请插入空间充足的记忆卡，或选择“确定”不保存并继续。\l \l\jc取消保存并继续吗？',
    0x390b8a:r'插槽1中的PS2记忆卡（8MB）空间不足，无法新建游戏。\l \l新档案需要 %dKB 空间。\l \l请换卡或在主机浏览器中清理空间，也可选择“确定”使用已有档案继续。\l \l\jc要继续吗？',
    0x390d4b:r'插槽1中未插入PS2记忆卡（8MB）。\l \l《明日潘多拉》需要 %dKB 可用空间。\l \l请插入空间充足的记忆卡，否则无法保存游戏。\l \l\jc要继续吗？',
    0x390e6a:r'请在插槽1中插入存有《明日潘多拉》游戏数据的PS2记忆卡（8MB）。\l \l\jc要返回吗？',
    0x390f00:r'插槽1中的PS2记忆卡（8MB）尚未格式化。\l \l\jc要格式化记忆卡吗？',
    0x390f82:r'正在格式化插槽1中的PS2记忆卡（8MB）。\l \l请勿拔出记忆卡或手柄，也不要重启或关闭主机。\l',
    0x391037:r'\jc格式化成功。\l',
    0x391050:r'\jc格式化失败！\l \l\jl请检查插槽1中的PS2记忆卡（8MB）后重试。\l \l\jc',
    0x3910cc:r'\jc正在保存数据……\l \l \l\jl请勿拔出插槽1中的PS2记忆卡（8MB）或手柄，也不要重启或关闭主机。',
    0x391163:r'插槽1中未插入PS2记忆卡（8MB）。\l \l《明日潘多拉》的档案需要 %dKB 空间。\l \l如需保存，请插入空间充足的记忆卡，或选择“确定”不保存并继续。\l \l\jc不保存并继续吗？',
    0x3912ae:r'插槽1中未插入PS2记忆卡（8MB）。\l \l《明日潘多拉》的档案需要 %dKB 空间。\l \l如需保存，请插入空间充足的记忆卡，或选择“确定”取消保存。\l \l\jc取消保存并继续吗？',
    0x3913f2:r'\jc取消保存吗？\l \l \l',
    0x39140b:r'\jc取消保存吗？\l \l',
    0x391421:r'\jc保存失败！\l \l请检查插槽1中的\lPS2记忆卡（8MB）后重试。\l',
    0x391493:r'\jc保存失败！\l \lPS2记忆卡（8MB）\l已从插槽1中拔出。\l \l要返回吗？',
    0x391503:r'插槽1中的PS2记忆卡（8MB）已有同名的《明日潘多拉》档案。\l \l\jc要覆盖它吗？',
    0x3915a8:r'\jc要覆盖保存在\l插槽1的PS2记忆卡（8MB）中的\l设置吗？\l \l',
    0x391616:r'\jc插槽1中的PS2记忆卡（8MB）\l发生错误！\l \l数据可能已损坏。\l \l要返回吗？',
    0x391686:r'\jc正在读取数据……\l \l \l\jl请勿拔出插槽1中的PS2记忆卡（8MB）或手柄，也不要重启或关闭主机。\l',
    0x391721:r'\jc读取失败……\l \l\jl请检查插槽1中的PS2记忆卡（8MB）后重试。\l \l\jc要返回吗？',
    0x3917a4:r'\jc读取失败……\l \l\jl插槽1中的PS2记忆卡（8MB）已拔出。\l \l如需读取档案，请重新插卡后再试。\l \l\jc要返回吗？',
    0x39189b:r'\jc确定要读取这个存档吗？\l',
    0x3918cb:r'\jc正在访问PS2记忆卡（8MB）\l \l \l\jl请勿拔出插槽1中的记忆卡，也不要重启或关闭主机。',
    0x391980:r'\jc确定要格式化\l插槽1中的\lPS2记忆卡（8MB）吗？\l \l',
    0x3919ee:r'\jc确定要将游戏保存到\l插槽1中的\lPS2记忆卡（8MB）吗？\l \l',
    0x391a5d:r'\jc确定要将设置保存到\l插槽1中的\lPS2记忆卡（8MB）吗？\l \l',
    0x391ad0:r'\jc取消保存吗？\l',
    0x391ae3:r'\jc保存成功。\l',
    0x391afa:r'\jc读取成功。\l',
    0x391b11:r'\jc插槽1中的PS2记忆卡（8MB）上\l的档案似乎已损坏！\l \l',
    0x391b84:r'\jc确定要覆盖这个档案吗？\l \l该档案内的所有存档都将被删除！\l \l',
}
CHOICES = range(0x390691,0x3906f6)
FORMAT = re.compile(r'\\(?:l|j[cl])|%[sd]')


def system_texts():
    return list(ZH.values())


def addr(data,field):
    return struct.unpack_from('<I',data,field)[0]-MAP


def literal(data,pos):
    return data[pos:data.index(0,pos)]


def fields(data):
    # 5 languages x 47 records x 16 bytes. The first 41 are English.
    slots = [*range(0x355820,0x35582c,4),0x355860,0x355864,
             *range(0x378ef4,0x378f14,4),*range(0x378fb0,0x379280,16)]
    out=defaultdict(list)
    for f in slots:
        p=addr(data,f)
        if p!=0x390690:
            out[p].append(f)
    if set(out)!=set(ZH):
        raise ValueError('English dialog table differs from stock')
    return out


def system_rows(elf):
    rows=[]
    for p,refs in fields(elf).items():
        en=literal(elf,p).decode('latin1')
        zh=ZH[p]
        if FORMAT.findall(en)!=FORMAT.findall(zh):
            raise ValueError(f'Dialog control mismatch at {p:#x}')
        category='选择项' if p in CHOICES else '设备提示' if p<0x390000 else '记忆卡'
        rows.append(dict(id=sha(en.encode('latin1'))[:20],en=en,zh=zh,origin='c_系统补译审校',status='译定',
                         context=f'SC2A.ELF/{category}/{p:#x}',occurrences=len(refs),
                         offset=p,pointers=refs))
    return rows


def system_plan(elf,encode):
    rows=system_rows(elf)
    # The reduced long English message provides an arena for short button text
    # shared with other languages. Only the English pointer cells are redirected.
    arena=0x3908c2+len(encode(ZH[0x3908c2]))+1
    limit=elf.index(0,0x3908c2)
    writes=[]
    for row in rows:
        original=row['offset']
        value=encode(row['zh'])+b'\0'
        if original in CHOICES:
            pos=arena
            arena+=len(value)
            if arena>limit:
                raise ValueError('English-only message tail too small')
            writes.extend((f,struct.pack('<I',pos+MAP)) for f in row['pointers'])
        else:
            pos=original
            if len(value)>len(row['en'])+1:
                raise ValueError(f'Translation exceeds its data slot {original:#x}')
        writes.append((pos,value))
    data=bytearray(elf)
    end=0
    for start,v in sorted(writes):
        if start<end:raise ValueError('Overlapping dialog writes')
        end=start+len(v)
        data[start:end]=v
    for row in rows:
        if any(literal(data,addr(data,f))!=encode(row['zh']) for f in row['pointers']):
            raise ValueError('English dialog readback failed')
    foreign=[*range(0x35582c,0x35585c,4),*range(0x35586c,0x35589c,4),
             *range(0x378f14,0x378fa4,4)]
    for lang in range(1,5):
        foreign.extend(0x378fb0+lang*47*16+n*16 for n in range(41))
    for f in foreign:
        p=addr(elf,f)
        if p>=0 and (addr(data,f)!=p or literal(data,p)!=literal(elf,p)):
            raise ValueError(f'Foreign message changed: {f:#x}')
    return sorted(writes),dict(unique_entries=len(rows),english_fields=sum(r['occurrences'] for r in rows),
                               protected_foreign_fields=len(foreign),font='SC2A Canvas',file='SC2A.ELF')


if __name__=='__main__':
    from sc2_wide import Wide,make_encoding
    elf=(ROOT/'backup/work/SC2A.original.elf').read_bytes()
    wide=Wide(make_encoding(system_texts()),set())
    _,info=system_plan(elf,wide.encode)
    with OUT.open('w',encoding='utf-8',newline='\n') as f:
        for row in system_rows(elf):
            f.write(json.dumps(row,ensure_ascii=False)+'\n')
    print(info)
