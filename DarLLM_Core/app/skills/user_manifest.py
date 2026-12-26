"""Bounded reads of single-file user skills under a verified local directory."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import stat


def _windows_handle(path, *, directory):
    import ctypes
    from ctypes import wintypes

    api = ctypes.WinDLL("kernel32", use_last_error=True)
    create = api.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    close = api.CloseHandle
    close.argtypes = [wintypes.HANDLE]
    # Open the object itself. Deny write/delete sharing while it is pinned.
    handle = create(str(path), 0x80 if directory else 0x80000000, 1, None, 3,
                    0x00200000 | (0x02000000 if directory else 0), None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        attrs = (wintypes.DWORD * 2)()
        info = api.GetFileInformationByHandleEx
        info.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        if not info(handle, 9, ctypes.byref(attrs), ctypes.sizeof(attrs)):
            raise ctypes.WinError(ctypes.get_last_error())
        if attrs[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT or bool(attrs[0] & 0x10) != directory:
            raise ValueError("Expected a direct local skill path")
        return handle, close
    except BaseException:
        close(handle)
        raise


@contextmanager
def manifest_directory(root):
    directory = root / "data" / "skills"
    with ExitStack() as handles:
        if os.name == "nt":
            import ctypes
            if len(directory.drive) != 2 or ctypes.windll.kernel32.GetDriveTypeW(str(directory.anchor)) != 3:
                raise ValueError("User skills require a local fixed drive")
            current = Path(directory.anchor)
            for component in directory.parts[1:]:
                current = current / component
                handle, close = _windows_handle(current, directory=True)
                handles.callback(close, handle)
            yield directory
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(root, flags)
            handles.callback(os.close, fd)
            for component in ("data", "skills"):
                fd = os.open(component, flags, dir_fd=fd)
                handles.callback(os.close, fd)
            yield fd


def manifest_names(directory):
    names = []
    with os.scandir(directory) as entries:
        for index, entry in enumerate(entries):
            if index >= 128:
                raise ValueError("User skill directory exceeds 128 entries")
            if entry.name.endswith(".json"):
                names.append(entry.name)
    return sorted(names)


def read_manifest(directory, name):
    if name != Path(name).name or not name.endswith(".json"):
        raise ValueError("Invalid manifest name")
    if os.name == "nt":
        import msvcrt
        handle, close = _windows_handle(directory / name, directory=False)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            close(handle)
            raise
    else:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Expected an unlinked regular manifest file")
        data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            raise ValueError("User skill manifest exceeds limit")
        return data.decode("utf-8-sig")
