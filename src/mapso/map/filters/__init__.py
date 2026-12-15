from .filter import Filter
from .multi_select_filter import MultiSelectFilter
from .range_filter import RangeFilter

FILTER_TYPES_DICT = {
    'range': RangeFilter,
    'multiselect': MultiSelectFilter,
}

FILTER_TYPES = sorted(FILTER_TYPES_DICT)

__all__ = [
    'Filter',
    'RangeFilter',
    'MultiSelectFilter',
    'FILTER_TYPES_DICT',
    'FILTER_TYPES',
]
