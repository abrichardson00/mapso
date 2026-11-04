from mapso.config import DUCKDB_TIMESTAMP_TYPES
from mapso.map.filters.filter import Filter


class RangeFilter(Filter):
    """Numeric or timestamp range filter (BETWEEN lower and upper)."""

    def __init__(self, source, column, filter_name):
        super().__init__(source, column, filter_name)
        self.filter_type = 'range'
        col = source.columns[column]
        self.is_timestamp = col.get('data_type') in DUCKDB_TIMESTAMP_TYPES
        self.range_lower = col['min']
        self.range_upper = col['max']

    def update_properties(self, filter_properties: dict):
        if 'range_lower' in filter_properties:
            self.range_lower = filter_properties['range_lower']
        if 'range_upper' in filter_properties:
            self.range_upper = filter_properties['range_upper']

    def _sql_literal(self, value) -> str:
        return f"TIMESTAMP '{value}'" if self.is_timestamp else f"{value}"

    def to_maplibre_property(self):
        # Timestamps are filtered server-side (SQL, see to_sql_condition) on refetch: the
        # GeoJSON stores them as strings whose format can differ from the range bounds'
        # format, so a client-side string comparison here would wrongly hide points. A
        # no-op ["all"] leaves the refetched, already-filtered data untouched.
        if self.is_timestamp:
            return ["all"]
        return [
            "all",
            [">=", ["get", self.column], self.range_lower],
            ["<=", ["get", self.column], self.range_upper],
        ]

    def is_noop(self) -> bool:
        col = self.source.columns.get(self.column, {})
        lo, hi = col.get("min"), col.get("max")
        if lo is None or hi is None:
            return False
        try:
            return self.range_lower <= lo and self.range_upper >= hi
        except TypeError:  # e.g. a brushed string bound vs a datetime min: not provably a no-op
            return False

    def to_sql_condition(self):
        return f"({self.column} BETWEEN {self._sql_literal(self.range_lower)} AND {self._sql_literal(self.range_upper)})"

    def signature(self) -> tuple:
        return super().signature() + (str(self.range_lower), str(self.range_upper))
