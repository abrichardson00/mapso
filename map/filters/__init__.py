from .filter import Filter
from .range_filter import RangeFilter

FILTER_TYPES_DICT = {
    'range' : RangeFilter
}

FILTER_TYPES = sorted(list(FILTER_TYPES_DICT.keys()))

__all__ = [
    'Filter',
    'RangeFilter', 
    'FILTER_TYPES_DICT', 
    'FILTER_TYPES'
]
