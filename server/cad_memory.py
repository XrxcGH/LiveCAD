"""How much memory a process uses, and how much is left. Standard library only: the server and its workers both ask."""
import math
import os
import subprocess
import sys


def left():
    """Bytes that programs can still reserve; endless where that cannot be told, such as on macOS."""
    try:
        if os.name == "nt":
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "free", "most", "reservable", "a", "b", "c")]

            status = Status(length=ctypes.sizeof(Status))
            return status.reservable if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)) else math.inf
        with open("/proc/meminfo") as f:
            lines = dict(line.split(":") for line in f)
        return 1024 * sum(int(lines[k].split()[0]) for k in ("MemAvailable", "SwapFree"))
    except (OSError, ValueError, KeyError):
        return math.inf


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
