"""Files that have a size and take no room on the disk, for the tests whose recordings are gigabytes.

On Linux and macOS a file grown with truncate is such a file.  On Windows it is not: the C runtime's truncate
writes every zero, and NTFS keeps a file sparse only where it was marked so before it grew.  The made-up cameras of
tests/api_world.py have 342 GB of recordings: in December 2026 one run of the tests filled a Windows PC's disk with
them, and a GitHub runner's.  So here a file is marked, grown without a write, and then asked how much room it
took: where that is more than next to nothing (a file system that has no sparse files) the file is removed and
OSError raised, before a second one is made."""
import os

ROOM = 1 << 20                  # what a file grown here may take on the disk, in bytes


def on_disk(path):
    """The room a file takes on the disk, in bytes."""
    if os.name != "nt":
        return os.stat(path).st_blocks * 512
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCompressedFileSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
    k32.GetCompressedFileSizeW.restype = wintypes.DWORD
    high = wintypes.DWORD(0)
    ctypes.set_last_error(0)
    low = k32.GetCompressedFileSizeW(os.fspath(path), ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.get_last_error():
        raise ctypes.WinError(ctypes.get_last_error())
    return (high.value << 32) | low


def _grow_windows(f, size):
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    k32.DeviceIoControl.restype = wintypes.BOOL
    k32.SetFilePointerEx.argtypes = [wintypes.HANDLE, wintypes.LARGE_INTEGER,
                                     ctypes.POINTER(wintypes.LARGE_INTEGER), wintypes.DWORD]
    k32.SetFilePointerEx.restype = wintypes.BOOL
    k32.SetEndOfFile.argtypes = [wintypes.HANDLE]
    k32.SetEndOfFile.restype = wintypes.BOOL
    f.flush()
    h = msvcrt.get_osfhandle(f.fileno())
    got = wintypes.DWORD(0)
    if not k32.DeviceIoControl(h, 0x000900C4, None, 0, None, 0, ctypes.byref(got), None):    # FSCTL_SET_SPARSE
        raise ctypes.WinError(ctypes.get_last_error())
    if not k32.SetFilePointerEx(h, size, None, 0) or not k32.SetEndOfFile(h):                # (0: from the start)
        raise ctypes.WinError(ctypes.get_last_error())


def make(path, size):
    """The file `path` (made here, or the one there) brought to `size` bytes without taking room on the disk."""
    path = os.fspath(path)
    there = os.path.exists(path)
    before = on_disk(path) if there else 0
    with open(path, "r+b" if there else "wb") as f:
        if os.name == "nt":
            _grow_windows(f, size)
        else:
            f.truncate(size)
    took = on_disk(path) - before
    if took > ROOM:
        os.remove(path)
        raise OSError(f"{path}: a file of {size} bytes took {took} bytes of the disk: this file system keeps no "
                      f"sparse files, and the tests' recordings (342 GB of them) would fill it")
    return path
