import zlib
import struct


def fit_original_slot(stock, packed):
    """Keep 32 KiB block boundaries and the stock 8 KiB DEFLATE window."""
    stock_end=struct.unpack_from('<I',stock,8)[0]
    edited_end=struct.unpack_from('<I',packed,8)[0]
    def blocks(data,end):
        pos=24
        while pos<end:
            size=struct.unpack_from('<I',data,pos)[0]
            yield data[pos+4:pos+4+size]
            pos+=4+size
        if pos!=end:
            raise ValueError('Block alignment mismatch')
    need=len(packed)-len(stock)
    if need<=0:
        return packed
    stock_blocks={}
    for block in blocks(stock,stock_end):
        plain=zlib.decompress(block)
        old=stock_blocks.get(plain)
        if old is None or len(block)<len(old):
            stock_blocks[plain]=block
    result=[]
    for block in blocks(packed,edited_end):
        plain=zlib.decompress(block)
        best=stock_blocks.get(plain,block)
        if len(best)>len(block):
            best=block
        if need>0:
            for level,mem,strategy in ((9,9,zlib.Z_FILTERED),(9,9,zlib.Z_DEFAULT_STRATEGY),
                                      (8,8,zlib.Z_FILTERED),(7,8,zlib.Z_DEFAULT_STRATEGY)):
                obj=zlib.compressobj(level,zlib.DEFLATED,13,mem,strategy)
                candidate=obj.compress(plain)+obj.flush()
                if len(candidate)<len(best):
                    best=candidate
        result.append(struct.pack('<I',len(best))+best)
        need-=len(block)-len(best)
    stream=b''.join(result)
    header=struct.unpack_from('<6I',packed)
    delta=24+len(stream)-edited_end
    head=struct.pack('<6I',*(n if i==1 else n+delta for i,n in enumerate(header)))
    return head+stream+packed[edited_end:]
