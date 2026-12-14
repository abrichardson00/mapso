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
        # the heading of the filter's control (Map.controls); None: "{source} · {column}"
        self.label: str | None = None

    def is_noop(self) -> bool:
        """True when the filter, as currently set, keeps every row - e.g. a range spanning the
        column's whole min..max, or a multi-select with every value selected (the defaults
        a filter is created with). A no-op filter is left out of the render/selection SQL
        and the cache signature: otherwise merely ADDING a filter counts as filtering, which
        turns on the selective-filter full-resolution fallback - raw, unsimplified features
        for any viewport with <= FULL_RES_FALLBACK_MAX_ROWS rows (AIS: 22 MB instead of
        8.6 MB per zoom-6 move). It also stops an untouched filter hiding NULL rows."""
        return False

    def signature(self) -> tuple:
        """A hashable fingerprint of this filter's state, for data-cache invalidation.
        Subclasses extend it with their own state."""
        return (self.name, self.column, self.client_side)
