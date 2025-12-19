from abc import ABC
from map.sources.source import Source


class Filter(ABC):

    def __init__(self, source: Source, column: str, filter_name: str):
        self.source = source
        self.column = column 
        # self.filter_type = filter_type
        self.name = filter_name
