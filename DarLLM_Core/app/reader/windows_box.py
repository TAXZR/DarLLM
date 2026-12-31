"""Starts a program that Windows keeps away from everything but what it is given.

The program runs in an AppContainer of its own, the wall that Windows puts around
apps from its Store. It has no network, not even to this computer, and it sees
only the files that name its container. The container has a new random name each
time, so two programs that run at once cannot reach each other either. A job
limits its memory, keeps it from starting programs, and ends it with Core.

Nothing here is imported from DarLLM, and only Windows can use it.
"""
from __future__ import annotations

import ctypes
import hashlib
import io
import msvcrt
import os
import secrets
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from ctypes import POINTER, Structure, byref, c_int, c_int64, c_long, c_size_t, c_uint64, c_void_p, c_wchar_p, sizeof
from ctypes.wintypes import BOOL, DWORD, HANDLE, WORD
from pathlib import Path

READ = 0x1200A9  # FILE_GENERIC_READ | FILE_GENERIC_EXECUTE
CHANGE = 0x1301BF  # Also write and delete, but not hand out rights.
OUT_OF_MEMORY = 0xC0000017  # How a program ends when the job gives it no more.

_kernel = ctypes.WinDLL("kernel32", use_last_error=True)
_security = ctypes.WinDLL("advapi32", use_last_error=True)
_profiles = ctypes.WinDLL("userenv")
_PREFIX = "darllm.reader."
_rights_lock = threading.Lock()  # A list of rights is read, changed and written back.


class BoxError(OSError):
    """Windows did not build the box, so the program was not started."""


class _Capability(Structure):
    _fields_ = [("sid", c_void_p), ("attributes", DWORD)]


class _Capabilities(Structure):
    _fields_ = [("container", c_void_p), ("list", POINTER(_Capability)), ("count", DWORD), ("reserved", DWORD)]


class _Startup(Structure):
    _fields_ = [
        ("size", DWORD), ("reserved", c_wchar_p), ("desktop", c_wchar_p), ("title", c_wchar_p),
        ("place", DWORD * 7), ("flags", DWORD), ("show", WORD), ("more", WORD), ("extra", c_void_p),
        ("input", HANDLE), ("output", HANDLE), ("error", HANDLE), ("attributes", c_void_p),
    ]


class _Made(Structure):
    _fields_ = [("process", HANDLE), ("thread", HANDLE), ("process_id", DWORD), ("thread_id", DWORD)]


class _Limits(Structure):
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [
        ("times", c_int64 * 2), ("flags", DWORD), ("working_set", c_size_t * 2), ("processes", DWORD),
        ("affinity", c_size_t), ("classes", DWORD * 2), ("io", c_uint64 * 6),
        ("process_memory", c_size_t), ("job_memory", c_size_t), ("peaks", c_size_t * 2),
    ]


class _Trustee(Structure):
    _fields_ = [("next", c_void_p), ("operation", c_int), ("form", c_int), ("type", c_int), ("sid", c_void_p)]


class _Access(Structure):
    _fields_ = [("rights", DWORD), ("mode", c_int), ("inheritance", DWORD), ("who", _Trustee)]


def _declare() -> None:
    for library, name, result, arguments in (
        (_kernel, "LocalFree", c_void_p, [c_void_p]),
        (_kernel, "CloseHandle", BOOL, [HANDLE]),
        (_kernel, "CreateJobObjectW", HANDLE, [c_void_p, c_wchar_p]),
        (_kernel, "SetInformationJobObject", BOOL, [HANDLE, c_int, c_void_p, DWORD]),
        (_kernel, "AssignProcessToJobObject", BOOL, [HANDLE, HANDLE]),
        (_kernel, "TerminateJobObject", BOOL, [HANDLE, DWORD]),
        (_kernel, "TerminateProcess", BOOL, [HANDLE, DWORD]),
        (_kernel, "ResumeThread", DWORD, [HANDLE]),
        (_kernel, "WaitForSingleObject", DWORD, [HANDLE, DWORD]),
        (_kernel, "GetExitCodeProcess", BOOL, [HANDLE, POINTER(DWORD)]),
        (_kernel, "InitializeProcThreadAttributeList", BOOL, [c_void_p, DWORD, DWORD, POINTER(c_size_t)]),
        (_kernel, "UpdateProcThreadAttribute", BOOL, [c_void_p, DWORD, c_size_t, c_void_p, c_size_t, c_void_p, c_void_p]),
        (_kernel, "DeleteProcThreadAttributeList", None, [c_void_p]),
        (_kernel, "CreateProcessW", BOOL,
         [c_wchar_p, c_wchar_p, c_void_p, c_void_p, BOOL, DWORD, c_void_p, c_wchar_p, c_void_p, POINTER(_Made)]),
        (_profiles, "CreateAppContainerProfile", c_long,
         [c_wchar_p, c_wchar_p, c_wchar_p, c_void_p, DWORD, POINTER(c_void_p)]),
        (_profiles, "DeleteAppContainerProfile", c_long, [c_wchar_p]),
        (_security, "ConvertSidToStringSidW", BOOL, [c_void_p, POINTER(c_wchar_p)]),
        (_security, "FreeSid", c_void_p, [c_void_p]),
        (_security, "ConvertStringSidToSidW", BOOL, [c_wchar_p, POINTER(c_void_p)]),
        (_security, "GetNamedSecurityInfoW", DWORD,
         [c_wchar_p, c_int, DWORD, c_void_p, c_void_p, POINTER(c_void_p), c_void_p, POINTER(c_void_p)]),
        (_security, "SetEntriesInAclW", DWORD, [DWORD, POINTER(_Access), c_void_p, POINTER(c_void_p)]),
        (_security, "SetNamedSecurityInfoW", DWORD, [c_wchar_p, c_int, DWORD, c_void_p, c_void_p, c_void_p, c_void_p]),
        (_security, "ConvertSecurityDescriptorToStringSecurityDescriptorW", BOOL,
         [c_void_p, DWORD, DWORD, POINTER(c_wchar_p), c_void_p]),
    ):
        function = getattr(library, name)
        function.restype, function.argtypes = result, arguments


_declare()


def _checked(worked: object, what: str) -> None:
    if not worked:
        raise BoxError(f"{what}: {ctypes.WinError(ctypes.get_last_error())}")


def _numbers(count: int, content: bytes) -> str:
    return "-".join(str(int.from_bytes(content[at * 4:at * 4 + 4], "little")) for at in range(count))


def capability(name: str) -> str:
    """The number that Windows gives a capability with this name. Files can name it like a user."""
    return f"S-1-15-3-1024-{_numbers(8, hashlib.sha256(name.upper().encode('utf-16-le')).digest())}"


class Container:
    """A wall that is used once. Windows starts nothing in one that it does not have on its list."""

    def __init__(self) -> None:
        self.name = f"{_PREFIX}{secrets.token_hex(16)}"
        made, text = c_void_p(), c_wchar_p()
        code = _profiles.CreateAppContainerProfile(self.name, self.name, "One file that DarLLM opens", None, 0, byref(made))
        if code:
            raise BoxError(f"Windows made no container ({code & 0xFFFFFFFF:#x}).")
        try:
            _checked(_security.ConvertSidToStringSidW(made, byref(text)), "The container has no number")
            self.sid = text.value
            _kernel.LocalFree(ctypes.cast(text, c_void_p))
        except BoxError:
            self.delete()
            raise
        finally:
            _security.FreeSid(made)

    def delete(self) -> None:
        _profiles.DeleteAppContainerProfile(self.name)


def delete_old_containers(age: float = 86_400) -> None:
    """Containers of a Core that was ended in the middle of a job. Newer ones may be in use by another Core."""
    folder = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
    for left in folder.glob(f"{_PREFIX}*") if folder.is_absolute() else ():
        try:
            if time.time() - left.stat().st_mtime > age:
                _profiles.DeleteAppContainerProfile(left.name)
        except OSError:
            pass


class _Sid:
    """A user, container or capability in the form that Windows wants."""

    def __init__(self, text: str) -> None:
        self.pointer = c_void_p()
        _checked(_security.ConvertStringSidToSidW(text, byref(self.pointer)), text)

    def __enter__(self) -> c_void_p:
        return self.pointer

    def __exit__(self, *_: object) -> None:
        _kernel.LocalFree(self.pointer)


def _change_rights(path: Path, who: str, rights: int, mode: int) -> None:
    file, dacl_only = 1, 4  # SE_FILE_OBJECT, DACL_SECURITY_INFORMATION
    old, about, new = c_void_p(), c_void_p(), c_void_p()
    # What lies in a folder gets the same rights.
    entry = _Access(rights, mode, 3 if Path(path).is_dir() else 0)
    with _rights_lock, _Sid(who) as sid:
        entry.who = _Trustee(None, 0, 0, 0, sid)
        try:
            for error in (
                lambda: _security.GetNamedSecurityInfoW(str(path), file, dacl_only, None, None, byref(old), None, byref(about)),
                lambda: _security.SetEntriesInAclW(1, byref(entry), old, byref(new)),
                lambda: _security.SetNamedSecurityInfoW(str(path), file, dacl_only, None, None, new, None),
            ):
                if code := error():
                    raise BoxError(f"The rights of {path} did not change: {ctypes.WinError(code)}")
        finally:
            _kernel.LocalFree(new)
            _kernel.LocalFree(about)


def allow(path: Path, who: str, rights: int = READ) -> None:
    _change_rights(path, who, rights, 1)  # GRANT_ACCESS


def forbid(path: Path, who: str) -> None:
    _change_rights(path, who, 0, 4)  # REVOKE_ACCESS


def names(path: Path, who: str) -> bool:
    """Return whether the rights of a file or folder say something about ``who``."""
    about, text = c_void_p(), c_wchar_p()
    if code := _security.GetNamedSecurityInfoW(str(path), 1, 4, None, None, None, None, byref(about)):
        raise BoxError(f"The rights of {path} could not be read: {ctypes.WinError(code)}")
    try:
        _checked(_security.ConvertSecurityDescriptorToStringSecurityDescriptorW(about, 1, 4, byref(text), None), "Rights")
        found = who in (text.value or "")
        _kernel.LocalFree(ctypes.cast(text, c_void_p))
        return found
    finally:
        _kernel.LocalFree(about)


class Boxed:
    """A program in its box. It is used like ``subprocess.Popen`` with pipes."""

    def __init__(
        self, command: Sequence[str | Path], folder: Path, env: Mapping[str, str], *,
        container: str, capabilities: Sequence[str], memory: int,
    ) -> None:
        self.returncode: int | None = None
        self._lock = threading.Lock()
        self._job = self._handle = None
        self.stdin = self.stdout = None
        theirs: list[int] = []
        try:
            child_in, self.stdin = _pipe(theirs, False)
            child_out, self.stdout = _pipe(theirs, True)
            self._job = _new_job(memory)
            self._start(command, folder, env, container, capabilities, (child_in, child_out))
        except BaseException:
            self.close()
            raise
        finally:
            for descriptor in theirs:
                os.close(descriptor)

    def _start(self, command, folder, env, container, capabilities, handles) -> None:
        sids = [_Sid(container), *map(_Sid, capabilities)]
        try:
            listed = (_Capability * len(capabilities))(*((sid.pointer, 4) for sid in sids[1:]))  # SE_GROUP_ENABLED
            wall = _Capabilities(sids[0].pointer, listed, len(capabilities), 0)
            passed = (HANDLE * len(handles))(*handles)
            no_children = DWORD(1)
            attributes = [
                (0x20009, byref(wall), sizeof(wall)),  # PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES
                (0x20002, byref(passed), sizeof(passed)),  # ..._HANDLE_LIST: it gets no other handle of Core.
                (0x2000E, byref(no_children), sizeof(no_children)),  # ..._CHILD_PROCESS_POLICY
            ]
            size = c_size_t()
            _kernel.InitializeProcThreadAttributeList(None, len(attributes), 0, byref(size))
            room = ctypes.create_string_buffer(size.value)
            _checked(_kernel.InitializeProcThreadAttributeList(room, len(attributes), 0, byref(size)), "Attributes")
            try:
                for number, value, length in attributes:
                    _checked(_kernel.UpdateProcThreadAttribute(room, 0, number, value, length, None, None), f"Attribute {number:#x}")
                startup = _Startup(size=sizeof(_Startup), flags=0x100, attributes=ctypes.addressof(room))  # STARTF_USESTDHANDLES
                startup.input, startup.output = handles
                startup.error = startup.output
                made = _Made()
                line = ctypes.create_unicode_buffer(subprocess.list2cmdline([str(part) for part in command]))
                block = ctypes.create_unicode_buffer("".join(f"{name}={value}\0" for name, value in sorted(env.items())) + "\0")
                # Extended startup, Unicode environment, suspended until the job holds it, and no console.
                flags = 0x80000 | 0x400 | 0x4 | 0x8
                _checked(_kernel.CreateProcessW(str(command[0]), line, None, None, True, flags, block, str(folder),
                                                byref(startup), byref(made)), "The program did not start")
            finally:
                _kernel.DeleteProcThreadAttributeList(room)
            self._handle, self.pid = made.process, made.process_id
            try:
                if not _kernel.AssignProcessToJobObject(self._job, self._handle):
                    problem = ctypes.WinError(ctypes.get_last_error())
                    _kernel.TerminateProcess(self._handle, 1)
                    raise BoxError(f"The program has no limits: {problem}")
                _kernel.ResumeThread(made.thread)
            finally:
                _kernel.CloseHandle(made.thread)
        finally:
            for sid in sids:
                sid.__exit__()

    def poll(self) -> int | None:
        return self._ended(0)

    def wait(self, timeout: float | None = None) -> int:
        code = self._ended(0xFFFFFFFF if timeout is None else int(timeout * 1000))
        if code is None:
            raise subprocess.TimeoutExpired("boxed program", timeout)
        return code

    def _ended(self, milliseconds: int) -> int | None:
        if self.returncode is None and _kernel.WaitForSingleObject(self._handle, milliseconds) == 0:
            code = DWORD()
            _kernel.GetExitCodeProcess(self._handle, byref(code))
            self.returncode = code.value
        return self.returncode

    def kill(self) -> None:
        with self._lock:
            if self._job:
                _kernel.TerminateJobObject(self._job, 1)

    def close(self) -> None:
        """End it if it still runs, and let go of everything."""
        self.kill()
        for pipe in (self.stdin, self.stdout):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass  # What was left to write has no reader any more.
        if self._handle:
            self.wait()
        with self._lock:
            for handle in (self._handle, self._job):
                if handle:
                    _kernel.CloseHandle(handle)
            self._handle = self._job = None


def _pipe(theirs: list[int], read_here: bool) -> tuple[int, io.IOBase]:
    """Return the program's end as a handle that it inherits, and our end as a file."""
    reading, writing = os.pipe()
    ours, other = (reading, writing) if read_here else (writing, reading)
    theirs.append(other)
    handle = msvcrt.get_osfhandle(other)
    os.set_handle_inheritable(handle, True)
    return handle, os.fdopen(ours, "rb" if read_here else "wb")


def _new_job(memory: int) -> int:
    job = _kernel.CreateJobObjectW(None, None)
    _checked(job, "Job")
    # One program, this much memory, no window for a fault, and an end together with Core.
    limits = _Limits(flags=0x8 | 0x100 | 0x200 | 0x400 | 0x2000, processes=1, process_memory=memory, job_memory=memory)
    screen = DWORD(0xFF)  # No clipboard, no other windows, no shutting down.
    if not (_kernel.SetInformationJobObject(job, 9, byref(limits), sizeof(limits))
            and _kernel.SetInformationJobObject(job, 4, byref(screen), sizeof(screen))):
        problem = ctypes.WinError(ctypes.get_last_error())
        _kernel.CloseHandle(job)
        raise BoxError(f"The limits were refused: {problem}")
    return job
