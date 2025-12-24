from abc import ABC
from config import DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER, DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID


class Source(ABC):

    def __init__(self, name: str):
        self.name = name 
        self.centroid_name = f"centroid_{name}"
        self.columns = {}  # will be populated by child class __init__ methods
        self.geometry_types = {}  # will be populated by child class __init__ methods

    def propose_layer_type(self) -> str:
        most_common_geom_type = max(self.geometry_types, key=self.geometry_types.get)
        return DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER[most_common_geom_type]

    def possible_layer_types(self) -> list:
        """        
        Returns list of possible layer types, starting with the proposed layer type
        """
        possible_types = []
        for g in list(self.geometry_types):
            possible_types += DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID[g]  
        possible_types = sorted(list(set(possible_types)))

        default_type = self.propose_layer_type()
        if default_type in possible_types:
            possible_types.remove(default_type)
            return [default_type] + possible_types
        return possible_types
