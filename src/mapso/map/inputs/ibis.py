"""
ibis tables as inputs, on any ibis backend.

The expression runs on its own backend and arrives lazily as Arrow, registered as a view.
With ``version_column`` the freshness check is one ``count(*), max(col)`` query, no pull.
"""

from __future__ import annotations

from duckdb import DuckDBPyConnection

from mapso.config import FINGERPRINT_CONTENT_MAX_ROWS
from mapso.logs import LOGGER
from mapso.map.inputs.base import DataInput
from mapso.map.inputs.fingerprint import content_fingerprint, metadata_fingerprint
from mapso.map.inputs.frames import FrameInput


def is_ibis_table(obj) -> bool:
    try:
        import ibis.expr.types as ir
    except ImportError:
        return False
    return isinstance(obj, ir.Table)


class IbisInput(DataInput):
    """An ibis Table expression.

    :param table: the ibis expression (any backend).
    :param version_column: a column whose max changes whenever the data does (updated_at,
        an autoincrement id). Makes the freshness check a metadata query instead of a pull.
    """

    kind = "ibis"

    def __init__(self, table, version_column: str | None = None):
        super().__init__()
        import ibis
        self.table = table
        self.version_column = version_column
        self.sql = str(ibis.to_sql(table))
        self._frame: FrameInput | None = None

    @property
    def description(self) -> str:
        return f"ibis table ({self._backend_name()})"

    def _backend_name(self) -> str:
        try:
            return self.table._find_backend().name
        except Exception:
            return "unknown backend"

    def _materialise(self) -> FrameInput:
        if self._frame is None:
            LOGGER.info("pulling ibis table from %s", self._backend_name())
            self._frame = FrameInput(self.table.to_pyarrow(), label="ibis")
        return self._frame

    def from_sql(self, con: DuckDBPyConnection) -> str:
        return self._materialise().from_sql(con)

    def release(self, con: DuckDBPyConnection) -> None:
        if self._frame is not None:
            self._frame.release(con)

    def remote_count(self) -> int:
        return int(self.table.count().to_pyarrow().as_py())

    def fingerprint(self, con: DuckDBPyConnection) -> str:
        if self.version_column is not None:
            # one aggregate on the database, no pull
            agg = self.table.aggregate(
                n=self.table.count(), v=self.table[self.version_column].max()
            ).to_pyarrow().to_pylist()[0]
            return metadata_fingerprint(self.kind, self.sql, agg["n"], agg["v"])
        if self._frame is not None:
            return content_fingerprint(con, self.from_sql(con))
        n = self.remote_count()
        if n <= FINGERPRINT_CONTENT_MAX_ROWS:
            return content_fingerprint(con, self.from_sql(con))
        return metadata_fingerprint(self.kind, self.sql, n)

    def size_estimate(self, con: DuckDBPyConnection) -> tuple[int, int]:
        return self._materialise().size_estimate(con)
