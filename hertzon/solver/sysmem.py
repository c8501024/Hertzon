"""Memory of this process and of the system, the same meaning on Linux, Windows and macOS (no EMerge import)."""
from __future__ import annotations

import ctypes
import sys


def process_rss() -> float:
    """Resident memory of this process now (bytes), 0 if unknown."""
    try:
        import psutil
        return float(psutil.Process().memory_info().rss)
    except Exception:  # noqa: BLE001
        return 0.0


def free_memory() -> float:
    """Memory the system can hand out now (bytes), 0 if unknown: Linux MemAvailable, Windows ullAvailPhys. On
    macOS psutil counts only the free and inactive pages; the file cache on the active list is given back on
    demand as well, so what Activity Monitor calls unused (mac_unused) is taken when it is more."""
    try:
        import psutil
        free = float(psutil.virtual_memory().available)
    except Exception:  # noqa: BLE001
        return 0.0
    if sys.platform == "darwin":
        try:
            free = max(free, mac_unused(*_mac_vm_statistics()))
        except Exception:  # noqa: BLE001
            pass
    return free


class _VmStatistics64(ctypes.Structure):
    """vm_statistics64 of <mach/vm_statistics.h>."""
    _fields_ = (
        [(n, ctypes.c_uint32) for n in ("free", "active", "inactive", "wired")]
        + [(n, ctypes.c_uint64) for n in ("zero_fill", "reactivations", "pageins", "pageouts", "faults",
                                          "cow_faults", "lookups", "hits", "purges")]
        + [(n, ctypes.c_uint32) for n in ("purgeable", "speculative")]
        + [(n, ctypes.c_uint64) for n in ("decompressions", "compressions", "swapins", "swapouts")]
        + [(n, ctypes.c_uint32) for n in ("compressor", "throttled", "external", "internal")]
        + [("uncompressed_in_compressor", ctypes.c_uint64)])


def mac_unused(vm: _VmStatistics64, page: int, total: float) -> float:
    """Physical memory (bytes) that no program holds: all but the memory Activity Monitor shows as used, i.e. the
    app memory (anonymous pages that cannot be purged), the wired memory and the compressed memory."""
    used = max(0, vm.internal - vm.purgeable) + vm.wired + vm.compressor
    return max(0.0, float(total) - float(used) * page)


def _mac_vm_statistics() -> tuple[_VmStatistics64, int, float]:
    """(vm_statistics64, page size, physical memory) of this Mac."""
    import os
    lib = ctypes.CDLL("/usr/lib/libSystem.dylib")
    lib.mach_host_self.restype = ctypes.c_uint32
    lib.host_statistics64.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_void_p,
                                      ctypes.POINTER(ctypes.c_uint32)]
    vm = _VmStatistics64()
    count = ctypes.c_uint32(ctypes.sizeof(vm) // 4)
    HOST_VM_INFO64 = 4
    err = lib.host_statistics64(lib.mach_host_self(), HOST_VM_INFO64, ctypes.byref(vm), ctypes.byref(count))
    if err:
        raise OSError(f"host_statistics64 failed ({err})")
    page = os.sysconf("SC_PAGE_SIZE")
    return vm, page, float(page) * os.sysconf("SC_PHYS_PAGES")
