"""Exercise the emitted SC1 subtitle instructions with offline CD/file and heap fixtures."""
import struct

import numpy as np

from sc1_movie_player import CODE, DISC_NAME, NATIVE, REG, assemble


PLAYER, PIXELS, BUFFER, RETURN = 0x600000, 0x1000000, 0x900000, 0x441100
STATE = PLAYER + 0x401c0
DIR_OFFSET = 0x1c8e8800
CHUNK_OFFSET = 0x12000
PRESERVED = 's0 s1 s2 s3 s4 s5 s6 s7 fp sp gp'.split()
SIZES = {30:16, 31:16, 35:4, 36:1, 37:2, 43:4, 55:8, 63:8}


class Fixture:
    def __init__(self, directory, chunk, count, limit, chunk_offset=CHUNK_OFFSET):
        self.labels, code = assemble(DIR_OFFSET, limit, count)
        self.r = [(i << 96) + i for i in range(32)]
        self.mem = bytearray(0x2000000)
        self.mem[CODE:CODE+len(code)] = code
        self.r[REG['sp']] = 0x1efdfd0
        self.chunk_offset = chunk_offset
        self.files = {DIR_OFFSET: directory, chunk_offset: chunk}
        self.fd = None
        self.offset = 0
        self.owned = False
        self.native_free = 0
        self.fail = ''

    def write(self, p, n, size):
        p &= 0x1fffffff
        assert 0 <= p <= len(self.mem) - size and p % size == 0
        self.mem[p:p+size] = (n % (1 << (size*8))).to_bytes(size, 'little')

    def read(self, p, size):
        p &= 0x1fffffff
        assert 0 <= p <= len(self.mem) - size and p % size == 0
        return int.from_bytes(self.mem[p:p+size], 'little')

    def call(self, address):
        r = self.r
        a0, a1, a2 = r[4:7]
        result = 0
        if address == NATIVE['STRCPY']:
            end = self.mem.index(0, a1)
            self.mem[a0:a0+end-a1+1] = self.mem[a1:end+1]
            result = a0
        elif address == NATIVE['OPEN']:
            assert self.fail != 'unexpected_menu_disc_read'
            assert self.fd is None and a1 == 1 and self.mem[a0:a0+len(DISC_NAME)] == DISC_NAME
            if self.fail == 'open':
                result = -1
            else:
                self.fd = result = 7
        elif address == NATIVE['SEEK']:
            assert a0 == self.fd and a2 == 0
            self.offset = a1
            result = -1 if self.fail == 'seek' else a1
        elif address == NATIVE['READ']:
            assert a0 == self.fd and a1 % 64 == 0
            text = self.files[self.offset]
            if self.fail == 'read_dir' and self.offset == DIR_OFFSET or self.fail == 'read_chunk' and self.offset == self.chunk_offset:
                text = text[:-1]
            assert len(text) <= a2
            self.mem[a1:a1+len(text)] = text
            result = len(text)
        elif address == NATIVE['MEMALIGN']:
            assert a0 == 64 and not self.owned
            if self.fail != 'allocation':
                assert a1 == len(self.files[self.chunk_offset])
                self.owned = True
                result = BUFFER
        elif address == NATIVE['CLOSE']:
            assert a0 == self.fd and self.fd is not None
            self.fd = None
        elif address == NATIVE['FREE']:
            if a0 == BUFFER:
                assert self.owned
                self.owned = False
            else:
                assert a0 == 0x810000
                self.native_free += 1
        else:
            raise AssertionError(f'Unexpected native call at {address:#x}')
        # Stress ABI separation by losing caller-saved registers at every native call.
        for i in (*range(2,16), 24, 25):
            r[i] = 0xa5000000 + i
        r[2] = result & 0xffffffff

    def run(self, label, stop, **registers):
        r = self.r
        for k, v in dict(registers, ra=RETURN).items():
            r[REG[k]] = v
        before = [r[REG[k]] for k in PRESERVED]
        pc = self.labels[label]
        nxt = pc + 4
        for _ in range(3_000_000):
            if pc == stop:
                assert [r[REG[k]] for k in PRESERVED] == before and r[31] == RETURN
                return
            if pc in NATIVE.values():
                self.call(pc)
                pc = r[31]
                nxt = pc+4
                continue
            assert CODE <= pc < self.labels['disc_name']
            v = self.read(pc, 4)
            op, rs, rt, rd, sh, fn = v >> 26, v >> 21 & 31, v >> 16 & 31, v >> 11 & 31, v >> 6 & 31, v & 63
            imm = v & 65535
            simm = imm if imm < 32768 else imm - 65536
            after = nxt + 4
            if op in (1,4,5):
                take = bool(r[rs] & 0x80000000) if op == 1 else (r[rs] == r[rt]) == (op == 4)
                if take:
                    after = pc + 4 + 4 * simm
            elif op in (2,3):
                after = (pc + 4) & 0xf0000000 | ((v & 0x3ffffff) << 2)
                if op == 3:
                    r[31] = pc + 8
            elif op == 9: r[rt] = (r[rs] + simm) & 0xffffffff
            elif op == 11: r[rt] = int((r[rs] & 0xffffffff) < (simm & 0xffffffff))
            elif op == 12: r[rt] = r[rs] & imm
            elif op == 13: r[rt] = r[rs] | imm
            elif op == 15: r[rt] = imm << 16
            elif op in (30,35,36,37,55): r[rt] = self.read(r[rs] + simm, SIZES[op])
            elif op in (31,43,63): self.write(r[rs] + simm, r[rt], SIZES[op])
            elif op == 0:
                if fn == 0: r[rd] = (r[rt] << sh) & 0xffffffff
                elif fn == 2: r[rd] = (r[rt] & 0xffffffff) >> sh
                elif fn == 8: after = r[rs]
                elif fn == 15: pass
                elif fn == 24: r[rd] = (r[rs] * r[rt]) & 0xffffffff
                elif fn == 33: r[rd] = (r[rs] + r[rt]) & 0xffffffff
                elif fn == 35: r[rd] = (r[rs] - r[rt]) & 0xffffffff
                elif fn == 36: r[rd] = r[rs] & r[rt]
                elif fn == 37: r[rd] = r[rs] | r[rt]
                elif fn == 43: r[rd] = int((r[rs] & 0xffffffff) < (r[rt] & 0xffffffff))
                else: raise AssertionError((hex(pc), fn))
            else: raise AssertionError((hex(pc), op))
            r[0] = 0
            pc, nxt = nxt, after
        raise AssertionError('Movie routine did not return')

    def open(self, name, in_memory=False):
        temp = 0x580000
        self.mem[temp:temp+len(name)+1] = name + b'\0'
        self.write(PLAYER + 0x4c, int(in_memory), 1)
        self.run('open_sub', RETURN, a0=PLAYER+0xb8, a1=temp)
        if not in_memory:
            assert not self.read(STATE,4) and not self.owned
            self.run('open_stream', NATIVE['PSS_ENTRY'], a0=PLAYER+0xb8, a1=PLAYER+0xac,
                     a2=0, a3=0, t0=0x1e00088)
            assert self.r[4:9] == [PLAYER+0xb8,PLAYER+0xac,0,0,0x1e00088]
        assert self.mem[PLAYER+0xb8:PLAYER+0xb8+len(name)+1] == name + b'\0' and self.fd is None
        return bool(self.read(STATE,4))

    def close(self):
        before = self.native_free
        self.run('close_sub', RETURN, a0=0x810000, s1=PLAYER)
        assert self.read(STATE,4) == 0 and not self.owned and self.native_free == before + 1


def entry(name, width, height, size):
    return struct.pack('<32s4I', name.encode(), CHUNK_OFFSET, size, width, height)


def verify_block(name, width, height, block, *, directory=None, chunk_offset=CHUNK_OFFSET, limit=None):
    # CPU reads the directory from the simulated CD driver. Only the selected
    # clip is allocated, and the same bytes drive the production renderer.
    if directory is None:
        directory = struct.pack('<4s3I', b'S1ST', 1, 2, 48) + entry('UNUSED.PSS',width,height,len(block)) + entry(name,width,height,len(block))
    count, = struct.unpack_from('<I', directory, 8)
    cpu = Fixture(directory, block, count, limit or len(block), chunk_offset)
    assert cpu.open(b'..\\VIDEO/' + name.lower().encode()) and cpu.read(STATE,4) == BUFFER
    cpu.write(PLAYER,width,4); cpu.write(PLAYER+4,height,4); cpu.write(PLAYER+0x48,PIXELS,4)
    start, end, left, right = struct.unpack_from('<4I', block, 16)
    expected = np.zeros((height,width), dtype='<u4')
    # Decode the packed mask into a conventional, top-to-bottom bitmap.
    for pos in range(left, right, 8):
        x,y,g = struct.unpack_from('<HHI', block,pos)
        size, = struct.unpack_from('<I',block,g)
        indices = (np.frombuffer(block, '<u4', size//4, g+4)[:,None] >> (2*np.arange(16))) & 3
        indices = indices.reshape(-1,32)
        yy,xx = np.nonzero(indices)
        valid = (y+yy<height) & (x+xx<width)
        yy,xx = yy[valid],xx[valid]
        expected[y+yy,x+xx] = np.array([0, 0x80000000, 0x80ffffff], dtype='<u4')[indices[yy,xx]]

    def draw(frame, matches):
        size = width*height*4
        cpu.mem[PIXELS:PIXELS+size] = bytes(size)
        cpu.write(STATE+4,(frame-1)&0xffffffff,4)
        cpu.run('draw_sub', NATIVE['RESUME'], a0=PLAYER, a1=0)
        assert cpu.read(STATE+4,4) == frame and cpu.r[4] == PLAYER and cpu.r[5] == 0
        if matches:
            # Hardware DMA consumes tiles column-by-column, row-by-row inside each tile.
            tiles = np.frombuffer(cpu.mem,'<u4',width*height,PIXELS).reshape(width//16,height//16,16,16)
            actual = tiles.transpose(1,2,0,3).reshape(height,width)
            np.testing.assert_array_equal(actual,expected)
        else:
            assert not any(cpu.mem[PIXELS:PIXELS+size])
    draw(start-1,False)
    draw(start,True)
    draw(end-1,True)
    cues, = struct.unpack_from('<I',block,8)
    last_end, = struct.unpack_from('<I',block,20+16*(cues-1))
    draw(last_end,False)
    cpu.write(PLAYER+4,height+16,4); draw(start,False)
    cpu.write(PLAYER+4,height,4); cpu.write(PLAYER+0x48,0x1fff000,4); draw(start,False)
    cpu.close()
    return cpu


def diagnostic():
    # High and low coverage bits, both colors, crossing x/y tile edges and clipping.
    pairs = [(0x90000006,0x40000001),(0x60000004,0x80000002),(0x02808004,0x60000002)]
    glyph = struct.pack('<I',8*len(pairs)) + b''.join(struct.pack('<II',*p) for p in pairs)
    block = struct.pack('<4s3I4I',b'S1MV',1,1,16,2,5,32,48) + struct.pack('<HHIHHI',15,15,48,630,287,48) + glyph
    cpu = verify_block('INTRO.PSS',640,288,block)
    for name in (b'intro',b'MOVIES/intro.pss;1'):
        assert cpu.open(name, in_memory=True)
        cpu.close()
    for name in (b'intro-long.pss',b'INTRO.PSS;2',b'intro.pss extra',b'intro.'):
        assert not cpu.open(name)
        cpu.close()
    cpu.fail = 'unexpected_menu_disc_read'
    for name in (b'FACTS/ENG_FACT01.PSS', b'gd_demo.pss'):
        assert not cpu.open(name)
        cpu.close()
    for failure in ('open','seek','allocation','read_dir','read_chunk'):
        cpu.fail = failure
        assert not cpu.open(b'intro.pss') and not cpu.owned and cpu.fd is None
        cpu.close()
    cpu.fail = ''
    corrupt = bytearray(block); corrupt[:4] = b'XXXX'
    cpu.files[CHUNK_OFFSET] = corrupt
    assert not cpu.open(b'intro.pss') and not cpu.owned
    cpu.close()
    print('SC1 subtitle instructions passed name, file/heap, ABI, time and tiled-RGBA fixtures')


if __name__ == '__main__':
    diagnostic()
