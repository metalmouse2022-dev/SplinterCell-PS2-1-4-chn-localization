"""Execute the linked PSS subtitle instructions against native ABI fixtures."""
import struct
import zlib
from types import FunctionType

import numpy as np

from sc2_movie_player import LAUNCHER_HEAP, NATIVE, PLAYER_CODE, REG
from sc1_movie_tracks import read_overlay
from verify_sc1_movie_player import Fixture, PLAYER, PIXELS, RETURN

BUFFER=0x900000
STATE=PLAYER+0x401c0


class MovieFixture(Fixture):
    def __init__(self,base,labels,code,linked,files=None):
        self.labels=dict(labels,disc_name=labels.get('directory',labels.get('intro_track')))
        self.mem=bytearray(32<<20)
        self.mem[base:base+len(code)]=code
        self.r=[(i<<96)+i for i in range(32)]
        self.r[29]=0x1efdfd0
        self.execute=FunctionType(Fixture.run.__code__,dict(Fixture.run.__globals__,CODE=base,NATIVE=linked))
        self.linked=linked
        self.files=files or {}
        self.file=None
        self.position=None
        self.owned=False
        self.fail=''

    def call(self,pc):
        fn=next(k for k,v in self.linked.items() if v==pc)
        a0,a1,a2,a3=self.r[4:8]
        result=0
        if fn=='STRCPY':
            stop=self.mem.index(0,a1)
            self.mem[a0:a0+stop-a1+1]=self.mem[a1:stop+1]
            result=a0
        elif fn=='OPEN':
            assert self.file is None and a1==1 and a2==0
            path=bytes(self.mem[a0:self.mem.index(0,a0)]).decode('ascii')
            if self.fail=='open':
                result=-1
            else:
                self.file=path
                result=7
        elif fn=='SEEK':
            assert a0==7 and a2==0
            self.position=a1
            result=a1
        elif fn=='ALLOC':
            data,raw=self.files[self.file,self.position]
            assert (a0,a1,a2)==(NATIVE['ALLOCATOR'],64,len(data)+len(raw)) and not self.owned
            self.owned=True
            result=BUFFER
        elif fn=='READ':
            assert (a0,a1)==(7,BUFFER)
            data,_=self.files[self.file,self.position]
            assert a2==len(data)
            self.mem[a1:a1+a2]=data
            result=a2-(self.fail=='short')
        elif fn=='INFLATE':
            data,raw=self.files[self.file,self.position]
            assert (a0,a2,a3)==(BUFFER+len(data),BUFFER,len(data))
            assert self.read(a1,8)==len(raw)
            if self.fail=='inflate':
                result=-3
            else:
                unpacked=zlib.decompress(self.mem[a2:a2+a3])
                assert unpacked==raw
                self.mem[a0:a0+len(raw)]=raw
        elif fn=='CLOSE':
            assert a0==7 and self.file is not None
            self.file=None
        elif fn=='FREE':
            assert (a0,a1)==(NATIVE['ALLOCATOR'],BUFFER) and self.owned
            self.owned=False
        else:
            raise AssertionError(f'Unexpected native callback: {fn}')
        for i in (*range(2,16),24,25):
            self.r[i]=0xa5000000+i
        self.r[2]=result&0xffffffff

    def run(self,*args,**regs):
        self.execute(self,*args,**regs)

    def filename(self,name,track=0):
        scratch=0x580000
        self.mem[scratch:scratch+len(name)+1]=name+b'\0'
        self.write(PLAYER+0x401b0,track,1)
        self.run('open_sub',RETURN,a0=PLAYER+0xb8,a1=scratch)
        assert self.mem[PLAYER+0xb8:PLAYER+0xb8+len(name)+1]==name+b'\0'

    def stream(self):
        self.run('open_stream',NATIVE['PSS_ENTRY'],a0=PLAYER+0xb8,
                 a1=PLAYER+0xac,a2=0,a3=0,t0=0x1eff000)
        assert self.r[4:9]==[PLAYER+0xb8,PLAYER+0xac,0,0,0x1eff000] and self.file is None

    def picture(self,frame,block):
        w,h=640,448
        size=w*h*4
        self.mem[PIXELS:PIXELS+size]=bytes(size)
        self.write(PLAYER,w,4)
        self.write(PLAYER+4,h,4)
        self.write(PLAYER+0x48,PIXELS,4)
        self.write(STATE+4,frame-1,4)
        self.run('draw_sub',self.linked['RESUME'],a0=PLAYER,a1=0xabcdef)
        assert self.r[4:6]==[PLAYER,0]
        tiles=np.frombuffer(self.mem,'<u4',w*h,PIXELS).reshape(w//16,h//16,16,16)
        actual=tiles.transpose(1,2,0,3).reshape(h,w)
        expected=read_overlay(block,frame,w,h) if block else np.zeros((h,w),np.uint8)
        np.testing.assert_array_equal(actual,np.asarray([0,0x80000000,0x80ffffff],dtype='<u4')[expected])


def verify(directory,blocks,labels,code,intro,intro_labels,intro_code):
    files={}
    for name,info in directory.items():
        data=zlib.compress(blocks[name],9).ljust(info['stored'],b'\0')
        files[f'cdrom0:\\{info["archive"]};1',info['offset']]=(data,blocks[name])
    cpu=MovieFixture(PLAYER_CODE,labels,code,NATIVE,files)
    for name,block in blocks.items():
        cpu.filename(b'NTSC\\MOVIE\\'+name.lower().encode()+b'.pss;1')
        cpu.stream()
        assert cpu.owned and cpu.read(STATE,4)>BUFFER
        first,stop=struct.unpack_from('<II',block,16)
        for frame in (first-1,first,stop-1,stop):
            cpu.picture(frame,block)
        cpu.run('close_sub',NATIVE['NATIVE_STOP'],a0=PLAYER)
        assert not cpu.owned and not cpu.read(STATE,4)
    first=next(iter(blocks)).encode()+b'.PSS'
    for name,track,fail in ((b'CREDITS.PSS',0,''),(first,1,''),(first+b'.old',0,''),
                            (first,0,'open'),(first,0,'short'),(first,0,'inflate')):
        cpu.fail=fail
        cpu.filename(name,track)
        cpu.stream()
        assert not cpu.read(STATE,4) and not cpu.owned
    cpu=MovieFixture(LAUNCHER_HEAP,intro_labels,intro_code,dict(STRCPY=0x217f20,RESUME=0x284950))
    for name in (b'INTRO',b'NTSC\\MOVIE\\intro.pss;1'):
        cpu.filename(name)
        assert cpu.read(STATE,4)==intro_labels['intro_track']
        first,stop=struct.unpack_from('<II',intro,16)
        for frame in (first-1,first,stop-1,stop):
            cpu.picture(frame,intro)
    for name in (b'LOGO.PSS',b'BACK',b'INTRO.PSX',b'INTRO.PSSX',b'INTRO.PSS;2',b'INTRODESC'):
        cpu.filename(name)
        assert not cpu.read(STATE,4)
