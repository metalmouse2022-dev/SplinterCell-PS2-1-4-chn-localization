"""Read English audio from the original PSS streams on the v007 disc."""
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

import pycdlib

from sc2_disc import ROOT, catalog

ISO = ROOT / 'build/SC2_US_zhCN_v007.iso'
WORK = ROOT / 'backup/work/movie_v008'
ASR = ROOT.parent / 'sc1-splinter-cell/work/movie_v005'
RATES = (None, Fraction(24000,1001), Fraction(24), Fraction(25),
         Fraction(30000,1001), Fraction(30), Fraction(50), Fraction(60000,1001), Fraction(60))


def inventory():
    disc = pycdlib.PyCdlib()
    disc.open(str(ISO))
    try:
        with ISO.open('rb') as f:
            for owner in ('LOADER_N.IMG', 'SWLM_N.IMG'):
                record = disc.get_record(iso_path=f'/{owner};1')
                start = record.extent_location()*2048
                def read(p, n):
                    f.seek(start+p)
                    return f.read(n)
                for member in catalog(read,record.get_data_length()).values():
                    if member.path.endswith('.PSS'):
                        if member.compressed or member.size!=member.raw_size:
                            raise ValueError('Compressed PSS inside IMG')
                        yield dict(name=Path(member.path).stem, owner=owner, path=member.path,
                                   offset=start+member.offset, size=member.size)
    finally:
        disc.close()


def packets(data):
    p=0
    while p<len(data)-4:
        if data[p:p+3]!=b'\0\0\1':
            raise ValueError(f'Invalid PSS packet at {p:#x}')
        sid=data[p+3]
        end=p+14+(data[p+13]&7) if sid==0xba else p+6+int.from_bytes(data[p+4:p+6],'big')
        if end>len(data):
            raise ValueError('Truncated PSS packet')
        if sid in (0xe0,0xbd):
            start=p+9+data[p+8]
            field=data[p+9:p+14]
            stamp=((field[0]&14)<<29 | field[1]<<22 | (field[2]&254)<<14 | field[3]<<7 | field[4]>>1
                   if data[p+7]&0x80 else None)
            if start>end:
                raise ValueError('Invalid PES header')
            yield sid,start,end,stamp
        elif sid not in (0xba,0xbb,0xbe):
            raise ValueError(f'Unexpected PSS stream {sid:#x}')
        p=end
    if data[p:]!=b'\0\0\1\xb9':
        raise ValueError('Missing PSS end marker')


def inspect(meta):
    with ISO.open('rb') as fp:
        fp.seek(meta['offset'])
        data=fp.read(meta['size'])
    video=bytearray()
    tracks={}
    starts={}
    for sid,a,b,pts in packets(data):
        if sid==0xe0:
            key='video'
            video.extend(data[a:b])
        else:
            tag=data[a:a+4]
            if tag[:2]!=b'\xff\xa1':
                raise ValueError(f'{meta["name"]}: unexpected audio tag {tag.hex()}')
            key=tag.hex()
            tracks.setdefault(key,bytearray()).extend(data[a+4:b])
        if pts is not None:
            starts.setdefault(key,pts)
    at=video.index(b'\0\0\1\xb3')+4
    wh=int.from_bytes(video[at:at+3],'big')
    fps=RATES[video[at+3]&15]
    frames=video.count(b'\0\0\1\0')
    result=dict(meta,width=wh>>12,height=wh&4095,frames=frames,fps=str(fps),
                duration_ms=round(frames*1000/fps),sha256=hashlib.sha256(data).hexdigest(),audio=[])
    for key,ads in tracks.items():
        if ads[:4]!=b'SShd' or ads[32:36]!=b'SSbd' or struct.unpack_from('<I',ads,36)[0]!=len(ads)-40:
            raise ValueError(f'{meta["name"]}: bad ADS header')
        result['audio'].append(dict(stream=key,offset_ms=round((starts[key]-starts['video'])/90),
                                    sha256=hashlib.sha256(ads).hexdigest()))
    return result, tracks


def transcribe(meta, ads, index=0):
    stem=meta['name'] if index==0 else f'{meta["name"]}.track{index}'
    wav=WORK/f'{stem}.wav'
    if not wav.is_file():
        partial=WORK/f'{stem}.partial.wav'
        subprocess.run(['ffmpeg','-v','error','-y','-f','ads','-i','pipe:0','-ac','1','-ar','16000',partial],
                       input=ads,check=True)
        partial.replace(wav)
    with wave.open(str(wav),'rb') as fp:
        meta['audio'][index]['samples_16k']=fp.getnframes()
    if (WORK/f'{stem}.json').is_file():
        return
    model=WORK/'asr-model.bin'
    exe=ASR/'whisper_gpu/whisper-cli.exe'
    with (WORK/f'{stem}.log').open('wb') as log:
        subprocess.run([exe,'-m',model.name,'-l','en','-t','5','-bs','4','-bo','2','-ml','85',
                        '-sow','-ojf','-f',wav.name,'-of',stem],
                       cwd=WORK,stdout=log,stderr=subprocess.STDOUT,check=True)
    print('ASR',stem,flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inventory-only',action='store_true')
    parser.add_argument('--only',nargs='*')
    parser.add_argument('--track',type=int,default=0)
    args=parser.parse_args()
    WORK.mkdir(parents=True,exist_ok=True)
    model=WORK/'asr-model.bin'
    if not args.inventory_only and not model.exists():
        os.link(ASR/'audio/asr-model.bin',model)
    result=[]
    jobs=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        for entry in inventory():
            meta,tracks=inspect(entry)
            result.append(meta)
            print(meta['owner'],meta['name'],meta['duration_ms'],list(tracks),flush=True)
            wanted=entry['name'] in (args.only or ('INTRO',)) or (not args.only and entry['owner']=='SWLM_N.IMG')
            if not args.inventory_only and wanted and tracks:
                jobs.append(pool.submit(transcribe,meta,list(tracks.values())[args.track],args.track))
        (WORK/'inventory.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')
        for job in jobs:
            job.result()
        (WORK/'inventory.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf8')


if __name__=='__main__':
    main()
