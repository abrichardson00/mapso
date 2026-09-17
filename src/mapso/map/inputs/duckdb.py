"""
DuckDB-native inputs: a DuckDBPyRelation, a SQL query string, or a table name - on the
map's own connection or on another one.

On the map's connection the input is read in place (no copy): a query becomes a
parenthesised subquery, a table its name. A relation from ANOTHER connection references
tables that connection knows and ours doesn't, so its SQL is tried on our connection first
and, when that fails, the relation is materialised to Arrow once and registered - the
same shape as a frame input from then on.
"""

from __future__ import annotations

import re

from duckdb import DuckDBPyConnection, DuckDBPyRelation

from mapso.logs import LOGGER
from mapso.map.inputs.base import DataInput
from mapso.map.inputs.fingerprint import auto_fingerprint
from mapso.map.inputs.frames import FrameInput

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]*$")
_QUERY_START = re.compile(r"^\s*(select|with|from|pivot|unpivot|values|describe|summarize)\b",
                          re.IGNORECASE)


def looks_like_query(value: str) -> bool:
    return bool(_QUERY_START.match(value))


def is_identifier(value: str) -> bool:
    return bool(_IDENTIFIER.match(value))


def table_exists(con: DuckDBPyConnection, name: str) -> bool:
    try:
        con.sql(f"DESCRIBE {name}")
        return True
    except Exception:
        return False


class QueryInput(DataInput):
    """A SQL query or table name evaluated on the map's connection."""

    kind = "sql"

    def __init__(self, sql: str, is_table: bool = False):
        super().__init__()
        self.sql = sql.strip().rstrip(";")
        self.is_table = is_table

    @property
    def description(self) -> str:
        return f"table {self.sql}" if self.is_table else f"query {self.sql[:60]!r}"

    def from_sql(self, con: DuckDBPyConnection) -> str:
        return self.sql if self.is_table else f"({self.sql})"

    def fingerprint(self, con: DuckDBPyConnection) -> str:
        # content when affordable; a query's text + row count otherwise
        return auto_fingerprint(con, self.from_sql(con), self.kind, self.sql)

    def size_estimate(self, con: DuckDBPyConnection) -> tuple[int, int]:
        return self.sampled_size_estimate(con)


class RelationInput(DataInput):
    """A DuckDBPyRelation - read in place when its SQL runs on our connection, otherwise
    materialised once."""

    kind = "relation"

    def __init__(self, relation: DuckDBPyRelation):
        super().__init__()
        self.relation = relation
        self.sql = relation.sql_query()
        self._fallback: FrameInput | None = None

    @property
    def description(self) -> str:
        return f"relation {self.sql[:60]!r}"

    def from_sql(self, con: DuckDBPyConnection) -> str:
        if self._fallback is not None:
            return self._fallback.from_sql(con)
        try:
            con.sql(f"DESCRIBE SELECT * FROM ({self.sql})")
            return f"({self.sql})"
        except Exception:
            LOGGER.info("relation input references tables our connection can't see; "
                        "materialising it once")
            self._fallback = FrameInput(self.relation.to_arrow_table(), label="relation")
            return self._fallback.from_sql(con)

    def release(self, con: DuckDBPyConnection) -> None:
        if self._fallback is not None:
            self._fallback.release(con)

    def fingerprint(self, con: DuckDBPyConnection) -> str:
        return auto_fingerprint(con, self.from_sql(con), self.kind, self.sql)

    def size_estimate(self, con: DuckDBPyConnection) -> tuple[int, int]:
        if self._fallback is not None:
            return self._fallback.size_estimate(con)
        return self.sampled_size_estimate(con)


def foreign_table_input(con: DuckDBPyConnection, table: str) -> RelationInput:
    """(connection, 'table') - a table on another DuckDB connection."""
    return RelationInput(con.table(table))
