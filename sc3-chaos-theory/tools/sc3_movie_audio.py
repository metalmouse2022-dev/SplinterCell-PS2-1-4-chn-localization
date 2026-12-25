"""SC3 PS2 offline movie sources, track extraction and local English transcription."""
import concurrent.futures
import json
import os
import struct
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pycdlib
from numba import njit
from build_sc3_pilot import ROOT, LIB, View, read_catalog, build_input
from extract_scda_movie_voice import STEPS, STEP_CHANGE

ISO=build_input('SC3_US_zhCN_v005.iso')
WORK=ROOT/'work/movie_v006'
FONTS = LIB / 'fonts'
WHISPER = Path(os.environ.get('SC_WHISPER_DIR', LIB / 'tools/whisper'))
STEPS_I=np.array(STEPS,dtype=np.int32)
CHANGES=np.array(STEP_CHANGE,dtype=np.int32)

def entries(stream):
    v=View(stream,771852*2048,1404665880)
    items=[(e.name.rsplit('\\',1)[-1][:-4].lower(),v,e,'SC3_OFF') for e in read_catalog(v.read,v.size).entries]
    fs=pycdlib.PyCdlib();fs.open(str(ISO))
    try:
        for n in ('logos','teaser','backmenu'):
            r=fs.get_record(iso_path='/VIDEOS/'+n.upper()+'.INT;1')
            size=r.get_data_length()
            items.append((n,View(stream,r.extent_location()*2048,size),SimpleNamespace(offset=0,size=size),'SLUS'))
    finally:fs.close()
    return items

def inspect(v,e):
    h=struct.unpack('<If8I',v.read(e.offset,40))
    _,fps,step,n,layers,flags,vsize,aux,asize,extra=h
    if not 0<n<=10000 or not 0<step<=30 or aux or extra:raise ValueError('Unexpected INT container')
    chunks=struct.unpack(f'<{n+1}I',v.read(e.offset+40,4*(n+1)))
    off=40+4*(n+1);video=v.read(e.offset+off,vsize);off+=vsize
    w,h,_,_,frames,vend=struct.unpack_from('<6I',video,100)
    if vsize!=132+frames*4 or not (n-1)*step<frames<=n*step:raise ValueError('Frame directory mismatch')
    frame_offsets=struct.unpack_from(f'<{frames}I',video,132)+(vend,)
    tracks=[];formats=[]
    for _ in range(layers):
        header=v.read(e.offset+off,asize);off+=asize
        ms,coding,bits,ch,hz=struct.unpack_from('<5I',header)
        if (coding,bits)!=(2,16) or ch not in (1,2) or hz not in (24000,32000,48000) or asize!=20+4*(n+1):raise ValueError('Audio format')
        formats.append((ch,hz));tracks.append(struct.unpack_from(f'<{n+1}I',header,20))
    base=(off+63)&~63
    if base+chunks[-1]!=e.size:raise ValueError('INT extent')
    streams=[]
    for i in range(n):
        vl=frame_offsets[min(frames,(i+1)*step)]-frame_offsets[i*step]
        sizes=[t[i+1]-t[i] for t in tracks]
        if not 0<=chunks[i+1]-chunks[i]-vl-sum(sizes)<64:raise ValueError('INT block')
        streams.append((e.offset+base+chunks[i]+vl,sizes))
    return dict(width=w*16,height=h*16,frames=frames,fps=fps,tracks=layers,formats=formats),streams

@njit
def deltas(raw,channels,prev,idx):
    out=np.empty(raw.size*(2//channels),np.int16)
    at=0
    for b in raw:
        both=0
        for side in range(2):
            ch=side%channels
            val=(np.int32(b)>>4) if side==0 else (np.int32(b)&15)
            inc=STEPS_I[idx[ch]]*(2*(val&7)+1)//8
            prev[ch]=max(-32768,min(32767,prev[ch]+(-inc if val&8 else inc)))
            idx[ch]=max(0,min(88,idx[ch]+CHANGES[val&7]))
            if channels==1:out[at]=prev[ch];at+=1
            else:both+=prev[ch]
        if channels==2:out[at]=both//2;at+=1
    return out

def audio_track(v,streams,meta,index=0):
    ch,hz=meta['formats'][index]
    buf=b''.join(v.read(p+sum(sizes[:index]),sizes[index]) for p,sizes in streams)
    if buf[0]!=5 or struct.unpack_from('<H',buf,14)[0]!=10:raise ValueError('IMA header')
    prev=np.array([struct.unpack_from('<h',buf,16+j*4)[0] for j in range(ch)],dtype=np.int32)
    idx=np.array([buf[18+j*4] for j in range(ch)],dtype=np.int32)
    if max(idx)>88:raise ValueError('IMA state')
    first=np.frombuffer(buf,dtype='<i2',count=10*ch,offset=28).reshape(10,ch).astype(np.int32).sum(axis=1)//ch
    samples=deltas(np.frombuffer(buf,np.uint8,offset=28+20*ch),ch,prev,idx)
    if abs((len(samples)+10)/hz-meta['frames']/meta['fps'])>1:raise ValueError('Audio length disagrees with video')
    return first.astype('<i2').tobytes()+samples.tobytes(),hz

def transcribe(name):
    prefix=WORK/name
    if prefix.with_suffix('.ready').exists():return
    with ISO.open('rb') as f:
        _,view,e,_=next(row for row in entries(f) if row[0]==name)
        meta,chunks=inspect(view,e)
        pcm,hz=audio_track(view,chunks,meta)
    wav=prefix.with_suffix('.wav')
    subprocess.run(['ffmpeg','-loglevel','error','-y','-f','s16le','-ar',str(hz),'-ac','1','-i','pipe:0','-ar','16000',str(wav)],input=pcm,check=True)
    with prefix.with_suffix('.log').open('wb') as log:
        subprocess.run([str(WHISPER/'Release/whisper-cli.exe'),'-m','asr-model.bin',
              '-l','en','-t','5','-bs','3','-bo','2','-ml','85','-sow','-ojf','-f',wav.name,'-of',name],
              cwd=WORK,stdout=log,stderr=subprocess.STDOUT,check=True)
    rows=json.loads(prefix.with_suffix('.json').read_text('utf-8'))['transcription']
    prefix.with_suffix('.ready').write_text('\n'.join(f"{r['offsets']['from']}\t{r['offsets']['to']}\t{r['text'].strip()}" for r in rows),encoding='utf-8')
    print(name,len(rows),flush=True)

if __name__=='__main__':
    WORK.mkdir(parents=True,exist_ok=True)
    model=WORK/'asr-model.bin'
    if not model.exists():os.link(WHISPER/'ggml-medium-q5_0.bin',model)
    if not model.samefile(WHISPER/'ggml-medium-q5_0.bin'):raise ValueError('Unexpected ASR model')
    with ISO.open('rb') as f:
        meta={}
        for name,v,e,player in entries(f):
            props,_=inspect(v,e)
            meta[name]=dict(**props,player=player)
    (WORK/'inventory.json').write_text(json.dumps(meta,indent=2),encoding='utf-8')
    names=[n for n,m in meta.items() if m['player']=='SC3_OFF' and m['tracks'] and not n.startswith('movieteaser_')]
    names.sort(key=lambda n:(0 if n.endswith(('_intro','_outro')) else 1,meta[n]['frames']/meta[n]['fps']))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        jobs={pool.submit(transcribe,n):n for n in names}
        for future in concurrent.futures.as_completed(jobs):
            try:future.result()
            except Exception as err:print('FAILED',jobs[future],repr(err),flush=True);raise
