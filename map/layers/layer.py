import numpy as np
import matplotlib.colors as mcolors
from pypalettes import load_cmap
from abc import ABC
from maplibre.layer import Layer as MaplibreLayer
from map.sources.source import Source
from map.sources.static_source import StaticSource
from config import (
    DUCKDB_NUMERIC_TYPES,
    DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER,
    DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID,
    LAYERS_SUPPORTING_COLOR_BY,
)
from map.config import COLORMAPS


class Layer(ABC):

    def __init__(self, source: Source, name: str):

        self.source = source
        self.name = name

        # (Source also has 'maplibre_centroid_source' - see PointLayer)
        self.maplibre_source_to_use = source.maplibre_source
        self.use_centroid = False

        self.maplibre_layer_name = None
        self.maplibre_layer_type = None
        self.maplibre_property_name = None

        # TODO: replace with a helper function that picks default column here
        colormap = COLORMAPS[0]
        if len(source.columns) > 0:
            color_by_col = sorted(list(source.columns.keys()))[0]
        else:
            color_by_col = None

        self.properties = {
            "color": {
                "value": colormap,
                "by": color_by_col,
                "to_maplibre_property": self.make_maplibre_color_property,  # (colormap, color_by_col)
            },
            "opacity": {"value": 0.8, "by": None, "to_maplibre_property": self.make_maplibre_opacity_property},  # (0.8)
        }

    def to_maplibre(self):
        return MaplibreLayer(
            id=self.name,
            type=self.maplibre_layer_type,
            source=self.maplibre_source_to_use,
            source_layer=self.source.maplibre_source_layer_name,
            paint={
                self.to_maplibre_property_name(p): self.properties[p]["to_maplibre_property"](
                    self.properties[p]["value"], self.properties[p]["by"]
                )
                for p in self.properties
                if ("is_layout_property" not in self.properties[p]) or (not self.properties[p]["is_layout_property"])
            } if isinstance(self.source, StaticSource) else None,
            layout={
                self.to_maplibre_property_name(p): self.properties[p]["to_maplibre_property"](
                    self.properties[p]["value"], self.properties[p]["by"]
                )
                for p in self.properties
                if ("is_layout_property" in self.properties[p]) and (self.properties[p]["is_layout_property"])
            } if isinstance(self.source, StaticSource) else None,
        )

    def to_maplibre_property_name(self, property):
        return f"{self.maplibre_layer_name}-{property}"

    def update_property(self, property, value, by=None):
        self.properties[property]["value"] = value
        self.properties[property]["by"] = by

    def make_maplibre_color_property(self, colormap, color_by_col):
        """
        Some layer classes (e.g. Heatmap) will overwrite this method for
        more specific color properties. Otherwise this base method applies
        for most layers.

        :param colormap: Description
        :param color_by_col: Description
        """

        color_property = mcolors.to_hex(load_cmap(colormap)(0), keep_alpha=False)

        if color_by_col in self.source.columns:
            color_by_col_dict = self.source.columns[color_by_col]
        else:
            return color_property

        cmap = load_cmap(colormap)
        if color_by_col_dict["data_type"] == "VARCHAR":
            paired_list = [
                [val, mcolors.to_hex(cmap(color_by_col_dict["colormap"][val]), keep_alpha=False)]
                for val in color_by_col_dict["distinct_values"]
            ]
            color_property = (
                ["match", ["get", color_by_col]] + [item for pair in paired_list for item in pair] + ["#000000"]
            )
        elif color_by_col_dict["data_type"] in DUCKDB_NUMERIC_TYPES and "normalize_mapping" in color_by_col_dict:
            color_property = {
                "property": color_by_col,
                "stops": [
                    [float(val), mcolors.to_hex(cmap(color_by_col_dict["normalize_mapping"](val)), keep_alpha=False)]
                    for val in np.linspace(color_by_col_dict["min"], color_by_col_dict["max"], 10)
                ],
            }

        return color_property

    def make_maplibre_opacity_property(self, value, by=None):
        return value
