"""Filesystem restrictions for one worker subprocess."""

import ctypes
import errno
import os
import platform
import sys
import sysconfig
from pathlib import Path

UNAVAILABLE = b"penlift: Landlock unavailable\n"

_EXECUTE = 1 << 0
_READ_FILE = 1 << 2
_READ_DIR = 1 << 3
_READ = _READ_FILE | _READ_DIR


class _Ruleset(ctypes.Structure):
    _fields_ = [("fs", ctypes.c_uint64), ("net", ctypes.c_uint64)]


class _PathRule(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("access", ctypes.c_uint64), ("fd", ctypes.c_int32)]


def _syscall(libc, number, *args):
    result = libc.syscall(number, *args)
    if result < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    return result


def _allow(libc, ruleset, path, access):
    if not path.exists():
        return
    fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
    try:
        if not path.is_dir():
            access &= _EXECUTE | _READ_FILE
        rule = _PathRule(access, fd)
        _syscall(libc, 445, ruleset, 1, ctypes.byref(rule), 0)  # LANDLOCK_RULE_PATH_BENEATH
    finally:
        os.close(fd)


def restrict(note, output, poppler):
    """Return whether Landlock is active. Unexpected configuration errors fail the task."""
    # These Linux syscall numbers are shared by the architectures we ship.
    if sys.platform != "linux" or platform.machine() not in ("x86_64", "aarch64"):
        return False

    libc = ctypes.CDLL(None, use_errno=True)
    try:
        abi = _syscall(libc, 444, None, 0, 1)  # LANDLOCK_CREATE_RULESET_VERSION
        fs = (1 << 13) - 1
        if abi >= 2:
            fs |= 1 << 13  # REFER, cross-directory links and renames
        if abi >= 3:
            fs |= 1 << 14  # TRUNCATE
        net = 3 if abi >= 4 else 0  # deny TCP bind and connect
        rules = _Ruleset(fs, net)
        fd = _syscall(libc, 444, ctypes.byref(rules), ctypes.sizeof(rules) if net else 8, 0)
    except OSError as exc:
        if exc.errno in (errno.ENOSYS, errno.EOPNOTSUPP, errno.EPERM, errno.EACCES):
            return False
        raise

    try:
        executable = _EXECUTE | _READ
        for path in (
            Path(sys.executable).resolve(),
            *(Path(p) for p in ("/lib", "/lib64", "/usr/lib", "/usr/lib64", "/usr/local/lib")),
            *(Path(sysconfig.get_path(name)) for name in ("stdlib", "platlib", "purelib")),
            *(Path(p) for p in poppler.values()),
        ):
            _allow(libc, fd, path, executable)
        for path in (
            note,
            Path(__file__).parent,
            *(
                Path(p)
                for p in (
                    "/etc/fonts",
                    "/etc/ld.so.cache",
                    "/etc/localtime",
                    "/etc/papersize",
                    "/etc/poppler",
                    "/usr/share/fonts",
                    "/usr/share/fontconfig",
                    "/usr/share/poppler",
                    "/usr/share/locale",
                    "/usr/share/zoneinfo",
                    "/var/cache/fontconfig",
                    "/dev/urandom",
                )
            ),
        ):
            _allow(libc, fd, path, _READ)
        # Disallow executables, symlinks, device nodes and other special files in the job directory.
        writable = _READ | sum(1 << bit for bit in (1, 4, 5, 7, 8, 14))
        _allow(libc, fd, output, fs & writable)
        if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code))
        _syscall(libc, 446, fd, 0)
    except OSError as exc:
        if exc.errno in (errno.ENOSYS, errno.EOPNOTSUPP, errno.EPERM):
            return False
        raise
    finally:
        os.close(fd)
    return True
