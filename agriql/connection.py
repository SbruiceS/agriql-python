"""Connections. A file path uses the C ABI. agriql:// uses the server port.

An ``agriql://`` address speaks ``agriql/2`` through the same C library (``libagriql_ffi``):
plaintext frames on loopback in ``local`` mode, otherwise TLS 1.3 + ALPN ``agriql/2`` with
channel-bound authentication. The cryptography is the engine's own; this package adds none.
``protocol=1`` talks the legacy text protocol to an old, loopback-only server. There is no
automatic fallback from 2 to 1.
"""

import os
import re
import socket
import threading

from agriql._ffi import load
from agriql.result import Result

_lib = None
_lib_lock = threading.Lock()

_MODES = ("local", "token", "password", "mtls")
_DATABASE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
# Largest reply the legacy text protocol may send before the client gives up.
_MAX_LEGACY_REPLY = 64 << 20


def _text(value, name):
    """A str for the C library: NUL would silently cut the string short there."""
    if not isinstance(value, str):
        raise TypeError(f"{name} must be a str")
    if "\0" in value:
        raise ValueError(f"{name} must not contain NUL characters")
    return value


def _decode(raw):
    return raw.decode("utf-8", errors="replace") if raw else ""


def _library():
    global _lib
    with _lib_lock:
        if _lib is None:
            _lib = load()
        return _lib


def connect(
    target=":memory:",
    *,
    security=None,
    ca_cert=None,
    client_cert=None,
    client_key=None,
    user=None,
    password=None,
    token=None,
    timeout=None,
    protocol=2,
):
    """Opens a database file (or ``:memory:``) or connects to a server at ``agriql://host:port[/db]``.

    For a server, unset arguments come from the same environment variables as
    ``agriql connect``: ``AGRIQL_SECURITY_MODE`` (local, token, password, mtls),
    ``AGRIQL_TLS_CA``, ``AGRIQL_AUTH_TOKEN``, ``AGRIQL_AUTH_USER``, ``AGRIQL_AUTH_PASSWORD``,
    ``AGRIQL_TLS_CERT`` and ``AGRIQL_TLS_KEY``. ``timeout`` (seconds) asks the server to stop a
    statement sooner than its own 30 s limit.
    """
    if str(target).startswith("agriql://"):
        if protocol == 1:
            return PortConnection(str(target))
        if protocol != 2:
            raise ValueError("protocol must be 2 (agriql/2) or 1 (legacy, loopback only)")
        return WireConnection(
            str(target),
            security=security,
            ca_cert=ca_cert,
            client_cert=client_cert,
            client_key=client_key,
            user=user,
            password=password,
            token=token,
            timeout=timeout,
        )
    return EngineConnection(str(target))


_LSN = re.compile(r"^lsn=(\d+)$")


class WireConnection:
    """One ``agriql/2`` session. Safe to share between threads (calls are serialised)."""

    def __init__(
        self,
        url,
        *,
        security=None,
        ca_cert=None,
        client_cert=None,
        client_key=None,
        user=None,
        password=None,
        token=None,
        timeout=None,
    ):
        import ctypes

        env = os.environ.get
        mode = (security or env("AGRIQL_SECURITY_MODE") or "local").strip().lower()
        if mode not in _MODES:
            raise ValueError(f"security must be one of {', '.join(_MODES)}, not {mode!r}")
        url = _text(url, "url")
        ca_cert = ca_cert or env("AGRIQL_TLS_CA") or ""
        client_cert = client_cert or env("AGRIQL_TLS_CERT") or ""
        client_key = client_key or env("AGRIQL_TLS_KEY") or ""
        user = user or env("AGRIQL_AUTH_USER") or ""
        if mode == "token":
            secret = token or env("AGRIQL_AUTH_TOKEN") or ""
        elif mode == "password":
            secret = password or env("AGRIQL_AUTH_PASSWORD") or ""
        else:
            secret = ""
        self._lib = _library()
        if not getattr(self._lib, "has_wire", False):
            raise RuntimeError(
                "this libagriql_ffi has no agriql/2 client (agriql_wire_*); rebuild it from AgriQL "
                "3.10.1 or later, or pass protocol=1 for a legacy loopback server"
            )
        self.url = url
        self.security = mode
        self._mu = threading.Lock()
        out = ctypes.c_void_p()
        # The secret goes to the library from a buffer this object wipes right after the
        # call; the library keeps its own copy in zeroizing memory. (A Python str the caller
        # passed in cannot be wiped: prefer the environment variables, or drop the reference.)
        raw = _text(secret, "secret").encode()
        buf = ctypes.create_string_buffer(raw, len(raw) + 1)
        del raw
        try:
            status = self._lib.agriql_wire_connect(
                url.encode(),
                mode.encode(),
                _text(ca_cert, "ca_cert").encode(),
                _text(client_cert, "client_cert").encode(),
                _text(client_key, "client_key").encode(),
                _text(user, "user").encode(),
                ctypes.cast(buf, ctypes.c_char_p),
                ctypes.byref(out),
            )
        finally:
            ctypes.memset(buf, 0, ctypes.sizeof(buf))
            secret = None  # do not keep the secret on this object
        if status != 0 or not out.value:
            raise ConnectionError(_wire_error(self._lib))
        self._wire = out.value
        self.lsn = None
        if timeout is not None:
            self.set_timeout(timeout)

    def set_timeout(self, seconds):
        """Per-statement deadline on the server (``None`` or 0: the server's limit, 30 s)."""
        if not getattr(self._lib, "has_wire_timeout", False):
            raise RuntimeError("this libagriql_ffi has no agriql_wire_set_timeout_ms; rebuild it")
        if seconds is not None and (
            isinstance(seconds, bool)
            or not isinstance(seconds, (int, float))
            or seconds != seconds
            or seconds < 0
        ):
            raise ValueError("timeout must be a non-negative number of seconds, or None")
        ms = 0 if not seconds else max(1, min(int(seconds * 1000), 0xFFFFFFFF))
        with self._mu:
            self._check_open()
            self._lib.agriql_wire_set_timeout_ms(self._wire, ms)

    def query(self, sql):
        with self._mu:
            self._check_open()
            result = self._lib.agriql_wire_execute(self._wire, _text(sql, "sql").encode())
            if not result:
                raise RuntimeError(_wire_error(self._lib))
            try:
                status = self._lib.agriql_result_status(result)
                text = _decode(self._lib.agriql_result_text(result))
            finally:
                self._lib.agriql_free_result(result)
        if status != 0:
            raise RuntimeError(text or _wire_error(self._lib))
        # The server ends each statement's rows with its commit position (lsn=N).
        lines = text.split("\n")
        while lines and _LSN.match(lines[-1]):
            self.lsn = int(_LSN.match(lines[-1]).group(1))
            lines.pop()
        return Result("\n".join(lines))

    def _check_open(self):
        if not self._wire:
            raise RuntimeError("the connection is closed")

    def close(self):
        with self._mu:
            if self._wire:
                self._lib.agriql_wire_close(self._wire)
                self._wire = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class EngineConnection:
    """An engine in this process. Safe to share between threads (calls are serialised, and
    closing waits for a running query, so the handle is never used after it is freed)."""

    def __init__(self, path):
        self._lib = _library()
        self._mu = threading.Lock()
        self._db = ctypes_open(self._lib, _text(path, "path"))

    def query(self, sql):
        with self._mu:
            if not self._db:
                raise RuntimeError("the connection is closed")
            result = self._lib.agriql_execute(self._db, _text(sql, "sql").encode())
            if not result:
                raise RuntimeError(_error(self._lib))
            try:
                status = self._lib.agriql_result_status(result)
                text = _decode(self._lib.agriql_result_text(result))
            finally:
                self._lib.agriql_free_result(result)
        if status != 0:
            raise RuntimeError(text or _error(self._lib))
        return Result(text)

    def close(self):
        with self._mu:
            if self._db:
                self._lib.agriql_close(self._db)
                self._db = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class PortConnection:
    """Legacy ``agriql/1`` text protocol: unencrypted, so a server accepts it on loopback only.
    Use :class:`WireConnection` (the default for ``agriql://``) for everything else."""

    def __init__(self, url):
        raw = url.replace("agriql://", "", 1)
        database = None
        if "/" in raw:
            raw, database = raw.split("/", 1)
        host, sep, port = raw.rpartition(":")
        if not sep or not port.isdigit() or not 0 < int(port) < 65536:
            raise ValueError("expected agriql://host:port[/database]")
        host = host.strip("[]")
        if database is not None and not _DATABASE.match(database):
            raise ValueError("a database name is a letter or _ followed by letters, digits or _")
        # Plaintext: never send SQL (or anything else) off this machine.
        addresses = {info[4][0] for info in socket.getaddrinfo(host, int(port))}
        if not addresses or not all(_loopback(a) for a in addresses):
            raise ValueError(
                "protocol=1 is unencrypted and only reaches a server on this machine; "
                "use protocol=2 (the default) for other hosts"
            )
        self.host = host
        self.port = int(port)
        self.database = database

    def query(self, sql):
        sql = _text(sql, "sql")
        if any(line.strip().startswith(".") for line in sql.splitlines()):
            raise ValueError("a line starting with '.' is a protocol command, not SQL")
        sock = socket.create_connection((self.host, self.port), timeout=5)
        try:
            payload = ""
            if self.database:
                payload += f"USE DATABASE {self.database};\n"
            payload += sql.strip() + "\n.quit\n"
            sock.sendall(payload.encode())
            chunks = []
            size = 0
            while True:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                size += len(chunk)
                if size > _MAX_LEGACY_REPLY:
                    raise ConnectionError("the server's reply exceeds 64 MiB")
                chunks.append(chunk)
        finally:
            sock.close()
        data = b"".join(chunks)
        if not data:
            raise ConnectionError(f"agriql://{self.host}:{self.port} closed without a reply")
        return Result(_decode(data))

    def close(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None


def _loopback(address):
    import ipaddress

    try:
        return ipaddress.ip_address(address.split("%")[0]).is_loopback
    except ValueError:
        return False


def ctypes_open(lib, path):
    import ctypes

    out = ctypes.c_void_p()
    encoded = None if path in ("", ":memory:") else path.encode()
    status = lib.agriql_open(encoded, ctypes.byref(out))
    if status != 0 or not out.value:
        raise RuntimeError(_error(lib))
    return out.value


def _error(lib):
    raw = lib.agriql_thread_error()
    if not raw:
        return "AGRIQL-2701: the engine returned no message"
    return _decode(raw)


def _wire_error(lib):
    raw = lib.agriql_wire_thread_error()
    if not raw:
        return "AGRIQL-2809: the agriql/2 client returned no message"
    return _decode(raw)
