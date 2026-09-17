"""
Data fingerprints: the string the build cache compares to decide whether the input that
produced a cached build is still the input it is being asked for.

Three tiers, cheapest that is still honest wins:

- **content** - a hash of the rows themselves, computed in SQL: ``COUNT(*)`` plus the sum
  of ``hash()`` over each row struct. DuckDB's ``hash`` is deterministic across processes
  (unlike Python's builtin, which is salted per interpreter - the case a notebook restart
  exercises). Summing makes the key order-independent, which is right: every tile comes
  from a GROUP BY and the parquet is written ORDER BY location, so input order cannot
  change the output. The schema (names + types) is hashed in too, so a rename or a dtype
  change still counts. A new DuckDB version may hash differently - that costs one rebuild.
- **metadata** - for inputs where reading every row just to decide whether to read every
  row would be absurd: the file list with sizes and mtimes, or a query's text plus its row
  count (and optionally the max of a version column).
- **explicit** - ``add_data(fingerprint='v3')``: the caller knows best.

The tier is recorded in the string's prefix so the manifest shows which one applied.
"""

from __future__ import annotations

import hashlib
import os

from duckdb import DuckDBPyConnection

from mapso.config import FINGERPRINT_CONTENT_MAX_ROWS


def _sha(*parts: str, n: int = 16) -> str:
    # hashlib, never the builtin hash(): Python randomises string hashing per process
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:n]


def schema_digest(con: DuckDBPyConnection, from_sql: str) -> str:
    rows = con.sql(f"DESCRIBE SELECT * FROM {from_sql}").fetchall()
    return _sha(",".join(f"{r[0]}:{r[1]}" for r in rows), n=8)


def content_fingerprint(con: DuckDBPyConnection, from_sql: str) -> str:
    """The content tier: schema + order-independent row hash + row count."""
    n, h = con.sql(
        f"SELECT COUNT(*), SUM(hash(t)::HUGEINT) FROM {from_sql} AS t"
    ).fetchone()
    digest = int(h or 0) % (1 << 64)
    return f"content:{schema_digest(con, from_sql)}-{digest:016x}-{n}"


def metadata_fingerprint(*parts) -> str:
    """The metadata tier over whatever identifies the input's state."""
    return "meta:" + _sha(*(str(p) for p in parts))


def explicit_fingerprint(value) -> str:
    return "explicit:" + str(value)


def file_metadata_fingerprint(paths: list[str], *extra) -> str:
    """Local files: (relative name, size, mtime) per file - a rewrite in place changes the
    mtime, a re-export changes the size, a new partition dir changes the list."""
    stats = []
    for p in sorted(paths):
        st = os.stat(p)
        stats.append(f"{os.path.basename(p)}|{st.st_size}|{st.st_mtime_ns}")
    return metadata_fingerprint(len(paths), *stats, *extra)


def auto_fingerprint(con: DuckDBPyConnection, from_sql: str, *metadata_parts,
                     row_count: int | None = None,
                     max_content_rows: int = FINGERPRINT_CONTENT_MAX_ROWS) -> str:
    """Content when the input is small enough to hash cheaply, metadata otherwise.

    `metadata_parts` identify the input for the metadata tier (a query text, a URL);
    the row count is always appended to them.
    """
    if row_count is None:
        row_count = con.sql(f"SELECT COUNT(*) FROM {from_sql}").fetchone()[0]
    if row_count <= max_content_rows:
        return content_fingerprint(con, from_sql)
    return metadata_fingerprint(*metadata_parts, row_count)
