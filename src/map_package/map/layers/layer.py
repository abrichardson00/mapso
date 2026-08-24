import numpy as np
import matplotlib.colors as mcolors
from pypalettes import load_cmap
from abc import ABC
from maplibre.layer import Layer as MaplibreLayer
from map_package.map.sources import Source, DynamicDataFrameSource
from map_package.config import DUCKDB_NUMERIC_TYPES
from map_package.map.config import COLORMAPS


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

        # an optional static maplibre filter expression baked into the layer (e.g. a
        # geometry-type filter for add_geometry_layer). Distinct from data filters, which
        # act via SQL refetch / set_filter.
        self.maplibre_filter = None

        # hover-tooltip config (applied when the layer is added to the widget):
        #   True         -> auto tooltip of the source's real data columns + feature count
        #   list[str]    -> only those columns
        #   str          -> a custom mustache template ("{{ col }}")
        #   False / None -> no tooltip
        self.tooltip = True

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
            "opacity": {"value": 0.4, "by": None, "to_maplibre_property": self.make_maplibre_opacity_property},  # (0.8)
        }

    def to_maplibre(self):
        return MaplibreLayer(
            id=self.name,
            type=self.maplibre_layer_type,
            source=self.maplibre_source_to_use,
            source_layer=self.source.maplibre_source_layer_name,
            filter=self.maplibre_filter,
            paint={
                self.to_maplibre_property_name(p): self.properties[p]["to_maplibre_property"](
                    self.properties[p]["value"], self.properties[p]["by"]
                )
                for p in self.properties
                if ("is_layout_property" not in self.properties[p]) or (not self.properties[p]["is_layout_property"])
            } if not isinstance(self.source, DynamicDataFrameSource) else None,
            layout={
                self.to_maplibre_property_name(p): self.properties[p]["to_maplibre_property"](
                    self.properties[p]["value"], self.properties[p]["by"]
                )
                for p in self.properties
                if ("is_layout_property" in self.properties[p]) and (self.properties[p]["is_layout_property"])
            } if not isinstance(self.source, DynamicDataFrameSource) else None,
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

        # `colormap` may be a pypalettes colormap NAME or a solid colour (hex / named). If
        # it's not a known colormap, treat it as a solid colour literal (no gradient).
        try:
            cmap = load_cmap(colormap)
        except Exception:
            cmap = None
        if cmap is None:
            try:
                return mcolors.to_hex(colormap, keep_alpha=False)
            except (ValueError, TypeError):
                return colormap  # already a valid maplibre colour string

        color_property = mcolors.to_hex(cmap(0), keep_alpha=False)

        if color_by_col in self.source.columns:
            color_by_col_dict = self.source.columns[color_by_col]
        else:
            return color_property
        if color_by_col_dict["data_type"] == "VARCHAR" and "distinct_values" in color_by_col_dict:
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
                "stops": self._numeric_color_stops(cmap, color_by_col_dict),
            }

        return color_property

    @staticmethod
    def _numeric_color_stops(cmap, col_dict) -> list:
        """
        maplibre {property, stops} pairs mapping a numeric column to colours.

        Uses QUANTILE CLASSIFICATION when column quantiles are available: the distinct
        quantile breakpoints are spread evenly across the colormap, so each colour band
        holds ~the same number of features. This is what makes a heavily skewed column
        (e.g. population, where most values are tiny and a few are huge) actually show a
        range of colour instead of collapsing everything to the first hue. Falls back to
        evenly-spaced (linear) stops between min and max when no quantiles are present.
        """
        quantiles = col_dict.get("quantiles")
        if quantiles:
            # strictly-increasing distinct breakpoints (maplibre needs ascending inputs;
            # skew produces many equal low quantiles which must collapse to one stop)
            distinct = []
            for v in quantiles:
                if v is not None and (not distinct or float(v) > distinct[-1]):
                    distinct.append(float(v))
            if len(distinct) >= 2:
                k = len(distinct)
                return [[v, mcolors.to_hex(cmap(i / (k - 1)), keep_alpha=False)]
                        for i, v in enumerate(distinct)]

        # linear fallback
        return [
            [float(val), mcolors.to_hex(cmap(col_dict["normalize_mapping"](val)), keep_alpha=False)]
            for val in np.linspace(col_dict["min"], col_dict["max"], 10)
        ]

    def make_maplibre_opacity_property(self, value, by=None):
        return value
