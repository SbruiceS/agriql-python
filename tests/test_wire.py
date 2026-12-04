"""agriql/2 from Python against a live server.

Needs the ``agriql`` binary (``AGRIQL_BIN``, or target/debug|release next to this repo) and
``libagriql_ffi`` (``AGRIQL_FFI``, or the same target directory). The TLS test also needs the
``openssl`` command. Tests are skipped, not failed, when a prerequisite is missing.
"""

import os
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from agriql import connect

REPO = Path(__file__).resolve().parents[3]


def _binary():
    wanted = os.environ.get("AGRIQL_BIN")
    if wanted and Path(wanted).is_file():
        return wanted
    roots = [os.environ.get("CARGO_TARGET_DIR"), str(REPO / "target")]
    for root in filter(None, roots):
        for profile in ("debug", "release"):
            exe = Path(root) / profile / "agriql"
            if exe.is_file():
                return str(exe)
    return None


def _ffi_available():
    if os.environ.get("AGRIQL_FFI"):
        return True
    root = os.environ.get("CARGO_TARGET_DIR")
    if root:
        for profile in ("debug", "release"):
            for name in ("libagriql_ffi.dylib", "libagriql_ffi.so", "agriql_ffi.dll"):
                lib = Path(root) / profile / name
                if lib.is_file():
                    os.environ["AGRIQL_FFI"] = str(lib)
                    return True
    try:
        from agriql._ffi import load

        load()
        return True
    except (FileNotFoundError, OSError):
        return False


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _Server:
    def __init__(self, binary, data_dir, env):
        self.port = _free_port()
        self.url = f"agriql://127.0.0.1:{self.port}"
        full = {k: v for k, v in os.environ.items() if not k.startswith("AGRIQL_")}
        full.update(env)
        full["AGRIQL_DATA_DIR"] = data_dir
        full["AGRIQL_HOME"] = data_dir
        self.log = open(Path(data_dir) / "server.log", "w")
        self.proc = subprocess.Popen(
            [binary, "server", "--host", "127.0.0.1", "--port", str(self.port)],
            env=full,
            stdout=self.log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 20
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError(Path(data_dir, "server.log").read_text())
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=0.2).close()
                return
            except OSError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("server did not start")

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.log.close()


BINARY = _binary()
HAVE_FFI = _ffi_available()


@unittest.skipUnless(BINARY and HAVE_FFI, "needs the agriql binary and libagriql_ffi")
class LocalWireTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="agriql-py-wire-")
        cls.server = _Server(BINARY, cls.tmp, {"AGRIQL_SECURITY_MODE": "local"})

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_agriql2_is_the_default_and_returns_clean_rows(self):
        with connect(self.server.url, security="local") as db:
            self.assertIn("protocol", db.query("SHOW SERVER;").text)
            db.query("CREATE TABLE plots (id INT32 PRIMARY KEY, crop TEXT, y FLOAT64 UNIT T_PER_HA);")
            db.query("INSERT INTO plots VALUES (1, 'maize', 4.5), (2, 'wheat\tnew', 3.0);")
            rows = db.query("SELECT id, crop FROM plots WHERE y > 3500 KG_PER_HA ORDER BY id;").to_records()
            self.assertEqual(rows, [{"id": "1", "crop": "maize"}])
            # A tab inside a value travels escaped (one row stays one line) and comes back a tab.
            result = db.query("SELECT id, crop FROM plots WHERE id = 2;")
            self.assertIn("wheat\\tnew", result.text)
            self.assertEqual(result.to_records(), [{"id": "2", "crop": "wheat\tnew"}])
            # The commit position is exposed, not mixed into the rows.
            self.assertNotIn("lsn=", db.query("SELECT COUNT(*) FROM plots;").text)
            self.assertIsInstance(db.lsn, int)

    def test_errors_and_closed_connections(self):
        db = connect(self.server.url, security="local")
        with self.assertRaises(RuntimeError) as err:
            db.query("SELECT nope FROM nowhere;")
        self.assertIn("AGRIQL-", str(err.exception))
        db.close()
        with self.assertRaises(RuntimeError):
            db.query("SHOW VERSION;")

    def test_server_side_timeout(self):
        with connect(self.server.url, security="local") as db:
            db.query("CREATE TABLE big (id INT64 PRIMARY KEY, v FLOAT64);")
            for start in range(0, 20000, 2000):
                values = ", ".join(f"({i}, {i}.5)" for i in range(start, start + 2000))
                db.query(f"INSERT INTO big VALUES {values};")
            db.set_timeout(0.001)
            with self.assertRaises(RuntimeError) as err:
                db.query("SELECT id FROM big WHERE v > 1 ORDER BY v DESC;")
            self.assertIn("AGRIQL-2810", str(err.exception))
            db.set_timeout(None)
            self.assertIn("20000", db.query("SELECT COUNT(*) FROM big;").text)

    def test_unknown_mode_and_protocol_are_refused(self):
        with self.assertRaises(ValueError):
            connect(self.server.url, security="plaintext")
        with self.assertRaises(ValueError):
            connect(self.server.url, protocol=3)


def _openssl(*args, cwd):
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


@unittest.skipUnless(BINARY and HAVE_FFI and shutil.which("openssl"), "needs agriql, libagriql_ffi and openssl")
class PasswordTlsWireTest(unittest.TestCase):
    """Password login is SCRAM-Argon2id bound to the TLS channel; Python adds no crypto."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="agriql-py-tls-")
        d = cls.tmp
        _openssl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                 "-keyout", "ca.key", "-out", "ca.pem", "-days", "2", "-subj", "/CN=agriql-test-ca", cwd=d)
        _openssl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                 "-keyout", "server.key", "-out", "server.csr", "-subj", "/CN=localhost", cwd=d)
        Path(d, "ext.cnf").write_text(
            "subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=CA:FALSE\n"
            "keyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n")
        _openssl("x509", "-req", "-in", "server.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
                 "-CAcreateserial", "-out", "server.pem", "-days", "2", "-extfile", "ext.cnf", cwd=d)
        cls.password = "correct horse battery staple"
        hashed = subprocess.run(
            [BINARY, "security", "hash-password"],
            input=f"{cls.password}\n{cls.password}\n",
            capture_output=True, text=True, check=True,
        ).stdout.strip().splitlines()[-1]
        cls.server = _Server(BINARY, d, {
            "AGRIQL_SECURITY_MODE": "password",
            "AGRIQL_TLS_CERT": str(Path(d, "server.pem")),
            "AGRIQL_TLS_KEY": str(Path(d, "server.key")),
            "AGRIQL_AUTH_USER": "agronomist",
            "AGRIQL_AUTH_PASSWORD_HASH": hashed,
        })
        cls.ca = str(Path(d, "ca.pem"))

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def url(self):
        return f"agriql://localhost:{self.server.port}"

    def test_password_login_over_tls(self):
        with connect(self.url(), security="password", ca_cert=self.ca,
                     user="agronomist", password=self.password) as db:
            self.assertIn("engine=", db.query("SHOW VERSION;").text)

    def test_wrong_password_and_missing_ca_are_refused(self):
        with self.assertRaises(ConnectionError):
            connect(self.url(), security="password", ca_cert=self.ca,
                    user="agronomist", password="wrong")
        with self.assertRaises(ConnectionError):
            connect(self.url(), security="password", user="agronomist", password=self.password)

    def test_plaintext_client_cannot_talk_to_a_tls_server(self):
        with self.assertRaises(ConnectionError):
            connect(self.url(), security="local")


if __name__ == "__main__":
    unittest.main()
