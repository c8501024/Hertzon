"""Signals emitted from worker threads.

A worker thread (a fetch from the solver service, the update check) can finish after its window was closed: the
QObject that owns the signal is deleted then, and ``signal.emit`` raises "RuntimeError: Signal source has been
deleted" in that thread (printed as an exception of the thread when Hertzon closes). safe_emit drops the result in
that case: nobody is left to receive it.
"""
from __future__ import annotations


def safe_emit(signal, *args) -> bool:
    """signal.emit(*args); False (nothing emitted) when the signal's QObject is gone."""
    try:
        signal.emit(*args)
        return True
    except RuntimeError:
        return False
