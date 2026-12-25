"""Read the North American SLUS-20958 disc and its Shanghai IMG directories."""
import shutil
import os
import hashlib
import struct
import sys
import uuid
import zlib
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / 'sc4-double-agent' / 'tools'))
from inspect_scda_resources import Disc

LIB = Path(os.environ.get('SC_ASSETS_DIR', ROOT.parent / 'external_assets'))
CHDMAN = Path(os.environ.get('CHDMAN_EXE', shutil.which('chdman') or str(LIB / 'tools/chdman.exe')))
CHD = Path(os.environ.get('SC2_STOCK_CHD', ROOT / 'stock/SC2_US.chd'))
FONT = Path(os.environ.get('SC_FONT_FUSION12', LIB / 'fonts/Fusion-Pixel_12px_等宽_简体.ttf'))
BOOT = b'BOOT2\t= cdrom0:\\SLUS_209.58;1\r\nVER\t= 1.02\r\nVMODE\t= NTSC\r\n'
SIZE = 1813446656


def sha(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def stock_disc():
    with CHD.open('rb') as fp:
        header = fp.read(124)
    if header[84:104].hex() != '337d5a7feb8adbfe3531e1eae5a30e15cf3083d2':
        raise ValueError('Wrong CHD header fingerprint')
    work = ROOT / 'backup/work'
    work.mkdir(exist_ok=True)
    scratch = work / (uuid.uuid4().hex + '.tmp')
    try:
        disc = Disc(CHD, CHDMAN, scratch)
        boot = disc.files['SYSTEM.CNF']
        if disc.iso_size != SIZE or disc.read(boot.offset, boot.size) != BOOT:
            raise ValueError('Wrong stock disc')
        yield disc
    finally:
        scratch.unlink(missing_ok=True)


@dataclass(frozen=True)
class Member:
    path: str
    record: int
    offset: int
    size: int
    raw_size: int
    compressed: bool


def catalog(read, size):
    header = read(0, 36)
    total, index_size, first, end, names, data = struct.unpack_from('<6I', header)
    if total != size or not 0 < first < end <= names < index_size <= data <= size or (end-first) % 48:
        raise ValueError('Invalid IMG header')
    index = read(0, index_size)
    paths = ['']
    files = {}
    for p in range(first + 48, end, 48):
        name_at, _, parent, _, compressed, is_file, length, raw, offset = struct.unpack_from('<9I', index, p)
        start = names + name_at
        if not names <= start < index_size or parent >= len(paths):
            raise ValueError('Invalid IMG name or parent')
        name = index[start:index.index(0, start)].decode('ascii')
        path = (paths[parent] + '/' + name).lstrip('/')
        paths.append(path)
        if is_file:
            if path in files or offset < data or offset + length > size or compressed not in (0, 1):
                raise ValueError(f'Invalid IMG member {path}')
            files[path] = Member(path, p, offset, length, raw, bool(compressed))
    return files


def unpack(member, data):
    if len(data) != member.size:
        raise ValueError('Short IMG read')
    if not member.compressed:
        if len(data) != member.raw_size:
            raise ValueError('Wrong uncompressed length')
        return data
    result = bytearray()
    pos = 0
    while pos < len(data):
        packed, plain = struct.unpack_from('<II', data, pos)
        end = pos + 8 + packed
        aligned = (end + 3) & ~3
        if aligned > len(data) or not 0 < plain <= 0x4000 or any(data[end:aligned]):
            raise ValueError('Invalid IMG deflate block')
        block = data[pos+8:end]
        if packed != plain:
            decoder = zlib.decompressobj()
            block = decoder.decompress(block, plain+1)
            if not decoder.eof or decoder.unused_data or len(block) != plain:
                raise ValueError('Invalid IMG deflate payload')
        result.extend(block)
        pos = aligned
    if len(result) != member.raw_size:
        raise ValueError(f'Wrong inflated size for {member.path}')
    return bytes(result)
