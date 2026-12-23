"""Read-only Windows x64 PDH counters. Raw process and adapter identifiers stay in memory."""
import ctypes as c
import re
import time

from agent.win_guard import require_cuda


class Unavailable(Exception):
    """A diagnostic could not establish a stable identity or valid samples."""


def creation_times(pids):
    require_cuda()
    kernel=c.WinDLL('kernel32',use_last_error=True)
    kernel.OpenProcess.restype=c.c_void_p
    result={}
    for pid in pids:
        handle=c.c_void_p(kernel.OpenProcess(0x1000,False,c.c_uint32(pid)))  # QUERY_LIMITED_INFORMATION
        if not handle.value:
            continue
        try:
            times=[c.c_uint64() for _ in range(4)]
            if kernel.GetProcessTimes(handle,*(c.byref(t) for t in times)):
                result[pid]=times[0].value
        finally:
            kernel.CloseHandle(handle)
    return result


def adapter_address(luid):
    """Translate the engine's LUID to a PCI bus/device/function for comparison with NVIDIA."""
    require_cuda()
    dll=c.WinDLL('gdi32')
    high,low=luid
    opened=(c.c_uint32*3)(low,high,0)  # D3DKMT_OPENADAPTERFROMLUID
    if dll.D3DKMTOpenAdapterFromLuid(c.byref(opened))!=0:
        raise Unavailable('adapter')
    handle=c.c_uint32(opened[2])
    try:
        class Query(c.Structure):
            _fields_=[('adapter',c.c_uint32),('kind',c.c_int32),
                      ('data',c.c_void_p),('size',c.c_uint32)]
        address=(c.c_uint32*3)()
        query=Query(handle.value,6,c.addressof(address),c.sizeof(address))  # KMTQAITYPE_ADAPTERADDRESS
        if dll.D3DKMTQueryAdapterInfo(c.byref(query))!=0:
            raise Unavailable('adapter')
        return tuple(address)
    finally:
        dll.D3DKMTCloseAdapter(c.byref(handle))


class Value(c.Structure):
    _fields_=[('status',c.c_uint32),('value',c.c_double)]


class Item(c.Structure):
    _fields_=[('name',c.c_wchar_p),('counter',Value)]


def formatted(pdh,counter):
    fetch=pdh.PdhGetFormattedCounterArrayW
    fetch.restype=c.c_uint32
    size,count=c.c_uint32(),c.c_uint32()
    fmt=0x200|0x8000  # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
    if fetch(counter,fmt,c.byref(size),c.byref(count),None)!=0x800007d2 or not 0<size.value<=16<<20:
        raise Unavailable('counter')
    buf=c.create_string_buffer(size.value)
    if (fetch(counter,fmt,c.byref(size),c.byref(count),buf)!=0 or not count.value
            or count.value*c.sizeof(Item)>c.sizeof(buf)):
        raise Unavailable('counter')
    items=c.cast(buf,c.POINTER(Item))
    return [(items[i].name,items[i].counter.status,items[i].counter.value) for i in range(count.value)]


def sample(check):
    """Three observations, yielding two rates. Never wait for the GPU to become idle."""
    require_cuda()
    pdh=c.WinDLL('pdh')
    query,counter=c.c_void_p(),c.c_void_p()
    if pdh.PdhOpenQueryW(None,0,c.byref(query))!=0:
        raise Unavailable('counter')
    try:
        path=r'\GPU Engine(*)\Utilization Percentage'
        if pdh.PdhAddEnglishCounterW(query,path,0,c.byref(counter))!=0:
            raise Unavailable('counter')
        frames=[]
        for i in range(3):
            if i:
                time.sleep(1)
            check()
            if pdh.PdhCollectQueryData(query)!=0:
                raise Unavailable('counter')
            if i:
                frames.append(formatted(pdh,counter))
        return frames
    finally:
        pdh.PdhCloseQuery(query)


INSTANCE=re.compile(r'pid_(\d+)_luid_0x([0-9a-f]{1,8})_0x([0-9a-f]{1,8})_phys_(\d+)_eng_(\d+)_engtype_(.+)',re.I)
COMPUTE=re.compile(r'(?:compute|cuda)(?:_?[0-9]+)?',re.I)


# A label may be supplied by the driver. Never send the label, instance name, PID
# or adapter identifier to the extension. Only exact Compute/CUDA labels count.
ENGINE=re.compile(r'(3d|copy|videodecode|videoencode|videoprocessing|overlay|security|crypto|vr|other)(?:_?[0-9]+)?',re.I)


def family(label):
    if COMPUTE.fullmatch(label):
        return 'cuda' if label.lower().startswith('cuda') else 'compute'
    match=ENGINE.fullmatch(label)
    if match:
        return match[1].lower()
    if re.search('compute|cuda',label,re.I):
        return 'unconfirmed'
    return 'unknown'


def analyse(frames,pids,pci):
    """Count rows on the matching GPU separately from those tied to the target processes."""
    if len(frames)!=2:
        raise Unavailable('counter')
    addresses={}
    adapters=set()
    parsed=[]
    for frame in frames:
        rows=[]
        for name,status,value in frame:
            match=INSTANCE.fullmatch(name or '')
            if not match:
                raise Unavailable('mapping')
            pid=int(match[1])
            luid=int(match[2],16),int(match[3],16)
            physical=int(match[4])
            if pid in pids:
                if luid not in addresses:
                    addresses[luid]=adapter_address(luid)
                if addresses[luid]==pci:
                    if physical!=0:
                        raise Unavailable('adapter')
                    adapters.add(luid)
            rows.append((luid,physical,pid,int(match[5]),family(match[6]),status,value))
        parsed.append(rows)
    if len(adapters)!=1:
        raise Unavailable('adapter')
    selected=adapters.pop()
    counts={}
    nodes={}
    pairs=[]
    mapped=set()
    invalid=False
    for frame in parsed:
        seen={}
        for luid,physical,pid,node,kind,status,value in frame:
            if luid!=selected or physical!=0:
                continue
            row=counts.setdefault(kind,dict(rows=0,targets=0,badStatus=0,badValue=0,
                                           duplicates=0,paired=0,busy=0))
            nodes.setdefault(kind,set()).add(node)
            row['rows']+=1
            if pid not in pids:
                continue
            mapped.add(pid)
            row['targets']+=1
            key=pid,node
            if key in seen:
                row['duplicates']+=1
                prior=seen[key]
                if kind in ('compute','cuda') or prior and prior[0] in ('compute','cuda'):
                    invalid=True
                seen[key]=None
                continue
            if status not in (0,1):
                row['badStatus']+=1
                seen[key]=None
            elif not 0<=value<=100:
                row['badValue']+=1
                seen[key]=None
            else:
                seen[key]=(kind,value)
            if seen[key] is None and kind in ('compute','cuda'):
                invalid=True
        pairs.append({key:entry for key,entry in seen.items() if entry is not None})

    first,last=pairs
    stable=set()
    active=set()
    for key in first.keys() & last.keys():
        kind,rate=first[key]
        if kind!=last[key][0]:
            continue
        busy=rate>0 or last[key][1]>0
        counts[kind]['paired']+=1
        counts[kind]['busy']+=int(busy)
        if kind in ('compute','cuda'):
            stable.add(key[0])
            if busy:
                active.add(key[0])
    for kind,row in counts.items():
        row['nodes']=len(nodes[kind])
    # A missing, changed or invalid Compute/CUDA counter cannot prove inactivity.
    def keys(frame):
        return {(key,kind) for key,(kind,_) in frame.items() if kind in ('compute','cuda')}
    summary=dict(identified=len(pids),mapped=len(mapped),families=counts)
    return summary,stable,active,invalid or keys(first)!=keys(last)


def activity(frames,pids,pci,report=None):
    """Return compute coverage only. Other engines are diagnostic context, never authorization."""
    summary,valid,active,invalid=analyse(frames,pids,pci)
    if report is not None:
        report['engines']=summary
    if invalid:
        raise Unavailable('quality')
    return valid,active
