"""Fit PS2 font rectangles by allowing identical known texels to overlap."""
import cv2
import numpy as np


def pack(glyphs, height):
    # Rank stock palette indices so squared matching scores stay exact enough in float32.
    palette = np.array(sorted(set(v for rows in glyphs for row in rows for v in row)|{0}),np.uint8)
    ranks = np.zeros(256,np.uint8)
    ranks[palette] = np.arange(len(palette))
    images = {r:np.pad(ranks[np.array([list(x) for x in r],dtype=np.uint8)],1)
              for r in set(glyphs) if r and r[0]}
    ordered = sorted(images,key=lambda r:(-images[r].size,-len(r),r))
    canvas = np.zeros((height,256),np.float32)
    known = np.zeros_like(canvas)
    lookup = {}
    for rows in ordered:
        patch = images[rows].astype(np.float32)
        h,w = patch.shape
        kernel = np.ones_like(patch)
        overlap = cv2.matchTemplate(known,kernel,cv2.TM_CCORR)
        diff = (cv2.matchTemplate(canvas**2,kernel,cv2.TM_CCORR) +
                cv2.matchTemplate(known,patch**2,cv2.TM_CCORR) -
                2*cv2.matchTemplate(canvas,patch,cv2.TM_CCORR))
        fits = (diff < 0.25)
        if not fits.any():
            raise ValueError('Original font sheet cannot fit these glyphs')
        score = np.where(fits,overlap.round(),-1)
        y,x = map(int,np.unravel_index(score.argmax(),score.shape))
        area = canvas[y:y+h,x:x+w]
        occupied = known[y:y+h,x:x+w]
        if np.any((area!=patch)&(occupied!=0)):
            raise ValueError('Bitmap overlap differs from the original texel')
        area[:] = patch
        occupied[:] = 1
        lookup[rows] = (x+1,y+1,w-2,h-2)
    return palette[canvas.astype(np.uint8)].tobytes(), [lookup.get(r,(0,0,0,0)) for r in glyphs]

