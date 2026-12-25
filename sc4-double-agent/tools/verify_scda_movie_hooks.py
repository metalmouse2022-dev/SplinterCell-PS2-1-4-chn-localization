"""Offline unit tests of the emitted subtitle instructions and all packed cue data."""
import struct

import numpy as np

from scda_full_movie_renderer import CODE, DIRECTORY, RECORD_BYTES, STATE
from scda_hybrid_renderer import REG
from scda_movie_cue_data import layout
from scda_movie_subtitles import paint_mask


class HookTest:
    """Evaluate only the small integer instruction subset used by the three hooks."""

    def __init__(self, code, payload):
        self.code = code
        self.memory = bytearray(0x2000000)
        self.memory[STATE:STATE + len(payload)] = payload
        self.reg = [0] + [(i << 96) + i for i in range(1, 32)]
        self.set(sp=0x1f00000, s1=0x600000, s2=0x600000, ra=0x721100)
        self.store(0x6000d0, 0x600200, 4)

    def set(self, **regs):
        for name, val in regs.items():
            self.reg[REG[name]] = val

    def store(self, addr, value, size):
        addr &= 0x1fffffff
        if addr + size > len(self.memory):
            raise ValueError(f'Write outside EE RAM: {addr:x}')
        self.memory[addr:addr + size] = (value % (1 << (size * 8))).to_bytes(size, 'little')

    def load(self, addr, size):
        addr &= 0x1fffffff
        if addr + size > len(self.memory):
            raise ValueError(f'Read outside EE RAM: {addr:x}')
        return int.from_bytes(self.memory[addr:addr + size], 'little')

    def run(self, pc, stop):
        nxt = pc + 4
        r = self.reg
        for _ in range(1500000):
            if pc == stop:
                return
            if not CODE <= pc < STATE:
                raise ValueError(f'Unexpected hook return {pc:x}')
            word = struct.unpack_from('<I', self.code, pc - CODE)[0]
            op, rs, rt, rd = word >> 26, word >> 21 & 31, word >> 16 & 31, word >> 11 & 31
            shift, fun, imm = word >> 6 & 31, word & 63, word & 65535
            signed = imm if imm < 32768 else imm - 65536
            after = nxt + 4
            if op == 0:
                if fun == 0: r[rd] = (r[rt] << shift) & 0xffffffff
                elif fun == 2: r[rd] = (r[rt] & 0xffffffff) >> shift
                elif fun == 33: r[rd] = (r[rs] + r[rt]) & 0xffffffff
                elif fun == 37: r[rd] = r[rs] | r[rt]
                elif fun == 43: r[rd] = int(r[rs] < r[rt])
                elif fun != 15: raise ValueError(f'Unsupported function {fun}')
            elif op == 2: after = (word & 0x3ffffff) << 2
            elif op in (4, 5):
                if (r[rs] == r[rt]) == (op == 4):
                    after = pc + 4 + 4 * signed
            elif op == 9: r[rt] = (r[rs] + signed) & 0xffffffff
            elif op == 12: r[rt] = r[rs] & imm
            elif op == 13: r[rt] = r[rs] | imm
            elif op == 15: r[rt] = imm << 16
            elif op in (30, 35, 36, 37, 55):
                r[rt] = self.load(r[rs] + signed, {30:16, 35:4, 36:1, 37:2, 55:8}[op])
            elif op in (31, 43): self.store(r[rs] + signed, r[rt], 16 if op == 31 else 4)
            else: raise ValueError(f'Unsupported opcode {op}')
            r[0] = 0
            pc, nxt = nxt, after
        raise ValueError('Subtitle hook did not return')


def verify_all(movies, fonts, labels, code, payload):
    cpu = HookTest(code, payload)
    stack = cpu.reg[REG['sp']]
    cpu.store(stack + 0x30, 0x721100, 8)

    def opened(path, track=0, success=1):
        name = path.encode('ascii') + b'\0'
        cpu.memory[stack + 64:stack + 64 + len(name)] = name
        cpu.set(v0=success)
        cpu.store(0x6000c0, track, 4)
        cpu.run(labels['movie_opened'], 0x787cb8)
        return cpu.load(STATE, 4)

    for args in [('not_a_movie.int',), ('iceland_intro_extended.int',), ('iceland_intro', 1), ('iceland_intro', 0, 0)]:
        if opened(*args):
            raise ValueError(f'False match: {args}')

    rendered = 0
    for i, (name, (meta, cues)) in enumerate(sorted(movies.items())):
        rec = DIRECTORY + i * RECORD_BYTES
        if opened('DataPSX2\\Videos/' + name.upper() + '.int') != 0x600000 or cpu.load(STATE + 4, 4) != rec:
            raise ValueError(f'Movie dispatch failed: {name}')
        if not opened(name):
            raise ValueError(f'Extensionless movie lookup failed: {name}')
        _, ev, w, h, _, _ = struct.unpack_from('<6I', cpu.memory, rec)
        for j, cue in enumerate(cues):
            a, b, first, last = struct.unpack_from('<4I', cpu.memory, ev + 16 * j)
            lines, placements = layout(cue['zh'], fonts[w], w, h)
            expected = np.zeros((h, w), dtype=np.uint8)
            actual = np.zeros_like(expected)
            for x, y, _, pixels in placements:
                ph, pw = pixels.shape
                area = expected[y:y + ph, x:x + pw]
                np.copyto(area, pixels, where=pixels != 0)
            for pos in range(first, last, 8):
                x, y, g = struct.unpack_from('<HHI', cpu.memory, pos)
                size = cpu.load(g, 4)
                words = np.frombuffer(cpu.memory, '<u4', size // 4, g + 4)
                mask = ((words[:, None] >> (2 * np.arange(16, dtype=np.uint32))) & 3).reshape(-1, 32)
                for yy, xx in zip(*np.nonzero(mask)):
                    actual[y + yy, x + xx] = mask[yy, xx]
            if not np.array_equal(expected, actual):
                raise ValueError(f'Incorrect packed glyphs in {name} event {j}')
            if name == 'iceland_intro' and cue['start_ms'] in (8240, 10660, 12900):
                if not np.array_equal(actual, np.asarray(paint_mask(lines, fonts[w]))):
                    raise ValueError('The three accepted probe masks must remain pixel-identical')
            # Exercise the real instructions on each film, including both boundaries.
            if j != 0:
                continue
            addr, length = 0x1000000, w * h * 4
            def draw(frame, width=w):
                cpu.set(a0=0x130040, a1=17, a2=19, a3=width, t0=h, t1=addr)
                cpu.store(0x600200, frame, 4)
                protected = [REG[k] for k in ('a0','a1','a2','a3','t0','t1','s0','s1','s2','s3','s4','s5','s6','s7','sp','ra')]
                before = [cpu.reg[k] for k in protected]
                cpu.run(labels['draw_movie'], 0x625400)
                if before != [cpu.reg[k] for k in protected]:
                    raise ValueError('Movie upload arguments or preserved registers changed')
            cpu.memory[addr:addr + length] = bytes(length)
            draw(a - 1)
            draw(a, w - 16)
            final_end = cpu.load(ev + 16 * (len(cues) - 1) + 4, 4)
            draw(final_end)
            if any(cpu.memory[addr:addr + length]):
                raise ValueError('Movie guard or event time boundary failed')
            draw(a)
            rgba = np.frombuffer(cpu.memory, '<u4', w * h, addr).reshape(h//16, w//16, 16, 16)
            linear = rgba.transpose(0, 2, 1, 3).reshape(h, w)
            if not np.array_equal(linear, np.take(np.array([0, 0x80000000, 0x80ffffff], dtype=np.uint32), expected)):
                raise ValueError(f'Instruction output differs from the reference frame in {name}')
            rendered += 1
        cpu.set(a0=0x600000)
        cpu.run(labels['close_movie'], 0x782400)
        if cpu.load(STATE, 4):
            raise ValueError('Movie teardown did not clear subtitle state')
    return rendered
