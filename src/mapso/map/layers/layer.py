from abc import ABC

import numpy as np
from maplibre.layer import Layer as MaplibreLayer

from mapso.config import DUCKDB_NUMERIC_TYPES
from mapso.logs import LOGGER
from mapso.map import colors as mcolors
from mapso.map.config import COLORMAPS, MISSING_VALUE_COLOR
from mapso.map.helpers import colormap_is_map_safe, resolve_cmap
from mapso.map.sources import DynamicDataFrameSource, Source

# default of the property setters ("leave as is"), so an explicit None can mean "clear"
KEEP = type("Keep", (), {"__repr__": lambda self: "KEEP", "__bool__": lambda self: False})()


class Layer(ABC):

    def __init__(self, source: Source, name: str):

        self.source = source
        self.name = name

        self.maplibre_source_to_use = source.maplibre_source
        self.use_centroid = False

        self.maplibre_layer_name = None
        self.maplibre_layer_type = None
        self.maplibre_property_name = None

        # a static maplibre filter expression, e.g. a geometry-type filter
        self.maplibre_filter = None

        # True: every data column; list[str]: those columns; str: a "{{ col }}" template;
        # False / None: no tooltip
        self.tooltip = True

        self.visible = True

        # TODO: replace with a helper function that picks default column here
        colormap = COLORMAPS[0]
        if len(source.columns) > 0:
            color_by_col = sorted(source.columns)[0]
        else:
            color_by_col = None

        self.properties = {
            "color": {
                "value": colormap,
                "by": color_by_col,
                "to_maplibre_property": self.make_maplibre_color_property,
            },
            "opacity": {"value": 0.4, "by": None, "to_maplibre_property": self.make_maplibre_opacity_property},
        }

    def to_maplibre(self):
        if getattr(self.source, "render", "geojson") == "mvt":
            # a tiled source: the shared vector source, and which MVT layer to draw
            source = f"{self.source.name}_tiles"
            source_layer = "centroids" if self.use_centroid else "features"
        else:
            source = self.maplibre_source_to_use
            source_layer = self.source.maplibre_source_layer_name
        return MaplibreLayer(
            id=self.name,
            type=self.maplibre_layer_type,
            source=source,
            source_layer=source_layer,
            filter=self.maplibre_filter,
            paint={
                self.to_maplibre_property_name(p): self.properties[p]["to_maplibre_property"](
                    self.properties[p]["value"], self.properties[p]["by"]
                )
                for p in self.properties
                if ("is_layout_property" not in self.properties[p]) or (not self.properties[p]["is_layout_property"])
            } if not isinstance(self.source, DynamicDataFrameSource) else None,
            layout=self._maplibre_layout(),
        )

    def _maplibre_layout(self) -> dict | None:
        layout = {} if isinstance(self.source, DynamicDataFrameSource) else {
            self.to_maplibre_property_name(p): self.properties[p]["to_maplibre_property"](
                self.properties[p]["value"], self.properties[p]["by"]
            )
            for p in self.properties
            if ("is_layout_property" in self.properties[p]) and (self.properties[p]["is_layout_property"])
        }
        if not self.visible:
            layout["visibility"] = "none"
        return layout or None

    def to_maplibre_property_name(self, property):
        return f"{self.maplibre_layer_name}-{property}"

    def update_property(self, property, value, by=None):
        self.properties[property]["value"] = value
        self.properties[property]["by"] = by

    def make_maplibre_color_property(self, colormap, color_by_col):
        """The MapLibre colour for a palette name, a blend or a solid colour, graded by
        ``color_by_col`` when it is a column."""
        cmap = resolve_cmap(colormap)
        if cmap is None:
            try:
                return mcolors.to_hex(colormap, keep_alpha=False)
            except (ValueError, TypeError):
                return colormap  # already a valid maplibre colour string
        if isinstance(colormap, str) and colormap not in COLORMAPS \
                and not colormap_is_map_safe(colormap):
            # honoured, but near-white / near-black colours vanish into the basemap
            LOGGER.info("layer %s: colormap %r has colours close to white or black, which "
                        "disappear on a map background; the defaults in "
                        "mapso.map.config.COLORMAPS avoid that", self.name, colormap)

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
                ["match", ["get", color_by_col]] + [item for pair in paired_list for item in pair] + [MISSING_VALUE_COLOR]
            )
        elif color_by_col_dict["data_type"] in DUCKDB_NUMERIC_TYPES and "normalize_mapping" in color_by_col_dict:
            stops = self._numeric_color_stops(cmap, color_by_col_dict)
            if len(stops) < 2:  # a constant column: one colour
                return mcolors.to_hex(cmap(0.5), keep_alpha=False)
            # a NULL would otherwise fall through to MapLibre's default colour, black
            color_property = [
                "case",
                ["==", ["typeof", ["get", color_by_col]], "number"],
                ["interpolate", ["linear"], ["get", color_by_col]]
                + [item for stop in stops for item in stop],
                MISSING_VALUE_COLOR,
            ]

        return color_property

    @staticmethod
    def _numeric_color_stops(cmap, col_dict) -> list:
        """MapLibre stops mapping a numeric column to colours: quantile breaks when the
        column has quantiles (so skewed columns still show a range), else linear."""
        quantiles = col_dict.get("quantiles")
        if quantiles:
            # maplibre needs strictly ascending stops: collapse equal quantiles
            distinct = []
            for v in quantiles:
                if v is not None and (not distinct or float(v) > distinct[-1]):
                    distinct.append(float(v))
            if len(distinct) >= 2:
                k = len(distinct)
                return [[v, mcolors.to_hex(cmap(i / (k - 1)), keep_alpha=False)]
                        for i, v in enumerate(distinct)]

        lo, hi = col_dict["min"], col_dict["max"]
        if lo is None or hi is None or float(hi) <= float(lo):
            return [[float(lo if lo is not None else 0.0), mcolors.to_hex(cmap(0.5), keep_alpha=False)]]
        return [
            [float(val), mcolors.to_hex(cmap(col_dict["normalize_mapping"](val)), keep_alpha=False)]
            for val in np.linspace(lo, hi, 10)
        ]

    OPACITY_FLOOR = 0.1  # opacity_by: opacity at the column's min, as a fraction of the max
    OPACITY_FADE_MIDPOINT = 0.25  # how far up the fade is halfway along the column

    def make_maplibre_opacity_property(self, value, by=None):
        """A fixed opacity, or with ``by`` a fade from OPACITY_FLOOR x ``value`` at the
        column's min to ``value`` at its max."""
        stats = self.source.columns.get(by) if by is not None else None
        lo, hi = (stats or {}).get("min"), (stats or {}).get("max")
        try:
            lo, hi = float(lo), float(hi)
        except (TypeError, ValueError):
            return value
        if hi - lo < 1e-9:
            return value
        # exponential interpolation at t = r/2 is 1 / (b^(r/2) + 1); solve for MIDPOINT
        m = self.OPACITY_FADE_MIDPOINT
        base = ((1 - m) / m) ** (2 / (hi - lo))
        return ["interpolate", ["exponential", base], ["get", by],
                lo, float(value) * self.OPACITY_FLOOR, hi, float(value)]
