"""How much memory a process uses. Standard library only: the server and its workers both ask."""
import os
import subprocess
import sys


def memory(pid=None):
    """Bytes of memory in use by `pid`, or by this process; 0 when that cannot be told."""
    if os.name == "nt":
        import ctypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong)] + [
                (n, ctypes.c_size_t) for n in ("peak", "used", "a", "b", "c", "d", "committed", "f")]

        kernel = ctypes.windll.kernel32
        kernel.OpenProcess.restype = kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        process = kernel.OpenProcess(0x1000, False, pid) if pid else kernel.GetCurrentProcess()
        ok = ctypes.windll.psapi.GetProcessMemoryInfo
        ok.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        counters = Counters(cb=ctypes.sizeof(Counters))
        found = process and ok(process, ctypes.byref(counters), counters.cb)
        if pid and process:
            kernel.CloseHandle(process)
        # of another process, committed too: what is paged out still counts
        return (max(counters.used, counters.committed) if pid else counters.used) if found else 0
    try:
        if not pid:  # only the peak is known everywhere
            import resource

            peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return peak if sys.platform == "darwin" else peak * 1024
        if sys.platform == "linux":
            with open(f"/proc/{pid}/statm") as f:
                return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
        return int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True).stdout) * 1024
    except (OSError, ValueError):
        return 0
