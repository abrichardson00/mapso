"""DataInput: anything add_data accepts, reduced to one DuckDB FROM fragment."""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod

from duckdb import DuckDBPyConnection


class DataInput(ABC):
    """One input to add_data, as DuckDB sees it."""

    #: a short tag for logs and the manifest ('frame', 'file', 'relation', 'sql', 'ibis')
    kind: str = "input"

    def __init__(self):
        # keeps names this input registers on a connection unique
        self._token = uuid.uuid4().hex[:10]

    @property
    def view_name(self) -> str:
        return f"_mapso_input_{self._token}"

    @property
    @abstractmethod
    def description(self) -> str:
        """One line naming the input for logs and error messages."""

    @abstractmethod
    def from_sql(self, con: DuckDBPyConnection) -> str:
        """A FROM-able fragment reading the input on `con`. Idempotent: it may register
        something on `con` the first time and must return the same fragment after."""

    @abstractmethod
    def fingerprint(self, con: DuckDBPyConnection) -> str:
        """A string that changes when the data changes."""

    @abstractmethod
    def size_estimate(self, con: DuckDBPyConnection) -> tuple[int, int]:
        """(rows, bytes) - an estimate of the in-memory footprint, for the big-input guard."""

    def schema(self, con: DuckDBPyConnection) -> list[tuple[str, str]]:
        """[(column, DuckDB type), ...] of the input."""
        rows = con.sql(f"DESCRIBE SELECT * FROM {self.from_sql(con)}").fetchall()
        return [(r[0], r[1]) for r in rows]

    def row_count(self, con: DuckDBPyConnection) -> int:
        return con.sql(f"SELECT COUNT(*) FROM {self.from_sql(con)}").fetchone()[0]

    def sampled_size_estimate(self, con: DuckDBPyConnection, sample_rows: int = 10_000) -> tuple[int, int]:
        """(rows, bytes) by scaling the Arrow footprint of the first `sample_rows` rows."""
        rows = self.row_count(con)
        sample = con.sql(f"SELECT * FROM {self.from_sql(con)} LIMIT {sample_rows}").to_arrow_table()
        per_row = sample.nbytes / max(sample.num_rows, 1)
        return rows, int(per_row * rows)

    def release(self, con: DuckDBPyConnection) -> None:
        """Drop anything ``from_sql`` registered on `con` (a no-op for most inputs)."""

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.description}>"
