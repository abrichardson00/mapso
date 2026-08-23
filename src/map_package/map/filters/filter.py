from abc import ABC
from map_package.map.sources.source import Source


class Filter(ABC):
    """
    Base class for a map filter
    """

    def __init__(self, source: Source, column: str, filter_name: str):
        self.source = source
        self.column = column
        self.name = filter_name
