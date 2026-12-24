"""Memory figures of the guard on every platform. On macOS the solver's own memory was unknown (0): the guard took
it for the memory of other programs and stopped refinements that had room left."""
import sys

import numpy as np
import pytest

from hertzon.solver import bridge as B
from hertzon.solver import sysmem

GB = 2 ** 30


def test_own_memory_is_known_without_proc_and_windows_api(monkeypatch):
    monkeypatch.setattr("builtins.open", lambda *a, **k: (_ for _ in ()).throw(OSError("no /proc")))
    monkeypatch.setattr(B, "_win_memory", lambda: (0.0, 0.0))
    monkeypatch.setattr(sysmem, "process_rss", lambda: 6.0 * GB)
    assert B._current_rss() == 6.0 * GB


def test_own_memory_counts_as_usable_on_macos(monkeypatch):
    """16 GB Mac, 5 GB in the solver, 7 GB free: the next pass may take 12 GB, not 7 GB."""
    monkeypatch.setattr("builtins.open", lambda *a, **k: (_ for _ in ()).throw(OSError("no /proc")))
    monkeypatch.setattr(B, "_win_memory", lambda: (0.0, 0.0))
    monkeypatch.setattr(B, "available_memory", lambda: 16.0 * GB)
    monkeypatch.setattr(B, "cgroup_memory", lambda: (0.0, 0.0))
    monkeypatch.setattr(sysmem, "process_rss", lambda: 5.0 * GB)
    monkeypatch.setattr(sysmem, "free_memory", lambda: 7.0 * GB)
    assert B.usable_memory() == 12.0 * GB


def test_allocated_memory_moves_from_free_to_own():
    """The usable memory does not shrink by what this process allocates itself."""
    before, rss = B.usable_memory(), B._current_rss()
    block = np.ones(400 * 2 ** 20 // 8)
    assert B._current_rss() - rss > 0.6 * block.nbytes      # macOS may compress a part of it
    assert B.usable_memory() > before - 0.6 * block.nbytes


def test_mac_unused_memory_is_what_activity_monitor_leaves():
    """Only app memory, wired and compressed memory are used; the file cache is given back on demand."""
    vm = sysmem._VmStatistics64(free=10, active=400, inactive=300, wired=100, purgeable=20, compressor=50,
                                external=200, internal=500)
    assert sysmem.mac_unused(vm, 1000, 1_000_000) == 1_000_000 - (480 + 100 + 50) * 1000


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS call")
def test_mac_statistics_of_this_computer():
    vm, page, total = sysmem._mac_vm_statistics()
    assert vm.wired > 0 and vm.internal > 0
    assert 0.8 * total < (vm.free + vm.active + vm.inactive + vm.wired + vm.compressor) * page < 1.1 * total
    assert 0 < sysmem.free_memory() < total
