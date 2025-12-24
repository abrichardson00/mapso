from abc import ABC
from map.sources.source import Source


class Filter(ABC):

    def __init__(self, source: Source, column: str, filter_name: str):
        self.source = source
        self.column = column
        self.name = filter_name
