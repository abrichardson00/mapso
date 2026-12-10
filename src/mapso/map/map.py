from collections import OrderedDict
from collections.abc import Callable
from typing import Literal

from duckdb import DuckDBPyConnection

from mapso.map.filters import Filter
from mapso.map.helpers import normalize_theme, spatial_duckdb_connect
from mapso.map.layers.layer import Layer
from mapso.map.mixins import (
    ControlsMixin,
    DataSourcesMixin,
    FilteringMixin,
    InteractionMixin,
    LayerApiMixin,
    SelectionMixin,
    TilesMixin,
    WidgetMixin,
)
from mapso.map.mixins.tiles import default_render
from mapso.map.sources import Source


class Map(DataSourcesMixin, LayerApiMixin, FilteringMixin, ControlsMixin, SelectionMixin, InteractionMixin,
          TilesMixin, WidgetMixin):
    """
    A map: holds data sources, layers and filters, runs the DuckDB spatial queries,
    and builds a maplibre widget.

    Framework-neutral - it depends only on anywidget/traitlets, so it renders anywhere
    anywidget does (Jupyter, VS Code, Colab...). Framework-specific wrappers in
    mapso/ui subclass it (e.g. marimo, which adds reactive selection values).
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

    def __init__(
        self,
        globe: bool = True,
        # the strings are the values of maplibre's Carto/OpenFreeMap enums - kept literal
        # here so they show on hover; test_theme_literal_stays_in_sync_with_maplibre_basemaps
        # fails if this drifts from config.BASEMAP_STYLES (derived from those enums).
        theme: Literal[
            "dark-matter", "dark-matter-nolabels",
            "positron", "positron-nolabels",
            "voyager", "voyager-nolabels",
            "liberty", "bright",
        ] = "dark-matter-nolabels",
        height: int = 500,
        render_buffer_fraction: float = 0.2,
        zoom_hysteresis: float = 1.0,
        bounds: tuple[float, float, float, float] | None = None,
        memory_limit: str | float | None = None,
        render: Literal["geojson", "mvt"] | None = None,
        map_options: dict | None = None,
    ):
        """
        :param memory_limit: how much memory DuckDB may use before it spills to disk - a
            fraction of the memory available when the map is created (default
            config.DUCKDB_MEMORY_LIMIT, 0.4) or a size such as "24GB". Raise it on a big
            machine; Python, input dataframes and GEOS (ST_Union_Agg) use memory on top.
        :param render: how sources are drawn unless add_data says otherwise: 'mvt'
            (vector tiles the browser requests tile by tile, encoded by DuckDB - see
            mixins/tiles.py) or 'geojson' (the viewport's features pushed as GeoJSON).
            Default: 'mvt', or 'geojson' where DuckDB's spatial extension is unavailable
            (Pyodide), since the tiles are encoded by it.
        :param map_options: extra MapLibre map options, passed to the browser's
            ``new maplibregl.Map(...)`` as they are (camelCase), over mapso's own (style,
            bounds). E.g. ``{"cooperativeGestures": True}`` for a map on a scrolling page:
            a plain scroll then scrolls the page, and the map zooms on Ctrl/Cmd + scroll or
            a trackpad pinch.
        """

        self.globe = globe
        # initial viewport as (min_lon, min_lat, max_lon, max_lat); None keeps maplibre's
        # default world view. Applied as MapOptions.bounds when the widget shell is created.
        self.bounds = tuple(bounds) if bounds is not None else None
        # a basemap style string (a value of maplibre's Carto/OpenFreeMap enums); the legacy
        # "dark"/"light" values are accepted as aliases for the matching no-labels style.
        self.theme = normalize_theme(theme)
        self.height = height
        self.map_options = dict(map_options or {})

        # dynamic-regime render hysteresis: each viewport fetch reads a BUFFERED superset
        # of the bounds (this fraction of the viewport size, per side), and a refetch
        # happens only when the viewport leaves that superset or the zoom moves by more
        # than zoom_hysteresis levels - so small pans/zooms cost nothing.
        self.render_buffer_fraction = render_buffer_fraction
        self.zoom_hysteresis = zoom_hysteresis

        # vector-tile rendering (TilesMixin): the default render mode, each tiled
        # source's tile version (bumped to make the browser refetch) and recent tiles
        self.render = render if render is not None else default_render()
        self._check_render_mode(self.render)
        self._tile_versions: dict[str, int] = {}
        self._tile_cache: OrderedDict = OrderedDict()

        # source information
        self.sources: dict[str, Source] = {}
        self.bound_selectable_sources = []
        self.polygon_selectable_sources = []
        self.click_selectable_sources = []
        # add_data options per source, so refresh() can rebuild with the same settings
        self._source_specs: dict[str, dict] = {}

        # layers/filters changed by the UI
        self.layers: dict[str, dict[str, Layer]] = {}
        self.filters: dict[str, Filter] = {}
        # synced filter controls (ControlsMixin): one binding per (source, filter name),
        # built on demand by controls(); listeners run after any filter change; with
        # crossfilter the controls re-count their bins from the current map state
        self._control_bindings = {}
        self._filter_listeners = []
        self.crossfilter = True

        # dataframes per source are kept up to date in these dictionaries
        self.data_in_bounds = {}
        self.data_in_drawn_polygons = {}

        # per-source render state (see _handle_view_update):
        # - render_state: last dynamic-regime fetch {"zoom", "buf": (w,s,e,n)|None,
        #   "plan": (parquet path, is_raw)} - refetches only happen when the viewport
        #   escapes "buf" or the zoom moves more than zoom_hysteresis
        # - world_layer_active: the layer currently holds the whole-world (coarsest-tile)
        #   dataset, so world-regime view updates can skip the re-push
        # - world_filter_sig: filter signature the source's cached world GeoJSON was built
        #   under (stale -> rebuild the cache before re-pushing)
        self.render_state = {}
        self.world_layer_active = {}
        self.world_filter_sig = {}
        # debug state: what the last widget event was, and what each source's last view
        # update did (see _handle_view_update / debug_summary)
        self.last_event = None
        self.last_source_update = {}

        # keeping track of map bounds / drawn selections and whether they have updated
        # -> see self.bounds_have_updated() and self.polygons_have_updated()
        self.bounds_wkt = ""
        self.old_bounds_wkt = ""
        self.current_zoom = None
        self.prev_zoom = None
        self.new_click = None
        self.old_click = None
        self.click_zoom = None  # the zoom when the last click happened (for pick radius)
        self.drawn_polygons = {}
        self.old_drawn_polygons = {}
        self.selected_polygon_ids = set()
        self.old_selected_polygon_ids = set()
        self.not_selected_polygon_ids = set()
        self.bound_updated_needed = False  # <- use these 2 if a filter updates, then need to re-update selections
        self.polygon_selection_update_needed = False

        self.duckdb_con: DuckDBPyConnection = spatial_duckdb_connect(memory_limit)
        self.widget = None

        # run after each interaction; lets non-reactive frontends (e.g. Jupyter) refresh
        # their own outputs. marimo doesn't need these - its cells re-run reactively.
        self._update_callbacks: list[Callable[[Map], None]] = []
