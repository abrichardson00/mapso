import polars as pl
from duckdb import DuckDBPyConnection
from typing import Literal, Callable
from map_package.map.sources import Source
from map_package.map.layers.layer import Layer
from map_package.map.filters import Filter
from map_package.map.helpers import spatial_duckdb_connect
from map_package.logs import LOGGER
from map_package.map.mixins import (
    DataSourcesMixin,
    LayerApiMixin,
    FilteringMixin,
    SelectionMixin,
    InteractionMixin,
    WidgetMixin,
)


class Map(DataSourcesMixin, LayerApiMixin, FilteringMixin, SelectionMixin, InteractionMixin, WidgetMixin):
    """
    A map: holds data sources, layers and filters, runs the DuckDB spatial queries,
    and builds a maplibre widget.

    Framework-neutral - it depends only on anywidget/traitlets, so it renders anywhere
    anywidget does (Jupyter, VS Code, Colab...). Framework-specific wrappers in
    map_package/ui subclass it (e.g. marimo, which adds reactive selection values).
    """

    # maplibre widget traits we react to; observed in show()
    OBSERVED_TRAITS = [
        "view_state",
        "clicked",
        "draw_features_created",
        "draw_features_updated",
        "draw_features_deleted",
        "draw_features_selected",
    ]

    def __init__(self, theme: Literal["dark", "light"] = "dark"):

        self.theme = theme

        # source information
        self.sources: dict[str, Source] = {}
        self.bound_selectable_sources = []
        self.polygon_selectable_sources = []
        self.source_polars_schemas: dict[str, dict] = {}

        # layers/filters changed by the UI
        self.layers: dict[str, dict[str, Layer]] = {}
        self.filters: dict[str, Filter] = {}

        # dataframes per source are kept up to date in these dictionaries
        self.data_in_bounds = {}
        self.data_in_drawn_polygons = {}

        # keeping track of map bounds / drawn selections and whether they have updated
        # -> see self.bounds_have_updated() and self.polygons_have_updated()
        self.bounds_wkt = ""
        self.old_bounds_wkt = ""
        self.current_zoom = None
        self.prev_zoom = None
        self.new_click = None
        self.old_click = None
        self.drawn_polygons = {}
        self.old_drawn_polygons = {}
        self.selected_polygon_ids = set()
        self.old_selected_polygon_ids = set()
        self.not_selected_polygon_ids = set()
        self.bound_updated_needed = False  # <- use these 2 if a filter updates, then need to re-update selections
        self.polygon_selection_update_needed = False

        self.duckdb_con: DuckDBPyConnection = spatial_duckdb_connect()
        self.widget = None

        # run after each interaction; lets non-reactive frontends (e.g. Jupyter) refresh
        # their own outputs. marimo doesn't need these - its cells re-run reactively.
        self._update_callbacks: list[Callable[["Map"], None]] = []

    def to_bundle(self, path: str) -> str:
        """
        TODO: delete, not used?
        Serialize this map's processed data + configured sources/layers/filters to a
        self-contained IR bundle directory (parquet + manifest.json). Both the native
        Python widget and a future JS/duckdb-wasm widget consume the same bundle.

        :param path: Output directory for the bundle.
        :type path: str
        :return: The bundle path.
        :rtype: str
        """
        from map_package.map.bundle import write_bundle

        return write_bundle(self, path)
