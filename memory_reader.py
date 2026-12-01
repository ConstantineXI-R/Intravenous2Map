"""Read-only external LuaJIT GC64 probe for this installed Intravenous 2 build.

Only PROCESS_QUERY_INFORMATION | PROCESS_VM_READ is requested. No injection,
remote execution, process suspension, debug attachment, or process writes.
"""
import argparse
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime
import json
import math
import os
from pathlib import Path
import struct
import sys
import time

PTR_MASK=(1<<47)-1
TAG_STRING=0xfffd800000000000
TAG_TABLE=0xfffa000000000000
TAG_MASK=((1<<64)-1)^PTR_MASK
HERE=Path(__file__).resolve().parent
K=C.WinDLL('kernel32',use_last_error=True)


class MemoryInfo(C.Structure):
    _fields_=[('BaseAddress',C.c_void_p),('AllocationBase',C.c_void_p),
              ('AllocationProtect',W.DWORD),('PartitionId',W.WORD),
              ('RegionSize',C.c_size_t),('State',W.DWORD),('Protect',W.DWORD),('Type',W.DWORD)]


class ProcessEntry(C.Structure):
    _fields_=[('dwSize',W.DWORD),('cntUsage',W.DWORD),('th32ProcessID',W.DWORD),
              ('th32DefaultHeapID',C.c_size_t),('th32ModuleID',W.DWORD),
              ('cntThreads',W.DWORD),('th32ParentProcessID',W.DWORD),
              ('pcPriClassBase',W.LONG),('dwFlags',W.DWORD),('szExeFile',W.WCHAR*260)]


K.OpenProcess.argtypes=[W.DWORD,W.BOOL,W.DWORD];K.OpenProcess.restype=W.HANDLE
K.CloseHandle.argtypes=[W.HANDLE]
K.ReadProcessMemory.argtypes=[W.HANDLE,C.c_void_p,C.c_void_p,C.c_size_t,C.POINTER(C.c_size_t)]
K.ReadProcessMemory.restype=W.BOOL
K.VirtualQueryEx.argtypes=[W.HANDLE,C.c_void_p,C.POINTER(MemoryInfo),C.c_size_t]
K.VirtualQueryEx.restype=C.c_size_t
K.CreateToolhelp32Snapshot.argtypes=[W.DWORD,W.DWORD];K.CreateToolhelp32Snapshot.restype=W.HANDLE
K.Process32FirstW.argtypes=[W.HANDLE,C.POINTER(ProcessEntry)];K.Process32FirstW.restype=W.BOOL
K.Process32NextW.argtypes=[W.HANDLE,C.POINTER(ProcessEntry)];K.Process32NextW.restype=W.BOOL
K.QueryFullProcessImageNameW.argtypes=[W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD)]
K.QueryFullProcessImageNameW.restype=W.BOOL


def game_pid():
    snapshot=K.CreateToolhelp32Snapshot(2,0)
    if snapshot in (None,C.c_void_p(-1).value): raise C.WinError(C.get_last_error())
    try:
        entry=ProcessEntry();entry.dwSize=C.sizeof(entry)
        ok=K.Process32FirstW(snapshot,C.byref(entry))
        while ok:
            if entry.szExeFile.lower()=='intravenous2.exe': return entry.th32ProcessID
            ok=K.Process32NextW(snapshot,C.byref(entry))
    finally:K.CloseHandle(snapshot)
    return None


class Memory:
    def __init__(self,pid):
        self.pid=pid
        self.handle=K.OpenProcess(0x400|0x10,False,pid)
        if not self.handle:raise C.WinError(C.get_last_error())
        self.string_cache={}
        self.read_calls=0
        buf=C.create_unicode_buffer(32768);size=W.DWORD(len(buf))
        if not K.QueryFullProcessImageNameW(self.handle,0,buf,C.byref(size)):
            self.close();raise C.WinError(C.get_last_error())
        self.image_path=buf.value

    def close(self):
        if self.handle:K.CloseHandle(self.handle);self.handle=None

    def read(self,address,size):
        if size<0 or size>64*1024*1024 or not (0x10000<=address<=PTR_MASK):
            raise ValueError('Invalid address or size')
        buf=C.create_string_buffer(size);got=C.c_size_t()
        self.read_calls+=1
        ok=K.ReadProcessMemory(self.handle,address,buf,size,C.byref(got))
        if not ok or got.value!=size:raise OSError(f'Unreadable memory at {address:#x} ({got.value}/{size})')
        return buf.raw

    def regions(self):
        result=[];address=0
        while address<PTR_MASK:
            info=MemoryInfo()
            if not K.VirtualQueryEx(self.handle,address,C.byref(info),C.sizeof(info)):break
            base=info.BaseAddress or 0;size=info.RegionSize
            if info.State==0x1000 and info.Type==0x20000 and not info.Protect&0x100 and info.Protect&255 in (4,8,0x40,0x80):
                result.append((base,size))
            if base+size<=address:break
            address=base+size
        return result

    def chunks(self,regions):
        for base,size in regions:
            offset=0
            while offset<size:
                length=min(4*1024*1024,size-offset)
                try:yield base+offset,self.read(base+offset,length)
                except OSError:pass
                if offset+length==size:break
                offset+=length-128

    def string(self,address):
        if address in self.string_cache:return self.string_cache[address]
        header=self.read(address,24)
        if header[9]!=4:raise ValueError('Not a GCstr')
        length=struct.unpack_from('<I',header,20)[0]
        if length>16384:raise ValueError('String too long')
        value=self.read(address+24,length).decode('utf-8',errors='replace') if length else ''
        self.string_cache[address]=value
        return value

    def decode(self,word):
        tag=word&TAG_MASK
        if word==0xffffffffffffffff:return None
        if tag==TAG_TABLE:return {'table':word&PTR_MASK}
        if tag==TAG_STRING:return self.string(word&PTR_MASK)
        if tag==0xffff000000000000:return False
        if tag==0xfffe800000000000:return True
        if (word>>47)<0x1fff2:
            value=struct.unpack('<d',struct.pack('<Q',word))[0]
            return value if math.isfinite(value) else None
        return {'tag':hex(tag),'pointer':word&PTR_MASK}

    def table(self,address,include_array=True,wanted=None):
        header=self.read(address,64)
        if header[9]!=11:raise ValueError('Not a GCtab')
        array=struct.unpack_from('<Q',header,16)[0]
        node=struct.unpack_from('<Q',header,40)[0]
        asize,hmask=struct.unpack_from('<II',header,48)
        if hmask>131071 or asize>262144 or (hmask and ((hmask+1)&hmask)):
            raise ValueError('Implausible GCtab dimensions')
        result={}
        if node:
            rows=self.read(node,(hmask+1)*24)
            for offset in range(0,len(rows),24):
                value,key,_=struct.unpack_from('<QQQ',rows,offset)
                if value==0xffffffffffffffff:continue
                k=self.decode(key)
                if isinstance(k,(str,int,float,bool)) and k is not None:
                    if wanted is not None and k not in wanted:continue
                    result[k]=self.decode(value)
        if include_array and asize:
            values=self.read(array,asize*8)
            for i in range(asize):
                word=struct.unpack_from('<Q',values,i*8)[0]
                if word!=0xffffffffffffffff:result[i]=self.decode(word)
        return result

    def inherited_fields(self,address,wanted):
        """Follow table-based __index only; never execute Lua metamethods."""
        missing=set(wanted);result={};visited=set()
        for _ in range(12):
            if not missing or address in visited:break
            visited.add(address)
            found=self.table(address,False,wanted=missing)
            result.update(found);missing.difference_update(found)
            if not missing:break
            header=self.read(address,64)
            meta=struct.unpack_from('<Q',header,32)[0]
            if not meta:break
            index=table_ptr(self.table(meta,False,wanted={'__index'}).get('__index'))
            if not index:break
            address=index
        return result

    def find_world(self):
        regions=self.regions()
        print(json.dumps({'scan_private_rw_mib':round(sum(s for _,s in regions)/1048576,1),'regions':len(regions)}),flush=True)
        seeds=set()
        needle=b'worldObject\x00'
        for base,data in self.chunks(regions):
            start=0
            while True:
                i=data.find(needle,start)
                if i<0:break
                start=i+1
                if i>=24 and data[i-15]==4 and struct.unpack_from('<I',data,i-4)[0]==11:
                    seeds.add(base+i-24)
        print(json.dumps({'world_key_strings':[hex(x) for x in seeds]}),flush=True)
        patterns=[struct.pack('<Q',TAG_STRING|x) for x in seeds]
        seen=set()
        for base,data in self.chunks(regions):
            for needle in patterns:
                start=0
                while True:
                    i=data.find(needle,start)
                    if i<0:break
                    start=i+1
                    if i<8:continue
                    value=struct.unpack_from('<Q',data,i-8)[0]
                    if value&TAG_MASK!=TAG_TABLE:continue
                    address=value&PTR_MASK
                    if address in seen:continue
                    seen.add(address)
                    try:
                        fields=self.table(address,False,wanted={'npcs','fighterNPCs'})
                        if isinstance(fields.get('npcs'),dict) and isinstance(fields.get('fighterNPCs'),dict):
                            return address
                    except (OSError,ValueError):continue
        return None


def table_ptr(value):
    return value.get('table') if isinstance(value,dict) else None


def sample(mem,world):
    map_keys={'width','height','tileWidth','tileHeight','mapName','mapID','xC','yC','mapW','mapH','gridWidth','gridHeight','realW','realH'}
    w=mem.table(world,False,wanted={'npcs','fighterNPCs'}|map_keys)
    refs=mem.table(table_ptr(w['npcs']))
    fighter_refs=mem.table(table_ptr(w['fighterNPCs']))
    fighters={table_ptr(v) for v in fighter_refs.values() if table_ptr(v)}
    actors=[]
    for key,value in refs.items():
        ptr=table_ptr(value)
        if not ptr:continue
        a=mem.table(ptr,False,wanted={'id','x','y','viewAngle','alertnessID','state','health','dead','moveType','moveSpeed','relationshipBitmask','enemyInSight','unconscious'})
        inherited=mem.inherited_fields(ptr,{'ENEMY','class','relationshipBitmask'})
        state_id=None
        if table_ptr(a.get('state')):
            state_id=mem.inherited_fields(table_ptr(a['state']),{'id'}).get('id')
        row={'address':hex(ptr),'npc_index':key,'fighter':ptr in fighters,'id':a.get('id'),
             'x':a.get('x'),'y':a.get('y'),'view_angle':a.get('viewAngle'),
             'alertness_id':a.get('alertnessID'),'state':state_id,
             'health':a.get('health'),'dead':a.get('dead'),
             'move_type':a.get('moveType'),'configured_move_speed':a.get('moveSpeed'),
             'class':inherited.get('class'),'enemy':inherited.get('ENEMY'),
             'relationship_bitmask':inherited.get('relationshipBitmask'),'enemy_in_sight':a.get('enemyInSight'),
             'unconscious':a.get('unconscious')}
        actors.append(row)
    return {'timestamp':datetime.now().astimezone().isoformat(),'pid':mem.pid,
            'world_address':hex(world),'npc_count':len(actors),'fighter_count':len(fighters),
            'map':{k:v for k,v in w.items() if isinstance(k,str) and k in map_keys},
            'actors':actors}


def main():
    sys.stdout.reconfigure(encoding='utf-8',errors='replace')
    ap=argparse.ArgumentParser();ap.add_argument('--pid',type=int);ap.add_argument('--world',type=lambda x:int(x,0))
    ap.add_argument('--seconds',type=float,default=0);ap.add_argument('--hz',type=float,default=5)
    args=ap.parse_args();pid=args.pid or game_pid()
    if not pid:
        print(json.dumps({'status':'game_not_running'}));return 2
    mem=Memory(pid)
    try:
        expected=Path(r'D:\ProgramFiles\Steam\steamapps\common\Intravenous 2\intravenous2.exe')
        if Path(mem.image_path).resolve()!=expected.resolve():raise RuntimeError('Unexpected process image')
        print(json.dumps({'pid':pid,'image':mem.image_path,'access':'QUERY_INFORMATION | VM_READ'}),flush=True)
        world=args.world or mem.find_world()
        if not world:
            print(json.dumps({'status':'world_not_found','hint':'Enter a level with NPCs'}));return 3
        print(json.dumps({'world_address':hex(world)}),flush=True)
        path=HERE/('live-samples-'+datetime.now().strftime('%Y%m%d-%H%M%S-%f')+'.jsonl')
        finish=time.monotonic()+args.seconds;previous={};movement=set();alerts=set();count=0;timings=[];previous_time=None
        with path.open('x',encoding='utf-8') as out:
            while True:
                t=time.monotonic()
                try:frame=sample(mem,world)
                except (OSError,ValueError,KeyError) as exc:
                    print(json.dumps({'read_error':str(exc)}),flush=True);break
                elapsed=time.monotonic()-t;timings.append(elapsed)
                for a in frame['actors']:
                    old=previous.get(a['address'])
                    a['moving']=None;a['estimated_velocity_x']=None;a['estimated_velocity_y']=None
                    if old:
                        if all(isinstance(v,(int,float)) for v in (a['x'],a['y'],old['x'],old['y'])):
                            dx=a['x']-old['x'];dy=a['y']-old['y']
                            a['moving']=math.hypot(dx,dy)>0.05
                            if previous_time is not None and t>previous_time:
                                a['estimated_velocity_x']=dx/(t-previous_time)
                                a['estimated_velocity_y']=dy/(t-previous_time)
                            if a['moving']:movement.add(a['address'])
                        if a['alertness_id']!=old['alertness_id']:alerts.add(a['address'])
                    previous[a['address']]=a
                previous_time=t
                out.write(json.dumps(frame,ensure_ascii=False)+'\n');out.flush();count+=1
                if count==1:
                    preview={k:v for k,v in frame.items() if k!='actors'}
                    preview['actors_preview']=frame['actors'][:5]
                    print(json.dumps(preview,ensure_ascii=False),flush=True)
                if time.monotonic()>=finish:break
                time.sleep(max(0,1/args.hz-elapsed))
        print(json.dumps({'samples':count,'moving_npcs':len(movement),'alert_changes':len(alerts),
                          'mean_sample_ms':round(sum(timings)/len(timings)*1000,2) if timings else None,
                          'read_calls':mem.read_calls,'output':str(path)},ensure_ascii=False),flush=True)
    finally:mem.close()
    return 0


if __name__=='__main__':raise SystemExit(main())
