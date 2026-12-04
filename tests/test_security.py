"""Security properties of the client that hold without the engine library."""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agriql import _ffi
from agriql.connection import PortConnection, _text, connect


class LibraryLoading(unittest.TestCase):
    def test_the_current_directory_is_never_searched(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("libagriql_ffi.so", "libagriql_ffi.dylib", "agriql_ffi.dll"):
                Path(d, name).write_bytes(b"not a library")
            old = os.getcwd()
            os.chdir(d)
            try:
                with mock.patch.dict(os.environ, {"AGRIQL_FFI": ""}):
                    try:
                        found = _ffi.find_library()
                    except FileNotFoundError:
                        found = None
                self.assertTrue(found is None or Path(str(found)).parent != Path(d).resolve(),
                                f"loaded {found} from the current directory")
            finally:
                os.chdir(old)

    def test_agriql_ffi_must_be_absolute(self):
        with mock.patch.dict(os.environ, {"AGRIQL_FFI": "libagriql_ffi.so"}):
            with self.assertRaises(ValueError):
                _ffi.find_library()

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_a_library_others_can_replace_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            lib = Path(d, "libagriql_ffi.so")
            lib.write_bytes(b"x")
            os.chmod(d, 0o700)
            os.chmod(lib, 0o666)
            with mock.patch.dict(os.environ, {"AGRIQL_FFI": str(lib)}):
                with self.assertRaises(PermissionError):
                    _ffi.find_library()
            os.chmod(lib, 0o600)
            os.chmod(d, 0o777)
            with mock.patch.dict(os.environ, {"AGRIQL_FFI": str(lib)}):
                with self.assertRaises(PermissionError):
                    _ffi.find_library()
            os.chmod(d, 0o700)
            with mock.patch.dict(os.environ, {"AGRIQL_FFI": str(lib)}):
                self.assertEqual(_ffi.find_library(), lib)
            self.assertFalse(lib.stat().st_mode & stat.S_IWOTH)


class Inputs(unittest.TestCase):
    def test_nul_and_non_strings_are_refused(self):
        with self.assertRaises(ValueError):
            _text("SELECT 1;\0DROP TABLE t;", "sql")
        with self.assertRaises(TypeError):
            _text(b"SELECT 1;", "sql")
        self.assertEqual(_text("ok", "sql"), "ok")

    def test_protocol_must_be_known(self):
        with self.assertRaises(ValueError):
            connect("agriql://127.0.0.1:5471", protocol=3)


class LegacyProtocol(unittest.TestCase):
    def test_plaintext_never_leaves_the_machine(self):
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("203.0.113.7", 5471))]):
            with self.assertRaises(ValueError):
                PortConnection("agriql://db.example.org:5471/farm")
        c = PortConnection("agriql://127.0.0.1:5471/farm")
        self.assertEqual((c.host, c.port, c.database), ("127.0.0.1", 5471, "farm"))

    def test_the_database_name_cannot_inject_statements(self):
        for bad in ("farm; DROP DATABASE agriql", "farm\n.quit", "../x", ""):
            with self.assertRaises(ValueError):
                PortConnection(f"agriql://127.0.0.1:5471/{bad}")

    def test_protocol_commands_cannot_be_smuggled_in_sql(self):
        c = PortConnection("agriql://127.0.0.1:5471")
        with self.assertRaises(ValueError):
            c.query("SELECT 1;\n.shutdown")

    def test_bad_ports_are_refused(self):
        for bad in ("agriql://127.0.0.1", "agriql://127.0.0.1:0", "agriql://127.0.0.1:99999"):
            with self.assertRaises(ValueError):
                PortConnection(bad)


if __name__ == "__main__":
    unittest.main()
