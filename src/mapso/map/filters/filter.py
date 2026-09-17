from abc import ABC

from mapso.map.sources.source import Source


class Filter(ABC):
    """
    Base class for a map filter
    """

    def __init__(self, source: Source, column: str, filter_name: str):
        self.source = source
        self.column = column
        self.name = filter_name
        # False (default) = applied server-side by re-fetching the (re-aggregated) data
        # with this filter's SQL condition (correct on aggregated views). True = applied
        # only client-side via a maplibre set_filter (instant, no refetch, but can't
        # re-aggregate - correct only at full-resolution zoom). Set by Map.add_data/add_filter.
        self.client_side = False

    def signature(self) -> tuple:
        """A hashable fingerprint of this filter's state, for data-cache invalidation.
        Subclasses extend it with their own state."""
        return (self.name, self.column, self.client_side)
