"""URI, cloud storage, and database reader helpers extracted from `readers.py`."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from pytae._pandas_compat import lazy_pd as pd


def _normalize_source(source: Any, *, _force_nt: bool = False) -> Any:
    """Normalize Git Bash / MSYS paths on Windows when source is a path string, Path, or list of them."""
    if isinstance(source, (str, Path)) and str(source).startswith("sample:"):
        from pytae import DATA_PATH

        s_name = str(source)[7:].strip().removesuffix(".parquet")
        cand = DATA_PATH / f"{s_name}.parquet"
        if cand.exists():
            return cand
    if is_db_or_cloud_uri(source):
        return _normalize_uri(source)
    if isinstance(source, (str, Path)):
        from pytae.cli_parsing import resolve_input_path

        return resolve_input_path(str(source), _force_nt=_force_nt)
    elif isinstance(source, (list, tuple)):
        from pytae.cli_parsing import resolve_input_path

        return [resolve_input_path(str(s), _force_nt=_force_nt) for s in source]
    return source


def is_db_or_cloud_uri(s: Any) -> bool:
    """Return True if s is a supported database or cloud storage URI."""
    if not isinstance(s, (str, Path)):
        return False
    s_str = str(s).strip().lower().replace("\\", "/")
    return any(
        s_str.startswith(pfx)
        for pfx in (
            "sqlite://",
            "sqlite:/",
            "duckdb://",
            "duckdb:/",
            "s3://",
            "s3:/",
            "gcs://",
            "gcs:/",
            "gs://",
            "gs:/",
            "http://",
            "https://",
            "hf://",
        )
    )


def _normalize_uri(s: str | Path) -> str:
    s_str = str(s).strip()
    for pfx in ("sqlite", "duckdb", "s3", "gcs", "gs", "http", "https", "hf"):
        lower = s_str.lower()
        if lower.startswith(f"{pfx}:///"):
            return s_str
        if lower.startswith(f"{pfx}://"):
            return s_str
        if lower.startswith(f"{pfx}:\\\\") or lower.startswith(f"{pfx}:\\"):
            rest = s_str[len(pfx) + 1 :].lstrip("\\/")
            if pfx in ("sqlite", "duckdb"):
                return f"{pfx}://{rest}"
            else:
                return f"{pfx}://{rest}"
        if lower.startswith(f"{pfx}:/"):
            rest = s_str[len(pfx) + 1 :]
            if pfx in ("sqlite", "duckdb"):
                return f"{pfx}://{rest}"
            else:
                return f"{pfx}://{rest.lstrip('/')}"
    return s_str


def parse_db_uri(uri: str | Path) -> tuple[str, str, str]:
    """Parse a sqlite:// or duckdb:// URI.

    Returns: (scheme, db_path, target)
      where target is a table name or SQL query string (or empty if omitted).
    """
    clean = _normalize_uri(uri)
    scheme, _, rest = clean.partition("://")
    scheme = scheme.lower()
    if ":" in rest:
        p_part, _, target = rest.rpartition(":")
        if len(p_part) == 1 and p_part.isalpha():
            p_part = rest
            target = ""
    else:
        p_part = rest
        target = ""
    return scheme, p_part.strip(), target.strip()


def read_uri(uri: str | Path, **opts: Any) -> tuple[Path, Any]:
    """Read a dataset from a database (sqlite://, duckdb://) or cloud URI (s3://, gcs://, gs://)."""
    import polars as pl

    clean = _normalize_uri(uri)
    scheme = clean.split("://", 1)[0].lower()

    if scheme == "sqlite":
        import sqlite3

        _, db_path_str, target = parse_db_uri(clean)
        db_path = Path(db_path_str).expanduser()
        if not db_path.exists():
            raise FileNotFoundError(f"SQLite database file not found: {db_path}")

        conn = sqlite3.connect(str(db_path))
        try:
            if not target:
                cursor = conn.cursor()
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
                tables = [row[0] for row in cursor.fetchall()]
                if len(tables) == 1:
                    target = tables[0]
                elif not tables:
                    raise ValueError(f"SQLite database '{db_path.name}' contains no user tables.")
                else:
                    raise ValueError(
                        f"Table name required for sqlite URI: sqlite://{db_path.name}:<table_name>. "
                        f"Available tables: {', '.join(tables)}"
                    )

            if re.match(r"^\s*(?:select|with)\s+", target, re.IGNORECASE):
                query = target
                tbl_label = "query"
            else:
                safe_target = target.replace('"', '""')
                query = f'SELECT * FROM "{safe_target}"'
                tbl_label = target

            nrows = opts.pop("nrows", None) or opts.pop("n_rows", None)
            if nrows is not None:
                query = f"{query.rstrip(';')} LIMIT {int(nrows)}"

            df = pl.read_database(query, conn)
            return Path(f"sqlite://{db_path.name}:{tbl_label}"), df
        finally:
            conn.close()

    if scheme == "duckdb":
        try:
            import duckdb
        except ImportError:
            raise ImportError(
                "duckdb is required to read duckdb:// URIs. Install it with: pip install duckdb"
            ) from None

        _, db_path_str, target = parse_db_uri(clean)
        duck_conn: Any
        if db_path_str in (":memory:", ""):
            duck_conn = duckdb.connect()
            db_name = ":memory:"
        else:
            db_path = Path(db_path_str).expanduser()
            if not db_path.exists():
                raise FileNotFoundError(f"DuckDB database file not found: {db_path}")
            duck_conn = duckdb.connect(str(db_path), read_only=True)
            db_name = db_path.name

        try:
            if not target:
                cursor = duck_conn.cursor()
                tables = [row[0] for row in cursor.execute("SHOW TABLES").fetchall()]
                if len(tables) == 1:
                    target = tables[0]
                elif not tables:
                    raise ValueError(f"DuckDB database '{db_name}' contains no user tables.")
                else:
                    raise ValueError(
                        f"Table name required for duckdb URI: duckdb://{db_name}:<table_name>. "
                        f"Available tables: {', '.join(tables)}"
                    )

            if re.match(r"^\s*(?:select|with)\s+", target, re.IGNORECASE):
                query = target
                tbl_label = "query"
            else:
                safe_target = target.replace('"', '""')
                query = f'SELECT * FROM "{safe_target}"'
                tbl_label = target

            nrows = opts.pop("nrows", None) or opts.pop("n_rows", None)
            if nrows is not None:
                query = f"{query.rstrip(';')} LIMIT {int(nrows)}"

            if hasattr(duck_conn, "sql"):
                rel = duck_conn.sql(query)
            elif hasattr(duck_conn, "query"):
                rel = duck_conn.query(query)
            else:
                rel = duck_conn.execute(query)

            df_obj: Any
            if hasattr(rel, "pl"):
                df_obj = rel.pl()
            elif hasattr(rel, "arrow"):
                arrow_obj = rel.arrow()
                arrow_tbl = arrow_obj.read_all() if hasattr(arrow_obj, "read_all") else arrow_obj
                df_obj = pl.from_arrow(arrow_tbl)
            elif hasattr(rel, "to_arrow_table"):
                df_obj = pl.from_arrow(rel.to_arrow_table())
            elif hasattr(rel, "fetch_arrow_table"):
                df_obj = pl.from_arrow(rel.fetch_arrow_table())
            elif hasattr(duck_conn, "fetch_arrow_table"):
                df_obj = pl.from_arrow(duck_conn.fetch_arrow_table())
            elif hasattr(rel, "df"):
                df_obj = pl.from_pandas(rel.df())
            else:
                df_obj = pl.from_pandas(duck_conn.df())
            if not isinstance(df_obj, pl.DataFrame):
                df_obj = pl.DataFrame(df_obj)
            return Path(f"duckdb://{db_name}:{tbl_label}"), df_obj
        finally:
            duck_conn.close()

    if scheme in ("s3", "gcs", "gs"):
        fmt = opts.pop("fmt", opts.pop("format", None))
        low = clean.lower()
        if fmt:
            fmt = fmt.lower().lstrip(".")
        elif any(low.endswith(ext) for ext in (".parquet", ".pq")):
            fmt = "parquet"
        elif any(low.endswith(ext) for ext in (".csv", ".tsv", ".txt", ".dat")):
            fmt = "csv"
        elif any(low.endswith(ext) for ext in (".ipc", ".arrow", ".feather")):
            fmt = "ipc"
        elif any(low.endswith(ext) for ext in (".ndjson", ".jsonl")):
            fmt = "ndjson"
        else:
            fmt = "parquet"

        nrows = opts.pop("nrows", None) or opts.pop("n_rows", None)
        if fmt == "parquet":
            if nrows is not None:
                df = pl.scan_parquet(clean, **opts).head(nrows).collect()
            else:
                df = pl.read_parquet(clean, **opts)
        elif fmt == "csv":
            sep = opts.pop("sep", None) or opts.pop("delimiter", None)
            if sep:
                opts["separator"] = sep
            if nrows is not None:
                opts["n_rows"] = nrows
            df = pl.read_csv(clean, **opts)
        elif fmt == "ipc":
            if nrows is not None:
                df = pl.scan_ipc(clean, **opts).head(nrows).collect()
            else:
                df = pl.read_ipc(clean, **opts)
        elif fmt == "ndjson":
            if nrows is not None:
                df = pl.scan_ndjson(clean, **opts).head(nrows).collect()
            else:
                df = pl.read_ndjson(clean, **opts)
        else:
            raise ValueError(f"Unsupported cloud file format '{fmt}' for URI: {clean}")

        cloud_name = clean.rstrip("/").rpartition("/")[2] or clean
        return Path(cloud_name), df

    if scheme in ("http", "https"):
        import io
        import urllib.request

        fmt = opts.pop("fmt", opts.pop("format", None))
        url_path = clean.split("?", 1)[0].split("#", 1)[0]
        low = url_path.lower()
        if fmt:
            fmt = fmt.lower().lstrip(".")
        elif any(low.endswith(ext) for ext in (".parquet", ".pq")):
            fmt = "parquet"
        elif any(low.endswith(ext) for ext in (".csv", ".tsv", ".txt", ".dat")):
            fmt = "csv"
        elif any(low.endswith(ext) for ext in (".ipc", ".arrow", ".feather")):
            fmt = "ipc"
        elif any(low.endswith(ext) for ext in (".ndjson", ".jsonl")):
            fmt = "ndjson"
        elif any(low.endswith(ext) for ext in (".xlsx", ".xls")):
            fmt = "excel"
        elif any(low.endswith(ext) for ext in (".json",)):
            fmt = "json"
        else:
            fmt = "csv"

        req = urllib.request.Request(clean, headers={"User-Agent": "pytae"})
        with urllib.request.urlopen(req) as resp:
            content = resp.read()
        buf = io.BytesIO(content)

        nrows = opts.pop("nrows", None) or opts.pop("n_rows", None)
        if fmt == "parquet":
            if nrows is not None:
                df = pl.read_parquet(buf, **opts).head(nrows)
            else:
                df = pl.read_parquet(buf, **opts)
        elif fmt == "csv":
            sep = opts.pop("sep", None) or opts.pop("delimiter", None)
            if sep:
                opts["separator"] = sep
            if nrows is not None:
                opts["n_rows"] = nrows
            df = pl.read_csv(buf, **opts)
        elif fmt == "ipc":
            df = pl.read_ipc(buf, **opts)
            if nrows is not None:
                df = df.head(nrows)
        elif fmt == "ndjson":
            df = pl.read_ndjson(buf, **opts)
            if nrows is not None:
                df = df.head(nrows)
        elif fmt == "excel":
            import pandas as pd
            pdf = pd.read_excel(buf, **opts)
            if nrows is not None:
                pdf = pdf.head(nrows)
            df = pl.from_pandas(pdf)
        elif fmt == "json":
            df = pl.read_json(buf, **opts)
            if nrows is not None:
                df = df.head(nrows)
        else:
            raise ValueError(f"Unsupported HTTP file format '{fmt}' for URI: {clean}")

        url_name = url_path.rstrip("/").rpartition("/")[2] or "remote_data"
        return Path(url_name), df

    raise ValueError(f"Unsupported database/cloud URI scheme: '{scheme}' in '{uri}'")


def scan_uri(uri: str | Path, **opts: Any) -> tuple[Path, Any]:
    """Lazily scan a dataset from a database (sqlite://, duckdb://) or cloud URI (s3://, gcs://, gs://)."""
    import polars as pl

    clean = _normalize_uri(uri)
    scheme = clean.split("://", 1)[0].lower()

    if scheme in ("sqlite", "duckdb", "http", "https"):
        p, df = read_uri(clean, **opts)
        return p, df.lazy()

    if scheme in ("s3", "gcs", "gs"):
        fmt = opts.pop("fmt", opts.pop("format", None))
        low = clean.lower()
        if fmt:
            fmt = fmt.lower().lstrip(".")
        elif any(low.endswith(ext) for ext in (".parquet", ".pq")):
            fmt = "parquet"
        elif any(low.endswith(ext) for ext in (".csv", ".tsv", ".txt", ".dat")):
            fmt = "csv"
        elif any(low.endswith(ext) for ext in (".ipc", ".arrow", ".feather")):
            fmt = "ipc"
        elif any(low.endswith(ext) for ext in (".ndjson", ".jsonl")):
            fmt = "ndjson"
        else:
            fmt = "parquet"

        if fmt == "parquet":
            lf = pl.scan_parquet(clean, **opts)
        elif fmt == "csv":
            sep = opts.pop("sep", None) or opts.pop("delimiter", None)
            if sep:
                opts["separator"] = sep
            lf = pl.scan_csv(clean, **opts)
        elif fmt == "ipc":
            lf = pl.scan_ipc(clean, **opts)
        elif fmt == "ndjson":
            lf = pl.scan_ndjson(clean, **opts)
        else:
            raise ValueError(f"Unsupported cloud file format '{fmt}' for scanning URI: {clean}")

        cloud_name = clean.rstrip("/").rpartition("/")[2] or clean
        return Path(cloud_name), lf

    raise ValueError(f"Unsupported database/cloud URI scheme: '{scheme}' in '{uri}'")
