"""ctypes bindings for libagriql_ffi. The library owns the engine."""

import ctypes
import ctypes.util
import os
import stat
import sys
from pathlib import Path


_NAMES = {
    "darwin": ("libagriql_ffi.dylib",),
    "win32": ("agriql_ffi.dll",),
}


def _names():
    return _NAMES.get(sys.platform, ("libagriql_ffi.so",))


def _trusted(path):
    """A library is only loaded if no other user could have replaced it.

    On POSIX the file must be owned by the current user or root and must not be writable by
    group or others; the same holds for its directory. Windows relies on its ACLs.
    """
    if os.name != "posix":
        return True
    uid = os.geteuid()
    for p in (path, path.parent):
        st = p.stat()
        if st.st_uid not in (uid, 0):
            return False
        if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            return False
    return True


def find_library():
    """The path of libagriql_ffi to load, in this order:

    1. ``AGRIQL_FFI``, which must be an absolute path to the library (nothing else is tried);
    2. a library installed inside this package;
    3. in a source checkout of AgriQL, its ``target/release`` or ``target/debug`` build;
    4. the system library path (``ctypes.util.find_library``).

    The current directory is never searched: a library planted there would run as you.
    """
    requested = os.environ.get("AGRIQL_FFI")
    if requested:
        path = Path(requested)
        if not path.is_absolute():
            raise ValueError("AGRIQL_FFI must be an absolute path to libagriql_ffi")
        if not path.is_file():
            raise FileNotFoundError(f"AGRIQL_FFI={requested} is not a file")
        if not _trusted(path):
            raise PermissionError(
                f"refusing to load {path}: it or its directory is writable by other users"
            )
        return path
    here = Path(__file__).resolve().parent
    candidates = [here / name for name in _names()]
    repo = here.parents[2] if len(here.parents) > 2 else None
    if repo and (repo / "Cargo.toml").is_file() and (repo / "crates" / "agriql-ffi").is_dir():
        built = [
            repo / "target" / profile / name
            for profile in ("release", "debug")
            for name in _names()
        ]
        built = [p for p in built if p.is_file()]
        # A developer's newest build of this checkout.
        candidates += sorted(built, key=lambda p: p.stat().st_mtime, reverse=True)
    for path in candidates:
        if path.is_file():
            if not _trusted(path):
                raise PermissionError(
                    f"refusing to load {path}: it or its directory is writable by other users"
                )
            return path
    system = ctypes.util.find_library("agriql_ffi")
    if system:
        return system
    raise FileNotFoundError(
        "libagriql_ffi was not found. Install it on the system library path, or set "
        "AGRIQL_FFI to the absolute path of the library."
    )


def load():
    chosen = find_library()
    lib = ctypes.CDLL(str(chosen))
    lib.agriql_open.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)]
    lib.agriql_open.restype = ctypes.c_int
    lib.agriql_close.argtypes = [ctypes.c_void_p]
    lib.agriql_close.restype = ctypes.c_int
    lib.agriql_execute.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
    lib.agriql_execute.restype = ctypes.c_void_p
    lib.agriql_result_text.argtypes = [ctypes.c_void_p]
    lib.agriql_result_text.restype = ctypes.c_char_p
    lib.agriql_result_status.argtypes = [ctypes.c_void_p]
    lib.agriql_result_status.restype = ctypes.c_int
    lib.agriql_free_result.argtypes = [ctypes.c_void_p]
    lib.agriql_thread_error.argtypes = []
    lib.agriql_thread_error.restype = ctypes.c_char_p
    _bind_wire(lib)
    return lib


def _bind_wire(lib):
    """Declares the agriql/2 client functions when the library has them (3.10.1 and later)."""
    try:
        lib.agriql_wire_connect.argtypes = [ctypes.c_char_p] * 7 + [ctypes.POINTER(ctypes.c_void_p)]
        lib.agriql_wire_connect.restype = ctypes.c_int
        lib.agriql_wire_execute.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
        lib.agriql_wire_execute.restype = ctypes.c_void_p
        lib.agriql_wire_close.argtypes = [ctypes.c_void_p]
        lib.agriql_wire_close.restype = ctypes.c_int
        lib.agriql_wire_thread_error.argtypes = []
        lib.agriql_wire_thread_error.restype = ctypes.c_char_p
        lib.has_wire = True
    except AttributeError:
        lib.has_wire = False
    try:
        lib.agriql_wire_set_timeout_ms.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        lib.agriql_wire_set_timeout_ms.restype = ctypes.c_int
        lib.has_wire_timeout = True
    except AttributeError:
        lib.has_wire_timeout = False
