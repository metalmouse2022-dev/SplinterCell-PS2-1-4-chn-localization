"""Install the SC1 US v004 movie subtitle renderer in both native program images."""
import hashlib
import re
import struct
import sys
import zlib
from pathlib import Path

from sc1_repack import padded_stream


TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS.parents[1] / 'sc4-double-agent' / 'tools'))
from scda_hybrid_renderer import REG, encode, jump


CODE = 0x532880  # Original clear loop writes through 0x53280f on initial startup.
IMAGE_BASE = 0x100000
LOAD_OFFSET = 128
OLD_HEAP = 0x532800
ELF_SHA = '0fe3fedc05bd90ee91134dee6cd5262b5e12a490f94ed192811b54c1e32768be'
NATIVE = dict(STRCPY=0x124608, OPEN=0x110788, SEEK=0x110b90, READ=0x110dc8,
              CLOSE=0x110a10, MEMALIGN=0x120710, FREE=0x120938, RESUME=0x416cb0,
              PSS_ENTRY=0x4005b0)
DISC_NAME = b'cdrom0:\\SC_N.IMG;1\0'
LOAD = struct.Struct('<8I')
SECTION = struct.Struct('<10I')


def aligned(n, size):
    return (n + size - 1) // size * size


def assemble(directory_offset, max_block_size, clip_count):
    if not 0 < clip_count <= 69 or not 32 <= max_block_size <= 0x800000:
        raise ValueError('Invalid movie cue directory bounds')
    if not 0 <= directory_offset < 0x80000000:
        raise ValueError('Invalid SC_N.IMG seek position')
    dir_bytes = 16 + 48 * clip_count
    constants = dict(NATIVE, DIRECTORY_OFFSET=directory_offset, MAX_BLOCK=max_block_size,
                     CLIP_COUNT=clip_count, DIRECTORY_BYTES=dir_bytes,
                     STACK_BYTES=aligned(208 + dir_bytes, 16))
    labels, ops = {}, []
    for line in (TOOLS / 'sc1_movie_player.S').read_text('utf8').splitlines():
        line = line.split('#', 1)[0].strip()
        if not line:
            continue
        if line.endswith(':'):
            labels[line[:-1]] = CODE + len(ops) * 4
            continue
        op, *args = re.split(r'[\s,()]+', line.strip(')'))
        if op in ('la', 'li32'):
            ops.extend([('upper', *args), ('lower', *args)])
        else:
            ops.append((op, *args))

    def number(name):
        if name.startswith('-'):
            return -number(name[1:])
        if name in labels:
            return labels[name]
        if name in constants:
            return constants[name]
        return int(name, 0)

    def word(pc, op, args):
        if op in ('upper', 'lower'):
            dst, value = args[0], number(args[1])
            if op == 'upper':
                return encode('lui', (dst, value >> 16), pc, labels)
            return encode('ori', (dst, dst, value & 0xffff), pc, labels)
        if op in ('lw', 'sw', 'lbu', 'lhu', 'lq', 'sq', 'sd', 'ld'):
            args = [args[0], args[2], number(args[1])]
        elif op in ('addiu', 'sll', 'srl', 'andi', 'ori', 'lui', 'sltiu'):
            args = [*args[:-1], number(args[-1])]
        elif op == 'move':
            op, args = 'addu', [*args, 'zero']
        elif op == 'li':
            value = number(args[1])
            if not -32768 <= value <= 32767:
                raise ValueError('Use li32 for wide immediate')
            op, args = 'addiu', [args[0], 'zero', value]
        elif op == 'b':
            op, args = 'beq', ['zero', 'zero', args[0]]
        elif op == 'bltz':
            return 1 << 26 | REG[args[0]] << 21 | ((labels[args[1]] - pc - 4) // 4 & 0xffff)
        elif op == 'mult':
            # EE multiply has a destination register alongside its LO/HI result.
            rd, rs, rt = [REG[item] for item in args]
            return rs << 21 | rt << 16 | rd << 11 | 0x18
        elif op in ('jal', 'j'):
            args = [number(args[0])]
        return encode(op, args, pc, labels)

    words = [word(CODE + i * 4, op, args) for i, (op, *args) in enumerate(ops)]
    body = struct.pack(f'<{len(words)}I', *words) + DISC_NAME
    # Match the original executable segment's 128-byte disk/DMA granularity.
    return labels, body.ljust(aligned(len(body), 128), b'\0')


def install(sl_us, soz, directory_offset, max_block_size, clip_count):
    if hashlib.sha256(sl_us).hexdigest() != ELF_SHA:
        raise ValueError('Expected the validated SC1 US v004 boot executable')
    first = LOAD.unpack_from(sl_us, 52)
    second = LOAD.unpack_from(sl_us, 84)
    if first[:4] != (1, LOAD_OFFSET, IMAGE_BASE, IMAGE_BASE) or second != (1, 3772160, OLD_HEAP, OLD_HEAP, 0, 0, 6, 16):
        raise ValueError('Unexpected source PT_LOAD layout')
    raw = zlib.decompress(soz[4:])
    if len(raw) != struct.unpack_from('<I', soz)[0] or raw != sl_us[LOAD_OFFSET:LOAD_OFFSET + first[4]]:
        raise ValueError('ECHELON.SOZ and the executable contain different programs')

    labels, code = assemble(directory_offset, max_block_size, clip_count)
    new_heap = aligned(CODE + len(code), 0x1000)
    out = bytearray(sl_us)
    hooks = {0x417d38: (0x344401c0, 0x344401e0),
             0x4180d0: (jump(3, NATIVE['STRCPY']), jump(3, labels['open_sub'])),
             0x416ef4: (jump(3, NATIVE['PSS_ENTRY']), jump(3, labels['open_stream'])),
             0x417ca8: (jump(3, NATIVE['RESUME']), jump(3, labels['draw_sub'])),
             0x417ecc: (jump(3, NATIVE['FREE']), jump(3, labels['close_sub'])),
             0x10006c: (0x3c040053, 0x3c040000 | ((new_heap + 0x8000) >> 16)),
             0x100074: (0x24842800, 0x24840000 | (new_heap & 0xffff)),
             0x431b94: (OLD_HEAP, new_heap)}
    for address, (expected, replacement) in hooks.items():
        pos = address - IMAGE_BASE + LOAD_OFFSET
        if struct.unpack_from('<I', out, pos)[0] != expected:
            raise ValueError(f'Original program mismatch at {address:#x}')
        struct.pack_into('<I', out, pos, replacement)

    offset = aligned(len(out), 128)
    out.extend(bytes(offset - len(out)) + code)
    if len(out) > aligned(len(sl_us), 2048):
        raise ValueError('New code would overwrite the following disc extent')
    LOAD.pack_into(out, 84, 1, offset, CODE, CODE, len(code), len(code), 7, 128)
    shoff = struct.unpack_from('<I', out, 32)[0]
    section = list(SECTION.unpack_from(out, shoff + 5 * SECTION.size))
    if tuple(section[2:6]) != (3, OLD_HEAP, second[1], 0):
        raise ValueError('Unexpected executable section layout')
    section[2:6] = (7, CODE, offset, len(code))
    section[8] = 128
    SECTION.pack_into(out, shoff + 5 * SECTION.size, *section)

    # The independent level-reload bootstrap reads a flat image starting at
    # 0x100000, then jumps to the same initial entrypoint as the Sony ELF loader.
    packed_raw = bytes(out[LOAD_OFFSET:LOAD_OFFSET + first[4]]).ljust(CODE - IMAGE_BASE, b'\0') + code
    packed = zlib.compress(packed_raw, 9)
    slack = len(soz) - 4 - len(packed)
    if slack < 0:
        raise ValueError(f'ECHELON.SOZ exceeds original slot by {-slack} bytes')
    new_soz = struct.pack('<I', len(packed_raw)) + padded_stream(packed, slack)
    decoder = zlib.decompressobj()
    if decoder.decompress(new_soz[4:]) != packed_raw or not decoder.eof or decoder.unused_data:
        raise ValueError('SOZ compressed stream did not round-trip')
    audit = dict(code_bytes=len(code), code_address=CODE, directory_offset=directory_offset,
                 max_block_size=max_block_size, clip_count=clip_count, heap_start=new_heap,
                 stack_bytes=aligned(208 + 16 + 48 * clip_count, 16),
                 elf_bytes=len(out), elf_extent_slack=aligned(len(sl_us), 2048) - len(out),
                 soz_bytes=len(new_soz), soz_deflate_padding=slack,
                 hooks={hex(k): hex(v[1]) for k, v in hooks.items()}, labels=labels)
    return bytes(out), new_soz, audit
