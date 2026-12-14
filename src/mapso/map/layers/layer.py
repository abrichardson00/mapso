from abc import ABC

import matplotlib.colors as mcolors
import numpy as np
from maplibre.layer import Layer as MaplibreLayer

from mapso.config import DUCKDB_NUMERIC_TYPES
from mapso.logs import LOGGER
from mapso.map.config import COLORMAPS, MISSING_VALUE_COLOR
from mapso.map.helpers import colormap_is_map_safe, resolve_cmap
from mapso.map.sources import DynamicDataFrameSource, Source

# "leave this as it is": the default of the property setters, so that an explicit None can
# mean "clear" (e.g. by=None makes a graded size a fixed one again)
KEEP = type("Keep", (), {"__repr__": lambda self: "KEEP", "__bool__": lambda self: False})()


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

        # shown or hidden (Map.update_layer(visible=...), the layer control's checkbox);
        # carried into to_maplibre() so a rebuilt widget keeps a hidden layer hidden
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
                "to_maplibre_property": self.make_maplibre_color_property,  # (colormap, color_by_col)
            },
            "opacity": {"value": 0.4, "by": None, "to_maplibre_property": self.make_maplibre_opacity_property},  # (0.8)
        }

    def to_maplibre(self):
        if getattr(self.source, "render", "geojson") == "mvt":
            # a tiled source: the map's shared vector source, and the MVT layer within
            # each tile that this layer draws (features, or one point per feature)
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
        """
        Some layer classes (e.g. Heatmap) will overwrite this method for
        more specific color properties. Otherwise this base method applies
        for most layers.

        :param colormap: Description
        :param color_by_col: Description
        """

        # `colormap` may be a pypalettes colormap NAME, a blend (a list of colours) or a
        # solid colour (hex / named). If it's not a colormap, treat it as a solid colour
        # literal (no gradient).
        cmap = resolve_cmap(colormap)
        if cmap is None:
            try:
                return mcolors.to_hex(colormap, keep_alpha=False)
            except (ValueError, TypeError):
                return colormap  # already a valid maplibre colour string
        if isinstance(colormap, str) and colormap not in COLORMAPS \
                and not colormap_is_map_safe(colormap):
            # the user's choice stands, but a near-white / near-black class will vanish
            # into the basemap - say so (the defaults are all checked by a test)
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
            # a NULL (or a bin whose members all lack the value) must not fall through to
            # MapLibre's default colour (black): branch on the value's type first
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

        # linear fallback (strictly ascending inputs: a constant column gives one stop)
        lo, hi = col_dict["min"], col_dict["max"]
        if lo is None or hi is None or float(hi) <= float(lo):
            return [[float(lo if lo is not None else 0.0), mcolors.to_hex(cmap(0.5), keep_alpha=False)]]
        return [
            [float(val), mcolors.to_hex(cmap(col_dict["normalize_mapping"](val)), keep_alpha=False)]
            for val in np.linspace(lo, hi, 10)
        ]

    # a fade by a column (opacity_by): the opacity at the column's min, as a fraction of
    # the layer's opacity (reached at its max) - low enough to read as a fade, not 0 so the
    # faintest features still show
    OPACITY_FLOOR = 0.1
    # ... and its curve: halfway along the column the fade is this fraction of the way up.
    # A linear fade (0.5) looked nearly solid - the upper half of the range all reads as
    # "opaque" - so it eases in: only the top of the range is bright
    OPACITY_FADE_MIDPOINT = 0.25

    def make_maplibre_opacity_property(self, value, by=None):
        """A fixed opacity, or (``by`` a numeric column) a fade from OPACITY_FLOOR x
        ``value`` at the column's min to ``value`` at its max, easing in (see
        OPACITY_FADE_MIDPOINT) - e.g. by time, so a trajectory fades out back in time."""
        stats = self.source.columns.get(by) if by is not None else None
        lo, hi = (stats or {}).get("min"), (stats or {}).get("max")
        try:
            lo, hi = float(lo), float(hi)
        except (TypeError, ValueError):
            return value
        if hi - lo < 1e-9:
            return value
        # MapLibre's exponential interpolation between two stops is (b^t - 1) / (b^r - 1)
        # for t along a range r; at t = r/2 that is 1 / (b^(r/2) + 1) = MIDPOINT, so
        # b^r = ((1 - MIDPOINT) / MIDPOINT)^2 whatever the column's units
        m = self.OPACITY_FADE_MIDPOINT
        base = ((1 - m) / m) ** (2 / (hi - lo))
        return ["interpolate", ["exponential", base], ["get", by],
                lo, float(value) * self.OPACITY_FLOOR, hi, float(value)]
