from mapso.map.filters.filter import Filter


class MultiSelectFilter(Filter):
    """Categorical filter: keep rows whose value is in the selected set.

    Defaults to all options selected (a no-op) until the user narrows it.
    """

    def __init__(self, source, column, filter_name):
        super().__init__(source, column, filter_name)
        self.filter_type = 'multiselect'
        distinct = source.columns[column].get('distinct_values')
        self.options = list(distinct.to_list()) if distinct is not None else []
        self.selected = list(self.options)

    def is_noop(self) -> bool:
        return bool(self.options) and set(self.selected) >= set(self.options)

    def update_properties(self, filter_properties: dict):
        if 'selected' in filter_properties:
            self.selected = list(filter_properties['selected'])

    def to_maplibre_property(self):
        if not self.selected:
            return ["==", ["literal", True], ["literal", False]]  # match nothing
        # maplibre 'match' accepts an array of labels mapping to one output
        return ["match", ["get", self.column], list(self.selected), True, False]

    def to_sql_condition(self):
        if not self.selected:
            return "FALSE"
        values = ", ".join("'" + str(v).replace("'", "''") + "'" for v in self.selected)
        return f"({self.column} IN ({values}))"

    def signature(self) -> tuple:
        return super().signature() + (tuple(self.selected),)
