"""Microprueba reproducible, solo datos artificiales; no inicia ChosToken ni accede a proveedores."""
import os,sys,tempfile,time,tracemalloc,ctypes
from pathlib import Path
from unittest.mock import patch
def io_stats():
    if os.name != 'nt': return None
    from ctypes import wintypes
    class IC(ctypes.Structure):
        _fields_=[(i,ctypes.c_ulonglong) for i in ("r","w","o","rb","wb","ob")]
    res=IC()
    ctypes.windll.kernel32.GetCurrentProcess.restype=wintypes.HANDLE
    ctypes.windll.kernel32.GetProcessIoCounters.argtypes=[wintypes.HANDLE,ctypes.POINTER(IC)]
    if not ctypes.windll.kernel32.GetProcessIoCounters(ctypes.windll.kernel32.GetCurrentProcess(),ctypes.byref(res)): return None
    return res.wb
root=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
with tempfile.TemporaryDirectory() as d:
    d=Path(d); os.environ.update(HOME=str(d),USERPROFILE=str(d),CHOSTOKEN_DATA=str(d),CODEX_HOME=str(d/".codex"))
    from chostoken import server,utils
    synthetic={"refreshedAt":"2026-01-03T10:00:00Z","providers":[],"profile":{"streams":[{"tool":"demo","days":[(j,j*3,j*5) for j in range(120)]} for i in range(80)]}}
    with patch.object(server,"collect",return_value=synthetic),patch.object(utils,"save_disk_cache"):
        server.refresh(); tracemalloc.start(); cpu=time.process_time(); wall=time.perf_counter()
        for _ in range(12):server.refresh()
        elapsed=time.perf_counter()-wall; cpu=time.process_time()-cpu; _,peak=tracemalloc.get_traced_memory();tracemalloc.stop()
    print("12 refresh tray", round(elapsed,4),round(cpu,4),peak)
    cached=utils.FileCache(lambda p:Path(p).read_bytes()); utils.CACHES={"synthetic":cached}
    for i in range(800):
        p=d/(str(i)+".dat"); p.write_bytes((("%06d"%i).encode()*684)); cached.get(str(p))
    utils.save_disk_cache()
    p.write_bytes(b"synthetic-updated"*240); cached.get(str(p))
    transferred=io_stats(); cpu=time.process_time(); tracemalloc.start()
    utils.save_disk_cache()
    _,peak=tracemalloc.get_traced_memory(); tracemalloc.stop();cpu=time.process_time()-cpu
    final=io_stats()
    bytes_written=final-transferred if final is not None and transferred is not None else "n/d"
    print("cache 1/800 changed: bytes written, CPU s, peak traced bytes",bytes_written,round(cpu,4),peak)
