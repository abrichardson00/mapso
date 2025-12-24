from abc import ABC
from map.sources.source import Source
from map.filters.filter import Filter


class RangeFilter(Filter):
    def __init__(self, source, column, filter_name):
        super().__init__(source, column, filter_name)
        self.filter_type = 'range'

        self.range_lower = self.source.columns[self.column]['min']
        self.range_upper = self.source.columns[self.column]['max']

    def update_properties(self, filter_properties: dict):
        if 'range_lower' in filter_properties: 
            self.range_lower = filter_properties['range_lower']
        if 'range_upper' in filter_properties:
            self.range_upper = filter_properties['range_upper']
            
    def to_maplibre_property(self):
        return ["all", [">=", ["get", self.column], self.range_lower], ["<=", ["get", self.column], self.range_upper]]

    def to_sql_condition(self):
        return f"({self.column} BETWEEN {self.range_lower} AND {self.range_upper})"