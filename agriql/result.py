"""A query result is a grid from the engine. pandas, Polars, and Arrow are optional views."""


_ESCAPES = {"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}


def unescape(cell):
    """Undoes the engine's cell escaping (backslash t, n, r and backslash)."""
    if "\\" not in cell:
        return cell
    out = []
    i = 0
    while i < len(cell):
        ch = cell[i]
        if ch == "\\" and i + 1 < len(cell) and cell[i + 1] in _ESCAPES:
            out.append(_ESCAPES[cell[i + 1]])
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


class Result:
    def __init__(self, text):
        self.text = text

    def to_records(self):
        """Rows as dicts. A cell's tab/newline/backslash escapes are undone; an empty cell
        (NULL or empty text: the engine prints both the same) is ``""``."""
        lines = [line for line in self.text.splitlines() if line]
        if len(lines) < 2 or "\t" not in lines[0]:
            return [{"text": line} for line in lines]
        header = [unescape(h) for h in lines[0].split("\t")]
        return [dict(zip(header, (unescape(c) for c in line.split("\t")))) for line in lines[1:]]

    def to_pandas(self):
        try:
            import pandas as pd
        except ImportError as exc:
            raise ImportError("pandas is not installed. Use pip install 'agriql[pandas]'.") from exc
        return pd.DataFrame(self.to_records())

    def to_polars(self):
        try:
            import polars as pl
        except ImportError as exc:
            raise ImportError("polars is not installed. Use pip install 'agriql[polars]'.") from exc
        return pl.DataFrame(self.to_records())

    def to_arrow(self):
        try:
            import pyarrow as pa
        except ImportError as exc:
            raise ImportError(
                "pyarrow is not installed. The engine does not emit Arrow IPC yet. "
                "Use pip install 'agriql[arrow]' to build a table from the result grid."
            ) from exc
        return pa.Table.from_pylist(self.to_records())
