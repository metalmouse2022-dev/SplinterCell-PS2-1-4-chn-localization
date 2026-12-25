"""Sample an original IPU picture for offline subtitle placement checks."""
import io
import struct
import subprocess

from PIL import Image
from sc3_movie_audio import inspect


class MovieFrames:
    def __init__(self, view, member):
        self.view = view
        self.meta, self.chunks = inspect(view, member)
        h = struct.unpack('<If8I', view.read(member.offset,40))
        self.step = h[2]
        header = view.read(member.offset + 40 + 4*(1+h[3]),h[6])
        n = self.meta['frames']
        self.offsets = struct.unpack_from(f'<{n}I',header,132)+(struct.unpack_from('<I',header,120)[0],)
        if any(header[4:24]):
            raise ValueError('Movie requires different IPU decode flags')

    def picture(self, frame):
        chunk = frame//self.step
        last = min((chunk+1)*self.step,self.meta['frames'])
        audio_at = self.chunks[chunk][0]
        start, end = self.offsets[frame:frame+2]
        raw = self.view.read(audio_at - self.offsets[last]+start,end-start)
        if not raw.endswith(b'\0\0\1\xb0'):
            raise ValueError('Invalid IPU picture terminator')
        w,h = self.meta['width'],self.meta['height']
        # INT stores whole DMA blocks. FFmpeg expects the bitstream with its
        # single flag byte and no DMA padding between the last MB and end code.
        content = raw[:-4].rstrip(b'\0')
        for tail in range(5):
            data = b'\0'+content+bytes(tail)+raw[-4:]
            packet=struct.pack('<4sIHHI',b'ipum',len(data),w,h,1)+data
            result=subprocess.run(['ffmpeg','-v','error','-f','ipu','-i','pipe:0',
                                   '-frames:v','1','-f','image2pipe','-c:v','png','pipe:1'],
                                  input=packet,capture_output=True)
            if result.returncode==0 and result.stdout:
                return Image.open(io.BytesIO(result.stdout)).convert('RGB')
        raise ValueError(f'Could not decode IPU frame {frame}')

