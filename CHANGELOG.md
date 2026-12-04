# Changelog

## 3.10.1.1

- `agriql://` addresses use `agriql/2` through `libagriql_ffi`:
  - plaintext frames on loopback in `local` mode;
  - otherwise TLS 1.3 with token, password or client-certificate login.
- `protocol=1` keeps the legacy text protocol. There is no automatic fallback.
- New `timeout` / `set_timeout()`: a server-side statement deadline.
- Result cells are unescaped, and `lsn=` is exposed as `.lsn`.
- Security:
  - The library loader never searches the current directory. A library planted there could
    otherwise run as you.
  - `AGRIQL_FFI` must be an absolute path, and only that file is tried.
  - On POSIX, a library is refused if its file or directory is writable by another user.
  - Search order: `AGRIQL_FFI`, a library inside the package, a source checkout's build, then
    the system library path.
  - The password or token is passed from a buffer that is wiped right after the call.
  - Strings with NUL characters are refused rather than silently cut short.
  - Engine connections serialise calls, so `close()` can no longer free a handle while
    another thread is still using it.
  - The legacy `protocol=1` client:
    - connects only to loopback addresses, because it is unencrypted;
    - validates the database name, which was pasted into a statement unchecked;
    - refuses protocol commands inside SQL;
    - stops reading a reply past 64 MiB.
