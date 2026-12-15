from abc import ABC

from mapso.map.sources.source import Source


class Filter(ABC):
    """Base class for a map filter."""

    def __init__(self, source: Source, column: str, filter_name: str):
        self.source = source
        self.column = column
        self.name = filter_name
        # True: applied by MapLibre in the browser (instant, but exact only at full res)
        self.client_side = False
        # the control's heading; None: "{source} · {column}"
        self.label: str | None = None

    def is_noop(self) -> bool:
        """True when the filter keeps every row, as it does when created.

        A no-op filter is left out of the SQL, so merely adding one doesn't trigger the
        full-resolution fallback or hide NULL rows."""
        return False

    def signature(self) -> tuple:
        """A hashable fingerprint of the filter's state, for cache invalidation."""
        return (self.name, self.column, self.client_side)
