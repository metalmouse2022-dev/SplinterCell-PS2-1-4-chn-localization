"""Repack the PS2 LIN block stream without relocating the IMG member or its original tail."""
import struct
import zlib

from sc1_text import decode_lin


def padded_stream(stream, extra):
    """Insert zero-output DEFLATE blocks before the first compressed bits."""
    if extra == 0:
        return stream
    # An empty stored block uses five bytes. An empty fixed-code block followed
    # by an aligned empty stored block uses six. Both leave the next block aligned.
    six = extra % 5
    five, rem = divmod(extra - 6*six, 5)
    if rem or five < 0:
        raise ValueError('Padding cannot be expressed as complete DEFLATE blocks')
    return stream[:2] + b'\x00\x00\x00\xff\xff'*five + b'\x02\x00\x00\x00\xff\xff'*six + stream[2:]


def repack(stored, raw, replacement):
    if len(raw)!=len(replacement):
        raise ValueError('Patch changed the length of the virtual read stream')
    chunks = []
    offset = 0
    for i in range(0,len(raw),16384):
        orig = raw[i:i+16384]
        new = replacement[i:i+16384]
        plain, size = struct.unpack_from('<II', stored, offset)
        if plain!=len(orig):
            raise ValueError('Unexpected source block boundaries')
        body = stored[offset+8:offset+8+size]
        chunks.append([plain,size,body if orig==new else zlib.compress(new,9)])
        offset += 8+size
    balance = sum(size-len(body) for plain,size,body in chunks)
    # Recompress a few original blocks when a changed block grew or when
    # the remaining gap is too short for a complete no-output block.
    for index,(plain,size,body) in enumerate(chunks):
        if balance==0 or balance>=24:
            break
        optimal = zlib.compress(replacement[index*16384:index*16384+plain],9)
        if len(optimal)<len(body):
            balance += len(body)-len(optimal)
            chunks[index][2] = optimal
    if balance<0:
        raise ValueError(f'Compressed LIN exceeds original block area by {-balance} bytes')
    if balance:
        for chunk in sorted(chunks, key=lambda c:c[1]-len(c[2]), reverse=True):
            # Never exceed the original maximum input buffer used by this LIN.
            limit = min(balance,max(n[1] for n in chunks)-len(chunk[2]))
            if 0 < balance-limit < 24:
                limit -= 24
            if limit<24 and limit!=balance:
                continue
            if limit>0:
                chunk[2]=padded_stream(chunk[2],limit)
                balance-=limit
            if not balance:
                break
    if balance:
        raise ValueError('Insufficient room to rebalance the source zlib streams')
    out = b''.join(struct.pack('<II',plain,len(body))+body for plain,_,body in chunks)
    if len(out)!=offset:
        raise ValueError('Original LIN suffix moved')
    result = out+stored[offset:]
    if decode_lin(result)!=(replacement,offset):
        raise ValueError('Repacked LIN round-trip mismatch')
    return result

