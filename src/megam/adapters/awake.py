"""Keeps the computer from going to sleep by itself while there is work. The screen may, and closing the lid still does."""

import os
import subprocess
import sys
from contextlib import contextmanager, suppress


@contextmanager
def awake():
    """Not one inside another in the same thread: on Windows the inner one would end both."""
    if sys.platform == "darwin":
        held = None
        with suppress(OSError):  # the work matters more
            held = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])  # ends with us, even if killed
        try:
            yield
        finally:
            if held:
                held.terminate()
                held.wait()
    elif sys.platform == "win32":
        import ctypes

        state = ctypes.windll.kernel32.SetThreadExecutionState
        state(0x80000001)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED, of this thread
        try:
            yield
        finally:
            state(0x80000000)
    else:
        yield
