# agriql

Python client for the AgriQL engine. `import agriql` does not start a second database.

```python
import agriql

db = agriql.connect("farm.aqdb")
result = db.query("SELECT plant_id, soil_moisture FROM agriculture.soil")
result.to_records()
```

`to_pandas()`, `to_polars()`, and `to_arrow()` import those libraries only when called. Arrow IPC is not produced by the engine. `to_arrow()` builds a `pyarrow` table from the result grid.

## Install

`libagriql_ffi` must already be on the library path. Build it from [AgriQL](https://github.com/SbruiceS/AgriQL):

```bash
git clone https://github.com/SbruiceS/AgriQL.git
cd AgriQL
cargo build -p agriql-ffi --release
sudo cp target/release/libagriql_ffi.so /usr/local/lib
sudo ldconfig
```

Then:

```bash
pip install git+https://github.com/SbruiceS/agriql-python.git
pip install "agriql[pandas] @ git+https://github.com/SbruiceS/agriql-python.git"
```

If the library is not in a default directory, set `AGRIQL_FFI` to the full path of `libagriql_ffi.so`.

## Servers

`agriql.connect("agriql://host:5471/farm")` connects to an AgriQL server with `agriql/2`, through
the same library (`libagriql_ffi`): plaintext frames on loopback in `local` mode, otherwise TLS 1.3
with channel-bound authentication. This package adds no cryptography of its own.

```python
import os, agriql

with agriql.connect("agriql://db.example.org:5471/farm", security="password", ca_cert="ca.pem",
                    user="agronomist", password=os.environ["FARM_PASSWORD"], timeout=10) as db:
    rows = db.query("SELECT plot, yield FROM trial.yield WHERE yield > 4000 KG_PER_HA;").to_records()
    print(db.lsn)   # commit position of the last statement
```

| Argument | Environment variable | Mode |
|---|---|---|
| `security` | `AGRIQL_SECURITY_MODE` | `local` (default), `token`, `password`, `mtls` |
| `ca_cert` | `AGRIQL_TLS_CA` | TLS modes |
| `token` | `AGRIQL_AUTH_TOKEN` | `token` |
| `user`, `password` | `AGRIQL_AUTH_USER`, `AGRIQL_AUTH_PASSWORD` | `password` |
| `client_cert`, `client_key` | `AGRIQL_TLS_CERT`, `AGRIQL_TLS_KEY` | `mtls` |

`timeout` (seconds) or `db.set_timeout()` asks the server to stop a statement sooner than its own
30 s limit; a stopped statement raises `AGRIQL-2810` and changed nothing. One connection may be
shared between threads (calls are serialised). `protocol=1` selects the legacy text protocol,
which servers accept on loopback only; there is no automatic fallback.

This package is not published on PyPI.
