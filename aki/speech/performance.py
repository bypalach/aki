"""Scope Windows priority changes to AKI's calling inference thread."""

import sys
from contextlib import contextmanager


@contextmanager
def decoding_priority(limited):
    if not limited or sys.platform != "win32":
        yield
        return
    import pywintypes
    import win32api
    import win32process

    thread = win32api.GetCurrentThread()
    try:
        previous = win32process.GetThreadPriority(thread)
        if previous > -1:
            win32process.SetThreadPriority(thread, -1)
    except pywintypes.error:
        # A denied priority change must not prevent CPU recognition.
        yield
        return
    try:
        yield
    finally:
        if previous > -1:
            win32process.SetThreadPriority(thread, previous)
