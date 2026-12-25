"""Inventory SC1 PS2 PSS video and demux the original ADS track for local transcription."""
import argparse
import concurrent.futures
import hashlib
import json
import os
import struct
import subprocess
import wave
from fractions import Fraction
from pathlib import Path

from build_sc1 import ISO
from sc1_disc import ROOT, catalog


IMAGE = ROOT / 'build/SC1_US_zhCN_v004.iso'
OUT = ROOT / 'work/movie_v005/audio'
WHISPER = Path(os.environ.get('SC_WHISPER_DIR', ROOT.parent / 'external_assets/tools/whisper'))
FRAME_RATES = (None, Fraction(24000,1001), Fraction(24), Fraction(25),
               Fraction(30000,1001), Fraction(30), Fraction(50), Fraction(60000,1001), Fraction(60))


def members():
    items = []
    with IMAGE.open('rb') as stream:
        disc = ISO(stream)
        for package in ('SCM_N.IMG','SCLM_N.IMG','SC_N.IMG'):
            entry = disc.files[package]
            def read(p,s):
                return disc.read(entry.offset+p,s)
            for member in catalog(read,entry.size).values():
                if member.path.endswith('.PSS'):
                    if member.compressed or member.size!=member.raw_size:
                        raise ValueError('Unexpected IMG compression')
                    name = Path(member.path).stem
                    items.append((name,package,member.path,entry.offset+member.offset,member.size))
    if len({r[0] for r in items})!=69:
        raise ValueError('Unexpected movie inventory')
    return sorted(items,key=lambda r:(0 if r[0]=='NTSC_INTRO' else 1 if r[1]=='SCLM_N.IMG' else 2,
                                      0 if r[0]=='NTSC_1_1_0_B' else 1,r[0]))


def pts(buf):
    return (buf[0]&14)<<29 | buf[1]<<22 | (buf[2]&254)<<14 | buf[3]<<7 | buf[4]>>1


def inspect(item):
    name,package,path,off,size = item
    with IMAGE.open('rb') as f:
        f.seek(off)
        src=f.read(size)
    video=bytearray()
    tracks={}
    times={}
    p=0
    while p<size-4:
        if src[p:p+3]!=b'\x00\x00\x01':
            raise ValueError(f'{name}: invalid pack at {p:#x}')
        sid=src[p+3]
        end=p+14+(src[p+13]&7) if sid==0xba else p+6+int.from_bytes(src[p+4:p+6],'big')
        if end>size:
            raise ValueError(f'{name}: incomplete packet')
        if sid in (0xe0,0xbd):
            a=p+9+src[p+8]
            if a>end:
                raise ValueError('Invalid PES payload')
            key='video'
            if sid==0xe0:
                video.extend(src[a:end])
            else:
                desc=src[a:a+4]
                if desc[:2]!=b'\xff\xa1':
                    raise ValueError(f'{name}: unknown private stream {desc.hex()}')
                key=desc.hex()
                tracks.setdefault(key,bytearray()).extend(src[a+4:end])
            if src[p+7]&0x80:
                stamp=pts(src[p+9:p+14])
                pair=times.setdefault(key,[stamp,stamp])
                pair[1]=max(pair[1],stamp)
        elif sid not in (0xba,0xbb,0xbe):
            raise ValueError(f'{name}: unknown PES {sid:#x}')
        p=end
    if src[p:]!=b'\x00\x00\x01\xb9':
        raise ValueError('Missing PS end code')
    if len(tracks)>1:
        raise ValueError(f'{name}: select/verify audio tracks: {list(tracks)}')
    seq=video.index(b'\x00\x00\x01\xb3')+4
    dims=int.from_bytes(video[seq:seq+3],'big')
    fps=FRAME_RATES[video[seq+3]&15]
    frames=video.count(b'\x00\x00\x01\x00')
    rate=str(fps)
    meta=dict(name=name,package=package,path=path,offset=off,size=size,pss_sha256=hashlib.sha256(src).hexdigest(),
              width=dims>>12,height=dims&4095,fps=rate,frames=frames,duration_ms=round(frames*1000/fps),
              video_first_pts=times['video'][0],audio=None)
    if not tracks:
        return meta,None
    key,ads=next(iter(tracks.items()))
    if ads[:4]!=b'SShd' or ads[32:36]!=b'SSbd' or struct.unpack_from('<I',ads,36)[0]!=len(ads)-40:
        raise ValueError(f'{name}: ADS header or declared size mismatch')
    _,codec,hz,ch,interleave=struct.unpack_from('<5I',ads,4)
    meta['audio']=dict(stream=key,codec=codec,hz=hz,channels=ch,interleave=interleave,
                       offset_ms=round((times[key][0]-times['video'][0])/90),
                       audio_first_pts=times[key][0],audio_last_pts=times[key][1],ads_sha256=hashlib.sha256(ads).hexdigest())
    return meta,ads


def dump(item):
    meta,ads=inspect(item)
    prefix=OUT/meta['name']
    if ads is not None:
        wav=prefix.with_suffix('.wav')
        if not wav.exists():
            temp=prefix.with_suffix('.partial.wav')
            subprocess.run(['ffmpeg','-v','error','-f','ads','-i','pipe:0','-vn','-ac','1','-ar','16000',
                            '-y',temp],input=ads,check=True)
            temp.replace(wav)
        with wave.open(str(wav),'rb') as f:
            n=f.getnframes()
            if (f.getsampwidth(),f.getnchannels(),f.getframerate())!=(2,1,16000):
                raise ValueError('Invalid WAV')
        meta['audio']['samples_16k']=n
        audio=meta['audio']
        packet_end=(audio['audio_last_pts']-audio['audio_first_pts'])/90
        if not -75<=n/16-packet_end<=250:
            raise ValueError(f"{meta['name']}: decoded audio disagrees with its own final packet {packet_end} / {n/16}")
        # Some story edits continue audio beyond the last picture.
        meta['audio']['tail_vs_video_ms']=round(n/16)+audio['offset_ms']-meta['duration_ms']
    prefix.with_suffix('.meta').write_text(json.dumps(meta,indent=2)+'\n','utf8')
    return meta


def transcribe(meta, gpu=False, language='en'):
    if meta['audio'] is None:
        return
    name=meta['name']
    stem=name if language=='en' else name+'.'+language
    dst=OUT/(stem+'.ready')
    if dst.exists():
        return
    path=OUT/(stem+'.log')
    with path.open('wb') as log:
        exe=OUT.parent/'whisper_gpu/whisper-cli.exe' if gpu else WHISPER/'Release/whisper-cli.exe'
        subprocess.run([exe,'-m','asr-model.bin',
                        '-l',language,'-t','5','-bs','3','-bo','2','-ml','85','-sow','-ojf','-f',name+'.wav','-of',stem],
                       cwd=OUT,stdout=log,stderr=subprocess.STDOUT,check=True)
    segments=json.loads((OUT/(stem+'.json')).read_text('utf8'))['transcription']
    shift=meta['audio']['offset_ms']
    lines=[f"{max(0,s['offsets']['from']+shift)}\t{min(meta['duration_ms'],s['offsets']['to']+shift)}\t{s['text'].strip()}"
           for s in segments if s['text'].strip()]
    tmp=OUT/(stem+'.ready.partial')
    tmp.write_text('\n'.join(lines)+'\n','utf8')
    tmp.replace(dst)
    print('ASR',name,len(lines),flush=True)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('--inventory-only',action='store_true')
    cli.add_argument('--transcribe-existing',action='store_true')
    cli.add_argument('--gpu',action='store_true')
    cli.add_argument('--language',default='en')
    cli.add_argument('--only',nargs='*')
    cli.add_argument('--skip',nargs='*',default=[])
    cli.add_argument('--jobs',type=int,default=2)
    args=cli.parse_args()
    OUT.mkdir(exist_ok=True,parents=True)
    if not args.inventory_only:
        model=OUT/'asr-model.bin'
        if not model.exists():
            os.link(WHISPER/'ggml-medium-q5_0.bin',model)
        if not model.samefile(WHISPER/'ggml-medium-q5_0.bin'):
            raise ValueError('Wrong ASR model')
    inventory=[]
    futures=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        if args.transcribe_existing:
            inventory=json.loads((OUT.parent/'inventory.json').read_text('utf8'))
            jobs=[pool.submit(transcribe,m,args.gpu,args.language) for m in inventory if (not args.only or m['name'] in args.only) and m['name'] not in args.skip]
            for job in concurrent.futures.as_completed(jobs):
                job.result()
            if all(not m['audio'] or (OUT/(m['name']+'.ready')).exists() for m in inventory):
                (OUT.parent/'asr_complete.flag').write_text('69 PSS; complete local ASR for all 27 original audio tracks.\n','utf8')
            return
        for item in members():
            meta=dump(item)
            inventory.append(meta)
            print('INV',meta['name'],meta['duration_ms'],bool(meta['audio']),flush=True)
            if not args.inventory_only and meta['audio']:
                futures.append(pool.submit(transcribe,meta,args.gpu))
        (OUT.parent/'inventory.json').write_text(json.dumps(inventory,indent=2)+'\n','utf8')
        for f in concurrent.futures.as_completed(futures):
            f.result()

if __name__=='__main__':
    main()
