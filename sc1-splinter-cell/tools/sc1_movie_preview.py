"""Recover video frames and their encoded subtitle placements from the finished ISO."""
import argparse
import io
import struct
import subprocess

import numpy as np
from PIL import Image

from build_sc1 import ISO, img_catalog
from sc1_movie_tracks import DIR_OFFSET, DIR_RECORD, WORK, read_inventory, read_overlay


def picture(iso, meta, frame):
    if not 1 <= frame <= meta['frames']:
        raise ValueError('Frame outside the movie')
    run = subprocess.run([
        'ffmpeg','-v','error','-start',str(meta['offset']),'-end',str(meta['offset']+meta['size']),
        '-f','mpeg','-i','subfile:'+str(iso),'-map','0:v:0','-an','-vf',f'select=eq(n\\,{frame-1})',
        '-fps_mode','vfr','-frames:v','1','-f','image2pipe','-vcodec','png','pipe:1'
    ],stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True)
    with Image.open(io.BytesIO(run.stdout)) as image:
        if image.size != (meta['width'],meta['height']):
            raise ValueError('Unexpected movie dimensions')
        return image.convert('RGB')


def preview(iso, selections):
    gallery = WORK/'preview'
    gallery.mkdir(exist_ok=True)
    inventory = read_inventory()
    with iso.open('rb') as stream:
        _, read, _ = img_catalog(ISO(stream))
        magic, version, count, size = struct.unpack('<4sIII',read(DIR_OFFSET,16))
        if (magic,version,size)!=(b'S1ST',1,DIR_RECORD.size):
            raise ValueError('Invalid master directory on disc')
        catalog = {}
        for i in range(count):
            name,off,length,w,h=DIR_RECORD.unpack(read(DIR_OFFSET+16+i*size,size))
            catalog[name.rstrip(b'\0').decode().removesuffix('.PSS')]=(off,length,w,h)
        for name,frame in selections:
            off,length,w,h=catalog[name]
            mask=read_overlay(read(off,length),frame,w,h)
            if not mask.any():
                raise ValueError(f'No subtitle at {name} frame {frame}')
            rgb=np.asarray(picture(iso,inventory[name],frame)).copy()
            rgb[mask==1]=0
            rgb[mask==2]=255
            target=gallery/f'{name}_{frame}.png'
            Image.fromarray(rgb).save(target)
            print(target)


if __name__=='__main__':
    from build_sc1_movies import OUTPUT
    cli=argparse.ArgumentParser()
    cli.add_argument('samples',nargs='+',help='Movie stem and 1-based frame, e.g. NTSC_INTRO=2500')
    options=cli.parse_args()
    preview(OUTPUT,[(s.split('=')[0],int(s.split('=')[1])) for s in options.samples])

