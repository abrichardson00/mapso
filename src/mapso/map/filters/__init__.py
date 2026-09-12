from .filter import Filter
from .range_filter import RangeFilter
from .multi_select_filter import MultiSelectFilter

FILTER_TYPES_DICT = {
    'range': RangeFilter,
    'multiselect': MultiSelectFilter,
}

FILTER_TYPES = sorted(list(FILTER_TYPES_DICT.keys()))

__all__ = [
    'Filter',
    'RangeFilter',
    'MultiSelectFilter',
    'FILTER_TYPES_DICT',
    'FILTER_TYPES',
]
